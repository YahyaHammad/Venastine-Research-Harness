"""
tests/conftest.py -- project-specific fixtures for the test suite.

The ROOT conftest.py (one directory up) installs fake SDK modules into
sys.modules BEFORE this file's body runs, so any `import core.client`
or `import tools.registry` inside test modules resolves the fakes.

This file provides helpers and per-test isolation, not import-time
behavior.
"""

import asyncio
import functools
import gc
import ipaddress
import itertools
import json
import os
import shutil
import socket
import subprocess  # nosec B404 - probe the Docker daemon in integration tests
import threading
import time
import types
from datetime import UTC
from uuid import uuid4

import pytest

from core import shell_sessions
from core.client import ModelResponse, StreamToken, ToolCallRequest


def linux_docker() -> str:
    """The Docker CLI if its daemon runs Linux containers."""
    docker = shutil.which("docker")
    if docker is None:
        return ""
    try:
        info = subprocess.run([docker, "info", "--format", "{{.OSType}}"],  # nosec B603 - fixed arguments, no shell
                              capture_output=True, text=True, timeout=30)
    except (OSError, subprocess.TimeoutExpired):
        return ""
    return docker if info.returncode == 0 and info.stdout.strip() == "linux" else ""


@pytest.fixture
def linux_plugin_runtime() -> str:
    """Use the harness's runtime; Windows-container Docker cannot run the
    plugin image. Decided by a live probe through the harness's own
    reading of `docker info` (`RuntimeProbe.linux`), so the skip and the
    production refusal (core/plugin_tools.container_problem) are one rule."""
    from security import sandbox

    runtime = sandbox.container_runtime()
    if runtime is None:
        pytest.skip("needs Docker or Podman")
    if runtime == sandbox.DOCKER and os.name == "nt":
        live = sandbox._probe_container_runtime()
        if live.name != sandbox.DOCKER or not live.linux:
            pytest.skip("needs a Docker daemon running Linux containers")
    return runtime

# ---------------------------------------------------------------------------
# ---- An event loop that does not run its timers early (batch 359) --------
# ---------------------------------------------------------------------------

def _give_event_loops_a_fine_clock() -> None:
    """Where the event loop's clock is coarse, use the one 3.13 uses.

    asyncio runs a timer that is due within one step of its clock, and
    before Python 3.13 that clock is `time.monotonic()`, which steps in
    15.6 ms on Windows. So on a loop with work to do, a 20 ms sleep lasted
    6 to 17 ms on 3.11 (100 of 100 were short) and 20 on 3.13. `pilot.pause()`
    IS a 20 ms sleep, so on Windows with 3.11 it could end before the layout or
    the scroll a test went on to read. Three tests failed in about one run in
    eight, on main as well, and in none of 27 with this and nothing else
    changed.

    The product is not given this: a timer 15 ms early harms nothing there.
    It does nothing on Linux, macOS or 3.13. DELETE IT when the oldest
    Python supported is 3.13.
    """
    if time.get_clock_info("monotonic").resolution < 0.001:
        return
    loop, clock = asyncio.BaseEventLoop, time.perf_counter
    original = loop.__init__

    @functools.wraps(original)
    def init(self, *args, **kwargs):
        original(self, *args, **kwargs)
        self._clock_resolution = time.get_clock_info("perf_counter").resolution

    loop.__init__ = init
    loop.time = lambda self: clock()


_give_event_loops_a_fine_clock()


# ---------------------------------------------------------------------------
# ---- The collector, told what will not go away ---------------------------
# ---------------------------------------------------------------------------

def pytest_collection_finish() -> None:
    """Keep the garbage collector off what lives as long as the worker.

    Collecting 15,000 tests leaves each worker about 820,000 objects that
    stay until it ends: the tests, the modules, SymPy. Python's collector
    walks them all again each time it runs in full, and its first threshold
    of 700 objects is met many times in one Textual test. Measured over the
    suite with 4 workers: 215 s of the 895 s of CPU went on it.

    `freeze()` leaves what is there out of every later walk, and the higher
    thresholds make the walks fewer. Nothing is switched off: a cycle a test
    makes is still collected, and a test that needs that at a given moment
    calls `gc.collect()`, as before.
    """
    gc.collect()
    gc.freeze()
    gc.set_threshold(50_000, 20, 20)


# ---------------------------------------------------------------------------
# ---- Generator draining (ROADMAP_v2 §22) ---------------------------------
# ---------------------------------------------------------------------------

def drain(gen):
    """Run a generator to exhaustion and return its RETURN value.

    §22 made the orchestrator's `_run_pass`, `_run_pass_with_json_retry`
    and `_review_stage` generators that yield PipelineEvents and return
    their result. `list(gen)` collects the events and throws the return
    value away; production code reaches them through `yield from`, which
    keeps it. This is `yield from` for a test that is not itself a
    generator, so a direct-call test asserts on what the pipeline
    actually receives.
    """
    try:
        while True:
            next(gen)
    except StopIteration as stop:
        return stop.value


def _no_events(response):
    """A generator that yields no LoopEvent and returns `response`."""
    return response
    yield  # never reached -- its presence is what makes this a generator


def pass_stream(source, events=()):
    """side_effect for RunAgentLoop.stream_deep_research_mode.

    ROADMAP_v2 §26 made `_run_pass` iterate the streaming sibling instead
    of calling `run_deep_research_mode`, and a double patched on the old
    name STOPS INTERCEPTING SILENTLY -- the real loop runs, reaches a
    provider, and the test fails somewhere unrelated. That is verbatim
    §22's twelve-doubles trap one layer down, so the repointing goes
    through one helper rather than being open-coded at fifteen sites.

    `source` is whatever the old double returned: a ModelResponse, or a
    callable taking the same kwargs. `events` are LoopEvents to yield
    first, for the tests that assert on what a pass makes visible.
    """
    def _side_effect(*args, **kwargs):
        response = source(*args, **kwargs) if callable(source) else source
        if not events:
            return _no_events(response)
        return _with_events(response, events)
    return _side_effect


def _with_events(response, events):
    yield from events
    return response


def pass_and_corrections(first, corrections=None, log=None):
    """side_effect for RunAgentLoop.stream_deep_research_mode that answers
    a pass's FIRST attempt from `first` and each CORRECTIVE retry from
    `corrections` (ROADMAP_v3 §99, SR1).

    A corrective retry used to reach the model through
    `continue_conversation`. Since §99 it comes through this same entry
    point, with `follow_up=` the corrective and `resume_thread=` the pass's
    thread, so a double still patched on `continue_conversation` stops
    intercepting silently -- `pass_stream`'s trap, one seam over.

    `first` is what `pass_stream` takes: a response, or a callable of the
    call's kwargs. `corrections` is a list answered in order (an empty
    reply once it runs out), a callable, or None to answer retries as
    `first` does. Each retry's reply is given the thread it was sent into,
    as the real entry point does. `log`, when given, gets one dict per
    retry: `thread_id`, `message` and the call's `kwargs`."""
    queue = list(corrections) if isinstance(corrections, (list, tuple)) else None

    def _side_effect(*args, **kwargs):
        if kwargs.get("follow_up") is None:
            response = first(*args, **kwargs) if callable(first) else first
            return _no_events(response)
        if log is not None:
            log.append({"thread_id": kwargs.get("resume_thread"),
                        "message": kwargs["follow_up"], "kwargs": kwargs})
        if queue is not None:
            response = queue.pop(0) if queue else make_model_response(text="")
        else:
            source = first if corrections is None else corrections
            response = source(*args, **kwargs) if callable(source) else source
        response.thread_id = kwargs.get("resume_thread")
        return _no_events(response)
    return _side_effect


def run_pipeline(*args, **kwargs):
    """Run the research pipeline synchronously and return the finished
    PipelineRun.

    THIS IS TEST INFRASTRUCTURE NOW, AND IT ALWAYS WAS. §22 turned the
    pipeline into `stream_deep_research_pipeline` plus a drainer and kept
    `run_deep_research_pipeline` as the synchronous name so nothing would
    churn (P3). Both shells then left anyway -- `main.run_research` and
    `tui/app.py` iterate the generator, each with a comment saying they
    deliberately do not call the wrapper -- so by the time anyone counted,
    its fifty call sites were all in this directory and none in the
    program. A convenience only tests use belongs beside `drain` and
    `pass_stream`, not in `core/reasoning/`, where three docstrings went on
    describing it as the live entry point.

    Nothing about the pipeline changed: this is the same two calls the
    deleted wrapper made.
    """
    from core.reasoning.orchestrator import (
        run_pipeline_to_completion,
        stream_deep_research_pipeline,
    )
    return run_pipeline_to_completion(
        stream_deep_research_pipeline(*args, **kwargs))


def run_pass(*args, **kwargs):
    """Run ONE research pass synchronously and return its ModelResponse.

    `run_deep_research_pipeline`'s story one layer down: §26 made
    `_run_pass` iterate `stream_deep_research_mode`, and the synchronous
    `run_deep_research_mode` it replaced kept its name for the same
    compatibility reason and then had no production caller either.

    `drain`, not `run_to_completion`: the response carrying `thread_id` is
    the generator's RETURN value, and the terminal event holds the copy
    without it. That is the distinction `core/loop.return_value_of` existed
    to make -- and `drain` above has been the identical function on this
    side of the fence the whole time, which is why retiring the wrapper
    needed no replacement for it.
    """
    from core.loop import RunAgentLoop
    return drain(RunAgentLoop.stream_deep_research_mode(*args, **kwargs))


def well_shaped(pass_id: str) -> str:
    """The smallest payload `pass_id` accepts, as JSON text.

    ROADMAP_v2 §30 (B2) made a pass's SHAPE part of its contract, not just
    its parseability. Before that, a double could queue `{"ok": true}` for
    a pass whose prompt promises an array and the retry loop was perfectly
    happy -- which is how six real deviations went unnoticed (#76). Now
    that same double spends every corrective retry and fails the run.

    Tests about the retry MECHANISM want a payload that is valid for its
    pass and otherwise says nothing. This is that payload, in ONE place,
    so the next spec change moves one line rather than nine -- the same
    argument `pass_stream` makes for itself one screen up.

    Deliberately minimal, and that is the point: an empty list satisfies
    Pass 2 because zero claims is a real answer, while `{"ok": true}` was
    never an answer to anything.
    """
    import json

    return json.dumps({
        "Pass 0": {"key_entities_or_subjects": []},
        "Pass 2": [],
        "Pass 3a": [],
        "Pass 3b": [],
        "Pass 3c": {"gaps": [], "coverage_score": 0.0},
        "Pass 4": {"per_claim_flags": {}},
        "Pass 6a": [],
        "Pass 6b": {"grounding": [], "critic": []},
    }[pass_id])


# ---------------------------------------------------------------------------
# ---- ModelResponse builder (no SDK mocking needed) ----------------------
# ---------------------------------------------------------------------------

def make_model_response(
    text: str = "",
    tool_calls: list = None,
    usage: dict = None,
    stop_reason: str = "complete",
    turn_billed_tokens: int = None,
    turn_new_tokens: int = None,
) -> ModelResponse:
    """Construct a ModelResponse directly, bypassing SDK mocking entirely.

    For tests that only care about loop/orchestrator logic -- the canned
    response shape is what matters, not how the SDK would have produced it.
    """
    calls = [
        ToolCallRequest(id=tc["id"], name=tc["name"], input=tc["input"])
        for tc in (tool_calls or [])
    ]
    u = usage or {"input_tokens": 0, "output_tokens": 0}
    resp = ModelResponse(text=text, tool_calls=calls, usage=u)
    resp.stop_reason = stop_reason
    # Batch 27 (#4): the per-turn figures ride responses like stop_reason.
    if turn_billed_tokens is not None:
        resp.turn_billed_tokens = turn_billed_tokens
    if turn_new_tokens is not None:
        resp.turn_new_tokens = turn_new_tokens
    return resp


@pytest.fixture
def make_response():
    """Fixture form so tests can use it without importing the helper."""
    return make_model_response


def make_stream_from_response(response: ModelResponse):
    """Returns a side_effect function for mocking core.loop.call_model_stream.

    Each call to the mock produces a fresh generator that yields
    StreamToken events equivalent to what call_model_stream would yield
    for this ModelResponse: one text_delta (if text is non-empty), then
    one final_response.
    """
    def _side_effect(*args, **kwargs):
        if response.text:
            yield StreamToken(text_delta=response.text)
        yield StreamToken(final_response=response)
    return _side_effect


def make_stream_sequence(*responses: ModelResponse):
    """Return a side_effect function for mocking core.loop.call_model_stream
    across multiple turns.

    Successive calls to the mock yield streams built from each response in
    order; calls beyond the last response repeat the final one (matching
    the inline two-turn fakes this helper replaces). The call count is
    exposed as ``fake.calls`` for assertions on how many model turns ran.
    """
    def _side_effect(*args, **kwargs):
        idx = min(_side_effect.calls, len(responses) - 1)
        _side_effect.calls += 1
        yield from make_stream_from_response(responses[idx])()
    _side_effect.calls = 0
    return _side_effect


# ---------------------------------------------------------------------------
# ---- Waiting in a Textual pilot test (TECHNICAL_DEBT 8) -------------------
# ---------------------------------------------------------------------------
#
# TWO helpers, because there are two jobs and only one of them is a wait.
# `settle` waits for something to BECOME true; `pump` gives the loop a
# fixed number of turns to prove something did NOT happen. Merging them
# would make every negative assertion pay a full timeout for nothing --
# which is why they are separately named rather than one function with a
# flag. See the mutation table in tests/BREAKING_CHANGES.md.

async def settle(pilot, predicate, timeout: float = 10.0) -> bool:
    """Wait until `predicate()` holds, then let the event loop go quiet.

    A worker runs on a real OS thread and hands things back via
    `post_message` / `call_from_thread`, so there is no single await that
    guarantees arrival. Polling is honest. What is NOT honest is polling a
    fixed number of times, which is what the five copies of this helper
    used to do, and which carried two independent bugs:

    1. A PUMP COUNT IS NOT A WAIT. `pilot.pause()` with no argument ends
       on `textual._wait.wait_for_idle(0)`, whose exit condition is a
       process-wide CPU heuristic (`process_time()` deltas), floored at
       20ms and capped at 1000ms. Measured: 21ms per pause with nothing
       burning CPU in-process, 1021ms with one busy sibling thread -- a
       46x swing.

       THAT CAP IS THE IDLE HALF ONLY, AND READING IT AS THE WHOLE PAUSE
       COST TWO CI FAILURES (batch 116). `Pilot.pause()` awaits
       `self._wait_for_screen()` FIRST, whose own timeout is 30.0s and
       which raises `WaitForScreenTimeout` rather than returning, and only
       then `wait_for_idle(0)`. So one pause is bounded at ~31s, not at
       1.0s, and nothing here should be read as a budget for one. Batch
       116 set two ceilings from "capped at 1000ms" as though it were the
       whole operation; `test_pilot_wait.py` measures a real pause now and
       reads the cap off textual's signature instead of restating it. So `tries=120` was worth anywhere from 2.5s to 122s,
       set by something entirely unrelated to what was being waited for.
       Instrumenting a clean full run found the real need: 44 calls, max
       0.304s, median 45ms. The default below is ~33x the observed
       maximum, and a passing wait costs no more than it used to -- both
       return the moment the predicate holds. Only failures pay.

    2. A PREDICATE CAN GO TRUE BEFORE THE STATE A TEST DEPENDS ON. This
       is the quiescing `pause()` below, and it is load-bearing.
       `isinstance(app.screen, PermissionScreen)` becomes true while the
       worker is still inside `call_from_thread(push_screen, ...)`,
       blocked on the loop until the mount completes -- it has NOT yet
       reached `channel.get()`. A test that then joins that thread from
       the event-loop thread deadlocks: worker waits for loop, loop waits
       for worker.

       BE PRECISE ABOUT WHAT THE QUIESCE BUYS. With the bare `pause()`
       used for polling below, removing it leaves the whole TUI suite
       green -- 43/43, verified under 4x CPU load. It is not currently
       load-bearing; it is what stops this helper becoming a trap again
       the moment someone makes polling faster. Measured, three runs each,
       under load: deadline + `pause(0.01)` fails
       `test_quitting_during_an_attended_research_prompt_releases_the_worker`
       3/3; the same thing plus this one line passes 3/3. So the choice of
       a bare `pause()` for polling and the presence of this line are two
       independent defences against the same deadlock, and the tests in
       test_pilot_wait.py pin the line because no TUI test can.

       The old helper hid the deadlock by ACCIDENT, because
       `wait_for_idle`'s 20ms-1s sleep happens to let the mount finish;
       any more responsive polling exposed it. That is the whole reason
       TECHNICAL_DEBT 8's first fix attempt turned a rare flake into a
       deterministic failure, and why its diagnosis pointed at the
       message queue -- where there is nothing to find. `Pilot.pause`
       runs the same `_wait_for_screen()` barrier and the same
       `_on_timer_update()` in both branches; only the exit condition
       differs.

    Returns True if the predicate held, False on timeout -- callers
    assert on it with a message, so a timeout reads as a named failure
    rather than as a later mystery.
    """
    deadline = time.monotonic() + timeout
    while True:
        if predicate():
            # Defect 2. Pinned by test_pilot_wait.py, NOT by any TUI test:
            # deleting this line leaves tests/test_tui.py green 43/43 even
            # under load, because the bare `pause()` below already masks
            # the need. That masking is precisely what must not be relied
            # on -- see the docstring.
            await pilot.pause()
            return True
        if time.monotonic() >= deadline:
            return False
        await pilot.pause()


async def pump(pilot, times: int = 20) -> None:
    """Give the event loop `times` turns. For NEGATIVE assertions only.

    `settle` is wrong for "prove X did not happen": there is no predicate
    to wait for, so it would burn its whole timeout at every such site and
    prove nothing a bounded pump does not. A count is the right instrument
    here precisely because the thing being asserted is an absence.

    If you are waiting for something to become true, use `settle`.
    """
    for _ in range(times):
        await pilot.pause()


def whole_line_style(content):
    """The style a one-span `Content` was built with, as it was written.

    A widget that styles its WHOLE line hands `Static.update` a Rich `Text`
    carrying a `style=`, and `tui.widgets.as_content` converts that with
    `Content.from_rich_text`, which keeps a whole-text style as the LITERAL
    STRING on one span covering everything. So this is the same claim
    `Text.style` used to make, read one layer down.

    Only the whole-line case stays a string: a style passed to `append` is
    resolved into a `textual.style.Style` instead, and reads back as
    `rgb(154,109,16) bold` rather than as what was typed. That asymmetry is
    why this is a named helper and not an inline attribute chain.
    """
    span, = content.spans
    return span.style


# ---------------------------------------------------------------------------
# ---- Per-test isolation --------------------------------------------------
# ---------------------------------------------------------------------------

@pytest.fixture(autouse=True)
def shrink_approval_timeout():
    """Make an unanswered modal FAIL rather than stall the suite.

    `tui/app.py`'s `_blocking_modal` parks on
    `channel.get(timeout=config.ATTENDED_APPROVAL_TIMEOUT_S)`, which is
    600s in production -- correct there, indistinguishable from a hang
    under pytest. A dismissal path that drops its value therefore stopped
    the whole run for ten minutes instead of failing, which is the
    "mutations present as a hung suite" note in ARCHITECTURE 11.

    Read at call time, so patching the module attribute is enough. Nothing
    asserts on the rendered "600s" string, and the tests that exercise the
    timeout path call `_timed_out_ask` directly rather than through the
    wait.

    THE VALUE IS LOAD-BEARING FROM BELOW, TOO (batch 161, A77). This said
    "nothing asserts on the value", and 23 pilot tests depend on it: every
    test that acts on an open modal through the pilot -- the AC2 round
    trip, the question modal, project init's two modals, the quit and
    crash releases -- needs the worker still parked on `channel.get` when
    it does. It was 5s, HALF of `settle`'s own 10s deadline, so a test was
    more patient than the worker it was answering. The v0.3.1 tag run let
    more than 5s pass between the modal going up and the click arriving,
    the worker declined, and `test_ac2_approving_...` failed "tool never
    dispatched". Forcing 0.1s reproduces that message and fails all 23.

    30s is three times `settle`'s deadline. Green, it costs nothing
    (measured: no approval test among the slowest, suite time unchanged).
    A dropped answer still FAILS, at `settle`'s deadline -- about 11s a
    test, with the shutdown release unparking the worker. And it is what
    lets the deny and Escape AC2 tests see a dropped answer at all: at 5s
    the timeout's decline arrived inside their wait and read as the denial
    they assert, so dropping the `put` failed 1 of the 3; at 30s, 3 of 3.
    `test_pilot_wait.py` pins both bounds.
    """
    import config
    original = config.ATTENDED_APPROVAL_TIMEOUT_S
    config.ATTENDED_APPROVAL_TIMEOUT_S = 30
    yield
    config.ATTENDED_APPROVAL_TIMEOUT_S = original


class FakeStdinReader:
    """Stands in for main._StdinReader (ROADMAP_v2 §29, N1).

    THE seam for anything that types at the CLI. Patching
    `builtins.input` used to be that seam and no longer is, because §29
    routed every read in main.py through one reader -- which is the whole
    point of the fix, and the reason #102 called the old arrangement a
    fixture-level gap: a suite whose stdin is a capture object could not
    tell a CLI that reads correctly from one that wedges after the first
    tool call, since neither ever touched stdin.

    `lines` are handed out in order. An exception class or instance in
    the list is raised instead, and running out means EOF -- so a chat
    test types what it wants and lets the loop exit on its own, exactly
    as `side_effect=["hello", EOFError()]` used to.

    Records `prompts` and `timeouts` so a test can assert on what the
    user was actually asked, including whether the question carried a
    deadline at all (N2).
    """

    def __init__(self, lines=()):
        self.lines = list(lines)
        self.prompts = []
        self.timeouts = []
        self.masked_prompts = []
        # Batch 265: what is typed while the chat waits on sessions, and
        # each wait read's deadline. See `poll`.
        self.during_wait = []
        self.polls = []

    def _next(self):
        if not self.lines:
            raise EOFError
        item = self.lines.pop(0)
        if isinstance(item, BaseException):
            raise item
        if isinstance(item, type) and issubclass(item, BaseException):
            raise item()
        return item

    def readline(self, prompt):
        self.prompts.append(prompt)
        return self._next()

    def ask(self, prompt, timeout=None):
        self.prompts.append(prompt)
        self.timeouts.append(timeout)
        try:
            return self._next()
        except EOFError:
            # ask() answers "nobody answered" rather than raising: EOF at
            # a gated prompt is not consent.
            return None

    def readline_masked(self, prompt):
        """ROADMAP_v3 §49 slice 5a (SS59). The masked read.

        Records the prompt like its siblings, so the #7 test -- "a kind
        that reached nobody" -- sees a SECRET ask the same way it sees
        every other. EOF answers None rather than raising, matching `ask`
        and for its reason one step further along: the real method returns
        None on a stdin that ended, on a terminal that is not a tty, and
        on one whose echo cannot be turned off, and every one of those has
        to decode as "nobody answered" rather than as an empty passphrase.

        `masked_prompts` is separate so a test can assert that a secret was
        asked for THROUGH THIS METHOD -- a handler that called `readline`
        instead would still fill `prompts`, and would echo the passphrase
        on a real terminal while every plumbing test stayed green.
        """
        self.prompts.append(prompt)
        self.masked_prompts.append(prompt)
        try:
            return self._next()
        except EOFError:
            return None

    def poll(self, timeout):
        """The session wait's read (ROADMAP_v3 §49, SS2 as amended in batch
        265): the next of `during_wait`, or None when nothing was typed.

        A SEPARATE LIST, because a test cannot type in time: every line in
        `lines` is already there when the turn starts, so a fake that
        served them here as well would have every chat test type its next
        message during the wait instead of at the prompt it was written
        for. A test types into the wait by filling this list, and an
        exception in it is raised as in `lines` -- `EOFError` is a stdin
        that ended while the chat waited. None is a read that found
        nothing typed, and a callable is called and its answer served, a
        test's way of making something happen at an exact read.
        """
        self.polls.append(timeout)
        if not self.during_wait:
            return None
        item = self.during_wait.pop(0)
        if isinstance(item, BaseException):
            raise item
        if isinstance(item, type) and issubclass(item, BaseException):
            raise item()
        if callable(item):
            return item()
        return item


@pytest.fixture
def cli_stdin(monkeypatch):
    """Type lines at the CLI's one reader. Returns the FakeStdinReader."""
    def _install(*lines):
        import main
        reader = FakeStdinReader(lines)
        monkeypatch.setattr(main, "_stdin_reader", lambda: reader)
        return reader
    return _install


@pytest.fixture(autouse=True)
def clear_client_cache():
    """core.client caches SDK clients keyed by provider name, and queried
    context windows and effort levels keyed by (provider, model). Reset
    them between tests so a previous test's queued fake responses -- or a
    window or effort list it primed -- do not leak into the next one.

    The effort cache was the one of the four left out until #233, declared
    six lines above a cache this fixture did clear and described in the
    same words ("once per process"): the next test got a fresh fake client
    and the previous client's effort answer without asking it."""
    import core.client
    core.client._client_cache.clear()
    core.client._context_window_cache.clear()
    core.client._context_window_failures.clear()
    core.client._effort_levels_cache.clear()
    core.client._effort_drops_said.clear()
    core.client._output_ceilings.clear()
    core.client._wants_every_reasoning.clear()
    core.client._leaves_out_unmatched.clear()
    # §21's session overrides are module state too, and the order
    # dependency they would otherwise create is the same one
    # _context_window_warned's fixture exists for: a test that sets a
    # trigger would silently change the threshold every LATER test
    # measures against.
    import core.session

    core.session.clear()
    # ROADMAP_v3 §79 (HD5): providers `/connect` kept in memory for one
    # session are module state for the same reason, and a key one test
    # connected must not answer another test's api_initialization.
    import credentials

    credentials.clear_session_providers()
    yield
    core.client._client_cache.clear()
    core.client._context_window_cache.clear()
    core.client._context_window_failures.clear()
    core.client._effort_levels_cache.clear()
    core.client._effort_drops_said.clear()
    core.client._output_ceilings.clear()
    core.client._wants_every_reasoning.clear()
    core.client._leaves_out_unmatched.clear()
    core.session.clear()
    credentials.clear_session_providers()


@pytest.fixture(autouse=True)
def restore_the_root_log_level():
    """The root logger's LEVEL is global state, and `configure_logging()`
    sets it.

    Batch 148, measured rather than reasoned: `test_logging_setup.py` and
    `tests/test_tui.py` landed on the same xdist worker for the first time
    when this batch added 105 tests, and
    `test_the_count_does_not_carry_into_the_next_turn` failed. Reproduced
    with the two files alone in 3.5 seconds, so it is an order dependency
    and not item 85's unreproduced race.

    `configure_logging(level=None)` resolves to INFO and calls
    `root.setLevel`, and that file's `_clean_root` restores the HANDLERS
    only -- one word short of its own rule, "handlers are global state;
    leaving one attached leaks into every later test in the session". The
    root level decides whether an INFO record reaches pytest's capturing
    handler at all, so what the leak reaches is every later assertion of
    the form "nothing was logged": they pass or fail on which file ran
    first in the same process.

    Restored rather than pinned to a value, for `clear_client_cache`'s
    reason: a test that MEANS to configure logging must still be able to,
    and what must not survive it is the next test's view of what was
    logged.
    """
    import logging

    root = logging.getLogger()
    previous = root.level
    yield
    root.setLevel(previous)


@pytest.fixture(autouse=True)
def restore_config_schema_cache():
    """`config_schema._cached` is the document this process is running on,
    and a test that calls `load(force=True)` under a patched environment
    leaves the override in it after monkeypatch has torn the variable down.

    MEASURED, not hypothetical: `pytest tests/test_config_loader.py
    tests/test_config_edit.py` failed two of batch 85's tests, because
    `test_a_candidate_file_is_judged_without_the_environment` re-read the
    live document with `APP_DB_PATH` set and the cache then disagreed with
    both the file and the environment -- so `db_path` read as a change
    somebody had made and was waiting to restart for. The full suite passed
    only because collection is alphabetical and `test_config_edit` runs
    first, which is the worst way for an ordering bug to hide.

    Restoring the OBJECT, and only between tests: `load()`'s own docstring
    notes that a cache outliving a re-import of `config` is a technique the
    suite uses WITHIN a test, and that still works.
    `TestTheLoaderCacheDoesNotLeakBetweenTests` is the pair of tests that
    fails if this fixture is removed.
    """
    import config_schema
    cached = config_schema._cached
    yield
    config_schema._cached = cached


@pytest.fixture(autouse=True)
def clear_config_loader_state():
    """core.config_loader caches the startup discovery (agents, skills,
    settings, trust state). Reset between tests so one test's
    initialize() against a tmp dir can't leak into another test's prompt
    assembly or tool lookups."""
    from core import config_loader
    config_loader.reset()
    yield
    config_loader.reset()


# One name per test for the fixture below. A counter rather than the node
# id because ids carry parametrize brackets and path separators, and the
# only property needed is "no two tests share a file".
_ui_prefs_counter = itertools.count()


@pytest.fixture(autouse=True)
def isolate_ui_preferences(tmp_path_factory, monkeypatch):
    """Point the TUI's preference store somewhere disposable.

    AUTOUSE and unconditional, for two reasons of different kinds. The
    first is hygiene: /theme and /model write to ~/.config/venastine, so
    without this the suite edits the developer's own preferences -- which
    is also what the trust store and the MCP acknowledgement store already
    avoid by resolving through expanduser at call time, except that those
    are only reached by tests that opt into real_harness_tier.

    The second is correctness, and it is the one that would actually go
    red: the mount path READS this store, and both records outrank
    settings.json. test_theme_preference_from_settings_is_applied_at_mount
    would then pass or fail depending on whether the person running it
    had ever typed /theme -- a suite result that depends on the machine.
    Since §43 the same is true of the model: VenastineApp.__init__ reads
    the pair, so an app built in a test would mount on whatever the
    developer last chose.

    A FILE PER TEST, not one per session: /model now writes on every
    switch, so a shared file would let one test's choice decide which
    model the next test's app came up on.

    tmp_path_factory.getbasetemp() rather than tmp_path: the base already
    exists, so nothing is created for the thousands of tests that never
    touch the store, and the file appears only if one actually writes.
    Patching store_path rather than HOME keeps this to the one module it
    is about.
    """
    from tui import preferences

    name = f"ui-prefs-{next(_ui_prefs_counter)}.json"
    path = tmp_path_factory.getbasetemp() / name
    monkeypatch.setattr(preferences, "store_path", lambda: str(path))
    return path


@pytest.fixture(autouse=True)
def isolate_request_pacing(tmp_path_factory, monkeypatch):
    """A pace directory per test (ROADMAP_v3 §135, batch 310).

    isolate_ui_preferences' argument, fourth instance: `arxiv_search` paces
    through `~/.config/venastine/pace`, so without this a test reaching the
    real request would write the suite's home (which fails it), and two
    tests in one process would share a last-request time -- the second
    waiting out three seconds the first left. Nothing is created until a
    test actually paces.
    """
    from tools.builtin import _pace

    path = tmp_path_factory.getbasetemp() / f"pace-{next(_ui_prefs_counter)}"
    monkeypatch.setenv(_pace.PACE_DIR_ENV, str(path))
    return path


@pytest.fixture(autouse=True)
def isolate_model_windows(tmp_path_factory, monkeypatch):
    """Point the remembered-context-window store somewhere disposable.

    isolate_ui_preferences' argument, third instance. Since batch 44
    compaction.context_limit() reads this store BEFORE the provider query
    and the static table, so without the redirect every threshold in the
    suite would depend on whether the person running it had ever typed
    /window -- and the writes would land in their real
    ~/.config/venastine/model_windows.json.

    A FILE PER TEST for the same reason as the preference store: /window
    writes on every use, and a shared file would let one test's window
    decide another test's compaction threshold.
    """
    from core import model_windows

    path = tmp_path_factory.getbasetemp() / f"model-windows-{next(_ui_prefs_counter)}.json"
    monkeypatch.setattr(model_windows, "store_path", lambda: str(path))
    return path


@pytest.fixture(autouse=True)
def plugin_scan_lookups(monkeypatch):
    """Stand in for PyPI and OSV, which `/plugin install --from` asks
    about a plugin's lock (ROADMAP_v4 §166, PN36), and keep what was asked.

    Batch 252. The scanner's online half runs on every folder install with
    a requirements.txt, and the first run of the plugin tests after it was
    wired in looked up pypi.org and api.osv.dev through the real resolver,
    which the offline guard caught. AUTOUSE for `browser_opens`' reason: the
    request leaves the suite. The answer is a clean one -- an old release
    with a wheel, no known vulnerability -- so a modal reads as it would for
    a healthy lock. A test of the lookups passes its own `fetcher`.

    Since batch 272 the scanner judges the files a lock pins by hash, so the
    clean answer lists a wheel for every hash a lock parsed in this test
    pins -- PyPI's own shape, with `digests` -- read from
    `parse_requirements` as it returns.
    """
    import json

    from core import plugin_format

    asked, pinned = [], set()
    parse = plugin_format.parse_requirements

    def recording(text):
        requirements = parse(text)
        for requirement in requirements:
            pinned.update(requirement.hashes)
        return requirements

    def answer(url, body=None, **_kwargs):
        asked.append(url)
        if body is not None:
            queries = json.loads(body).get("queries") or []
            return 200, json.dumps({"results": [{} for _ in queries]}).encode()
        return 200, json.dumps({"info": {"yanked": False}, "urls": [{
            "packagetype": "bdist_wheel", "digests": {"sha256": sha},
            "upload_time_iso_8601": "2020-01-01T00:00:00Z"}
            for sha in sorted(pinned)]}).encode()

    monkeypatch.setattr(plugin_format, "parse_requirements", recording)
    monkeypatch.setattr("core.plugin_scan.fetch", answer)
    return asked


@pytest.fixture(autouse=True)
def browser_opens(monkeypatch):
    """Stand in for the platform's browser, and keep what a test opened.

    Batch 207. `Transcript.open_url` hands a URL to `webbrowser.open` on a
    worker thread, and before this nothing in the suite stood in for it
    except two tests that patched it for their own assertions. So every
    test that drove a sign-in opened a REAL tab: measured with a recording
    plugin, 17 per full run, all `https://auth.openai.com/api/accounts/
    authorize`, from 14 tests in `test_chatgpt_tui.py`. Each tab sent a
    real authorize request to OpenAI from a suite that calls itself
    offline, and the tabs accumulated: after a day of runs the owner's
    Firefox held 76 processes, 27 GB and four cores, and the same commit
    that runs in under two minutes on a quiet machine took 9 and 17.

    AUTOUSE, for `isolate_ui_preferences`' reason: the side effect lands
    outside the suite, so no test should be able to reach it by
    forgetting. The recorder answers True, as a browser that opened does,
    so nothing downstream sees a "Could not open" it would not see in
    use. A test that patches `tui.widgets.webbrowser.open` itself still
    can; monkeypatch puts this stand-in back after it, then the original.

    Request it by name to assert what would have opened. It is the list
    of URLs, in order; the opener runs on a thread worker, so settle on
    it rather than reading it straight after the action.
    """
    import webbrowser

    opened = []

    def record(url, *_args, **_kwargs):
        opened.append(str(url))
        return True

    record.stands_in_for_the_browser = True
    for name in ("open", "open_new", "open_new_tab"):
        monkeypatch.setattr(webbrowser, name, record)
    return opened


# ---------------------------------------------------------------------------
# ---- No real name lookups, nothing left in the home (batch 243) ------------
# ---------------------------------------------------------------------------

_LOOPBACK_NAMES = {"localhost", "ip6-localhost", "ip6-loopback"}
_REAL_GETADDRINFO = socket.getaddrinfo
_REAL_GETHOSTBYNAME = socket.gethostbyname
_REAL_GETHOSTBYNAME_EX = socket.gethostbyname_ex

#: Set by the root conftest's `_throwaway_home`, which spells it too. The
#: root file cannot be imported from here: pytest registers THIS file as
#: both `conftest` and `tests.conftest`, so the root module is under neither
#: name. `test_suite_isolation.py` reads the folder back through this name,
#: so a rename on either side fails there instead of turning the check off.
SUITE_HOME_VARIABLE = "VENASTINE_SUITE_HOME"


def _answers_without_dns(host, flags=0) -> bool:
    """True for what every platform's resolver answers without asking DNS.

    A literal address, a loopback name, and a call that asks for a numeric
    parse only -- `policy_enforcement` makes that kind on every
    `resolve=False` check, and it is offline by definition.

    NOT the other spellings of a number. glibc reads `127.1` and
    `2130706433` itself, but Windows sends them to DNS: measured,
    `getaddrinfo("127.1", None)` there fails with 11001 rather than
    answering 127.0.0.1. A test that looks one up without AI_NUMERICHOST
    is making a lookup on one of the two platforms CI runs.
    """
    if flags & socket.AI_NUMERICHOST or host is None:
        return True
    if isinstance(host, bytes):
        host = host.decode("ascii", "replace")
    name = host.lower()
    if name == "" or name in _LOOPBACK_NAMES or name.endswith(".localhost"):
        return True
    try:
        ipaddress.ip_address(name.split("%", 1)[0])
        return True
    except ValueError:
        return False


@pytest.fixture(autouse=True)
def no_name_lookups(request, monkeypatch):
    """Fail a test that asks a real DNS server anything.

    Batch 243. The suite calls itself offline, and 25 tests were not: every
    test in `test_page_text.py` that drives `fetch_url`, and two in
    `test_network_limit.py`, reached `is_url_permitted`'s real lookup of
    example.com. GitHub's runners resolve it, so CI was green; Codex's
    sandbox does not, and they failed there and on main alike. Three older
    files already stubbed the lookup by hand; nothing made the next one.

    AUTOUSE, for `browser_opens`' reason: the request leaves the machine,
    so no test should reach it by forgetting. The lookup is answered with
    `gaierror`, the offline answer, so nothing goes out, and the test FAILS
    at teardown naming each host -- the production code catches the
    error and refuses the URL, so without the teardown a test could pass
    on the refusal and say nothing. Request `public_dns`, or patch
    `socket.getaddrinfo` in the test, for a test that needs an answer;
    either replaces this until the test ends.

    In-process lookups only: a child process resolves for itself. Yields
    the guard, whose `looked_up` a test of the guard itself clears.
    """
    guard = NameLookupGuard()
    guard.install(monkeypatch)
    yield guard
    verdict = guard.verdict(request.node.nodeid)
    if verdict:
        pytest.fail(verdict, pytrace=False)


class NameLookupGuard:
    """`no_name_lookups`' stand-ins for the three forward lookups."""

    def __init__(self):
        self.looked_up = []

    def _refuse(self, host):
        self.looked_up.append(host.decode("ascii", "replace")
                              if isinstance(host, bytes) else str(host))
        raise socket.gaierror(socket.EAI_NONAME,
                              "the test suite looks nothing up")

    def getaddrinfo(self, host, port, family=0, type=0, proto=0, flags=0):
        if not _answers_without_dns(host, flags):
            self._refuse(host)
        return _REAL_GETADDRINFO(host, port, family, type, proto, flags)

    def gethostbyname(self, host):
        if not _answers_without_dns(host):
            self._refuse(host)
        return _REAL_GETHOSTBYNAME(host)

    def gethostbyname_ex(self, host):
        if not _answers_without_dns(host):
            self._refuse(host)
        return _REAL_GETHOSTBYNAME_EX(host)

    def install(self, monkeypatch):
        for name in ("getaddrinfo", "gethostbyname", "gethostbyname_ex"):
            monkeypatch.setattr(socket, name, getattr(self, name))

    def verdict(self, nodeid):
        """The failure to report, or None when nothing was looked up."""
        if not self.looked_up:
            return None
        return (f"{nodeid} looked up {sorted(set(self.looked_up))} through "
                f"the real resolver. The suite is offline: request the "
                f"`public_dns` fixture, or patch socket.getaddrinfo, for a "
                f"test that needs a name answered.")


#: What `public_dns` answers every name with: a global address, so
#: `is_url_permitted` clears it. The three older stubs use the same one.
PUBLIC_ADDRESS = "93.184.216.34"


@pytest.fixture
def public_dns(monkeypatch):
    """Answer every name with one public address. Numbers still parse.

    For a test that drives `fetch_url` -- or anything else behind
    `is_url_permitted` -- through the fake `httpx`, where the URL's host has
    to clear the policy check for the request to be made at all. A test
    about a PRIVATE answer patches `socket.getaddrinfo` itself, after this.

    A number in any spelling is read as one, the same way on every
    platform (`127.1` is 127.0.0.1 here on Windows too, which its own
    resolver would have sent to DNS): only names get the public answer.
    """
    def getaddrinfo(host, port, family=0, type=0, proto=0, flags=0):
        if _answers_without_dns(host, flags):
            return _REAL_GETADDRINFO(host, port, family, type, proto, flags)
        try:
            return _REAL_GETADDRINFO(host, port, family, type, proto,
                                     flags | socket.AI_NUMERICHOST)
        except (socket.gaierror, UnicodeError):
            return [(socket.AF_INET, socket.SOCK_STREAM, socket.IPPROTO_TCP,
                     "", (PUBLIC_ADDRESS, port or 0))]

    monkeypatch.setattr(socket, "getaddrinfo", getaddrinfo)


@pytest.fixture
def no_plugin_network(monkeypatch, public_dns):
    """A plugin's runner and servers without the network that holds them to
    their hosts, for the tests of everything else about them: its connector
    is a process of its own, and a machine may not let it make a network.
    tests/test_plugin_network.py is where that is tested."""
    from core import plugin_tools

    monkeypatch.setattr(plugin_tools, "open_network",
                        lambda record, contacts, settings, grant: None)


#: What the operating system, not the harness, makes in a home it is handed.
#: Windows creates the profile's `AppData` folders for any process that asks
#: the shell for one -- measured: the `powershell -NoProfile` probe that
#: `detect_shell()` runs when `tools.registry` is imported makes
#: `AppData\Roaming` under the USERPROFILE it inherits. The harness keeps
#: nothing there: its state is `~/.config/venastine` on every platform.
_OWNED_BY_THE_PLATFORM = {"AppData"} if os.name == "nt" else set()


def _home_contents(home: str) -> list:
    found = []
    for folder, dirs, files in os.walk(home):
        if folder == home:
            dirs[:] = [d for d in dirs if d not in _OWNED_BY_THE_PLATFORM]
        found.extend(os.path.relpath(os.path.join(folder, name), home)
                     for name in dirs + files)
    return sorted(found)


def _empty(home: str) -> None:
    for name in os.listdir(home):
        if name in _OWNED_BY_THE_PLATFORM:
            continue
        path = os.path.join(home, name)
        if os.path.isdir(path) and not os.path.islink(path):
            shutil.rmtree(path, ignore_errors=True)
        else:
            try:
                os.unlink(path)
            except OSError:
                pass


@pytest.fixture(autouse=True)
def nothing_written_to_home(request):
    """Fail a test that leaves anything in the home folder.

    Batch 243. The root conftest points HOME and USERPROFILE at a throwaway
    folder per process before anything is imported, so a test that forgot
    to redirect writes there instead of into the developer's real
    `~/.config/venastine`. This makes the forgetting visible: anything in
    the folder after a test fails it, by name, and the folder is emptied so
    the next test is judged on its own. Something found BEFORE a test was
    left between tests -- by a fixture wider than one test, or a thread
    that outlived its own -- and fails the next one with that said.

    A test that sets HOME to its own tmp_path is untouched by this: what it
    writes is in its tmp_path. Only writes through the inherited home count.
    """
    home = os.environ.get(SUITE_HOME_VARIABLE)
    if not home or not os.path.isdir(home):
        yield
        return
    before = _home_contents(home)
    if before:
        _empty(home)
        pytest.fail(
            f"{before} appeared in the suite's home folder between tests, "
            f"before {request.node.nodeid} ran: a fixture wider than one "
            f"test, or a thread outliving its test, wrote through HOME.",
            pytrace=False)
    yield
    after = _home_contents(home)
    if after:
        _empty(home)
        pytest.fail(
            f"{request.node.nodeid} wrote {after} into the home folder. "
            f"Tests must not write the user's home: redirect HOME and "
            f"USERPROFILE to tmp_path, or move the module path that was "
            f"computed from it.", pytrace=False)


@pytest.fixture(autouse=True)
def clear_scholar_cache():
    """Drop §45's OpenAlex response cache between tests.

    `_net_common.TTLCache.clear` exists for exactly this and says why:
    a test must not inherit a previous test's answers. This cache is
    module-level and keyed by request, so without the reset a test that
    injects a FAILING fetch is served the payload a passing test cached a
    moment earlier -- and asserts happily against a fake it never
    called.
    """
    from core.reasoning import scholar

    scholar._cache.clear()
    yield
    scholar._cache.clear()


@pytest.fixture(autouse=True)
def no_openalex_key(monkeypatch):
    """ROADMAP_v3 §107 (OA1): no developer's real OpenAlex key in a test.

    The lookup reads `OPENALEX_API_KEY` from the environment first, so a
    key exported in the shell that runs the suite would ride in a test's
    request headers and decide whether it is keyed -- a result set by
    machine state nobody wrote down. The `.env` half is pinned by the
    tests that reach the real transport (`test_scholar.py`'s `openalex`
    fixture), because pinning `env_secrets.ENV_FILE` here would make the
    tests that read a `.env` from their working directory pass unread.
    """
    monkeypatch.delenv("OPENALEX_API_KEY", raising=False)


@pytest.fixture(autouse=True)
def clear_network_tool_caches():
    """Drop the three built-in network tools' caches between tests.

    Same reason as `clear_scholar_cache` above, and it should have been
    here with it: `arxiv._cache` and `web_search._cache` have been
    module-level and uncleared since they were written, so a test that
    stubs a FAILING provider could be served a payload an earlier test
    cached and pass against a fake it never called. Nothing had tripped on
    it because no two tests in one process had used the same query.

    ROADMAP_v3 §51 made it load-bearing rather than latent: `fetch_url`
    gained a body cache (PG5), paging tests turn on what is and is not
    held, and the cache keys now carry a page (PG9) -- so a leaked entry
    would make a paging assertion pass for the wrong reason, which is the
    one failure a paging test cannot tolerate.
    """
    from tools.builtin import arxiv, fetch_url, web_search

    def drop():
        arxiv._cache.clear()
        web_search._cache.clear()
        fetch_url._body_cache.clear()

    drop()
    yield
    drop()


@pytest.fixture(autouse=True)
def robots_txt_not_asked(monkeypatch):
    """ROADMAP_v3 §136: every site's robots.txt reads as a 404, unless a
    test puts `_robots._read` back (tests/test_robots_txt.py).

    THE CHECK STILL RUNS -- `respect_robots_txt` stays at config.yaml's
    `true` and every fetch_url test passes through `_robots.refusal` and its
    cache. Only the network read is replaced, because each test that fakes
    the transport fakes the pages it means, and a robots.txt request it did
    not mean would land on its fake: a counted call, a redirect sequence
    one hop off, a body served as robots.txt.
    """
    from tools.builtin import _robots

    _robots.clear()
    monkeypatch.setattr(
        _robots, "_read",
        lambda origin: _robots.Site(origin + "/robots.txt", _robots.ALLOW_ALL,
                                    "the suite asks no robots.txt"))
    yield
    _robots.clear()


@pytest.fixture(autouse=True)
def hosts_not_paced(monkeypatch):
    """ROADMAP_v3 §107 (OA2): no per-host or per-service turn is waited for,
    unless a test puts `_net_common._take` back (tests/test_host_pacing.py).

    `robots_txt_not_asked`'s reason, one layer down: each test fakes its
    transport, and two requests to one host -- two redirect hops, two
    scholarly lookups, a retry -- would otherwise wait out a real second
    between them. Everything else about the request still runs: which pace
    it would take is `host_pace`'s, which nothing here replaces.
    """
    from tools.builtin import _net_common

    monkeypatch.setattr(_net_common, "_take", lambda name, interval_s: None)


@pytest.fixture(autouse=True)
def isolated_network_ledger(tmp_path_factory, monkeypatch):
    """A fresh, TIMERLESS network ledger for every test (ROADMAP_v3 §53).

    Every meter ships off, so most tests never touch this. It exists for
    the ones that turn a meter on, and for two failures they would
    otherwise reach. The module's own ledger is written into the user's
    `~/.config/venastine`, which no test may touch; and its flush runs on a
    real sixty-second timer, which is the wall-clock half of the TUI-flake
    pair -- a flush firing into the next test, or a daemon thread left
    holding the lock at the end of the run. A test that needs time to move
    builds its own `Ledger` with a fake clock.

    UNDER THE SESSION'S BASE TEMP, NOT `tmp_path`: requesting `tmp_path`
    here would create a directory for each of nine thousand tests to hold a
    file almost none of them write, and would put that file in the one
    directory a test may list. The ledger makes its directory only when it
    first flushes.
    """
    import uuid

    from tools.builtin import _net_common

    where = tmp_path_factory.getbasetemp() / f"ledger-{uuid.uuid4().hex}"
    ledger = _net_common.Ledger(path=str(where / "network.db"),
                                timers=False)
    monkeypatch.setattr(_net_common, "LEDGER", ledger)
    yield ledger


def _clear(*names):
    """A reset for memos that are containers: empty each in place, so a
    name some other module imported keeps pointing at the live object."""
    def reset(module):
        for name in names:
            getattr(module, name).clear()
    return reset


def _assign(name, value):
    """A reset for a memo that is a rebound scalar."""
    return lambda module: setattr(module, name, value)


#: Every module-level memo in production that no OTHER autouse fixture here
#: resets (#233), as (module, the names, how to reset them). Each was reset
#: before this only by a fixture in the file that tests it -- or, for
#: `_image_notices_shown`, by nothing -- so a test anywhere else inherited
#: whatever the last test on its worker left, and `--dist loadscope` decides
#: who that was. tests/test_process_memos.py holds this list and the other
#: fixtures' to the tree in both directions: a NEW memo fails there until it
#: is added here, given to the fixture that owns its module, or exempted.
PROCESS_MEMOS = (
    # facts.yaml as it was parsed, and the old names the live config.yaml
    # still had when it was last read (ROADMAP_v4 §177). One file never
    # changes in a run; the other follows whatever a test loaded.
    ("config_schema", ("_facts", "_moved"),
     lambda module: (setattr(module, "_facts", None),
                     setattr(module, "_moved", None))),
    # The last parse of config.yaml. Keyed on the file's stamp, so a
    # leftover is usually right -- and wrong for two same-size writes inside
    # one timestamp tick, which is why the module has its own reset.
    ("config_edit", ("_document_cache",),
     lambda module: module.forget_document()),
    # Whether the INSTALLED google-genai can carry a thinking budget, asked
    # once; three files set it by hand to test both answers.
    ("core.client", ("_google_budget_support",),
     _assign("_google_budget_support", None)),
    # §83: an ineligible ChatGPT account hears the whole story once.
    ("core.client", ("_ineligible_explained",),
     _assign("_ineligible_explained", False)),
    # §137 (MA4): the ChatGPT account this process -- this window -- uses.
    # A test signing in an account must not hand the next test its choice.
    ("core.chatgpt_auth", ("_window",), _assign("_window", None)),
    # Warn-once and log-once sets: a test asserting the first warning must
    # not depend on no earlier test on its worker having earned it.
    ("core.compaction", ("_context_window_warned", "_floor_warned",
                         "_read_warned", "_yield_logged"),
     _clear("_context_window_warned", "_floor_warned", "_read_warned",
            "_yield_logged")),
    # The headless and image notices, deduplicated on what they report, and
    # §95's echo hint, logged once per (provider, model).
    ("core.loop", ("_headless_notices_shown", "_image_notices_shown",
                   "_reasoning_only_warned"),
     _clear("_headless_notices_shown", "_image_notices_shown",
            "_reasoning_only_warned")),
    # What register_all() recorded so unregister_all() removes exactly that.
    ("mcp_client.registration", ("_registered",), _clear("_registered")),
    # ROADMAP_v4 §166 (PN11): the marketplace listing, reused for five
    # minutes. A leftover would answer the next test from another server.
    ("core.plugin_source", ("_trees",),
     lambda module: module.clear_cache()),
    # §166 slice 2 (PN20, PN24): the tools a plugin registered, and the
    # runner processes this one started. A leftover would be a live
    # process another test calls into, and a tool in the global registry
    # that no installed plugin backs.
    ("core.plugin_tools", ("_registered", "_runners"),
     lambda module: module.reset()),
    # §166 (PN61): what each plugin's connections came to this session.
    ("core.plugin_network", ("_seen",), lambda module: module.reset()),
    # §166 slice 3 (PN30): the MCP servers this process started for
    # plugins. A leftover is a live server another test calls into.
    ("core.plugin_mcp", ("_servers",), lambda module: module.reset()),
    # Batch 255 (PN42): the staging folders this process owns, each an open
    # descriptor holding its lock. A leftover would be a lock another
    # test's sweep finds held, and a descriptor nobody closes.
    ("core.plugin_store", ("_owned",), lambda module: module.reset()),
    # D15's per-tool approval defaults for dynamically named tools, through
    # the module's own function: with no arguments it drops all of them.
    ("security.permissions", ("_dynamic_approval_defaults",),
     lambda module: module.clear_dynamic_approval_defaults()),
    # Arms apply_cli()'s change-after-read guard. `_posture` itself is
    # restored by every seam that changes it (see test_process_memos.py).
    ("security.posture", ("_read",), _assign("_read", False)),
    # An unlocked store's plaintext, through the one function that zeroes
    # it (SS60's single exit). A test must never inherit an unlocked store.
    ("security.secrets", ("_state",), lambda module: module.lock()),
    # ROADMAP_v4 §166 (PN56): plugins whose question for the passphrase was
    # dismissed this session.
    ("core.plugin_credentials", ("_dismissed",),
     lambda module: module._dismissed.clear()),
    # ROADMAP_v3 §143 (HK5): git's answer for each repository's hooks
    # folder, held until its configuration changes. Keyed on the file
    # stamps, so a leftover is usually right -- and wrong for two same-size
    # writes inside one timestamp tick, `config_edit`'s case above.
    ("security.git_hooks", ("_cache",),
     lambda module: module.clear_cache()),
)


def _reset_process_memos():
    """Only modules ALREADY IMPORTED: one that is not has nothing to forget,
    and importing it here would charge its import to every test."""
    import sys

    for module_name, _names, reset in PROCESS_MEMOS:
        module = sys.modules.get(module_name)
        if module is not None:
            reset(module)


@pytest.fixture(autouse=True)
def reset_process_memos():
    """Reset every memo in PROCESS_MEMOS before and after each test (#233).

    `isolate_sandbox_probes` made this argument for its own module and won
    it (batch 107): "the first test's answer would be the only one any of
    them measured". This fixture applies it to the rest of the tree, as a
    REVIEWED list rather than a loop over module attributes, because each
    entry has a meaning -- one is a security store, one arms a guard -- and
    the reset for each is chosen, not assumed."""
    _reset_process_memos()
    yield
    _reset_process_memos()


def _sandbox_probe_defaults():
    """The answer every test gets from the three sandbox probes.

    NOT A NEUTRAL CHOICE AND NOT A GUESS -- measured, batch 107, by running
    the affected files under each candidate. A working Docker is what this
    suite has always been written against: with `RuntimeProbe("docker")`
    those files are 1026 passed, and with "no runtime available" four fail
    (`test_declared_network` x3 and `test_wsl_backend`'s container notice),
    because `_shell_approval_check` returns False at
    `if containment == UNAVAILABLE` and a call that should ask reads as
    auto-approved. `known_runtime()` returning "docker" rather than
    "podman" is the other half: `test_session_backends`' argv asserts the
    CLI by name.

    WSL and SSH go the other way for the same reason -- off by default in
    `config.yaml`, so "nothing configured" is the state the suite assumes.
    Their reason strings are the ones the real probes compose for an empty
    machine, so a message built from one still reads correctly.
    """
    from security import sandbox

    return types.SimpleNamespace(
        runtime=sandbox.RuntimeProbe("docker"),
        wsl=sandbox.WslProbe(
            None,
            "`wsl.exe -l -q` did not answer, so WSL is not installed or "
            "its service is not running"),
        ssh=sandbox.SshProbe(
            None, reason="no SSH target is set up. Add one with `/ssh`"),
    )


@pytest.fixture
def sandbox_probe_defaults():
    """The constants `isolate_sandbox_probes` installs, for the tests that
    assert them. Not autouse: only `test_probe_isolation.py` needs the
    values, and every other test only needs them to be the same ones."""
    return _sandbox_probe_defaults()


@pytest.fixture(autouse=True)
def isolate_sandbox_probes():
    """Give every test the same answer from the three sandbox probes.

    `security/sandbox.py` memoises three LIVE subprocess probes in module
    globals -- `_runtime_probe`, `_wsl_probe` and `_ssh_probe` -- each set
    once per process and never reset. Until this fixture nothing here reset
    any of them: the only resets were fixtures scoped to single classes in
    the files that test the probes themselves, whose docstring gives the
    general reason ("otherwise the first test's answer would be the only
    one any of them measured") with nothing applying it generally.

    AND TWO QUARANTINES SINCE BATCH 142 (S02-10). Slices 5a and 5b added
    `_ssh_auth_rejected` and `_sudo_rejected`, with the same process
    lifetime and the same reach into behaviour, and this fixture did not
    know about them -- the resets were an autouse fixture inside
    `test_sudo.py` and two opt-in fixtures in `test_ssh_backend.py`, whose
    docstring reasons in FILE scope about state that is global to the
    process. `ssh_available()` reads `_ssh_auth_rejected` before it looks
    at the posture or the probe, so one left behind defeats the fixed
    answer installed below, and `--dist loadscope` puts many files in one
    worker. Latent at the time it was found -- tripping the SSH one needs
    a stored credential, which only that file arranges, and it clears on
    teardown -- which is exactly why the enumeration test in
    `test_probe_isolation.py` comes with this: the list is maintained by
    hand against a module that keeps gaining state, and nobody edited the
    fixture, which is why nothing surfaced it.

    SO THE SUITE'S RESULT DEPENDED ON A DAEMON. Measured in batch 106
    across four full WSL runs: which tests fail there is decided by
    COLLECTION ORDER, because collection order decides which test runs the
    one live probe and therefore what the ~5,900 after it inherit; adding
    a test file moved the cohort. Measured again in batch 107, and the
    Windows half was the part nobody had seen -- a full run at HEAD failed
    four tests purely because Docker Desktop was not running that morning,
    where the same commit had been green the day before. This was never a
    WSL quirk. It is the suite asking a live daemon what to assert.

    AND IT READS AS A REAL DEFECT WHEN IT IS NOT, which is why this is
    worth the words. `_shell_approval_check` returns False at
    `if containment == UNAVAILABLE`, so a test asserting "this call asks
    for approval" sees "auto-approved" -- an approval-gate failure with
    nothing whatever to do with approval.

    A FIXED ANSWER rather than a reset to None, and the difference is the
    point. Resetting would make every incidental caller re-probe, at up to
    three `info` calls of ten seconds each, and would still leave the
    answer decided by whether a daemon replied on a loaded machine.
    Measured: one full Windows run performed two live container probes,
    both from incidental callers; every other probe call in it came from
    the classes that patch `subprocess.run` and measure their own mocks.
    Nothing exercises a live probe on purpose, so a constant costs no
    coverage -- `TestDockerAvailable` and `TestTheContainerRuntime` call
    `_reset_*` themselves and still drive the real detector.

    THE `_reset_*` HELPERS RUN FIRST rather than the globals being assigned
    directly, because two of them own more than a memo: `_reset_wsl_probe`
    also clears `_wsl_workspace_memo`'s lru_cache, whose entries name the
    distro that resolved them, and `_reset_ssh_probe` also unlinks the
    known_hosts file the probe wrote.

    SETUP ONLY, where `clear_network_tool_caches` above does both ends, and
    the asymmetry is forced rather than casual. `monkeypatch` is created by
    an earlier autouse fixture in this file, so it is undone AFTER this one
    tears down -- and `test_wsl_backend.py`'s `wsl_on` replaces
    `_wsl_workspace` with a plain lambda. That one stopped mattering in
    batch 142, when the cache moved to `_wsl_workspace_memo` so a FAILED
    translation could not enter it, but the asymmetry stands on the
    general argument: softening a reset to a `getattr` to suit a fixture
    is exactly what `ARCHITECTURE.md` warns against, and a teardown buys
    nothing here anyway, since the next test's setup installs the answer
    before it can read one.
    """
    from security import sandbox

    def install():
        sandbox._reset_runtime_probe()
        sandbox._reset_wsl_probe()
        sandbox._reset_ssh_probe()
        # The two quarantines, through their own helpers for the
        # reason the three above go through theirs.
        sandbox._reset_ssh_auth_quarantine()
        sandbox._reset_sudo_quarantine()
        defaults = _sandbox_probe_defaults()
        sandbox._runtime_probe = defaults.runtime
        sandbox._wsl_probe = defaults.wsl
        sandbox._ssh_probe = defaults.ssh

    install()


#: How `core/shell_sessions.py` names a session's threads, and how long they
#: get to end once the session is closed.
_SESSION_THREADS = ("shell-session-", "subagent-session-")
_SESSION_THREAD_GRACE_S = 5.0


@pytest.fixture(autouse=True)
def sessions_end_with_their_test(request, monkeypatch):
    """Close every session manager a test made, once the test is over.

    A session's supervisor thread asks its process whether it has ended, and
    the suite's managers ask every 10 ms so that a test does not wait on one.
    A fake process ends only when the test says so, and most of the tests that
    start one have no reason to. So the threads stayed for the rest of the
    worker's life, 55 of them on one worker by the end of a run.

    That made every later Textual test slow. `pilot.pause()` waits until the
    process uses under 1 ms of CPU in a 20 ms step, or for 1 s. A handful of
    those threads is enough to keep it above that, so each pause took the full
    second. Measured on 4 cores with 3 workers: 13:30 for the suite with the
    threads left running and 7:38 with them ended, the same tests passing.

    FAILS A TEST WHOSE SESSION OUTLIVES IT EVEN SO, by name: a process whose
    `kill` does not end it, or one started on the process-wide manager, which
    is not closed here because closing is for good. End that one in the test.
    """
    made = []
    original = shell_sessions.SessionManager.__init__

    def init(self, *args, **kwargs):
        original(self, *args, **kwargs)
        made.append(self)

    monkeypatch.setattr(shell_sessions.SessionManager, "__init__", init)
    yield
    deadline = time.monotonic() + _SESSION_THREAD_GRACE_S
    for manager in made:
        if manager.live_rows():
            # The test's sink may be an app that is gone by now.
            manager.set_sink(None)
            manager.close(budget_s=max(0.0, deadline - time.monotonic()))
    left = []
    for thread in threading.enumerate():
        if thread.name.startswith(_SESSION_THREADS):
            thread.join(max(0.0, deadline - time.monotonic()))
            if thread.is_alive():
                left.append(thread.name)
    if left:
        pytest.fail(
            f"{request.node.nodeid} left {left} running. A session that "
            f"outlives its test slows every Textual test after it on the "
            f"same worker: end its process in the test.", pytrace=False)


@pytest.fixture(autouse=True)
def isolate_pipeline_models(tmp_path_factory, monkeypatch):
    """Point the remembered critic/embedder store somewhere disposable.

    isolate_model_windows' argument, fourth instance, and here the stakes
    are higher than a threshold: since §45 the orchestrator resolves the
    CRITIC pair through this store BEFORE config.CRITIC_MODEL, so without
    the redirect every routing test in the suite would depend on whether
    the person running it had ever typed /critic -- and a `/embedder`
    test's write would land in their real
    ~/.config/venastine/pipeline_models.json.

    A FILE PER TEST for the same reason as its three siblings: both
    commands write on every use, and a shared file would let one test's
    choice decide another test's provider.
    """
    from core import pipeline_models

    path = tmp_path_factory.getbasetemp() / f"pipeline-models-{next(_ui_prefs_counter)}.json"
    monkeypatch.setattr(pipeline_models, "store_path", lambda: str(path))
    return path


@pytest.fixture(autouse=True)
def isolate_research_artifacts(tmp_path_factory, monkeypatch):
    """Keep automatically exported settings out of the checkout's output directory."""
    import config

    monkeypatch.setattr(config, "OUTPUT_DIR", str(tmp_path_factory.getbasetemp() / "research-output"))


@pytest.fixture(autouse=True)
def isolate_launch_notices(tmp_path_factory, monkeypatch):
    """Point the once-only launch notices (ROADMAP_v3 §123, WD4) at a store
    that has ALREADY SHOWN them.

    The sibling stores above start each test empty; this one starts each
    test as a returning user, and the difference is the point. The shipped
    workspace is the launch folder, so an empty store would put the
    workspace sentence into every launch a test drives -- every TUI mount
    and every CLI run -- and a test reading its transcript would be reading
    a sentence it never asked about. One shared file, written once and never
    written again: `_record` writes only for a notice not yet shown. A test
    of the notice itself points `store_path` at a file of its own.
    """
    from core import launch_notices

    path = tmp_path_factory.getbasetemp() / "launch-notices-shown.json"
    if not path.exists():
        path.write_text(json.dumps({"version": launch_notices.STORE_VERSION,
                                    "shown": {launch_notices.WORKSPACE_IS_LAUNCH_FOLDER:
                                              "2026-11-29T00:00:00+00:00"}}),
                        encoding="utf-8")
    monkeypatch.setattr(launch_notices, "store_path", lambda: str(path))
    return path


@pytest.fixture(autouse=True)
def isolate_provider_check(tmp_path_factory, monkeypatch):
    """Give the launch provider check a keyed copy of providers.json.

    isolate_ui_preferences' second reason, arriving through a second door.
    Since batch 44 VenastineApp.__init__ calls provider_startup_issues()
    against the pair it resolved, so EVERY app built in a test reads the
    developer's own providers.json -- and the shipped one carries empty
    keys, so `test_a_healthy_mount_adds_no_warning_lines` would pass on a
    machine with a real ANTHROPIC key and fail on one without. A suite
    result that depends on whose checkout it runs in.

    The copy is the REAL file's entries with every empty key filled, so
    what a test sees is the shipped roster in its healthy state; a test
    that wants a finding writes its own file and repoints the attribute.

    LEFT ALONE WHEN THE FILE IS ABSENT, deliberately. A fresh clone with
    no providers.json fails twelve tests with "No providers configured"
    (AGENTS.md says so, and says which), and that is a real contract about
    a real setup step -- synthesising a roster here would quietly repair
    it and the note would go stale without anything failing.
    """
    import json

    import credentials

    # The checkout's own file, by its old default name: since ROADMAP_v3
    # §124 the attribute is None unless AGENT_PROVIDERS_FILE names one, and
    # the roster this copies is still the file a checkout carries.
    source = credentials.LLM_PROVIDERS_FILE or credentials.LEGACY_FILE_NAME
    if not os.path.exists(source):
        return None
    with open(source, encoding="utf-8") as f:
        data = json.load(f)
    for entry in data.values():
        if isinstance(entry, dict) and not entry.get("API_KEY"):
            entry["API_KEY"] = "test-key-not-a-real-credential"

    path = tmp_path_factory.getbasetemp() / f"providers-{next(_ui_prefs_counter)}.json"
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f)
    monkeypatch.setattr(credentials, "LLM_PROVIDERS_FILE", str(path))
    return path


class MemoryKeystore:
    """An OS keystore that lives in a dict, for the provider store's tests
    and as the one every other test gets (ROADMAP_v3 §124)."""

    name = "a test keystore"

    def __init__(self):
        self.entries = {}

    def get(self, account):
        return self.entries.get(account)

    def set(self, account, value):
        self.entries[account] = value

    def delete(self, account):
        self.entries.pop(account, None)


@pytest.fixture(autouse=True)
def isolate_provider_store(tmp_path_factory, monkeypatch):
    """The encrypted provider store, somewhere disposable, keyed by a
    keystore in memory, with nothing to import (ROADMAP_v3 §124).

    THREE DOORS, EACH TO SOMETHING REAL. `store_path` would put a test's
    store in the developer's `~/.config/venastine`; `keystore_factory` would
    write the data key into their Credential Manager, Keychain or Secret
    Service -- and, measured on this project's WSL, block a test for good on
    a Secret Service with no desktop; and `legacy_files` would find the
    checkout's own `providers.json` in the launch folder and IMPORT AND
    DELETE it. Since ROADMAP_v3 §147 it reads only the shared file, and a
    fourth door is `launch_folder_file`, which reads the checkout's own
    `providers.json` to name it at launch. A test that wants the real pair
    asks for `real_legacy_files`.

    The store is a path per test and nothing is made until something
    writes, so the common case costs a lambda.
    """
    import credentials
    import provider_store

    path = (tmp_path_factory.getbasetemp()
            / f"provider-store-{next(_ui_prefs_counter)}" / "providers.db")
    keystore = MemoryKeystore()
    monkeypatch.setattr(provider_store, "store_path", lambda: str(path))
    monkeypatch.setattr(provider_store, "keystore_factory", lambda: keystore)
    monkeypatch.setattr(credentials, "legacy_files", lambda: [])
    monkeypatch.setattr(credentials, "launch_folder_file", lambda: None)
    monkeypatch.setattr(credentials, "_store_problem", None)
    provider_store.close_all()
    yield keystore
    provider_store.close_all()


def save_ssh_target(**fields):
    """Save one SSH target and make it the active one (ROADMAP_v3 §149).

    What a test did by setting the `config.SSH_*` attributes before those
    keys were retired. `name` defaults to the host, as the import of the
    retired keys names a target, and `stored` to "nothing stored", the state
    slice 4's tests were written against. Goes through the store's own
    `put` and `use`, so the backend hears of it as it would of `/ssh`.
    """
    import ssh_targets

    fields.setdefault("name", fields.get("host"))
    fields.setdefault("stored", (False, False, False))
    target = ssh_targets.Target(**fields)
    ssh_targets.put(target)
    ssh_targets.use(target.name)
    return target


@pytest.fixture(autouse=True)
def isolate_ssh_targets(tmp_path_factory, monkeypatch):
    """The SSH targets store (ROADMAP_v3 §149), a file per test that
    nothing has made yet.

    `ssh_targets.store_path()` resolves `~/.config/venastine` at call time,
    so a test that saved a target without this would write into the root
    conftest's throwaway home -- which `nothing_written_to_home` fails the
    test for -- and the next test on the worker would find it there. Named
    through the variable the module reads, `AGENT_SSH_TARGETS_FILE`, so a
    test of the default path deletes it. The sandbox's read of the active
    target is forgotten by `isolate_sandbox_probes`, through
    `_reset_ssh_probe`.
    """
    import ssh_targets

    path = (tmp_path_factory.getbasetemp()
            / f"ssh-targets-{next(_ui_prefs_counter)}" / "ssh_targets.json")
    monkeypatch.setenv(ssh_targets.FILE_VARIABLE, str(path))
    # ST10: `--ssh-target`'s pick lasts one launch, which in the suite is
    # one test.
    monkeypatch.setattr(ssh_targets, "_launch", None)
    return path


@pytest.fixture
def real_legacy_files(monkeypatch):
    """`credentials.legacy_files` as it ships, and `launch_folder_file`
    beside it (§147), for the tests of them -- each of which must chdir and
    redirect HOME first."""
    import credentials

    monkeypatch.setattr(credentials, "legacy_files",
                        _REAL_LEGACY_FILES)
    monkeypatch.setattr(credentials, "launch_folder_file",
                        _REAL_LAUNCH_FOLDER_FILE)
    return _REAL_LEGACY_FILES


def _capture_real_legacy_files():
    import credentials

    return credentials.legacy_files


def _capture_real_launch_folder_file():
    import credentials

    return credentials.launch_folder_file


_REAL_LEGACY_FILES = _capture_real_legacy_files()
_REAL_LAUNCH_FOLDER_FILE = _capture_real_launch_folder_file()


@pytest.fixture
def real_harness_tier(tmp_path, monkeypatch):
    """A project tier in tmp with the HARNESS TIER LEFT REAL (#5).

    For tests that call config_loader.initialize() to load the shipped
    agents and skills -- the honest instinct, per TECHNICAL_DEBT item 10:
    those sites exist so the real .md files are parsed, not stubbed. What
    they must NOT do is point at the working directory, where a trusted
    `.venastine/` on some developer's checkout would silently feed every
    one of them configuration nobody wrote for the tests.

    Redirects HOME/USERPROFILE only. That single mechanism is sufficient
    by construction: BOTH remaining paths resolve through expanduser("~")
    at call time -- config_loader._user_config_dir() and the trust store
    (workspace_trust._trust_store_path) -- so a fresh tmp home empties
    the user tier AND un-trusts everything with two lines. The explicit
    `_user_config_dir` lambda some fixtures also patch adds nothing here;
    it exists for tests that want the user tier somewhere HOME would not
    put it.

    DELIBERATELY does NOT touch HARNESS_ROOT: redirecting it (as
    _redirect_roots does for loader unit tests) would empty the very tier
    this fixture exists to load for real. Returns the tmp PROJECT dir --
    callers keep their own initialize(str(project)) exactly where it was,
    because several of them initialize at a specific moment relative to
    writing files.
    """

    home = tmp_path / "home"
    monkeypatch.setenv("USERPROFILE", str(home))
    monkeypatch.setenv("HOME", str(home))
    project = tmp_path / "project"
    project.mkdir()
    return project


# ---------------------------------------------------------------------------
# ---- Fake provider client builders (for tests that drive call_model) ---
# ---------------------------------------------------------------------------

def make_fake_anthropic_client(response_blocks=None, usage=None):
    """Returns a fake Anthropic-shaped client whose messages.create()
    pops one response per call. `response_blocks` is a list of lists:
    each inner list is the content blocks for one response.
    """
    import conftest as root_conftest
    # Reuse the root conftest's fakes so the call surfaces are consistent.
    client = root_conftest._FakeAnthropicClient()
    fake_responses = [
        root_conftest._FakeAnthropicResponse(content_blocks=blocks, usage=usage)
        for blocks in (response_blocks or [[]])
    ]
    client.messages.set_responses(fake_responses)
    return client


def make_fake_openai_client(texts=None, tool_calls_list=None, usages=None):
    """Fake OpenAI client. texts: list[str], one per response.
    tool_calls_list: list of lists, each inner list matches OpenAI's
    `choice.message.tool_calls` entry shape (id/function.name/function.arguments)."""
    import conftest as root_conftest

    client = root_conftest._FakeOpenAIClient()

    openai_tool_calls_list = []
    for tc_list in (tool_calls_list or [None] * (len(texts) if texts else 1)):
        if tc_list is None:
            openai_tool_calls_list.append(None)
            continue
        # tc_list: list of {"id", "name", "arguments"}
        # Convert to the fake OpenAI shape that core/client.py reads as
        # tc.id, tc.function.name, tc.function.arguments
        blocks = []
        for tc in tc_list:
            args = tc.get("arguments", "{}")
            if isinstance(args, dict):
                import json
                args = json.dumps(args)
            block = types.SimpleNamespace(
                id=tc["id"],
                function=types.SimpleNamespace(name=tc["name"], arguments=args),
            )
            blocks.append(block)
        openai_tool_calls_list.append(blocks)

    texts = texts or [""]
    fake_responses = [
        root_conftest._FakeOpenAIResponse(
            text=texts[i] if i < len(texts) else "",
            tool_calls=openai_tool_calls_list[i] if i < len(openai_tool_calls_list) else None,
            usage=(usages[i] if usages and i < len(usages) else {"input_tokens": 100, "output_tokens": 50}),
        )
        for i in range(len(texts))
    ]
    client.chat.completions.set_responses(fake_responses)
    return client


@pytest.fixture
def fake_anthropic_factory():
    return make_fake_anthropic_client


@pytest.fixture
def fake_openai_factory():
    return make_fake_openai_client


# ---------------------------------------------------------------------------
# ---- Fake memory for _run() tests ----------------------------------------
# ---------------------------------------------------------------------------

class FakeMemory:
    """Stands in for ConversationMemory when driving RunAgentLoop._run().

    Logs which add_* path the loop took so tests can assert on behaviour,
    and persists nothing. `messages` is whatever `_next_messages` holds --
    empty by default, because most loop tests never feed history back and
    the fake client ignores it.

    ONE class, in conftest. It was three near-identical copies in
    test_loop_stop_conditions, test_loop_tool_dispatch and
    test_streaming_loop, and §21 gave _run() three new things to call on a
    memory -- which meant editing the same fake in three files or watching
    43 tests fail on an AttributeError. Exactly the duplication that made
    the FakeStorage patch list drift in the same section.
    """

    def __init__(self, thread_id=None, kind="chat", **lineage):
        # §27: accepts ConversationMemory's real signature, because
        # stream_deep_research_mode() now constructs one WITH a kind and a
        # doubled class that refuses the kwarg fails inside the loop rather
        # than in the test that installed it. Recorded rather than ignored
        # so a test can assert what a code path created.
        #
        # §47's three lineage kwargs are SWALLOWED rather than
        # enumerated, for registry.dispatch()'s stub reason: a double
        # that lists every argument breaks on each one added, and what
        # this class is for is the add_* path the loop took.
        self.lineage = lineage
        self.user_messages = []
        self.harness_messages = []  # list of (text, harness record)
        self.assistant_messages = []
        self.tool_results = []  # list of (tool_call_id, result)
        self.attached_images = []  # list of (tool_call_id, media_type, data)
        self._next_messages = []
        self.thread_id = thread_id or uuid4()
        self.kind = kind
        # ROADMAP_v2 §21. Zero means "never measured", so the compaction
        # trigger falls back to a character estimate of `messages` -- which
        # is empty here, so compaction never fires and every pre-§21 loop
        # test is unaffected. A test that WANTS compaction sets this.
        self.last_input_tokens = 0
        self.recorded_tokens = []
        # ROADMAP_v3 §128 (CX1): whether last_input_tokens is an estimate,
        # and each estimate recorded, in order.
        self.input_tokens_estimated = False
        self.recorded_estimates = []
        # Batch 27 (#4): mirrors the real memory's session-scoped billing
        # accumulator -- same shape, same scope (per object, never
        # persisted), so growth tests can assert the thread total.
        self.billed_tokens = 0
        self.checkpoints_applied = 0
        # Batch 91. What the loop recorded as this run's failure, in order.
        self.failures = []

    def add_user_message(self, text):
        self.user_messages.append(text)

    def add_harness_message(self, text, harness):
        """ROADMAP_v3 §95 (RO2): the loop writes one inside a turn to ask
        the model to follow a reasoning-only reply. Recorded beside the
        person's messages rather than among them, as the real row is marked
        apart from them."""
        self.harness_messages.append((text, harness))

    def mark_turn_failed(self, error):
        self.failures.append(error)

    def add_assistant_message(self, response):
        self.assistant_messages.append(response)

    def add_tool_result(self, tool_call_id, result):
        self.tool_results.append((tool_call_id, result))

    def attach_image(self, tool_call_id, media_type, data):
        # ROADMAP_v3 §81 (IM3). Recorded, never paired with a result: this
        # double has no rows, and what a loop test asks is what was held.
        self.attached_images.append((tool_call_id, media_type, data))

    def record_input_tokens(self, tokens):
        self.recorded_tokens.append(tokens)
        if tokens:
            self.last_input_tokens = tokens
            self.input_tokens_estimated = False

    def record_input_estimate(self, tokens):
        self.recorded_estimates.append(tokens)
        self.last_input_tokens = max(0, int(tokens))
        self.input_tokens_estimated = True

    def record_billed(self, tokens):
        self.billed_tokens += int(tokens or 0)

    def apply_checkpoint(self):
        self.checkpoints_applied += 1

    def completed_turns(self):
        """Stand-in for the archive-derived count (§21 M11).

        This fake has no archive, so it counts its own message list --
        which is only equivalent because a fake thread never carries a
        checkpoint summary. A test that needs the real arithmetic wants
        tests/test_storage_e2e.py, which runs against real storage."""
        return sum(1 for m in self._next_messages
                   if m.get("role") == "user") - 1

    @property
    def messages(self):
        return self._next_messages


# ---------------------------------------------------------------------------
# ---- Fake storage for memory-state tests --------------------------------
# ---------------------------------------------------------------------------

class FakeStorage:
    """Replaces storage.py for memory-state tests. Logs every call so
    tests can assert on the write-through contract without touching a
    real database.

    This deliberately lives in tests/conftest.py (not in core/memory.py)
    because production code should never need a fake database. Tests
    install it via monkeypatch on the `storage` symbols imported by
    core.memory.
    """

    def __init__(self):
        self.created_threads = []
        self.saved_messages = []  # list of (thread_id, role, content, name, tool_call_id)
        self._threads = {}        # thread_id -> True (existence tracker)
        self._thread_created_at = {}  # thread_id -> datetime
        self._thread_last_activity = {}  # thread_id -> datetime or None (#32)
        self._thread_kind = {}    # thread_id -> "chat" / "research_pass" / "subagent" (§27)
        # §47: thread_id -> (parent_thread_id, parent_call_id, agent_name),
        # mirroring the three nullable columns. Recorded for the same
        # reason `kind` is: a test asserting WHO spawned a run should not
        # need a database to see it.
        self._thread_lineage = {}
        self._messages_by_thread = {}  # thread_id -> list of neutral-shape dicts
        self._thread_extra = {}   # thread_id -> dict (extra_data mirror)
        self._checkpoints = {}    # thread_id -> the latest CompactionCheckpoint (§21)
        self._thread_summaries = {}  # thread_id -> the latest ThreadSummary (§21c)
        self._memories = []       # UserMemory rows, oldest first (§21b)

    def create_thread(self, kind="chat", *, parent_thread_id=None,
                      parent_call_id=None, agent_name=None):
        from datetime import datetime
        from uuid import uuid4
        thread_id = uuid4()
        self.created_threads.append(thread_id)
        self._threads[thread_id] = True
        self._thread_created_at[thread_id] = datetime.now(UTC)
        # §27: recorded, so a test can assert WHAT a code path created
        # without a real database. Mirrors production's column default.
        self._thread_kind[thread_id] = kind
        # (#32) Mirrors production's nullable column: NULL until the first
        # message lands, which is what save_message stamps.
        self._thread_last_activity[thread_id] = None
        self._messages_by_thread[thread_id] = []
        self._thread_extra[thread_id] = {}
        # §47, keyword-only in production for the same reason it is here:
        # a caller that does not know it is creating a child must not be
        # able to say it is by filling a positional slot.
        self._thread_lineage[thread_id] = (
            parent_thread_id, parent_call_id, agent_name)
        return thread_id

    def thread_kind(self, thread_id):
        """Not a production method -- the assertion hook for §27 AC1.
        storage.py has no kind reader (list_threads carries it, and nothing
        else needs one), so this is deliberately named differently."""
        return self._thread_kind.get(thread_id)

    def get_thread(self, thread_id):
        # Mirrors production's PLAIN DICT (#31): a dict of columns or
        # None. core/memory.py reads extra_data and kind off it, so the
        # keys must match production's copy -- including the missing-kind
        # fallback living inside production's reader.
        if thread_id not in self._threads:
            return None
        return {
            "id": thread_id,
            "created_at": self._thread_created_at.get(thread_id),
            "extra_data": dict(self._thread_extra.get(thread_id, {})),
            "kind": self._thread_kind.get(thread_id, "chat"),
            "last_activity_at": self._thread_last_activity.get(thread_id),
            "parent_thread_id": self._lineage(thread_id)[0],
            "parent_call_id": self._lineage(thread_id)[1],
            "agent_name": self._lineage(thread_id)[2],
        }

    def _lineage(self, thread_id):
        """(parent_thread_id, parent_call_id, agent_name), all None by
        default -- which is what every thread nothing spawned reads as,
        and what every row predating the columns reads as in production
        since the additive migration never backfills."""
        return self._thread_lineage.get(thread_id, (None, None, None))

    def child_threads(self, parent_thread_id):
        """Mirrors storage.child_threads(): the threads this one spawned,
        oldest first, with no filter by kind (§47).

        The id is the tiebreaker, as it is in the real query -- three
        `create_thread` calls from three threads can land on one
        microsecond, and `_ordered_rows`' rule is that "unlikely" is not
        an ordering guarantee.
        """
        kids = [tid for tid, row in self._thread_lineage.items()
                if row[0] == parent_thread_id]
        kids.sort(key=lambda tid: (self._thread_created_at[tid], tid))
        return [
            {
                "id": tid,
                "created_at": self._thread_created_at[tid],
                "kind": self._thread_kind.get(tid, "chat"),
                "parent_call_id": self._lineage(tid)[1],
                "agent_name": self._lineage(tid)[2],
            }
            for tid in kids
        ]

    def update_thread_extra(self, thread_id, key, value):
        if thread_id not in self._threads:
            raise ValueError(f"No conversation thread found with id {thread_id}")
        extra = self._thread_extra.setdefault(thread_id, {})
        if value is None:
            extra.pop(key, None)
        else:
            extra[key] = value

    def list_threads(self, kind="chat", limit=None):
        """Mirrors storage.list_threads(): most recently ACTIVE first
        (#32), conversations only unless kind=None (§27 AC2), each row
        carrying `kind` and a `preview` of the first user message.
        `limit` caps after ordering, like the SQL LIMIT it mirrors."""
        def _activity(tid):
            """COALESCE(last_activity_at, created_at) in Python. The
            fallback is what never-messaged threads -- and every row that
            predates the column, since the migration never backfills --
            sort by."""
            stamp = self._thread_last_activity.get(tid)
            return stamp if stamp is not None \
                else self._thread_created_at[tid]

        rows = [
            {"id": tid, "created_at": ts,
             "kind": self._thread_kind.get(tid, "chat"),
             "preview": self._first_user_message(tid)}
            for tid, ts in self._thread_created_at.items()
            if kind is None or self._thread_kind.get(tid, "chat") == kind
        ]
        # Tie-break on created_at desc, exactly as production's ORDER BY does.
        rows = sorted(rows,
                      key=lambda t: (_activity(t["id"]), t["created_at"]),
                      reverse=True)
        return rows if limit is None else rows[:limit]

    def _first_user_message(self, thread_id):
        for msg in self._messages_by_thread.get(thread_id, []):
            if msg.get("role") == "user":
                return str(msg.get("content", ""))
        return ""

    def thread_preview(self, thread_id):
        """Mirrors storage.thread_preview() (#171): the same preview
        list_threads carries, for ONE id. Like this fake's list_threads,
        it reads its own _first_user_message -- production truncates at
        _PREVIEW_CHARS and this fake never has; that divergence predates
        this method and is the fake's documented simplification."""
        return self._first_user_message(thread_id)

    def save_message(self, thread_id, role, content,
                     tool_call_id=None, thinking=None, harness=None,
                     images=None):
        # Stores content exactly as given -- production's save_message
        # json.dumps'es it and get_session_history json.loads'es it back,
        # and round-trip is identity for any JSON-encodable value, so the
        # fake doesn't need to actually serialize anything. The
        # RECONSTRUCTION logic below, though, has to mirror storage.py's
        # for real -- that part isn't just a serialization round trip,
        # it's role-specific shape-building that has to match production.
        from datetime import datetime
        self.saved_messages.append((thread_id, role, content, None, tool_call_id))
        self._messages_by_thread.setdefault(thread_id, []).append({
            "id": uuid4(),
            "role": role,
            "content": content,
            "name": None,
            "tool_call_id": tool_call_id,
            "pinned": False,
            # §44. Held as the DICT, where production holds the JSON text
            # its column stores -- the same simplification this fake
            # already makes for `content`, and for the same reason: the
            # round trip is identity, and what has to mirror production
            # for real is the RECONSTRUCTION below.
            "thinking": thinking,
            # Batch 91. Set later, by mark_turn_failed, never at save time.
            "error": None,
            # ROADMAP_v3 §49 (SS5). The dict, as `thinking` holds its dict:
            # the round trip is identity, and the reconstruction is what
            # has to mirror production.
            "harness": harness,
            # ROADMAP_v3 §81 (IM2). The list, as `harness` holds its dict.
            "images": images,
            # ROADMAP_v3 §98 (RS6). storage.tool_result_times reads it, and
            # runs over this fake through _ordered_rows.
            "created_at": datetime.now(UTC),
        })
        # (#32) Mirrors production: any archived row stamps the thread,
        # in the same write.
        if thread_id in self._threads:
            self._thread_last_activity[thread_id] = \
                datetime.now(UTC)

    # -- ROADMAP_v2 §21 reads ---------------------------------------------
    #
    # The watermark and pinned reads storage.py grew for compaction. They
    # are here for the same reason the reconstruction below is: core/memory
    # calls them, so a fake that lacks them makes memory untestable rather
    # than making the tests pass on a simplification.

    def _split_at(self, rows, message_id):
        """Mirrors storage._split_at: index just past message_id, or 0
        when it isn't in this thread. The 0 matters -- it is what makes an
        unrecognised watermark show the whole thread rather than hide a
        prefix."""
        if message_id is None:
            return 0
        for index, row in enumerate(rows):
            if row["id"] == message_id:
                return index + 1
        return 0

    def get_session_history(self, thread_id, after_message_id=None):
        """
        Mirrors real storage.py's get_session_history() reconstruction,
        per role -- this fake must stay in sync with that logic. If
        storage.py's reconstruction changes, this needs the identical
        change, or the fake silently stops representing what production
        actually does (which is exactly how the tool-row resume-shape
        bug went uncaught for a time: the fake and the fix diverged
        without anything flagging it).
        """
        rows = self._messages_by_thread.get(thread_id, [])
        return self._reconstruct(rows[self._split_at(rows, after_message_id):])

    def archive_history(self, thread_id):
        """AC1's unreduced read: no watermark parameter, ever."""
        return self._reconstruct(self._messages_by_thread.get(thread_id, []))

    def pinned_through(self, thread_id, message_id):
        """Mirrors real storage.py's pinned_through, INCLUDING the
        tool-result re-inclusion that makes the pinned span whole (#88)
        and batch 120's turn opener. A fake that returns the pinned rows
        alone cannot represent the orphaned tool_use that fix exists to
        prevent, nor the request a sub-turn fold would summarize away, and
        a test passing against it would prove only that the fake and the
        code agree."""
        rows = self._messages_by_thread.get(thread_id, [])
        span = rows[:self._split_at(rows, message_id)]
        neutral = self._reconstruct(span)
        return [neutral[i] for i in self._pinned_indices(rows, span, neutral)]

    def _pinned_indices(self, rows, span, neutral):
        """Mirrors storage._pinned_indices; compared against it in
        tests/test_fake_storage_mirror.py since batch 216 (#231)."""
        keep = [i for i, r in enumerate(span) if r["pinned"]]
        have = {neutral[i].get("tool_call_id") for i in keep}
        need = {call["id"] for i in keep
                for call in (neutral[i].get("tool_calls") or [])
                if call["id"] not in have}
        keep += [i for i, r in enumerate(span)
                 if not r["pinned"] and r["role"] == "tool"
                 and neutral[i].get("tool_call_id") in need]
        keep += self._turn_opener_index(rows, span)

        return sorted(set(keep))

    def _turn_opener_index(self, rows, span):
        """Mirrors storage._turn_opener_index (batch 120): the user row
        opening the turn a MID-TURN watermark cut into, identified by the
        first KEPT row not being a `user` row."""
        if not span or len(span) >= len(rows):
            return []
        if rows[len(span)]["role"] == "user":
            return []
        for index in range(len(span) - 1, -1, -1):
            if span[index]["role"] == "user":
                return [index]
        return []

    def history_through(self, thread_id, message_id, after_message_id=None):
        rows = self._messages_by_thread.get(thread_id, [])
        start = self._split_at(rows, after_message_id)
        end = self._split_at(rows, message_id)
        return self._reconstruct(
            [r for r in rows[start:end] if not r["pinned"]])

    def turn_start_ids(self, thread_id):
        """Mirrors storage.turn_start_ids, through production's own
        `starts_turn` (ROADMAP_v3 §95, RO3) -- a pure function that reads
        this side's decoded harness dict as it reads production's string."""
        from storage import starts_turn
        return [r["id"] for r in self._messages_by_thread.get(thread_id, [])
                if starts_turn(r)]

    def message_ids_from(self, thread_id, message_id):
        rows = self._messages_by_thread.get(thread_id, [])
        start = self._split_at(rows, message_id)
        if not start:
            return []
        return [message_id] + [r["id"] for r in rows[start:]]

    def set_pinned(self, message_ids, pinned=True):
        wanted = set(message_ids)
        changed = 0
        for rows in self._messages_by_thread.values():
            for row in rows:
                if row["id"] in wanted and row["pinned"] != pinned:
                    row["pinned"] = pinned
                    changed += 1
        return changed

    def mark_turn_failed(self, thread_id, error):
        """Mirrors storage.mark_turn_failed (batch 91): the thread's NEWEST
        row that starts a turn (§95, RO3), and False when it has none."""
        from storage import starts_turn
        for row in reversed(self._messages_by_thread.get(thread_id, [])):
            if starts_turn(row):
                row["error"] = error
                return True
        return False

    # -- ROADMAP_v2 §21b durable memory ------------------------------------

    def save_memory(self, content, source_thread_id, scope="project",
                    category=None, project_path=None, forget_when=None):
        from datetime import datetime
        from uuid import uuid4 as _u
        row = {
            "id": _u(), "content": content, "category": category,
            "scope": scope,
            "project_path": project_path if scope == "project" else None,
            "source_thread_id": source_thread_id,
            "created_at": datetime.now(UTC),
            "forget_when": forget_when or None,
        }
        self._memories.append(row)
        return row["id"]

    def list_memories(self, project_path=None, scope=None):
        """Mirrors storage.list_memories: newest first, global always
        visible, project rows only for THIS path (AC6)."""
        out = []
        for row in reversed(self._memories):
            if scope is not None and row["scope"] != scope:
                continue
            if row["scope"] == "project" and row["project_path"] != project_path:
                continue
            out.append(dict(row))
        return out

    def forget_memory(self, memory_id):
        for index, row in enumerate(self._memories):
            if row["id"] == memory_id:
                del self._memories[index]
                return True
        return False

    def _ordered_rows(self, thread_id):
        """Mirrors storage._ordered_rows: raw column values, oldest first.
        core/compaction.py resolves a fold boundary through this."""
        return self._messages_by_thread.get(thread_id, [])

    def latest_checkpoint(self, thread_id):
        return self._checkpoints.get(thread_id)

    def save_checkpoint(self, thread_id, summary_text,
                        covers_up_to_message_id, strategy="rederive"):
        from datetime import datetime
        # A plain dict, mirroring production's latest_checkpoint (#31):
        # callers subscript rather than dot-access.
        checkpoint = {
            "id": uuid4(), "thread_id": thread_id,
            "summary_text": summary_text,
            "covers_up_to_message_id": covers_up_to_message_id,
            "strategy": strategy, "created_at": datetime.now(UTC),
        }
        self._checkpoints[thread_id] = checkpoint
        return checkpoint["id"]

    # -- ROADMAP_v2 §21c thread summaries ----------------------------------
    #
    # A SEPARATE dict from _checkpoints, mirroring the separate table and for
    # the same reason (M18): a summary that landed among the checkpoints would
    # become the live compaction watermark. Keeping them apart here means a
    # test cannot pass against a fake that conflates what production must not.
    #
    # `last_message_id` is deliberately NOT mirrored: the real one reads
    # `_ordered_rows`, which IS faked, so it works unchanged over this fake --
    # the same arrangement that already lets the real `advances()` run here.

    def latest_thread_summary(self, thread_id):
        return self._thread_summaries.get(thread_id)

    def save_thread_summary(self, thread_id, summary_text,
                            covers_up_to_message_id):
        from datetime import datetime
        # A plain dict, mirroring production's latest_thread_summary (#31).
        summary = {
            "id": uuid4(), "thread_id": thread_id,
            "summary_text": summary_text,
            "covers_up_to_message_id": covers_up_to_message_id,
            "created_at": datetime.now(UTC),
        }
        self._thread_summaries[thread_id] = summary
        return summary["id"]

    def _reconstruct(self, rows):
        formatted = []
        for row in rows:
            role = row["role"]
            content = row["content"]

            if role == "assistant":
                payload = {
                    "role": "assistant",
                    "text": content.get("text", ""),
                    "tool_calls": content.get("tool_calls", []),
                }
                # §44, mirroring storage._to_neutral exactly: present only
                # when the row carried reasoning, so every message written
                # before this batch reconstructs to the shape it always
                # did. The real one decodes JSON and drops anything
                # unusable; this fake stores the dict, so the guard is the
                # same predicate against an already-decoded value.
                thinking = row.get("thinking")
                if isinstance(thinking, dict) and thinking.get("blocks"):
                    payload["thinking"] = thinking
                # ROADMAP_v3 §104 (OC6), mirroring storage._to_neutral.
                # And ROADMAP_v4 §179 (SF4).
                if content.get("finish_reason") in ("length", "refused"):
                    payload["finish_reason"] = content["finish_reason"]
                if isinstance(content.get("refusal"), dict):
                    payload["refusal"] = content["refusal"]
                # And §180 (FB6).
                if isinstance(content.get("second_model"), dict):
                    payload["second_model"] = content["second_model"]
            elif role == "tool":
                payload = {"role": "tool", "tool_call_id": row["tool_call_id"], "content": content}
                # ROADMAP_v3 §81 (IM2), mirroring storage._decode_images
                # against the list this fake holds: only usable entries, and
                # the key only when one survives.
                images = [entry for entry in (row.get("images") or [])
                          if isinstance(entry, dict)
                          and isinstance(entry.get("media_type"), str)
                          and entry["media_type"]
                          and isinstance(entry.get("data"), str)
                          and entry["data"]]
                if images:
                    payload["images"] = images
            else:
                payload = {"role": role, "content": content}
                if row.get("tool_call_id"):
                    payload["tool_call_id"] = row["tool_call_id"]
                # Batch 91, mirroring storage._to_neutral: present only when
                # the row records a failed run.
                if row.get("error"):
                    payload["error"] = row["error"]
                # ROADMAP_v3 §49 (SS5), mirroring storage._decode_harness
                # against the dict this fake holds: present only for a
                # readable record, one that names its kind.
                harness = row.get("harness")
                if isinstance(harness, dict) and harness.get("kind"):
                    payload["harness"] = harness

            if row.get("name"):
                payload["name"] = row["name"]

            formatted.append(payload)
        return formatted


# Every storage symbol core/memory.py imports, in ONE list.
#
# It was two: the fixture below had a copy and test_json_retry.py had a
# hand-rolled one. §21 added five symbols to core/memory.py and the
# hand-rolled copy silently kept redirecting four -- so the unpatched call
# reached a real Session against the root conftest's FAKE sqlmodel, whose
# Field() returns a dict, and the failure surfaced as
# "'dict' object has no attribute 'desc'" from a test about JSON retries.
#
# A second list of the same fact is the shape this project's canonical bug
# has. Adding a storage import to core/memory.py now means adding one name
# here, and every installer follows.
MEMORY_STORAGE_SYMBOLS = (
    "create_thread", "get_thread", "save_message", "get_session_history",
    "update_thread_extra",
    # ROADMAP_v2 §21
    "latest_checkpoint", "pinned_through", "turn_start_ids",
    "message_ids_from", "set_pinned",
    # Batch 91.
    "mark_turn_failed",
)

# Everything FakeStorage stands in for, including the reads only
# core/compaction.py makes. Patched onto the `storage` MODULE as well as
# onto core.memory, because compaction imports lazily inside its functions
# -- a `from storage import x` at call time reads the module attribute,
# so patching the module covers every lazy importer at once, present and
# future. core.memory imports at module top and so needs its own redirect.
STORAGE_SYMBOLS = MEMORY_STORAGE_SYMBOLS + (
    "archive_history", "history_through", "save_checkpoint", "_ordered_rows",
    # ROADMAP_v2 §21b durable memory. memories/manager.py imports these
    # lazily, so patching the module covers it.
    "save_memory", "list_memories", "forget_memory",
    # ROADMAP_v2 §21c thread summaries. core/compaction.py imports these
    # lazily too. `last_message_id` and `advances` are absent on purpose --
    # both read `_ordered_rows`, which is faked above, so the REAL functions
    # run here and their position arithmetic is exercised rather than mocked.
    "latest_thread_summary", "save_thread_summary",
    # #171. main.attach_cli_refs imports this lazily, like compaction does,
    # so the module patch is what covers it.
    "thread_preview",
)


def install_fake_storage(set_attr, storage) -> None:
    """Redirect storage reads and writes at `storage`.

    `set_attr` is whatever the caller has for patching -- `monkeypatch.setattr`
    or `mocker.patch.object`, which take the same (target, name, value)
    positionally. Passing the patcher in rather than choosing one keeps this
    usable from both fixture and test bodies.
    """
    import core.memory as memory_mod
    import storage as storage_mod

    for name in MEMORY_STORAGE_SYMBOLS:
        set_attr(memory_mod, name, getattr(storage, name))
    for name in STORAGE_SYMBOLS:
        set_attr(storage_mod, name, getattr(storage, name))


@pytest.fixture
def fake_storage(monkeypatch):
    """Injects a FakeStorage in place of every storage function imported
    by core.memory. Tests that want to verify core.memory's write-through
    behavior without a real DB should depend on this fixture.
    """
    storage = FakeStorage()
    install_fake_storage(monkeypatch.setattr, storage)
    return storage


# ---------------------------------------------------------------------------
# ---- Driving the fake httpx (issue #120) ----------------------------------
# ---------------------------------------------------------------------------

@pytest.fixture
def http(monkeypatch):
    """Queue outcomes for the fake `httpx.get`, and read back what was sent.

    The root conftest's httpx stand-in gained a queue for issue #120 -- until
    then it could only answer `_Response(text="")`, which is why `fetch_url`
    had no tests and why #53's redirect case was untestable rather than
    merely untested.

    Usage:

        http.respond(text="hello", url="https://example.com/final")
        http.fail(httpx.HTTPError("boom"))
        ...
        assert http.requests[0][0] == "https://example.com/start"

    The queue is drained and reset for every test, so a queued response that
    goes unused cannot leak into the next one.
    """
    import httpx

    class _Driver:
        Response = httpx.Response
        HTTPError = httpx.HTTPError

        def respond(self, text="", status_code=200, url=None, headers=None,
                    history=()):
            """Queue one successful answer. `history` is the redirect chain
            real httpx would have followed, oldest first; `url` is the hop
            that actually answered."""
            httpx._queued.append(httpx.Response(
                text=text, status_code=status_code, url=url,
                headers=headers, history=history))

        def redirect(self, to, status_code=301):
            """Queue ONE redirect hop -- a 3xx carrying a Location header,
            which is what a caller sees with follow_redirects=False.

            REPLACED `redirected()` when #53 was fixed. That helper queued
            the answer a FOLLOWED redirect produces (final body, final URL,
            earlier hops in `.history`), because fetch_url used to pass
            follow_redirects=True and never saw a 3xx at all. It now follows
            by hand, so the shape it actually receives is this one, and a
            fixture that can only express the old shape would quietly stop
            testing the code under test.
            """
            httpx._queued.append(httpx.Response(
                status_code=status_code, headers={"location": to}))

        def fail(self, exc):
            httpx._queued.append(exc)

        @property
        def requests(self):
            return list(httpx._requests)

    httpx._queued.clear()
    httpx._requests.clear()
    try:
        yield _Driver()
    finally:
        httpx._queued.clear()
        httpx._requests.clear()


# ---------------------------------------------------------------------------
# ---- Background sessions (ROADMAP_v3 §49) ---------------------------------


NEWLINE_BYTE = chr(10).encode()


class FakeSessionStdin:
    """The write end of an interactive session's stdin (§49, slice 2).

    Records what the harness typed, so a test can assert on the BYTES
    that reached the pty rather than on the call that produced them --
    the newline a send appends, and the control character a `control`
    sends instead of text, are only visible here.
    """

    def __init__(self, on_write=None):
        self.chunks = []
        self.broken = False
        # What the far end does when a line arrives. A real shell answers
        # a completed line with a prompt; a fake that never did would make
        # every send in every test wait out its bound.
        self.on_write = on_write

    def write(self, data):
        if self.broken:
            raise OSError("broken pipe")
        self.chunks.append(data)
        if self.on_write is not None:
            self.on_write(data)

    def flush(self):
        pass

    @property
    def sent(self):
        return b"".join(self.chunks).decode("utf-8", "replace")


class FakeSessionProcess:
    """Stands in for security.sandbox.SessionProcess: a background session's
    process, driven by the test instead of by a container.

    `write()` feeds output the reader thread will see, `exit()` ends it, and
    `kill()` records the kill and ends it with 137 the way a container does.
    `stdout.read1` blocks until there is output or the process has exited,
    which is what the real pipe does -- a fake that returned b"" early would
    let a reader finish before the program had said anything.
    """

    def __init__(self, *, ran_on="container", tier="SANDBOXED",
                 prompt_token=""):
        import queue
        import threading as _threading
        self.ran_on = ran_on
        self.tier = tier
        self.pid = 4242
        self.kills = 0
        self._chunks = queue.Queue()
        self._exited = _threading.Event()
        self._code = None
        self.stdout = self
        # Slice 2. An interactive session has a write end and a prompt;
        # every other kind has neither, and gets a recorder nothing
        # writes to rather than a second class to keep in step.
        self.stdin = FakeSessionStdin()
        self.prompt_token = prompt_token
        # What the manager handed `note_exit`: `(code, first_output)` per
        # call. The real method feeds the sandbox's credential quarantine
        # (TECHNICAL_DEBT 51); the double records, so "did the manager pass
        # the stream on" is an assertion rather than a hope.
        self.exit_notes = []

    def note_exit(self, code, first_output):
        self.exit_notes.append((code, first_output))

    def prompt(self):
        """What a shell does when it finishes a command and wants the
        next one: print the prompt this session was opened with."""
        self.write(self.prompt_token)

    def write(self, data):
        self._chunks.put(data.encode("utf-8") if isinstance(data, str) else data)

    def exit(self, code=0):
        if not self._exited.is_set():
            self._code = code
            self._exited.set()
            self._chunks.put(None)

    def read1(self, _size=-1):
        item = self._chunks.get()
        if item is None:
            self._chunks.put(None)
            return b""
        return item

    def wait(self, timeout=None):
        return self._code if self._exited.wait(timeout) else None

    def poll(self):
        return self._code if self._exited.is_set() else None

    @property
    def returncode(self):
        return self.poll()

    def kill(self):
        self.kills += 1
        self.exit(137)


@pytest.fixture
def session_starter():
    """A starter for core.shell_sessions.SessionManager that hands back a
    FakeSessionProcess and records what it was asked to start."""
    started = []

    def starter(command, workspace_dir, *, profile, docker_available,
                timeout_s, shell_binary=None, **extra):
        # `**extra` so the double can SEE what the manager only passes
        # sometimes -- `backend` since slice 3, `needs_root` since slice 5b,
        # both of which it adds to the call only when they are not the
        # default. A double with a fixed signature cannot be asked whether
        # a flag arrived; it just raises TypeError, or worse, does not,
        # because the manager dropped the flag on the way. Recorded rather
        # than swallowed, so "did this reach the backend" is an assertion.
        process = FakeSessionProcess(tier=getattr(profile, "tier", "SANDBOXED"))
        started.append({"command": command, "timeout_s": timeout_s,
                        "docker_available": docker_available,
                        "process": process, **extra})
        return process

    starter.started = started
    return starter


@pytest.fixture
def interactive_starter():
    """`session_starter`'s twin for an INTERACTIVE session (§49, slice 2).

    Separate because the manager passes `prompt_token` only for that kind,
    and because the shell has to reach its first prompt before `start`
    will type anything -- so the fake prints one as it comes up, exactly
    where a real shell does. `prompt_on_start = False` withholds it, which
    is the only way to test a shell that never comes up.
    """
    started = []

    def starter(command, workspace_dir, *, profile, docker_available,
                timeout_s, prompt_token="", shell_binary=None):
        process = FakeSessionProcess(
            tier=getattr(profile, "tier", "SANDBOXED"),
            prompt_token=prompt_token)
        started.append({"command": command, "timeout_s": timeout_s,
                        "workspace_dir": workspace_dir,
                        "docker_available": docker_available,
                        "prompt_token": prompt_token,
                        "process": process})
        if starter.prompt_on_start and prompt_token:
            process.prompt()
        if starter.auto_prompt:
            def answer(data, p=process):
                if data.endswith(NEWLINE_BYTE):
                    p.prompt()
            process.stdin.on_write = answer
        return process

    starter.started = started
    starter.prompt_on_start = True
    starter.auto_prompt = True
    return starter


# ---- Security posture (ROADMAP_v2 §40) ------------------------------------
# ---------------------------------------------------------------------------

def set_posture(monkeypatch, **fields):
    """Override security posture fields for one test.

    Replaces `monkeypatch.setattr(config, "SHELL_APPROVAL_MODE", ...)` and
    friends, which stopped working when §40 bound the posture once at
    import -- and that is the POINT rather than an inconvenience. Those
    call sites worked only because the flags were read live at every
    decision, which is the property UN1 removed: a bare
    `config.SHELL_APPROVAL_MODE = "never"` used to turn the shell gate off
    for the rest of the process, from anywhere.

    Patches the module singleton through `monkeypatch`, so teardown is
    pytest's and not ours, and composes -- two calls in a row build on
    each other, matching the two-line `setattr` pairs this replaced.
    """
    import dataclasses

    from security import posture
    monkeypatch.setattr(
        posture, "_posture",
        dataclasses.replace(posture.current(), **fields))


def rebind_posture(monkeypatch):
    """Re-read the posture from `config` and the environment.

    For tests whose SUBJECT is the reading itself -- the redaction kill
    switch, whose contract is "the constant is permanent, the environment
    weakens it for one run". Those must keep setting `config` and
    `os.environ` and then bind, because that is what a real process does
    at startup; asserting on `set_posture` instead would test the
    dataclass rather than the rule.

    Call AFTER the setenv/setattr lines it is meant to pick up.
    """
    from security import posture
    monkeypatch.setattr(posture, "_posture", posture._from_config())


# ---- The redaction case list (S07-01, S07-09) ----------------------------
#
# EVERY PATTERN AND EVERY SHAPE, in one place, read by
# `test_logging_setup.py` and `test_policy_enforcement.py`. Two readers and
# a check rather than a hope: `test_every_pattern_and_every_shape_has_a_case`
# holds this list against `safety/policy_enforcement`'s own regexes in both
# directions, so a pattern added there without a case here goes red, and a
# case here that nothing matches goes red too.
#
# It exists because of what a SINGLE case could not discriminate.
# `test_logging_setup.py` had three secret tests and one value between them,
# `sk-ant-...`, which `redact_secrets` matches on its own -- so every
# assertion in that file passed against a formatter applying the vendor
# tokens alone, which is exactly what it was doing while three credential
# SHAPES reached `logs/app.log` in cleartext (S07-01). The first of the
# protocol's four vacuity shapes: input that cannot discriminate.
#
# The SHAPE rows are the discriminating ones, and
# `test_the_shapes_are_what_discriminates` asserts that they are --
# that `redact_secrets` alone leaves them standing -- so this list cannot
# quietly lose its teeth by having the shapes dropped from it.
#
# Each row is (label, the text a sink is handed, the substring whose
# survival IS the leak). The needle differs from the text for the shapes
# because their whole point is to preserve the surrounding structure: a
# redacted `<password>` element still has its tags.


#: The signature of the fake below, named because a row and a test each
#: need the part a pattern taking only some of the token would leave.
STATELESS_SIGNATURE = "q1W2-e3R4_" * 30


def fake_stateless_github_token(prefix: str = "ghs_") -> str:
    """A FAKE GitHub token in the stateless `ghs_APPID_JWT` form (batch 260).

    The shape is GitHub's own: an app id, then a JWT whose header and
    payload open the way base64url JSON does, 526 characters with two dots,
    where GitHub gives about 520. BUILT from pieces like every value below,
    so that no source line holds a run a secret scanner reads as a JWT. The
    signature is no signature, and the header is the standard one for
    `{"alg":"RS256","typ":"JWT"}`."""
    return (prefix + "1234567_" + "eyJhbGciOiJSUzI1" + "NiIsInR5cCI6IkpXVCJ9"
            + "." + "eyJpc3MiOiJmYWtl" + "a1b2c3d4" * 20 + "."
            + STATELESS_SIGNATURE)


REDACTION_CASES = [
    ("openai key",
     "401 from https://api.example/v1?key=sk-a1b2c3d4a1b2c3d4a1b2c3",
     "sk-a1b2c3d4a1b2c3d4a1b2c3"),
    ("anthropic key",
     "401 from https://api.example/v1?key="
     "sk-ant-a1b2c3d4a1b2c3d4a1b2c3d4a1b2c3d4a1b2",
     "sk-ant-a1b2c3d4a1b2c3d4a1b2c3d4a1b2c3d4a1b2"),
    # BUILT, not written out, and this is the one row that needs saying.
    # A contiguous `ghp_` + 36 characters is what gitleaks' `github-pat`
    # rule matches, and a fabricated fixture is not worth a line-pinned
    # `.gitleaksignore` entry that every later edit above it re-fires --
    # which is exactly what six names added to one import block did to the
    # five already in that file (batch 144). The value is identical at
    # runtime, which is all the derivation gate and the sinks ever see.
    ("github pat",
     "clone failed for ghp_" + "a1b2c3d4" * 4 + "a1b2",
     "ghp_" + "a1b2c3d4" * 4 + "a1b2"),
    ("aws access key id",
     "signing with AKIAA1B2C3D4A1B2C3D4 failed",
     "AKIAA1B2C3D4A1B2C3D4"),
    ("google api key",
     "maps lookup with AIzaa1b2c3d4a1b2c3d4a1b2c3d4a1b2c3d4abc failed",
     "AIzaa1b2c3d4a1b2c3d4a1b2c3d4a1b2c3d4abc"),
    ("slack token",
     "post to #general failed: xoxb-1234567890-abcdefghij",
     "xoxb-1234567890-abcdefghij"),
    ("pem private key header",
     "could not parse -----BEGIN RSA PRIVATE KEY----- from the identity file",
     "-----BEGIN RSA PRIVATE KEY-----"),
    # --- The three shapes (#167), which is where the two vocabularies
    # --- differed. A vendor prefix is not involved in any of them.
    ("url userinfo",
     "fetch_url failed for https://bob:s3cr3t-in-a-url@gems.example/v1",
     "s3cr3t-in-a-url"),
    ("xml password element",
     "<server><password>s3cr3t-in-an-element</password></server>",
     "s3cr3t-in-an-element"),
    ("quoted password assignment",
     'systemProp.gradle.password = "s3cr3t-in-an-assignment"',
     "s3cr3t-in-an-assignment"),
    # --- Batch 160, TECHNICAL_DEBT 52. Every value below is BUILT, for the
    # --- github-pat row's reason above: each is the shape of a gitleaks
    # --- rule, and a contiguous fixture would need a line-pinned
    # --- fingerprint that the next edit above it re-fires.
    ("github fine-grained pat",
     "clone failed for github_pat_" + "11A1B2C3D4" + "_a1b2c3d4" * 6,
     "github_pat_" + "11A1B2C3D4" + "_a1b2c3d4" * 6),
    ("github oauth token",
     "token refresh returned gho_" + "a1b2c3d4" * 4 + "a1b2",
     "gho_" + "a1b2c3d4" * 4 + "a1b2"),
    # Batch 260: the stateless form every installation token has had since
    # GitHub's rollout finished, which the 40-character pattern behind the
    # row above cannot see. The needle is the signature: it comes last, so
    # it is what a pattern that took only part of the token leaves standing.
    ("github stateless token",
     "git push failed with " + fake_stateless_github_token() + " (exit 128)",
     STATELESS_SIGNATURE),
    ("openai project key",
     "401 for sk-proj-" + "a1b2c3d4_" * 3 + "a1b2",
     "sk-proj-" + "a1b2c3d4_" * 3 + "a1b2"),
    ("stripe live key",
     "charge failed with sk_" + "live_" + "a1b2c3d4" * 3,
     "sk_" + "live_" + "a1b2c3d4" * 3),
    ("npm token",
     "publish failed with npm_" + "a1b2c3d4" * 4 + "a1b2",
     "npm_" + "a1b2c3d4" * 4 + "a1b2"),
    # ROADMAP_v3 §79 (HD5): the three credentials /connect introduces.
    ("hugging face token",
     "router said 401 for hf_" + "a1b2c3d4" * 4 + "a1",
     "hf_" + "a1b2c3d4" * 4 + "a1"),
    ("openrouter key",
     "401 for sk-or-v1-" + "a1b2c3d4" * 8,
     "sk-or-v1-" + "a1b2c3d4" * 8),
    ("modelscope token",
     "auth failed: ms-" + "a1b2c3d4-a1b2-a1b2-a1b2-" + "a1b2c3d4" + "a1b2",
     "ms-" + "a1b2c3d4-a1b2-a1b2-a1b2-" + "a1b2c3d4" + "a1b2"),
    ("pem private key block",
     "key: -----BEGIN RSA " + "PRIVATE KEY" "-----\n"
     + "MIIEowIBAAKCAQEA" + "a1b2c3d4" * 6 + "\n-----END RSA "
     + "PRIVATE KEY" "-----",
     "a1b2c3d4" * 6),
    # The row above is ALSO redacted from below, by the footer walk, so it
    # cannot tell whether the header pattern took the body. This one has no
    # footer -- a block a cut ended -- and only the header pattern reaches it.
    ("pem private key block head",
     "key: -----BEGIN RSA " + "PRIVATE KEY" "-----\n"
     + "MIIEowIBAAKCAQEA" + "a1b2c3d4" * 6 + "\n" + "q1w2e3r4" * 6
     + " (output truncated)",
     "a1b2c3d4" * 6),
    # --- The three STRUCTURAL shapes, output only: no vendor prefix, so
    # --- `redact_secrets` leaves them standing and they discriminate.
    ("authorization header",
     "request failed: Authorization: Bearer " + "a1b2c3d4" * 3,
     "a1b2c3d4" * 3),
    ("json web token",
     "session cookie eyJhbGciOiJIUzI1" + "NiJ9.eyJzdWIiOiIx" + "MjM0In0."
     + "a1b2c3d4" * 3,
     "a1b2c3d4" * 3),
    ("pem block tail",
     "MIIEowIBAAKCAQEA" + "a1b2c3d4" * 6 + "\n-----END RSA "
     + "PRIVATE KEY" "----- was the rest of it",
     "a1b2c3d4" * 6),
]

#: The rows whose needle has no vendor prefix, so `redact_secrets` cannot
#: see them. Named rather than sliced by index, because an index is a
#: second fact about the order of the list above.
SHAPE_CASE_LABELS = frozenset({
    "url userinfo", "xml password element", "quoted password assignment",
    "authorization header", "json web token", "pem block tail"})
