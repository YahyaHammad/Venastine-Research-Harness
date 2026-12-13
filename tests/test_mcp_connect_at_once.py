"""
ROADMAP_v3 §120 (batch 293) -- MCP servers connect at once, a server that
outlives every bound costs the others nothing, a server whose tool listing
fails is closed at once, and teardown keeps to its budget.

Over the real SDK and a real in-process server, for the reason
test_mcp_client.py gives: what is under test is the bridge -- its tasks,
its timeouts and the order things unwind in -- which a fake session cannot
show. The doubles below only delay, withhold or break one step of a real
Client. The same claims with real child processes are in
test_mcp_integration.py, which the default run leaves out.

Every test that leaves the loop stopped with work still on it finishes
that work before it returns (`_drained`): a task collected while pending is
reported by asyncio through the root logger, inside whichever test happens
to be running then, and test_mcp_client.py asserts that no such record
appears.
"""

import asyncio
import logging
import threading
import time

from mcp import Client

import mcp_client.client as client_module
from mcp_client.client import MCPClient
from tests.test_mcp_client import _build_server, _cfg

# ---------------------------------------------------------------------------
# ---- the doubles -----------------------------------------------------------
# ---------------------------------------------------------------------------


class _Plan:
    """What each named server does, and what the doubles saw of it."""

    def __init__(self, kinds: dict):
        self.kinds = kinds
        self.srv = _build_server()
        self.in_flight = 0
        self.most_at_once = 0
        self.closed: dict = {}     # name -> when its close finished
        self.release = threading.Event()


class _ListingFails:
    def __init__(self, session):
        self._session = session

    async def list_tools(self):
        raise RuntimeError("listing broke")

    def __getattr__(self, item):
        return getattr(self._session, item)


class _ListingHangs(_ListingFails):
    async def list_tools(self):
        await asyncio.sleep(3600)


class _NoTools:
    async def list_tools(self):
        class _Listed:
            tools: list = []
        return _Listed()


def _wire(monkeypatch, **kinds) -> _Plan:
    """Each server named in `kinds` gets a real Client to the in-process
    server, with one step changed:

    "ok"                     nothing changed
    ("slow", s)              the handshake takes s seconds first
    "never"                  the handshake never answers
    "deaf"                   never answers, and swallows every cancel until
                             `plan.release` is set, then fails
    "refused"                the handshake fails at once
    ("list-fails", s)        connects; the listing fails; the close takes s
    "list-hangs"             connects; the listing never answers
    ("slow-close", s)        connects; the close takes s seconds
    "close-hangs"            connects; the close never returns until cancelled
    """
    plan = _Plan(kinds)

    class _Double:
        def __init__(self, name):
            self.name = name
            kind = kinds[name]
            self.kind, self.arg = kind if isinstance(kind, tuple) else (kind, None)
            self._inner = None

        async def __aenter__(self):
            plan.in_flight += 1
            plan.most_at_once = max(plan.most_at_once, plan.in_flight)
            try:
                if self.kind == "slow":
                    await asyncio.sleep(self.arg)
                elif self.kind == "never":
                    await asyncio.sleep(3600)
                elif self.kind == "deaf":
                    while not plan.release.is_set():
                        try:
                            await asyncio.sleep(0.02)
                        except asyncio.CancelledError:
                            pass
                    raise ConnectionError("released")
                elif self.kind == "refused":
                    raise ConnectionError("refused")
            finally:
                plan.in_flight -= 1
            if self.kind == "close-hangs":
                return _NoTools()
            self._inner = Client(plan.srv)
            session = await self._inner.__aenter__()
            if self.kind == "list-fails":
                return _ListingFails(session)
            if self.kind == "list-hangs":
                return _ListingHangs(session)
            return session

        async def __aexit__(self, *exc):
            try:
                if self.kind == "close-hangs":
                    await asyncio.sleep(3600)
                if self.kind in ("slow-close", "list-fails") and self.arg:
                    await asyncio.sleep(self.arg)
                if self._inner is not None:
                    return await self._inner.__aexit__(*exc)
                return False
            finally:
                plan.closed[self.name] = time.monotonic()

    monkeypatch.setattr(MCPClient, "_transport_for", lambda self, cfg: cfg.name)
    monkeypatch.setattr(client_module, "Client", _Double)
    return plan


def _client(*names) -> MCPClient:
    return MCPClient({name: _cfg(name) for name in names})


def _soon(predicate, seconds: float = 3.0) -> bool:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.02)
    return predicate()


def _drained(loop, thread) -> None:
    """Finish whatever a teardown left on the loop it stopped, and close it,
    so no task is ever collected pending (see the module docstring)."""
    if thread is not None:
        thread.join(5)
    if loop is None or loop.is_closed() or loop.is_running():
        return
    pending = [task for task in asyncio.all_tasks(loop) if not task.done()]
    if pending:
        loop.run_until_complete(asyncio.wait(pending, timeout=5))
    loop.close()


def _stragglers(caplog) -> list:
    return [r.getMessage() for r in caplog.records
            if "did not confirm a clean close" in r.getMessage()]


# ---------------------------------------------------------------------------
# ---- MC1: every server connects at once ------------------------------------
# ---------------------------------------------------------------------------


class TestEveryServerConnectsAtOnce:
    """MC1. One at a time, three servers that never answered spent the
    whole connect budget -- measured with real children: 62.3 s, then
    `connect_all` raised, the server that had connected was torn down, the
    last one was never tried, and the harness ran without MCP."""

    def test_three_servers_that_never_answer_cost_the_others_nothing(
            self, monkeypatch):
        """The finding, at the shipped bounds -- 20 s per server, the
        manager's 55 s for every server, the caller's 60 s -- all scaled by
        one factor, to 0.5 s, 1.375 s and 1.5 s.

        All three, because the manager's limit is the caller's budget less
        a margin of its own (MC2). Scaling the other two alone left that
        margin at 5 s, so the manager's limit came to half of 1.5 s: 0.75 s,
        0.25 s above the per-server bound where the shipped gap is 35 s. On
        a loaded runner the stuck servers' timers started late enough for
        the manager's limit to run out first, and each was reported as
        still connecting when it ran out (batch 347, the v0.3.46 tag's
        py313-info run). Holding the loop 0.3 s while the first server
        starts fails that every time; at these bounds it passes."""
        _wire(monkeypatch, good1="ok", w1="never", w2="never", w3="never",
              good2="ok")
        scale = 0.5 / client_module.SERVER_CONNECT_TIMEOUT_S
        monkeypatch.setattr(client_module, "SERVER_CONNECT_TIMEOUT_S", 0.5)
        monkeypatch.setattr(client_module, "_CONNECT_MARGIN_S",
                            client_module._CONNECT_MARGIN_S * scale)
        budget = client_module.CONNECT_TIMEOUT_S * scale
        assert client_module._connect_window(budget) == 1.375
        c = _client("good1", "w1", "w2", "w3", "good2")
        try:
            c.connect_all(timeout=budget)
            assert list(c.clients) == ["good1", "good2"], c.failures
            assert list(c.failures) == ["w1", "w2", "w3"]
            for name in ("w1", "w2", "w3"):
                assert c.failures[name] == "TimeoutError (no handshake within 0.5s)"
            assert c.call_tool("good2", "add", {"a": 2, "b": 2})["result"] == {
                "result": 4}
        finally:
            c.disconnect_all()

    def test_startup_waits_for_the_slowest_not_the_sum(self, monkeypatch):
        _wire(monkeypatch, a=("slow", 1.0), b=("slow", 1.0), c=("slow", 1.0),
              d=("slow", 1.0))
        c = _client("a", "b", "c", "d")
        try:
            started = time.monotonic()
            c.connect_all(timeout=30.0)
            took = time.monotonic() - started
            assert sorted(c.clients) == ["a", "b", "c", "d"], c.failures
            assert took < 2.5, (
                f"four 1 s handshakes took {took:.1f}s: one after another")
        finally:
            c.disconnect_all()

    def test_the_handshakes_are_in_flight_together(self, monkeypatch):
        plan = _wire(monkeypatch, a=("slow", 0.3), b=("slow", 0.3),
                     c=("slow", 0.3))
        c = _client("a", "b", "c")
        try:
            c.connect_all(timeout=30.0)
            assert plan.most_at_once == 3
        finally:
            c.disconnect_all()

    def test_the_results_keep_mcp_json_order(self, monkeypatch):
        """Whatever order the servers finish in. Here it is d, b, a, c, and
        both maps read in the file's order. (One at a time, that order was
        the file's by construction, so this passes there too.)"""
        _wire(monkeypatch, a=("slow", 0.4), b="ok", c="never", d="refused")
        monkeypatch.setattr(client_module, "SERVER_CONNECT_TIMEOUT_S", 0.6)
        c = _client("a", "b", "c", "d")
        try:
            c.connect_all(timeout=30.0)
            assert list(c.clients) == ["a", "b"]
            assert list(c.failures) == ["c", "d"]
            assert c.failures["d"] == "ConnectionError: refused"
        finally:
            c.disconnect_all()

    def test_the_closes_run_at_once_too(self, monkeypatch):
        """Each server's task closes its own connection, so two 1 s closes
        take about 1 s, not 2 -- the teardown budget pays for the slowest."""
        _wire(monkeypatch, a=("slow-close", 1.0), b=("slow-close", 1.0))
        c = _client("a", "b")
        c.connect_all(timeout=30.0)
        started = time.monotonic()
        c.disconnect_all(timeout=10.0)
        took = time.monotonic() - started
        assert took < 1.7, f"two 1 s closes took {took:.1f}s: one after another"

    def test_a_force_cancel_reaches_every_server(self, monkeypatch, caplog):
        """§37 M18 with two servers that will not close: the cancel is
        passed on to each server's own task, so both unwind. In one stack
        the cancel reached the first close only, and the second hung on."""
        _wire(monkeypatch, alpha="close-hangs", beta="close-hangs")
        c = _client("alpha", "beta")
        c.connect_all(timeout=10.0)
        loop, thread = client_module._loop, client_module._thread
        try:
            with caplog.at_level("WARNING", logger="mcp_client.client"):
                c.disconnect_all(timeout=2.0)
            assert c._done is not None and c._done.is_set(), (
                "a server's task did not unwind after the force-cancel")
            named = _stragglers(caplog)
            assert named and "alpha" in named[0] and "beta" in named[0], named
        finally:
            _drained(loop, thread)


# ---------------------------------------------------------------------------
# ---- MC2: a server that outlives every bound -------------------------------
# ---------------------------------------------------------------------------


class TestAServerThatOutlivesEveryBound:
    """MC2. A server still connecting when the manager's own limit runs out
    ignored its own 20 s bound. It is stopped and reported, and the servers
    that connected stay; only a loop that stops answering fails setup."""

    def test_the_managers_limit_sits_under_the_callers(self):
        assert client_module._connect_window(60.0) == 55.0
        assert client_module._connect_window(2.0) == 1.0

    def test_the_servers_that_connected_stay_usable(self, monkeypatch):
        plan = _wire(monkeypatch, good="ok", deaf="deaf")
        monkeypatch.setattr(client_module, "SERVER_CONNECT_TIMEOUT_S", 0.3)
        c = _client("good", "deaf")
        loop = thread = None
        try:
            started = time.monotonic()
            c.connect_all(timeout=2.0)
            took = time.monotonic() - started
            loop, thread = client_module._loop, client_module._thread
            assert took < 1.9, f"returned after {took:.1f}s, on the caller's limit"
            assert list(c.clients) == ["good"]
            assert c.failures["deaf"] == (
                "TimeoutError (still connecting when the 1.0s limit for every "
                "server ran out)")
            assert c.call_tool("good", "add", {"a": 1, "b": 2})["result"] == {
                "result": 3}
            assert "still connecting" in c.call_tool(
                "deaf", "add", {"a": 1, "b": 2})["error"]
        finally:
            plan.release.set()
            c.disconnect_all()
            _drained(loop, thread)

    def test_one_still_running_at_quit_is_named(self, monkeypatch, caplog):
        """It never connected, so it is not in `clients`; its task still
        holding whatever it opened is what makes it a straggler."""
        plan = _wire(monkeypatch, good="ok", deaf="deaf")
        monkeypatch.setattr(client_module, "SERVER_CONNECT_TIMEOUT_S", 0.3)
        c = _client("good", "deaf")
        c.connect_all(timeout=2.0)
        loop, thread = client_module._loop, client_module._thread
        try:
            with caplog.at_level("WARNING", logger="mcp_client.client"):
                c.disconnect_all(timeout=1.0)
        finally:
            plan.release.set()
            _drained(loop, thread)
        named = _stragglers(caplog)
        assert named and "deaf" in named[0], named
        assert "good" not in named[0], "a server that closed cleanly was named"

    def test_a_server_that_only_never_answers_is_not_a_failed_setup(
            self, monkeypatch):
        """With its own bound above the caller's, a silent server used to
        reach the caller's timeout, and setup failed for every server. The
        manager's limit stops it first now."""
        _wire(monkeypatch, good="ok", silent="never")
        monkeypatch.setattr(client_module, "SERVER_CONNECT_TIMEOUT_S", 120.0)
        c = _client("good", "silent")
        try:
            c.connect_all(timeout=2.0)
            assert list(c.clients) == ["good"]
            assert "limit for every server" in c.failures["silent"]
            assert _soon(lambda: c._tasks["silent"].done()), (
                "the server was reported as stopped and is still connecting")
        finally:
            c.disconnect_all()


# ---------------------------------------------------------------------------
# ---- MC3: a listing that fails ----------------------------------------------
# ---------------------------------------------------------------------------


class TestAListingThatFails:
    """MC3. A server that connected and then failed to list its tools kept
    its connection, and a stdio server's process, until quit -- measured:
    still running 7 s after connect_all returned. It is closed at once now,
    by its own task, and startup does not wait for the close."""

    def test_its_connection_is_closed_at_once(self, monkeypatch):
        plan = _wire(monkeypatch, lister=("list-fails", 0), good="ok")
        c = _client("lister", "good")
        try:
            c.connect_all(timeout=10.0)
            assert c.failures["lister"] == (
                "RuntimeError: listing broke (while listing its tools)")
            assert list(c.clients) == ["good"]
            assert _soon(lambda: "lister" in plan.closed), (
                "the failed server's connection was still open after "
                "connect_all returned")
        finally:
            c.disconnect_all()

    def test_a_listing_that_never_answers_is_closed_and_says_so(
            self, monkeypatch):
        """The reason used to say "no handshake" of a server whose handshake
        had worked."""
        plan = _wire(monkeypatch, lister="list-hangs")
        monkeypatch.setattr(client_module, "SERVER_CONNECT_TIMEOUT_S", 0.5)
        c = _client("lister")
        try:
            c.connect_all(timeout=10.0)
            assert c.failures["lister"] == (
                "TimeoutError (connected, but no tool listing within 0.5s)")
            assert _soon(lambda: "lister" in plan.closed)
        finally:
            c.disconnect_all()

    def test_startup_does_not_wait_for_the_close(self, monkeypatch):
        plan = _wire(monkeypatch, lister=("list-fails", 1.5), good="ok")
        c = _client("lister", "good")
        try:
            started = time.monotonic()
            c.connect_all(timeout=10.0)
            took = time.monotonic() - started
            assert took < 1.0, f"startup waited {took:.1f}s for a failed server's close"
            assert "lister" not in plan.closed
            assert _soon(lambda: "lister" in plan.closed, 5.0), (
                "the close never happened before quit")
        finally:
            c.disconnect_all()

    def test_a_close_still_running_at_quit_is_waited_for(
            self, monkeypatch, caplog):
        """Within the teardown budget, like any other close, and not named
        once it has finished. (The connection used to be closed at quit, so
        this is where the two shapes agree.)"""
        plan = _wire(monkeypatch, lister=("list-fails", 1.0), good="ok")
        c = _client("lister", "good")
        c.connect_all(timeout=10.0)
        with caplog.at_level("WARNING", logger="mcp_client.client"):
            c.disconnect_all(timeout=10.0)
        assert "lister" in plan.closed
        assert _stragglers(caplog) == []


class TestTheReasonNamesTheStep:
    """MC2 and MC3 in the one string both `failures` and the log carry."""

    def test_a_listing_that_timed_out(self):
        assert MCPClient._reason(TimeoutError(), 20.0, client_module._LISTING) == (
            "TimeoutError (connected, but no tool listing within 20.0s)")

    def test_a_listing_that_failed(self):
        assert MCPClient._reason(RuntimeError("x"), 20.0,
                                 client_module._LISTING) == (
            "RuntimeError: x (while listing its tools)")

        class Silent(Exception):
            pass

        assert MCPClient._reason(Silent(), 20.0, client_module._LISTING) == (
            "Silent (while listing its tools)")

    def test_the_limit_for_every_server(self):
        assert MCPClient._reason(TimeoutError(), 55.0,
                                 client_module._EVERY_SERVER) == (
            "TimeoutError (still connecting when the 55.0s limit for every "
            "server ran out)")

    def test_a_handshake_reads_as_it_did(self):
        assert MCPClient._reason(TimeoutError(), 20.0) == (
            "TimeoutError (no handshake within 20.0s)")


# ---------------------------------------------------------------------------
# ---- TB1: teardown keeps to its budget --------------------------------------
# ---------------------------------------------------------------------------


class TestTeardownKeepsToItsBudget:
    """TB1. The polite close, the force-cancel and the join had floors of
    1 s, 1 s and 0.5 s, so a budget under about 3 s overran it (measured:
    0.1 s took 1.0 s, or 2.0 s when the close ignored the cancel too)."""

    def test_a_small_budget_is_not_overrun(self, monkeypatch, caplog):
        _wire(monkeypatch, wedged="close-hangs", good="ok")
        c = _client("wedged", "good")
        c.connect_all(timeout=10.0)
        loop, thread = client_module._loop, client_module._thread
        try:
            started = time.monotonic()
            with caplog.at_level("WARNING", logger="mcp_client.client"):
                c.disconnect_all(timeout=0.5)
            took = time.monotonic() - started
        finally:
            _drained(loop, thread)
        assert took < 0.8, f"a 0.5 s budget took {took:.2f}s"
        named = _stragglers(caplog)
        assert named and "wedged" in named[0], named

    def test_almost_no_budget_ends_on_time(self, monkeypatch):
        _wire(monkeypatch, wedged="close-hangs")
        c = _client("wedged")
        c.connect_all(timeout=10.0)
        loop, thread = client_module._loop, client_module._thread
        logging.disable(logging.WARNING)
        try:
            started = time.monotonic()
            c.disconnect_all(timeout=0.1)
            took = time.monotonic() - started
        finally:
            logging.disable(logging.NOTSET)
            _drained(loop, thread)
        assert took < 0.4, f"a 0.1 s budget took {took:.2f}s"

    def test_the_waits_add_up_to_the_budget(self, monkeypatch):
        """Recorded rather than timed: what the force-cancel and the join are
        each allowed of a 1 s budget once the polite close has had 0.6 s."""
        _wire(monkeypatch, wedged="close-hangs")
        seen = {}
        real_cancel = MCPClient._cancel_manager
        real_join = client_module._shutdown_loop

        def cancel(self, timeout=client_module.SHUTDOWN_TIMEOUT_S):
            seen["cancel"] = timeout
            return real_cancel(self, timeout=timeout)

        def join(join_timeout=client_module.SHUTDOWN_TIMEOUT_S):
            seen["join"] = join_timeout
            return real_join(join_timeout=join_timeout)

        monkeypatch.setattr(MCPClient, "_cancel_manager", cancel)
        monkeypatch.setattr(client_module, "_shutdown_loop", join)
        c = _client("wedged")
        c.connect_all(timeout=10.0)
        loop, thread = client_module._loop, client_module._thread
        logging.disable(logging.WARNING)
        try:
            c.disconnect_all(timeout=1.0)
        finally:
            logging.disable(logging.NOTSET)
            _drained(loop, thread)
        assert seen["cancel"] <= 0.31, (
            f"the force-cancel was allowed {seen['cancel']:.2f}s of what was "
            "left of a 1 s budget")
        assert seen["join"] <= 0.4, (
            f"the join was allowed {seen['join']:.2f}s of what was left")
