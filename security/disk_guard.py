"""
security/disk_guard.py

ROADMAP_v3 §140 (CD3-CD5), batch 322. How much of this machine's disk a
command the harness runs may use.

WHY, measured on 2026-12-04 against Docker 29.7.2 (Docker Desktop on
Windows): nothing bounded it. The container's argv had no size limit of any
kind. A command wrote through the workspace bind at about 31 MB/s and into
the container's own layer at 1.4 GB/s, which lands in Docker Desktop's disk
image on the host's drive; `--storage-opt size=64M` was accepted and NOT
enforced (128 MB went in). On an ext4 disk, which is a Linux host's
workspace, `fallocate` took space in one call. A full disk stops this
harness's own database and logs from writing, and everything else on the
machine with them.

WHAT THIS IS. A watcher on the HARNESS's side of the boundary, where the
command cannot reach it: while a command runs, the free space of the disks
holding the workspace, the user's home folder (where Docker Desktop's and
WSL's disk images and this harness's database live by default) and, on
Linux and macOS, `/` (where a Linux Docker keeps containers by default) is
read every POLL_S. A command is stopped, through its route's own stop, when

  the floor   a disk has less than `sandbox_min_free_disk_mb` free (or, where
              the system counts them, less than 1% of its inodes) AND has
              lost more than a little since the command started -- so a
              disk that was already low does not stop every command, and
              a command that has written nothing is never the one stopped;
  growth      a disk has lost more than `sandbox_max_disk_growth_mb` since
              the command started (off by default).

`sandbox_max_file_mb` is the third bound and is not watched: it is the
runtime's `--ulimit fsize` and the host fallback's RLIMIT_FSIZE, which the
kernel enforces on each write (`file_limit_bytes`).

WHAT THIS CANNOT DO, said because a half-understood control is worse than
none:
  - be faster than a poll. `fallocate` on a Linux disk takes space in one
    call, so a disk can reach zero between two polls; the command is
    stopped at the next one and its file stays. Only a quota on the
    filesystem prevents that, and the harness cannot set one.
  - tell this command's writes from another program's. The space a disk
    lost since the command started is all the watcher can see.
  - watch a disk it was not told about: a Linux Docker whose data root is
    on its own partition, or a workspace bind of a second drive's folder
    that is not the workspace itself.
  - reach an SSH host's disk, which is the remote's.
"""

from __future__ import annotations

import logging
import os
import shutil
import threading
from collections.abc import Callable
from dataclasses import dataclass
from typing import Optional

from security import posture

logger = logging.getLogger(__name__)

#: One MB as `config.yaml`'s other sandbox sizes mean it (`sandbox_memory_mb`
#: is multiplied by the same).
MB = 1024 * 1024

#: How often a running command's disks are read. Each read is one statfs
#: per disk, a few microseconds; a Linux disk written at 2 GB/s loses half
#: a gigabyte between two reads at this rate.
POLL_S = 0.25

#: How much a disk must have lost since the command started before the
#: floor stops it. Room for a log line or a cache file, so a disk that
#: was already under the floor does not stop a command for writing one.
FLOOR_SLACK_BYTES = 16 * MB

#: The inode floor: 1% of the filesystem's inodes, and the inodes it must
#: have lost since the command started, for the slack's reason.
INODE_FLOOR_FRACTION = 0.01
INODE_SLACK = 1000

# Read at call time, so a test stands in for a disk without touching
# `shutil` or `os` for the whole process.
_disk_usage = shutil.disk_usage
_statvfs = getattr(os, "statvfs", None)
_stat = os.stat


def file_limit_bytes() -> int:
    """The largest file a command may write, in bytes, or 0 for no limit
    (`sandbox_max_file_mb`, read from the frozen posture)."""
    return max(0, int(posture.current().disk_bounds.max_file_mb)) * MB


def _mb(nbytes: int) -> str:
    return f"{max(nbytes, 0) / MB:,.0f} MB"


def _measure(path: str) -> tuple[int, Optional[int], Optional[int]]:
    """(free bytes, free inodes, total inodes) for the disk holding *path*.
    The inode figures are None where the system does not count them --
    Windows, and filesystems that allocate inodes as they go (f_files 0)."""
    free = int(_disk_usage(path).free)
    if _statvfs is None:
        return free, None, None
    stats = _statvfs(path)
    total = int(stats.f_files)
    if total <= 0:
        return free, None, None
    return free, int(stats.f_favail), total


@dataclass
class _Disk:
    where: str
    path: str
    start_free: int
    start_inodes: Optional[int]
    inode_floor: int


class DiskGuard:
    """One command's disks as they were when it started, and the check that
    says whether it has to stop."""

    #: Read by the session supervisor, which lives in `core` and does not
    #: import this module.
    poll_s = POLL_S

    def __init__(self, disks: list[_Disk], floor_mb: int,
                 growth_mb: int) -> None:
        self.disks = disks
        self._floor = max(0, int(floor_mb)) * MB
        self._growth = max(0, int(growth_mb)) * MB
        self._floor_mb = floor_mb
        self._growth_mb = growth_mb

    def check(self) -> Optional[str]:
        """Why the command has to stop, or None. A disk that cannot be read
        now is skipped rather than taken for a full one."""
        for disk in self.disks:
            try:
                free, inodes, _total = _measure(disk.path)
            except OSError:
                continue
            used = disk.start_free - free
            if self._floor and free < self._floor and used > FLOOR_SLACK_BYTES:
                return (f"the disk holding {disk.where} fell below "
                        f"sandbox_min_free_disk_mb ({self._floor_mb:,} MB): "
                        f"{_mb(free)} free, {_mb(used)} used since the "
                        f"command started")
            if self._growth and used > self._growth:
                return (f"it used {_mb(used)} of the disk holding "
                        f"{disk.where} since it started, more than "
                        f"sandbox_max_disk_growth_mb "
                        f"({self._growth_mb:,} MB)")
            if (self._floor and inodes is not None
                    and disk.start_inodes is not None):
                taken = disk.start_inodes - inodes
                if inodes < disk.inode_floor and taken > INODE_SLACK:
                    return (f"the disk holding {disk.where} fell below 1% "
                            f"of its inodes free: {inodes:,} left, "
                            f"{taken:,} used since the command started")
        return None


def _candidates(workspace_dir: str) -> list[tuple[str, str]]:
    places = [("the workspace", workspace_dir),
              ("your home folder", os.path.expanduser("~"))]
    if os.name != "nt":
        places.append(("/", "/"))
    return places


def start(workspace_dir: str) -> Optional[DiskGuard]:
    """The guard for a command about to run in *workspace_dir*, or None when
    both watched bounds are off. Read BEFORE the command starts: the
    baseline is the disks as they were before it wrote anything.

    Each disk is watched once, under the first name that reaches it, so a
    workspace in the home folder is one disk and not two. A place that
    cannot be read is left out rather than stopping the command."""
    bounds = posture.current().disk_bounds
    if bounds.min_free_mb <= 0 and bounds.max_growth_mb <= 0:
        return None
    disks: list[_Disk] = []
    seen: set = set()
    for where, path in _candidates(workspace_dir):
        try:
            device = _stat(path).st_dev
            free, inodes, total = _measure(path)
        except OSError:
            continue
        if device in seen:
            continue
        seen.add(device)
        floor = (max(1, int(total * INODE_FLOOR_FRACTION))
                 if total is not None else 0)
        disks.append(_Disk(where=where, path=path, start_free=free,
                           start_inodes=inodes, inode_floor=floor))
    if not disks:
        return None
    return DiskGuard(disks, bounds.min_free_mb, bounds.max_growth_mb)


class Watch:
    """A one-shot command's watcher: a thread that reads *guard* every
    POLL_S until `close`, and on the first breach calls *stop* once and
    keeps the reason. No thread at all when *guard* is None.

    *stop* is the route's own stop -- the container's `kill`, the host
    fallback's process-group reclaim, the WSL process's kill -- so a
    command stopped for its disk is stopped exactly as one stopped for its
    timeout is. It must not wait on `close`, which joins this thread.
    """

    def __init__(self, guard: Optional[DiskGuard],
                 stop: Callable[[], None]) -> None:
        self.reason: Optional[str] = None
        self._guard = guard
        self._stop = stop
        self._done = threading.Event()
        self._thread: Optional[threading.Thread] = None
        if guard is not None:
            self._thread = threading.Thread(
                target=self._run, name="disk-guard", daemon=True)
            self._thread.start()

    def _run(self) -> None:
        while not self._done.wait(POLL_S):
            reason = self._guard.check()
            if reason is None:
                continue
            self.reason = reason
            logger.warning("Stopping a command: %s", reason)
            try:
                self._stop()
            except Exception:  # noqa: BLE001 - the stop is best effort; the
                # timeout still bounds the command
                logger.warning("Could not stop the command for its disk",
                               exc_info=True)
            return

    def close(self) -> Optional[str]:
        """End the watching and say why the command was stopped, or None.
        Idempotent."""
        self._done.set()
        if self._thread is not None:
            self._thread.join(timeout=15)
        return self.reason


def stopped_note(reason: str) -> str:
    """The line a stopped one-shot command's stderr ends with."""
    return f"The harness stopped this command: {reason}."


def note_stop(result: dict, reason: Optional[str]) -> dict:
    """*result* as a one-shot route returns it, marked stopped when
    *reason* is set: return code -1, as the timeout's is, and the reason
    as the last line of stderr."""
    if not reason:
        return result
    stderr = result.get("stderr") or ""
    result["stderr"] = (stderr + ("\n" if stderr else "")
                        + stopped_note(reason))
    result["return_code"] = -1
    return result
