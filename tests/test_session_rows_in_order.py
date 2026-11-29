"""
ROADMAP_v3 §121: the session sidebar shows the newest state (SN1), and a
failed start is kept like any finished session (SN2).

SN1. Every change to the session table takes its snapshot under the
manager's lock and posts it after letting go, so two threads that change
things one after the other could post in the other order -- and the sidebar
replaces itself with whatever it was handed last. Measured before §121: a
background subagent that ended at once was left showing "running" in 200 of
200 starts, one that named its thread at once lost it from its posted row in
300 of 300, and a shell start lost the same race whenever the window between
its snapshot and its post was widened.

THE WINDOW IS WIDENED HERE THROUGH A CALL THE OLD CODE MAKES TOO --
`Thread.start`, which every start calls between taking its snapshot and
posting it -- so these fail on the code before §121 by losing the race, not
by missing a name. The race itself fits inside one GIL quantum, so without
the hold it shows only some of the time.

SN2. `start()`'s failure path set FAILED and never pruned, so a run of
starts that raised (no container runtime) kept every row: thirty failed
starts held thirty, and `shell_sessions` listed all of them, until an
ordinary finish pruned back to `_FINISHED_KEPT`.
"""

import threading
import time
import types

import pytest

import config
from core import shell_sessions as ss
from core.cancel import CancelToken
from tests.conftest import FakeSessionProcess
from tests.test_session_display import _bare_app
from tui.app import SessionRowsChanged, VenastineApp

WAIT = 5.0
THREAD = "t1"


@pytest.fixture(autouse=True)
def _limits(monkeypatch):
    monkeypatch.setattr(config, "SHELL_SESSION_TIMEOUT_CAP_S", 3600)
    monkeypatch.setattr(config, "SHELL_SESSION_MAX_LIVE", 4)
    monkeypatch.setattr(config, "SHELL_SESSION_MAX_CONSECUTIVE_WAKES", 10)
    monkeypatch.setattr(config, "SHELL_SESSION_OUTPUT_HEAD_CHARS", 10_000)
    monkeypatch.setattr(config, "SHELL_SESSION_OUTPUT_TAIL_CHARS", 10_000)
    monkeypatch.setattr(config, "TEARDOWN_BUDGET_S", 5)


class Clock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


@pytest.fixture
def clock():
    return Clock()


def _soon(predicate, timeout=WAIT):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.005)
    return bool(predicate())


def _start(manager, owner=THREAD, command="pytest"):
    with ss.consuming():
        return manager.start(kind=ss.KIND_BACKGROUND, command=command,
                             profile=None, docker_available=True,
                             requested_timeout_s=600, owner_thread=owner,
                             workspace_dir="/ws", call_id="c1",
                             rationale="because")


def _start_subagent(manager, run, thread_wait_s=0.05):
    with ss.consuming():
        return manager.start_subagent(
            task="t", agent="worker", owner_thread=THREAD, call_id="c1",
            run=run, cancel=CancelToken(), thread_wait_s=thread_wait_s)


def _exited_already(command, workspace_dir, **kwargs):
    """A backend whose process has finished before `start` gets it back."""
    process = FakeSessionProcess()
    process.exit(0)
    return process


def _broken(command, workspace_dir, **kwargs):
    raise OSError("no container runtime")


class _Recorder(ss.SessionActivity):
    """A sink that keeps every set it is handed, with its number."""

    def __init__(self):
        self.sets = []
        self._lock = threading.Lock()

    def changed(self, rows):
        with self._lock:
            self.sets.append((getattr(rows, "generation", None),
                              [(r.id, r.state, r.child_thread) for r in rows]))

    def last(self):
        with self._lock:
            return self.sets[-1][1] if self.sets else None

    def saw(self, wanted):
        with self._lock:
            return any(wanted in rows for _, rows in self.sets)

    def saw_state(self, session_id, state):
        with self._lock:
            return any((i, s) == (session_id, state)
                       for _, rows in self.sets for i, s, _c in rows)


def _hold_start(monkeypatch, name, until):
    """core/shell_sessions.py's `threading`, except that starting the thread
    called `name` holds the STARTING thread until `until()` is true.

    That is the window between a start's snapshot and its post, made as
    long as it takes the session's own thread to post first. Returns the
    list each hold appends whether it ended by `until` rather than the
    bound, so a test can tell "the race was set up" from "it never was"."""
    held = []

    class Thread(threading.Thread):
        def start(self):
            super().start()
            if self.name == name:
                held.append(_soon(until))

    proxy = types.SimpleNamespace(**{key: getattr(threading, key)
                                     for key in dir(threading)
                                     if not key.startswith("__")})
    proxy.Thread = Thread
    monkeypatch.setattr(ss, "threading", proxy)
    return held


# ---------------------------------------------------------------------------
# ---- SN1, in the manager ---------------------------------------------------
# ---------------------------------------------------------------------------


class TestTheNewestSnapshotWins:

    def test_a_shell_that_ends_before_its_start_posts_is_not_left_running(
            self, monkeypatch):
        """The review's case. The supervisor finishes the session and
        posts "exited" while `start` still holds its "running" set."""
        manager = ss.SessionManager(starter=_exited_already, poll_s=0.01)
        sink = _Recorder()
        manager.set_sink(sink)
        held = _hold_start(monkeypatch, "shell-session-s1",
                           lambda: sink.saw_state("s1", ss.EXITED))
        _start(manager)
        assert held == [True], "the session did not finish inside the hold"
        assert sink.last() == [("s1", ss.EXITED, "")], (
            f"the sidebar was left with {sink.last()}, an older set than "
            f"the one it had")

    def test_a_subagent_that_ends_at_once_is_not_left_running(
            self, monkeypatch):
        """Unheld, this lost 200 of 200 before §121: the child returns
        inside the quantum `Thread.start` gives it."""
        manager = ss.SessionManager(poll_s=0.01)
        sink = _Recorder()
        manager.set_sink(sink)
        held = _hold_start(monkeypatch, "subagent-session-a1-supervisor",
                           lambda: sink.saw_state("a1", ss.EXITED))
        _start_subagent(manager, lambda on_thread: "done")
        assert held == [True]
        assert sink.last() == [("a1", ss.EXITED, "")]

    def test_a_running_subagent_keeps_its_thread_on_its_row(
            self, monkeypatch):
        """`on_thread` posts the child's thread from the child; the start's
        own set, taken before the child existed, must not land on top."""
        manager = ss.SessionManager(poll_s=0.01)
        sink = _Recorder()
        manager.set_sink(sink)
        release = threading.Event()

        def run(on_thread):
            on_thread("child-1")
            release.wait(WAIT)
            return "done"

        held = _hold_start(monkeypatch, "subagent-session-a1",
                           lambda: sink.saw(("a1", ss.RUNNING, "child-1")))
        try:
            _start_subagent(manager, run, thread_wait_s=WAIT)
            assert held == [True]
            assert sink.last() == [("a1", ss.RUNNING, "child-1")]
        finally:
            release.set()
            assert _soon(lambda: manager.row("a1").state == ss.EXITED)

    def test_an_older_set_is_dropped_not_delivered(self, session_starter):
        """The mechanism, with nothing racing: two sets taken in order and
        posted in the other order reach the sink as the newer one alone."""
        manager = ss.SessionManager(starter=session_starter, poll_s=0.01)
        sink = _Recorder()
        manager.set_sink(sink)
        _start(manager)
        with manager._lock:
            older = manager._snapshot_locked()
        with manager._lock:
            newer = manager._snapshot_locked()
        before = len(sink.sets)
        manager._post(newer)
        manager._post(older)
        assert [g for g, _ in sink.sets[before:]] == [newer.generation]
        session_starter.started[0]["process"].exit(0)
        assert _soon(lambda: manager.row("s1").state == ss.EXITED)

    def test_the_sink_is_called_one_at_a_time(self, session_starter):
        """Held across the call, not only the check: two posters that both
        passed a check made under a lock could still reach the sink in the
        other order. A sink that is slow shows it -- the second poster
        waits, and arrives second."""
        manager = ss.SessionManager(starter=session_starter, poll_s=0.01)
        entered = threading.Event()
        inside = []
        most = []
        seen = []
        guard = threading.Lock()

        class Slow(ss.SessionActivity):
            def changed(self, rows):
                with guard:
                    inside.append(1)
                    most.append(len(inside))
                if not entered.is_set():
                    entered.set()
                    time.sleep(0.3)
                with guard:
                    inside.pop()
                    seen.append(rows.generation)

        manager.set_sink(Slow())
        first = threading.Thread(target=manager.note_user_input, args=("a",))
        first.start()
        assert entered.wait(WAIT)
        second = threading.Thread(target=manager.note_user_input, args=("b",))
        second.start()
        first.join(WAIT)
        second.join(WAIT)
        assert max(most) == 1, "the sink was entered by two posters at once"
        assert len(seen) == 2 and seen[0] < seen[1]

    def test_rows_is_numbered_after_every_set_already_posted(
            self, session_starter):
        """`rows()` is how a shell seeds its panel, so it carries a number
        a later post will beat and an earlier one will not."""
        manager = ss.SessionManager(starter=session_starter, poll_s=0.01)
        sink = _Recorder()
        manager.set_sink(sink)
        _start(manager)
        posted = sink.sets[-1][0]
        assert manager.rows().generation > posted
        session_starter.started[0]["process"].exit(0)
        assert _soon(lambda: sink.saw_state("s1", ss.EXITED))
        assert sink.sets[-1][0] > posted

    def test_numbers_keep_growing_across_managers(self, session_starter):
        """One counter for every manager: a shell that drew one manager's
        rows is still handed a second one's (tests swap the singleton)."""
        first = ss.SessionManager(starter=session_starter, poll_s=0.01)
        last_of_first = first.rows().generation
        second = ss.SessionManager(starter=session_starter, poll_s=0.01)
        assert second.rows().generation > last_of_first

    def test_a_raising_sink_still_gets_the_next_set(self, session_starter):
        """Control: a raise is contained, as before §121, and the number it
        was handed still counts as delivered."""
        manager = ss.SessionManager(starter=session_starter, poll_s=0.01)
        calls = []

        class Flaky(ss.SessionActivity):
            def changed(self, rows):
                calls.append([r.state for r in rows])
                if len(calls) == 1:
                    raise RuntimeError("display fell over")

        manager.set_sink(Flaky())
        _start(manager)
        session_starter.started[0]["process"].exit(0)
        assert _soon(lambda: [ss.EXITED] in calls)

    def test_a_sink_that_posts_from_inside_changed_does_not_deadlock(
            self, session_starter):
        """Control, and the reason the post lock is reentrant: a sink that
        does something which posts reaches `_post` again on its own
        thread."""
        manager = ss.SessionManager(starter=session_starter, poll_s=0.01)
        calls = []

        class Echo(ss.SessionActivity):
            def changed(self, rows):
                calls.append(len(calls))
                if len(calls) == 1:
                    manager.note_user_input("other")

        manager.set_sink(Echo())
        worker = threading.Thread(target=_start, args=(manager,), daemon=True)
        worker.start()
        worker.join(WAIT)
        assert not worker.is_alive(), "a sink that posts deadlocked the start"
        assert len(calls) == 2


# ---------------------------------------------------------------------------
# ---- SN1, where the sidebar draws -------------------------------------------
# ---------------------------------------------------------------------------


@pytest.fixture
def manager(session_starter, monkeypatch):
    """The process's manager, replaced, as tests/test_session_tui.py does."""
    replacement = ss.SessionManager(starter=session_starter, poll_s=0.01)
    monkeypatch.setattr(ss, "sessions", replacement)
    return replacement


class TestTheSidebarDrawsTheNewest:

    @pytest.mark.asyncio
    async def test_a_set_handled_out_of_order_is_not_drawn(
            self, manager, session_starter):
        """The reason the panel compares the numbers as well as the
        manager. The manager hands its sets over in order, but this app's
        queue does not keep it: a message posted on the UI thread is
        handled before ones other threads posted first, and
        `note_user_input` posts from the UI thread. In a real app: a start
        and a finish posted from their own threads, then a newer set posted
        here, all handled at the next pause."""
        app = VenastineApp("ANTHROPIC", "test-model", {})
        async with app.run_test() as pilot:
            panel = app._session_panel
            drawn = []
            real_show = panel.show

            def show(rows):
                drawn.append([row.get("status", "running") for row in rows])
                real_show(rows)

            panel.show = show
            posted = []
            sink = app._session_sink
            real_changed = sink.changed

            def changed(rows):
                posted.append(rows)
                real_changed(rows)

            sink.changed = changed
            worker = threading.Thread(target=_start, args=(manager, "tui"))
            worker.start()
            worker.join(WAIT)
            session_starter.started[0]["process"].exit(0)
            # Blocking this thread is the point: the event loop does not
            # run, so both posts above stay queued behind the next one.
            assert _soon(lambda: len(posted) >= 2)
            manager.note_user_input("tui")
            await pilot.pause()
            await pilot.pause()
            assert drawn and drawn[-1] == ["done"]
            first_done = drawn.index(["done"])
            assert ["running"] not in drawn[first_done:], (
                f"the panel drew {drawn}: an older set after a newer one")
            assert not panel.running()

    def test_the_mount_seed_is_not_drawn_over_by_an_older_set(
            self, session_starter):
        """A set taken before the seed and handled after it is the mount's
        case of the same race."""
        app = _bare_app()
        manager = ss.SessionManager(starter=session_starter, poll_s=0.01)
        _start(manager)
        older = manager.rows()
        session_starter.started[0]["process"].exit(0)
        assert _soon(lambda: manager.row("s1").state == ss.EXITED)
        app.refresh_session_panel(manager.rows())
        app.on_session_rows_changed(SessionRowsChanged(older))
        shown = app._session_panel_widget.show.call_args[0][0]
        assert [row["status"] for row in shown] == ["done"]

    def test_an_older_set_changes_nothing_else(self, session_starter):
        """Not the view, the poll or the bindings either: the newer set
        that was drawn has already brought them up to date."""
        app = _bare_app()
        manager = ss.SessionManager(starter=session_starter, poll_s=0.01)
        _start(manager)
        older = manager.rows()
        newer = manager.rows()
        app.on_session_rows_changed(SessionRowsChanged(newer))
        assert app.refresh_bindings.call_count == 1
        app.on_session_rows_changed(SessionRowsChanged(older))
        assert app.refresh_bindings.call_count == 1
        assert app._session_panel_widget.show.call_count == 1
        session_starter.started[0]["process"].exit(0)

    def test_a_set_with_no_number_is_drawn(self, session_starter):
        """Control: rows built by hand carry no number and are drawn, as
        every set was before §121."""
        app = _bare_app()
        manager = ss.SessionManager(starter=session_starter, poll_s=0.01)
        _start(manager)
        app.on_session_rows_changed(SessionRowsChanged(list(manager.rows())))
        app.on_session_rows_changed(SessionRowsChanged(list(manager.rows())))
        assert app._session_panel_widget.show.call_count == 2
        session_starter.started[0]["process"].exit(0)


# ---------------------------------------------------------------------------
# ---- SN2 ----------------------------------------------------------------------
# ---------------------------------------------------------------------------


class TestAFailedStartIsKeptLikeAnyFinish:

    def test_thirty_failed_starts_keep_the_newest_twenty(self, clock):
        """The review's case: Docker not running, and the agent tries
        again."""
        manager = ss.SessionManager(starter=_broken, clock=clock, poll_s=0.01)
        for i in range(30):
            clock.now += 1
            with pytest.raises(OSError):
                _start(manager, command=f"c{i}")
        kept = ss._FINISHED_KEPT
        assert [row.command for row in manager.rows()] == [
            f"c{i}" for i in range(30 - kept, 30)]
        assert len(manager.list_for(THREAD)) == kept

    def test_failed_and_finished_sessions_share_the_rows_kept(
            self, clock, session_starter):
        """One budget for both, oldest out first, whichever way each
        ended."""
        def starter(command, workspace_dir, **kwargs):
            if command.startswith("bad"):
                raise OSError("no container runtime")
            return session_starter(command, workspace_dir, **kwargs)

        manager = ss.SessionManager(starter=starter, clock=clock, poll_s=0.01)
        for i in range(15):
            clock.now += 1
            _start(manager, command=f"good{i}")
            session_starter.started[-1]["process"].exit(0)
            sid = f"s{i + 1}"
            assert _soon(lambda: manager.row(sid).state == ss.EXITED)
        for i in range(10):
            clock.now += 1
            with pytest.raises(OSError):
                _start(manager, command=f"bad{i}")
        commands = [row.command for row in manager.rows()]
        assert len(commands) == ss._FINISHED_KEPT
        assert commands == ([f"good{i}" for i in range(5, 15)]
                            + [f"bad{i}" for i in range(10)])

    def test_pruning_never_drops_a_running_session(
            self, clock, session_starter, monkeypatch):
        """Four running, and a fifth slot for the starts that fail."""
        monkeypatch.setattr(config, "SHELL_SESSION_MAX_LIVE", 5)

        def starter(command, workspace_dir, **kwargs):
            if command.startswith("bad"):
                raise OSError("no container runtime")
            return session_starter(command, workspace_dir, **kwargs)

        manager = ss.SessionManager(starter=starter, clock=clock, poll_s=0.01)
        for i in range(4):
            _start(manager, command=f"live{i}")
        for i in range(25):
            clock.now += 1
            with pytest.raises(OSError):
                _start(manager, command=f"bad{i}")
        rows = manager.rows()
        assert [r.command for r in rows if r.state == ss.RUNNING] == [
            f"live{i}" for i in range(4)]
        assert len([r for r in rows if r.state == ss.FAILED]) == \
            ss._FINISHED_KEPT
        for entry in session_starter.started:
            entry["process"].exit(0)

    def test_a_failed_start_is_still_posted_as_failed(self, clock):
        """Control: what the sidebar is told is unchanged -- the row, marked
        failed (SS14)."""
        manager = ss.SessionManager(starter=_broken, clock=clock, poll_s=0.01)
        sink = _Recorder()
        manager.set_sink(sink)
        with pytest.raises(OSError):
            _start(manager)
        assert sink.last() == [("s1", ss.FAILED, "")]
