"""
test_empty_reply_refusal.py

ROADMAP_v3 §126 (batch 301): a stream request that brings back no reply is
a provider error that says what came back, and a bare empty reply is asked
about once.

Measured 2026-11-30 on the owner's install (0.3.21; main at 0.3.33 had the
same code): a filter in front of an OpenAI-compatible provider dropped every
streaming request holding an XML declaration and an external entity -- two
lines of a stored tool result -- and answered HTTP 200 with
`application/json`, `MEASURED` below, before any model saw it. The openai
SDK parses a `stream=True` body as server-sent events whatever its content
type, so the JSON gave no chunk and raised nothing; the branch returned an
empty `ModelResponse`, D20 stored it, the turn ended `complete` with nothing
on screen, and every later turn sent the same content again.

What this file holds, by decision:

  NR1  an answer whose content type says it is not an event stream, and that
       delivers nothing, is refused, naming the status, the content type and
       a redacted, bounded excerpt of the body; one that streams under
       another type still streams, live -- the owner's rule that the fix
       refuses nothing that was not refused before, on any provider -- and
       what a failed turn stores is never sent to any provider
  NR2  a stream that delivered nothing is refused, in every branch
  NR3  a reply the provider withheld for its content, with no text and no
       tool call, is the same error naming the provider's reason
  NR4  none of them is retried
  NR5  a bare empty reply is asked about once, sharing §95's one ask
  NR6  replay draws a stored bare row from its shape; both shells draw the
       same line live

The real SDKs are used wherever the SDK's own parse is the point, over a
MockTransport as tests/test_sdk_conformance.py does: no network, no
credential.
"""

import gzip
import json
from types import SimpleNamespace
from uuid import uuid4

import httpx2
import pytest

import config
import main
from core import provider_errors
from core.client import (
    EVENT_STREAM,
    NO_REPLY_EMPTY_STREAM,
    NO_REPLY_EXCERPT,
    NO_REPLY_NOT_A_STREAM,
    NO_REPLY_READ_LIMIT,
    NO_REPLY_REFUSED,
    NoReply,
    StreamToken,
    call_model_stream,
)
from core.loop import (
    _EMPTY_REPLY_AGAIN,
    _EMPTY_REPLY_LAST_STEP,
    _EMPTY_REPLY_NUDGE,
    EMPTY_REPLY_END,
    EMPTY_REPLY_HEADER,
    HARNESS_EMPTY_REPLY,
    HARNESS_REASONING_ONLY,
    REASONING_ONLY_END,
    RunAgentLoop,
    run_to_completion,
)
from core.memory import ConversationMemory
from core.replay import EMPTY_REPLY_LINE, is_empty_reply, replay_entries
from tests.conftest import FakeMemory, make_model_response, make_stream_sequence
from tests.test_sdk_conformance import real_package

LOCAL = "LOCAL"
MODEL = "local-model"

#: A credential in a shape the diagnostic redactor removes -- a URL's
#: userinfo -- planted in what the gateway says, so the excerpt is shown to
#: be redacted and not merely cut.
PLANTED_VALUE = "s3cret-planted-value"
PLANTED_URL = f"https://gateway:{PLANTED_VALUE}@proxy.invalid/appeal"
REFUSAL = {"code": 403, "msg": f"request blocked by policy; appeal at "
                               f"{PLANTED_URL}"}

#: The measured body, exactly, as the gateway sent it (gzipped, 72 bytes).
MEASURED = b'{"code":"-1","respCode":"Connection prematurely closed BEFORE response"}'


# ===========================================================================
# ---- A server the real SDKs talk to ----------------------------------------
# ===========================================================================

class Body(httpx2.SyncByteStream):
    """A body that counts what the client pulled and records the close."""

    def __init__(self, pieces):
        self.pieces = list(pieces)
        self.pulled = 0
        self.closed = False

    def __iter__(self):
        for piece in self.pieces:
            self.pulled += len(piece)
            yield piece

    def close(self):
        self.closed = True


def _sse(*payloads, done=True, events=None):
    """Server-sent events, one `data:` line each, `[DONE]` last unless not.
    `events` names each payload's `event:` line, which anthropic reads."""
    lines = []
    for index, payload in enumerate(payloads):
        if events is not None:
            lines.append(f"event: {events[index]}\n")
        lines.append(f"data: {json.dumps(payload)}\n\n")
    if done:
        lines.append("data: [DONE]\n\n")
    return "".join(lines).encode()


def _chunk(content=None, finish=None):
    delta = {} if content is None else {"content": content}
    return {"id": "c1", "object": "chat.completion.chunk", "created": 0,
            "model": MODEL, "choices": [{
                "index": 0, "delta": delta, "finish_reason": finish}]}


class Server:
    """Answers every request with `(status, content type, body)`, the last
    answer repeated, and keeps what it was sent. A content type of None
    sends no header at all."""

    def __init__(self, *answers):
        self.answers = list(answers)
        self.seen = []
        self.bodies = []

    def handler(self, request):
        self.seen.append(json.loads(request.content or b"{}"))
        status, media, body = (self.answers.pop(0) if len(self.answers) > 1
                               else self.answers[0])
        if callable(body):
            body = body()
        stream = body if isinstance(body, Body) else Body([body])
        self.bodies.append(stream)
        headers = ({} if media is None else {"content-type": media}
                   if isinstance(media, str) else dict(media))
        if status == 400:
            return httpx2.Response(400, json=body)
        return httpx2.Response(status, headers=headers, stream=stream)


def _json(body=REFUSAL, media="application/json", status=200):
    return status, media, json.dumps(body).encode()


def _stream(*payloads, media=EVENT_STREAM, done=True):
    return 200, media, _sse(*payloads, done=done)


def _messages():
    return [{"role": "user", "content": "review tests/test_untrusted_content.py"}]


@pytest.fixture
def openai_real(monkeypatch):
    """(core.client, a builder of the REAL openai SDK over a Server)."""
    flags = {"is_v1_compatible": True, "supports_stream_usage": False}
    monkeypatch.setattr("core.client.load_provider_data",
                        lambda: {LOCAL: dict(flags)})
    with real_package("openai", "httpx"):
        import openai

        import core.client as client

        client._effort_levels_cache.clear()

        def build(server, **flag):
            flags.update(flag)
            return openai.OpenAI(
                base_url="http://localhost:11434/v1", api_key="unused",
                max_retries=0, http_client=httpx2.Client(
                    transport=httpx2.MockTransport(server.handler)))

        try:
            yield client, build
        finally:
            client._effort_levels_cache.clear()


def _call(sdk, provider=LOCAL, effort=None):
    return call_model_stream(sdk, provider, MODEL, _messages(), "sys", [],
                             effort=effort)


def _refused(tokens) -> NoReply:
    with pytest.raises(NoReply) as caught:
        list(tokens)
    return caught.value


# ===========================================================================
# ---- NR1: an answer that is not an event stream ----------------------------
# ===========================================================================

class TestAnAnswerThatIsNotAStream:

    def test_the_measured_answer_is_refused_with_what_it_said(
            self, openai_real):
        """The owner's case, byte for byte and gzipped as it came. On main
        this was `ModelResponse(text="")` and nothing else. The message is
        the owner's: what came back, then what it means for the thread --
        and no cause the harness cannot see."""
        _, build = openai_real
        server = Server((200, {"content-type": "application/json",
                               "content-encoding": "gzip"},
                         gzip.compress(MEASURED)))
        error = _refused(_call(build(server)))

        assert error.kind == NO_REPLY_NOT_A_STREAM
        assert (error.http_status, error.content_type) == (
            200, "application/json")
        assert str(error) == (
            "LOCAL answered the stream request with HTTP 200 "
            "application/json, not an event stream, so no reply was read and "
            "it was not retried. It said: " + MEASURED.decode() + " "
            "Something in front of the model sent this, not the model. If "
            "what this thread holds caused it, every later turn sends it "
            "again and gets the same answer.")

    @pytest.mark.parametrize("media", ["application/json", "text/plain",
                                       "application/octet-stream"])
    def test_a_stream_sent_under_another_type_still_streams_live(
            self, openai_real, media):
        """The owner's rule: refuse nothing that was not refused before. A
        server that streams real events under the wrong type worked before
        §126, so it still works, and still streams: the first token arrives
        before the stream is over."""
        _, build = openai_real
        tokens = _call(build(Server(_stream(
            _chunk("hello"), _chunk(" there"), _chunk(finish="stop"),
            media=media))))
        assert next(tokens).text_delta == "hello"
        rest = list(tokens)
        assert rest[-1].final_response.text == "hello there"

    def test_the_excerpt_is_redacted(self, openai_real):
        _, build = openai_real
        error = _refused(_call(build(Server(_json()))))
        assert PLANTED_VALUE not in str(error)
        assert "gateway:[REDACTED]@proxy.invalid" in str(error)

    def test_nothing_streams_before_it(self, openai_real):
        _, build = openai_real
        tokens = _call(build(Server(_json())))
        with pytest.raises(NoReply):
            next(tokens)

    def test_a_long_body_is_quoted_short_and_closed(self, openai_real):
        """A megabyte of HTML: the response is closed and the quote is 300
        characters."""
        _, build = openai_real
        piece = b"<p>" + b"x" * 4093
        big = Body([piece] * 256)
        server = Server((200, "text/html", lambda: big))
        error = _refused(_call(build(server)))

        assert big.closed
        quoted = str(error).split("It said: ", 1)[1].split(" Something")[0]
        assert len(quoted) == NO_REPLY_EXCERPT
        assert quoted.endswith("…")

    def test_the_copy_is_bounded_and_passes_every_byte_on(self):
        """What the SDK reads goes through untouched, all of it; what is
        kept for the error stops at 64 KiB. 5000-byte pieces, so one
        straddles the bound: a size that divides 64 KiB ends the copy at
        the bound whether or not the last piece is cut (mutation M8)."""
        from core.client import _keep_what_is_read
        piece = b"y" * 5000
        response = SimpleNamespace(
            headers={"content-type": "text/html"},
            iter_bytes=lambda: iter([piece] * 256))
        kept = _keep_what_is_read(response)
        read = b"".join(response.iter_bytes())
        assert read == piece * 256
        assert len(kept) == NO_REPLY_READ_LIMIT

    @pytest.mark.parametrize("headers", [
        {"content-type": EVENT_STREAM}, {}, None])
    def test_nothing_is_copied_from_an_event_stream_or_no_header(
            self, headers):
        from core.client import _keep_what_is_read
        response = SimpleNamespace(headers=headers, iter_bytes=lambda: iter(()))
        original = response.iter_bytes
        assert _keep_what_is_read(response) is None
        assert response.iter_bytes is original

    @pytest.mark.parametrize("media", ["text/html", "text/plain",
                                       "application/problem+json"])
    def test_any_other_type_that_held_no_event_is_refused(
            self, openai_real, media):
        _, build = openai_real
        error = _refused(_call(build(Server(
            (200, media, b"blocked")))))
        assert error.content_type == media
        assert "It said: blocked" in str(error)

    def test_an_empty_body_says_so(self, openai_real):
        _, build = openai_real
        error = _refused(_call(build(Server((200, "application/json",
                                             b"")))))
        assert "Its body was empty." in str(error)

    @pytest.mark.parametrize("media", ["text/event-stream; charset=utf-8",
                                       "Text/Event-Stream", None])
    def test_an_event_stream_by_any_spelling_or_no_header_still_streams(
            self, openai_real, media):
        """Parameters and case do not make a stream something else, and a
        server that sends no content type is left to the stream itself."""
        _, build = openai_real
        server = Server(_stream(_chunk("hello"), _chunk(finish="stop"),
                                media=media))
        tokens = list(_call(build(server)))
        assert [t.text_delta for t in tokens if t.text_delta] == ["hello"]
        assert tokens[-1].final_response.text == "hello"

    def test_a_resend_answered_this_way_records_nothing(self, openai_real):
        """ER2 records a model as taking no effort when the resend's stream
        OPENS. A JSON answer is not a stream that opened, so nothing is
        recorded, and the resend's own error is what is raised."""
        client, build = openai_real
        refuse = {"error": {"message": '"local-model" does not support '
                                       'thinking',
                            "type": "invalid_request_error"}}
        server = Server((400, None, refuse), _json())
        error = _refused(_call(build(server), effort="high"))

        assert error.kind == NO_REPLY_NOT_A_STREAM
        assert [s.get("reasoning_effort") for s in server.seen] == [
            "high", None]
        assert client._effort_levels_cache.get((LOCAL, MODEL)) is None
        # Raised inside the resend, before the branch's own `finally` has a
        # stream to close: the reader closes what it read.
        assert server.bodies[-1].closed

    def test_the_excerpt_is_one_line(self, openai_real):
        """A pretty-printed body would otherwise break the CLI's one-line
        error and the stored failure row in the middle."""
        _, build = openai_real
        body = json.dumps(REFUSAL, indent=2).encode()
        error = _refused(_call(build(Server(
            (200, "application/json", body)))))
        assert "\n" not in str(error)
        assert '{ "code": 403, "msg": "request blocked' in str(error)

    @pytest.mark.parametrize("headers, media", [
        ({"Content-Type": "Application/JSON; charset=utf-8"},
         "application/json"),
        ({"content-type": "text/event-stream"}, EVENT_STREAM),
        ({}, None), ({"content-type": "  "}, None), (None, None)])
    def test_the_media_type_reader(self, headers, media):
        """google-genai hands headers over as a plain dict, so the name is
        matched without regard to case there too."""
        from core.client import _media_type
        assert _media_type(headers) == media


# ===========================================================================
# ---- NR2: a stream that delivered nothing ----------------------------------
# ===========================================================================

class TestAStreamThatDeliveredNothing:

    @pytest.mark.parametrize("body", [b"", b"data: [DONE]\n\n"],
                             ids=["empty", "done-only"])
    def test_it_is_refused(self, openai_real, body):
        _, build = openai_real
        error = _refused(_call(build(Server((200, EVENT_STREAM, body)))))
        assert error.kind == NO_REPLY_EMPTY_STREAM
        assert "ended before its first chunk" in str(error)
        assert "HTTP 200 text/event-stream" in str(error)

    def test_under_stream_usage_it_is_named_as_empty_not_as_usage(
            self, openai_real):
        """Before, D21 was the only thing that ever caught it, and only with
        the flag on, and it called it missing usage."""
        _, build = openai_real
        sdk = build(Server((200, EVENT_STREAM, b"")),
                    supports_stream_usage=True)
        error = _refused(_call(sdk))
        assert error.kind == NO_REPLY_EMPTY_STREAM
        assert "usage" not in str(error)

    def test_a_chunk_with_nothing_in_it_is_not_this(self, openai_real):
        """A chunk arrived, so the stream delivered something: the reply is
        a bare empty one, which is the loop's to ask about (NR5)."""
        _, build = openai_real
        tokens = list(_call(build(Server(_stream(_chunk(finish="stop"))))))
        final = tokens[-1].final_response
        assert (final.text, final.tool_calls) == ("", [])


# ===========================================================================
# ---- NR3: a reply the provider withheld ------------------------------------
# ===========================================================================

class TestAReplyTheProviderWithheld:

    def test_a_content_filter_with_nothing_kept_is_refused(self, openai_real):
        _, build = openai_real
        error = _refused(_call(build(Server(_stream(
            _chunk(finish="content_filter"))))))
        assert error.kind == NO_REPLY_REFUSED
        assert error.reason == "content_filter"
        assert "withheld the reply (finish_reason content_filter)" in str(
            error)

    def test_a_content_filter_after_some_text_keeps_the_text(
            self, openai_real):
        """Only a reply with nothing in it is refused; the text a filter
        cut short is the person's to read."""
        _, build = openai_real
        tokens = list(_call(build(Server(_stream(
            _chunk("Here is part"), _chunk(finish="content_filter"))))))
        assert tokens[-1].final_response.text == "Here is part"

    def test_whitespace_is_no_text(self, openai_real):
        _, build = openai_real
        error = _refused(_call(build(Server(_stream(
            _chunk("  \n"), _chunk(finish="content_filter"))))))
        assert error.kind == NO_REPLY_REFUSED


# ===========================================================================
# ---- NR1-NR3 on the three other branches, each on its real SDK ------------
# ===========================================================================

@pytest.fixture
def anthropic_real(monkeypatch):
    monkeypatch.setattr("core.client.load_provider_data", lambda: {})
    with real_package("anthropic", "httpx"):
        import anthropic

        def build(server):
            return anthropic.Anthropic(
                api_key="unused", base_url="http://localhost", max_retries=0,
                http_client=httpx2.Client(
                    transport=httpx2.MockTransport(server.handler)))
        yield build


def _anthropic_stream(stop_reason, content=()):
    """An Anthropic event stream: one text block per `content` item."""
    payloads = [{"type": "message_start", "message": {
        "id": "msg_1", "type": "message", "role": "assistant", "model": "m",
        "content": [], "stop_reason": None, "stop_sequence": None,
        "usage": {"input_tokens": 5, "output_tokens": 0}}}]
    names = ["message_start"]
    for index, text in enumerate(content):
        payloads += [
            {"type": "content_block_start", "index": index,
             "content_block": {"type": "text", "text": ""}},
            {"type": "content_block_delta", "index": index,
             "delta": {"type": "text_delta", "text": text}},
            {"type": "content_block_stop", "index": index}]
        names += ["content_block_start", "content_block_delta",
                  "content_block_stop"]
    payloads += [{"type": "message_delta", "delta": {
        "stop_reason": stop_reason, "stop_sequence": None},
        "usage": {"output_tokens": 1}}, {"type": "message_stop"}]
    names += ["message_delta", "message_stop"]
    return 200, EVENT_STREAM, _sse(*payloads, done=False, events=names)


class TestTheAnthropicBranch:

    def test_a_json_answer_is_refused(self, anthropic_real):
        error = _refused(_call(anthropic_real(Server(_json())),
                               provider="ANTHROPIC"))
        assert error.kind == NO_REPLY_NOT_A_STREAM
        assert "request blocked by policy" in str(error)

    def test_a_stream_sent_under_another_type_still_streams(
            self, anthropic_real):
        """The owner's rule, on this branch too."""
        status, _, body = _anthropic_stream("end_turn", ["Hello."])
        tokens = list(_call(anthropic_real(Server(
            (status, "application/json", body))), provider="ANTHROPIC"))
        assert tokens[-1].final_response.text == "Hello."

    def test_an_empty_stream_is_named_not_a_bare_assertion(
            self, anthropic_real):
        """Measured on the pin: get_final_message() raised AssertionError
        with no message, so the failure read "AssertionError"."""
        error = _refused(_call(anthropic_real(Server(
            (200, EVENT_STREAM, b""))), provider="ANTHROPIC"))
        assert error.kind == NO_REPLY_EMPTY_STREAM
        assert "ended before its first event" in str(error)

    def test_a_refusal_with_nothing_kept_is_refused(self, anthropic_real):
        error = _refused(_call(anthropic_real(Server(
            _anthropic_stream("refusal"))), provider="ANTHROPIC"))
        assert error.kind == NO_REPLY_REFUSED
        assert "(stop_reason refusal)" in str(error)

    def test_a_refusal_after_text_keeps_the_text(self, anthropic_real):
        tokens = list(_call(anthropic_real(Server(
            _anthropic_stream("refusal", ["I can say this much."]))),
            provider="ANTHROPIC"))
        assert tokens[-1].final_response.text == "I can say this much."

    def test_an_ordinary_reply_still_streams(self, anthropic_real):
        tokens = list(_call(anthropic_real(Server(
            _anthropic_stream("end_turn", ["Hello."]))),
            provider="ANTHROPIC"))
        assert tokens[-1].final_response.text == "Hello."


@pytest.fixture
def google_real(monkeypatch):
    """google-genai over its own httpx's MockTransport: it is built on
    httpx, where the other two are on httpx2."""
    monkeypatch.setattr("core.client.load_provider_data", lambda: {})
    with real_package("google", "httpx"):
        import httpx
        from google import genai
        from google.genai import types

        def build(answer):
            status, media, body = answer

            def handler(request):
                return httpx.Response(status, headers={"content-type": media},
                                      content=body)
            return genai.Client(api_key="unused", http_options=types.HttpOptions(
                base_url="http://localhost", httpx_client=httpx.Client(
                    transport=httpx.MockTransport(handler))))
        yield build


def _google(*payloads):
    return 200, EVENT_STREAM, _sse(*payloads, done=False)


def _candidate(finish, text=None):
    candidate = {"index": 0, "finishReason": finish}
    if text is not None:
        candidate["content"] = {"role": "model", "parts": [{"text": text}]}
    return {"candidates": [candidate]}


class TestTheGoogleBranch:

    def test_a_json_answer_is_refused(self, google_real):
        """One chunk with no candidate, on the pin. Its body is not kept by
        the SDK, so the error says that rather than quote nothing."""
        error = _refused(_call(google_real(_json()), provider="GOOGLE"))
        assert error.kind == NO_REPLY_NOT_A_STREAM
        assert "application/json, not an event stream" in str(error)
        assert "The SDK kept none of its body" in str(error)
        assert "Its body was empty" not in str(error)

    def test_an_empty_stream_is_refused(self, google_real):
        error = _refused(_call(google_real((200, EVENT_STREAM, b"")),
                               provider="GOOGLE"))
        assert error.kind == NO_REPLY_EMPTY_STREAM
        assert "ended before its first candidate" in str(error)

    def test_a_blocked_prompt_names_its_reason_and_message(self, google_real):
        error = _refused(_call(google_real(_google({"promptFeedback": {
            "blockReason": "PROHIBITED_CONTENT",
            "blockReasonMessage": f"blocked; see {PLANTED_URL}"}})),
            provider="GOOGLE"))
        assert error.kind == NO_REPLY_REFUSED
        assert "(prompt block_reason PROHIBITED_CONTENT)" in str(error)
        assert "It said: blocked" in str(error)
        assert PLANTED_VALUE not in str(error)

    def test_an_unspecified_block_reason_is_no_block(self, google_real):
        """The enum's zero value says nothing was blocked, so a stream with
        it and no candidate is NR2's, not a refusal."""
        error = _refused(_call(google_real(_google({"promptFeedback": {
            "blockReason": "BLOCKED_REASON_UNSPECIFIED"}})),
            provider="GOOGLE"))
        assert error.kind == NO_REPLY_EMPTY_STREAM

    @pytest.mark.parametrize("finish", ["SAFETY", "RECITATION",
                                        "PROHIBITED_CONTENT", "SPII"])
    def test_a_content_finish_reason_with_nothing_kept_is_refused(
            self, google_real, finish):
        error = _refused(_call(google_real(_google(_candidate(finish))),
                               provider="GOOGLE"))
        assert error.kind == NO_REPLY_REFUSED
        assert f"(finish_reason {finish})" in str(error)

    @pytest.mark.parametrize("finish", ["STOP", "OTHER", "LANGUAGE"])
    def test_any_other_finish_reason_is_left_to_the_loop(
            self, google_real, finish):
        """A candidate came back, so the stream delivered something; with no
        content rule named, it is a bare empty reply (NR5)."""
        tokens = list(_call(google_real(_google(_candidate(finish))),
                            provider="GOOGLE"))
        assert tokens[-1].final_response.text == ""

    def test_an_ordinary_reply_still_streams(self, google_real):
        tokens = list(_call(google_real(_google(
            _candidate("STOP", "Hello."))), provider="GOOGLE"))
        assert tokens[-1].final_response.text == "Hello."


@pytest.fixture
def chatgpt_real(monkeypatch):
    from core import chatgpt_auth

    monkeypatch.setattr("core.client.load_provider_data", lambda: {})
    monkeypatch.setattr(chatgpt_auth, "status", lambda: chatgpt_auth.Status(
        signed_in=True, plan_usage=True, registered=True, expires_at=None))
    with real_package("openai", "httpx"):
        import openai

        def build(server):
            return openai.OpenAI(
                base_url="http://localhost/backend-api/codex",
                api_key="unused", max_retries=0, http_client=httpx2.Client(
                    transport=httpx2.MockTransport(server.handler)))
        yield build


def _response_event(kind, reason=None, text=None):
    response = {"id": "r1", "object": "response", "created_at": 0,
                "model": "m", "output": [], "status": "incomplete",
                "incomplete_details": {"reason": reason},
                "usage": {"input_tokens": 3, "output_tokens": 0,
                          "total_tokens": 3}}
    events = []
    if text is not None:
        events.append({"type": "response.output_text.delta",
                       "sequence_number": 0, "item_id": "i1",
                       "output_index": 0, "content_index": 0, "delta": text})
    events.append({"type": kind, "sequence_number": 1, "response": response})
    return _stream(*events)


class TestTheChatgptBranch:

    def test_a_json_answer_is_refused(self, chatgpt_real):
        error = _refused(_call(chatgpt_real(Server(_json())),
                               provider="CHATGPT"))
        assert error.kind == NO_REPLY_NOT_A_STREAM

    def test_an_empty_stream_is_refused(self, chatgpt_real):
        error = _refused(_call(chatgpt_real(Server(
            (200, EVENT_STREAM, b""))), provider="CHATGPT"))
        assert error.kind == NO_REPLY_EMPTY_STREAM
        assert "ended before its first event" in str(error)

    def test_a_content_filter_with_nothing_kept_is_refused(
            self, chatgpt_real):
        error = _refused(_call(chatgpt_real(Server(_response_event(
            "response.incomplete", "content_filter"))), provider="CHATGPT"))
        assert error.kind == NO_REPLY_REFUSED
        assert "(incomplete_details reason content_filter)" in str(error)

    def test_a_content_filter_after_text_keeps_the_text(self, chatgpt_real):
        tokens = list(_call(chatgpt_real(Server(_response_event(
            "response.incomplete", "content_filter", text="Partly."))),
            provider="CHATGPT"))
        assert tokens[-1].final_response.text == "Partly."


# ===========================================================================
# ---- NR4: never retried ------------------------------------------------------
# ===========================================================================

class TestNeverRetried:

    @pytest.mark.parametrize("kind", [NO_REPLY_NOT_A_STREAM,
                                      NO_REPLY_EMPTY_STREAM, NO_REPLY_REFUSED])
    def test_the_retry_rule_reads_it_as_permanent(self, kind):
        assert not provider_errors.is_transient(NoReply("x", kind=kind))

    def test_through_the_loop_one_request_and_the_turn_fails_saying_why(
            self, openai_real, mocker, monkeypatch):
        """The measured thread, on the real SDK and the real loop: one
        request, no wait, and the turn's failure record carries what the
        gateway said -- which is what a reopened thread shows."""
        _, build = openai_real
        monkeypatch.setattr(config, "MODEL_CALL_MAX_RETRIES", 2)
        mocker.patch("core.loop.context_window_for",
                     return_value=(None, False))
        waited = mocker.patch("core.provider_errors.sleep")
        server = Server(_json())
        mocker.patch("core.loop.api_initialization",
                     return_value=build(server))
        memory = FakeMemory()

        with pytest.raises(NoReply):
            run_to_completion(RunAgentLoop._run(
                memory=memory, system_prompt="sys", provider_name=LOCAL,
                model=MODEL, context=None, max_steps=5,
                max_total_tokens=None))

        assert len(server.seen) == 1
        waited.assert_not_called()
        assert memory.assistant_messages == [], "nothing came back to store"
        [failure] = memory.failures
        assert failure.startswith("NoReply: ")
        assert "request blocked by policy" in failure
        assert PLANTED_VALUE not in failure
        assert len(failure) <= provider_errors.DESCRIBE_LIMIT + len(
            "NoReply: ")


class TestNothingItStoresIsSentToAnotherProvider:
    """The owner's rule from the other side: a thread one provider answered
    with no reply, carried on with another, sends that provider what it would
    have been sent before §126. The failure record is a column no request
    reads (batch 91), and nothing else was stored -- so the gateway's words
    can trip no other provider's filter."""

    @pytest.mark.parametrize("provider", ["ANTHROPIC", "GOOGLE", "OPENAI"])
    def test_the_next_request_carries_none_of_it(
            self, fake_storage, mocker, provider):
        from core.client import _messages_for_provider

        error = NoReply(f"LOCAL answered ... It said: {MEASURED.decode()} "
                        f"Something in front of the model sent this.",
                        kind=NO_REPLY_NOT_A_STREAM)
        mocker.patch("core.loop.api_initialization", return_value=object())
        mocker.patch("core.loop.call_model_stream", side_effect=error)
        with pytest.raises(NoReply):
            RunAgentLoop.run_agent_conversation(
                user_goal="Review the parser.", model="m",
                provider_name="ANTHROPIC", max_total_tokens=None)
        [thread_id] = fake_storage._messages_by_thread
        [row] = fake_storage._messages_by_thread[thread_id]
        assert "prematurely closed" in row["error"], "the failure is kept"

        resumed = ConversationMemory(thread_id)
        assert [m["role"] for m in resumed.messages] == ["user"]
        # The Google wire is built of the suite's stand-in types, so they
        # are read by their attributes.
        sent = json.dumps(_messages_for_provider(
            provider, resumed.messages, "m", False, images=False),
            default=lambda obj: getattr(obj, "__dict__", str(obj)))
        assert "Review the parser." in sent
        assert "prematurely" not in sent and "NoReply" not in sent
        assert "Something in front of the model" not in sent


# ===========================================================================
# ---- NR5: a bare empty reply, asked about once -----------------------------
# ===========================================================================

def _bare(text=""):
    return make_model_response(text=text)


def _reasoning_only(text="Thinking about it."):
    response = make_model_response(text="")
    response.thinking = {"provider": "TESTV1", "model": "m", "blocks": [
        {"type": "reasoning_content", "text": text}]}
    return response


def _redacted_only():
    response = make_model_response(text="")
    response.thinking = {"provider": "ANTHROPIC", "model": "m", "blocks": [
        {"type": "redacted_thinking", "data": "opaque"}]}
    return response


def _answer(text="It is noon."):
    return make_model_response(text=text)


def _call_reply():
    return make_model_response(tool_calls=[
        {"id": f"tc_{uuid4().hex[:6]}", "name": "get_time", "input": {}}])


@pytest.fixture
def loop(mocker):
    """The real loop under a scripted provider; dispatch answers 12:00."""
    mocker.patch("core.loop.api_initialization", return_value=object())
    from tools.registry import registry
    mocker.patch.object(registry, "dispatch", return_value={"result": "12:00"})

    def script(*responses):
        fake = make_stream_sequence(*responses)
        mocker.patch("core.loop.call_model_stream", side_effect=fake)
        return fake
    return script


def _run(memory, max_steps=10):
    return list(RunAgentLoop._run(
        memory=memory, system_prompt="ignored", provider_name="ANTHROPIC",
        model="m", context=None, max_steps=max_steps, max_total_tokens=None))


def _notices(events):
    return [e.notice for e in events if e.notice]


class TestABareEmptyReplyIsAskedAboutOnce:

    def test_it_is_followed_by_one_ask_in_the_owners_words(self, loop):
        fake = loop(_bare(), _answer())
        memory = FakeMemory()
        events = _run(memory)

        assert fake.calls == 2
        assert memory.harness_messages == [
            (_EMPTY_REPLY_NUDGE, {"kind": HARNESS_EMPTY_REPLY,
                                  "mid_turn": True})]
        assert _EMPTY_REPLY_NUDGE.splitlines() == [
            "[harness] The last reply was empty: no answer, no reasoning and "
            "no tool call reached the harness. Results returned before it "
            "are real.",
            "Write the answer as the reply itself, or make the next call "
            "through the tool-calling interface."]
        assert _notices(events) == [{"kind": HARNESS_EMPTY_REPLY,
                                     "text": EMPTY_REPLY_HEADER}]
        assert events[-1].stop_reason == "complete"
        assert events[-1].final_response.text == "It is noon."

    def test_a_second_one_ends_the_turn(self, loop):
        fake = loop(_bare(), _bare())
        memory = FakeMemory()
        events = _run(memory)

        assert fake.calls == 2
        assert len(memory.harness_messages) == 1
        assert _notices(events)[-1] == {"kind": EMPTY_REPLY_END,
                                        "text": _EMPTY_REPLY_AGAIN}
        assert _EMPTY_REPLY_AGAIN == (
            "The model replied with nothing again after the harness asked, "
            "so this turn ends without an answer.")
        assert events[-1].stop_reason == "complete"

    def test_on_the_last_step_it_ends_without_asking(self, loop):
        fake = loop(_bare(), _answer())
        memory = FakeMemory()
        events = _run(memory, max_steps=1)

        assert fake.calls == 1
        assert memory.harness_messages == []
        assert _notices(events) == [{"kind": EMPTY_REPLY_END,
                                     "text": _EMPTY_REPLY_LAST_STEP}]
        assert _EMPTY_REPLY_LAST_STEP == (
            "The model replied with nothing on the last step this turn "
            "allows, so it ends without an answer.")

    @pytest.mark.parametrize("first, second, kinds", [
        (_reasoning_only, _bare, [HARNESS_REASONING_ONLY, EMPTY_REPLY_END]),
        (_bare, _reasoning_only, [HARNESS_EMPTY_REPLY, REASONING_ONLY_END]),
    ], ids=["reasoning-then-bare", "bare-then-reasoning"])
    def test_the_one_ask_is_shared_with_95(self, loop, first, second, kinds):
        """The owner's choice: one ask per run, whichever empty reply used
        it, and the end notice names the reply that ended the turn."""
        fake = loop(first(), second(), _answer())
        memory = FakeMemory()
        events = _run(memory)

        assert fake.calls == 2
        assert len(memory.harness_messages) == 1
        assert [n["kind"] for n in _notices(events)] == kinds

    @pytest.mark.parametrize("reply", [
        lambda: _bare(""), lambda: _bare("  \n\t"), _redacted_only],
        ids=["no-text", "whitespace", "redacted-reasoning-only"])
    def test_what_counts_as_bare(self, loop, reply):
        """Whitespace reaches nobody, and a record with nothing readable in
        it (RO1's own rule) is empty to a reader: RO1 completed such a reply
        as before, and NR5 asks about it."""
        loop(reply(), _answer())
        memory = FakeMemory()
        _run(memory)
        assert [h["kind"] for _, h in memory.harness_messages] == [
            HARNESS_EMPTY_REPLY]

    @pytest.mark.parametrize("reply, kinds", [
        (_reasoning_only, [HARNESS_REASONING_ONLY]),
        (_call_reply, []),
        (lambda: _answer("ok"), []),
    ], ids=["reasoning-only", "tool-call-only", "text"])
    def test_what_does_not(self, loop, reply, kinds):
        loop(reply(), _answer())
        memory = FakeMemory()
        _run(memory)
        assert [h["kind"] for _, h in memory.harness_messages] == kinds

    def test_a_reply_the_ceiling_cut_is_max_tokens_and_not_asked(self, loop):
        """§104's stop stays above the ask (OC4): an empty reply that spent
        the ceiling would spend the ask the same way."""
        from core.client import OUTPUT_CEILING
        cut = _bare()
        cut.finish_reason = OUTPUT_CEILING
        loop(cut, _answer())
        memory = FakeMemory()
        events = _run(memory)
        assert events[-1].stop_reason == "max_tokens"
        assert memory.harness_messages == []

    def test_the_empty_step_is_stored_before_the_ask(self, loop,
                                                     fake_storage):
        """D20, then the row: the archive reads in the order it happened."""
        loop(_bare(), _answer())
        memory = ConversationMemory()
        memory.add_user_message("What time is it?")
        _run(memory)
        rows = [(m["role"], bool(m.get("harness")))
                for m in fake_storage._messages_by_thread[memory.thread_id]]
        assert rows == [("user", False), ("assistant", False),
                        ("user", True), ("assistant", False)]


# ===========================================================================
# ---- NR6: drawn the same live and on replay, in both shells ----------------
# ===========================================================================

class TestReplayDrawsIt:

    def test_a_stored_bare_row_is_drawn_from_its_shape(self, fake_storage):
        memory = ConversationMemory()
        memory.add_user_message("go")
        memory.add_assistant_message(_bare())
        memory.add_harness_message(_EMPTY_REPLY_NUDGE, {
            "kind": HARNESS_EMPTY_REPLY, "mid_turn": True})
        memory.add_assistant_message(_answer())
        entries = [(role, text) for role, text, *_ in
                   replay_entries(memory.thread_id)]
        assert entries == [("user", "go"), ("system", EMPTY_REPLY_LINE),
                           ("wake", EMPTY_REPLY_HEADER),
                           ("assistant", "It is noon.")]
        assert EMPTY_REPLY_LINE == (
            "[empty reply: no text, no reasoning and no tool call]")

    def test_a_row_with_only_unreadable_reasoning_is_drawn_too(
            self, fake_storage):
        memory = ConversationMemory()
        memory.add_user_message("go")
        memory.add_assistant_message(_redacted_only())
        entries = [(role, text) for role, text, *_ in
                   replay_entries(memory.thread_id)]
        assert entries == [("user", "go"), ("system", EMPTY_REPLY_LINE)]

    @pytest.mark.parametrize("reply, role", [
        (_call_reply, "tool"), (_reasoning_only, "thinking"),
        (lambda: _answer("ok"), "assistant")])
    def test_a_row_with_anything_in_it_is_drawn_as_before(
            self, fake_storage, reply, role):
        memory = ConversationMemory()
        memory.add_assistant_message(reply())
        roles = [role for role, *_ in replay_entries(memory.thread_id)]
        assert roles == [role]

    def test_the_rule_is_one_function(self):
        assert is_empty_reply("", None, [])
        assert is_empty_reply(" ", {"blocks": []}, None)
        assert not is_empty_reply("", None, [{"id": "c"}])


def _entry_lines(out):
    furniture = ("You:", "[thread:", "Exiting.", "--- end of", "Venastine",
                 "Provider:", "Starting a new", "Resuming thread",
                 "Ctrl+C twice")
    return [line for line in out.splitlines()
            if line.strip() and not line.startswith(furniture)]


def _streamed(response):
    def stream(*args, **kwargs):
        if response.text:
            yield StreamToken(text_delta=response.text)
        yield StreamToken(final_response=response)
    return stream


def _script(mocker, *responses):
    streams = [_streamed(r) for r in responses]

    def side_effect(*args, **kwargs):
        index = min(side_effect.calls, len(streams) - 1)
        side_effect.calls += 1
        return streams[index](*args, **kwargs)
    side_effect.calls = 0
    mocker.patch("core.loop.call_model_stream", side_effect=side_effect)


@pytest.fixture
def cli_turn(mocker):
    mocker.patch("core.loop.api_initialization", return_value=object())
    mocker.patch("main.configure_logging")
    from tools.registry import registry
    mocker.patch.object(registry, "dispatch", return_value={"result": "12:00"})


class TestTheShellsSayWhatHappened:

    def test_the_cli_turn_prints_what_its_replay_prints(
            self, cli_turn, mocker, capsys, fake_storage, cli_stdin):
        _script(mocker, _bare(), _answer())
        cli_stdin("What time is it?")

        main.run_chat(None, "ANTHROPIC", "test-model")
        live = _entry_lines(capsys.readouterr().out)
        [thread_id] = fake_storage._messages_by_thread
        main._print_replay(thread_id)
        replayed = _entry_lines(capsys.readouterr().out)

        assert live == replayed
        assert live == [f"     {EMPTY_REPLY_LINE}",
                        f"Harness: {EMPTY_REPLY_HEADER}",
                        "Agent: It is noon."]

    def test_the_cli_draws_each_empty_reply_and_then_the_end(
            self, cli_turn, mocker, capsys, fake_storage, cli_stdin):
        _script(mocker, _bare(), _bare())
        cli_stdin("Go.")

        main.run_chat(None, "ANTHROPIC", "test-model")
        live = _entry_lines(capsys.readouterr().out)

        assert live == [f"     {EMPTY_REPLY_LINE}",
                        f"Harness: {EMPTY_REPLY_HEADER}",
                        f"     {EMPTY_REPLY_LINE}",
                        f"— {_EMPTY_REPLY_AGAIN} —"]

    def test_a_reply_of_whitespace_prints_no_answer_line(
            self, cli_turn, mocker, capsys, fake_storage, cli_stdin):
        """Whitespace streams, so the CLI holds it as the step's text; the
        empty line replaces it, and `finish` does not print it afterwards
        as an `Agent:` line with nothing in it."""
        _script(mocker, _bare("  \n"), _bare(" \n "))
        cli_stdin("Go.")

        main.run_chat(None, "ANTHROPIC", "test-model")
        live = _entry_lines(capsys.readouterr().out)

        assert not any(line.startswith("Agent:") for line in live), live
        assert live.count(f"     {EMPTY_REPLY_LINE}") == 2

    def test_a_turn_nobody_watched_prints_the_same(self, capsys):
        response = _bare()
        response.notices = [
            {"kind": HARNESS_EMPTY_REPLY, "text": EMPTY_REPLY_HEADER},
            {"kind": EMPTY_REPLY_END, "text": "ended"}]
        main._LiveTurn().finish(response)
        assert _entry_lines(capsys.readouterr().out) == [
            f"     {EMPTY_REPLY_LINE}", f"Harness: {EMPTY_REPLY_HEADER}",
            f"     {EMPTY_REPLY_LINE}", "— ended —"]

    def test_the_tui_draws_the_line_and_then_the_notice(self):
        from tui.app import VenastineApp
        written = []
        stub = SimpleNamespace(_transcript=SimpleNamespace(
            write_role=lambda role, text: written.append((role, text)),
            write_system=lambda text: written.append(("system", text)),
            write_error=lambda text: written.append(("error", text))))

        VenastineApp._render_notice(stub, {"kind": HARNESS_EMPTY_REPLY,
                                           "text": EMPTY_REPLY_HEADER})
        VenastineApp._render_notice(stub, {"kind": EMPTY_REPLY_END,
                                           "text": "ended"})

        assert written == [("system", EMPTY_REPLY_LINE),
                           ("wake", EMPTY_REPLY_HEADER),
                           ("system", EMPTY_REPLY_LINE),
                           ("system", "— ended —")]

    def test_the_cli_says_what_the_gateway_said(
            self, cli_turn, mocker, capsys, fake_storage, cli_stdin):
        """A NoReply is a failed turn like any provider error: the CLI's
        error line carries the whole message, and the reopened thread its
        stored copy."""
        error = NoReply(
            "LOCAL answered the stream request with HTTP 200 "
            "application/json, not an event stream, so no reply was read and "
            "it was not retried. It said: request blocked by policy",
            kind=NO_REPLY_NOT_A_STREAM)
        mocker.patch("core.loop.call_model_stream", side_effect=error)
        cli_stdin("Review it.")

        main.run_chat(None, "ANTHROPIC", "test-model")
        out = capsys.readouterr().out
        assert "[Error: LOCAL answered the stream request" in out
        assert "request blocked by policy]" in out
        [thread_id] = fake_storage._messages_by_thread
        main._print_replay(thread_id)
        replayed = capsys.readouterr().out
        assert "This run failed: NoReply: LOCAL answered" in replayed

    def test_the_tui_failure_line_carries_it(self):
        from tui.app import VenastineApp
        written = []
        stub = SimpleNamespace(_transcript=SimpleNamespace(
            write_error=lambda text: written.append(text)))
        error = NoReply("LOCAL answered ... It said: blocked",
                        kind=NO_REPLY_NOT_A_STREAM)
        VenastineApp._write_failure(stub, error)
        assert written == ["[error: LOCAL answered ... It said: blocked]"]

    def test_the_research_retry_names_a_bare_reply(self):
        from core.reasoning.json_retry import _why_empty
        response = _bare()
        response.notices = [{"kind": EMPTY_REPLY_END, "text": "ended"}]
        assert _why_empty(response) == (
            "empty: no text, no reasoning and no tool call")
