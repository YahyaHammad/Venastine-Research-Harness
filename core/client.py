import base64
import binascii
import contextlib
import json
import logging
import math
import os
from dataclasses import dataclass, field
from typing import Optional
from urllib.parse import urlsplit
from uuid import UUID, uuid4

import config
import config_moves
import config_schema
import credentials
from core import provider_errors
from core.ansi import for_display
from safety.policy_enforcement import redact_diagnostic_text

# A name of this module's own, not a from-import of the function: the suite
# replaces `core.client.load_provider_data` to hand a call a provider table,
# and one module imported both ways reads as an accident to a checker.
load_provider_data = credentials.load_provider_data

# ROADMAP_v2 §33 W7 (#135). The three provider SDKs are NOT imported here.
#
# core.loop imports this module and main.py imports core.loop, so a module
# -scope `from openai import OpenAI` is paid by every invocation of either
# shell -- `--help`, `--summary`, a mistyped flag, the thread picker --
# before argparse runs. Measured on Windows: 5.6s to print --help, of
# which 3.5s was the three SDKs, and no run uses more than one of them.
#
# Each import therefore sits at the point of use, INSIDE the branch that
# needs it rather than at the top of the enclosing function: a
# GOOGLE-only name imported at the top of `_messages_for_provider` would
# be paid on every Anthropic turn, which is most of them, and would leave
# the defect in place while looking fixed.
#
# Deferred imports are otherwise not this file's idiom. The trade is
# stated here rather than left to be re-derived: `import` is cached after
# the first call, so the cost is a dict lookup per call on the hot path
# and seconds saved on every launch that never makes one.

logger = logging.getLogger(__name__)

# Caches initialized clients so repeated calls for the same provider don't
# rebuild the client (and re-read the credentials file) every time.
_client_cache: dict[str, object] = {}

#: What an OpenAI-compatible provider with an empty API_KEY is sent instead
#: (batch 258; see api_initialization). Says what it is, to anyone reading
#: a server's log, and is not shaped like any provider's real key.
KEYLESS = "venastine-no-key-configured"

#: How long a metadata lookup -- a model's context window, its effort
#: levels, a provider's listing -- waits for a byte (ROADMAP_v3 §102, MW2,
#: the owner's figure). Not `model_call_read_timeout_s`: a model's first
#: token can legitimately take minutes, and `GET /models` cannot. Measured
#: on main, the lookups shared the model call's 600 s, and each was tried
#: three times, so a stalled endpoint spent an hour on them before the call
#: was sent. Each lookup already warns and falls back when it fails.
LOOKUP_READ_TIMEOUT_S = 30.0

#: How long a connection may take to open: the figure both SDKs build
#: their own default with (`Timeout(600, connect=5.0)`, openai 3.45.0 and
#: anthropic 2.5.0), kept, so a host that does not answer at all still
#: fails in seconds. google-genai takes one figure for everything.
CONNECT_TIMEOUT_S = 5.0


def _timeout(read_s: float):
    """`read_s` for each read, write and pool wait, and CONNECT_TIMEOUT_S
    to connect: the SDKs' default with its 600 replaced.

    PER READ, NOT PER CALL, which is httpx's meaning and why 600 is not
    a cap on an answer's length: a stream that sends a byte every minute
    never times out. httpx2, imported here, because the SDKs take its
    `Timeout` and the suite fakes the SDKs but not it.
    """
    import httpx2

    return httpx2.Timeout(read_s, connect=CONNECT_TIMEOUT_S)


def _no_retries() -> dict:
    """What every openai and anthropic client is built with (§102, MW1,
    MW2): no SDK retry, and the configured read timeout.

    `max_retries=0`, so the attempt loop in `core/loop.py` is the only
    thing that sends a request again, and every retry is a WARNING. Measured
    on main with the SDKs' default of two: three requests per attempt,
    nine per call, logged at INFO, so never on a screen.
    """
    return {"max_retries": 0,
            "timeout": _timeout(config.MODEL_CALL_READ_TIMEOUT_S)}


def _google_options() -> dict:
    """google-genai's constructor arguments: the meter's client when it is
    on, and the read timeout always (§102, MW2).

    google-genai HAD NO TIMEOUT. `HttpOptions.timeout` defaults to None,
    which it passes to httpx per request, and None there is no limit --
    measured on 2.34.0: a stalled endpoint still blocked after twenty
    seconds on its first request, and nothing would ever end it. Its
    `timeout` is in milliseconds and covers the connect too. It retries
    nothing without `retry_options` (CONFIG_ARCHITECTURE.md), which stays
    so. Setting a timeout also makes it send `X-Server-Timeout` with the
    same figure, so the server is told when the client stops listening.
    """
    timeout_ms = math.ceil(config.MODEL_CALL_READ_TIMEOUT_S * 1000)
    metered = _metered("google", timeout_ms=timeout_ms)
    return metered or {"http_options": {"timeout": timeout_ms}}


def _lookup_timeout():
    """The per-request `timeout` of an openai or anthropic lookup."""
    return _timeout(LOOKUP_READ_TIMEOUT_S)


def _google_lookup_config() -> dict:
    """The per-request `config` of a google-genai lookup."""
    return {"http_options": {
        "timeout": math.ceil(LOOKUP_READ_TIMEOUT_S * 1000)}}


def api_initialization(provider_name: str):
    if provider_name in _client_cache:
        return _client_cache[provider_name]

    provider_data = load_provider_data()

    # #24. The file's absence and the provider's absence are different
    # problems and now say so: the first names the path that was checked
    # and its remedy, the second names what IS configured, like /model's
    # refusal. Still ValueError either way -- callers (and tests) catch
    # the type, not the text. The constant is read THROUGH the module,
    # not imported: a from-import would freeze the value at this module's
    # import time and a test's monkeypatch of credentials.LLM_PROVIDERS_FILE
    # would not be seen here. `source_exists` asks the file or, since
    # ROADMAP_v3 §124, the encrypted store, whichever holds the entries.
    if not provider_data and not credentials.source_exists():
        raise ValueError(credentials.no_providers_message())
    if provider_name not in provider_data:
        raise ValueError(credentials.unknown_provider_message(
            provider_name, provider_data))

    entry = provider_data[provider_name]

    # ROADMAP_v3 §83. Routed by NAME, before the flag: the plan is not
    # v1-compatible and must never fall to the Chat Completions branch.
    if provider_name == "CHATGPT":
        client = _chatgpt_client()
    elif entry.get("is_v1_compatible", False):
        from openai import OpenAI
        # BATCH 258. An EMPTY key is sent as KEYLESS. openai 3.x refuses
        # "" while the client is being built -- "Missing credentials ...
        # set the OPENAI_API_KEY environment variable", measured on 3.45.0
        # -- which broke the one configuration this harness says needs no
        # key (credentials.missing_key_message: "unless it is a local
        # endpoint that needs none"), and said so in another vendor's
        # words. A local server ignores the placeholder; a remote one
        # answers 401, and launch has already warned that the key is empty.
        client = OpenAI(base_url=entry["API_URL"],
                        api_key=entry["API_KEY"] or KEYLESS,
                        **_no_retries(), **_metered("openai"))
    elif provider_name == "GOOGLE":
        from google import genai
        client = genai.Client(api_key=entry["API_KEY"], **_google_options())
    elif provider_name == "ANTHROPIC":
        # Batch 234. Refused HERE, before a client exists, because the SDK
        # no longer says what is wrong: 2.x sends the key as `Bearer <key>`,
        # httpx2 refuses `Bearer ` as an illegal header before any request,
        # and the SDK wraps that in APIConnectionError -- which
        # provider_errors retries as a network blip. 0.116.0 refused the
        # empty key itself, so no configuration that worked stops working.
        # Nothing is cached, so adding the key takes effect on the next call.
        if not entry.get("API_KEY"):
            raise ValueError(credentials.empty_key_refusal(provider_name))
        from anthropic import Anthropic
        client = Anthropic(api_key=entry["API_KEY"],
                           **_no_retries(),
                           **_metered("anthropic"))
        # Add further proprietary API formats here
    else:
        raise ValueError(f"Provider {provider_name} is not currently supported")

    _client_cache[provider_name] = client
    return client


def _chatgpt_client():
    """The openai SDK, set up for the ChatGPT plan (ROADMAP_v3 §83, CG21).

    `api_key` is a FUNCTION, `chatgpt_auth.access_token`: the SDK calls it
    before every request (measured 25 of 25 in slice 2a), so the hourly
    refresh needs no other plumbing and a cached client never holds a
    stale token. `max_retries=0`, so CG10 decides every retry and the SDK
    decides none: its own would resend a usage-limit 429.

    The address is `chatgpt_auth.RESOURCE` and never the entry's `API_URL`.
    The token is minted for that resource alone, and a hand-edited entry
    must not be able to send it anywhere else.

    Refused on a hosted deployment (CG1), as the sign-in already is, so a
    `providers.json` carried onto one cannot reach the plan either.
    """
    from security import hosted

    if hosted.is_hosted():
        raise ValueError(
            "The ChatGPT plan answers on a local install only (ROADMAP_v3 "
            "§83, CG1): OpenAI offers it to open-source apps running on your "
            "own machine.")
    from openai import OpenAI

    from core import chatgpt_auth

    return OpenAI(base_url=chatgpt_auth.RESOURCE,
                  api_key=chatgpt_auth.access_token,
                  **_no_retries(), **_metered("openai"))


def _metered(sdk: str, timeout_ms=None) -> dict:
    """The extra constructor arguments that put the provider meter on a
    client (ROADMAP_v3 §53, IO4) -- `{}` while that meter is off.

    EMPTY BY DEFAULT, AND THAT IS THE POINT: with no provider ceiling every
    SDK builds the client it always built, so nobody who has not set a
    limit runs a different HTTP stack because this exists.

    THE SDK'S OWN DEFAULT CLIENT, WITH HOOKS, where the SDK offers one.
    `DefaultHttpxClient` carries anthropic's and openai's timeouts,
    connection limits and redirect setting; a bare `httpx2.Client` would
    have brought httpx2's five-second timeout to a model call. google-genai
    has no such class: its own client is an httpx one that follows
    redirects and takes its timeout per request, so an httpx2 client set
    to follow redirects is the same behaviour (measured: plain, streamed
    and embedding calls all pass through it).

    The client is built once per provider -- `_client_cache` -- and the
    ceiling is read when a request is made, so the hooks stay right for
    the life of the client.

    `timeout_ms` is google-genai's (§102): its `HttpOptions` is built here
    when the meter is on, and is the one object that can carry both.
    """
    from tools.builtin import _net_common

    if not _net_common.PROVIDER.enabled():
        return {}
    hooks = _net_common.provider_event_hooks()
    if sdk == "google":
        import httpx2
        from google.genai import types

        return {"http_options": types.HttpOptions(httpx_client=httpx2.Client(
            follow_redirects=True, event_hooks=hooks), timeout=timeout_ms)}
    if sdk == "anthropic":
        from anthropic import DefaultHttpxClient
    else:
        from openai import DefaultHttpxClient
    return {"http_client": DefaultHttpxClient(event_hooks=hooks)}


def forget_client(provider_name: str) -> None:
    """Drop the cached client for `provider_name`, so the next call builds a
    new one from what `providers.json` (or the session) says NOW.

    `/connect` is the caller (ROADMAP_v3 §79, HD5): the cache above is keyed
    by provider name for the life of the process, so a key added or replaced
    mid-session was otherwise ignored until a restart, with every call still
    going out under the old one.
    """
    _client_cache.pop(provider_name, None)


def entry_accepts_images(entry) -> bool:
    """Whether one provider entry opts into image delivery (ROADMAP_v3 §81, IM4).

    The test is `is True`, never truthiness: `bool("false")` is True, and a
    quoted flag is a hand edit away (A29). Shared by `accepts_images()` and
    `core/doctor.py` so reporting and runtime never disagree.
    """
    return isinstance(entry, dict) and entry.get("accepts_images") is True


def accepts_images(provider_name: str) -> bool:
    """ROADMAP_v3 §81 (IM4). Whether an image in a tool result is DELIVERED
    to this provider, as opposed to replaced by a note saying it was not.

    Opt-in per provider through `accepts_images` in providers.json, on
    `echoes_reasoning`'s terms: whether a provider takes an image depends on
    the endpoint and often the model, cannot be discovered, and must not be
    guessed, so it lives beside the endpoint and defaults to the
    conservative answer. The test is `is True`, never truthiness:
    `bool("false")` is True, and a quoted flag is a hand edit away (A29).

    GOOGLE is honoured like the others since batch 173 (IM9). Until then it
    was never delivered to and a flag on it was warned about: the old pin's
    FunctionResponse had no field an image could go in, and the wire that
    does work -- a harness turn after the batch -- had not been measured.
    """
    return entry_accepts_images(load_provider_data().get(provider_name, {}))


def reasoning_not_echoed(provider_name: str) -> bool:
    """ROADMAP_v3 §95 (RO7). Whether this is an OpenAI-compatible provider
    whose reasoning does NOT go back to it on the next request.

    The question a reasoning-only reply raises: on that wire `echoes_reasoning`
    is opt-in (§44 WS4), and measured on one provider, a model that never saw
    its earlier reasoning wrote its tool call inside its reasoning on 8 of 23
    replays of a tool-loop step, against 0 of 23 with the reasoning sent back.
    Read with the same truthiness `call_model_stream` gives both flags, so
    this answers what the request will actually do, not what the file
    should have said. Every other provider sends its own reasoning back by
    its own route, and answers False.
    """
    entry = load_provider_data().get(provider_name, {})
    return (isinstance(entry, dict)
            and bool(entry.get("is_v1_compatible", False))
            and not entry.get("echoes_reasoning", False))


# ---------------------------------------------------------------------------
# ---- A turn sent without its reasoning (ROADMAP_v3 §152) -------------------
# ---------------------------------------------------------------------------

#: What stands in for the reasoning of a turn that has none this model may be
#: sent (RP2): another model's turn (§44's pair), or its own that came with
#: none. One space, which says nothing a model could take for its own thought.
#: Not the empty string, which a server that tests the field for truth reads
#: as the field missing. Measured accepted on one such provider.
_NO_REASONING = " "

#: (provider, model) pairs that refused a request for a turn sent without its
#: reasoning and took it with those turns filled in, for the life of the
#: process (RP4). The effort cache's rule: written only when the resend was
#: ACCEPTED.
_wants_every_reasoning: set = set()

# ---------------------------------------------------------------------------
# ---- Reasoning written before the conversation was edited ------------------
# ---------------------------------------------------------------------------

#: The beta that lets a request say what happens to a thinking block that no
#: longer matches the conversation it was written in.
_BLOCK_BINDING_BETA = "thinking-binding-controls-2026-08-01"

#: (provider, model) pairs that refused a request for reasoning written
#: before the conversation changed, and took it with that reasoning left out,
#: for the life of the process. Written only when the resend was ACCEPTED.
_leaves_out_unmatched: set = set()


# ============================================================================
# ---- Normalized response shape ---------------------------------------------
# ============================================================================

@dataclass
class ToolCallRequest:
    id: str
    name: str
    input: dict
    # §33 W2 (#37). Set when the provider's `arguments` string could not
    # be read as a JSON object -- most often because the response was cut
    # off mid-arguments by the token limit. TRANSPORT ONLY: it describes
    # one wire read, not the thread, so `add_assistant_message` persists
    # {id, name, input} exactly as before and this never reaches storage.
    #
    # The call is still constructed rather than dropped. The model made a
    # call and is owed an answer about it; a silently missing tool_result
    # is M4's pairing defect, and `input={}` with no error would run the
    # tool with arguments nobody sent.
    parse_error: Optional[str] = None


#: ROADMAP_v3 §104 (OC1). The one spelling of "the output ceiling ended this
#: reply" on a ModelResponse: the OpenAI-compatible wire's own, which
#: `_tool_arguments` was already reading (§33 W4).
OUTPUT_CEILING = "length"
#: ROADMAP_v4 §179 (SF1). The one spelling of "the provider stopped this
#: reply for its content", whichever of the providers' words it said so in.
#: `ModelResponse.finish_reason`'s other value.
CONTENT_STOP = "refused"


def output_ceiling(sent: Optional[int] = None) -> str:
    """The ceiling a cut reply reached, as every message about one names it
    (ROADMAP_v3 §104, OC1 and OC7): the figure that was sent and the key
    that sets it. Read when the message is written, so it is the figure the
    call was made with.

    *sent* is the response's `ceiling` (§127, OC8) where the caller has
    one. Below `max_tokens` it is a figure the model asked for in place of
    the key's, and the message says so: raising the key would not move it.
    """
    if sent and sent < config.MAX_TOKENS:
        return (f"the {sent:,}-token output ceiling this model took in "
                f"place of max_tokens ({config.MAX_TOKENS:,}) in config.yaml")
    return (f"the {config.MAX_TOKENS:,}-token output ceiling "
            f"(max_tokens in config.yaml)")


# ---------------------------------------------------------------------------
# ---- An output ceiling the model refused (ROADMAP_v3 §127, OC8) ------------
# ---------------------------------------------------------------------------

#: (provider, model) -> the ceiling that model refused `max_tokens` for and
#: took in its place, for the life of the process. The effort cache's rule:
#: written only when the lower resend was ACCEPTED, and only for a ceiling
#: that is the model's (a stated cap), never one fitted to one prompt.
_output_ceilings: dict = {}


def ceiling_for(provider_name: str, model: str) -> int:
    """The output ceiling a call to *model* is sent: `max_tokens`, or the
    lower one this model took in its place this session (§127, OC8)."""
    learned = _output_ceilings.get((provider_name, model))
    return min(config.MAX_TOKENS, learned) if learned else config.MAX_TOKENS


def _leaving_out_unmatched(kwargs: dict) -> dict:
    """An Anthropic request that has the API leave out the thinking blocks
    which no longer match their conversation, in place of refusing it.

    `block_binding` goes on adaptive thinking only. That is what every model
    that makes the check runs when `thinking` is left out, so naming it
    changes nothing else about a request that set no effort.
    """
    return {
        **kwargs,
        "thinking": {
            **(kwargs.get("thinking") or {"type": "adaptive"}),
            "block_binding": {"prefix_mismatch_behavior": "drop_block"}},
        "extra_headers": {"anthropic-beta": _BLOCK_BINDING_BETA},
    }


def _open_leaving_out(open_request, kwargs: dict, provider_name: str,
                      model: str):
    """Make an Anthropic request; if the model refuses it because the
    conversation was edited under its reasoning, make it once more with the
    reasoning that no longer matches left out.

    WHY THERE IS SUCH REASONING. A turn's system prompt holds the goal, the
    notes, the skills and the memories as they stand, so it can differ from
    the one an earlier turn was written under, and a fold replaces the
    messages in front of the ones it keeps. Anthropic's newest models refuse
    the request for it, and a retry of the same request fails the same way,
    so the thread was stuck.

    The fifth resend this file makes, and `_resend_without_effort`'s kind: a
    different request, never the same one again. AFTER A REFUSAL AND NOT
    BEFORE ONE, so a model that makes no such check, or a gateway that does
    not know the beta, is never sent a field it might refuse. Only the API
    can tell which blocks match, so it is asked to leave them out rather than
    guessing here, which keeps the reasoning of the turn being worked on.

    Believed only if the resend is accepted, and then remembered. One refused
    too raises the FIRST refusal, unless it failed the way a retry is for.
    """
    if (provider_name, model) in _leaves_out_unmatched:
        _research_adjustment(provider_name, model, "thinking_blocks", "all",
                             "matching", "remembered_unmatched_left_out")
        return open_request(_leaving_out_unmatched(kwargs))
    try:
        return open_request(kwargs)
    except Exception as refusal:
        if not provider_errors.refuses_edited_history(refusal):
            raise
        try:
            opened = open_request(_leaving_out_unmatched(kwargs))
        except Exception as failure:
            if provider_errors.is_transient(failure):
                raise failure from refusal
            raise refusal from None
        _leaves_out_unmatched.add((provider_name, model))
        _research_adjustment(provider_name, model, "thinking_blocks", "all",
                             "matching", "provider_accepted_unmatched_left_out")
        logger.warning(
            "%s/%s refused a request because this conversation changed after "
            "some of its reasoning was written: the system prompt was "
            "updated, or older messages were summarized. Sent again without "
            "the reasoning that no longer matches, which it accepted, so this "
            "model is sent that from now on this session. The messages "
            "themselves are all sent.", provider_name, model)
        return opened


def _research_adjustment(provider, model, setting, requested, applied, reason) -> None:
    from core.reasoning.run_settings import record_adjustment

    record_adjustment(provider, model, setting, requested, applied, reason)


def _record_remembered_ceiling(provider_name: str, model: str, ceiling: int) -> None:
    if ceiling < config.MAX_TOKENS:
        _research_adjustment(provider_name, model, "max_tokens",
                             config.MAX_TOKENS, ceiling, "remembered_provider_ceiling")


def _open_lowering(open_request, provider_name: str, model: str,
                   ceiling: int):
    """Make the request with *ceiling*; if the model refuses the CEILING,
    make it once more with what fits, and return `(opened, ceiling sent)`
    (ROADMAP_v3 §127, OC8, the owner's choice).

    The third resend this file makes, and `_resend_without_effort`'s kind:
    the request was wrong for this model, and the second attempt is a
    different request, never the same one again. `provider_errors.
    lower_ceiling` reads the refusal widely; what makes that safe is here.
    A resend refused too means the ceiling was not the cause, so the FIRST
    refusal is raised. A resend that fails the way a retry is for raises
    ITS error, chained from the refusal, and the loop retries the call
    (§118, ER1's rule). Only an accepted resend records anything, and only
    a ceiling that is the model's own.

    Why at all: `max_tokens` went from 16,000 to 32,000 in batch 302, and
    the owner's rule is that no change may make a provider refuse a call it
    took before. A model capped at 16,384 output tokens, or a server that
    requires the prompt and the ceiling to fit its window, refuses 32,000
    where it took 16,000.
    """
    try:
        opened = open_request(ceiling)
    except Exception as refusal:
        lower = provider_errors.lower_ceiling(refusal, ceiling)
        if lower is None:
            raise
        value, the_models = lower
        try:
            opened = open_request(value)
        except Exception as failure:
            if provider_errors.is_transient(failure):
                raise failure from refusal
            raise refusal from None
        if the_models:
            _output_ceilings[(provider_name, model)] = value
        _research_adjustment(provider_name, model, "max_tokens", ceiling, value,
                             "provider_accepted_lower_ceiling")
        logger.warning(
            "%s/%s refused the %s-token output ceiling (%s). Sent again with "
            "%s, which it accepted%s. To make that permanent, lower max_tokens "
            "in config.yaml.",
            provider_name, model, f"{ceiling:,}",
            provider_errors.describe(refusal), f"{value:,}",
            ", so this model is sent that from now on this session"
            if the_models else "; the next call is sent max_tokens again",
        )
        return opened, value
    else:
        _record_remembered_ceiling(provider_name, model, ceiling)
        return opened, ceiling


_NOTHING = object()


class _Primed:
    """An SDK stream whose first item has already been drawn, so a lazy
    SDK's request has been made and refused, if it was going to be, before
    anything was yielded (§127, OC8). google-genai sends nothing until its
    generator is iterated, which put a refusal of the ceiling inside the
    loop that reads the reply, where nothing can be sent again. `close` is
    the source's, for §118 (SC1)."""

    def __init__(self, source):
        self._origin = source
        self._source = iter(source)
        self._first = next(self._source, _NOTHING)

    def __iter__(self):
        if self._first is not _NOTHING:
            first, self._first = self._first, _NOTHING
            yield first
        yield from self._source

    def close(self):
        # The object the SDK handed over, which is what holds the response;
        # its iterator only where it has no `close` of its own.
        close = (getattr(self._origin, "close", None)
                 or getattr(self._source, "close", None))
        if callable(close):
            close()


def _cut_arguments(tool_name: str) -> str:
    """§33 W4's refusal of a call the response token limit cut off, in one
    copy. `_tool_arguments` gives it to an `arguments` string that does not
    parse, and since ROADMAP_v3 §104 (OC5) the Anthropic branch gives it to
    the call its reply was cut in."""
    return (f"The arguments for {tool_name} were cut off by the response "
            f"token limit, so the call could not be made. Reissue it with "
            f"shorter arguments.")


@dataclass
class ModelResponse:
    text: str
    tool_calls: list[ToolCallRequest] = field(default_factory=list)
    usage: dict = field(default_factory=lambda: {"input_tokens": 0, "output_tokens": 0})
    stop_reason: str = "complete"  # set by RunAgentLoop._run(), not here -- see core/loop.py
    thread_id: Optional[UUID] = None  # set by the entry points (stream_deep_research_mode,
                                      # continue_conversation) so callers can persist/retry
                                      # against the same thread. call_model() itself NEVER
                                      # sets this -- it has no thread concept.
    # §25: calls that proceeded on a PRE-FLIGHT grant rather than a live
    # approval. Set by _run() (like stop_reason), never by call_model().
    #
    # Authorization moved up-front, so accountability moves after: this is
    # the record of what a single launch-time yes actually authorised,
    # written into the run artifacts for a pipeline nobody was watching.
    # Empty for every run that granted nothing, which is every run today.
    granted_calls: list = field(default_factory=list)
    # ROADMAP_v2 §21: compaction notices raised during this run, each a
    # {"kind", "text"} dict. Set by _run() like stop_reason and
    # granted_calls, never by call_model().
    #
    # Carried here as well as yielded as a LoopEvent because
    # run_to_completion() discards non-final events: the TUI watches the
    # generator, but the CLI and the pipeline drain it, so a notice with
    # only the event route would be invisible in two shells out of three.
    notices: list = field(default_factory=list)
    # #4 (batch 27): the two per-turn figures the loop computes, set by
    # _run() like stop_reason -- never by call_model(), which has no turn
    # concept. UNPRICED APPROXIMATIONS, deliberately: raw provider counts,
    # no cache-read/write pricing and no currency anywhere. Precise spend
    # lives in the provider's dashboard; these exist for RELATIVE reasoning
    # ("is this turn ballooning the context?"), not billing truth.
    #
    # turn_billed_tokens: cumulative input+output over this user-turn so
    # far -- the spend meter's running total (the prompt is re-sent every
    # step, so this grows quadratically in a tool-using turn, which is
    # correct: that is what the provider bills).
    # turn_new_tokens: what THIS TURN added to the thread -- output plus
    # positive input deltas, the first call's inherited prompt excluded
    # and mid-turn compaction shrinks clamped away. This is the figure
    # anything reasoning about SIZE reads; the spend meter must never be
    # read that way again (TECHNICAL_DEBT item 9, closed batch 27).
    # turn_output_tokens: what the MODEL WROTE this turn -- output tokens
    # and nothing else, summed across every step. Batch 61, and it is a
    # THIRD instrument rather than a convenience: the two above are a
    # SPEND meter and a SIZE meter, and a generation RATE can be derived
    # from neither. turn_billed_tokens counts the prompt again on every
    # step; turn_new_tokens adds the positive input deltas, so a
    # tool-using turn's tool results land in it and it overstates what was
    # generated. Dividing either by a duration produces a number that
    # looks like tok/s and is not, which is exactly the misreading
    # TECHNICAL_DEBT item 9 was closed for.
    turn_billed_tokens: Optional[int] = None
    turn_new_tokens: Optional[int] = None
    turn_output_tokens: Optional[int] = None
    # ROADMAP_v3 §97 (UF4). The usage keys THIS call's provider did not
    # send, which `_stream_usage` coerced to 0 so the loop's arithmetic
    # stays integer (D21). `/usage` reads it so a coerced zero is never
    # shown as a count. A cache count needs no entry here: it is put in
    # `usage` only when reported, so its absence already says so.
    usage_unreported: tuple = ()
    # ROADMAP_v3 §104 (OC1). OUTPUT_CEILING when the provider said its
    # output ceiling (`max_tokens` in config.yaml) ended this reply, None
    # for any other ending. Unlike `stop_reason` this IS the provider's,
    # so call_model_stream sets it, in all four branches and from four
    # spellings: Anthropic's `max_tokens`, Google's `MAX_TOKENS`, the
    # OpenAI-compatible `length` and the Responses API's incomplete
    # `max_output_tokens`. One value rather than four, so no reader has to
    # know which provider it is reading. The loop turns it into the
    # `max_tokens` stop on a reply that asked for no tool.
    #
    # ROADMAP_v4 §179 (SF1). CONTENT_STOP when the provider said it stopped
    # the reply for its content after some of it had arrived, on the same
    # terms: every branch sets it. The loop ends the turn on it, and runs no
    # tool call the reply holds.
    finish_reason: Optional[str] = None
    # ROADMAP_v4 §179 (SF2). What the provider said about that stop, by
    # `_stopped_for`: its word for it, and its category and sentence where it
    # sent them. None on every reply that was not stopped for its content.
    refusal: Optional[dict] = None
    # ROADMAP_v4 §180 (FB6). Which model gave this reply, and in place of
    # which, when the run went on with the second model: `second_model.
    # record`'s shape. Set by the loop. None on every reply the run's own
    # model gave.
    second_model: Optional[dict] = None
    # ROADMAP_v3 §127 (OC8). The output ceiling this call was SENT, which is
    # `max_tokens` unless the model refused that and took a lower one, so
    # the message about a cut reply names the figure it reached. None from
    # a stand-in that set none, which reads as `max_tokens`.
    ceiling: Optional[int] = None
    # Batch 44 (§44). The turn's reasoning, as the PROVIDER'S OWN BLOCKS
    # rather than as the text §38 streams for display:
    #
    #   {"provider": ..., "model": ..., "blocks": [ ...native... ]}
    #
    # §38's O1 made thinking display-only -- never persisted, never back
    # on the wire -- and sidestepped "does a provider need its own
    # thinking returned next turn?" by never returning it. That answer
    # stopped being free once it was clear the model had never seen its
    # own reasoning at ALL: not across a restart, and not between two
    # turns of one live session, so a turn re-derives what it already
    # worked out. O1 is amended here.
    #
    # BLOCKS, NOT THE STREAMED TEXT, and that is the whole reason this is
    # a field rather than an accumulation in core/loop.py. An Anthropic
    # thinking block carries a `signature`; the model reuses its own state
    # through the block, not through the prose, so a re-serialised copy of
    # the deltas would be unsigned and rejected. The blocks are read off
    # get_final_message(), which already has them in hand.
    #
    # `provider` and `model` ride along because the replay rule is
    # per-model: blocks go back UNCHANGED to the model that produced them
    # and are dropped for anything else.
    thinking: Optional[dict] = None


def _tool_arguments(raw_args: str, tool_name: str,
                    finish_reason: Optional[str] = None) -> tuple:
    """(input, parse_error) for one provider `arguments` string.

    The ONLY place a wire string is parsed as JSON. Google and Anthropic
    hand back dicts, so this is the OpenAI-compatible branch's -- which is
    the branch a local model server takes, and truncated or malformed tool
    arguments are likeliest there -- and, since ROADMAP_v3 §83, CHATGPT's,
    whose Responses function calls carry `arguments` as a string too.

    §33 W1 (#37): a failure is RETURNED, not raised. `dispatch()` turning
    handler exceptions into {"error": ...} is the whole reason a raising
    TOOL cannot kill a run; nothing played that role for a raising
    TRANSLATION one layer up, so a response cut mid-arguments took a
    JSONDecodeError out of this generator, out of _run(), and into the
    pipeline's `except Exception` -- recording status='failed' on a
    finished ten-pass run.

    §33 W4: `finish_reason` is what separates "the provider emitted bad
    JSON" from "the answer was cut off", which is the likeliest cause by
    far and the only one the model can act on.
    """
    # W9: no arguments is not an error. `get_time` declares properties=[]
    # and `pin` has no required parameters, so this is a live path -- and
    # json.loads("") raises. Dropping this fallback was green on the whole
    # suite when audit unit 3 ran mutation P10.
    if not raw_args:
        return {}, None

    try:
        parsed = json.loads(raw_args)
    except json.JSONDecodeError as exc:
        if finish_reason == OUTPUT_CEILING:
            return {}, _cut_arguments(tool_name)
        return {}, (
            f"The arguments for {tool_name} were not valid JSON ({exc.msg}), "
            f"so the call could not be made. Reissue it with valid JSON "
            f"arguments."
        )

    # Valid JSON that is not an object -- "null", "[1,2]", "3". Rarer than
    # a truncation and caught in the same place because the consequence is
    # the same: dispatch() would be handed something that is not params.
    if not isinstance(parsed, dict):
        return {}, (
            f"The arguments for {tool_name} parsed as "
            f"{type(parsed).__name__}, not a JSON object, so the call could "
            f"not be made. Reissue it with a JSON object."
        )

    return parsed, None


@dataclass
class StreamToken:
    """One token-level event yielded by call_model_stream(). Exactly one
    field is populated per yield: text_delta for incremental text,
    thinking_delta for incremental REASONING text, or final_response for
    the terminal ModelResponse (with accumulated tool calls and usage).

    §38 O1: thinking is DISPLAY-ONLY. It never joins the accumulated
    `text`, is never persisted, and is never sent back on the wire -- so
    the ModelResponse each branch produces is byte-identical to what it
    produced before thinking was captured, and D20's persisted turn and
    M4's fold boundary keep exactly the bytes they have today.

    Which providers actually populate it (§38 O2): Anthropic, and every
    OpenAI-compatible provider that streams `reasoning_content` or
    `reasoning` (DeepSeek, Qwen, Z.AI, OpenRouter). It stays empty on
    OPENAI -- its Chat Completions endpoint returns no reasoning text at
    all -- and on GOOGLE, whose request deliberately does not ask for
    thought summaries. Absence is not a bug there; see O2.
    """
    text_delta: Optional[str] = None
    thinking_delta: Optional[str] = None
    final_response: Optional[ModelResponse] = None


# ============================================================================
# ---- Token usage, which every branch reports and no branch can trust -------
# ============================================================================

def _token_count(usage_obj, field: str) -> Optional[int]:
    """One token count off a provider's usage object, or None for "this
    provider did not report that number".

    `_record_window`'s rule applied to the other nullable figure these SDKs
    carry -- "present" is not "usable". A bool is an int in Python and is
    not a token count; a negative count is not one either.

    WHY THIS IS NOT A `getattr(obj, field, 0)` DEFAULT, which is the
    softened form D21's own note forbids: the attribute EXISTS on all three
    pinned SDKs and holds None, so the default never fires and the None
    travels into `core/loop.py`'s `usage_in + usage_out`. Measured per SDK
    (batch 147), because the three reasons are different and only one of
    them is visible in a type annotation. test_sdk_conformance.py holds each
    on the pin; the versions below are batch 234's:

      google-genai 2.32.0  every field of (as on 1.0.0 before it)
                           GenerateContentResponseUsageMetadata is
                           Optional[int] = None, and a bare instance is
                           TRUTHY -- so `if usage_meta:` passes and then
                           every read is None.
      anthropic 2.1.0      Usage.input_tokens and CompletionUsage.
      openai 3.36.0        prompt_tokens are annotated `int` and REQUIRED,
                           which says what the server promises rather than
                           what the object holds: both SDKs parse wire JSON
                           through pydantic's construct(), which skips
                           validation. `construct_type({"output_tokens":
                           7}, Usage)` yields input_tokens=None, and
                           anthropic's own stream accumulator guards
                           `input_tokens` with `is not None` against that
                           same `int` annotation -- while assigning
                           `output_tokens` unconditionally.

    So an `int` annotation is not a runtime guarantee anywhere here, which
    is why ONE reader serves all three branches rather than the Google one
    that the defect was found in.
    """
    if usage_obj is None:
        return None
    value = getattr(usage_obj, field, None)
    if isinstance(value, bool) or not isinstance(value, int):
        return None
    return value if value >= 0 else None


def _stream_usage(provider_name: str, counts: dict,
                  supports_stream_usage: bool) -> dict:
    """D21's usage-or-raise for all three streaming branches, and the one
    place that turns "not reported" into a number.

    RETURNS A TOTAL SHAPE: both values are ints, always. That is what makes
    a belt in `core/loop.py` unnecessary rather than merely unfashionable --
    the producer is where this belongs (AGENTS.md), and a consumer-side
    guard would leave the next consumer to write its own.

    D21 says a stream must not silently degrade token accounting, and the
    guard that enforced it compared `input == 0 and output == 0`. A
    PARTIAL report defeats that comparison without reporting anything
    usable: `None != 0`, and once coerced, an unreported output count is
    indistinguishable from a genuine zero. §64's A20 widens the rule to
    match what D21 says rather than what it happened to compare: under the
    flag, a count that is not a number raises, because the flag is the
    per-provider statement that this provider DOES report usage and a
    missing number is that promise broken.

    Two messages, deliberately. "Completed without usage data" is kept
    verbatim for the case it has always named -- nothing reported at all,
    or an explicit zero for both -- so the existing guards keep their
    meaning. The partial case gets its own line naming which count is
    missing, because that is the one a reader cannot diagnose from the
    other.

    With the flag FALSE the coercion is all that happens, and 0 is the
    right answer there: the flag's whole purpose is to let a provider that
    genuinely omits usage run anyway.

    RETURNS THE COERCED KEYS TOO (ROADMAP_v3 §97, UF4): `(usage,
    unreported)`, where `unreported` names each count this made a 0 of,
    for `ModelResponse.usage_unreported`. The 0 is right for the loop's
    sums and wrong for `/usage`, which shows only what the provider sent;
    one return keeps the two from being decided in two places. A cache
    count (`CACHE_COUNTS`) is carried through only when it was reported --
    nothing adds it, so it needs no zero.
    """
    reported_in = counts["input_tokens"]
    reported_out = counts["output_tokens"]
    if supports_stream_usage:
        if (reported_in is None and reported_out is None) or (
                reported_in == 0 and reported_out == 0):
            raise RuntimeError(
                f"Streaming call to {provider_name} completed without usage "
                f"data despite supports_stream_usage=True. The stream may "
                f"have been interrupted before the final usage chunk."
            )
        missing = [name for name, value in
                   (("input_tokens", reported_in),
                    ("output_tokens", reported_out)) if value is None]
        if missing:
            raise RuntimeError(
                f"Streaming call to {provider_name} reported "
                f"{' and '.join(missing)} as absent or not a number despite "
                f"supports_stream_usage=True, so this step's token "
                f"accounting would be short by it."
            )
    usage = {"input_tokens": reported_in or 0,
             "output_tokens": reported_out or 0}
    for key in CACHE_COUNTS:
        if counts.get(key) is not None:
            usage[key] = counts[key]
    unreported = tuple(name for name, value in
                       (("input_tokens", reported_in),
                        ("output_tokens", reported_out)) if value is None)
    return usage, unreported


#: The cache counts a usage dict may carry (ROADMAP_v3 §97, UF4/UF5), each
#: present only when the provider reported it. Spelled the same on every
#: branch, whatever the SDK calls it, so `core/usage_view.py` reads one key.
CACHE_COUNTS = ("cache_read_tokens", "cache_write_tokens")

#: The Google branch's usage fields, each read per chunk and kept per its
#: own last report (batch 147's rule), then combined at the end of the
#: stream (§97, UF2). `tests/test_sdk_conformance.py` asks the pinned SDK
#: for every one.
_GOOGLE_COUNTS = ("prompt_token_count", "candidates_token_count",
                  "thoughts_token_count", "cached_content_token_count")


def _sum_reported(*values) -> Optional[int]:
    """The sum of the counts that were reported, or None when none was.

    For a figure a provider splits across fields that are each nullable:
    Google's output, which is its candidates PLUS its thoughts (§97 UF2).
    Not `sum(v or 0 ...)`, which would turn "reported nothing" into a zero
    before D21 has looked at it -- batch 147's defect, one helper over.
    """
    reported = [value for value in values if value is not None]
    return sum(reported) if reported else None


def _whole_prompt(input_tokens, cache_read, cache_write) -> Optional[int]:
    """Input as the WHOLE prompt, on a branch that reports its cached part
    apart (ROADMAP_v3 §97, UF5, the owner's choice).

    The Anthropic SDK's `input_tokens` leaves out the tokens read from the
    cache and the tokens written to it; the OpenAI-compatible and Google
    counts include theirs. Adding them here, at the producer, is what makes
    `billed`, `ctx` and the compaction trigger mean one thing on every
    branch. None stays None: an input count the provider did not send is
    D21's to judge, and a cache count alone is not an input count.
    """
    if input_tokens is None:
        return None
    return input_tokens + (cache_read or 0) + (cache_write or 0)


# ============================================================================
# ---- A stream request that brought back no reply (ROADMAP_v3 §126) ---------
# ============================================================================
#
# Measured 2026-11-30 on the owner's install: a filter in front of an
# OpenAI-compatible provider dropped every streaming request whose body held
# an XML declaration and an external entity, and answered HTTP 200,
# `application/json`, `{"code":"-1","respCode":"Connection prematurely
# closed BEFORE response"}` -- before any model saw it. The openai SDK parses
# a `stream=True` body as server-sent events without looking at the content
# type, so the JSON yielded no chunk and raised nothing, and the branch below
# returned `ModelResponse(text="")`. D20 stored it, the turn ended `complete`
# with nothing on screen, and every later turn sent the content again. D21
# would have caught the empty stream only with `supports_stream_usage` on,
# which 12 of the 15 example entries ship off. Measured on the pins over a
# mock transport, the same answer gives the Responses API zero events,
# google-genai one chunk with no candidate, and anthropic a bare
# `AssertionError` out of `get_final_message`.

#: The media type every streamed answer is sent in (NR1).
EVENT_STREAM = "text/event-stream"

#: How much of a non-stream answer's body is kept for the error, and how many
#: characters of it are quoted (NR1). What was kept is redacted WHOLE and only
#: then cut, §52's order, so a credential the cut would split is not
#: half-kept; the message stays inside `provider_errors.describe`'s 500.
NO_REPLY_READ_LIMIT = 64 * 1024
NO_REPLY_EXCERPT = 300

#: The provider's own words for a reply it withheld for its content (NR3),
#: as each pinned SDK spells them; tests/test_sdk_conformance.py asks the
#: pins for every one. Google's are the finish reasons that name a content
#: rule: `LANGUAGE`, `OTHER` and the tool-call reasons do not.
_OPENAI_REFUSAL = "content_filter"
_ANTHROPIC_REFUSAL = "refusal"
_GOOGLE_REFUSALS = frozenset({
    "SAFETY", "RECITATION", "BLOCKLIST", "PROHIBITED_CONTENT", "SPII",
    "IMAGE_SAFETY", "IMAGE_PROHIBITED_CONTENT", "IMAGE_RECITATION"})
_GOOGLE_NO_BLOCK = "BLOCKED_REASON_UNSPECIFIED"

#: `NoReply.kind`, one per decision.
NO_REPLY_NOT_A_STREAM = "not_a_stream"
NO_REPLY_EMPTY_STREAM = "empty_stream"
NO_REPLY_REFUSED = "refused"

#: The owner's words, after the measured body was known: say what came back,
#: then what it means for the thread. Last in every message, because the
#: message on screen is whole and the stored copy is cut at 500 characters,
#: and what the provider said is worth more than what it may mean. Nothing
#: names a cause the harness cannot see: the body above says the gateway's
#: upstream closed the connection, which a refusal and a crash both look like.
_NOT_THE_MODEL = "Something in front of the model sent this, not the model."
_THREAD_AGAIN = ("If what this thread holds caused it, every later turn "
                 "sends it again and gets the same answer.")


class NoReply(RuntimeError):
    """A stream request that brought back no reply to read (ROADMAP_v3 §126).

    `kind` says which of three: an answer that said it was not an event
    stream and delivered nothing (NR1), an event stream that delivered
    nothing (NR2), or a reply the provider withheld and said so (NR3). The
    message is the person's to read: the status, the content type and what
    the body said, or the provider's own reason.

    NEVER RETRIED (NR4, the owner's choice), by construction rather than by
    a list: a RuntimeError with no `status_code` and no SDK class in its
    MRO, which `provider_errors.is_transient` reads as permanent. Measured,
    the content that drew the gateway's answer drew it on every try.
    """

    def __init__(self, message: str, *, kind: str,
                 http_status: Optional[int] = None,
                 content_type: Optional[str] = None,
                 reason: Optional[str] = None,
                 refusal: Optional[dict] = None):
        super().__init__(message)
        self.kind = kind
        self.http_status = http_status
        self.content_type = content_type
        self.reason = reason
        # ROADMAP_v4 §179 (SF2): `ModelResponse.refusal`'s shape, for a
        # reply that was withheld whole.
        self.refusal = refusal


def _media_type(headers) -> Optional[str]:
    """The content type's media type, lower-cased and without parameters,
    or None when there is no header to read: a stand-in stream with no
    response, or a server that sent none, is left to NR2 rather than refused
    for a header it never sent. google-genai hands its headers over as a
    plain dict, so the name is matched without regard to case."""
    value = None
    try:
        value = headers.get("content-type")
        if value is None and isinstance(headers, dict):
            value = next((v for k, v in headers.items()
                          if isinstance(k, str)
                          and k.lower() == "content-type"), None)
    except (AttributeError, TypeError):
        return None
    if not isinstance(value, str) or not value.strip():
        return None
    return value.split(";", 1)[0].strip().lower()


def _http_status(response) -> Optional[int]:
    status = getattr(response, "status_code", None)
    if isinstance(status, int) and not isinstance(status, bool):
        return status
    return None


def _answered_with(status: Optional[int], media: Optional[str]) -> str:
    """`HTTP 200 application/json`, leaving out what is not known."""
    words = [f"HTTP {status}" if status is not None else "",
             media or "no content type"]
    return " ".join(word for word in words if word)


def _body_excerpt(raw) -> str:
    """What a body said, for a message: decoded, redacted whole, then cut
    (§52's order), on one line. Empty for an empty or unreadable body."""
    if isinstance(raw, bytes):
        raw = raw.decode("utf-8", errors="replace")
    if not isinstance(raw, str):
        return ""
    text = " ".join(redact_diagnostic_text(raw).split())
    if len(text) > NO_REPLY_EXCERPT:
        text = text[:NO_REPLY_EXCERPT - 1].rstrip() + "…"
    return text


def _says_not_a_stream(response) -> bool:
    """Whether an answer's content type names something other than an event
    stream. False for no header, and for no response at all."""
    media = _media_type(getattr(response, "headers", None))
    return media is not None and media != EVENT_STREAM


def _keep_what_is_read(response) -> Optional[bytearray]:
    """NR1. For an answer whose content type says it is not an event stream,
    a copy of the first NO_REPLY_READ_LIMIT bytes the SDK reads of it, filled
    as the SDK reads; None for any other answer.

    A COPY, NOT A REFUSAL, and that is the owner's rule: the fix must refuse
    nothing that was not refused before. A server that streams real chunks
    under another content type worked before this section and works still,
    live, and only an answer that then delivered nothing is refused, quoting
    what it said. Refusing on the header alone -- the first shape this took
    -- would have stopped such a server, and buffering its body whole would
    have had no bound and lost the streaming.

    The DECODED bytes: the copy sits on `response.iter_bytes`, which both
    the openai and anthropic SDKs read the body through, lazily, at their
    first event. The measured body was gzipped, so a copy of the raw bytes
    would have quoted compressed noise. google-genai exposes headers only on
    a parsed chunk, so Google's rule is NR2's and reads no header."""
    if not _says_not_a_stream(response):
        return None
    read = getattr(response, "iter_bytes", None)
    if not callable(read):
        return None
    kept = bytearray()

    def iter_bytes(*args, **kwargs):
        for piece in read(*args, **kwargs):
            room = NO_REPLY_READ_LIMIT - len(kept)
            if room > 0:
                kept.extend(piece[:room])
            yield piece

    try:
        response.iter_bytes = iter_bytes
    except (AttributeError, TypeError):
        return None
    return kept


def _no_reply(provider_name: str, response, kept, unit: str) -> NoReply:
    """NR1 or NR2: what a stream that delivered nothing is called. With a
    copy of its body -- its content type said it was not an event stream --
    the error quotes it; without one, it is a stream that ended empty."""
    if kept is not None:
        return _not_a_stream(provider_name, _http_status(response),
                             _media_type(getattr(response, "headers", None)),
                             bytes(kept))
    return _nothing_streamed(provider_name, response, unit)


def _not_a_stream(provider_name: str, status, media, body) -> NoReply:
    """`body` None means nobody could read it -- google-genai parses the
    body into a chunk and keeps none of it, measured -- which is not the
    same thing to say as an empty one."""
    if body is None:
        said = "The SDK kept none of its body, so it cannot be quoted."
    else:
        excerpt = _body_excerpt(body)
        said = f"It said: {excerpt}" if excerpt else "Its body was empty."
    return NoReply(
        f"{provider_name} answered the stream request with "
        f"{_answered_with(status, media)}, not an event stream, so no reply "
        f"was read and it was not retried. {said} {_NOT_THE_MODEL} "
        f"{_THREAD_AGAIN}",
        kind=NO_REPLY_NOT_A_STREAM, http_status=status, content_type=media)


def _nothing_streamed(provider_name: str, response, unit: str) -> NoReply:
    """NR2. A stream that ended before its first `unit`. Its body cannot be
    quoted: the SDK read it as events, and found none, before this ran. Not
    `_NOT_THE_MODEL`: an event stream that closed empty may have come from
    the model's own server."""
    status = _http_status(response)
    media = _media_type(getattr(response, "headers", None))
    answered = _answered_with(status, media) if response is not None else ""
    return NoReply(
        f"{provider_name}'s stream{f' ({answered})' if answered else ''} "
        f"ended before its first {unit}, so no reply was read and it was "
        f"not retried. {_THREAD_AGAIN}",
        kind=NO_REPLY_EMPTY_STREAM, http_status=status, content_type=media)


def _stopped_for(reason, category=None, said=None) -> dict:
    """ROADMAP_v4 §179 (SF2). What a provider said about a reply it stopped
    for its content: its own word for it, the category it names and its
    sentence, each present only when it was sent.

    ONE SHAPE for a reply withheld whole and one cut part way, because it is
    stored with the turn and read back by replay. Both free fields are the
    provider's text, so they go through `_body_excerpt`: redacted, one line,
    bounded. And without terminal controls, because a log line prints them
    where no shell's own filter reaches."""
    record = {"reason": _body_excerpt(str(getattr(reason, "value", reason)))}
    for key, value in (("category", category), ("said", said)):
        excerpt = _body_excerpt(for_display(value) if isinstance(value, str)
                                else value)
        if excerpt:
            record[key] = excerpt
    return record


def _withheld(provider_name: str, field_name: str, refusal: dict) -> NoReply:
    """NR3. A reply the provider withheld and said so, with no text and no
    tool call. `refusal` is `_stopped_for`'s: ROADMAP_v4 §179 (SF2) added
    the category to the message."""
    category = refusal.get("category")
    named = f", category {category}" if category else ""
    told = f" It said: {refusal['said']}" if refusal.get("said") else ""
    return NoReply(
        f"{provider_name} withheld the reply ({field_name} "
        f"{refusal['reason']}{named}): no "
        f"text and no tool call came back, so it was not retried.{told} "
        f"{_THREAD_AGAIN}",
        kind=NO_REPLY_REFUSED, reason=refusal["reason"], refusal=refusal)


def _content_refusal(exc: BaseException) -> Optional[dict]:
    """ROADMAP_v4 §179 (SF5). `_stopped_for` an exception whose error object
    says the provider declined the content, or None. Which codes say so is
    `core/provider_errors.py`'s to know."""
    declined = provider_errors.content_refusal(getattr(exc, "body", None))
    return _stopped_for(*declined) if declined else None


def _google_refused(reason) -> bool:
    """NR3: whether a Google candidate's finish reason names a content rule.
    The enum's value, for `_google_cut`'s reason."""
    return getattr(reason, "value", reason) in _GOOGLE_REFUSALS


def _google_block(feedback):
    """NR3: the reason a Google prompt was blocked, or None when it was not."""
    reason = getattr(feedback, "block_reason", None)
    if reason is None or getattr(reason, "value", reason) == _GOOGLE_NO_BLOCK:
        return None
    return reason


# ============================================================================
# ---- Tool schema translation ------------------------------------------------
# ============================================================================

#: ROADMAP_v3 §82 (GS4). The `Schema` fields the Gemini API is known to take:
#: the 22 google-genai 1.0.0 had, which batch 132 and §9 verified on the
#: wire. The SDK serves Vertex AI as well, and 2.29.0 added three fields for
#: it -- `additional_properties`, which the Gemini API refused when measured
#: in batch 172 (400, `Unknown name "additional_properties"`), `defs` and
#: `ref`. One refused key fails every GOOGLE call, because the declarations
#: travel together, so a new SDK field waits to be measured.
_GOOGLE_SCHEMA_VERIFIED = frozenset({
    "any_of", "default", "description", "enum", "example", "format",
    "items", "max_items", "max_length", "max_properties", "maximum",
    "min_items", "min_length", "min_properties", "minimum",
    "nullable", "pattern", "properties", "property_ordering",
    "required", "title", "type",
})


def _google_schema_keys(genai_types) -> set:
    """Every key the pinned `types.Schema` will accept AND the Gemini API is
    known to take, read off the SDK.

    Field names plus their camelCase aliases, because `Schema` sets
    `populate_by_name` and JSON Schema spells things `anyOf`/`maxItems`
    while the model declares `any_of`/`max_items`. Read off the SDK so that
    a field the installed version lacks is never sent -- and read at CALL
    time, not import time, because the root `conftest.py` puts a fake
    `google.genai` in `sys.modules` before collection and an import-time
    constant would bind the fake's fields for the whole test session.

    It used to take EVERY field, on the reasoning that a version which adds
    one should carry it with no change here. The 2.29.0 pin disproved that
    (§82): a field on the type is not a field the Gemini API accepts. So the
    SDK's set is narrowed to `_GOOGLE_SCHEMA_VERIFIED`.
    """
    keys = set()
    # NOT `field`: this module imports dataclasses.field at the top, and
    # shadowing it here is what ruff F402 flagged in batch 141 -- found only
    # then, because the lint job is not on main and so has never run.
    for name, model_field in genai_types.Schema.model_fields.items():
        if name not in _GOOGLE_SCHEMA_VERIFIED:
            continue
        keys.add(name)
        alias = getattr(model_field, "alias", None)
        if alias:
            keys.add(alias)
    return keys


def _reduce_for_google(node, accepted: set):
    """JSON Schema -> what the pinned `types.Schema` can actually carry.

    `Schema.model_config` is `extra="forbid"`, so a key it has no field for
    is a `ValidationError` rather than something ignored. The translation
    used to hand `input_schema` over untouched, and because it is one list
    comprehension over every schema, ONE refusal took the whole advertised
    set with it: no model call on GOOGLE could be built at all. This
    repository's own `probability_stats` was the entry that did it --
    pydantic renders its `Optional[dict[str, float]]` as
    `{"anyOf": [{"additionalProperties": {...}, "type": "object"},
    {"type": "null"}]}`, and `additionalProperties` is not a field.

    THE REDUCTION IS HERE AND NOT IN THE TOOL, because the schemas are
    generated by `model_json_schema()`: fixing the one tool leaves the next
    `Optional[dict]` to find this again, which is the shape D24 settled for
    permissions. Two rules:

      * drop any key `Schema` has no field or alias for;
      * flatten `anyOf: [X, {"type": "null"}]` to X plus `nullable`, which
        is how this SDK spells an optional value. Dropping the null member
        is not cosmetic -- the pinned SDK coerces `{"type": "null"}` with a
        `UserWarning: null is not a valid Type` and carries on, so without
        the flattening a nullable field reaches the wire describing a type
        that does not exist.

    `docs/ARCHITECTURE.md` 4.7 said the raw dict "auto-converts to
    `types.Schema`". It does not; it validates, and refuses.

    Since batch 172 (§82) the pin's `Schema` HAS `additional_properties`
    (2.29.0 then, 2.32.0 since batch 234, the same 25 fields) -- and the
    Gemini API refuses it, so it is still dropped: `accepted` is the
    verified set, not the SDK's.
    """
    if isinstance(node, list):
        return [_reduce_for_google(item, accepted) for item in node]
    if not isinstance(node, dict):
        return node

    members = node.get("anyOf")
    if isinstance(members, list):
        live = [m for m in members
                if not (isinstance(m, dict) and m.get("type") == "null")]
        nullable = len(live) != len(members)
        siblings = {k: v for k, v in node.items() if k != "anyOf"}
        if len(live) == 1:
            # The Optional[X] case: X itself, carrying anything that sat
            # beside the union (a description, a default) and the flag.
            merged = dict(_reduce_for_google(live[0], accepted))
            merged.update(_reduce_for_google(siblings, accepted))
            if nullable:
                merged["nullable"] = True
            return merged
        out = _reduce_for_google(siblings, accepted)
        out["anyOf"] = [_reduce_for_google(m, accepted) for m in live]
        if nullable:
            out["nullable"] = True
        return out

    type_list = node.get("type")
    if isinstance(type_list, list):
        live_types = [t for t in type_list if isinstance(t, str) and t != "null"]
        nullable = "null" in type_list
        if len(live_types) > 1 and ("anyOf" in accepted or "any_of" in accepted):
            type_keys = {
                "array": ("items", "minItems", "maxItems"),
                "object": ("properties", "required"),
                "string": ("minLength", "maxLength", "pattern"),
            }
            routed = {k for ks in type_keys.values() for k in ks}
            siblings = {k: v for k, v in node.items() if k != "type" and k not in routed}
            out = _reduce_for_google(siblings, accepted)
            branches = []
            for t in live_types:
                branch = {"type": t}
                for k in type_keys.get(t, ()):
                    if k in node:
                        branch[k] = node[k]
                branches.append(_reduce_for_google(branch, accepted))
            out["anyOf"] = branches
        else:
            siblings = {k: v for k, v in node.items() if k != "type"}
            out = _reduce_for_google(siblings, accepted)
            if len(live_types) == 1 and "type" in accepted:
                out["type"] = live_types[0]
        if nullable and "nullable" in accepted:
            out["nullable"] = True
        return out

    out = {}
    for key, value in node.items():
        if key not in accepted:
            continue
        if key == "properties" and isinstance(value, dict):
            out[key] = {name: _reduce_for_google(sub, accepted)
                        for name, sub in value.items()}
        elif key == "items":
            out[key] = _reduce_for_google(value, accepted)
        else:
            out[key] = value
    return out


def _tools_for_provider(provider_name: str, tool_schemas: list[dict]):
    """
    tool_schemas arrive in Anthropic's native shape (name/description/
    input_schema), since that's what every tool's TOOL_SCHEMA already
    produces. Translate into whatever shape the target provider expects.
    """
    if not tool_schemas:
        return None

    if provider_name == "ANTHROPIC":
        return tool_schemas

    if provider_name == "GOOGLE":
        from google.genai import types as genai_types
        accepted = _google_schema_keys(genai_types)
        return [genai_types.Tool(
            function_declarations=[
                genai_types.FunctionDeclaration(
                    name=s["name"],
                    description=s["description"],
                    parameters=_reduce_for_google(s["input_schema"], accepted),
                )
                for s in tool_schemas
            ]
        )]

    if provider_name == "CHATGPT":
        # ROADMAP_v3 §83. The Responses API's FLAT function shape, and no
        # `strict`. Slice 2a measured it: the registry's fifteen schemas,
        # none of which meets strict mode's rules, completed a call without
        # the key -- and cost fewer input tokens than with `strict: false`.
        # Never a hosted tool (CG3): only what the harness itself runs.
        return [
            {
                "type": "function",
                "name": s["name"],
                "description": s["description"],
                "parameters": s["input_schema"],
            }
            for s in tool_schemas
        ]

    # OpenAI-compatible providers
    return [
        {
            "type": "function",
            "function": {
                "name": s["name"],
                "description": s["description"],
                "parameters": s["input_schema"],
            },
        }
        for s in tool_schemas
    ]


# ============================================================================
# ---- Message history translation -------------------------------------------
# ============================================================================
# core/memory.py stores history in a provider-neutral shape (see that
# file's docstring). This is the counterpart to _tools_for_provider above,
# applied to conversation history instead of tool schemas -- the ONLY
# place either provider's specific message wire format should exist.

def _is_tool_result_message(msg: dict) -> bool:
    return isinstance(msg.get("content"), list) and all(
        isinstance(b, dict) and b.get("type") == "tool_result" for b in msg["content"]
    )


def _is_empty_assistant_turn(msg: dict) -> bool:
    """An assistant turn carrying neither text nor tool calls (#13, #36).

    Produced when the model returns nothing at all -- a safety filter, a
    truncation, an empty pass response. `core/loop.py` persists it because
    D20 requires the assistant turn to be written before any stop-condition
    branching, so it reaches translation on every resume of that thread.

    It is meaningless on every provider, and each branch used to mangle it
    differently from the same neutral input:

        OPENAI:    {"role": "assistant", "content": null}   <- #13
        ANTHROPIC: {"role": "assistant", "content": []}     <- #36
        GOOGLE:    skipped entirely                         <- guarded

    Only Google was guarded, and only because Google was the provider being
    debugged when it surfaced. Dropping it above the branch split is
    AGENTS.md's *fix at the producer, not the consumer*: all three branches
    become correct at once, and so does the next one.

    Requiring BOTH halves to be empty is load-bearing. An empty text WITH
    tool calls is legitimate on the OpenAI schema -- a tool-call-only turn
    -- and `test_messages_openai_assistant_with_null_text` covers it, so a
    guard keyed on text alone breaks a valid case.
    """
    return (msg.get("role") == "assistant"
            and not msg.get("text")
            and not msg.get("tool_calls"))


def _echoed_blocks(provider_name: str, model: Optional[str],
                   msg: dict) -> list:
    """This turn's stored thinking blocks, if they may go back (§44).

    THE GATE IS THE PAIR, and it is the whole safety argument. A stored
    record names the provider and model that produced it; blocks go back
    UNCHANGED to that model and to nothing else. An Anthropic block carries
    a signature the model verifies against its own state, so handing it to
    a different model is at best ignored and at worst a 400 -- and after a
    /model switch the thread is full of blocks the new model never wrote.
    Dropping them does what the harness did before this batch, which one kind
    of provider refuses: such a turn then carries a blank, never another
    model's words (ROADMAP_v3 §152).

    Empty for every message written before §44, which is what keeps the
    translation byte-identical for every existing thread.
    """
    record = msg.get("thinking")
    if not isinstance(record, dict) or not model:
        return []
    if record.get("provider") != provider_name or record.get("model") != model:
        return []
    return [b for b in record.get("blocks") or [] if isinstance(b, dict)]


def _chatgpt_reasoning(model: Optional[str], msg: dict) -> list:
    """The reasoning items a CHATGPT turn goes back with (ROADMAP_v3 §83,
    CG18, CG23): exactly as the SDK parsed them, `None` fields left out,
    and only to the model that wrote them -- §44's pair, through
    `_echoed_blocks`.

    EVERY turn this model wrote, the ones that ended in calls included
    (CG23, the owner's choice). Slice 2a measured the item accepted under
    `store: false`, with its id and without, before a user message; inside a
    tool loop it was never sent, because the model did not reason before a
    trivial call. The item type is the same and so is the list it sits in,
    and the tool loop is where a reasoning model most needs what it already
    worked out. A refusal would fail that step with a 400 naming the input,
    which is the owner's live check to see."""
    return [b for b in _echoed_blocks("CHATGPT", model, msg)
            if b.get("type") == "reasoning"]


#: ROADMAP_v3 §82 (GS3). Google's stand-in for a thought signature, for a
#: function call the target model did not write. Gemini 3 refuses a request
#: whose current turn holds an unsigned call, and a thread that switched
#: provider or model mid-turn has exactly that. Measured accepted on
#: gemini-3.1-flash-lite (batch 172); a real signature is always preferred.
_GOOGLE_FOREIGN_SIGNATURE = b"skip_thought_signature_validator"


def _google_cut(reason) -> bool:
    """Whether a Google candidate's `finish_reason` is the output ceiling
    (ROADMAP_v3 §104, OC1). The pinned SDK hands back its FinishReason enum,
    a str whose value is the wire's spelling, so the bare string the stream
    tests build reads the same as the real one."""
    return getattr(reason, "value", reason) == "MAX_TOKENS"


def _google_signature_block(call_id: str, signature: Optional[bytes]) -> dict:
    """One function call's thought signature, as §44's record holds it
    (§82, GS2). One block per call, INCLUDING a call that carried none --
    Gemini 3 signs only the first of a parallel batch, and a model that
    does not think signs nothing -- so "this model wrote the turn and
    attached nothing" stays distinguishable from "nothing is known". Base64
    in the record, because the record is JSON; and no `text` or `thinking`
    key, so replay renders nothing for it."""
    return {"type": "thought_signature", "call_id": call_id,
            "signature": (base64.b64encode(signature).decode("ascii")
                          if signature else None)}


def _google_signatures(model: Optional[str], msg: dict) -> Optional[dict]:
    """{call_id: signature bytes or None} for a turn THIS model wrote, or
    None when it wrote nothing here (§82, GS2/GS3).

    The gate is §44's pair, read through `_echoed_blocks`: a signature goes
    back unchanged to the model that produced it and to nothing else. A
    stored value that will not decode costs that call its signature and
    gets the placeholder instead, `_decode_thinking`'s rule: an unreadable
    entry costs the entry, never the request."""
    blocks = [b for b in _echoed_blocks("GOOGLE", model, msg)
              if b.get("type") == "thought_signature"]
    if not blocks:
        return None
    signatures: dict = {}
    for block in blocks:
        value = block.get("signature")
        if value is None:
            signatures[block.get("call_id")] = None
            continue
        try:
            signatures[block.get("call_id")] = base64.b64decode(
                value, validate=True)
        except (binascii.Error, TypeError, ValueError):
            signatures[block.get("call_id")] = _GOOGLE_FOREIGN_SIGNATURE
    return signatures


#: ROADMAP_v3 §81 (IM10). The image types GOOGLE is sent: Gemini's documented
#: list (PNG, JPEG, WEBP, HEIC, HEIF) met with what `view_image` attaches.
#: GIF is left out, the owner's choice. Two Gemini 3 models read one correctly
#: when measured, but it is not documented, and an image the endpoint refused
#: would stay in the thread and fail every request after it.
_GOOGLE_IMAGE_TYPES = frozenset({"image/png", "image/jpeg", "image/webp"})

#: What a tool message says on the two wires that deliver images after the
#: batch, so the model meets the images knowing whose they are (IM4, IM9).
_IMAGES_FOLLOW = ("[The attached image(s) follow these tool results, in a "
                  "harness message.]")


def _image_note(images: list,
                reason: str = "this provider is not set up to receive images"
                ) -> str:
    """What a tool result's images become on a wire that does not receive
    them (ROADMAP_v3 §81, IM5): a sentence saying so, never the bytes and
    never silence. One rule for every way to get here -- a provider not
    marked `accepts_images`, a thread that switched to one after the image
    was attached, and since batch 173 an image GOOGLE is not sent (IM10). A
    model told nothing would answer from a result that reads as complete,
    which is A32's lesson about MCP's placeholder."""
    kinds = ", ".join(sorted({image["media_type"] for image in images}))
    return (f"[{len(images)} image(s) attached to this result ({kinds}) were "
            f"not sent: {reason}.]")


def _with_image_note(msg: dict) -> str:
    """A tool row's text, with the IM5 note appended when it carries images
    this wire will not receive."""
    images = msg.get("images")
    if not images:
        return msg["content"]
    return f"{msg['content']}\n{_image_note(images)}"


def _openai_image_turn(pending: list) -> dict:
    """The user-role message that carries a tool batch's images on the
    OpenAI-compatible wire (IM4).

    A tool message there holds TEXT PARTS ONLY -- the installed SDK types its
    content as text parts, and the API rejects an image part in it -- so an
    image a tool returned can only travel in a user message. It goes AFTER
    the whole batch: every tool message must directly follow the assistant
    turn that called it, so one placed between two of them would break the
    pairing. Built here and never persisted, like the compaction summary
    (M8): the archive keeps the tool row with its images, and each request
    derives this message from it again. It says it is the harness speaking,
    so the model does not read the images as something the user sent.
    """
    parts: list = []
    for tool_call_id, images in pending:
        parts.append({"type": "text", "text": (
            f"[Harness: the image(s) attached to the result of tool call "
            f"{tool_call_id}. A tool message on this API carries text only, "
            f"so they are delivered here.]")})
        for image in images:
            parts.append({"type": "image_url", "image_url": {
                "url": f"data:{image['media_type']};base64,{image['data']}"}})
    return {"role": "user", "content": parts}


def _google_tool_images(msg: dict, images: bool) -> tuple:
    """(result text, [(media_type, bytes)]) for one tool row on GOOGLE
    (ROADMAP_v3 §81, IM9/IM10).

    The bytes go out DECODED: `Blob.data` is bytes on the pinned type, and
    a base64 string handed to it would be sent as the text of the base64.
    Each image that is not sent says why in the result: the provider is not
    marked (IM5), the type is not one Google is sent (IM10), or the stored
    copy will not decode -- `_decode_thinking`'s rule, so one unreadable
    image costs that image, never the request."""
    attached = msg.get("images") or []
    if not attached:
        return msg["content"], []
    if not images:
        return _with_image_note(msg), []
    sent, refused, unreadable = [], [], []
    for image in attached:
        if image["media_type"] not in _GOOGLE_IMAGE_TYPES:
            refused.append(image)
            continue
        try:
            sent.append((image["media_type"],
                         base64.b64decode(image["data"], validate=True)))
        except (binascii.Error, TypeError, ValueError):
            unreadable.append(image)
    text = msg["content"]
    if refused:
        kinds = ", ".join(sorted({image["media_type"] for image in refused}))
        text += "\n" + _image_note(refused, f"this provider is not sent {kinds}")
    if unreadable:
        text += "\n" + _image_note(unreadable,
                                   "the stored copy could not be read")
    if sent:
        text += "\n" + _IMAGES_FOLLOW
    return text, sent


def _google_image_turn(pending: list, genai_types):
    """The user-role Content that carries a tool batch's images on GOOGLE
    (ROADMAP_v3 §81, IM9).

    A FunctionResponse cannot carry them on the models a new account can
    call: Gemini 2.5 answers "multimodal function responses are not
    supported", and only Gemini 3 takes `FunctionResponse.parts`. A harness
    turn after the WHOLE batch can, measured on two Gemini 3 models, and it
    is the shape Google's own ADK uses for an artifact a tool loads. After
    the batch, so the function responses still answer the call turn
    directly; derived per request and never persisted, `_openai_image_turn`'s
    rule; and it says it is the harness speaking."""
    parts: list = []
    for tool_call_id, images in pending:
        parts.append(genai_types.Part(text=(
            f"[Harness: the image(s) attached to the result of tool call "
            f"{tool_call_id}. A function response on this API carries no "
            f"image, so they are delivered here.]")))
        for media_type, data in images:
            parts.append(genai_types.Part(inline_data=genai_types.Blob(
                mime_type=media_type, data=data)))
    return genai_types.Content(role="user", parts=parts)


def _messages_for_provider(provider_name: str, neutral_messages: list[dict],
                           model: Optional[str] = None,
                           echo_reasoning: bool = False,
                           images: bool = False,
                           fill_reasoning: bool = False,
                           filled_out: Optional[list] = None) -> list:
    """The wire shape for one provider.

    `model` and `echo_reasoning` are §44's: they decide whether a stored
    thinking record may travel. Both DEFAULT to the pre-§44 behaviour --
    no model means no echo, and the OpenAI-compatible side is opt-in per
    provider -- so a caller that does not pass them gets exactly the
    translation this function produced before. On GOOGLE `model` also
    decides whether a function call's thought signature goes back (§82),
    and the echo is not opt-in there: Gemini 3 refuses a turn without one.

    `images` is ROADMAP_v3 §81's (IM4): whether a tool row's images are
    delivered to this provider, or replaced by `_image_note`. It defaults
    to the note, so a caller that does not pass it sends no bytes. GOOGLE
    reads it too since batch 173 (IM9); it ignored it while that wire was
    deferred.

    `fill_reasoning` is ROADMAP_v3 §152's (RP2): on an OpenAI-compatible
    provider that echoes, an assistant turn with no reasoning to send back
    carries `_NO_REASONING` in its place. Only a request this model already
    refused without it asks for that, so it defaults to off and every other
    request is what it was.

    CHATGPT (ROADMAP_v3 §83) gets the Responses API's `input` items, each
    shape measured on the plan route in slice 2a. Its reasoning goes back
    on §44's pair rule like Anthropic's, and is not opt-in: OpenAI's own
    stateless pattern hands it back (CG18, CG23).
    """
    # One rule, above the split (#13, #36). Note this can leave two
    # consecutive user turns -- which is the shape Google's branch has
    # always produced here, and which
    # `test_messages_google_empty_assistant_turn_skipped` has always
    # asserted.
    neutral_messages = [m for m in neutral_messages
                        if not _is_empty_assistant_turn(m)]

    if provider_name == "CHATGPT":
        # Slice 2a, item by item: an earlier reply as a plain assistant
        # message, two user turns in a row, and a call WITHOUT its `fc_`
        # item id -- under any call id, another provider's included, which
        # is what a thread holds after a /model switch. So nothing beyond
        # the neutral {id, name, input} has to be kept for a call.
        translated: list = []
        for msg in neutral_messages:
            role = msg["role"]
            if role == "user":
                translated.append({"role": "user", "content": msg["content"]})
            elif role == "assistant":
                # The reasoning FIRST: the order the model emitted it in.
                translated.extend(_chatgpt_reasoning(model, msg))
                if msg.get("text"):
                    translated.append(
                        {"role": "assistant", "content": msg["text"]})
                for tc in msg.get("tool_calls", []):
                    translated.append({
                        "type": "function_call", "call_id": tc["id"],
                        "name": tc["name"],
                        "arguments": json.dumps(tc["input"]),
                    })
            elif role == "tool":
                # CG7: no image is delivered on this wire. One swatch was
                # misread in slice 0, and delivering one is a measurement and
                # a translation still to come, so a result's images become
                # IM5's note whatever `accepts_images` says.
                translated.append({
                    "type": "function_call_output",
                    "call_id": msg["tool_call_id"],
                    "output": _with_image_note(msg),
                })
        return translated

    if provider_name == "GOOGLE":
        from google.genai import types as genai_types
        # Build a {tool_call_id: function_name} lookup from assistant
        # messages so we can populate FunctionResponse.name (required by
        # Google but absent from the neutral tool-result shape).
        call_id_to_name: dict[str, str] = {}
        for msg in neutral_messages:
            if msg["role"] == "assistant":
                for tc in msg.get("tool_calls", []):
                    call_id_to_name[tc["id"]] = tc["name"]

        translated = []
        # §81 (IM9). (tool_call_id, [(media_type, bytes)]) for the tool
        # batch being translated, sent as one harness turn when the batch
        # ends -- see _google_image_turn.
        pending_images: list = []
        for msg in neutral_messages:
            role = msg["role"]

            if role != "tool" and pending_images:
                translated.append(
                    _google_image_turn(pending_images, genai_types))
                pending_images = []

            if role == "user":
                translated.append(genai_types.Content(
                    role="user",
                    parts=[genai_types.Part(text=msg["content"])],
                ))

            elif role == "assistant":
                parts = []
                if msg.get("text"):
                    parts.append(genai_types.Part(text=msg["text"]))
                # §82 (GS2/GS3). Each call goes back with exactly what this
                # model attached to it. A turn it did not write gets the
                # placeholder on its FIRST call -- the one Gemini 3 checks --
                # and nothing on the rest, which is how it signs its own.
                own = _google_signatures(model, msg)
                for index, tc in enumerate(msg.get("tool_calls", [])):
                    fallback = _GOOGLE_FOREIGN_SIGNATURE if index == 0 else None
                    parts.append(genai_types.Part(
                        function_call=genai_types.FunctionCall(
                            name=tc["name"],
                            args=tc["input"],
                            id=tc["id"],
                        ),
                        thought_signature=(fallback if own is None
                                           else own.get(tc["id"], fallback)),
                    ))
                # Google rejects Content with empty parts. The turn that
                # produced them is now dropped above the branch split, so
                # this branch no longer needs its own guard -- one rule
                # rather than two that can disagree (#36).
                translated.append(genai_types.Content(role="model", parts=parts))

            elif role == "tool":
                name = call_id_to_name.get(msg["tool_call_id"])
                if name is None:
                    raise ValueError(
                        f"Tool result references tool_call_id={msg['tool_call_id']!r} "
                        f"but no assistant message in the history made that call"
                    )
                # §81 (IM9/IM10). The images wait for the harness turn after
                # the batch; the result says they follow, or why not.
                result, sent = _google_tool_images(msg, images)
                if sent:
                    pending_images.append((msg["tool_call_id"], sent))
                part = genai_types.Part(
                    function_response=genai_types.FunctionResponse(
                        name=name,
                        response={"result": result},
                    )
                )
                # Batch consecutive tool results into a single user
                # Content — Google requires strict user/model alternation.
                # The harness image turn comes only after the batch, so it
                # never sits between two of them.
                if (translated
                        and translated[-1].role == "user"
                        and all(p.function_response is not None for p in translated[-1].parts)):
                    translated[-1].parts.append(part)
                else:
                    translated.append(genai_types.Content(role="user", parts=[part]))

        if pending_images:
            translated.append(_google_image_turn(pending_images, genai_types))
        return translated

    if provider_name == "ANTHROPIC":
        translated: list[dict] = []
        for msg in neutral_messages:
            role = msg["role"]

            if role == "user":
                translated.append({"role": "user", "content": msg["content"]})

            elif role == "assistant":
                # §44. FIRST in the content array, because that is the
                # order the model emitted them in and the order the API
                # documents for the replay -- a signed block after the
                # text it preceded is not the same message.
                content = list(_echoed_blocks(provider_name, model, msg))
                if msg.get("text"):
                    content.append({"type": "text", "text": msg["text"]})
                for tc in msg.get("tool_calls", []):
                    content.append({
                        "type": "tool_use", "id": tc["id"], "name": tc["name"], "input": tc["input"],
                    })
                translated.append({"role": "assistant", "content": content})

            elif role == "tool":
                # Anthropic wants every tool result from one turn batched
                # into a SINGLE user message with multiple tool_result
                # blocks, not one message per result -- merge consecutive
                # tool-role entries into the same message rather than
                # appending a new one each time.
                #
                # §81 (IM4). An image travels INSIDE its tool_result here --
                # the one wire of the three whose tool result takes an image
                # block -- after the text, as a content array. The text
                # block is omitted when empty, because the API rejects an
                # empty text block.
                content = msg["content"]
                if msg.get("images"):
                    if images:
                        content = (
                            [{"type": "text", "text": msg["content"]}]
                            if msg["content"] else [])
                        content += [{
                            "type": "image",
                            "source": {"type": "base64",
                                       "media_type": image["media_type"],
                                       "data": image["data"]},
                        } for image in msg["images"]]
                    else:
                        content = _with_image_note(msg)
                block = {
                    "type": "tool_result",
                    "tool_use_id": msg["tool_call_id"],
                    "content": content,
                }
                if translated and translated[-1]["role"] == "user" and _is_tool_result_message(translated[-1]):
                    translated[-1]["content"].append(block)
                else:
                    translated.append({"role": "user", "content": [block]})

        return translated

    # OpenAI-compatible: close to 1:1, each tool result is its own message
    translated = []
    # §81 (IM4). (tool_call_id, images) for the tool batch being translated,
    # sent as one user message when the batch ends -- see _openai_image_turn.
    pending_images: list = []
    for msg in neutral_messages:
        role = msg["role"]

        if role != "tool" and pending_images:
            translated.append(_openai_image_turn(pending_images))
            pending_images = []

        if role == "user":
            translated.append({"role": "user", "content": msg["content"]})

        elif role == "assistant":
            entry: dict = {"role": "assistant", "content": msg.get("text") or None}
            # §44, and OPT-IN PER PROVIDER rather than on by default.
            # There is no standard for sending reasoning back on this wire
            # the way there is for receiving it: a server may refuse the
            # field, ignore it, take it for some models only, or refuse a
            # tool call that comes back without it (ROADMAP_v3 §152). Off
            # means today's behaviour exactly, so a provider that has never
            # been tried cannot be broken by this.
            if echo_reasoning:
                echoed = "\n\n".join(
                    b.get("text", "") for b in _echoed_blocks(
                        provider_name, model, msg)
                    if b.get("text"))
                if echoed:
                    entry["reasoning_content"] = echoed
                elif fill_reasoning:
                    entry["reasoning_content"] = _NO_REASONING
                    if filled_out is not None:
                        filled_out.append(True)
            if msg.get("tool_calls"):
                entry["tool_calls"] = [
                    {
                        "id": tc["id"],
                        "type": "function",
                        "function": {"name": tc["name"], "arguments": json.dumps(tc["input"])},
                    }
                    for tc in msg["tool_calls"]
                ]
            translated.append(entry)

        elif role == "tool":
            content = msg["content"]
            if msg.get("images"):
                if images:
                    pending_images.append(
                        (msg["tool_call_id"], msg["images"]))
                    content = f"{content}\n{_IMAGES_FOLLOW}"
                else:
                    content = _with_image_note(msg)
            translated.append({
                "role": "tool", "tool_call_id": msg["tool_call_id"], "content": content,
            })

    if pending_images:
        translated.append(_openai_image_turn(pending_images))
    return translated


# ============================================================================
# ---- The actual call --------------------------------------------------------
# ============================================================================

# ============================================================================
# ---- Sampling + reasoning-effort translation (ROADMAP_v2 §16) ---------------
# ============================================================================
#
# Both helpers below are the same "translate at the boundary, once" case that
# _tools_for_provider / _messages_for_provider exist for: the three providers
# express these concepts differently enough that no caller should have to know.

# (provider_name, model) -> supported effort levels. Populated lazily; the
# Anthropic branch queries the API once per process rather than per call.
_effort_levels_cache: dict[tuple[str, str], list[str]] = {}

# (provider_name, model, level) whose drop effort_for has already reported.
# Batch 258: a model that refused effort is recorded as taking none, and
# effort_for then drops the chosen level on every turn -- said once, not
# once per message.
_effort_drops_said: set[tuple[str, str, str]] = set()

# (provider_name, model) -> context window in tokens, or None for "asked,
# and this provider does not report one". Same lazy, once-per-process
# posture as the effort cache above; see context_window_for() for why None
# is cached and a raised query is not.
_context_window_cache: dict[tuple[str, str], Optional[int]] = {}

# (provider_name, model) -> how many times the query has RAISED.
#
# The middle ground between #35's two bad options. Caching a failure makes
# one transient error suppress the query for the life of the process;
# never caching one means a provider with no /models endpoint at all --
# Grok, Fireworks, Z.AI -- is asked again on every turn, which across a
# ten-pass research run is ten failing HTTP calls to learn the same thing.
# So a failure is retried, and after this many it settles on the table and
# says so once. Transient blips still recover; a permanent 404 costs three
# calls per process, not one per turn.
_context_window_failures: dict[tuple[str, str], int] = {}
MAX_CONTEXT_WINDOW_QUERY_ATTEMPTS = 3

#: ROADMAP_v3 §83 (CG22). The plan route's whole effort vocabulary, read off
#: slice 0's `invalid_value` refusal of `ultra`. The model list names a level
#: the route refuses (`ultra`), so a level reaches /effort only when the list
#: names it AND this does. Slice 2a found the rule exact on both models whose
#: refusal lists their levels.
CHATGPT_EFFORT_VOCABULARY = ("none", "minimal", "low", "medium", "high",
                             "xhigh", "max")
#: CG24, the owner's choice. Six models accepted `none` in slice 2a and two
#: refused it; no list entry names it, and a table of the six would go stale
#: with a roster that changed between two runs a day apart.
CHATGPT_NEVER_OFFERED = frozenset({"none"})


def _chatgpt_listing(client) -> list:
    """The plan's model list, every entry (ROADMAP_v3 §83).

    `client.get("/models", cast_to=object)`, because the plan's list is
    `{"models": [...]}` keyed by `slug`, which the SDK's `models.list()` --
    built for `{"data": [...]}` -- cannot read; slice 2a read it this way.
    Raises when the list cannot be read, which each caller counts as a
    failed query.
    """
    body = client.get("/models", cast_to=object,
                      options={"timeout": _lookup_timeout()})
    entries = body.get("models") if isinstance(body, dict) else None
    if not isinstance(entries, list):
        raise ValueError(
            "the ChatGPT plan's model list carried no `models` array")
    return [entry for entry in entries if isinstance(entry, dict)]


def _chatgpt_entry(entries: list, model: str) -> Optional[dict]:
    """`model`'s entry, or None when the list does not name it. Any entry
    counts, a `visibility: hide` one included: a hidden model works when
    named, and its levels and window are its own."""
    return next((e for e in entries if e.get("slug") == model), None)


def _chatgpt_unlisted(model: str, entries: list) -> None:
    """Say that the plan does not list `model`, and what it does list.

    Batch 189, the owner's live check: a typo (`gpt-6-luba`) fell through to
    the static table's warning, which advised adding a config entry and
    named `ultra` -- a level the CHATGPT filter removes after that warning
    is written. On the plan an unlisted name is likeliest misspelt, and the
    list that would show it was already in hand.
    """
    listed = [e.get("slug") for e in entries
              if e.get("visibility") == "list" and e.get("slug")]
    logger.warning(
        "%r is not in your ChatGPT plan's model list, so the next turn will "
        "probably be refused. The plan lists: %s.", model,
        ", ".join(listed) or "no models")


def _sampling_kwargs(provider_name: str, model: str, temperature,
                     effort: Optional[str] = None) -> dict:
    """Sampling parameters for this call, or {} when the model rejects them.

    Current Anthropic models removed temperature/top_p/top_k outright (any
    value returns a 400) and Sonnet 5 rejects non-default values. Sending
    one anyway is not a degraded request, it is a failed one -- which is how
    ROADMAP §10's ensemble mode came to be built, documented as working, and
    incapable of running against this harness's own default model.

    TWO MORE, MEASURED FROM THE PROVIDERS' OWN DOCUMENTATION (ROADMAP_v3
    §87, #6). OpenAI's rule for its reasoning models is "When reasoning
    effort is not `none`, remove `temperature`, `top_p`, and
    `top_logprobs`", and a model that reasons refuses one with a 400 -- so
    `effort` decides it on OPENAI, the value `_thinking_for_provider` is
    about to send, with no model list to go stale. And Google's Gemini 3.6
    Flash and 3.5 Flash-Lite IGNORE a temperature, as Google says every
    later Gemini will: no error, no effect, which is the one failure here
    worse than a 400. Those are named in the set below like the rest.

    ON ANTHROPIC, EVERY MODEL, SINCE BATCH 234 (A82, amended). anthropic 2.x
    sends API version 2026-10-21, which refuses `temperature`, `top_p` and
    `top_k` with a 400 on every model, even at the default; and 1.0 took
    them out of `messages.stream()`, so passing one is a TypeError before
    anything is sent (measured). The set's Claude names stay for Claude
    reached through an OpenAI-compatible gateway, where they are still the
    only thing that can drop it.

    Dropping the parameter is logged at WARNING rather than done silently.

    THIS FUNCTION NOW HAS NO CALLER THAT DEPENDS ON IT, and the warning is
    what makes that safe. Ensemble mode used to be the one, and
    orchestrator.py carried a guard refusing to run it on a model in the set
    below. §10's revisit replaced sampling variation with a roster of
    different models, so the guard is gone and nothing in the harness passes
    a temperature any more.

    Kept rather than removed: `temperature` still threads through
    core/loop.py, this is still the correct boundary translation for it, and
    the next caller to want sampling variation needs to be told rather than
    silently ignored. If this warning ever fires, something new is relying on
    sampling variation without knowing it cannot have it -- which is exactly
    how §10 came to be built, documented as working, and incapable of running
    against this harness's own default model.
    """
    if temperature is None:
        return {}
    if provider_name == "CHATGPT":
        # ROADMAP_v3 §83: the plan route answers a temperature with 400
        # "Unsupported parameter" (slice 0), on every model.
        logger.warning(
            "Dropping temperature=%s: the ChatGPT plan's route refuses "
            "sampling parameters.", temperature)
        return {}
    if provider_name == "ANTHROPIC":
        logger.warning(
            "Dropping temperature=%s: Anthropic's API version 2026-10-21 "
            "refuses sampling parameters on every model.", temperature)
        return {}
    if provider_name == "OPENAI" and effort and effort != "none":
        # §87. Sent no effort at all, a reasoning model still reasons at
        # its own default and still refuses: that stays the loud 400 an
        # unlisted model has always been, rather than a guess here.
        logger.warning(
            "Dropping temperature=%s: OpenAI refuses sampling parameters "
            "while a model reasons (reasoning effort %r).", temperature,
            effort)
        return {}
    if model in config.MODELS_REJECTING_SAMPLING_PARAMS:
        logger.warning(
            "Dropping temperature=%s: model %r rejects sampling parameters. "
            "Steer via prompting or reasoning effort instead.",
            temperature, model,
        )
        return {}
    return {"temperature": temperature}


def effort_for(client, provider_name: str, model: str,
               requested: Optional[str]) -> Optional[str]:
    """The effort level to actually SEND to (provider_name, model), or None.

    One validator for every send site, because nothing else checked a
    level against the model that would receive it. Three ways a wrong one
    used to reach the wire, all of them 400ing every turn until the user
    intervened by hand:

      * a persisted settings.json `tui.effort` was trusted as-is;
      * the TUI's current level was inherited by an agent that declares
        its OWN model/provider, so a level validated for one model was
        sent to a different one;
      * nothing revalidated after a /model or agent switch.

    `effort=None` sends nothing on every provider and is the one
    universally safe value, so dropping is always available as an answer.

    On a FAILED lookup the requested level is passed through unverified
    with a warning rather than dropped: a transient network blip must not
    silently downgrade a deliberate choice. A genuinely wrong level still
    fails at the provider, which is the honest outcome.
    """
    if not requested:
        return None
    levels, authoritative = _effort_levels(client, provider_name, model)
    if requested in levels:
        return requested
    if not authoritative:
        logger.warning(
            "Could not verify effort %r for %s/%s; sending it unverified.",
            requested, provider_name, model)
        return requested
    said = (provider_name, model, requested)
    if said not in _effort_drops_said:
        _effort_drops_said.add(said)
        logger.warning(
            "Dropping effort %r: %s/%s accepts %s. Sending no effort "
            "parameter.", requested, provider_name, model,
            levels or "no effort control")
    _research_adjustment(provider_name, model, "effort", requested, None,
                         "model_does_not_support_effort")
    return None


def effort_levels_for_model(client, provider_name: str, model: str) -> list[str]:
    """Reasoning-effort levels this model accepts, most-to-least capable last.

    Anthropic is queried, not tabulated: its Models API reports per-model
    effort support (`capabilities.effort.<level>.supported`), so a newly
    released Anthropic model needs no manual entry here. Every other provider
    is tabulated because there is nothing to ask -- no OpenAI-compatible
    provider in providers.json exposes a capability endpoint, and Google
    expresses depth as an integer budget rather than a level set at all.

    Falling back logs at WARNING, matching §21's MODEL_CONTEXT_WINDOWS
    posture: a static table is honest about being incomplete, but it should
    say so out loud when it is the thing answering.

    Returns [] when the model supports no effort control, which callers must
    treat as "offer no picker and send no effort parameter".
    """
    return _effort_levels(client, provider_name, model)[0]


def effort_choice(levels, requested: str, current: Optional[str],
                  model: str) -> tuple:
    """`/effort`'s decision in either shell: `(level, sentence, refused)`.

    `levels` is what `effort_levels_for_model` answered for the session's
    model, `requested` the command's argument and `current` the level in
    force. The level comes back unchanged for a report or a refusal, None
    for `auto`, and the requested one when the model accepts it.

    ONE COPY (ROADMAP_v3 §89): the TUI answers on a worker's message and
    the CLI inline, and what each may accept is the same decision. Moved
    out of the TUI's `_apply_effort_command`.
    """
    if not levels:
        return current, f"{model} exposes no reasoning-effort control.", False
    available = ", ".join(levels)
    if not requested:
        return (current,
                f"Effort: {current or 'auto'}. Available: {available} "
                f"(or 'auto').", False)
    if requested == "auto":
        return None, "Effort set to auto.", False
    if requested in levels:
        return requested, f"Effort set to {requested}.", False
    return (current,
            f"{model} does not support effort {requested!r}. "
            f"Available: {available}.", True)


#: Providers whose effort levels come from a live API query on first send
#: rather than purely from config.yaml's static table.
LIVE_EFFORT_PROVIDERS = frozenset({"ANTHROPIC", "CHATGPT"})


def _filter_chatgpt_effort_levels(levels: list[str]) -> list[str]:
    """CG22 and CG24: drop levels the ChatGPT backend refuses or never offers."""
    return [
        lv for lv in levels
        if lv in CHATGPT_EFFORT_VOCABULARY and lv not in CHATGPT_NEVER_OFFERED
    ]


def _local_effort_levels(
    provider_name: str, model: str
) -> tuple[list[str], bool]:
    """Non-network effort-level resolution: `(levels, from_table)`.

    Reads `config.MODEL_EFFORT_LEVELS` / `config.DEFAULT_EFFORT_LEVELS` and
    applies the ChatGPT filter without making a network call, logging a
    warning, or touching the cache. Shared by `_effort_levels()` (the real
    fallback path) and `describe_effort_levels()` (read-only inspection) so
    the two cannot drift.
    """
    table_levels = config.MODEL_EFFORT_LEVELS.get(model)
    if table_levels is not None:
        levels = list(table_levels)
        from_table = True
    else:
        levels = list(config.DEFAULT_EFFORT_LEVELS)
        from_table = False
    if provider_name == "CHATGPT":
        levels = _filter_chatgpt_effort_levels(levels)
    return levels, from_table


def _effort_levels(client, provider_name: str, model: str) -> tuple:
    """(levels, authoritative).

    `authoritative` is False when the answer came from the static table
    after the capability QUERY failed, as opposed to because no query was
    ever possible for that provider. Only effort_for() needs the
    distinction -- an unverified answer must not be used to drop a level
    the user deliberately chose.
    """
    key = (provider_name, model)
    if key in _effort_levels_cache:
        return _effort_levels_cache[key], True

    levels: Optional[list[str]] = None
    query_failed = False
    if provider_name == "GOOGLE" and not _google_supports_thinking_budget():
        # Reporting no levels is the honest answer, not a silent [] : on the
        # pinned SDK there is no field to put a budget in, so a picker
        # offering levels would be offering something unsendable.
        _effort_levels_cache[key] = []
        return [], True
    if provider_name == "ANTHROPIC":
        try:
            # ATTRIBUTES, not subscripts (#35). This read used to be
            # `capabilities["effort"]` with `effort.get(name)` and
            # `isinstance(..., dict)`. On the exactly-pinned SDK those are
            # pydantic models -- ModelCapabilities, EffortCapability,
            # CapabilitySupport -- supporting neither [] nor .get(), so the
            # TypeError was caught below, query_failed was set, and the
            # query FELL BACK EVERY SINGLE TIME. Not "failed sometimes":
            # it could not succeed. All three dict spellings were wrong,
            # so correcting the subscript alone would have failed one line
            # further down.
            #
            # No dict/attribute dual path on purpose. A defensive default
            # is only safe where absence is impossible, requirements.txt
            # pins anthropic exactly, and test_sdk_conformance.py exists
            # to go red when the pinned shape moves -- which is a better
            # signal than a fallback that silently keeps guessing.
            info = client.models.retrieve(model, timeout=_lookup_timeout())
            # ONE retrieve, TWO readings (§21's revisit). The context
            # window is on this SAME ModelInfo as `max_input_tokens`, so
            # recording it here IS the entire Anthropic half of the
            # window query: no second call, no second failure mode, and
            # it lands on the path every send already crosses
            # (core/loop.py calls effort_for before the wire). §21
            # rejected a window query on the belief that there was
            # nothing to ask; for this provider the answer was already
            # in hand and being dropped. See context_window_for below.
            _record_window(provider_name, model,
                           getattr(info, "max_input_tokens", None))
            capabilities = info.capabilities
            effort = capabilities.effort
            levels = [
                name for name in ("low", "medium", "high", "xhigh", "max")
                # getattr, because `xhigh` is Optional on the pinned type
                # and a model that does not offer a level reports None
                # rather than supported=False.
                if getattr(getattr(effort, name, None), "supported", False)
            ]
        except Exception as e:
            # Network failure, an SDK too old to expose capabilities, or a
            # model the endpoint doesn't know. Fall through to the table.
            query_failed = True
            logger.warning(
                "Could not read effort capabilities for %r from the Anthropic "
                "Models API (%s); falling back to the static table.", model, e,
            )
    if provider_name == "CHATGPT":
        try:
            entries = _chatgpt_listing(client)
        except Exception as e:
            query_failed = True
            logger.warning(
                "Could not read effort levels for %r from the ChatGPT plan's "
                "model list (%s); falling back to the static table.", model, e)
        else:
            entry = _chatgpt_entry(entries, model)
            if entry is not None:
                # ONE read, TWO readings, as Anthropic's retrieve: the entry
                # carries the window too.
                _record_window(provider_name, model,
                               entry.get("context_window"))
                levels = [lv.get("effort") if isinstance(lv, dict) else lv
                          for lv in entry.get("supported_reasoning_levels")
                          or []]
            else:
                # The list answered and does not name the model: said in
                # the plan's own terms, and the default set is filtered
                # below like any other, without the static table's advice.
                _chatgpt_unlisted(model, entries)
                levels = list(config.DEFAULT_EFFORT_LEVELS)

    if levels is None:
        levels, from_table = _local_effort_levels(provider_name, model)
        if not from_table:
            logger.warning(
                "No effort levels known for %r on %s; assuming %s. Set "
                "effort_levels for it under models in config.yaml if this is "
                "wrong.",
                model, provider_name, config.DEFAULT_EFFORT_LEVELS,
            )
    elif provider_name == "CHATGPT":
        # CG22 and CG24, applied to the live/unlisted answer as well.
        levels = _filter_chatgpt_effort_levels(levels)

    if query_failed:
        # Do NOT cache a failure-derived guess. Caching it made one
        # transient error permanently suppress the query that is this
        # function's entire reason to exist: for the whole process life
        # the picker would offer a guessed level set, and every selection
        # from it could 400 with no path back short of a restart.
        return levels, False

    _effort_levels_cache[key] = levels
    return levels, True


# The field names a provider might report a context window under, in the
# order they are tried. ONE reader covers every OpenAI-compatible provider
# rather than one adapter each, because openai.types.Model is declared
# `extra="allow"` -- a field the SDK does not model survives on the parsed
# object and reaches `.model_extra`. Verified against the pinned openai
# (2.45.0 when written, 3.36.0 since batch 234) in test_sdk_conformance.py,
# because that permissiveness is the whole reason this is one function.
#
#   context_window      Groq
#   context_length      Together, OpenRouter, Cohere (native /v1 only)
#   max_context_length  Mistral
#   max_input_tokens    Anthropic's spelling, accepted here so a gateway
#                       proxying Anthropic through an OpenAI-shaped API
#                       is not silently unreadable
#
# OpenAI, DeepSeek and Perplexity report NONE of these -- they answer with
# id/created/object/owned_by and nothing else. That is not a failure, it is
# the answer, and it is why config.MODEL_CONTEXT_WINDOWS still exists.
_WINDOW_FIELD_ALIASES = (
    "context_window",
    "context_length",
    "max_context_length",
    "max_input_tokens",
)

#: Returned by _model_info when a COMPLETE listing did not contain the model.
#: Distinct from a raise: the provider answered, so there is nothing to retry.
_NOT_LISTED = object()


def _window_from_model_object(info) -> Optional[int]:
    """The context window off one provider model object, or None.

    Declared fields first, then model_extra -- the same object may carry
    either depending on whether the installed SDK models the field.
    ATTRIBUTES not subscripts, for #35's reason: these are pydantic objects
    on every pinned SDK here.

    `top_provider.context_length` is the one NESTED spelling, and it is
    OpenRouter's: the flat `context_length` is the model's maximum across
    every backend, while top_provider carries the routed one. Read second,
    so the flat value still wins where both exist -- this is a fallback for
    entries that carry only the nested form, not a preference for the
    narrower number.
    """
    extra = getattr(info, "model_extra", None) or {}
    for name in _WINDOW_FIELD_ALIASES:
        value = getattr(info, name, None)
        if value is None:
            value = extra.get(name)
        if value is not None:
            return value
    top = extra.get("top_provider")
    if isinstance(top, dict):
        return top.get("context_length")
    return None


def _model_info(client, model):
    """The provider's object for one model, via retrieve or via the listing.

    THE ROUTE WAS THE BUG, NOT THE READER (batch 44). This asked
    `client.models.retrieve(model)` alone, which is `GET {base}/models/{id}`
    -- and OpenRouter implements `GET /api/v1/models` plus
    `/models/:author/:slug/endpoints` and no plain per-id retrieve, so an id
    containing a slash (`minimax/minimax-m3`) turns the path into a route
    that does not exist. 404, every time, on a provider whose listing has
    carried `context_length` all along and which _WINDOW_FIELD_ALIASES'
    own comment names. NVIDIA's endpoint has the same shape, and so does
    every other provider whose ids are `vendor/model`.

    Retrieve stays FIRST: it is one call and it is the right one for Groq,
    Together and Mistral, and a listing can be hundreds of entries. The
    fallback costs one extra call per provider per process, on the path
    that was previously three failures and a permanent give-up.

    Three outcomes, deliberately distinct:
      an object     something answered
      _NOT_LISTED   a complete listing came back without this model, which
                    is an ANSWER ("this provider has nothing to say about
                    it") and must not be retried like a network blip
      raises        neither route could answer; the caller counts it
    """
    try:
        return client.models.retrieve(model, timeout=_lookup_timeout())
    except Exception as retrieve_error:
        listing = getattr(getattr(client, "models", None), "list", None)
        if listing is None:
            raise
        try:
            entries = list(listing(timeout=_lookup_timeout()))
        except Exception as listing_error:
            # BATCH 258: one exception to the rule below. `/models` is the
            # route EVERY OpenAI-compatible server has, so a page-not-found
            # there is not about this model -- it is the address, and the
            # most useful thing this lookup can say (core/provider_errors.
            # route_miss). The per-id route cannot carry that alone: some
            # providers have no such route for ids with a slash.
            if provider_errors.route_miss(listing_error):
                raise provider_errors.explain_route_miss(
                    listing_error) from None
            # The listing is not a second opinion about the retrieve; it is
            # the same question by another route. Report the FIRST failure,
            # which is the one that names the endpoint the caller asked for.
            raise retrieve_error from None
        for entry in entries:
            if getattr(entry, "id", None) == model:
                return entry
        if not entries:
            # An empty listing answered nothing at all; report the failure
            # that names the endpoint the caller actually asked for.
            raise retrieve_error from None
        return _NOT_LISTED


def _record_window(provider_name: str, model: str, value) -> Optional[int]:
    """Cache a queried window, coercing anything unusable to None.

    A POSITIVE int or nothing. The Anthropic Models API types
    `max_input_tokens` as nullable and its own documented example carries
    a placeholder 0, so "present" is not "usable" -- and a 0 reaching
    compaction would make `context_limit - backstop` clamp to the floor
    and compact continuously. Anything that is not a positive int is
    recorded as None, which means "asked, got no usable answer" and sends
    the caller to the static table.
    """
    window = value if isinstance(value, int) and not isinstance(value, bool) else None
    if window is not None and window <= 0:
        window = None
    _context_window_cache[(provider_name, model)] = window
    return window


def known_effort_levels(provider_name: str, model: str) -> Optional[list[str]]:
    """Cached effort levels for `(provider_name, model)`, or None (LC1/LC5).

    CACHE ONLY -- never makes a network call or logs a warning.
    """
    cached = _effort_levels_cache.get((provider_name, model))
    return list(cached) if cached is not None else None


def describe_effort_levels(
    provider_name: str, model: str
) -> tuple[list[str], str, bool]:
    """`(levels, origin, known)` for `(provider_name, model)` without any
    network call, warning log, or cache mutation (ROADMAP_v3 §109, LC1/LC5).

    Shares `_local_effort_levels()` with `_effort_levels()` so `/doctor` and
    `--doctor` stay in lockstep with runtime resolution. For live-queried
    providers (`ANTHROPIC`, `CHATGPT`) that have not been cached yet, `known`
    is False because the provider API is authoritative on first send (and a
    failed query returns `authoritative=False`).
    """
    cached = known_effort_levels(provider_name, model)
    if cached is not None:
        return cached, "cached for this session", True

    if provider_name == "GOOGLE" and not _google_supports_thinking_budget():
        return [], "google-genai SDK exposes no thinking budget", True

    levels, from_table = _local_effort_levels(provider_name, model)
    origin = (config_schema.fact_origin(model, "effort_levels")
              if from_table else "default levels, from " +
              config_schema.fact_origin(config_moves.DEFAULT_MODEL_ENTRY,
                                        "effort_levels"))
    if provider_name in LIVE_EFFORT_PROVIDERS:
        return (
            levels,
            f"{origin}, as the fallback (provider API queried on first send)",
            False,
        )
    return levels, origin, from_table


def known_context_window(provider_name: str, model: str) -> Optional[int]:
    """The queried window for (provider, model), or None if none is known.

    CACHE ONLY -- this never makes a call, which is what lets
    core/compaction.py ask the question without holding a client or
    importing an SDK. The cache is primed by context_window_for() on the
    path core/loop.py already crosses before every send, so by the time a
    compaction check runs the answer is there if the provider had one.
    """
    return _context_window_cache.get((provider_name, model))


def context_window_for(client, provider_name: str, model: str) -> tuple:
    """(window_or_None, authoritative). Queries the provider once per process.

    §21 rejected this as needing "fifteen adapters" for a roster where no
    uniform endpoint existed. Re-measured against the PINNED SDKs, that
    premise did not hold, and the shape below is what it actually costs:

      ANTHROPIC   already answered. _effort_levels retrieves the ModelInfo
                  to read capabilities.effort and max_input_tokens rides
                  along on it, so this branch is usually a cache hit and
                  makes no call at all.
      GOOGLE      models.get(...).input_token_limit, one field on the
                  pinned google-genai type.
      CHATGPT     the plan's model list, `context_window` on the model's
                  entry (ROADMAP_v3 §83) -- not the larger
                  `max_context_window`. Usually a cache hit too: _effort_levels
                  records it off the same read.
      v1-compat   ONE alias sniff over model_extra, not thirteen adapters,
                  because openai.types.Model allows extra fields -- over
                  whichever of models.retrieve() and models.list() answers
                  (see _model_info: providers whose ids carry a slash have
                  no per-id route, so retrieve 404s on them).

    §21's CONCLUSION survives intact and is why the table remains: OpenAI,
    DeepSeek and Perplexity report nothing, so a fallback constant is
    still needed at the end of it.

    THE FAILURE/SILENCE SPLIT IS THE POINT, and it is _effort_levels'
    query_failed rule (#35's lesson) applied to a second query. A call
    that RAISED is warned and NOT cached: a transient network error must
    not permanently suppress the query for the life of the process. A
    call that SUCCEEDED and reported no window IS cached as None, because
    that is a real and stable answer, and re-asking it on every
    compaction evaluation would spend a request per step to learn the
    same thing.
    """
    key = (provider_name, model)
    if key in _context_window_cache:
        return _context_window_cache[key], True

    try:
        if provider_name == "GOOGLE":
            info = client.models.get(model=model,
                                     config=_google_lookup_config())
            return _record_window(
                provider_name, model,
                getattr(info, "input_token_limit", None)), True
        if provider_name == "CHATGPT":
            entry = _chatgpt_entry(_chatgpt_listing(client), model)
            return _record_window(
                provider_name, model,
                entry.get("context_window") if entry else None), True
        info = _model_info(client, model)
        if info is _NOT_LISTED:
            # Asked and answered by a listing that did not name it.
            return _record_window(provider_name, model, None), True
        # Asked and answered: None when this provider reports no window.
        return _record_window(
            provider_name, model, _window_from_model_object(info)), True
    except Exception as e:
        # Network failure, a provider with no models endpoint at all, or a
        # model the endpoint does not know. Not cached as an ANSWER -- see
        # the docstring -- but counted, so a permanent failure stops being
        # re-asked once it has proved it is not a blip.
        attempts = _context_window_failures.get(key, 0) + 1
        _context_window_failures[key] = attempts
        giving_up = attempts >= MAX_CONTEXT_WINDOW_QUERY_ATTEMPTS
        logger.warning(
            "Could not read a context window for %r from %s (%s); "
            "config.yaml or facts.yaml will answer instead.%s",
            model, provider_name, e,
            " Not asking again this session." if giving_up else "")
        if giving_up:
            _record_window(provider_name, model, None)
        return None, False


_google_budget_support: Optional[bool] = None


def _google_supports_thinking_budget() -> bool:
    """Whether the INSTALLED google-genai can express a thinking budget.

    Checked rather than assumed, and the check earned its keep: the old pin,
    google-genai 1.0.0, shipped a ThinkingConfig whose only field was
    `include_thoughts`, so ThinkingConfig(thinking_budget=N) raised a
    TypeError and reasoning effort was unavailable on Google.

    The pin moved in batch 172 (ROADMAP_v3 §82, GS1) -- for thought
    signatures, not for effort -- and 2.29.0 carries the field, so this now
    answers True and Google effort is on. The check stays: it is still the
    dependency's real shape that decides, D22's rule, and a downgrade would
    turn effort off again rather than send a field the SDK cannot carry.
    """
    from google.genai import types as genai_types

    global _google_budget_support
    if _google_budget_support is None:
        fields = getattr(genai_types.ThinkingConfig, "model_fields", {})
        _google_budget_support = "thinking_budget" in fields
        if not _google_budget_support:
            logger.info(
                "Installed google-genai has no ThinkingConfig.thinking_budget; "
                "reasoning effort is unavailable on GOOGLE until the pin moves."
            )
    return _google_budget_support


def _thinking_record(provider_name: str, model: str,
                     blocks: list) -> Optional[dict]:
    """The turn's reasoning in the shape ModelResponse.thinking carries.

    None when the turn produced none, so "no reasoning" and "a provider
    that reports none" stay one thing and no row is written for either.
    """
    if not blocks:
        return None
    return {"provider": provider_name, "model": model, "blocks": blocks}


def _thinking_for_provider(provider_name: str, effort: Optional[str]) -> dict:
    """Reasoning-effort kwargs for this provider, or {} when no effort is set.

    Effort is opt-in: `effort=None` sends nothing at all and every provider
    behaves exactly as it did before §16. That matters because the parameter
    is not universally safe -- `reasoning_effort` is rejected by
    OpenAI-compatible NON-reasoning models, and `thinking: {"type": "adaptive"}`
    is rejected by pre-4.6 Anthropic models. Callers are expected to offer
    only the levels effort_levels_for_model() reported, and to offer nothing
    when it reported none.

    Returned keys are merged into the provider's own kwargs by the caller;
    the Google entry is nested inside GenerateContentConfig rather than sent
    top-level, matching how that provider takes every other setting.

    CHATGPT is the one provider that sends something with no effort set
    (ROADMAP_v3 §83, CG18). Every request asks for a reasoning summary and
    for the encrypted reasoning: both were accepted with and without an
    effort in slice 2a, the encrypted reasoning arrives unasked anyway, and
    asking says what this code relies on rather than leaning on a default.
    "auto" leaves the summary to the server, which wrote one on one of the
    two requests that asked.
    """
    if provider_name == "CHATGPT":
        reasoning = {"summary": "auto"}
        if effort:
            reasoning["effort"] = effort
        return {"reasoning": reasoning,
                "include": ["reasoning.encrypted_content"]}
    if not effort:
        return {}
    if provider_name == "ANTHROPIC":
        # Adaptive thinking + an effort level is the current-model pairing;
        # `display` is EXPLICIT because its default changed under us. On
        # Fable 5, Opus 5, Opus 4.8/4.7 and Sonnet 5 it defaults to
        # "omitted", which still streams thinking blocks but with EMPTY
        # text -- so §38's whole feature rendered nothing at all on
        # Anthropic: ev.thinking was "", core/loop.py's `if
        # token.thinking_delta` never fired, and neither the inline block
        # nor ThinkingIndicator ever appeared. It looked like it worked
        # because the OpenAI-compatible branch reads reasoning_content and
        # is unaffected. The raw chain of thought is never exposed on any
        # model; "summarized" is the readable form, and it is what the
        # blocks captured below carry back to the model that wrote them.
        # budget_tokens was removed and returns a 400.
        return {
            "thinking": {"type": "adaptive", "display": "summarized"},
            "output_config": {"effort": effort},
        }
    if provider_name == "GOOGLE":
        from google.genai import types as genai_types
        budget = config.GOOGLE_THINKING_BUDGETS.get(effort)
        if budget is None or not _google_supports_thinking_budget():
            return {}
        return {"thinking_config": genai_types.ThinkingConfig(thinking_budget=budget)}
    return {"reasoning_effort": effort}


# ============================================================================
# ---- The ChatGPT plan's Responses path (ROADMAP_v3 §83, slice 2) -----------
# ============================================================================
#
# The one route the plan answers on is the Responses API (CG3), carried by the
# openai SDK (CG21). Every shape below was measured on the owner's account in
# slices 0 and 2a, except CG23's reasoning inside a tool loop, which is said
# where it is sent (_chatgpt_reasoning).

class ChatGPTPlanError(RuntimeError):
    """A plan request OpenAI refused for a reason another attempt cannot fix
    (CG10). The message is the person's to read.

    ITS OWN TYPE, WITH NO `status_code`, and that is what makes it permanent
    to `core/provider_errors.py`, which reads a failure by its class names
    and its `status_code` and `body` and finds none of them here. So the
    loop's generic 429 retry never sees a usage limit, which CG10 says is
    never retried.
    """


class ChatGPTUsageLimit(ChatGPTPlanError):
    """The plan's usage limit. Its message LEADS with Manage usage (CG8)."""


class ChatGPTNotEligible(ChatGPTPlanError):
    """This account cannot share its plan, or its sign-in was kept without
    the plan scope (CG6)."""


class ChatGPTUnsupported(ChatGPTPlanError):
    """A field the plan does not support. The message names it, and the
    same request is not sent again (CG10)."""


#: §83's adopted default: an ineligible account is told the whole story once
#: per process and briefly after that.
_ineligible_explained = False


def _wire_dict(obj) -> dict:
    """An SDK object as the plain dict the wire spelled, `None` fields left
    out: what goes into §44's record and back unchanged, the shape slice 2a
    handed back."""
    if isinstance(obj, dict):
        return {k: v for k, v in obj.items() if v is not None}
    dump = getattr(obj, "model_dump", None)
    if callable(dump):
        return dump(exclude_none=True, mode="json")
    return {}


def _chatgpt_fields(body) -> tuple:
    """(code, param, message) off an error body, whichever of OpenAI's two
    shapes it came in: the standard error object, or `{"detail": ...}`."""
    error = body.get("error") if isinstance(body, dict) and isinstance(
        body.get("error"), dict) else body
    if not isinstance(error, dict):
        return None, None, None
    return (error.get("code"), error.get("param"),
            error.get("message") or error.get("detail"))


def _chatgpt_refusal(body) -> Optional[Exception]:
    """CG10's exception for a refusal its code names, or None.

    None hands the failure back to `core/provider_errors.py`, as for every
    other provider: a 503, another 429 or a dropped connection is retried
    with the loop's bounded backoff, and anything else fails the turn.
    """
    global _ineligible_explained
    from core import chatgpt_auth

    code, param, message = _chatgpt_fields(body)
    said = (f" OpenAI said: {' '.join(str(message).split())[:300]}"
            if message else "")
    if code == "subscription_sharing_usage_limit_exceeded":
        return ChatGPTUsageLimit(
            f"Manage usage: {chatgpt_auth.USAGE_URL} -- this ChatGPT plan "
            f"has reached its usage limit, so the request was not sent again. "
            f"Your next message tries once more.{said}")
    if code == "subscription_sharing_user_not_eligible":
        if _ineligible_explained:
            return ChatGPTNotEligible(
                "This ChatGPT account cannot share its plan (said above).")
        _ineligible_explained = True
        return ChatGPTNotEligible(
            f"This ChatGPT account cannot share its plan with an app, so "
            f"nothing was sent again and no new sign-in was asked for. Switch "
            f"with /model, or sign out with /disconnect chatgpt.{said}")
    if code == "subscription_sharing_unsupported_capability":
        return ChatGPTUnsupported(
            f"The ChatGPT plan does not support "
            f"{param or 'a field this request sent'}, so the request was not "
            f"sent again.{said}")
    return None


def _chatgpt_open(client, request: dict):
    """The stream, opened with CG10's one forced refresh on a 401.

    The SDK called `chatgpt_auth.access_token` for the token it sent and
    holds that token as `client.api_key`. `replacing=` refreshes only while
    the file still holds it, so two requests refused together spend one
    refresh between them. A refresh refused as unusable raises `SignedOut`
    with the session cleared; a second 401 after a good refresh says to sign
    in again and keeps the tokens, because only an unusable refresh clears
    them (CG10). A refresh that could not be made at all is a
    `ConnectionError`, which the loop retries like any dropped connection.

    ONE OF THE TWO RESENDS THIS FILE MAKES, and neither is a retry in
    AGENTS.md's sense, which this file does not own: nothing was wrong with
    the request or the weather, the credential was stale, and the second
    attempt is made with a different one. The other is
    `_resend_without_effort` (batch 258), the same kind: a different
    request, never the same one again. Every retry for a failure the
    provider might not repeat is still `core/loop.py`'s, asked of
    `core/provider_errors.py`.
    """
    from core import chatgpt_auth

    for attempt in (1, 2):
        try:
            return client.responses.create(**request)
        except chatgpt_auth.Transient as exc:
            raise ConnectionError(str(exc)) from exc
        except chatgpt_auth.ChatGPTAuthError:
            raise
        except Exception as exc:
            refusal = _chatgpt_refusal(getattr(exc, "body", None))
            if refusal is not None:
                raise refusal from exc
            # ROADMAP_v4 §179 (SF5).
            declined = _content_refusal(exc)
            if declined is not None:
                raise _withheld("CHATGPT", "error code", declined) from exc
            if getattr(exc, "status_code", None) != 401:
                raise
            if attempt == 2:
                raise ChatGPTPlanError(
                    "OpenAI refused the ChatGPT plan's sign-in again after a "
                    "refresh. /connect chatgpt signs in again; the stored "
                    "tokens are kept.") from exc
            try:
                chatgpt_auth.access_token(
                    replacing=getattr(client, "api_key", None) or None)
            except chatgpt_auth.Transient as again:
                raise ConnectionError(str(again)) from again
    raise AssertionError("unreachable: the second attempt returns or raises")


def _record_cache_usage(usage: dict, details) -> None:
    """Record reported OpenAI-style cache token counts from `details`."""
    for key, attribute in (("cache_read_tokens", "cached_tokens"),
                           ("cache_write_tokens", "cache_write_tokens")):
        reported = _token_count(details, attribute)
        if reported is not None:
            usage[key] = reported


def _close_quietly(stream) -> None:
    close = getattr(stream, "close", None)
    if callable(close):
        close()


def _chatgpt_stream_failure(source) -> Exception:
    """An `error` event or a `response.failed` as an exception. Neither has
    been seen: nothing failed in slice 2a.

    The openai SDK raises only on an event whose top-level `error` key is an
    object, which neither of these has, so they arrive as events and this
    reads them. CG10's type when the code names one; otherwise the rule
    `core/provider_errors.py` applies to a stream that failed after it
    opened, on every provider.
    """
    body = _wire_dict(source)
    refusal = _chatgpt_refusal(body)
    if refusal is not None:
        return refusal
    code, _, message = _chatgpt_fields(body)
    text = (f"The ChatGPT plan's response failed ({code or 'no code'}): "
            f"{message or 'no message'}")
    if provider_errors.open_stream_error_is_transient(body):
        return ConnectionError(text)
    return ChatGPTPlanError(text)


def _chatgpt_stream(client, model: str, items: list, system_prompt: str,
                    tools, reasoning: dict, supports_stream_usage: bool):
    """The CHATGPT branch of `call_model_stream`.

    DISPATCH IS ON `event.type` ALONE. The SDK parses an event it does not
    know as whichever class its union tries first: slice 2a's
    `response.metadata` came out as a `ResponseAudioDeltaEvent` whose `type`
    still said `response.metadata`. A class check would have read it as
    audio; the string is the one thing that is right.

    Never sent: `temperature` (refused, slice 0), `previous_response_id`
    (the whole history goes in `input`), `service_tier`, a hosted tool, and
    the Codex instructions the model list carries (CG3).
    """
    from core import chatgpt_auth

    state = chatgpt_auth.status()
    if state.signed_in and not state.plan_usage:
        raise ChatGPTNotEligible(
            "This ChatGPT sign-in did not share the plan: OpenAI did not "
            "grant chatgpt.tokens.use.direct, so nothing is sent on it (CG6). "
            "/connect chatgpt signs in again.")
    ceiling = ceiling_for("CHATGPT", model)
    request = dict(model=model, instructions=system_prompt, input=items,
                   store=False, stream=True,
                   max_output_tokens=ceiling)
    if tools:
        request["tools"] = tools
    request.update(reasoning)

    # §127 (OC8): a model that refuses the ceiling is sent a lower one.
    stream, ceiling = _open_lowering(
        lambda value: _chatgpt_open(
            client, {**request, "max_output_tokens": value}),
        "CHATGPT", model, ceiling)
    text_parts: list = []
    pending_calls: list = []
    reasoning_items: list = []
    # None rather than 0, for the Google branch's reason (D21).
    usage = {"input_tokens": None, "output_tokens": None}
    finish_reason = None
    summary_started = False
    # ROADMAP_v3 §126 (NR2, NR3): events counted, and the Responses API's
    # own word for a reply withheld for its content.
    events = 0
    withheld = None
    withheld_field = "incomplete_details reason"
    # §126 (NR1). A copy of a body whose type says it is not a stream.
    kept = _keep_what_is_read(getattr(stream, "response", None))
    try:
        for event in stream:
            events += 1
            kind = getattr(event, "type", None)
            if kind == "response.output_text.delta":
                delta = getattr(event, "delta", None)
                if isinstance(delta, str) and delta:
                    text_parts.append(delta)
                    yield StreamToken(text_delta=delta)
            elif kind == "response.reasoning_summary_part.added":
                # §38: a summary in several parts reads as paragraphs.
                if summary_started:
                    yield StreamToken(thinking_delta="\n\n")
                summary_started = True
            elif kind == "response.reasoning_summary_text.delta":
                delta = getattr(event, "delta", None)
                if isinstance(delta, str) and delta:
                    yield StreamToken(thinking_delta=delta)
            elif kind == "response.output_item.done":
                item = getattr(event, "item", None)
                item_type = getattr(item, "type", None)
                if item_type == "function_call":
                    pending_calls.append(item)
                elif item_type == "reasoning":
                    reasoning_items.append(_wire_dict(item))
            elif kind in ("response.completed", "response.incomplete"):
                response = getattr(event, "response", None)
                usage_obj = getattr(response, "usage", None)
                for key in ("input_tokens", "output_tokens"):
                    reported = _token_count(usage_obj, key)
                    if reported is not None:
                        usage[key] = reported
                # §97 (UF4). Part of `input_tokens` already on this API,
                # so UF5 adds nothing here; only what was sent is kept.
                _record_cache_usage(
                    usage, getattr(usage_obj, "input_tokens_details", None))
                details = getattr(response, "incomplete_details", None)
                if getattr(details, "reason", None) == "max_output_tokens":
                    finish_reason = OUTPUT_CEILING
                elif getattr(details, "reason", None) == _OPENAI_REFUSAL:
                    withheld = _stopped_for(_OPENAI_REFUSAL)
            elif kind in ("response.failed", "error"):
                source = (event if kind == "error" else getattr(
                    getattr(event, "response", None), "error", None))
                # ROADMAP_v4 §179 (SF5). A policy code is how OpenAI stops a
                # reply for its content part way, so it ends the reply as
                # `content_filter` does and is not a failed stream.
                declined = provider_errors.content_refusal(_wire_dict(source))
                if declined is None:
                    raise _chatgpt_stream_failure(source)
                withheld = _stopped_for(*declined)
                withheld_field = "error code"
                break
    except Exception as exc:
        # An error the SDK raised mid-stream may still carry a code CG10
        # names, or one that says the content was declined (§179, SF5);
        # anything else, ours included, goes up as it is.
        refusal = _chatgpt_refusal(getattr(exc, "body", None))
        if refusal is not None:
            raise refusal from exc
        withheld = _content_refusal(exc)
        if withheld is None:
            raise
        withheld_field = "error code"
    finally:
        _close_quietly(stream)

    # §126, above D21 for the OpenAI-compatible branch's reason.
    if not events and withheld is None:
        raise _no_reply("CHATGPT", getattr(stream, "response", None), kept,
                        "event")
    if (withheld is not None and not pending_calls
            and not "".join(text_parts).strip()):
        raise _withheld("CHATGPT", withheld_field, withheld)

    # §179 (SF5): a stream an error ended sends no usage, and that is not
    # D21's missing count.
    usage, unreported = _stream_usage(
        "CHATGPT", usage,
        supports_stream_usage and withheld_field != "error code")
    calls = []
    for item in pending_calls:
        name = getattr(item, "name", None) or ""
        parsed, parse_error = _tool_arguments(
            getattr(item, "arguments", None) or "", name, finish_reason)
        if parse_error is not None:
            logger.warning(
                "%s: %s (finish_reason=%r)", name, parse_error, finish_reason)
        calls.append(ToolCallRequest(
            # The id rule the other branches keep (batch 76).
            id=getattr(item, "call_id", None) or str(uuid4()),
            name=name, input=parsed, parse_error=parse_error))
    yield StreamToken(final_response=ModelResponse(
        text="".join(text_parts), tool_calls=calls, usage=usage,
        usage_unreported=unreported,
        thinking=_thinking_record("CHATGPT", model, reasoning_items),
        # ROADMAP_v3 §104 (OC1). Already mapped from `incomplete_details`
        # above, where it was read for the tool arguments alone.
        finish_reason=(finish_reason if withheld is None else CONTENT_STOP),
        refusal=withheld,
        ceiling=ceiling,
    ))


# ============================================================================
# ---- Streaming call + helpers -----------------------------------------------
# ============================================================================

def _create_filling_reasoning(client, provider_name: str, model: str,
                              echoes: bool, fill, kwargs: dict):
    """`chat.completions.create(**kwargs)`; and if the model refuses it for a
    turn sent without its reasoning, once more with those turns filled in
    (ROADMAP_v3 §152, RP3, the owner's choice).

    The fourth resend this file makes, and `_resend_without_effort`'s kind: a
    different request, never the same one again. `fill()` is the thread
    translated again with `_NO_REASONING` in every turn that has no reasoning
    this model may be sent.

    AFTER A REFUSAL AND NOT BEFORE ONE, because nothing says beforehand which
    providers need it. `echoes_reasoning` says a provider takes its reasoning
    back, not that it requires it. Measured, one that requires it checks only
    the tool calls it is answering now, and its documentation says every
    turn. So a request that would have been taken is never changed.

    BELIEVED ONLY IF THE RESEND IS ACCEPTED, and then remembered (RP4). One
    refused for its reasoning again means the blanks were not the answer, so
    the FIRST refusal is raised. One refused for anything else raises THAT,
    chained: the reasoning may have been one of two things wrong. This is the
    innermost of the resends, so `_open_lowering` and `_resend_without_effort`
    each read a refusal of their own kind here and send again through it.

    With `echoes` off no turn carries reasoning and the flag is the user's
    (RO7), so the refusal is raised with the way out added (RP5).
    """
    create = client.chat.completions.create
    try:
        return create(**kwargs)
    except Exception as refusal:
        if not provider_errors.wants_reasoning(refusal):
            raise
        if not echoes:
            provider_errors.explain_missing_reasoning(refusal, provider_name)
            raise
        filled = kwargs["messages"][:1] + fill()
        if filled == kwargs["messages"]:
            # Every turn already carried some, so this is about something else.
            raise
        try:
            stream = create(**{**kwargs, "messages": filled})
        except Exception as failure:
            if provider_errors.wants_reasoning(failure):
                raise refusal from None
            raise failure from refusal
        # §126 (NR1), as `_resend_without_effort` has it: not yet a stream
        # that opened, so nothing is recorded on it.
        if _says_not_a_stream(getattr(stream, "response", None)):
            return stream
        _wants_every_reasoning.add((provider_name, model))
        _record_filled_reasoning(provider_name, model,
                                 "provider_accepted_filled_reasoning")
        logger.warning(
            "%s/%s refused a request because earlier turns in this thread "
            "came without reasoning (%s). Another model wrote them, or this "
            "one gave none. Sent again with a blank in its place, which it "
            "accepted, so this model is sent that from now on this session.",
            provider_name, model, provider_errors.describe(refusal))
        return stream


def _record_filled_reasoning(provider_name: str, model: str,
                             reason: str) -> None:
    """A research run's record of what it was sent in place of what it had."""
    _research_adjustment(provider_name, model, "reasoning_content", "absent",
                         "blank", reason)


def _resend_without_effort(client, provider_name: str, model: str,
                           kwargs: dict, thinking: dict, sampling: dict,
                           temperature, effort: Optional[str], refusal,
                           create=None):
    """Send an OpenAI-compatible request once more, without the reasoning
    effort a model refused, and return its stream (batch 258).

    THE SECOND RESEND THIS FILE MAKES, and it is CG10's kind, not a retry:
    the request was wrong for this model, and the second attempt is a
    different request. `effort: high` ships, and a model with no
    known `effort_levels` is assumed to take every level, so a local
    model that cannot reason was sent `reasoning_effort` on its first turn
    and refused it -- a local Ollama: `"llama3.2:3b" does not support
    thinking`, a 400 (measured). The owner chose to drop it and resend.

    BELIEVED ONLY IF THE RESEND IS ACCEPTED. `provider_errors.refuses_effort`
    matches widely, because no two servers word this alike; what makes
    that safe is here. A resend refused too means the effort was not the
    cause, so the FIRST refusal is raised -- it is about the request the
    user's settings made -- and nothing is recorded. A resend that fails
    the way a retry is for -- a timeout, a dropped connection, a 5xx, a
    429 -- answered nothing about the effort either way, so ITS error is
    raised, chained from the refusal, and the loop retries the call as it
    would any such failure; nothing is recorded (ROADMAP_v3 §118, ER1).
    Before, the refusal was raised in its place, a 400 that is never
    retried, so a timeout on the resend failed the turn. A resend whose
    stream opens is accepted, and that records the model as taking no
    effort for the life of the process (`_effort_levels`' cache): the same
    request without the effort was taken, right after it was refused with
    one, and a stream that drops later is the network's, not the model's
    (§118, ER2). effort_for drops the level from the next turn on and the
    picker stops offering one.

    `sampling` is rebuilt for no effort: on OPENAI the effort decides
    whether a temperature may be sent at all (`_sampling_kwargs`).

    `create` makes the request: the caller's, so that a model refusing its
    effort AND a turn without reasoning is answered on both (§152, RP3).
    """
    create = create or client.chat.completions.create
    resend = {key: value for key, value in kwargs.items()
              if key not in thinking and key not in sampling}
    resend.update(_sampling_kwargs(provider_name, model, temperature, None))
    try:
        stream = create(**resend)
    except Exception as failure:
        if provider_errors.is_transient(failure):
            raise failure from refusal
        raise refusal from None
    # ROADMAP_v3 §126 (NR1). An answer whose type says it is not an event
    # stream is not yet a stream that opened, so nothing is recorded on it;
    # the caller reads it, and refuses it if nothing came of it. A server
    # that streams under another type is sent the effort again next turn,
    # which is one refusal and one resend more, and no lost turn.
    if _says_not_a_stream(getattr(stream, "response", None)):
        return stream
    _effort_levels_cache[(provider_name, model)] = []
    _record_remembered_ceiling(provider_name, model, resend["max_completion_tokens"])
    _research_adjustment(provider_name, model, "effort", effort, None,
                         "provider_accepted_resend_without_effort")
    logger.warning(
        "%s/%s refused reasoning effort %r (%s). Sent again without it, "
        "which it accepted, so no effort is sent to this model again this "
        "session. To make that permanent, set effort_levels: [] for %r "
        "under models in config.yaml.",
        provider_name, model, effort, provider_errors.describe(refusal),
        model)
    return stream


def call_model_stream(
    client,
    provider_name: str,
    model: str,
    messages: list[dict],
    system_prompt: str,
    tool_schemas: list[dict],
    temperature: Optional[float] = None,
    effort: Optional[str] = None,
):
    """The one model call, for every provider. Yields StreamToken
    events: text_delta for incremental text, thinking_delta for
    incremental reasoning text where the provider sends any (§38 O2),
    final_response for the terminal ModelResponse with accumulated tool
    calls and usage.

    Four provider implementations — Anthropic typed events, Google
    chunked candidates, OpenAI-compatible index-accumulated tool-call
    fragments, and since ROADMAP_v3 §83 the ChatGPT plan's Responses events
    (_chatgpt_stream) — which must agree with each other about the
    ModelResponse they produce for the same inputs.

    There used to be a non-streaming `call_model()` beside this, and this
    docstring used to promise the two were identical. They were not: it
    set ModelResponse.raw and no streaming branch did, which is what a
    second implementation nobody runs accumulates (#38). It is gone, and
    with it `raw`; the only thing left to keep in step is the three
    branches below.

    D21 (usage-or-raise): if the provider is marked as supporting stream
    usage but the stream completes with zero usage, raise rather than
    silently reporting zero (which disables budget enforcement and §21's
    compaction trigger).
    """
    # Read once so every branch applies the same D21 usage-or-raise rule --
    # all three of them, since audit #40. This comment used to claim that in
    # its first sentence and take it back in the second ("the flag only gates
    # the Google and OpenAI-compatible branches"), which left the one
    # provider whose example config ships the flag `true` as the one provider
    # where setting it did nothing.
    entry = load_provider_data().get(provider_name, {})
    supports_stream_usage = entry.get("supports_stream_usage", False)
    # §44. Whether this OpenAI-compatible provider accepts its own
    # reasoning back on the next request. supports_stream_usage's
    # precedent: a per-provider fact that cannot be discovered and must not
    # be guessed, so it lives beside the endpoint it describes and defaults
    # to the conservative answer.
    echoes_reasoning = entry.get("echoes_reasoning", False)
    images = entry_accepts_images(entry)

    def translate(fill: bool = False,
                  filled_out: Optional[list] = None) -> list:
        return _messages_for_provider(
            provider_name, messages, model, echoes_reasoning,
            images=images, fill_reasoning=fill, filled_out=filled_out)

    # §152 (RP4). A model that took the blanks once this session is sent them
    # without being asked to refuse again.
    remembered_fill = (provider_name, model) in _wants_every_reasoning
    filled_any: list = []
    translated_messages = translate(
        fill=remembered_fill,
        filled_out=filled_any if remembered_fill else None)
    if filled_any:
        _record_filled_reasoning(provider_name, model,
                                 "remembered_filled_reasoning")
    sampling = _sampling_kwargs(provider_name, model, temperature, effort)
    thinking = _thinking_for_provider(provider_name, effort)

    if provider_name == "CHATGPT":
        # ROADMAP_v3 §83. `sampling` is always {} here: _sampling_kwargs
        # drops a temperature for this provider, which the route refuses.
        yield from _chatgpt_stream(
            client, model, translated_messages, system_prompt,
            _tools_for_provider(provider_name, tool_schemas), thinking,
            supports_stream_usage)
        return

    if provider_name == "ANTHROPIC":
        ceiling = ceiling_for(provider_name, model)
        stream_kwargs = dict(
            model=model,
            max_tokens=ceiling,
            system=system_prompt,
            messages=translated_messages,
            tools=_tools_for_provider(provider_name, tool_schemas),
        )
        stream_kwargs.update(sampling)
        stream_kwargs.update(thinking)

        # §127 (OC8). anthropic sends the request as its stream manager is
        # ENTERED, so the manager is entered through a stack the lower resend
        # can enter a second one on; the stack exits whichever was opened.
        with contextlib.ExitStack() as opened:
            def enter(kwargs):
                return _open_lowering(
                    lambda value: opened.enter_context(client.messages.stream(
                        **{**kwargs, "max_tokens": value})),
                    provider_name, model, ceiling)

            stream, ceiling = _open_leaving_out(
                enter, stream_kwargs, provider_name, model)
            # §38 O3. Iterating the STREAM rather than stream.text_stream,
            # because text_stream yields text deltas only and there is no
            # way to have both: `text_stream` is an instance attribute
            # built from the same underlying iterator in MessageStream's
            # __init__, so consuming one consumes the other.
            #
            # The SDK emits its own synthetic events beside the raw ones --
            # TextEvent(type="text", text=<delta>) and
            # ThinkingEvent(type="thinking", thinking=<delta>) -- which is
            # why this reads two attribute names rather than unpacking
            # content_block_delta by hand. Verified against the pinned
            # anthropic (0.116.0, and 2.1.0 since batch 234) rather than
            # assumed (D22), and pinned in tests/test_sdk_conformance.py.
            #
            # Every other event kind is ignored on purpose: `text` is the
            # accumulated answer read off get_final_message() below, not
            # off these deltas, so nothing here can change what this
            # branch returns.
            #
            # ROADMAP_v3 §126 (NR1, NR2). The manager has sent the request
            # by now, so the response is there before the first event, for
            # NR1's copy. And a stream that delivered no event at all is
            # named: get_final_message() raised a bare AssertionError for
            # it, whose whole description was "AssertionError".
            kept = _keep_what_is_read(getattr(stream, "response", None))
            events = 0
            for ev in stream:
                events += 1
                kind = getattr(ev, "type", None)
                if kind == "text":
                    yield StreamToken(text_delta=ev.text)
                elif kind == "thinking":
                    yield StreamToken(thinking_delta=ev.thinking)
            if not events:
                raise _no_reply(provider_name,
                                getattr(stream, "response", None), kept,
                                "event")
            final_msg = stream.get_final_message()
            text = "\n".join(
                b.text for b in final_msg.content if b.type == "text"
            )
            # ROADMAP_v3 §104 (OC1, OC5). The SDK builds a tool call's
            # input from PARTIAL JSON as it streams (jiter's partial mode),
            # so a call the ceiling cut arrives as a dict and not as an
            # error: a string cut short is dropped, and an array cut short
            # is kept as if it were whole -- measured on the pinned SDK,
            # `{"items": [1, 2, 3` becomes `{"items": [1, 2, 3]}`. Only the
            # LAST block can be the one cut, and it is refused as W4
            # refuses a cut string on the OpenAI-compatible wire: it is
            # answered with the error and never runs.
            cut = getattr(final_msg, "stop_reason", None) == "max_tokens"
            last = final_msg.content[-1] if final_msg.content else None
            calls = []
            for b in final_msg.content:
                if b.type != "tool_use":
                    continue
                if cut and b is last:
                    parse_error = _cut_arguments(b.name)
                    logger.warning("%s: %s (stop_reason='max_tokens')",
                                   b.name, parse_error)
                    calls.append(ToolCallRequest(
                        id=b.id, name=b.name, input={},
                        parse_error=parse_error))
                else:
                    calls.append(ToolCallRequest(
                        id=b.id, name=b.name, input=b.input))
            # §126 (NR3), and ROADMAP_v4 §179 (SF1, SF2) for a reply that
            # was stopped part way. `stop_details` is documented as null for
            # a refusal that maps to no category, and its two fields too.
            withheld = None
            if getattr(final_msg, "stop_reason", None) == _ANTHROPIC_REFUSAL:
                details = getattr(final_msg, "stop_details", None)
                withheld = _stopped_for(
                    _ANTHROPIC_REFUSAL, getattr(details, "category", None),
                    getattr(details, "explanation", None))
                if not calls and not text.strip():
                    raise _withheld(provider_name, "stop_reason", withheld)
            # model_dump() rather than a hand-built dict: what goes back on
            # the wire has to be what came off it, field for field, or the
            # signature does not verify. redacted_thinking is included for
            # the same reason -- it is opaque to us and meaningful to the
            # model, so dropping it would silently break a turn that had
            # one.
            #
            # §179 (SF1): not a block the refusal ended in. It may have been
            # cut before its signature, and one sent back unsigned is refused.
            thinking_blocks = [
                b.model_dump() for b in final_msg.content
                if b.type in ("thinking", "redacted_thinking")
                and not (withheld is not None and b is last)
            ]
            usage_obj = getattr(final_msg, "usage", None)
            # §97 (UF4, UF5). This SDK reports the cached part of the
            # prompt APART from `input_tokens`, so input is made the whole
            # prompt here, as every other branch's already is.
            cache_read = _token_count(usage_obj, "cache_read_input_tokens")
            cache_write = _token_count(usage_obj,
                                       "cache_creation_input_tokens")
            usage = {
                "input_tokens": _whole_prompt(
                    _token_count(usage_obj, "input_tokens"),
                    cache_read, cache_write),
                "output_tokens": _token_count(usage_obj, "output_tokens"),
                "cache_read_tokens": cache_read,
                "cache_write_tokens": cache_write,
            }

        # D21 parity with the other two branches (audit #40). This branch
        # used to be exempt on the reasoning that get_final_message() always
        # carries usage -- which is very likely right for anthropic==0.116.0,
        # and is exactly the kind of assumption D21 exists because nobody can
        # verify from inside. The getattr defaults that used to be above were
        # the softened form D21's own note forbids, so on the DEFAULT
        # provider an SDK field rename would have zeroed the budget silently,
        # disabling both the budget stop condition and §21's compaction
        # trigger. That is the mcp v1->v2 failure mode, and #35 is this
        # file's live example of it.
        #
        # Honouring the flag rather than always raising keeps it meaning ONE
        # thing on all three providers, which is the coherence #40 is about;
        # providers.json.example ships it true for ANTHROPIC, so the default
        # posture is the checked one, and a proxy that genuinely omits usage
        # can still opt out instead of being unable to run.
        #
        # Batch 147: the rule itself, and the coercion that makes `usage`
        # two ints, are in `_stream_usage` -- one copy for three branches
        # that carried three.
        usage, unreported = _stream_usage(provider_name, usage,
                                          supports_stream_usage)

        yield StreamToken(final_response=ModelResponse(
            text=text, tool_calls=calls, usage=usage,
            usage_unreported=unreported,
            thinking=_thinking_record(provider_name, model, thinking_blocks),
            finish_reason=(CONTENT_STOP if withheld is not None
                           else OUTPUT_CEILING if cut else None),
            refusal=withheld,
            ceiling=ceiling,
        ))
        return

    if provider_name == "GOOGLE":
        from google.genai import types as genai_types
        ceiling = ceiling_for(provider_name, model)
        genai_config_kwargs = dict(
            system_instruction=system_prompt,
            tools=_tools_for_provider(provider_name, tool_schemas),
            max_output_tokens=ceiling,
        )
        genai_config_kwargs.update(sampling)
        genai_config_kwargs.update(thinking)

        text_parts = []
        calls = []
        # §82 (GS2). One block per function call, read off the part that
        # carried the call: Gemini 3 refuses the next request unless each
        # call goes back with the signature it came with.
        signatures = []
        # None rather than 0: "not reported" has to stay distinguishable
        # from "reported as zero" until D21 has looked at it, or the
        # partial-report case the widened rule exists for arrives here
        # already coerced and indistinguishable (batch 147).
        usage = {"input_tokens": None, "output_tokens": None}
        # The provider's own fields, kept apart until the stream ends:
        # OUTPUT IS TWO OF THEM (§97, UF2). `candidates_token_count` leaves
        # the model's thoughts out -- the SDK's own `total_token_count` is
        # documented as prompt + candidates + tool-use prompt + thoughts --
        # and thoughts are generated and billed as output, so the rate and
        # `billed` read short by them on a thinking model until this batch.
        google_counts = dict.fromkeys(_GOOGLE_COUNTS)
        google_finish = None
        google_said = None
        # ROADMAP_v3 §126 (NR2, NR3). Whether any chunk carried a candidate,
        # the first chunk's HTTP record for the error, and a prompt block.
        # The rule reads candidates and not the content type: google-genai
        # hands headers over only on a parsed chunk, and the real API's
        # stream header was not measured here, so a rule that read it
        # would be a guess every Google call depended on.
        candidates_seen = False
        first_http = None
        blocked = None

        # ROADMAP_v3 §118 (SC1). The SDK's generator, kept so it is closed
        # in the `finally` below however the loop ends, rather than left to
        # be released when the last reference to it goes. google-genai
        # never closes the response itself; closing its generator unwinds
        # the one holding it, which is what releases the connection
        # (measured: 0.1 s after a stop against a local server).
        #
        # §127 (OC8). Primed, so the request is made, and a refused ceiling
        # sent lower, before the loop below reads anything.
        chunks, ceiling = _open_lowering(
            lambda value: _Primed(client.models.generate_content_stream(
                model=model,
                contents=translated_messages,
                config=genai_types.GenerateContentConfig(
                    **{**genai_config_kwargs, "max_output_tokens": value}),
            )),
            provider_name, model, ceiling)
        try:
            for chunk in chunks:
                if first_http is None:
                    first_http = getattr(chunk, "sdk_http_response", None)
                if chunk.candidates:
                    candidates_seen = True
                feedback = getattr(chunk, "prompt_feedback", None)
                if _google_block(feedback) is not None:
                    blocked = feedback
                candidate = chunk.candidates[0] if chunk.candidates else None
                # ROADMAP_v3 §104 (OC1). The last chunk to carry one says how
                # the reply ended; getattr for the bare namespaces the stream
                # tests build candidates from.
                ended = getattr(candidate, "finish_reason", None)
                if ended is not None:
                    google_finish = ended
                    google_said = getattr(candidate, "finish_message", None)
                content = candidate.content if candidate else None
                # `or []`: Content.parts is Optional on the pinned type, and a
                # chunk can carry a content with no parts at all.
                parts = (content.parts if content else None) or []
                for p in parts:
                    if p.text is not None:
                        text_parts.append(p.text)
                        yield StreamToken(text_delta=p.text)
                    if p.function_call is not None:
                        fc = p.function_call
                        call_id = fc.id or str(uuid4())
                        calls.append(ToolCallRequest(
                            id=call_id,
                            name=fc.name,
                            input=fc.args or {},
                        ))
                        # getattr: the field is on every pinned Part
                        # (test_sdk_conformance asks the real one), but not on
                        # the bare namespaces the stream tests build parts from.
                        signatures.append(_google_signature_block(
                            call_id, getattr(p, "thought_signature", None)))
                # PER FIELD, and only when the field was reported. The
                # guard used to be `if usage_meta:` -- which passes for a bare
                # instance, because every field is Optional and the object is
                # truthy anyway -- and then overwrote both counts with
                # whatever it found, None included. A chunk that carries
                # usage_metadata without a count now leaves an earlier chunk's
                # figure alone: reported beats unreported whatever the order,
                # which is the only rule that does not depend on which chunk
                # the provider chose to put the totals on.
                usage_meta = getattr(chunk, "usage_metadata", None)
                if usage_meta is not None:
                    for attribute in _GOOGLE_COUNTS:
                        reported = _token_count(usage_meta, attribute)
                        if reported is not None:
                            google_counts[attribute] = reported
        finally:
            _close_quietly(chunks)

        # §126, above D21 for the OpenAI-compatible branch's reason. A
        # blocked prompt comes back with no candidate, so it is read first:
        # its reason says more than "nothing came back".
        empty = not calls and not "".join(text_parts).strip()
        # ROADMAP_v4 §179 (SF1): kept for a reply that was not empty too.
        withheld = None
        if blocked is not None:
            withheld = _stopped_for(
                _google_block(blocked),
                said=getattr(blocked, "block_reason_message", None))
        elif _google_refused(google_finish):
            withheld = _stopped_for(google_finish, said=google_said)
        if blocked is not None and empty:
            raise _withheld(provider_name, "prompt block_reason", withheld)
        if not candidates_seen:
            media = _media_type(getattr(first_http, "headers", None))
            if media is not None and media != EVENT_STREAM:
                raise _not_a_stream(provider_name, None, media,
                                    getattr(first_http, "body", None))
            raise _nothing_streamed(provider_name, None, "candidate")
        if withheld is not None and empty:
            raise _withheld(provider_name, "finish_reason", withheld)

        # §97 (UF2, UF4). Each field kept per its own last report above,
        # then combined once: thoughts join the candidates in output
        # (`_sum_reported`, so neither alone being absent zeroes the other),
        # and the cached content is a cache read that `prompt_token_count`
        # already includes, so UF5 adds nothing to input on this branch.
        usage["input_tokens"] = google_counts["prompt_token_count"]
        usage["output_tokens"] = _sum_reported(
            google_counts["candidates_token_count"],
            google_counts["thoughts_token_count"])
        usage["cache_read_tokens"] = google_counts["cached_content_token_count"]

        # D21, in the one place all three branches read it (batch 147).
        # This is the branch the nullable-field defect was found in: the
        # pinned google-genai declares every usage field Optional[int], so
        # `usage` could leave here holding None and the raise could not
        # fire -- `None != 0`.
        usage, unreported = _stream_usage(provider_name, usage,
                                          supports_stream_usage)

        yield StreamToken(final_response=ModelResponse(
            text="".join(text_parts), tool_calls=calls, usage=usage,
            usage_unreported=unreported,
            thinking=_thinking_record(provider_name, model, signatures),
            finish_reason=(CONTENT_STOP if withheld is not None
                           else OUTPUT_CEILING if _google_cut(google_finish)
                           else None),
            refusal=withheld,
            ceiling=ceiling,
        ))
        return

    # OpenAI-compatible path (supports_stream_usage already read above)
    full_messages = [{"role": "system", "content": system_prompt}] + translated_messages
    ceiling = ceiling_for(provider_name, model)
    openai_kwargs = dict(
        model=model,
        messages=full_messages,
        max_completion_tokens=ceiling,
        tools=_tools_for_provider(provider_name, tool_schemas),
        stream=True,
    )
    openai_kwargs.update(sampling)
    openai_kwargs.update(thinking)
    if supports_stream_usage:
        openai_kwargs["stream_options"] = {"include_usage": True}

    text_parts = []
    reasoning_parts = []
    tool_fragments: dict[int, dict] = {}
    # None, for the reason the Google branch states: D21 cannot tell an
    # unreported count from a zero one once it has been coerced.
    usage = {"input_tokens": None, "output_tokens": None}

    def create(**kwargs):
        return _create_filling_reasoning(
            client, provider_name, model, bool(echoes_reasoning),
            lambda: translate(fill=True), kwargs)

    finish_reason = None
    try:
        # §127 (OC8): a model that refuses the ceiling is sent a lower one,
        # before the effort is asked about; the effort resend below sends
        # the ceiling this call began with.
        stream, ceiling = _open_lowering(
            lambda value: create(
                **{**openai_kwargs, "max_completion_tokens": value}),
            provider_name, model, ceiling)
    except Exception as refusal:
        # ROADMAP_v4 §179 (SF5). Before the effort is asked about: a policy
        # sentence may well say "reasoning", and the same content sent again
        # without an effort is declined again.
        declined = _content_refusal(refusal)
        if declined is not None:
            raise _withheld(provider_name, "error code", declined) from refusal
        if not (thinking and provider_errors.refuses_effort(refusal)):
            # Batch 258: a page-not-found names the address, not a model.
            provider_errors.explain_route_miss(refusal)
            raise
        stream = _resend_without_effort(
            client, provider_name, model, openai_kwargs, thinking, sampling,
            temperature, effort, refusal, create=create)
    # ROADMAP_v3 §118 (SC1). CLOSED HERE, however the loop below ends: a
    # stop closes this generator at a yield, an error leaves it, and a
    # stream read to the end is closed already. The SDK's `Stream` keeps a
    # reference to itself through its iterator, so dropping it does not
    # release the response: measured against a local server, a stop left
    # the server writing the whole answer, ten seconds of it, until a
    # garbage collection happened to run. The resend's stream is this
    # one too. `getattr` for the ChatGPT branch's reason: a stand-in
    # stream need not have `close`.
    chunks = 0
    # ROADMAP_v4 §179 (SF5). What an error inside the open stream said, when
    # it was the provider declining the content.
    withheld = None
    # ROADMAP_v3 §126 (NR1). The SDK reads the body as events whatever its
    # content type says, so a body that says it is not a stream is copied as
    # it is read, for the error should nothing come of it.
    kept = _keep_what_is_read(getattr(stream, "response", None))
    try:
        for chunk in stream:
            chunks += 1
            if chunk.choices:
                # W4 (#37): free -- chunk.choices[0] is already read here. The
                # provider sets this on the last content chunk, and `or
                # finish_reason` keeps it once seen because the usage chunk
                # that follows carries none. getattr because a chunk is only
                # required to have `delta`.
                choice = chunk.choices[0]
                finish_reason = getattr(choice, "finish_reason", None) or finish_reason
                delta = choice.delta
                # §38 O3. Reasoning text, where the provider sends any. There
                # is no standard field: DeepSeek, Qwen and Z.AI use
                # `reasoning_content`, OpenRouter and Groq use `reasoning`,
                # and OpenAI's own endpoint sends neither. openai's ChoiceDelta
                # is extra="allow" (pinned in test_sdk_conformance.py), so an
                # unknown-to-the-SDK field arrives as a real attribute.
                #
                # NEVER appended to text_parts: reasoning is not the answer,
                # and folding it in would change every ModelResponse this
                # branch returns and put reasoning into the thread as though
                # the model had said it. It is accumulated SEPARATELY instead
                # (batch 44), into ModelResponse.thinking, where it is kept as
                # this provider's own field name rather than as prose -- an
                # echo back on the wire has to spell it the way the provider
                # spelled it.
                reasoning = (getattr(delta, "reasoning_content", None)
                             or getattr(delta, "reasoning", None))
                if isinstance(reasoning, str) and reasoning:
                    reasoning_parts.append(reasoning)
                    yield StreamToken(thinking_delta=reasoning)
                # Answer text closes the thinking span, so yield it last
                # when a single delta carries both fragments (#372).
                if delta.content:
                    text_parts.append(delta.content)
                    yield StreamToken(text_delta=delta.content)
                if delta.tool_calls:
                    for tc_delta in delta.tool_calls:
                        idx = tc_delta.index
                        if idx not in tool_fragments:
                            tool_fragments[idx] = {
                                "id": "", "name_parts": [], "arguments_parts": [],
                            }
                        if tc_delta.id:
                            tool_fragments[idx]["id"] = tc_delta.id
                        # Accumulate name like arguments: some v1-compatible
                        # providers split function.name across deltas, so a
                        # last-write-wins assignment would corrupt the name.
                        if tc_delta.function and tc_delta.function.name:
                            tool_fragments[idx]["name_parts"].append(
                                tc_delta.function.name
                            )
                        if tc_delta.function and tc_delta.function.arguments:
                            tool_fragments[idx]["arguments_parts"].append(
                                tc_delta.function.arguments
                            )
            # Per field and only when reported -- the Google branch's shape,
            # for its reason, and because `CompletionUsage` is parsed by the
            # SDK's construct() and so can hold None against an `int`
            # annotation (batch 147).
            usage_obj = getattr(chunk, "usage", None)
            if usage_obj is not None:
                for key, attribute in (("input_tokens", "prompt_tokens"),
                                       ("output_tokens", "completion_tokens")):
                    reported = _token_count(usage_obj, attribute)
                    if reported is not None:
                        usage[key] = reported
                # §97 (UF4). Part of `prompt_tokens` already on this API, so
                # UF5 adds nothing here. A provider that spells its cache
                # counts some other way reports none, and /usage says so.
                _record_cache_usage(
                    usage, getattr(usage_obj, "prompt_tokens_details", None))
    except Exception as exc:
        withheld = _content_refusal(exc)
        if withheld is None:
            raise
    finally:
        _close_quietly(stream)

    # ROADMAP_v3 §126. ABOVE D21, so a stream that brought back nothing is
    # named as that rather than as missing usage, which is the error D21
    # gave it under `supports_stream_usage` and the only one it ever got.
    if not chunks and withheld is None:
        raise _no_reply(provider_name, getattr(stream, "response", None),
                        kept, "chunk")
    declined_by_error = withheld is not None
    if finish_reason == _OPENAI_REFUSAL and withheld is None:
        withheld = _stopped_for(_OPENAI_REFUSAL)
    if (withheld is not None and not tool_fragments
            and not "".join(text_parts).strip()):
        raise _withheld(
            provider_name,
            "error code" if declined_by_error else "finish_reason", withheld)

    # D21: if the provider is marked as supporting stream usage but we
    # got no usable usage, the stream was likely interrupted before the
    # final usage chunk arrived. Raise rather than silently reporting zero.
    # One copy for three branches since batch 147.
    # §179 (SF5): a stream an error ended sends no usage chunk, and that is
    # not the missing count D21 is about.
    usage, unreported = _stream_usage(
        provider_name, usage,
        supports_stream_usage and not declined_by_error)

    calls = []
    for idx in sorted(tool_fragments):
        frag = tool_fragments[idx]
        name = "".join(frag["name_parts"])
        parsed, parse_error = _tool_arguments(
            "".join(frag["arguments_parts"]), name, finish_reason)
        if parse_error is not None:
            logger.warning(
                "%s: %s (finish_reason=%r)", name, parse_error, finish_reason)
        calls.append(ToolCallRequest(
            # `or str(uuid4())` for the Google branch's reason, which this
            # one was missing (batch 76). The fragment's id starts as ""
            # and is filled only if some delta carries one, so a provider
            # that streams parallel calls without ids hands back two
            # requests that are EQUAL on the field everything downstream
            # pairs by: the batch's own bookkeeping, `_spawn_threads` in
            # the TUI, and `parent_call_id` in storage. The generated id
            # is what goes back on the wire too, on BOTH halves of the
            # pair -- `add_assistant_message` persists the call and
            # `add_tool_result` answers it, so the two agree by
            # construction, which is all M4/D20 pairing needs. That is
            # also why "" was not the safer answer: a provider that
            # validates `tool_call_id` at all rejects an empty one.
            id=frag["id"] or str(uuid4()),
            name=name, input=parsed, parse_error=parse_error,
        ))

    # ONE block, not one per delta. There is no block structure on this
    # wire -- reasoning arrives as a flat string of deltas -- so the record
    # is the concatenation under the field name the request would use to
    # send it back. `type` names the shape for _messages_for_provider;
    # nothing about it is the provider's, which is why it is spelled after
    # the field rather than after Anthropic's "thinking".
    reasoning_blocks = ([{"type": "reasoning_content",
                          "text": "".join(reasoning_parts)}]
                        if reasoning_parts else [])

    yield StreamToken(final_response=ModelResponse(
        text="".join(text_parts), tool_calls=calls, usage=usage,
        usage_unreported=unreported,
        thinking=_thinking_record(provider_name, model, reasoning_blocks),
        finish_reason=(CONTENT_STOP if withheld is not None
                       else OUTPUT_CEILING if finish_reason == OUTPUT_CEILING
                       else None),
        refusal=withheld,
        ceiling=ceiling,
    ))


# ===========================================================================
# ---- Embeddings (ROADMAP_v2 §45, SQ2/SQ7) ---------------------------------
# ===========================================================================
#
# §33's rule is that this file is where a model call lives, and an
# embedding is a model call. It shares `api_initialization` and its client
# cache with the chat path, so an embedder on a provider already in use
# costs no second client.
#
# WHAT THIS DELIBERATELY DOES NOT SHARE. No streaming, no tool
# translation, no `effort`, no context-window check, and no entry in
# `ModelResponse`: none of those mean anything for a call that takes
# strings and returns vectors. `EmbeddingResult` is its own small shape
# for the same reason ToolCallRequest is -- widening ModelResponse with
# three fields that are null on every chat turn is how a response object
# stops describing anything.


class EmbeddingError(RuntimeError):
    """An embedding call that could not produce usable vectors.

    ITS OWN TYPE, so §45's scoring stage can catch exactly this and fall
    back to the model's own similarity (SQ10) without also swallowing a
    programming error from inside its own chunker. The message names the
    provider and the model, because the two most common causes -- a
    provider with no embeddings endpoint, and a chat model slug passed to
    one -- are both fixed by changing one of those two words.
    """


@dataclass
class EmbeddingResult:
    """Vectors for the texts that were sent, in the order they were sent.

    `usage` mirrors ModelResponse's shape but carries input tokens only:
    an embedding call produces no output tokens, and reporting a zero
    under a key that means something elsewhere would put embedding spend
    into a total that is documented as billed input+output of model calls.
    §45 counts it separately and says so.
    """

    vectors: list = field(default_factory=list)
    model: str = ""
    provider_name: str = ""
    usage: dict = field(default_factory=lambda: {"input_tokens": 0})

    @property
    def dimension(self) -> int:
        return len(self.vectors[0]) if self.vectors else 0


# Providers with no embeddings endpoint at all, where the failure is worth
# naming rather than surfacing as a 404 from inside a research run.
#
# ANTHROPIC IS NOT AN OVERSIGHT. There is no Anthropic embeddings API; the
# recommended route is a third-party embedder, which this harness reaches
# as its own provider entry. OPENROUTER proxies chat completions only.
# CHATGPT is the plan, which answers on the Responses API and nothing else
# (ROADMAP_v3 §83, CG3).
#
# INCOMPLETE ON PURPOSE, and safe when incomplete -- the same posture as
# MODELS_REJECTING_SAMPLING_PARAMS. An unlisted provider that turns out to
# have no endpoint fails loudly on the probe `/embedder` runs at selection
# time, which is a measurement rather than a guess and is why there is no
# `supports_embeddings` table to keep in step with the world.
PROVIDERS_WITHOUT_EMBEDDINGS = frozenset({"ANTHROPIC", "OPENROUTER", "CHATGPT"})


def _origin(url) -> str | None:
    try:
        parsed = urlsplit(str(url))
        host, port = parsed.hostname, parsed.port
    except ValueError:
        return None
    if not host or parsed.scheme not in ("http", "https"):
        return None
    authority = f"[{host}]" if ":" in host else host
    if port is not None and port != (443 if parsed.scheme == "https" else 80):
        authority += f":{port}"
    return f"{parsed.scheme}://{authority}"


def _client_embedding_origin(client) -> str | None:
    # OpenAI-compatible clients expose base_url. Google keeps the resolved
    # URL on its HTTP options, after applying SDK and environment defaults.
    options = getattr(getattr(client, "_api_client", None), "_http_options", None)
    return _origin(getattr(client, "base_url", None) or getattr(options, "base_url", None))


def embedding_origin(provider_name: str) -> str | None:
    """The configured embedding recipient, without URL credentials or paths."""
    client = _client_cache.get(provider_name)
    if client is not None:
        return _client_embedding_origin(client)
    try:
        entry = load_provider_data().get(provider_name) or {}
    except (OSError, ValueError):
        return None
    if entry.get("is_v1_compatible", False):
        url = entry.get("API_URL")
    elif provider_name == "GOOGLE" and entry:
        if any(os.environ.get(key, "").lower() in ("1", "true") for key in (
            "GOOGLE_GENAI_USE_VERTEXAI", "GOOGLE_GENAI_USE_ENTERPRISE",
        )):
            # The SDK chooses a region for the enterprise route.
            return None
        else:
            url = os.environ.get("GOOGLE_GEMINI_BASE_URL") or "https://generativelanguage.googleapis.com/"
    else:
        return None
    return _origin(url)


def embed_texts(provider_name: str, model: str, texts,
                *, prefix: str = "", task_type: str = "",
                expected_origin: str | None = None) -> EmbeddingResult:
    """Embed `texts` with `model` on `provider_name`.

    `prefix` is prepended to every text in this call. Asymmetric embedders
    -- e5's `"query: "` / `"passage: "`, BGE's instruction prefix -- score
    materially worse without it and produce no error at all, so it is
    configuration rather than something inferred from a model slug.
    `task_type` is Google's equivalent (`RETRIEVAL_QUERY` /
    `RETRIEVAL_DOCUMENT`) and is ignored elsewhere.

    Raises EmbeddingError, never a provider exception: the caller's whole
    contract (SQ10) is to degrade to a documented fallback, and it cannot
    do that against an exception type that differs per SDK.
    """
    items = [f"{prefix}{text}" for text in texts]
    if not items:
        return EmbeddingResult(model=model, provider_name=provider_name)

    if provider_name in PROVIDERS_WITHOUT_EMBEDDINGS:
        raise EmbeddingError(
            f"{provider_name} has no embeddings endpoint. Configure an "
            f"embedder on a provider that does -- /embedder <PROVIDER> "
            f"<model> -- or leave it unset to score similarity with the "
            f"grounding model itself."
        )

    try:
        client = api_initialization(provider_name)
    except ValueError as exc:
        raise EmbeddingError(str(exc)) from exc

    if expected_origin is not None and _client_embedding_origin(client) != expected_origin:
        raise EmbeddingError("The embedder origin changed before sending claims. Run the comparison again.")
    try:
        if provider_name == "GOOGLE":
            vectors, tokens = _embed_google(client, model, items, task_type)
        else:
            vectors, tokens = _embed_openai_compatible(client, model, items)
    except EmbeddingError:
        raise
    except Exception as exc:
        raise EmbeddingError(
            f"{provider_name} embeddings call failed for model {model!r}: "
            f"{type(exc).__name__}: {exc}"
        ) from exc

    _check_vectors(provider_name, model, vectors, len(items))
    return EmbeddingResult(
        vectors=vectors, model=model, provider_name=provider_name,
        usage={"input_tokens": tokens},
    )


def _embed_openai_compatible(client, model, items):
    """`/v1/embeddings`, which is what every is_v1_compatible provider
    exposes if it exposes embeddings at all.

    SORTED BY INDEX rather than trusted in arrival order. The response
    carries an explicit `index` per item precisely because the order is
    not guaranteed, and a silently permuted batch pairs every claim with
    another claim's vector -- a wrong number with no symptom, which is the
    failure this whole section exists to stop producing.
    """
    response = client.embeddings.create(model=model, input=items)
    data = sorted(response.data, key=lambda item: getattr(item, "index", 0))
    vectors = [list(item.embedding) for item in data]
    usage = getattr(response, "usage", None)
    return vectors, int(getattr(usage, "prompt_tokens", 0) or 0)


def _embed_google(client, model, items, task_type):
    """google-genai's `embed_content`, which takes the batch as
    `contents` and returns `embeddings[].values`.

    The config object is built ONLY when a task type was given, and
    through getattr rather than a direct import of the types module: a
    pinned SDK that does not carry EmbedContentConfig would otherwise turn
    an optional tuning parameter into an import error on every Google
    embedding call. D22's rule -- check the dependency's real shape, do
    not assume it.
    """
    kwargs = {"model": model, "contents": items}
    if task_type:
        from google.genai import types as genai_types
        config_cls = getattr(genai_types, "EmbedContentConfig", None)
        if config_cls is not None:
            kwargs["config"] = config_cls(task_type=task_type)
        else:
            logger.warning(
                "Ignoring embedder task_type=%r: the installed google-genai "
                "has no EmbedContentConfig.", task_type)

    response = client.models.embed_content(**kwargs)
    vectors = [list(item.values) for item in (response.embeddings or [])]
    # google-genai reports embedding token usage inconsistently across
    # releases; absent is reported as zero rather than guessed at.
    metadata = getattr(response, "metadata", None)
    return vectors, int(getattr(metadata, "billable_character_count", 0) or 0)


def _check_vectors(provider_name, model, vectors, expected) -> None:
    """Four ways a successful response is still unusable.

    The first three produce a WRONG NUMBER rather than an error downstream:
    a short batch pairs texts with the wrong vectors, a ragged batch makes
    cosine compare different spaces, and an empty vector makes every
    cosine zero -- which reads as "no source supports this claim" and is
    indistinguishable from a real finding.

    The fourth (batch 219, #218) is a component that is not a finite
    number. A string or None raised TypeError in `l2_normalize`, outside
    every handler, and flipped a run that had already grounded and scored
    to `status='failed'`; a NaN or an infinity raised nothing and scored
    NaN, the wrong-number class again. As an EmbeddingError it takes the
    path every other unusable response takes: the scorer gives up for the
    run and the stage falls back, with the cause in the trace.
    """
    if len(vectors) != expected:
        raise EmbeddingError(
            f"{provider_name} returned {len(vectors)} embedding(s) for "
            f"{expected} input(s) with model {model!r}.")
    if not all(isinstance(v, (list, tuple))
               and all(_is_finite_number(c) for c in v) for v in vectors):
        raise EmbeddingError(
            f"{provider_name} returned an embedding whose components are not "
            f"all finite numbers for model {model!r}.")
    dimensions = {len(v) for v in vectors}
    if len(dimensions) > 1:
        raise EmbeddingError(
            f"{provider_name} returned embeddings of differing dimensions "
            f"{sorted(dimensions)} for model {model!r}.")
    if dimensions == {0}:
        raise EmbeddingError(
            f"{provider_name} returned empty embeddings for model "
            f"{model!r}.")


def _is_finite_number(component) -> bool:
    """An int or a float, not a bool, and not NaN or an infinity."""
    return (isinstance(component, (int, float))
            and not isinstance(component, bool)
            and math.isfinite(component))
