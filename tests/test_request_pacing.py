"""
tests/test_request_pacing.py

ROADMAP_v3 §135 (AP1-AP4), batch 310: arXiv's API asked at most once every
three seconds and one connection at a time, across every thread and process
sharing a pace directory -- this machine's harness windows, or every session
of a hosted deployment.

The conftest's `isolate_request_pacing` gives each test its own directory.
Clocks and sleeps are the module's own hooks (`_pace._clock`, `_sleep`), so
nothing here waits three real seconds; the cross-process test holds the lock
from a second Python for real.
"""

from __future__ import annotations

import os
import subprocess  # nosec B404 - the cross-process test runs a second Python that holds the turn
import sys
import threading
import time
from pathlib import Path

import httpx
import pytest

from tools.builtin import _pace, arxiv

ROOT = Path(__file__).resolve().parents[1]
FEED = b"<feed xmlns='http://www.w3.org/2005/Atom'></feed>"


class _Clock:
    """Wall time that moves only when told to, and the sleeps asked of it."""

    def __init__(self, now: float = 1_000.0) -> None:
        self.now = now
        self.slept: list = []

    def __call__(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.slept.append(round(seconds, 6))


@pytest.fixture
def clock(monkeypatch):
    fake = _Clock()
    monkeypatch.setattr(_pace, "_clock", fake)
    monkeypatch.setattr(_pace, "_sleep", fake.sleep)
    return fake


def _feed(body: bytes = FEED, calls: list | None = None):
    class _Streamed:
        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def raise_for_status(self):
            return None

        def iter_bytes(self):
            yield body

    def stream(*args, **kwargs):
        if calls is not None:
            calls.append(kwargs.get("params", {}).get("start"))
        return _Streamed()

    return stream


# ---------------------------------------------------------------------------
# ---- The pace itself ---------------------------------------------------------
# ---------------------------------------------------------------------------

def test_the_first_request_waits_for_nothing_and_the_next_for_the_rest(clock):
    with _pace.paced("svc", 3.0):
        pass
    assert clock.slept == []
    clock.now += 1.25
    with _pace.paced("svc", 3.0):
        pass
    assert clock.slept == [1.75]


def test_after_the_interval_nothing_waits(clock):
    with _pace.paced("svc", 3.0):
        pass
    clock.now += 3.5
    with _pace.paced("svc", 3.0):
        pass
    assert clock.slept == []


def test_the_interval_counts_from_the_end_of_the_last_request(clock):
    """The stricter reading of "one request every three seconds": a slow
    request does not use up the gap after it."""
    with _pace.paced("svc", 3.0):
        clock.now += 8.0             # the request itself took eight seconds
    with _pace.paced("svc", 3.0):
        pass
    assert clock.slept == [3.0]


def test_a_clock_set_back_waits_one_interval_at_most(clock):
    with _pace.paced("svc", 3.0):
        pass
    clock.now -= 600.0
    with _pace.paced("svc", 3.0):
        pass
    assert clock.slept == [3.0]


def test_the_time_is_written_even_when_the_request_fails(clock):
    with pytest.raises(RuntimeError):
        with _pace.paced("svc", 3.0):
            clock.now += 2.0
            raise RuntimeError("the request failed")
    last = Path(_pace.pace_dir()) / "svc.last"
    assert float(last.read_text(encoding="utf-8")) == 1_002.0
    with _pace.paced("svc", 3.0):
        pass
    assert clock.slept == [3.0]


def test_an_unreadable_last_time_counts_as_no_request(clock):
    directory = Path(_pace.pace_dir())
    directory.mkdir(parents=True)
    (directory / "svc.last").write_text("not a time", encoding="utf-8")
    with _pace.paced("svc", 3.0):
        pass
    assert clock.slept == []


def test_two_services_do_not_pace_each_other(clock):
    with _pace.paced("one", 3.0):
        pass
    with _pace.paced("two", 3.0):
        pass
    assert clock.slept == []


def test_the_directory_is_named_or_under_the_user_config(monkeypatch,
                                                          tmp_path):
    monkeypatch.setenv(_pace.PACE_DIR_ENV, str(tmp_path / "named"))
    assert _pace.pace_dir() == str(tmp_path / "named")
    monkeypatch.delenv(_pace.PACE_DIR_ENV)
    monkeypatch.setattr(os.path, "expanduser",
                        lambda p: p.replace("~", str(tmp_path / "home")))
    assert Path(_pace.pace_dir()) == tmp_path / "home" / ".config" \
        / "venastine" / "pace"


def test_two_threads_take_turns_and_never_overlap(monkeypatch):
    """One connection at a time: a second thread is inside only after the
    first has left, and starts the interval after it."""
    monkeypatch.setattr(_pace, "_sleep", lambda seconds: None)
    inside, overlaps, order = [], [], []
    started = threading.Event()

    def request(label):
        with _pace.paced("svc", 0.0):
            if inside:
                overlaps.append(label)
            inside.append(label)
            order.append(label)
            started.set()
            time.sleep(0.2)
            inside.remove(label)

    first = threading.Thread(target=request, args=("first",))
    first.start()
    assert started.wait(10)
    second = threading.Thread(target=request, args=("second",))
    second.start()
    first.join(10)
    second.join(10)
    assert overlaps == [] and order == ["first", "second"]


def test_a_turn_held_too_long_is_busy_not_a_hang(monkeypatch):
    monkeypatch.setattr(_pace, "_sleep", lambda seconds: None)
    held, release = threading.Event(), threading.Event()

    def holder():
        with _pace.paced("svc", 0.0):
            held.set()
            release.wait(10)

    thread = threading.Thread(target=holder)
    thread.start()
    assert held.wait(10)
    try:
        began = time.monotonic()
        with pytest.raises(_pace.PaceBusy):
            with _pace.paced("svc", 0.0, wait_s=0.3):
                pass
        assert time.monotonic() - began < 5
    finally:
        release.set()
        thread.join(10)
    with _pace.paced("svc", 0.0, wait_s=5):
        pass


def test_another_process_holding_the_turn_is_waited_for(tmp_path, monkeypatch):
    """The lock is the operating system's, so a second Python on this
    machine -- another window, or another hosted session -- holds it for
    real, and a process that dies holding it releases it."""
    monkeypatch.setattr(_pace, "_sleep", lambda seconds: None)
    held, release = tmp_path / "held", tmp_path / "release"
    child = subprocess.Popen(  # nosec B603 - this interpreter and a script written here
        [sys.executable, "-c",
         "import sys, time, pathlib; sys.path.insert(0, sys.argv[1]);"
         "from tools.builtin import _pace;"
         "held, release = pathlib.Path(sys.argv[2]), pathlib.Path(sys.argv[3]);"
         "ctx = _pace.paced('svc', 0.0, wait_s=30); ctx.__enter__();"
         "held.write_text('x');"
         "deadline = time.monotonic() + 60;"
         "[time.sleep(0.05) for _ in iter(lambda: release.exists() or "
         "time.monotonic() > deadline, True)]",
         str(ROOT), str(held), str(release)],
        env={**os.environ, _pace.PACE_DIR_ENV: _pace.pace_dir()})
    try:
        deadline = time.monotonic() + 60
        while not held.exists():
            assert child.poll() is None, "the second process exited early"
            assert time.monotonic() < deadline, "the second process never held it"
            time.sleep(0.05)
        with pytest.raises(_pace.PaceBusy):
            with _pace.paced("svc", 0.0, wait_s=0.5):
                pass
    finally:
        release.write_text("x")
        child.wait(60)
    with _pace.paced("svc", 0.0, wait_s=10):
        pass


# ---------------------------------------------------------------------------
# ---- arxiv_search through it ------------------------------------------------
# ---------------------------------------------------------------------------

def test_the_interval_is_the_terms_three_seconds():
    """AP1. The figure arXiv's API terms of use state (read 2026-12-01)."""
    assert arxiv.ARXIV_MIN_INTERVAL_S == 3.0


def test_two_searches_in_a_row_are_three_seconds_apart(clock, mocker):
    calls = []
    mocker.patch.object(arxiv.httpx, "stream", side_effect=_feed(calls=calls))
    arxiv.run({"keywords": "graphs"})
    arxiv.run({"keywords": "graphs", "start": 20})
    assert calls == [0, 20]
    assert clock.slept == [3.0]


def test_each_retry_takes_its_own_turn(clock, mocker):
    """AP1: the retry loop's attempts are requests like any other. A body
    that fails to parse is retried twice, each three seconds after the
    one before."""
    calls = []
    mocker.patch.object(arxiv.httpx, "stream",
                        side_effect=_feed(b"not xml at all", calls=calls))
    result = arxiv.run({"keywords": "graphs"})
    assert "error" in result and len(calls) == 3
    assert clock.slept == [3.0, 3.0]


def test_a_cached_answer_takes_no_turn(clock, mocker):
    calls = []
    mocker.patch.object(arxiv.httpx, "stream", side_effect=_feed(calls=calls))
    arxiv.run({"keywords": "graphs"})
    arxiv.run({"keywords": "graphs"})
    assert calls == [0] and clock.slept == []


def test_a_failed_request_still_spaces_the_next(clock, mocker):
    def refuse(*args, **kwargs):
        raise httpx.HTTPError("down")

    mocker.patch.object(arxiv.httpx, "stream", side_effect=refuse)
    arxiv.run({"keywords": "graphs"})
    assert clock.slept == [3.0, 3.0]
    assert (Path(_pace.pace_dir()) / "arxiv.last").is_file()


def test_a_busy_turn_is_a_result_and_nothing_is_sent(mocker, monkeypatch):
    """AP2. Another session held arXiv's turn past the wait: the model is
    told, nothing goes out, and it is not retried."""
    monkeypatch.setattr(_pace, "_sleep", lambda seconds: None)
    monkeypatch.setattr(_pace, "PACE_WAIT_S", 0.3)
    calls = []
    mocker.patch.object(arxiv.httpx, "stream", side_effect=_feed(calls=calls))
    held, release = threading.Event(), threading.Event()

    def holder():
        with _pace.paced("arxiv", 0.0, wait_s=5):
            held.set()
            release.wait(10)

    thread = threading.Thread(target=holder)
    thread.start()
    assert held.wait(10)
    try:
        result = arxiv.run({"keywords": "graphs"})
    finally:
        release.set()
        thread.join(10)
    assert calls == []
    assert "one request every three seconds" in result["error"]
    assert "nothing was sent" in result["error"]
