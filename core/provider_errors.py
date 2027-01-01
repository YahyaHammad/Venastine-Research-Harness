"""
core/provider_errors.py

Which provider failures are worth another attempt, how long to wait before
it, and the one line that describes a failure (batch 91).

WHY THIS IS NOT IN core/client.py. AGENTS.md's ownership table gives
client.py one call and provider format translation, and says in so many
words that it does not own retry. The loop owns the attempt; this module
answers the two questions the attempt asks -- "is this one worth another
try?" and "how long do I wait?" -- and holds no state of its own.

WHY NO SDK IS IMPORTED, HERE OR AT CALL TIME. core/client.py imports each SDK
lazily inside api_initialization, so a harness configured for one provider
never loads the other two -- and the suite installs FAKE openai, anthropic,
google.genai and httpx modules before any test imports anything (the root
conftest). An isinstance check against a real SDK class would load what
client.py deliberately does not, and under test would be comparing against
a fake. So an exception is read by the class names in its MRO and by the
attributes the SDKs themselves define: `status_code` (openai / anthropic
APIStatusError), an int `code` (google.genai errors.APIError), `body` (the
error object an already-open stream carried) and `response.headers`.

WHAT COUNTS AS TRANSIENT (owner decision, batch 91):

  * a connection failure or a timeout -- openai / anthropic
    APIConnectionError and APITimeoutError, an httpx transport error raised
    raw while a stream is being read (and by google-genai, whose transport
    httpx is since 2.x), a requests ConnectionError / Timeout (google-auth's
    token refresh; google-genai 1.0's transport), and the builtin ConnectionError /
    TimeoutError;
  * HTTP 408, 409, 429 and any 5xx -- the statuses the openai and anthropic
    SDKs retry for themselves before a stream opens, when they are let to
    (since ROADMAP_v3 §102 they are not: see below);
  * an error event inside a stream that had ALREADY opened with 200. The
    openai SDK raises its base APIError for it, with no status at all;
    anthropic raises APIStatusError carrying the 200 the stream opened with.
    Neither SDK retries it, and that is the gap this module exists for:
    OpenRouter delivered "The service is temporarily unavailable" and
    "Upstream idle timeout exceeded" exactly this way. Retried unless the
    error object itself names a 4xx code or a permanent error type.

Everything else is NOT: a bad request, an auth failure or an unknown model
fails identically on every attempt, and a harness error -- D21's
RuntimeError, a ValueError from message translation -- is a bug, not
weather, and retrying it would only delay the traceback.

A NETWORK-LIMIT REFUSAL IS NEVER TRANSIENT, AND IT IS FOUND IN THE CHAIN
(ROADMAP_v3 §53, batch 239). The provider meter refuses inside the SDK's
own HTTP client, and the SDKs do not agree on what that looks like from
here: openai and google-genai raise the refusal itself, while anthropic
wraps it -- measured -- as `APIConnectionError("Connection error.")`, its
cause the refusal, after two retries of its own that the meter refuses at
zero bytes. Read at the top only, that is a connection failure, retried
twice more here with a wait, and then described as "Connection error.",
which says nothing true. So both questions this module answers walk
`__cause__` / `__context__` first: a refusal anywhere in the chain is not
worth another attempt, and its own sentence is the description.

THE ONLY RETRY (ROADMAP_v3 §102, MW1). Every client is built with
`max_retries=0` since batch 284, so the attempt loop in `core/loop.py` is
the one place a model call is sent again, and every retry it makes is a
WARNING a person can see. Measured on main before it: the SDKs' two
retries sat inside each of the loop's three attempts, so a stalled
endpoint took nine requests for one call -- plus three for each metadata
lookup in front of it -- and the SDKs logged theirs at INFO, which reaches
the log file and never a screen. What the SDKs read and this module did
not is read here now, from the pinned openai 3.45.0 and anthropic 2.5.0:
a server's `x-should-retry: true|false`, which they obey before looking
at the status, and `retry-after-ms`, which they prefer to `retry-after`.
Their retried statuses were already this module's set.
"""

import json
import math
import re
from random import random
from time import sleep
from typing import Optional
from urllib.parse import urlsplit, urlunsplit

#: Beside any 5xx. The same set the openai and anthropic SDKs retry.
RETRYABLE_STATUSES = frozenset({408, 409, 429})

#: A server's retry-after is honoured up to this, as the SDKs do.
RETRY_AFTER_CAP_S = 60.0

#: Up to a quarter of the delay either way, so parallel siblings that failed
#: together -- three children of one spawn batch, which is the case that
#: prompted this -- do not all come back in the same instant.
JITTER = 0.25

#: A transcript line, not a traceback. Long enough for a provider's own
#: sentence and the error object google-genai folds into its message.
DESCRIBE_LIMIT = 500

#: The words `explain_route_miss` adds before the address (batch 258), and
#: how it knows an exception already carries them -- the lookup and the
#: call can both reach the same one, and saying it twice says nothing more.
ROUTE_MISS_MARK = "nothing answers at"

_CONNECTION_NAMES = frozenset({
    "APIConnectionError", "APITimeoutError",   # openai, anthropic
    "TransportError", "TimeoutException",      # httpx: raw mid-stream; google-genai
    "ConnectionError", "Timeout",              # requests (google-auth); builtin
    "ChunkedEncodingError",                    # requests, a body cut off mid-read
    "TimeoutError",                            # builtin
})

#: Error types an open stream's error object can name. Listed in both
#: directions rather than inferred from a suffix: openai's "server_error" and
#: anthropic's "invalid_request_error" share one.
_TRANSIENT_TYPES = frozenset({
    "overloaded_error", "api_error", "rate_limit_error", "server_error",
})
_PERMANENT_TYPES = frozenset({
    "invalid_request_error", "authentication_error", "permission_error",
    "not_found_error", "request_too_large",
})

#: A 200 that failed schema validation is a mismatch between the SDK and the
#: response, and it will be the same response next time.
_NEVER_TRANSIENT_NAMES = frozenset({"APIResponseValidationError"})


def _names(exc: BaseException) -> set:
    return {cls.__name__ for cls in type(exc).__mro__}


#: By NAME, for the reason above: this module imports nothing of the
#: harness's tools either, and the class lives in `tools/builtin/_net_common`.
_REFUSAL_NAME = "NetworkLimitReached"


def network_refusal(exc: BaseException) -> Optional[BaseException]:
    """The network-limit refusal in `exc`'s chain, or None (§53).

    Bounded, because a chain can be a cycle: an exception raised while
    handling itself is its own `__context__`.
    """
    seen: set = set()
    current: Optional[BaseException] = exc
    while current is not None and id(current) not in seen:
        if _REFUSAL_NAME in _names(current):
            return current
        seen.add(id(current))
        current = current.__cause__ or current.__context__
    return None


def _as_status(value) -> Optional[int]:
    if isinstance(value, str) and value.isdigit():
        value = int(value)
    if isinstance(value, int) and not isinstance(value, bool) \
            and 100 <= value < 600:
        return value
    return None


def _retryable_status(status: int) -> bool:
    return status in RETRYABLE_STATUSES or status >= 500


def _status(exc: BaseException, names: set) -> Optional[int]:
    """The HTTP status an exception carries, or None.

    `code` is read only on something named APIError, because google-genai
    is the one SDK that spells its status that way and the attribute name is
    far too common to trust anywhere else.
    """
    status = _as_status(getattr(exc, "status_code", None))
    if status is None and "APIError" in names:
        status = _as_status(getattr(exc, "code", None))
    return status


def _body_verdict(body) -> Optional[bool]:
    """What an open stream's error object says, or None when it is silent.

    openai hands over the error object itself (`data["error"]`); anthropic
    hands over the whole event (`{"type": "error", "error": {...}}`), so the
    nested object is preferred when there is one.
    """
    if not isinstance(body, dict):
        return None
    error = body["error"] if isinstance(body.get("error"), dict) else body
    status = _as_status(error.get("code"))
    if status is not None:
        return _retryable_status(status)
    kind = error.get("type")
    if kind in _TRANSIENT_TYPES:
        return True
    if kind in _PERMANENT_TYPES:
        return False
    return None


def _headers(exc: BaseException):
    """The headers of the response a failure carried, or None."""
    return getattr(getattr(exc, "response", None), "headers", None)


def _header(exc: BaseException, name: str):
    headers = _headers(exc)
    if headers is None:
        return None
    try:
        return headers.get(name)
    except (AttributeError, TypeError):
        return None


def should_retry_header(exc: BaseException) -> Optional[bool]:
    """What a server's `x-should-retry` says, or None when it says nothing
    (§102, MW1).

    Not a standard header; the openai and anthropic SDKs read it before the
    status, and obey it either way, so a server that sends `false` with a
    503 is not sent the request again and one that sends `true` with a 400
    is. Read here because nothing else reads it once the SDKs retry nothing.
    Exactly `true` or `false`, as the SDKs compare it.
    """
    value = _header(exc, "x-should-retry")
    if value == "true":
        return True
    if value == "false":
        return False
    return None


def is_transient(exc: BaseException) -> bool:
    """Would the same call plausibly succeed if simply made again?"""
    if network_refusal(exc) is not None:
        return False
    names = _names(exc)
    if names & _NEVER_TRANSIENT_NAMES:
        return False
    if names & _CONNECTION_NAMES:
        return True
    status = _status(exc, names)
    if status is not None and status != 200:
        # On an error status only, as the SDKs read it: the headers of a
        # stream that opened with 200 are not about the error inside it.
        said = should_retry_header(exc)
        if said is not None:
            return said
        return _retryable_status(status)
    if "APIError" in names:
        # An error event inside a stream that opened: no status (openai) or
        # the stream's own 200 (anthropic). The provider has said something
        # went wrong mid-generation; unless it also said the request itself
        # is at fault, that is the weather this retry is for.
        return open_stream_error_is_transient(getattr(exc, "body", None))
    return False


def open_stream_error_is_transient(body) -> bool:
    """The open-stream rule above, for a caller holding only the error object.

    ROADMAP_v3 §83: the ChatGPT plan's `error` event and `response.failed`
    arrive as EVENTS -- the openai SDK raises only on a top-level `error`
    object, which neither has -- so `core/client.py` reads them and asks
    here, rather than keeping a second copy of the rule.
    """
    verdict = _body_verdict(body)
    return True if verdict is None else verdict


#: ROADMAP_v4 §179 (SF5). The error codes a provider declines CONTENT with,
#: and the category each one names. `cyber_policy` is documented by OpenAI
#: with no error type, so the open-stream rule above read it as weather and
#: sent the same request again, twice. `bio_policy` and
#: `misalignment_policy_violation` are in the pinned SDK's own list of codes.
#: `content_filter` is Azure's and `content_policy_violation` is OpenAI's
#: older one. `invalid_prompt` is left out: it names a malformed request too.
_CONTENT_CODES = {
    "cyber_policy": "cyber",
    "bio_policy": "bio",
    "misalignment_policy_violation": "misalignment",
    "content_policy_violation": None,
    "content_filter": None,
}
#: OpenRouter's two, in `error.metadata.error_type`: a filter that is not the
#: model's, and the model itself.
_CONTENT_ERROR_TYPES = frozenset({"content_policy_violation", "refusal"})


def content_refusal(body) -> Optional[tuple]:
    """(the provider's word, the category it names or None, its sentence)
    for an error object that says the provider declined the content, or None
    for any other (ROADMAP_v4 §179, SF5).

    By CODE and never by the sentence: a sentence is for a person, no two
    providers word it alike, and one misread here would turn a failure worth
    a retry into the end of the turn. A moderation flag's other fields are
    not read, because one of them quotes the person's own text back.
    """
    if not isinstance(body, dict):
        return None
    error = body["error"] if isinstance(body.get("error"), dict) else body
    code, message = error.get("code"), error.get("message")
    if isinstance(code, str) and code in _CONTENT_CODES:
        return code, _CONTENT_CODES[code], message
    metadata = error.get("metadata")
    kind = metadata.get("error_type") if isinstance(metadata, dict) else None
    if isinstance(kind, str) and kind in _CONTENT_ERROR_TYPES:
        return kind, None, message
    return None


def retry_after_s(exc: BaseException) -> Optional[float]:
    """A server's `retry-after`, in seconds, when the failure carried one.

    Only the delta-seconds form. The HTTP-date form is legal and rare enough
    on these APIs that a date parser here would be code with no caller; an
    unreadable value is simply ignored and the backoff decides.

    `retry-after-ms` first, as both SDKs read it (§102, MW1): not a
    standard header, but the one that says it in milliseconds, so a server
    that sends both is read at its finer figure. An unreadable one falls
    back to `retry-after`, as theirs does.
    """
    for name, divisor in (("retry-after-ms", 1000.0), ("retry-after", 1.0)):
        try:
            seconds = float(_header(exc, name)) / divisor
        except (TypeError, ValueError):
            continue
        # A NaN compares false with everything, so it would pass `< 0`
        # and reach the wait. An infinity is kept: the cap below bounds it.
        if math.isnan(seconds) or seconds < 0:
            continue
        return min(seconds, RETRY_AFTER_CAP_S)
    return None


def backoff_delay(retry: int, base_s: float,
                  retry_after: Optional[float] = None) -> float:
    """Seconds to wait before retry number `retry` (1-based).

    `base_s`, doubled for each retry after the first, with JITTER either way
    (owner decision: longer than the SDKs' own half-second start, so a
    temporary rate limit is not met with a burst of attempts).

    A server's retry-after can make the wait LONGER, never shorter: a
    `retry-after: 0` answering a rate limit is exactly the hammering the
    longer base exists to avoid.
    """
    delay = base_s * (2 ** (retry - 1))
    delay *= 1 + JITTER * (2 * random() - 1)
    if retry_after is not None:
        delay = max(delay, retry_after)
    return delay


#: How often a backoff wait looks at whether the run was stopped (§102,
#: MW4): a stop lands within this of being pressed.
WAIT_SLICE_S = 0.25


def wait(seconds: float, stopped=None) -> bool:
    """Sleep before a retry; True when it ended because `stopped()` said
    the run was stopped, False when it waited the whole time.

    Through `sleep` bound HERE, so a test patches `core.provider_errors.sleep`
    and reaches nothing else -- AGENTS.md's `from time import monotonic`
    rule: patching the global `time` module froze textual's event loop and
    conftest's `settle` along with it, and the suite hung rather than failed.

    IN SLICES when there is a stop to watch for (§102, MW4). Measured on
    main: a stop pressed during a stalled call waited out the read, then
    this wait, then every remaining attempt. The slices are counted, not
    timed, so a test that patches `sleep` to return at once still gets a
    wait that ends, and in as many steps.
    """
    if stopped is None:
        sleep(seconds)
        return False
    left = max(0.0, float(seconds))
    while True:
        if stopped():
            return True
        if left <= 0:
            return False
        step = min(WAIT_SLICE_S, left)
        sleep(step)
        left -= step


def describe(exc: BaseException) -> str:
    """`Type: message`, on one line -- the ONE spelling of a failure.

    Shared by the transcript's log handler, the failure stored on a thread
    and the retry warning, so the three never describe the same exception
    three ways. Not redacted: every caller that shows or
    stores it redacts the whole line it is part of.

    A network-limit refusal is described as ITSELF wherever it sits in the
    chain (§53): under anthropic the top of the chain is a connection error
    whose message is "Connection error.", and the refusal is the cause.
    """
    exc = network_refusal(exc) or exc
    text = " ".join(str(exc).split())
    if len(text) > DESCRIBE_LIMIT:
        text = text[:DESCRIBE_LIMIT - 1].rstrip() + "…"
    name = type(exc).__name__
    return f"{name}: {text}" if text else name


def _bare_address(url: str) -> str:
    """Scheme, host, port and path -- never a query, a fragment or a
    user:password, which an address can carry and a message must not."""
    parts = urlsplit(url)
    host = parts.hostname or ""
    if ":" in host:
        host = f"[{host}]"
    if parts.port is not None:
        host = f"{host}:{parts.port}"
    return urlunsplit((parts.scheme, host, parts.path, "", ""))


def route_miss(exc: BaseException) -> Optional[str]:
    """The address a request was sent to that the server has NO ROUTE for,
    or None when `exc` is anything else (batch 258).

    A 404 whose body is not JSON. An OpenAI-compatible server answers in
    JSON for everything it understands -- a model it does not have, a model
    without tools, a model that cannot reason -- so a plain body is the
    server's own page-not-found, sent before any model was looked at.
    Measured on a real local Ollama: `/models` and `/chat/completions`
    answer `404 text/plain` "404 page not found", while `/v1/...` answers a
    missing model with a JSON 404 naming it. The openai SDK keeps a body it
    could not parse as the STRING it was (`body`), and the request it sent
    (`request.url`), which is all this reads -- no SDK import, for this
    module's reason.
    """
    if _as_status(getattr(exc, "status_code", None)) != 404:
        return None
    if not isinstance(getattr(exc, "body", None), str):
        return None
    url = getattr(getattr(exc, "request", None), "url", None)
    if url is None:
        return None
    return _bare_address(str(url))


def explain_route_miss(exc: BaseException) -> BaseException:
    """Add what a route miss MEANS to `exc`'s own message, in place, and
    return it (batch 258).

    "404 page not found" -- or, on openai 3.x, "Error code: 404" -- was the
    whole report, and a reader took it for the model: missing tool support,
    a bad Modelfile. It is the address. The words go ON THE EXCEPTION
    because every surface prints the exception -- the transcript's error
    line, the CLI's, the worker log, `describe` and the context-window
    warning -- and five call sites each adding a hint is five chances to
    miss one. In place, so the type, status and body that `is_transient`
    and every caller read are the ones the SDK set.
    """
    url = route_miss(exc)
    if url is None or ROUTE_MISS_MARK in str(exc):
        return exc
    # Imported here, so this module's own imports stay the standard
    # library's, and read through the module so a test's monkeypatch of
    # LLM_PROVIDERS_FILE is seen.
    import credentials

    text = (f"{exc} -- {ROUTE_MISS_MARK} {url}. That is the server's "
            f"page-not-found, sent before any model was asked, so the "
            f"address is wrong rather than the model: API_URL in "
            f"{credentials.location()} is not where this server's "
            f"API is. An OpenAI-compatible server's API_URL usually ends in "
            f"/v1, as a local Ollama's does (http://localhost:11434/v1).")
    exc.args = (text,)
    if hasattr(exc, "message"):
        exc.message = text
    return exc


#: The words `explain_missing_reasoning` adds, and how it knows they are there
#: already (ROUTE_MISS_MARK's reason).
MISSING_REASONING_MARK = "needs each turn's reasoning sent back"


def _refusal_words(exc: BaseException) -> str:
    """What a refusal says, lower-cased: its message and its error object,
    because the openai SDK's `str()` does not always quote the body."""
    body = getattr(exc, "body", None)
    words = str(exc)
    if isinstance(body, (dict, list)):
        words += " " + json.dumps(body, default=str)
    elif isinstance(body, str):
        words += " " + body
    return words.lower()


def wants_reasoning(exc: BaseException) -> bool:
    """Whether a refusal MIGHT be about an earlier turn sent without its
    reasoning (ROADMAP_v3 §152, RP3).

    A 400 or 422 that names `reasoning_content`, the one field the harness
    sends reasoning in on this wire. Two wordings of it were found, one of
    them measured; both name the field and agree on little else, so the
    field's name is the whole test. A refusal of the opposite kind, from a
    server that will not be SENT the field, names it too, and
    `refuses_effort`'s rule is what makes that safe: the caller believes the
    answer only if a request with the turns filled in is accepted.
    """
    return (_as_status(getattr(exc, "status_code", None)) in (400, 422)
            and "reasoning_content" in _refusal_words(exc))


def refuses_edited_history(exc: BaseException) -> bool:
    """Whether a refusal says that a thinking block came back in another
    conversation than the one it was written in.

    Anthropic's newest models check that everything before a block is what it
    was when the block was written: the system prompt, the tools and every
    earlier message. NARROW, unlike `refuses_effort`: a block whose signature
    was damaged is refused with the same first sentence, and leaving blocks
    out is no answer to that.
    """
    return (_as_status(getattr(exc, "status_code", None)) == 400
            and "bound to a different conversation" in _refusal_words(exc))


def explain_missing_reasoning(exc: BaseException,
                              provider_name: str) -> BaseException:
    """Add the way out to a refusal of a turn sent without its reasoning, in
    place, and return it (ROADMAP_v3 §152, RP5).

    For a provider whose `echoes_reasoning` is off, where no turn carries any
    reasoning: the refusal names a field no setting of the harness is called
    after. On the exception, and in place, for `explain_route_miss`'s reasons.
    """
    if not wants_reasoning(exc) or MISSING_REASONING_MARK in str(exc):
        return exc
    # Imported here for `explain_route_miss`'s reason.
    import credentials

    text = (f"{exc} -- {provider_name} {MISSING_REASONING_MARK}, and the "
            f"harness does that only where echoes_reasoning is on: "
            f"{credentials.turn_on('echoes_reasoning', provider_name)}.")
    exc.args = (text,)
    if hasattr(exc, "message"):
        exc.message = text
    return exc


def refuses_effort(exc: BaseException) -> bool:
    """Whether a refusal MIGHT be about the reasoning effort a request
    carried (batch 258).

    A 400 or 422 whose message or error object says "reasoning" or
    "thinking". Wide on purpose, and safe because of what it decides: the
    caller sends the request once more WITHOUT the effort and believes the
    answer only if that resend succeeds. A wrong match costs one request and
    changes nothing. A narrow match costs the user a turn that fails: there
    is no standard wording -- a local Ollama says `"llama3.2:3b" does not
    support thinking` (measured), OpenAI-compatible routers name the
    `reasoning_effort` parameter.
    """
    if _as_status(getattr(exc, "status_code", None)) not in (400, 422):
        return False
    words = _refusal_words(exc)
    return "reasoning" in words or "thinking" in words


# ---------------------------------------------------------------------------
# ---- An output ceiling the model refused (ROADMAP_v3 §127, OC8) ------------
# ---------------------------------------------------------------------------

#: The ceiling `max_tokens` shipped at until batch 302, and the one a refusal
#: that names the ceiling but no number is resent at: every call that worked
#: before 32,000 shipped was made with it (the owner's rule, batch 301).
FALLBACK_CEILING = 16000
#: Below this a resend is not worth making: a reply that short is cut, and a
#: prompt that leaves so little room is compaction's problem, not this one's.
MIN_CEILING = 1024
#: Kept free when a ceiling is fitted under a window the error states, for a
#: server that counts the prompt a few tokens differently on the resend.
WINDOW_MARGIN = 64

#: Words a refusal of the OUTPUT ceiling carries, on every wire measured or
#: documented: the four parameter spellings and the window phrasings.
_CEILING_WORDS = ("max_tokens", "max_completion_tokens", "max_output_tokens",
                  "maxoutputtokens", "max_new_tokens", "output tokens",
                  "completion tokens", "maximum context length",
                  "context length", "context limit", "context window")
_NUMBER = r"(\d[\d,]*)"
#: anthropic: `input length and max_tokens exceed context limit: 188240 +
#: 32000 > 200000`.
_SUM_OVER = re.compile(_NUMBER + r"\s*\+\s*" + _NUMBER + r"\s*>\s*" + _NUMBER)
#: vLLM and the servers that copy its wording: `This model's maximum context
#: length is 32768 tokens. However, you requested 32000 output tokens and
#: your prompt contains at least 769 input tokens` (or, older, `(769 in the
#: messages, 32000 in the completion)`).
_WINDOW = re.compile(r"maximum context length is " + _NUMBER)
_PROMPT = re.compile(r"(?:prompt contains(?: at least)?|messages resulted in"
                     r"|\()\s*" + _NUMBER
                     + r"\s*(?:input tokens|tokens|in the messages)")
#: A per-model cap, stated: `supports at most 16384 completion tokens`,
#: `must be less than or equal to 8192`, `64001 > 64000, which is the maximum
#: allowed number of output tokens`.
_AT_MOST = re.compile(r"(?:at most|no more than|less than or equal to|<="
                      r"|between \d[\d,]* and)\s*" + _NUMBER)
_IS_THE_MAXIMUM = re.compile(_NUMBER + r"\s*,?\s*which is the maximum")
#: A range whose top is EXCLUSIVE: `the supported range is from 1
#: (inclusive) to 8193 (exclusive)`.
_EXCLUSIVE_TOP = re.compile(r"to " + _NUMBER + r"\s*\(exclusive\)")


def _count(text: str) -> int:
    return int(text.replace(",", ""))


def lower_ceiling(exc: BaseException,
                  sent: int) -> Optional[tuple[int, bool]]:
    """The output ceiling to send instead of *sent*, and whether it is the
    MODEL's (so worth remembering), or None when the refusal is not about
    the ceiling or nothing lower would do (ROADMAP_v3 §127, OC8).

    `refuses_effort`'s shape and its safety argument: a 400, 413 or 422
    whose words name the output ceiling, read widely because no two servers
    word it alike, and believed by the caller only if the resend is
    accepted. Three readings, most specific first:

      * `a + b > c` with b the ceiling sent -- the prompt and the ceiling
        overflow the window -- is fitted under it: c - a - margin. That
        depends on THIS prompt, so it is not the model's and is not kept.
      * vLLM's `maximum context length is W` with the prompt's size beside
        it is the same fit, and not kept either.
      * `at most N`, `<= N`, `N, which is the maximum`: the model's own
        cap, kept.

    Anything else that names the ceiling is resent at FALLBACK_CEILING, the
    figure every call was made with before batch 302, and kept, because
    that is the figure this model was last known to take. A fitted or stated
    figure below MIN_CEILING, or not below *sent*, is no answer: the
    refusal stands.
    """
    if _status(exc, _names(exc)) not in (400, 413, 422):
        return None
    words = _refusal_words(exc)
    if not any(word in words for word in _CEILING_WORDS):
        return None
    answer = None
    for prompt, ceiling, window in _SUM_OVER.findall(words):
        if _count(ceiling) == sent:
            answer = (_count(window) - _count(prompt) - WINDOW_MARGIN, False)
            break
    if answer is None:
        window, prompt = _WINDOW.search(words), _PROMPT.search(words)
        if window and prompt:
            answer = (_count(window.group(1)) - _count(prompt.group(1))
                      - WINDOW_MARGIN, False)
    if answer is None:
        stated = ([_count(n) for n in _AT_MOST.findall(words)
                   + _IS_THE_MAXIMUM.findall(words)]
                  + [_count(n) - 1 for n in _EXCLUSIVE_TOP.findall(words)])
        # The SMALLEST stated cap is the one that binds, and there is one
        # resend; a figure below MIN_CEILING is some other count the
        # sentence mentions ("at most 1 system message"), not a ceiling.
        below = [n for n in stated if MIN_CEILING <= n < sent]
        if below:
            answer = (min(below), True)
        elif any(n >= sent for n in stated):
            # A cap at or above what was sent cannot be what refused it.
            return None
    if answer is None:
        answer = (FALLBACK_CEILING, True)
    value, the_models = answer
    if value < MIN_CEILING or value >= sent:
        return None
    return value, the_models
