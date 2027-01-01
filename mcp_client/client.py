"""
mcp_client/client.py

The async bridge and the MCP client. ROADMAP_v2 §17, D2a/D23.

The MCP SDK is async end to end with no synchronous surface. Making tool
dispatch async to accommodate it would touch every file in this project
and invalidate a wholly synchronous test suite, for a concurrency benefit
nothing here needs. So ONE dedicated background thread owns ONE event
loop for all MCP traffic, and every call crosses into it via
run_coroutine_threadsafe(...).result(timeout=...). `_run()`,
`registry.dispatch()` and every tool handler stay plain sync functions.

--------------------------------------------------------------------
THE MANAGER TASK -- read this before touching connect/disconnect
--------------------------------------------------------------------
§17's spec has connect_all() do `stack.enter_async_context(...)` and
disconnect_all() call `stack.aclose()`. That does not work, and the
failure is not theoretical -- it was reproduced against mcp 2.0.0 before
this file was written:

    RuntimeError: Attempted to exit cancel scope in a different task
                  than it was entered in

Rev. 3 reasoned that the exit stack must live on the MCP *loop*, because
entering on one loop and exiting on another is undefined. True, but not
sufficient. anyio binds cancel scopes to the TASK, and
run_coroutine_threadsafe() creates a NEW TASK for every call. Connecting
in one task and closing from another is illegal even on the same loop.

So a single long-lived _manager() task enters every context, signals
ready, then parks on an event until shutdown -- the stack unwinds in the
same task that entered it. Per-call tasks are fine: calling a method on a
connected client doesn't exit anyone's cancel scope.

If you ever see that RuntimeError again, something moved an
enter/exit across the task boundary. The fix is never "use a different
loop"; it is "do it inside the task that entered it".

ROADMAP_v3 §120 (MC1) MOVED THE ENTERING, NOT THE RULE. Servers connect
at once, and one task cannot enter several contexts at once, so each
server has a long-lived task of its own (`_serve`): it enters that
server's connection, parks until shutdown, and exits it. The manager owns
those tasks instead of one stack. The rule above holds per server -- a
context still unwinds in the task that entered it -- and the manager is
still the one place a force-cancel lands: it passes the cancel on to
every server's task and waits for them (`_wind_down`).
"""

import asyncio
import contextlib
import json
import logging
import re
import threading
import time
from typing import Optional

from mcp import Client
from mcp.client.sse import sse_client
from mcp.client.stdio import StdioServerParameters, stdio_client
from mcp.client.streamable_http import (
    create_mcp_http_client,
    streamable_http_client,
)
from mcp.shared.exceptions import MCPError
from mcp.types import CONNECTION_CLOSED, REQUEST_TIMEOUT
from pydantic import ValidationError

import config as _harness_config
from safety.policy_enforcement import (
    REDACTION_MARKER,
    cut_text,
    redact_diagnostic_text,
)
from security import program_lookup
from tools.builtin import _net_common

logger = logging.getLogger(__name__)

# Rev. 1 S12: MCP servers are third-party code and can hang. A generous default
# beats an indefinite block; individual calls may override.
DEFAULT_CALL_TIMEOUT_S = 180.0
CONNECT_TIMEOUT_S = 60.0
SHUTDOWN_TIMEOUT_S = 15.0

# F6 (#64): the WHOLE teardown -- polite close, force-cancel, loop-thread
# join -- shares this one wall-clock budget, instead of three sequential
# SHUTDOWN_TIMEOUT_S waits whose worst case hung a quitting harness ~45s.
# Master value lives in config.yaml beside the other harness bounds; the
# re-export here keeps it beside its sibling timeouts and gives tests a
# single name to shrink.
TEARDOWN_BUDGET_S = _harness_config.TEARDOWN_BUDGET_S

# How much of a structured error payload rides in the error STRING.
# D23 promises call_tool() returns one error shape, so a server's
# structured_content on a failure belongs inside that string rather than
# in a second key every consumer of a dispatch error would have to learn
# (A32). Bounded because the payload is third-party and the string reaches
# a model: 500 is room for the {code, retry_after, message} an error
# payload actually carries, and the cut is visible for the reason
# _catalog_text's is.
#
# The result AS A WHOLE has its own bound, `max_tool_output_chars` (A79); see
# _normalize.
MAX_ERROR_DETAIL_CHARS = 500

# Per-server, inside the manager. CONNECT_TIMEOUT_S is the caller-side
# budget for ALL servers together; without a per-server bound one hung
# handshake spends it and every server after it in the loop is starved of
# time it never got to use.
SERVER_CONNECT_TIMEOUT_S = 20.0

# How far below the caller-side timeout the protocol-level timeout sits.
# Both are set, and they do different jobs: read_timeout_seconds cancels
# the REQUEST at the protocol level, while future.result(timeout=) only
# unblocks the calling thread and abandons the call locally. The margin
# makes the protocol one win the race, so a hung server is told to stop
# rather than merely stopped being waited on, and the caller gets the
# SDK's specific MCPError instead of a bare TimeoutError.
#
# The future timeout is still needed as a backstop for the case the
# protocol one can't cover: a wedged loop, where no MCP-level response
# (including the timeout) is coming at all.
_TIMEOUT_MARGIN_S = 5.0

# ROADMAP_v3 §120 MC2. How far below the caller's connect budget the
# manager's own limit sits. Every server connects at once, each inside
# SERVER_CONNECT_TIMEOUT_S, so this limit binds only on a server that
# ignored its own bound: the manager stops it, reports it, and keeps the
# servers that did connect. The caller's budget stays as the backstop for
# the one case the manager cannot report on, a loop that has stopped
# answering at all. Never more than half a short budget, so the manager
# still reports before the caller gives up.
_CONNECT_MARGIN_S = 5.0


def _connect_window(timeout: float) -> float:
    """The manager's own connect limit for a caller's `timeout` (MC2)."""
    return timeout - min(_CONNECT_MARGIN_S, timeout / 2)


# ROADMAP_v3 §120 TB1. Teardown never waits longer than its budget. The
# polite close gets this share of it; the force-cancel gets what is left
# after the join's reserve, and the join the rest. There used to be
# floors under each wait (1 s, 1 s and 0.5 s), so a budget under about
# 3 s still took up to 2 s (measured: 0.1 s took 2.0 s when a close
# ignored the cancel too). A budget that small now ends on time, and a
# server not closed by then is named with the stragglers, like any other.
_POLITE_SHARE = 0.6
_JOIN_RESERVE_S = 1.0      # at most; never more than a tenth of the budget

# The step of a server's connect that a failure happened in, for
# MCPClient._reason (ROADMAP_v3 §120 MC2, MC3).
_HANDSHAKE = "handshake"
_LISTING = "listing"
_EVERY_SERVER = "every server"

# `h11._headers.validate` formats `Illegal header value {!r}` with the raw
# header bytes, which would echo an Authorization token on a leading space
# or trailing newline. Scrub the whole value regardless of length or quotes.
_ILLEGAL_HEADER_VALUE = re.compile(r"(Illegal header value\s+).*$", re.DOTALL)
_AUTH_PREFIX = re.compile(r"^(?:Bearer|Basic|Token)\s+(.+)$", re.IGNORECASE)


def _exception_text(e: BaseException) -> str:
    """Exception message safe for logs and terminal diagnostics.

    Pydantic's default `str(ValidationError)` embeds `input_value=<raw>`,
    which leaks credentials when a malformed `env` entry reaches
    `StdioServerParameters`. `h11`'s `LocalProtocolError` similarly embeds
    raw header bytes (`Illegal header value b'...'`). Strip both before
    anything sees the string.
    """
    if isinstance(e, ValidationError):
        parts = []
        for err in e.errors(include_url=False, include_input=False):
            loc = ".".join(str(part) for part in err.get("loc", ()))
            msg = err.get("msg") or "invalid value"
            parts.append(f"{loc}: {msg}" if loc else msg)
        return "; ".join(parts)
    return _ILLEGAL_HEADER_VALUE.sub(rf"\1{REDACTION_MARKER}", str(e))


def _config_secret_literals(cfg) -> list[str]:
    """Literal strings from `cfg.headers` and user/project `cfg.env` that
    must never appear in a connect failure message, longest first."""
    if cfg is None:
        return []
    needles: set[str] = set()
    headers = getattr(cfg, "headers", None)
    if isinstance(headers, dict):
        for value in headers.values():
            if not isinstance(value, str):
                continue
            stripped = value.strip()
            for candidate in (value, stripped):
                if len(candidate) >= 4:
                    needles.add(candidate)
                    needles.add(repr(candidate))
                    needles.add(repr(candidate.encode("utf-8", "surrogateescape")))
            match = _AUTH_PREFIX.match(stripped)
            if match and len(match.group(1)) >= 6:
                needles.add(match.group(1))
    # Plugin servers pass scrubbed/process env in cfg.env; avoid scanning
    # os.environ values like PATH or HOME that are not mcp.json secrets.
    if getattr(cfg, "tier", None) != "plugin":
        env = getattr(cfg, "env", None)
        if isinstance(env, dict):
            for value in env.values():
                if isinstance(value, str) and len(value) >= 6:
                    needles.add(value)
                    needles.add(repr(value))
    return sorted(needles, key=len, reverse=True)


def _scrub_reason_text(text: str, cfg=None) -> str:
    """Redact credentials from an MCP failure string before it reaches
    `self.failures`, `app.log`, or stderr."""
    if not text:
        return text
    for needle in _config_secret_literals(cfg):
        if needle in text:
            text = text.replace(needle, REDACTION_MARKER)
    return redact_diagnostic_text(text)


class _TrackClose:
    """Records that one server's session closed cleanly, so a teardown
    that runs out of budget can NAME which server ignored the shutdown
    request instead of reporting an anonymous hang (F6).

    Recorded only on an unexceptional exit: a session whose __aexit__
    raised, or was interrupted by the force-cancel, did not demonstrably
    close -- and "we stopped waiting for it" is exactly what the
    straggler line means. Attribute access forwards to the real client,
    so list_tools()/call_tool() never notice the wrapper.
    """

    def __init__(self, inner, name: str, closed: set):
        self._inner = inner
        self._name = name
        self._closed = closed

    async def __aenter__(self):
        return await self._inner.__aenter__()

    async def __aexit__(self, *exc):
        result = await self._inner.__aexit__(*exc)
        self._closed.add(self._name)
        return result

    def __getattr__(self, item):
        return getattr(self._inner, item)


_loop: Optional[asyncio.AbstractEventLoop] = None
_thread: Optional[threading.Thread] = None
_loop_lock = threading.Lock()
#: The clients whose manager runs on the loop (ROADMAP_v4 §166, PN30). Your
#: mcp.json's servers share it with each plugin server's own client, and a
#: plugin server stops when its plugin is removed or turned off; the loop
#: stops when the last of them lets go, never under a client still
#: connected.
_holders: set = set()


def _hold(client) -> asyncio.AbstractEventLoop:
    """The loop, started if need be, with `client` holding it -- in ONE
    step under the loop's lock, so the last client letting go cannot stop
    the loop between this client getting it and holding it, and leave it
    waiting on a loop that no longer runs."""
    with _loop_lock:
        loop = _ensure_loop_locked()
        _holders.add(client)
        return loop


def _release(client) -> None:
    with _loop_lock:
        _holders.discard(client)


def _metered_mcp_client(headers=None, timeout=None, auth=None):
    """The SDK's own MCP client, with the MCP meter's hooks on it (§53).

    `sse_client`'s `httpx_client_factory` signature, so the one function
    serves both HTTP transports. The SDK builds the client -- its timeouts,
    its redirect rule -- and `event_hooks` is public on an httpx2 client,
    so nothing here re-states what the SDK already decides.
    """
    client = create_mcp_http_client(headers=headers, timeout=timeout,
                                    auth=auth)
    client.event_hooks = _net_common.mcp_event_hooks()
    return client


def _ensure_loop() -> asyncio.AbstractEventLoop:
    """The one MCP event loop, created on first use."""
    with _loop_lock:
        return _ensure_loop_locked()


def _ensure_loop_locked() -> asyncio.AbstractEventLoop:
    global _loop, _thread
    if _loop is None:
        _loop = asyncio.new_event_loop()
        _thread = threading.Thread(
            target=_loop.run_forever, name="mcp-loop", daemon=True)
        _thread.start()
        logger.debug("Started MCP event loop thread.")
    return _loop


def _shutdown_loop(join_timeout: float = SHUTDOWN_TIMEOUT_S) -> None:
    global _loop, _thread
    with _loop_lock:
        if _loop is None or _holders:
            return
        _loop.call_soon_threadsafe(_loop.stop)
        if _thread is not None:
            _thread.join(timeout=join_timeout)
            if _thread.is_alive():
                logger.warning("MCP loop thread did not stop within %.1fs.",
                               join_timeout)
        _loop = None
        _thread = None


def _detail(structured) -> str:
    """A structured payload as one bounded line, for the error string.

    default=str so a payload holding something JSON cannot carry is still
    reported rather than raising inside the error path -- D23's promise
    that this module returns one error shape has to mean always, which is
    the same argument the broad except in call_tool() makes.
    """
    try:
        rendered = json.dumps(structured, default=str, sort_keys=True)
    except Exception:
        rendered = repr(structured)
    rendered = " ".join(rendered.split())
    if len(rendered) <= MAX_ERROR_DETAIL_CHARS:
        return rendered
    return cut_text(rendered, MAX_ERROR_DETAIL_CHARS - 1).rstrip() + "\u2026"


def _json_chars(structured) -> Optional[int]:
    """How many characters *structured* takes as JSON, or None when it
    cannot be rendered -- which _normalize reads as too large to keep,
    since nothing can say how large it is."""
    try:
        return len(json.dumps(structured, default=str, ensure_ascii=False))
    except Exception:
        return None


def _repeats(structured, text: str) -> bool:
    """Whether *structured* is the server's text over again.

    The SDK's own server sends a tool that returns a string as that text
    AND as `{"result": <the text>}`, and a typed return as the JSON in
    both places. A dropped copy of the text is no loss, and the note says
    so, so the model does not call again for something it already has.
    """
    if structured == {"result": text}:
        return True
    try:
        return json.loads(text) == structured
    except Exception:
        return False


def _normalize(result, tool_name: str = "") -> dict:
    """CallToolResult -> the plain dict shape every other tool handler
    returns (D23).

    Fixing this at the producer rather than the consumer is the whole
    point. Downstream, check_output_policy() calls result.get(key) and
    would raise AttributeError on a pydantic model -- meaning MCP output,
    the output most likely to come from code the user didn't write, is
    exactly the output that would bypass secret redaction. And
    memory.add_tool_result() would str() a pydantic repr into the thread.

    MCP signals tool failure IN BAND via is_error rather than by raising,
    so it maps onto the same {"error": ...} convention _run() already
    understands for ToolCallDenied and disallowed tools. No new error
    channel, no special-casing in the loop.

    Keys are 'content' and 'result' deliberately, though NOT for the
    reason this comment used to give. It said both were in
    safety/policy_enforcement.py's `_SCANNED_KEYS`, so MCP output was
    secret-redacted by the existing layer with no change to it. That set
    no longer exists (#47): check_output_policy scans every value, so any
    key would now be covered. Choosing these two is about matching the
    shape every other handler returns (D23), not about clearing a
    redaction bar.

    Worth keeping as a caution rather than deleting: this docstring is
    the evidence that authors DID read the allowlist as a contract and
    write to it. Two older built-ins returned `results` and never
    satisfied it, which is the defect #47 records.

    v2 renamed these fields to snake_case (.content/.structured_content/
    .is_error); §17's sketch reads the v1 camelCase spellings and would
    silently see is_error as always-False against v2.

    THE RESULT IS BOUNDED HERE, AS A WHOLE, AT `max_tool_output_chars` (A79).
    Every other producer of third-party text bounds what it hands on, and
    this one handed on anything: 10 MB of text, of structured content or
    of an error message went through whole, into the thread and the
    model's context, behind a redaction pass that took 1.2-2.5 s over it.
    The server's text is cut at the bound with a note giving the size it
    had. A structured payload is kept whole if it fits in what the text
    left of the bound, and otherwise dropped with a note -- never cut,
    since a JSON document cut short can read as complete. A server that
    follows the MCP spec sends structured output as text as well, so the
    text usually carries what was dropped, and the note says when it was
    a repeat (see `_repeats`). The bound is `max_tool_output_chars`
    because it is already how much one read is, and the compaction
    headroom check measures a read against it.
    """
    bound = int(_harness_config.MAX_TOOL_OUTPUT_CHARS)
    blocks = getattr(result, "content", None) or []
    kept, dropped = [], []
    for block in blocks:
        kind = getattr(block, "type", None) or "unknown"
        if kind == "text":
            value = getattr(block, "text", None)
            if value:
                kept.append(value)
            # AN EMPTY TEXT BLOCK HAS NOTHING TO DROP. It is filtered out
            # of the join either way, but counting it as dropped content
            # made the placeholder contradict itself -- `text("")` came
            # back as "[non-text MCP content: text]", reporting the kind
            # as non-text when the kind is text.
            continue
        dropped.append(kind)

    full = "\n".join(kept)
    text = cut_text(full, bound)
    sent, shown = len(full), len(text)
    if dropped:
        # APPENDED, NOT SUBSTITUTED (A32). Non-text blocks (images,
        # embedded resources) are still dropped -- the harness has no
        # multimodal tool-result path, and inventing one here is scope the
        # rest of the design can't carry. What changed is WHEN the
        # disclosure happens: the placeholder used to fire only when NO
        # text survived, so a result carrying text AND non-text dropped
        # the non-text silently, and "Chart generated:" with no chart and
        # no note is a result the model will answer from. CallToolResult.
        # content is a REQUIRED list of mixed block types on the installed
        # SDK, so that shape is first-class in the protocol rather than
        # hypothetical.
        kinds = ", ".join(sorted(set(dropped)))
        note = f"[non-text MCP content: {kinds}]"
        text = f"{text}\n{note}" if text else note
        # ONE WARNING NAMING THE TOOL AND WHAT CHANGED, which is the rule
        # #49 was filed to establish and which this function broke on all
        # three of its dropping paths. The tool name is a PARAMETER
        # because this function could not name the tool -- it took the
        # result alone, so the rule was unsatisfiable here as written.
        logger.warning(
            "MCP tool %s returned %d non-text block(s) (%s); this harness "
            "has no multimodal tool-result path, so they were dropped and "
            "the result says so in band.",
            tool_name or "<unknown>", len(dropped), kinds)

    if shown < sent:
        # After the non-text note, so neither note is what the cut takes.
        note = (f"[MCP result cut: the server sent {sent:,} characters of "
                f"text, and the {shown:,} shown end at the last word break "
                f"inside the bound, max_tool_output_chars ({bound:,})]")
        text = f"{text}\n{note}" if text else note
        logger.warning(
            "MCP tool %s returned %d characters of text; it was cut to %d "
            "(max_tool_output_chars is %d) and the result says so in band.",
            tool_name or "<unknown>", sent, shown, bound)

    structured = getattr(result, "structured_content", None)
    if getattr(result, "is_error", False):
        message = text or "MCP tool call failed"
        if structured is not None:
            # D23's ONE error shape, not a second key (A32): a server
            # reporting {code: 429, retry_after: 30} used to lose it
            # entirely, so the one thing that would have explained the
            # failure was the one thing dropped.
            detail = _detail(structured)
            message = f"{message} (server detail: {detail})"
            logger.warning(
                "MCP tool %s failed with a structured payload; it is "
                "folded into the error string: %s",
                tool_name or "<unknown>", detail)
        return {"error": message}

    if structured is not None:
        size, room = _json_chars(structured), bound - shown
        if size is None or size > room:
            if size is None:
                why = "it could not be rendered as JSON to be measured"
            else:
                why = (f"it is {size:,} characters as JSON, and the text "
                       f"left {room:,} of the bound, max_tool_output_chars "
                       f"({bound:,})")
            if _repeats(structured, full):
                why += "; it repeats the server's text"
            note = f"[MCP structured result dropped: {why}]"
            text = f"{text}\n{note}" if text else note
            logger.warning(
                "MCP tool %s returned structured content of %s characters "
                "with %d left of max_tool_output_chars; it was dropped and the "
                "result says so in band.",
                tool_name or "<unknown>",
                "unmeasurable" if size is None else size, room)
            structured = None

    out = {"content": text}
    if structured is not None:
        out["result"] = structured
    return out


class _Cancelled(Exception):
    """The caller's cancel token fired while a call was in flight."""


#: The SDK's codes for a connection that is gone or a request nobody
#: answered: after either, a plugin's server is started again (PN30). A
#: JSON-RPC error a server sends about the call itself is not one -- but a
#: server can SEND either code, and the SDK raises the same error for it,
#: so a ping decides (PN46, the owner's answer in batch 274).
_BROKEN_CODES = frozenset({CONNECTION_CLOSED, REQUEST_TIMEOUT})
#: How long a server has to answer that ping.
PING_TIMEOUT_S = 5.0


def _bounded_error(text: str) -> str:
    """An error's text as a result's would be: at most `max_tool_output_chars`,
    with a note when cut. A server's own message went to the model whole
    (batch 274), where A79 bounds its results."""
    bound = int(_harness_config.MAX_TOOL_OUTPUT_CHARS)
    if len(text) <= bound:
        return text
    return (cut_text(text, bound) + f" [MCP error cut: it had {len(text):,} "
            f"characters, and the first {bound:,} are shown, max_tool_output_chars]")


def _result(future, timeout: float, cancel):
    """`future.result(timeout)`, checking `cancel` (anything with a
    `cancelled()` method) every 0.2 s when there is one."""
    if cancel is None:
        return future.result(timeout=timeout)
    deadline = time.monotonic() + timeout
    while True:
        left = deadline - time.monotonic()
        if left <= 0:
            raise TimeoutError
        try:
            return future.result(timeout=min(left, 0.2))
        except TimeoutError:
            if future.done():
                raise
            if cancel.cancelled():
                raise _Cancelled from None


class MCPClient:
    """Connects to configured MCP servers and exposes a synchronous
    call_tool() that looks completely ordinary to registry.dispatch()."""

    def __init__(self, server_configs: dict):
        # Set, and inspectable (§17 AC1). Rev. 1 omitted this assignment
        # entirely -- a real bug (C10) that made every later method fail
        # on a missing attribute.
        self.server_configs = server_configs
        self.clients: dict = {}
        self.failures: dict = {}      # server name -> why it isn't usable
        self._closed: set = set()     # servers whose session closed cleanly
        # F8 (#63): the catalogue gathered during connect, inside that
        # call's per-server timeout. Registration serves from here --
        # which removes MCP's one bridge call with NO protocol timeout,
        # and the window where a slow post-connect listing burned its
        # own 30s. A miss falls back to fetching.
        self._catalogs: dict = {}
        # ROADMAP_v3 §120 MC1: server name -> the task that holds its
        # connection, for this generation. A task still running at
        # teardown is a connection still open, connected or not.
        self._tasks: dict = {}
        self._ready: Optional[asyncio.Event] = None
        self._shutdown: Optional[asyncio.Event] = None
        self._done: Optional[asyncio.Event] = None
        self._task = None
        # Servers whose last call failed below MCP's own error reporting --
        # the protocol, the clock or the transport -- rather than with an
        # error the server sent. A plugin's server is restarted after one
        # (PN30); your own servers' calls do not read it.
        self.broken: set = set()

    # -- connection ------------------------------------------------------

    def _transport_for(self, cfg):
        """SDK object for one server. v2 collapsed v1's stdio-vs-HTTP
        branch: Client() takes a Transport, a URL string, or an in-process
        server object, so this returns whichever and Client sorts it out."""
        if cfg.transport == "stdio":
            return stdio_client(StdioServerParameters(
                command=cfg.command,
                args=[str(a) for a in cfg.args],
                # The SDK hands a server twelve variables, not this
                # process's environment, so the one that keeps the
                # current folder out of its lookups is added here
                # (ROADMAP_v3 §146, BN7).
                env=program_lookup.server_env(cfg.env) or None,
                cwd=cfg.cwd,
            ))
        if cfg.transport == "sse":
            # SSE must ALWAYS build its own transport: a bare URL string
            # means STREAMABLE HTTP to Client(), which is exactly the
            # silent misconnection #62 records. Headers go straight to
            # the SDK (its signature takes `headers=`), through the same
            # create_mcp_http_client defaults -- so an Authorization
            # header authenticates here too, never discarded (M19's
            # property holds on both HTTP transports).
            #
            # ROADMAP_v3 §53: with the MCP meter on, the SDK's own factory
            # builds the client and the meter's hooks go on it, so its
            # timeouts are the SDK's and only the counting is ours.
            if _net_common.MCP.enabled():
                return sse_client(
                    cfg.url,
                    headers=dict(cfg.headers) or None,
                    httpx_client_factory=_metered_mcp_client,
                )
            return sse_client(
                cfg.url,
                headers=dict(cfg.headers) or None,
            )
        if cfg.transport == "http":
            # `headers` was parsed into ServerConfig and then never used:
            # a bare URL carries none of them, so a server configured with
            # an Authorization header connected UNAUTHENTICATED, with
            # nothing indicating they had been discarded. In v2 headers
            # live on the httpx2 client, and the SDK ships the helper that
            # applies its own MCP defaults alongside them -- so this uses
            # that rather than hand-building a client and losing the
            # SSE-friendly timeouts. Without headers the SDK builds its own
            # client, exactly as Client() does for a bare URL.
            #
            # NEVER a bare URL now, even without headers (batch 208): mcp
            # 2.3.0 fails a call whose one server-sent event exceeds
            # `max_sse_event_size`, and a bare URL takes the SDK's 1 MiB,
            # which a streamed screenshot passes. config.yaml's
            # `mcp_max_event_bytes` is the ceiling, read per connection. It
            # bounds STREAMED answers only: one sent as plain JSON is read
            # whole (CONFIG_ARCHITECTURE.md has the measurement). The legacy
            # "sse" branch above keeps the SDK's fixed 1 MiB: `sse_client`
            # takes no size.
            #
            # ROADMAP_v3 §53: with the MCP meter on there is ALWAYS a client
            # of ours, headers or not, because the hooks have to be on it.
            # Built by the SDK's helper either way, so its timeouts hold.
            if _net_common.MCP.enabled():
                http_client = _metered_mcp_client(
                    headers=dict(cfg.headers) or None)
            elif cfg.headers:
                http_client = create_mcp_http_client(headers=dict(cfg.headers))
            else:
                http_client = None
            return streamable_http_client(
                cfg.url,
                http_client=http_client,
                max_sse_event_size=_harness_config.MCP_MAX_EVENT_BYTES,
            )
        raise ValueError(cfg.error or "unusable server configuration")

    @staticmethod
    def _reason(e: BaseException, budget: Optional[float] = None,
                step: str = _HANDSHAKE, *, cfg=None) -> str:
        """Why a server is unusable, in one string for BOTH consumers.

        Batch 121, from the owner's log: `MCP server 'joplin' failed to
        connect: ` and nothing after the colon. The per-server
        asyncio.timeout raises TimeoutError, whose str() is "" -- so the
        %s below rendered nothing, and the one message that explains a
        silent MCP named no cause at all.

        It was also TWO strings: `failures` carried the exception type and
        the log line did not, so the better of the two never reached the
        place a user looks first. One copy now, and the timeout names its
        budget because "it timed out" without a duration leaves the
        reader unable to tell a dead server from a slow one.

        ROADMAP_v3 §120: the STEP is named as well. A server that answered
        the handshake and then failed to list its tools read "no handshake
        within 3.0s" -- measured, on a server whose handshake had worked
        (MC3). A server still connecting when the limit for every server
        ran out says that limit, not its own (MC2).
        """
        text = _scrub_reason_text(_exception_text(e), cfg)
        if step == _LISTING:
            if isinstance(e, TimeoutError) and not text and budget is not None:
                return (f"{type(e).__name__} (connected, but no tool listing "
                        f"within {budget}s)")
            head = f"{type(e).__name__}: {text}" if text else type(e).__name__
            return f"{head} (while listing its tools)"
        if step == _EVERY_SERVER:
            return (f"{type(e).__name__} (still connecting when the {budget}s "
                    "limit for every server ran out)")
        if text:
            return f"{type(e).__name__}: {text}"
        if isinstance(e, TimeoutError) and budget is not None:
            return f"{type(e).__name__} (no handshake within {budget}s)"
        return type(e).__name__

    async def _manager(self, window: float):
        """Owns every server's task for the whole process lifetime. See the
        module docstring -- this shape is required, not stylistic.

        ROADMAP_v3 §120 MC1: every server connects AT ONCE, each in a task
        of its own (`_serve`), which enters its connection, parks until
        shutdown and closes it. One at a time, three servers that never
        answered spent the whole 60 s connect budget (measured: 62.3 s with
        real children); the caller's timeout then tore down the server that
        had connected, and the one after them was never tried. Startup now
        waits for the slowest server, not the sum of them. The results are
        kept in mcp.json's order, whatever order the servers finish in.

        MC2: `window` is the manager's own limit, a little under the
        caller's. A server still connecting when it runs out ignored its own
        bound; it is stopped and reported, and the servers that connected
        stay usable.
        """
        tasks: dict = {}
        settled: dict = {}
        connected: dict = {}
        graceful = False
        try:
            loop = asyncio.get_running_loop()
            for name, cfg in self.server_configs.items():
                if cfg.disabled:
                    logger.info("MCP server %r is disabled; skipping.", name)
                    continue
                settled[name] = asyncio.Event()
                tasks[name] = loop.create_task(
                    self._serve(name, cfg, settled[name], connected),
                    name=f"mcp-server-{name}")
            self._tasks = tasks
            try:
                async with asyncio.timeout(window):
                    for event in settled.values():
                        await event.wait()
            except TimeoutError:
                for name, event in settled.items():
                    if event.is_set():
                        continue
                    tasks[name].cancel()
                    why = self._reason(TimeoutError(), window, _EVERY_SERVER)
                    self.failures[name] = why
                    logger.warning("MCP server %r failed to connect: %s",
                                   name, why)
            for name in settled:
                if name in connected:
                    client, tools = connected[name]
                    self.clients[name] = client
                    self._catalogs[name] = tools
            ordered = {name: self.failures[name] for name in settled
                       if name in self.failures}
            ordered.update((name, why) for name, why in self.failures.items()
                           if name not in ordered)
            self.failures.clear()
            self.failures.update(ordered)
            self._ready.set()
            await self._shutdown.wait()
            graceful = True
        except Exception:
            logger.exception("MCP manager task failed")
            if self._ready is not None and not self._ready.is_set():
                self._ready.set()
        finally:
            await self._wind_down(tasks, cancel=not graceful)
            if self._done is not None:
                self._done.set()

    async def _serve(self, name: str, cfg, settled: asyncio.Event,
                     connected: dict) -> None:
        """One server's connection, from connect to close, in a task of its
        own (ROADMAP_v3 §120 MC1).

        The context is entered and exited HERE, so the module docstring's
        cancel-scope rule holds per server. `settled` is set once the server
        is usable or has failed, which is all startup waits for.
        """
        try:
            async with contextlib.AsyncExitStack() as stack:
                step = _HANDSHAKE
                try:
                    # PER-SERVER bound, not just the caller's blanket one.
                    # v2's list_tools() takes no read_timeout_seconds, so a
                    # server that spawns and then never answers the handshake
                    # would otherwise consume the whole shared connect budget.
                    async with asyncio.timeout(SERVER_CONNECT_TIMEOUT_S):
                        client = await stack.enter_async_context(
                            _TrackClose(
                                Client(self._transport_for(cfg)), name,
                                self._closed)
                        )
                        # Validation is by connection (§17 decision G): a
                        # server that connects AND lists its tools is
                        # usable. The listing IS registration's catalogue
                        # (F8): cached, served from, never fetched twice.
                        step = _LISTING
                        tools = await client.list_tools()
                except Exception as e:
                    # One unreachable server must never take down the
                    # others, or a single stale entry makes the whole
                    # harness unusable. §17's sketch had no try/except here.
                    why = self._reason(e, SERVER_CONNECT_TIMEOUT_S, step,
                                       cfg=cfg)
                    self.failures[name] = why
                    logger.warning("MCP server %r failed to connect: %s",
                                   name, why)
                    # MC3: startup is told now, and leaving the stack closes
                    # a transport that DID connect -- a stdio server's
                    # process with it -- here, in the task that opened it,
                    # rather than at quit. Measured before: still running
                    # 7 s after connect_all returned, and until disconnect.
                    settled.set()
                    return
                connected[name] = (client, list(tools.tools))
                logger.info("MCP server %r connected (%d tools).",
                            name, len(tools.tools))
                settled.set()
                await self._shutdown.wait()
        except Exception as e:
            logger.warning("MCP server %r did not close cleanly: %s",
                           name, self._reason(e, cfg=cfg))
        finally:
            settled.set()

    @staticmethod
    async def _wind_down(tasks: dict, cancel: bool) -> None:
        """Wait for every server's task to end, each closing its own
        connection. After a graceful shutdown each one is already closing;
        otherwise -- the manager failed, or was cancelled while connecting
        -- each is cancelled first. A cancel that reaches the manager WHILE
        it waits is passed on to every server's task, which is how
        disconnect_all's force-cancel still reaps them all (§37 M18)."""
        pending = {task for task in tasks.values() if not task.done()}
        if cancel:
            for task in pending:
                task.cancel()
        while pending:
            try:
                _, pending = await asyncio.wait(pending)
            except asyncio.CancelledError:
                for task in pending:
                    task.cancel()
        for task in tasks.values():
            if not task.cancelled():
                # Retrieved, so asyncio never reports it at collection.
                task.exception()

    def connect_all(self, timeout: float = CONNECT_TIMEOUT_S) -> None:
        """Connect every configured server. Synchronous, callable from
        ordinary startup code; the bridge does the rest."""
        if not self.server_configs:
            return
        if self._task is not None:
            # #219, batch 213, the owner's choice of raising over tearing
            # down first. Every attribute below is rebound, so a second call
            # used to abandon the first generation's manager parked on a
            # `_shutdown` nothing could set any more -- its child processes
            # with it, and no straggler warning. Nothing reconnects today
            # (one call site, main.py); F7's runtime /mcp would, and it has
            # to disconnect on purpose.
            raise RuntimeError(
                "connect_all() on an MCP client that is already connected; "
                "call disconnect_all() first")
        loop = _hold(self)
        window = _connect_window(timeout)

        async def _start():
            self._ready = asyncio.Event()
            self._shutdown = asyncio.Event()
            self._done = asyncio.Event()
            self._task = loop.create_task(self._manager(window))
            await self._ready.wait()

        started = asyncio.run_coroutine_threadsafe(_start(), loop)
        try:
            started.result(timeout=timeout)
        except Exception:
            # A timeout here used to abandon the manager permanently. It
            # would still be parked mid-connect holding every child process
            # already spawned, and NOTHING could close it: disconnect_all()
            # waits on _done, which a stuck manager never sets. So one hung
            # server orphaned every other server's subprocess -- the exact
            # inversion of this file's "one unreachable server must never
            # take down the others" invariant.
            #
            # ROADMAP_v3 §120 MC2: only a LOOP THAT STOPPED ANSWERING gets
            # here now. A server that merely never answers is stopped at the
            # manager's own limit, a little under this one, and the servers
            # that connected are kept; nothing the manager could report on
            # reaches this branch.
            #
            # `started` IS RELEASED TOO (A33), and it is a different object
            # from the manager: _start() is still awaiting _ready when the
            # caller's budget runs out, and the two lines below stop the
            # loop out from under it. Left pending, asyncio reports "Task
            # was destroyed but it is pending!" through its own logger at
            # whatever moment the GC gets to it -- and the TUI's
            # TranscriptLogHandler is on the ROOT logger, so that line can
            # surface in a user's transcript naming nothing and
            # attributable to nothing. Cancelled FIRST, while the loop is
            # still running to deliver it; _cancel_manager() needs the
            # same loop alive and _shutdown_loop() is what ends it.
            started.cancel()
            self._cancel_manager()
            self.clients.clear()
            self._catalogs.clear()
            self._tasks = {}
            self._task = None
            _release(self)
            _shutdown_loop()
            raise

    # -- calling ---------------------------------------------------------

    def list_tools(self, server_name: str):
        """The server's tool catalogue from the connect-time cache (F8).
        A copy comes back, so a caller cannot mutate the cache."""
        return list(self._catalogs[server_name])

    def call_tool(self, server_name: str, tool_name: str, params: dict,
                  timeout: float = DEFAULT_CALL_TIMEOUT_S,
                  cancel=None) -> dict:
        """The synchronous entry point every ToolSpec.handler calls.

        Looks ordinary to registry.dispatch() regardless of whether the
        caller sits on Textual's main loop, a worker thread, or a plain
        CLI script -- the bridge is what makes caller context irrelevant.

        Returns a plain dict, never a CallToolResult (D23, §17 AC6).
        """
        client = self.clients.get(server_name)
        if client is None:
            reason = self.failures.get(server_name, "not connected")
            return {"error": f"MCP server {server_name!r} is unavailable: {reason}"}

        # ROADMAP_v3 §53 (IO11). Admitted HERE, before anything is sent, and
        # never in the HTTP hooks: a refusal raised inside the SDK would
        # surface in its background writer and read as a timeout. Only the
        # servers the meter can see are asked -- a "stdio" server's traffic
        # is its own process's, and IO5 says so rather than pretending.
        cfg = self.server_configs.get(server_name)
        if getattr(cfg, "transport", None) in ("http", "sse"):
            try:
                _net_common.MCP.admit(_net_common.mcp_call_bytes(params))
            except _net_common.NetworkLimitReached as e:
                return {"error": e.reason}

        loop = _ensure_loop()
        protocol_timeout = max(1.0, timeout - _TIMEOUT_MARGIN_S)
        coro = client.call_tool(tool_name, params,
                               read_timeout_seconds=protocol_timeout)
        future = asyncio.run_coroutine_threadsafe(coro, loop)
        self.broken.discard(server_name)
        try:
            return _normalize(_result(future, timeout, cancel), tool_name)
        except _Cancelled:
            # ROADMAP_v4 §166 (PN30): a plugin tool's call is cancellable, as
            # its own tools' calls are. Cancelling the future cancels the
            # SDK's request task, which tells the server.
            future.cancel()
            return {"error": f"MCP tool {tool_name!r} was cancelled"}
        except MCPError as e:
            # v2 raises for protocol-level failures -- including timeout,
            # which is code -32001 -- where v1 reported everything in
            # band. Map onto the same {"error": ...} convention so the
            # loop keeps exactly one error shape to understand.
            if e.code in _BROKEN_CODES and not self._answers(client, loop):
                self.broken.add(server_name)
            return {"error": _bounded_error(f"MCP call failed: {e}")}
        except TimeoutError:
            # The protocol timeout should have fired first. Reaching here
            # means the loop itself is wedged; cancel so the coroutine
            # can't outlive the call.
            self.broken.add(server_name)
            future.cancel()
            return {"error": f"MCP tool {tool_name!r} timed out after {timeout}s"}
        except Exception as e:
            self.broken.add(server_name)
            # LAST, so the two specific branches above keep their handling
            # (notably future.cancel()). MCPError is not the only thing v2
            # raises: an outputSchema violation surfaces as a bare
            # RuntimeError and a malformed payload as a pydantic
            # ValidationError. dispatch() has no handler-exception catch
            # and _run() catches only ToolCallDenied, so anything escaping
            # here takes down the whole conversation -- or all ten research
            # passes -- on one buggy third-party server. D23 promises this
            # function returns ONE error shape; that has to mean always.
            logger.debug("MCP call raised", exc_info=True)
            return {"error": _bounded_error(
                f"MCP call failed: {type(e).__name__}: {e}")}

    @staticmethod
    def _answers(client, loop) -> bool:
        """Whether the session still answers a ping within PING_TIMEOUT_S:
        the line between a server that sent a broken code and one whose
        connection is gone (PN46)."""
        # Through the session: `Client.send_ping` warns on every use, since
        # MCP's 2026-07-28 revision removed ping. A server on that revision
        # answers -32601, which is an answer (measured on SDK 2.3.0).
        future = asyncio.run_coroutine_threadsafe(
            client.session.send_ping(), loop)
        try:
            future.result(timeout=PING_TIMEOUT_S)
            return True
        except MCPError as e:
            # A server that refuses the ping still answered it; only the
            # SDK's own codes say nothing did.
            return e.code not in _BROKEN_CODES
        except Exception:  # noqa: BLE001 - any other failure is no answer
            future.cancel()
            return False

    # -- shutdown --------------------------------------------------------

    def _cancel_manager(self, timeout: float = SHUTDOWN_TIMEOUT_S) -> None:
        """Force the manager task to unwind its exit stack.

        Cancellation is the ONLY way to close the stack from outside the
        graceful path, and it works for the same reason the graceful path
        does: CancelledError is raised inside the manager's `async with`,
        so __aexit__ runs in the task that entered it. Calling aclose()
        from any other task is the cancel-scope error this module's
        docstring is about.
        """
        task, loop = self._task, _loop
        if task is None or loop is None:
            return
        try:
            async def _cancel():
                task.cancel()
                if self._done is not None:
                    await self._done.wait()
            asyncio.run_coroutine_threadsafe(_cancel(), loop).result(timeout=timeout)
        except Exception as e:
            logger.warning("MCP manager task did not cancel cleanly: %s", e)

    def disconnect_all(self, timeout: float = None) -> None:
        """Close every session and stop the loop thread.

        Not tidiness: stdio servers are child processes THIS harness
        spawned. The daemon thread dies at interpreter exit without
        unwinding the stack, and the failure mode is orphaned
        subprocesses accumulating across sessions.

        F6 (#64): `timeout` is ONE budget for everything -- the polite
        close gets its first slice, force-cancel takes what remains
        (minus a join reserve), the loop-thread join takes the rest. It
        used to be three sequential SHUTDOWN_TIMEOUT_S waits, so one
        wedged server hung a quitting harness ~45s and Ctrl+C paid all
        of it. Servers that never confirmed a clean close by expiry are
        named in a WARNING.

        ROADMAP_v3 §120 TB1: the three waits add up to the budget and never
        more -- there are no floors under them -- and a server task still
        running at the end is named with the stragglers (MC2, MC3).
        """
        budget = TEARDOWN_BUDGET_S if timeout is None else timeout
        if self._task is None or _loop is None:
            _release(self)
            _shutdown_loop()
            return

        started = time.monotonic()

        def remaining() -> float:
            return max(0.0, budget - (time.monotonic() - started))

        polite = budget * _POLITE_SHARE
        reserve = min(_JOIN_RESERVE_S, budget * 0.1)
        graceful = False
        try:
            async def _stop():
                self._shutdown.set()
                await self._done.wait()
            asyncio.run_coroutine_threadsafe(_stop(), _loop).result(
                timeout=polite)
            graceful = True
        except Exception as e:
            logger.warning("MCP shutdown did not complete cleanly within "
                           "%.1fs of the %.1fs teardown budget: %s",
                           polite, budget, e)
        if not graceful:
            # The stack is still open and the children are still ours.
            # Asking politely didn't work, so cancel -- otherwise this
            # returns having reaped nothing while reporting only a warning.
            self._cancel_manager(timeout=max(0.0, remaining() - reserve))

        # A server task still running is a connection still open, whether
        # or not it ever connected: one stopped at the connect limit (MC2),
        # or still closing after a failed listing (MC3).
        unfinished = {name for name, task in self._tasks.items()
                      if not task.done()}
        stragglers = sorted((set(self.clients) - self._closed) | unfinished)
        if stragglers:
            logger.warning(
                "MCP server(s) %s did not confirm a clean close within the "
                "%.1fs teardown budget; their child processes may outlive "
                "this session.", ", ".join(stragglers), budget)

        self.clients.clear()
        self._catalogs.clear()
        # #219. Keyed by server name, so a clean close kept from this
        # generation would answer for the next one's straggler check.
        self._closed.clear()
        self._tasks = {}
        self._task = None
        _release(self)
        _shutdown_loop(join_timeout=remaining())
