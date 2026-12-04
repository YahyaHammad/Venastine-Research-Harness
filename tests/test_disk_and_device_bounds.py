"""
ROADMAP_v3 §140: a device node, a file capability, a nested repository's
hooks and a full disk -- what a command in the sandbox could still leave
on this machine (CD1-CD6).

CD1 `sandbox_drop_mknod_setfcap` ships ON: `--cap-drop MKNOD --cap-drop
    SETFCAP` on every container, not beside `--cap-drop ALL`, and the badge
    says when it is off;
CD2 every nested repository's `.git` is mounted read-only too, under
    `allow_git_writes`, within a bounded search;
CD3 `sandbox_min_free_disk_mb` ships at 1024: a command is stopped once a
    disk it writes to falls below it, or below 1% of its inodes, having
    lost space since the command started;
CD4 `sandbox_max_disk_growth_mb` ships off: a command is stopped once a
    disk has lost more than it since the command started;
CD5 `sandbox_max_file_mb` ships off: `--ulimit fsize` in the container and
    RLIMIT_FSIZE on the host fallback;
CD6 the four are authority keys, bound once into the frozen posture.

No container runs here: the disks are stand-ins, and the routes' own stops
are watched through the processes they start.
"""

import dataclasses
import os
import subprocess  # nosec B404 - the RLIMIT_FSIZE tests read the limit a child Python was started under
import sys
import threading
import time
from types import SimpleNamespace

import pytest

import config
import config_edit
import config_schema
from core import config_loader
from core import session_wake as sw
from core import shell_sessions as ss
from security import disk_guard, posture, protected_paths, sandbox
from security.capability import CommandProfile
from security.posture import ContainerHardening, DiskBounds
from tests.conftest import set_posture

MB = disk_guard.MB
WAIT = 10.0

KEYS = ("sandbox_drop_mknod_setfcap", "sandbox_min_free_disk_mb",
        "sandbox_max_disk_growth_mb", "sandbox_max_file_mb")

SHAPES = {
    "one-shot": {},
    "session": {"session_timeout_s": 600},
    "interactive": {"session_timeout_s": 600,
                    "prompt_token": "VEN0123abcd>"},
}


def _argv(workspace, runtime=sandbox.DOCKER, **kwargs):
    return sandbox._docker_argv("ls", str(workspace), False, False, runtime,
                                "n", **kwargs)


def _options(argv):
    return argv[:argv.index(config.SANDBOX_DOCKER_IMAGE)]


def _has(argv, *flags):
    options = _options(argv)
    width = len(flags)
    return any(tuple(options[i:i + width]) == flags
               for i in range(len(options) - width + 1))


def _bounds(monkeypatch, **fields):
    set_posture(monkeypatch, disk_bounds=DiskBounds(**fields))


def _until(predicate, timeout=WAIT):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.01)
    return predicate()


# ===========================================================================
# ---- CD1: MKNOD and SETFCAP dropped -------------------------------------------
# ===========================================================================

class TestMknodAndSetfcapAreDropped:

    def test_the_shipped_value_is_on(self):
        assert config.SANDBOX_DROP_MKNOD_SETFCAP is True
        assert ContainerHardening().drop_mknod_setfcap is True
        assert posture._from_config().container_hardening == \
            ContainerHardening()

    @pytest.mark.parametrize("shape", sorted(SHAPES))
    def test_every_container_shape_drops_both(self, tmp_path, shape):
        """The test process's posture is the shipped one: this is the argv
        an unchanged install builds."""
        argv = _argv(tmp_path, **SHAPES[shape])
        assert _has(argv, "--cap-drop", "MKNOD", "--cap-drop", "SETFCAP")

    @pytest.mark.parametrize("runtime", [sandbox.DOCKER, sandbox.PODMAN])
    def test_both_runtimes_get_the_same_flags(self, tmp_path, runtime):
        assert _has(_argv(tmp_path, runtime),
                    "--cap-drop", "MKNOD", "--cap-drop", "SETFCAP")

    def test_beside_all_only_all_is_dropped(self, monkeypatch):
        """ALL already drops both; naming them again is a second flag for
        one decision."""
        set_posture(monkeypatch, container_hardening=ContainerHardening(
            drop_capabilities=True))
        assert sandbox._hardening_flags(sandbox.DOCKER) == [
            "--security-opt", "no-new-privileges", "--cap-drop", "ALL"]

    def test_off_leaves_both_in(self, tmp_path, monkeypatch):
        set_posture(monkeypatch, container_hardening=ContainerHardening(
            drop_mknod_setfcap=False))
        options = _options(_argv(tmp_path))
        assert "MKNOD" not in options and "SETFCAP" not in options
        assert "--cap-drop" not in options

    def test_off_is_on_the_badge(self, monkeypatch):
        set_posture(monkeypatch, container_hardening=ContainerHardening(
            drop_mknod_setfcap=False))
        reasons = dict(posture.current().unsafe_reasons())
        assert "sandbox_drop_mknod_setfcap is off" in reasons[
            "mknod/setfcap kept"]
        assert len("mknod/setfcap kept") <= 20

    def test_off_beside_all_is_not_a_weakening(self, monkeypatch):
        set_posture(monkeypatch, container_hardening=ContainerHardening(
            drop_mknod_setfcap=False, drop_capabilities=True))
        assert posture.current().unsafe_reasons() == []

    def test_on_says_nothing(self):
        assert "mknod/setfcap kept" not in dict(
            posture.current().unsafe_reasons())


# ===========================================================================
# ---- CD2: nested repositories ----------------------------------------------------
# ===========================================================================

def _repo(root, relative, kind="dir"):
    folder = root.joinpath(*relative.split("/"))
    folder.mkdir(parents=True, exist_ok=True)
    git = folder / ".git"
    if kind == "dir":
        (git / "hooks").mkdir(parents=True)
    else:
        git.write_text("gitdir: ../.git/modules/x\n")
    return os.path.realpath(str(git))


def _nested(root):
    return protected_paths.nested_git_dirs(os.path.realpath(str(root)))


class TestNestedRepositories:

    def test_one_at_each_depth_up_to_three_is_found(self, tmp_path):
        found = [_repo(tmp_path, "a"), _repo(tmp_path, "b/c"),
                 _repo(tmp_path, "d/e/f")]
        assert _nested(tmp_path) == sorted(found)

    def test_one_four_deep_is_not(self, tmp_path):
        _repo(tmp_path, "a/b/c/d")
        assert protected_paths.NESTED_GIT_DEPTH == 3
        assert _nested(tmp_path) == []

    def test_the_workspace_own_git_is_not_one_of_them(self, tmp_path):
        (tmp_path / ".git" / "hooks").mkdir(parents=True)
        (tmp_path / ".git" / "inner" / ".git").mkdir(parents=True)
        assert _nested(tmp_path) == []

    def test_a_worktree_or_submodule_git_file_is_found(self, tmp_path):
        """A `.git` FILE names the real git directory; rewriting its one
        line sends git anywhere, so it is mounted read-only too."""
        found = _repo(tmp_path, "sub", kind="file")
        assert _nested(tmp_path) == [found]

    @pytest.mark.parametrize("skipped", sorted(protected_paths.NESTED_GIT_SKIP
                                               - {".git"}))
    def test_package_and_cache_folders_are_not_entered(self, tmp_path,
                                                       skipped):
        _repo(tmp_path, f"{skipped}/pkg")
        assert _nested(tmp_path) == []

    def test_a_skipped_name_in_another_case_is_skipped(self, tmp_path):
        _repo(tmp_path, "Node_Modules/pkg")
        assert _nested(tmp_path) == []

    def test_a_linked_folder_is_not_followed(self, tmp_path):
        outside = tmp_path / "outside"
        _repo(outside, "elsewhere")
        workspace = tmp_path / "ws"
        workspace.mkdir()
        try:
            (workspace / "link").symlink_to(outside / "elsewhere",
                                            target_is_directory=True)
        except OSError:
            pytest.skip("this host cannot make a directory symlink")
        assert _nested(workspace) == []

    def test_a_link_back_into_the_workspace_is_not_followed(self, tmp_path):
        """A link inside the workspace would pass the resolved-path check,
        so the walk's own rule is what keeps a loop from finding each
        repository again under every name it has."""
        found = _repo(tmp_path, "a")
        try:
            (tmp_path / "loop").symlink_to(tmp_path, target_is_directory=True)
        except OSError:
            pytest.skip("this host cannot make a directory symlink")
        assert _nested(tmp_path) == [found]

    def test_a_git_linked_to_a_folder_inside_is_not_mounted(self, tmp_path):
        """Nothing reached through a link, even one that stays inside."""
        store = tmp_path / "store" / "real-git"
        (store / "hooks").mkdir(parents=True)
        (tmp_path / "lib").mkdir()
        try:
            (tmp_path / "lib" / ".git").symlink_to(store,
                                                   target_is_directory=True)
        except OSError:
            pytest.skip("this host cannot make a directory symlink")
        assert _nested(tmp_path) == []

    def test_a_linked_git_is_not_mounted(self, tmp_path):
        target = tmp_path / "real-git"
        (target / "hooks").mkdir(parents=True)
        workspace = tmp_path / "ws"
        (workspace / "lib").mkdir(parents=True)
        try:
            (workspace / "lib" / ".git").symlink_to(target,
                                                    target_is_directory=True)
        except OSError:
            pytest.skip("this host cannot make a directory symlink")
        assert _nested(workspace) == []

    def test_a_git_whose_real_path_leaves_is_not_mounted(self, tmp_path,
                                                         monkeypatch):
        """The walk follows no link, but a folder can become one between
        the walk reading it and its `.git` being resolved: what is checked
        is the resolved path."""
        workspace = tmp_path / "ws"
        _repo(workspace, "lib")
        resolve = os.path.realpath
        moved = os.path.join(resolve(str(tmp_path)), "elsewhere", ".git")
        tail = os.path.join("lib", ".git")
        monkeypatch.setattr(
            protected_paths.os.path, "realpath",
            lambda p, **k: moved if str(p).endswith(tail) else resolve(p))
        assert _nested(workspace) == []

    def test_the_search_stops_at_its_entry_budget(self, tmp_path,
                                                  monkeypatch):
        for name in "abcdefgh":
            (tmp_path / name).mkdir()
        _repo(tmp_path, "zz")
        monkeypatch.setattr(protected_paths, "NESTED_GIT_SCAN_ENTRIES", 4)
        assert _nested(tmp_path) == []

    def test_the_mounts_are_read_only_at_their_place(self, tmp_path):
        real_ws = os.path.realpath(str(tmp_path))
        found = _repo(tmp_path, "vendor/lib")
        assert protected_paths.nested_git_readonly_mounts(real_ws) == [
            "-v", f"{found}:/workspace/vendor/lib/.git:ro"]

    def test_at_most_the_cap_are_mounted(self, tmp_path, monkeypatch):
        for name in "abcde":
            _repo(tmp_path, name)
        monkeypatch.setattr(protected_paths, "MAX_NESTED_GIT_MOUNTS", 3)
        args = protected_paths.nested_git_readonly_mounts(
            os.path.realpath(str(tmp_path)))
        assert len(args) == 6
        assert [a.split(":/workspace/")[1] for a in args[1::2]] == [
            "a/.git:ro", "b/.git:ro", "c/.git:ro"]

    @pytest.mark.skipif(os.name == "nt", reason="a colon cannot be in a "
                        "Windows file name")
    def test_a_path_with_a_colon_is_left_out(self, tmp_path):
        _repo(tmp_path, "we:ird")
        found = _repo(tmp_path, "plain")
        assert protected_paths.nested_git_readonly_mounts(
            os.path.realpath(str(tmp_path))) == [
            "-v", f"{found}:/workspace/plain/.git:ro"]

    @pytest.mark.parametrize("shape", sorted(SHAPES))
    def test_every_container_shape_carries_them(self, tmp_path, shape):
        found = _repo(tmp_path, "vendor/lib")
        assert _has(_argv(tmp_path, **SHAPES[shape]),
                    "-v", f"{found}:/workspace/vendor/lib/.git:ro")

    def test_allow_git_writes_mounts_none(self, tmp_path, monkeypatch):
        found = _repo(tmp_path, "vendor/lib")
        set_posture(monkeypatch, allow_git_writes=True)
        assert f"{found}:/workspace/vendor/lib/.git:ro" not in \
            _argv(tmp_path)


# ===========================================================================
# ---- CD3, CD4: the watched bounds ------------------------------------------------
# ===========================================================================

class Disks:
    """Stand-in disks: each place maps to a device, a free byte count and,
    where the system counts them, inodes."""

    def __init__(self):
        self.device = {}
        self.free = {}
        self.inodes = {}       # place -> (free, total)
        self.broken = set()

    def add(self, place, device, free, inodes=None):
        self.device[place] = device
        self.free[place] = free
        if inodes is not None:
            self.inodes[place] = inodes

    def _check(self, place):
        if place in self.broken or place not in self.device:
            raise OSError(f"cannot read {place}")

    def usage(self, place):
        self._check(place)
        return SimpleNamespace(free=self.free[place])

    def statvfs(self, place):
        self._check(place)
        free, total = self.inodes.get(place, (0, 0))
        return SimpleNamespace(f_favail=free, f_files=total)

    def stat(self, place):
        self._check(place)
        return SimpleNamespace(st_dev=self.device[place])


@pytest.fixture
def disks(monkeypatch):
    fake = Disks()
    monkeypatch.setattr(disk_guard, "_disk_usage", fake.usage)
    monkeypatch.setattr(disk_guard, "_statvfs", fake.statvfs)
    monkeypatch.setattr(disk_guard, "_stat", fake.stat)
    monkeypatch.setattr(disk_guard, "_candidates", lambda ws: [
        ("the workspace", ws), ("your home folder", "HOME"), ("/", "ROOT")])
    return fake


class TestWhichDisks:

    def test_the_places_are_the_workspace_home_and_the_root(self):
        places = disk_guard._candidates("WS")
        assert places[:2] == [("the workspace", "WS"),
                              ("your home folder", os.path.expanduser("~"))]
        if os.name == "nt":
            assert len(places) == 2
        else:
            assert places[2] == ("/", "/")

    def test_one_disk_is_watched_once_under_the_first_name(self, disks):
        disks.add("WS", 1, 50_000 * MB)
        disks.add("HOME", 1, 50_000 * MB)
        disks.add("ROOT", 2, 9_000 * MB)
        guard = disk_guard.start("WS")
        assert [(d.where, d.path) for d in guard.disks] == [
            ("the workspace", "WS"), ("/", "ROOT")]

    def test_a_place_that_cannot_be_read_is_left_out(self, disks):
        disks.add("WS", 1, 50_000 * MB)
        disks.add("ROOT", 2, 9_000 * MB)
        guard = disk_guard.start("WS")
        assert [d.path for d in guard.disks] == ["WS", "ROOT"]

    def test_both_bounds_off_watch_nothing(self, disks, monkeypatch):
        disks.add("WS", 1, 50_000 * MB)
        _bounds(monkeypatch, min_free_mb=0, max_growth_mb=0)
        assert disk_guard.start("WS") is None

    def test_the_growth_bound_alone_still_watches(self, disks, monkeypatch):
        disks.add("WS", 1, 50_000 * MB)
        _bounds(monkeypatch, min_free_mb=0, max_growth_mb=100)
        assert disk_guard.start("WS") is not None

    def test_nothing_readable_watches_nothing(self, disks):
        assert disk_guard.start("WS") is None

    def test_the_inode_floor_is_one_percent_of_the_total(self, disks):
        disks.add("WS", 1, 50_000 * MB, inodes=(900_000, 1_000_000))
        (disk,) = disk_guard.start("WS").disks
        assert disk.inode_floor == 10_000 and disk.start_inodes == 900_000

    def test_a_system_that_does_not_count_inodes_has_no_inode_floor(
            self, disks, monkeypatch):
        disks.add("WS", 1, 50_000 * MB)
        monkeypatch.setattr(disk_guard, "_statvfs", None)
        (disk,) = disk_guard.start("WS").disks
        assert disk.start_inodes is None and disk.inode_floor == 0


class TestTheFloor:

    def test_it_ships_at_a_gigabyte(self):
        assert config.SANDBOX_MIN_FREE_DISK_MB == 1024
        assert DiskBounds().min_free_mb == 1024

    def test_a_disk_falling_below_it_stops_the_command(self, disks):
        disks.add("WS", 1, 5_000 * MB)
        guard = disk_guard.start("WS")
        disks.free["WS"] = 900 * MB
        reason = guard.check()
        assert reason == (
            "the disk holding the workspace fell below "
            "sandbox_min_free_disk_mb (1,024 MB): 900 MB free, 4,100 MB "
            "used since the command started")

    def test_above_it_nothing_stops(self, disks):
        disks.add("WS", 1, 5_000 * MB)
        guard = disk_guard.start("WS")
        disks.free["WS"] = 1_100 * MB
        assert guard.check() is None

    def test_a_disk_already_low_does_not_stop_a_command_that_wrote_little(
            self, disks):
        """Under the floor at the start, a log line is not the reason."""
        disks.add("WS", 1, 500 * MB)
        guard = disk_guard.start("WS")
        disks.free["WS"] = 500 * MB - disk_guard.FLOOR_SLACK_BYTES
        assert guard.check() is None
        disks.free["WS"] -= 1
        assert "fell below" in guard.check()

    def test_any_watched_disk_can_stop_it(self, disks):
        disks.add("WS", 1, 50_000 * MB)
        disks.add("ROOT", 2, 5_000 * MB)
        guard = disk_guard.start("WS")
        disks.free["ROOT"] = 10 * MB
        assert guard.check().startswith("the disk holding / fell below")

    def test_a_disk_unreadable_mid_command_is_skipped(self, disks):
        disks.add("WS", 1, 5_000 * MB)
        guard = disk_guard.start("WS")
        disks.broken.add("WS")
        assert guard.check() is None

    def test_the_inodes_stop_it_too(self, disks):
        disks.add("WS", 1, 50_000 * MB, inodes=(500_000, 1_000_000))
        guard = disk_guard.start("WS")
        disks.inodes["WS"] = (9_999, 1_000_000)
        assert guard.check() == (
            "the disk holding the workspace fell below 1% of its inodes "
            "free: 9,999 left, 490,001 used since the command started")

    def test_inodes_already_low_need_some_taken(self, disks):
        disks.add("WS", 1, 50_000 * MB, inodes=(5_000, 1_000_000))
        guard = disk_guard.start("WS")
        disks.inodes["WS"] = (5_000 - disk_guard.INODE_SLACK, 1_000_000)
        assert guard.check() is None
        disks.inodes["WS"] = (5_000 - disk_guard.INODE_SLACK - 1, 1_000_000)
        assert "inodes" in guard.check()

    def test_the_inodes_are_the_floor_s_and_go_with_it(self, disks,
                                                       monkeypatch):
        _bounds(monkeypatch, min_free_mb=0, max_growth_mb=1_000_000)
        disks.add("WS", 1, 50_000 * MB, inodes=(500_000, 1_000_000))
        guard = disk_guard.start("WS")
        disks.inodes["WS"] = (1, 1_000_000)
        assert guard.check() is None

    def test_zero_turns_it_off(self, disks, monkeypatch):
        _bounds(monkeypatch, min_free_mb=0, max_growth_mb=1_000_000)
        disks.add("WS", 1, 5_000 * MB)
        guard = disk_guard.start("WS")
        disks.free["WS"] = 0
        assert guard.check() is None

    def test_zero_is_on_the_badge(self, monkeypatch):
        _bounds(monkeypatch, min_free_mb=0)
        reasons = dict(posture.current().unsafe_reasons())
        assert "sandbox_min_free_disk_mb is 0" in reasons["no disk floor"]

    def test_on_says_nothing(self):
        assert "no disk floor" not in dict(posture.current().unsafe_reasons())


class TestTheGrowthCap:

    def test_it_ships_off(self):
        assert config.SANDBOX_MAX_DISK_GROWTH_MB == 0
        assert DiskBounds().max_growth_mb == 0

    def test_off_a_large_write_far_above_the_floor_is_not_stopped(
            self, disks):
        disks.add("WS", 1, 500_000 * MB)
        guard = disk_guard.start("WS")
        disks.free["WS"] = 100_000 * MB
        assert guard.check() is None

    def test_on_using_more_than_it_stops_the_command(self, disks,
                                                     monkeypatch):
        _bounds(monkeypatch, max_growth_mb=2_000)
        disks.add("WS", 1, 500_000 * MB)
        guard = disk_guard.start("WS")
        disks.free["WS"] = 498_000 * MB
        assert guard.check() is None
        disks.free["WS"] -= 1
        assert guard.check() == (
            "it used 2,000 MB of the disk holding the workspace since it "
            "started, more than sandbox_max_disk_growth_mb (2,000 MB)")

    def test_a_disk_that_gained_space_is_not_growth(self, disks,
                                                    monkeypatch):
        _bounds(monkeypatch, max_growth_mb=1)
        disks.add("WS", 1, 5_000 * MB)
        guard = disk_guard.start("WS")
        disks.free["WS"] = 9_000 * MB
        assert guard.check() is None


# ===========================================================================
# ---- The watcher, and the routes that stop through it ---------------------------
# ===========================================================================

class Tripwire:
    """A guard that answers None until tripped."""

    poll_s = 0.01

    def __init__(self):
        self.tripped = threading.Event()
        self.checks = 0

    def check(self):
        self.checks += 1
        return "the disk holding the workspace fell below it" \
            if self.tripped.is_set() else None


class TestTheWatch:

    def test_no_guard_no_thread(self):
        watch = disk_guard.Watch(None, lambda: None)
        assert watch._thread is None and watch.close() is None

    def test_a_breach_stops_once_and_is_kept(self, monkeypatch):
        monkeypatch.setattr(disk_guard, "POLL_S", 0.01)
        guard, stops = Tripwire(), []
        watch = disk_guard.Watch(guard, lambda: stops.append(1))
        guard.tripped.set()
        assert _until(lambda: stops)
        time.sleep(0.05)
        assert stops == [1]
        assert watch.close() == "the disk holding the workspace fell below it"
        assert watch.close() == watch.reason

    def test_no_breach_no_stop(self, monkeypatch):
        monkeypatch.setattr(disk_guard, "POLL_S", 0.01)
        guard, stops = Tripwire(), []
        watch = disk_guard.Watch(guard, lambda: stops.append(1))
        assert _until(lambda: guard.checks >= 3)
        assert watch.close() is None and stops == []

    def test_a_stop_that_raises_does_not_escape(self, monkeypatch):
        monkeypatch.setattr(disk_guard, "POLL_S", 0.01)
        guard = Tripwire()
        guard.tripped.set()

        def stop():
            raise OSError("runtime gone")

        watch = disk_guard.Watch(guard, stop)
        assert _until(lambda: watch.reason is not None)
        assert watch.close() is not None

    def test_the_note_marks_the_result(self):
        result = disk_guard.note_stop(
            {"stdout": "x", "stderr": "warn", "return_code": 0}, "why")
        assert result == {"stdout": "x", "return_code": -1,
                          "stderr": "warn\nThe harness stopped this "
                                    "command: why."}
        assert disk_guard.note_stop({"stderr": "", "return_code": 3},
                                    None) == {"stderr": "", "return_code": 3}


@pytest.fixture
def tripped(monkeypatch):
    """Every route's guard is a Tripwire already tripped."""
    monkeypatch.setattr(disk_guard, "POLL_S", 0.01)
    guard = Tripwire()
    guard.tripped.set()
    monkeypatch.setattr(disk_guard, "start", lambda workspace: guard)
    return guard


class _BlockingProcess:
    """A container CLI that runs until its container is killed."""

    def __init__(self, killed):
        self._killed = killed
        self.returncode = None

    def communicate(self, timeout=None):
        assert self._killed.wait(WAIT), "the container was never killed"
        self.returncode = 137
        return "partial", ""

    def kill(self):
        pass

    def wait(self, timeout=None):
        return self.returncode


class TestTheRoutesStopThroughTheirOwnStop:

    def test_the_container_is_killed_by_name(self, tmp_path, monkeypatch,
                                             tripped):
        killed, names = threading.Event(), []

        def kill_container(runtime, name):
            names.append((runtime, name))
            killed.set()

        monkeypatch.setattr(sandbox, "_kill_container", kill_container)
        monkeypatch.setattr(sandbox.subprocess, "Popen",
                            lambda *a, **k: _BlockingProcess(killed))
        result = sandbox._run_docker("dd", str(tmp_path))
        assert names and names[0][0] == "docker"
        assert names[0][1].startswith("sandbox-")
        assert result["return_code"] == -1
        assert result["stdout"] == "partial"
        assert result["stderr"].endswith(
            "The harness stopped this command: the disk holding the "
            "workspace fell below it.")

    def test_the_container_baseline_is_read_before_it_starts(
            self, tmp_path, monkeypatch):
        order = []
        monkeypatch.setattr(disk_guard, "start",
                            lambda ws: order.append("guard"))

        class Done:
            returncode = 0

            def __init__(self, *a, **k):
                order.append("popen")

            def communicate(self, timeout=None):
                return "", ""

        monkeypatch.setattr(sandbox.subprocess, "Popen", Done)
        sandbox._run_docker("ls", str(tmp_path))
        assert order == ["guard", "popen"]

    def test_the_host_fallback_is_reclaimed(self, tmp_path, tripped):
        started = time.monotonic()
        result = sandbox._run_subprocess_fallback(
            "import time; time.sleep(60)", str(tmp_path), sys.executable)
        assert time.monotonic() - started < 30
        assert result["return_code"] == -1
        assert "The harness stopped this command" in result["stderr"]

    def test_the_wsl_process_is_killed(self, tmp_path, tripped):
        started = time.monotonic()
        result = sandbox._run_wsl_process(
            [sys.executable, "-c", "import time; time.sleep(60)"], None,
            tripped)
        assert time.monotonic() - started < 30
        assert result["return_code"] == -1
        assert "The harness stopped this command" in result["stderr"]

    def test_wsl_reads_its_baseline_from_the_workspace(self, tmp_path,
                                                       monkeypatch):
        seen = []
        monkeypatch.setattr(sandbox, "_wsl_workspace", lambda ws: "/mnt/ws")
        monkeypatch.setattr(disk_guard, "start",
                            lambda ws: seen.append(ws) or "GUARD")
        monkeypatch.setattr(sandbox, "_run_wsl_process",
                            lambda args, secret, guard: {"guard": guard})
        assert sandbox._run_wsl("ls", str(tmp_path)) == {"guard": "GUARD"}
        assert seen == [str(tmp_path)]

    def test_a_command_that_ends_first_is_not_marked(self, tmp_path,
                                                     monkeypatch):
        monkeypatch.setattr(disk_guard, "POLL_S", 0.01)
        guard = Tripwire()
        monkeypatch.setattr(disk_guard, "start", lambda workspace: guard)
        result = sandbox._run_subprocess_fallback(
            "print('done')", str(tmp_path), sys.executable)
        assert result["return_code"] == 0
        assert "stopped" not in result["stderr"]


def _profile(tier="SANDBOXED"):
    return CommandProfile(tier=tier, measured=True, escapes_workspace=False,
                          writes=True, runs_code=True, network=False,
                          reason="test")


class TestSessionsCarryTheirGuard:

    @pytest.fixture
    def baselines(self, monkeypatch):
        """Every workspace a disk baseline was read for."""
        read = []
        monkeypatch.setattr(disk_guard, "start",
                            lambda ws: read.append(ws) or ("GUARD", ws))
        return read

    @pytest.fixture
    def started(self, monkeypatch, tmp_path, baselines):

        class Proc:
            pid = 1
            stdout = stdin = None

            def __init__(self, *a, **k):
                pass

        monkeypatch.setattr(sandbox, "_popen_session",
                            lambda *a, **k: Proc())
        monkeypatch.setattr(sandbox, "known_runtime", lambda: sandbox.DOCKER)
        monkeypatch.setattr(sandbox, "_log_image_identity", lambda rt: None)
        return str(tmp_path)

    def test_a_container_session_has_one(self, started, monkeypatch):
        monkeypatch.setattr(sandbox, "_route",
                            lambda *a: sandbox.ROUTE_CONTAINER)
        process = sandbox.start_sandboxed(
            "dd", started, profile=_profile(), docker_available=True,
            timeout_s=60)
        assert process.disk_watch == ("GUARD", started)

    def test_a_host_fallback_session_has_one(self, started, monkeypatch):
        monkeypatch.setattr(sandbox, "_route",
                            lambda *a: sandbox.ROUTE_FALLBACK)
        process = sandbox.start_sandboxed(
            "dd", started, profile=_profile(), docker_available=False,
            timeout_s=60, shell_binary="bash")
        assert process.disk_watch == ("GUARD", started)

    @pytest.mark.parametrize("route", ["ROUTE_HOST_READ", "ROUTE_INERT_HOST"])
    def test_a_read_has_none_and_reads_no_baseline(self, started, baselines,
                                                   monkeypatch, route):
        monkeypatch.setattr(sandbox, "_route",
                            lambda *a: getattr(sandbox, route))
        process = sandbox.start_sandboxed(
            "ls", started, profile=_profile("INERT"), docker_available=True,
            timeout_s=60)
        assert process.disk_watch is None
        assert baselines == []

    def test_an_interactive_shell_has_one(self, started, monkeypatch):
        monkeypatch.setattr(sandbox, "_route",
                            lambda *a, **k: sandbox.ROUTE_CONTAINER)
        process = sandbox.start_interactive(
            started, profile=_profile(), docker_available=True, timeout_s=60,
            prompt_token="VEN0123abcd>")
        assert process.disk_watch == ("GUARD", started)

    def test_the_class_default_is_none(self):
        assert sandbox.SessionProcess.disk_watch is None


class TestTheSupervisorStopsASession:

    @pytest.fixture
    def manager(self, session_starter):
        guard = Tripwire()

        def starter(command, workspace_dir, **kwargs):
            process = session_starter(command, workspace_dir, **kwargs)
            process.disk_watch = guard
            return process

        starter.started = session_starter.started
        manager = ss.SessionManager(starter=starter, poll_s=0.01)
        manager.guard = guard
        return manager

    def _start(self, manager):
        with ss.consuming():
            return manager.start(
                kind=ss.KIND_BACKGROUND, command="dd if=/dev/zero of=x",
                profile=_profile(), docker_available=True,
                requested_timeout_s=600, owner_thread="t1",
                workspace_dir="/ws", call_id="c1", rationale="r")

    def test_a_breach_kills_it_and_says_why(self, manager):
        started = self._start(manager)
        manager.guard.tripped.set()
        assert _until(lambda: manager.row(started["session"]).state
                      not in ss.LIVE_STATES)
        assert manager.row(started["session"]).state == ss.KILLED
        assert _until(lambda: manager.pending("t1"))
        (event,) = manager.take_wake("t1")
        assert event.kill_reason == ss.KILL_DISK
        assert event.kill_detail == \
            "the disk holding the workspace fell below it"
        text, _ = sw.build_wake([event])
        assert ("was stopped by the harness: the disk holding the workspace "
                "fell below it") in text

    def test_no_breach_it_runs_on(self, manager):
        started = self._start(manager)
        assert _until(lambda: manager.guard.checks >= 3)
        assert manager.row(started["session"]).state in ss.LIVE_STATES


# ===========================================================================
# ---- CD5: the file cap ---------------------------------------------------------------
# ===========================================================================

class TestTheFileCap:

    def test_it_ships_off(self, tmp_path):
        assert config.SANDBOX_MAX_FILE_MB == 0
        assert disk_guard.file_limit_bytes() == 0
        assert "--ulimit" not in _argv(tmp_path)

    @pytest.mark.parametrize("shape", sorted(SHAPES))
    def test_on_the_container_gets_it_in_bytes(self, tmp_path, monkeypatch,
                                               shape):
        """Docker reads fsize in bytes: measured, fsize=1048576 is
        `ulimit -f` 1024 (kilobytes) in the container."""
        _bounds(monkeypatch, max_file_mb=3)
        assert _has(_argv(tmp_path, **SHAPES[shape]),
                    "--ulimit", f"fsize={3 * 1024 * 1024}")

    @pytest.mark.parametrize("runtime", [sandbox.DOCKER, sandbox.PODMAN])
    def test_both_runtimes(self, tmp_path, monkeypatch, runtime):
        _bounds(monkeypatch, max_file_mb=1)
        assert _has(_argv(tmp_path, runtime), "--ulimit", "fsize=1048576")

    @pytest.mark.skipif(os.name == "nt", reason="RLIMIT_FSIZE is POSIX's")
    def test_the_host_fallback_sets_rlimit_fsize(self, monkeypatch):
        _bounds(monkeypatch, max_file_mb=2)
        preexec = sandbox._unix_resource_limits()
        probe = subprocess.run(  # nosec B603 - this test's own Python, a fixed argv
            [sys.executable, "-c",
             "import resource; print(resource.getrlimit("
             "resource.RLIMIT_FSIZE))"],
            capture_output=True, text=True, preexec_fn=preexec, timeout=60)
        assert probe.stdout.strip() == str((2 * MB, 2 * MB))

    @pytest.mark.skipif(os.name == "nt", reason="RLIMIT_FSIZE is POSIX's")
    def test_off_the_host_fallback_leaves_it(self):
        import resource
        before = resource.getrlimit(resource.RLIMIT_FSIZE)
        preexec = sandbox._unix_resource_limits()
        probe = subprocess.run(  # nosec B603 - this test's own Python, a fixed argv
            [sys.executable, "-c",
             "import resource; print(resource.getrlimit("
             "resource.RLIMIT_FSIZE))"],
            capture_output=True, text=True, preexec_fn=preexec, timeout=60)
        assert probe.stdout.strip() == str(before)


# ===========================================================================
# ---- CD6: authority keys, bound once ---------------------------------------------
# ===========================================================================

class TestTheyAreAuthority:

    @pytest.mark.parametrize("key", KEYS)
    def test_each_is_an_authority_key_with_its_sentence(self, key):
        assert key in config_schema.HARNESS_AUTHORITY_KEYS
        assert config_edit.authority_key(key) == key
        assert config_edit.AUTHORITY_EFFECT[key].strip()

    @pytest.mark.parametrize("key", KEYS)
    def test_no_environment_variable_sets_one(self, key):
        assert key.upper() not in config_schema.ENV_OVERRIDES

    @pytest.mark.parametrize("key", KEYS)
    def test_no_settings_file_sets_one(self, key):
        with pytest.raises(ValueError, match=key):
            config_loader._validate_settings({key: 1}, "project")

    @pytest.mark.parametrize("key", KEYS)
    def test_a_missing_key_is_an_error_not_a_default(self, key):
        data = dict(config_schema.read_document())
        del data[key]
        with pytest.raises(ValueError, match=key):
            config_schema.validate(data)

    def test_the_flag_wants_a_real_boolean(self):
        data = dict(config_schema.read_document())
        data["sandbox_drop_mknod_setfcap"] = "false"
        with pytest.raises(ValueError, match="sandbox_drop_mknod_setfcap"):
            config_schema.validate(data)

    @pytest.mark.parametrize("key", KEYS[1:])
    @pytest.mark.parametrize("value", [-1, "5", 2.5, True])
    def test_a_bound_wants_a_whole_number_of_zero_or_more(self, key, value):
        data = dict(config_schema.read_document())
        data[key] = value
        with pytest.raises(ValueError, match=key):
            config_schema.validate(data)

    @pytest.mark.parametrize("key,field,value", [
        ("SANDBOX_MIN_FREE_DISK_MB", "min_free_mb", 7),
        ("SANDBOX_MAX_DISK_GROWTH_MB", "max_growth_mb", 8),
        ("SANDBOX_MAX_FILE_MB", "max_file_mb", 9)])
    def test_each_bound_is_read_into_its_own_field(self, monkeypatch, key,
                                                   field, value):
        monkeypatch.setattr(config, key, value)
        assert posture._from_config().disk_bounds == dataclasses.replace(
            DiskBounds(), **{field: value})

    def test_the_flag_is_read_into_its_field(self, monkeypatch):
        monkeypatch.setattr(config, "SANDBOX_DROP_MKNOD_SETFCAP", False)
        assert posture._from_config().container_hardening == \
            ContainerHardening(drop_mknod_setfcap=False)

    def test_the_shipped_bounds_are_the_dataclass_defaults(self):
        assert posture._from_config().disk_bounds == DiskBounds()

    def test_a_config_change_after_bind_moves_nothing(self, tmp_path,
                                                      monkeypatch):
        before = _argv(tmp_path)
        monkeypatch.setattr(config, "SANDBOX_DROP_MKNOD_SETFCAP", False)
        monkeypatch.setattr(config, "SANDBOX_MAX_FILE_MB", 5)
        monkeypatch.setattr(config, "SANDBOX_MIN_FREE_DISK_MB", 0)
        assert _argv(tmp_path) == before
        assert posture.current().disk_bounds == DiskBounds()

    def test_both_are_frozen(self):
        with pytest.raises(dataclasses.FrozenInstanceError):
            posture.current().disk_bounds = DiskBounds(min_free_mb=0)
        with pytest.raises(dataclasses.FrozenInstanceError):
            posture.current().disk_bounds.min_free_mb = 0

    def test_cli_overrides_cannot_name_them_as_fields(self):
        fields = {f.name for f in dataclasses.fields(posture.Posture)}
        assert "disk_bounds" in fields
        assert not set(KEYS) & fields
