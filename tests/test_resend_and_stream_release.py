"""
test_resend_and_stream_release.py

ROADMAP_v3 §118 (batch 291): the reasoning-effort resend reports what
answered it, and every provider branch closes the stream it opened.

Found by an outside review and measured on main (0.3.31, `04089d8`):

  * A model that refuses `reasoning_effort` is sent the request once more
    without it (batch 258). When THAT request timed out, dropped or was
    answered 503, the first 400 was raised in its place -- a refusal, which
    is never retried, so a blip on the resend failed the turn.
  * The OpenAI-compatible branch iterated the SDK's stream with nothing to
    close it. A stop closes `call_model_stream` at a yield, and the SDK's
    `Stream` refers to itself through its iterator, so the response stayed
    open until a garbage collection ran: against a local server, the stop
    left it writing the whole ten-second answer. `core/loop.py` said every
    branch yields from inside its own context manager.

The owner's three answers:

  ER1  a resend that fails the way a retry is for raises its own error,
       chained from the refusal, and the loop retries it
  ER2  the model is recorded as taking no effort when the resend is
       accepted -- its stream opened -- not when the stream completes
  SC1  every branch closes what it opened, in a `finally` or a `with`,
       however its loop ends

The real openai SDK is used wherever the SDK's own behaviour is the point,
over httpx2's MockTransport as tests/test_sdk_conformance.py does: no
network, no credential. Garbage collection is off in those tests, so a
stream closed only by a collection reads as open.
"""

import contextlib
import gc
import json
from types import SimpleNamespace

import httpx2
import pytest

import config
from core import provider_errors
from core.cancel import CancelToken
from core.client import call_model_stream
from core.loop import RunAgentLoop, run_to_completion
from tests.conftest import FakeMemory
from tests.test_sdk_conformance import real_package

LOCAL = "LOCAL"
MODEL = "local-model"
NO_THINKING = {"error": {
    "message": '"local-model" does not support thinking',
    "type": "invalid_request_error", "param": None, "code": None}}


def _chunk(text):
    return {"id": "c1", "object": "chat.completion.chunk", "created": 0,
            "model": MODEL, "choices": [{
                "index": 0, "delta": {"content": text},
                "finish_reason": None}]}


def _event(payload):
    return f"data: {json.dumps(payload)}\n\n".encode()


class Body(httpx2.SyncByteStream):
    """A streamed answer that records whether the client closed it, and can
    drop the connection part way."""

    def __init__(self, texts, drop_after=None):
        self.texts = list(texts)
        self.drop_after = drop_after
        self.closed = False
        self.sent = 0

    def __iter__(self):
        for index, text in enumerate(self.texts):
            if self.drop_after is not None and index == self.drop_after:
                raise httpx2.ReadError("the connection dropped")
            self.sent += 1
            yield _event(_chunk(text))
        yield _event({"id": "c1", "object": "chat.completion.chunk",
                      "created": 0, "model": MODEL, "choices": [{
                          "index": 0, "delta": {},
                          "finish_reason": "stop"}]})
        yield b"data: [DONE]\n\n"

    def close(self):
        self.closed = True


class Server:
    """Answers each chat request with the next scripted answer:

      "refuse"            the 400 a model that cannot reason sends
      Body(...)           a 200 stream
      (status, body)      any other status
      an exception class  raised by the transport, as a timeout is
    """

    def __init__(self, *answers):
        self.answers = list(answers)
        self.seen = []
        self.bodies = []

    def handler(self, request):
        self.seen.append(json.loads(request.content))
        answer = self.answers.pop(0)
        if answer == "refuse":
            return httpx2.Response(400, json=NO_THINKING)
        if isinstance(answer, Body):
            self.bodies.append(answer)
            return httpx2.Response(
                200, headers={"content-type": "text/event-stream"},
                stream=answer)
        if isinstance(answer, tuple):
            status, body = answer
            return httpx2.Response(status, json=body)
        raise answer("the read timed out", request=request)

    @property
    def efforts(self):
        return [sent.get("reasoning_effort") for sent in self.seen]


@pytest.fixture
def real(monkeypatch):
    """(core.client, a function building the REAL openai SDK against a
    Server), inside the real package. Nothing is recorded about effort
    before the test, and the record is cleared after it."""
    monkeypatch.setattr("core.client.load_provider_data", lambda: {
        LOCAL: {"is_v1_compatible": True, "supports_stream_usage": False}})
    with real_package("openai", "httpx"):
        import openai

        import core.client as client

        client._effort_levels_cache.clear()

        def build(server):
            return openai.OpenAI(
                base_url="http://localhost:11434/v1", api_key="unused",
                max_retries=0, http_client=httpx2.Client(
                    transport=httpx2.MockTransport(server.handler)))

        try:
            yield client, build
        finally:
            client._effort_levels_cache.clear()


@pytest.fixture
def no_collection():
    """No garbage collection while the test runs, so a stream released only
    by one is still open when the test looks.

    Collected again on the way out, while `real` still has the real package
    installed: a stopped stream leaves the SDK's own generators suspended,
    and finalizing them later, beside the suite's fake `httpx`, raises in
    the SDK's `except` clause."""
    gc.collect()
    gc.disable()
    try:
        yield
    finally:
        gc.enable()
        gc.collect()


def _turn(sdk, effort="high"):
    return call_model_stream(sdk, LOCAL, MODEL,
                             [{"role": "user", "content": "hello"}],
                             "sys", [], effort=effort)


def _recorded(client):
    return client._effort_levels_cache.get((LOCAL, MODEL))


# ===========================================================================
# ---- ER1: a resend that fails the way a retry is for -----------------------
# ===========================================================================

#: What the transport did to the resend, and what the real SDK raises for it.
TRANSIENT = [
    pytest.param(httpx2.ReadTimeout, "APITimeoutError", id="timeout"),
    pytest.param(httpx2.ConnectError, "APIConnectionError", id="no-connection"),
    pytest.param((503, {"error": {"message": "overloaded"}}),
                 "InternalServerError", id="503"),
    pytest.param((429, {"error": {"message": "slow down"}}),
                 "RateLimitError", id="429"),
]


class TestAResendThatFailsTheWayARetryIsFor:

    @pytest.mark.parametrize("failure, raised", TRANSIENT)
    def test_its_own_error_is_raised(self, real, failure, raised):
        """Measured on main: the timeout came out as the 400, which
        `is_transient` reads as final, so the loop never retried."""
        client, build = real
        server = Server("refuse", failure)
        with pytest.raises(Exception) as info:
            list(_turn(build(server)))
        assert type(info.value).__name__ == raised
        assert provider_errors.is_transient(info.value), \
            "the loop retries what it raises"
        assert server.efforts == ["high", None]

    @pytest.mark.parametrize("failure, raised", TRANSIENT)
    def test_the_refusal_stays_on_it_as_the_cause(self, real, failure,
                                                  raised):
        client, build = real
        with pytest.raises(Exception) as info:
            list(_turn(build(Server("refuse", failure))))
        cause = info.value.__cause__
        assert type(cause).__name__ == "BadRequestError"
        assert "does not support thinking" in str(cause)

    @pytest.mark.parametrize("failure, raised", TRANSIENT)
    def test_nothing_is_recorded(self, real, failure, raised):
        """The resend answered nothing about the effort either way."""
        client, build = real
        with pytest.raises(Exception):
            list(_turn(build(Server("refuse", failure))))
        assert _recorded(client) is None

    @pytest.mark.parametrize("status, body", [
        (401, {"error": {"message": "bad key"}}),
        (404, {"error": {"message": "model 'local-model' not found"}}),
    ])
    def test_a_resend_refused_too_still_raises_the_first_refusal(
            self, real, status, body):
        """Batch 258's rule, unchanged for every failure no retry is for:
        the effort was not the cause, and the user sees the refusal their
        settings produced."""
        client, build = real
        with pytest.raises(Exception) as info:
            list(_turn(build(Server("refuse", (status, body)))))
        assert type(info.value).__name__ == "BadRequestError"
        assert "does not support thinking" in str(info.value)
        assert _recorded(client) is None


# ===========================================================================
# ---- ER2: recorded when the resend is accepted -----------------------------
# ===========================================================================

class TestRecordedWhenTheResendIsAccepted:

    def test_a_resend_that_opens_and_then_drops_records_the_model(self,
                                                                 real):
        """The owner's choice: the server took the request without the
        effort right after refusing it with one, and that is the answer. The
        drop is the network's, and the turn sees it as one."""
        client, build = real
        server = Server("refuse", Body(["half ", "an answer"], drop_after=1))
        with pytest.raises(Exception) as info:
            list(_turn(build(server)))
        assert type(info.value).__name__ == "APIConnectionError"
        assert provider_errors.is_transient(info.value)
        assert _recorded(client) == []

    def test_a_resend_that_completes_records_it_as_before(self, real):
        client, build = real
        tokens = list(_turn(build(Server("refuse", Body(["hi there"])))))
        assert tokens[-1].final_response.text == "hi there"
        assert _recorded(client) == []


# ===========================================================================
# ---- ER1 and ER2 through the loop -------------------------------------------
# ===========================================================================

@pytest.fixture
def loop(real, mocker, monkeypatch):
    """`RunAgentLoop._run` on the real SDK: the client is the one the test
    builds, the window lookup is skipped, and the retry's wait is not
    waited."""
    client, build = real
    monkeypatch.setattr(config, "MODEL_CALL_MAX_RETRIES", 2)
    mocker.patch("core.loop.context_window_for", return_value=(None, False))
    mocker.patch("core.provider_errors.random", return_value=0.5)
    mocker.patch("core.provider_errors.sleep")

    def run(server, memory=None, cancel=None, observe=None, effort="high"):
        mocker.patch("core.loop.api_initialization",
                     return_value=build(server))
        gen = RunAgentLoop._run(
            memory=memory or FakeMemory(), system_prompt="sys",
            provider_name=LOCAL, model=MODEL, context=None, max_steps=5,
            max_total_tokens=None, effort=effort, cancel=cancel)
        return run_to_completion(gen, observe=observe)

    return client, run


class TestThroughTheLoop:

    def test_a_resend_that_timed_out_is_retried_and_the_turn_answers(
            self, loop):
        """Measured on main: the turn failed on the 400 after two requests.
        The retry sends the effort again, because the level is settled once
        a turn, before the first call; it is refused again, and the resend
        answers."""
        client, run = loop
        server = Server("refuse", httpx2.ReadTimeout,
                        "refuse", Body(["hi there"]))
        response = run(server)
        assert response.text == "hi there"
        assert server.efforts == ["high", None, "high", None]
        assert _recorded(client) == []

    def test_after_an_accepted_resend_dropped_the_next_turn_sends_none(
            self, loop):
        """ER2's record is read from the next turn on: within the turn the
        retry sends the effort once more, and the turn after sends none."""
        client, run = loop
        server = Server("refuse", Body(["half "], drop_after=0),
                        "refuse", Body(["hi there"]),
                        Body(["and again"]))
        assert run(server).text == "hi there"
        assert run(server).text == "and again"
        assert server.efforts == ["high", None, "high", None, None]


# ===========================================================================
# ---- SC1: the OpenAI-compatible stream, on the real SDK --------------------
# ===========================================================================

class TestTheStreamIsClosedOnAStop:

    def test_a_stop_after_the_first_token_closes_the_response(
            self, real, no_collection):
        """The finding, on the real SDK: on main the body was still open
        after the generator was closed, and closed only by gc.collect()."""
        client, build = real
        server = Server(Body([f"tok{i} " for i in range(50)]))
        tokens = _turn(build(server), effort=None)
        assert next(tokens).text_delta == "tok0 "
        tokens.close()
        (body,) = server.bodies
        assert body.closed
        assert body.sent < 50, "the rest of the answer was not read"

    def test_the_resends_stream_is_closed_on_a_stop_too(self, real,
                                                        no_collection):
        client, build = real
        server = Server("refuse", Body([f"tok{i} " for i in range(50)]))
        tokens = _turn(build(server))
        assert next(tokens).text_delta == "tok0 "
        tokens.close()
        assert server.bodies[0].closed

    def test_a_stop_in_the_loop_closes_it(self, loop, no_collection):
        """The shipped path: the loop reads the stop between tokens and
        leaves its `for`, which drops the generator."""
        client, run = loop
        server = Server(Body([f"tok{i} " for i in range(50)]))
        token = CancelToken()

        def observe(event):
            if event.token_delta:
                token.cancel()

        response = run(server, cancel=token, observe=observe, effort=None)
        assert response.stop_reason == "cancelled"
        assert server.bodies[0].closed

    def test_a_stream_read_to_the_end_is_closed(self, real, no_collection):
        """A control: the SDK closes a response it read to the end, and did
        before §118."""
        client, build = real
        server = Server(Body(["all ", "of it"]))
        tokens = list(_turn(build(server), effort=None))
        assert tokens[-1].final_response.text == "all of it"
        assert server.bodies[0].closed


# ===========================================================================
# ---- SC1: every branch closes what it opened -------------------------------
# ===========================================================================
#
# Stand-ins that HOLD what they hand out, as the openai SDK's stream holds
# itself: dropping the branch's reference must not be what closes it. Each
# records the close; the branch is driven to its first token and stopped,
# driven to the end, or failed part way.

class Opened:
    """A stream, or the SDK's generator, that says how it was left."""

    def __init__(self, items, fail_at=None):
        self.items = list(items)
        self.fail_at = fail_at
        self.closed = False

    def __iter__(self):
        for index, item in enumerate(self.items):
            if index == self.fail_at:
                raise ConnectionError("the connection dropped")
            yield item

    def close(self):
        self.closed = True

    # The Anthropic SDK's stream is a context manager.
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()
        return False

    def get_final_message(self):
        return SimpleNamespace(content=[], usage=SimpleNamespace(
            input_tokens=1, output_tokens=1), stop_reason="end_turn")


def _anthropic(opened):
    return SimpleNamespace(messages=SimpleNamespace(
        stream=lambda **kwargs: opened))


def _openai(opened):
    return SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(
        create=lambda **kwargs: opened)))


def _google(opened):
    return SimpleNamespace(models=SimpleNamespace(
        generate_content_stream=lambda **kwargs: opened))


def _chatgpt(opened):
    return SimpleNamespace(api_key="unused", responses=SimpleNamespace(
        create=lambda **kwargs: opened))


def _texts(provider, texts):
    if provider == "ANTHROPIC":
        return [SimpleNamespace(type="text", text=t) for t in texts]
    if provider == "GOOGLE":
        return [SimpleNamespace(
            candidates=[SimpleNamespace(content=SimpleNamespace(parts=[
                SimpleNamespace(text=t, function_call=None)]))],
            usage_metadata=None) for t in texts]
    if provider == "CHATGPT":
        return [SimpleNamespace(type="response.output_text.delta", delta=t)
                for t in texts]
    return [SimpleNamespace(choices=[SimpleNamespace(
        delta=SimpleNamespace(content=t, tool_calls=None))], usage=None)
        for t in texts]


BRANCHES = [
    pytest.param("ANTHROPIC", _anthropic, id="anthropic"),
    pytest.param("CHATGPT", _chatgpt, id="chatgpt"),
    pytest.param("GOOGLE", _google, id="google"),
    pytest.param("OPENAI_COMPATIBLE", _openai, id="openai-compatible"),
]


@pytest.fixture
def branch(monkeypatch):
    from core import chatgpt_auth

    monkeypatch.setattr("core.client.load_provider_data", lambda: {})
    monkeypatch.setattr(chatgpt_auth, "status", lambda: chatgpt_auth.Status(
        signed_in=True, plan_usage=True, registered=True, expires_at=None))

    def drive(provider, build, opened):
        return call_model_stream(build(opened), provider, "m",
                                 [{"role": "user", "content": "hi"}],
                                 "sys", [])
    return drive


class TestEveryBranchClosesWhatItOpened:

    @pytest.mark.parametrize("provider, build", BRANCHES)
    def test_on_a_stop(self, branch, provider, build):
        """The OpenAI-compatible and Google branches were left open on
        main; Anthropic's `with` and the ChatGPT branch's `finally` were
        already right."""
        opened = Opened(_texts(provider, ["a", "b", "c"]))
        tokens = branch(provider, build, opened)
        assert next(tokens).text_delta == "a"
        tokens.close()
        assert opened.closed

    @pytest.mark.parametrize("provider, build", BRANCHES)
    def test_on_an_error_part_way(self, branch, provider, build):
        opened = Opened(_texts(provider, ["a", "b"]), fail_at=1)
        with pytest.raises(ConnectionError):
            list(branch(provider, build, opened))
        assert opened.closed

    @pytest.mark.parametrize("provider, build", BRANCHES)
    def test_at_the_end(self, branch, provider, build):
        opened = Opened(_texts(provider, ["a", "b"]))
        with contextlib.suppress(RuntimeError):
            # A stand-in reports no usage; D21 is not what this asks.
            list(branch(provider, build, opened))
        assert opened.closed
