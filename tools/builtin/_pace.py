"""
tools/builtin/_pace.py

ROADMAP_v3 §135 (AP1-AP4), batch 310. Requests to one service spaced and
taken one at a time across every thread and every process that shares a pace
directory -- the harness's other windows on this machine, and on a hosted
deployment every visitor's session, which the bridge points at one directory
(`VENASTINE_PACE_DIR`).

WHY, verified against the terms on 2026-12-01: arXiv's API terms of use ask
for "no more than one request every three seconds" and a single connection
at a time, applied to all of the machines under the user's control together.
`arxiv_search` asked as fast as the model called it and retried at once, and
each hosted session is its own process, so nothing kept a deployment under
the limit. A byte meter (§53) does not: it counts what was read, not when.

THE LOCK IS HELD FOR THE WHOLE REQUEST, which is what makes it one connection
at a time; the interval is measured from the END of the last request, which
is the stricter reading. The lock is the operating system's (`fcntl.flock`,
`msvcrt.locking`) on an empty sidecar, as `core/chatgpt_auth.py` holds its
token file, so a process that dies holding it releases it. The time of the
last request is a separate file replaced whole, so a reader never sees half
a number; one that cannot be read counts as no request at all, and a time in
the future (a clock set back) waits at most one interval.

WHAT THIS CANNOT DO: pace two machines. A deployment's sessions share a
directory; two deployments, or an install and a deployment, do not. The
README and the gap register say so.
"""

from __future__ import annotations

import os
import threading
import time
from contextlib import contextmanager

PACE_DIR_ENV = "VENASTINE_PACE_DIR"
# How long a request waits for another process's turn before the tool says
# the service is busy rather than hanging a turn: room for several requests
# ahead of it, each holding the lock for its interval and its own timeout.
PACE_WAIT_S = 60.0
_POLL_S = 0.05

# Read at call time, so a test stands in for them without touching `time`
# for the whole process: wall time, because it is compared across processes;
# a monotonic clock for the wait; and the sleep that waits out the interval.
_clock = time.time
_monotonic = time.monotonic
_sleep = time.sleep


class PaceBusy(Exception):
    """Another thread or process held the turn for longer than the wait."""


def pace_dir() -> str:
    """The directory every process that should be paced together shares:
    `VENASTINE_PACE_DIR`, which a hosted bridge sets for its sessions, else
    `~/.config/venastine/pace`, resolved at call time like every other path
    under it."""
    named = os.environ.get(PACE_DIR_ENV, "").strip()
    if named:
        return named
    return os.path.join(os.path.expanduser("~"), ".config", "venastine", "pace")


if os.name == "nt":
    import msvcrt

    def _try_lock(fd: int) -> bool:
        os.lseek(fd, 0, os.SEEK_SET)
        try:
            msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
        except OSError:
            return False
        return True

    def _unlock(fd: int) -> None:
        os.lseek(fd, 0, os.SEEK_SET)
        msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
else:
    import fcntl

    def _try_lock(fd: int) -> bool:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            return False
        return True

    def _unlock(fd: int) -> None:
        fcntl.flock(fd, fcntl.LOCK_UN)


_THREAD_LOCKS: dict = {}
_THREAD_LOCKS_GUARD = threading.Lock()


def _thread_lock(name: str) -> threading.Lock:
    with _THREAD_LOCKS_GUARD:
        return _THREAD_LOCKS.setdefault(name, threading.Lock())


def _read_last(path: str) -> float:
    try:
        with open(path, encoding="utf-8") as handle:
            return float(handle.read().strip() or 0)
    except (OSError, ValueError):
        return 0.0


def _write_last(path: str, when: float) -> None:
    temporary = f"{path}.{os.getpid()}.{threading.get_ident()}.tmp"
    with open(temporary, "w", encoding="utf-8") as handle:
        handle.write(repr(when))
    os.replace(temporary, path)


def take_turn(name: str, interval_s: float,
              wait_s: float | None = None) -> None:
    """Take `name`'s turn and let it go at once (ROADMAP_v3 §107, OA2).

    Returns no sooner than `interval_s` after the last turn under `name`
    was taken, by any thread or process sharing the pace directory, and
    holds nothing while the caller's request runs: the STARTS are spaced
    and the requests overlap. `paced` holds the turn for the whole request,
    which is arXiv's one-connection rule; this is the owner's choice for
    every other host, so a page that takes thirty seconds does not hold up
    the next request to its site. Raises PaceBusy as `paced` does.
    """
    with paced(name, interval_s, wait_s):
        pass


@contextmanager
def paced(name: str, interval_s: float, wait_s: float | None = None):
    """Hold `name`'s turn for the body: no other thread or process sharing
    the pace directory is inside its own `paced(name, ...)` meanwhile, and
    the body starts at least `interval_s` after the last one ended.

    Raises PaceBusy when the turn is not had within `wait_s` (PACE_WAIT_S
    when None), which counts the waiting for other holders and not the
    interval itself.
    """
    wait_s = PACE_WAIT_S if wait_s is None else wait_s
    directory = pace_dir()
    os.makedirs(directory, mode=0o700, exist_ok=True)
    lock_path = os.path.join(directory, f"{name}.lock")
    last_path = os.path.join(directory, f"{name}.last")
    deadline = _monotonic() + wait_s
    guard = _thread_lock(name)
    if not guard.acquire(timeout=max(0.0, wait_s)):
        raise PaceBusy(name)
    try:
        fd = os.open(lock_path, os.O_RDWR | os.O_CREAT, 0o600)
        try:
            while not _try_lock(fd):
                if _monotonic() >= deadline:
                    raise PaceBusy(name)
                time.sleep(_POLL_S)
            try:
                due = _read_last(last_path) + interval_s - _clock()
                if due > 0:
                    _sleep(min(due, interval_s))
                try:
                    yield
                finally:
                    _write_last(last_path, _clock())
            finally:
                _unlock(fd)
        finally:
            os.close(fd)
    finally:
        guard.release()
