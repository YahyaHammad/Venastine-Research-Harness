"""
test_output_ceiling_resend.py

ROADMAP_v3 §127 (batch 302): the step ceiling and the output ceiling are
raised, and a model that refuses the output ceiling is sent what fits.

The owner raised `max_iterations` from 50 to 100 and `max_tokens` from
16,000 to 32,000, with the rule batch 301 set: no change may make a provider
refuse a call it took before. 32,000 is refused where 16,000 was taken by a
model capped between the two (an OpenAI-compatible model that "supports at
most 16384 completion tokens") and by a server whose window must hold the
prompt and the ceiling together (anthropic's `a + b > c`, vLLM's "maximum
context length"). So:

  OC8  a 400/413/422 that names the output ceiling is sent once more with
       what fits -- the cap it states, the room its window leaves, or the
       16,000 every call was made with before -- and a stated cap is kept
       for the session; a resend refused too raises the first refusal, one
       that fails the way a retry is for raises its own error, and a
       refusal about anything else is raised as before
  OC9  `max_iterations` ships at 250 (OC13; 100 until batch 369),
       `max_tokens` at 32,000, and the fetch
       cache's entry cap (RB6) still holds one pass's reach at the shipped
       step ceiling

The real SDKs are used, over a MockTransport, for the reason
tests/test_empty_reply_refusal.py gives: no network, no credential.
"""

import json

import httpx2
import pytest
import yaml

import config
from core import provider_errors
from core.client import ceiling_for, output_ceiling
from core.loop import stop_note
from core.provider_errors import FALLBACK_CEILING, WINDOW_MARGIN, lower_ceiling
from tests.test_empty_reply_refusal import (
    EVENT_STREAM,
    _anthropic_stream,
    _chunk,
    _sse,
)
from tests.test_sdk_conformance import real_package

LOCAL = "LOCAL"
MODEL = "local-model"
SHIPPED = 32000

#: The refusals, as each wire words them. The OpenAI one is the documented
#: Chat Completions wording; anthropic's and vLLM's are their servers' own
#: messages for a prompt and ceiling that overflow the window.
OPENAI_CAP = ("max_tokens is too large: 32000. This model supports at most "
              "16384 completion tokens, whereas you provided 32000.")
ANTHROPIC_FIT = ("input length and `max_tokens` exceed context limit: 188240 "
                 "+ 32000 > 200000, decrease input length or `max_tokens` and "
                 "try again")
VLLM_FIT = ("This model's maximum context length is 32768 tokens. However, "
            "you requested 32000 output tokens and your prompt contains at "
            "least 769 input tokens, for a total of at least 32769 tokens.")
VLLM_FIT_OLD = ("This model's maximum context length is 32768 tokens. "
                "However, you requested 33769 tokens (1769 in the messages, "
                "32000 in the completion).")


class Refusal(Exception):
    """A provider error in the shape provider_errors reads: a status and a
    body, the way both httpx2 SDKs hand them over."""

    def __init__(self, message, status=400, body=None):
        super().__init__(message)
        self.status_code = status
        self.body = body


class APIError(Exception):
    """google-genai spells its status `code`, read only on an APIError."""

    def __init__(self, message, code=400):
        super().__init__(message)
        self.code = code


@pytest.fixture(autouse=True)
def shipped_ceiling(monkeypatch):
    import core.client as client

    monkeypatch.setattr(config, "MAX_TOKENS", SHIPPED)
    client._output_ceilings.clear()
    yield
    client._output_ceilings.clear()


# ===========================================================================
# ---- OC8: reading the refusal ----------------------------------------------
# ===========================================================================

class TestWhatARefusalSays:

    def test_a_stated_cap_is_the_model_s(self):
        assert lower_ceiling(Refusal(OPENAI_CAP), SHIPPED) == (16384, True)

    def test_an_anthropic_overflow_is_fitted_and_not_kept(self):
        assert lower_ceiling(Refusal(ANTHROPIC_FIT), SHIPPED) == (
            200000 - 188240 - WINDOW_MARGIN, False)

    @pytest.mark.parametrize("message, prompt", [
        (VLLM_FIT, 769), (VLLM_FIT_OLD, 1769)])
    def test_a_vllm_overflow_is_fitted_and_not_kept(self, message, prompt):
        assert lower_ceiling(Refusal(message), SHIPPED) == (
            32768 - prompt - WINDOW_MARGIN, False)

    def test_the_maximum_stated_after_its_number(self):
        error = Refusal("max_tokens: 32000 > 21333, which is the maximum "
                        "allowed number of output tokens for this model")
        assert lower_ceiling(error, SHIPPED) == (21333, True)

    @pytest.mark.parametrize("message, cap", [
        ("max_tokens must be between 1 and 8192", 8192),
        ("Unable to submit request because it has a maxOutputTokens value of "
         "32000 but the supported range is from 1 (inclusive) to 8193 "
         "(exclusive).", 8192),
    ])
    def test_a_range_s_top_is_the_cap(self, message, cap):
        assert lower_ceiling(Refusal(message), SHIPPED) == (cap, True)

    def test_the_smallest_stated_cap_binds(self):
        """One resend, so the figure most likely to be taken: the
        strictest cap the refusal states."""
        error = Refusal("max_tokens is too large: at most 16384 on this "
                        "route, and at most 8192 on its fallback")
        assert lower_ceiling(error, SHIPPED) == (8192, True)

    def test_a_small_count_in_the_sentence_is_not_a_cap(self):
        error = Refusal("at most 1 system message; max_tokens may be at "
                        "most 16384")
        assert lower_ceiling(error, SHIPPED) == (16384, True)

    def test_a_refusal_that_names_the_ceiling_and_no_number(self):
        """Resent at the figure every call was made with before 32,000."""
        error = Refusal("Invalid 'max_completion_tokens': value too large.")
        assert lower_ceiling(error, SHIPPED) == (FALLBACK_CEILING, True)

    def test_the_words_may_be_in_the_body_alone(self):
        error = Refusal("Error code: 400", body={"error": {
            "message": OPENAI_CAP, "param": "max_tokens"}})
        assert lower_ceiling(error, SHIPPED) == (16384, True)

    def test_google_s_code_is_read(self):
        error = APIError("400 INVALID_ARGUMENT. max_output_tokens must be "
                         "less than or equal to 8192")
        assert lower_ceiling(error, SHIPPED) == (8192, True)

    @pytest.mark.parametrize("error", [
        Refusal("model 'x' does not support thinking"),
        Refusal("Unknown parameter: 'tools'"),
        Refusal(OPENAI_CAP, status=401),
        Refusal(OPENAI_CAP, status=500),
        Refusal(OPENAI_CAP, status=None),
        ValueError(OPENAI_CAP),
    ])
    def test_anything_else_is_no_answer(self, error):
        assert lower_ceiling(error, SHIPPED) is None

    def test_a_prompt_too_long_for_any_ceiling_is_no_answer(self):
        """The window leaves less than a reply's worth: compaction's
        problem, not one a smaller ceiling solves."""
        error = Refusal("input length and `max_tokens` exceed context limit: "
                        "199500 + 32000 > 200000")
        assert lower_ceiling(error, SHIPPED) is None

    def test_nothing_at_or_above_what_was_sent(self):
        """A user who set 16,000 or less is not resent the fallback."""
        error = Refusal("Invalid 'max_tokens': value too large.")
        assert lower_ceiling(error, FALLBACK_CEILING) is None
        assert lower_ceiling(Refusal(OPENAI_CAP), 16384) is None

    def test_a_sum_whose_middle_is_not_what_was_sent_is_not_read_as_one(self):
        error = Refusal("context limit: 188240 + 9999 > 200000; "
                        "max_tokens too large")
        assert lower_ceiling(error, SHIPPED) == (FALLBACK_CEILING, True)


# ===========================================================================
# ---- OC8: each branch, on its real SDK -------------------------------------
# ===========================================================================

class Server:
    """Answers each request in turn, the last repeated, and keeps what it
    was sent. An answer is (status, body): a dict body is a JSON error, and
    bytes are an event stream."""

    def __init__(self, *answers):
        self.answers = list(answers)
        self.seen = []

    def handler(self, request):
        self.seen.append(json.loads(request.content or b"{}"))
        status, body = (self.answers.pop(0) if len(self.answers) > 1
                        else self.answers[0])
        if isinstance(body, dict):
            return httpx2.Response(status, json=body)
        return httpx2.Response(status, headers={"content-type": EVENT_STREAM},
                               content=body)


def _openai_error(message, param=None):
    """A Chat Completions 400. `param` names the parameter at fault, as
    OpenAI's own errors do, only where the test says which."""
    return 400, {"error": {"message": message, "type": "invalid_request_error",
                           "param": param, "code": "invalid_value"}}


def _openai_stream(text="Hello."):
    return 200, _sse(_chunk(text), _chunk(finish="stop"))


@pytest.fixture
def openai_sdk(monkeypatch):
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
            yield build
        finally:
            client._effort_levels_cache.clear()


def _call(sdk, provider=LOCAL, effort=None):
    from core.client import call_model_stream

    return list(call_model_stream(
        sdk, provider, MODEL, [{"role": "user", "content": "hi"}], "sys", [],
        effort=effort))


class TestTheOpenAICompatibleBranch:

    def test_a_stated_cap_is_resent_and_kept(self, openai_sdk):
        server = Server(_openai_error(OPENAI_CAP, param="max_tokens"),
                        _openai_stream())
        response = _call(openai_sdk(server))[-1].final_response

        assert [seen["max_completion_tokens"] for seen in server.seen] == [
            SHIPPED, 16384]
        assert response.text == "Hello."
        assert response.ceiling == 16384
        assert ceiling_for(LOCAL, MODEL) == 16384

    def test_the_next_call_is_sent_the_kept_cap_first(self, openai_sdk):
        _call(openai_sdk(Server(_openai_error(OPENAI_CAP), _openai_stream())))
        server = Server(_openai_stream())
        _call(openai_sdk(server))
        assert [seen["max_completion_tokens"] for seen in server.seen] == [
            16384]

    def test_a_window_fit_is_not_kept(self, openai_sdk):
        server = Server(_openai_error(VLLM_FIT), _openai_stream())
        response = _call(openai_sdk(server))[-1].final_response
        fitted = 32768 - 769 - WINDOW_MARGIN
        assert [seen["max_completion_tokens"] for seen in server.seen] == [
            SHIPPED, fitted]
        assert response.ceiling == fitted
        assert ceiling_for(LOCAL, MODEL) == SHIPPED

    def test_a_resend_refused_too_raises_the_first_refusal(self, openai_sdk):
        import openai

        server = Server(_openai_error(OPENAI_CAP),
                        _openai_error("Unknown parameter: 'tools'"))
        with pytest.raises(openai.BadRequestError) as caught:
            _call(openai_sdk(server))
        assert "at most 16384" in str(caught.value)
        assert len(server.seen) == 2
        assert ceiling_for(LOCAL, MODEL) == SHIPPED

    def test_a_resend_that_failed_in_transit_raises_its_own_error(
            self, openai_sdk):
        """§118's rule: it answered nothing about the ceiling, so the loop
        retries the call as it would any 5xx."""
        import openai

        server = Server(_openai_error(OPENAI_CAP),
                        (503, {"error": {"message": "overloaded"}}))
        with pytest.raises(openai.InternalServerError) as caught:
            _call(openai_sdk(server))
        assert isinstance(caught.value.__cause__, openai.BadRequestError)
        assert provider_errors.is_transient(caught.value)
        assert ceiling_for(LOCAL, MODEL) == SHIPPED

    def test_a_refusal_about_something_else_is_one_request(self, openai_sdk):
        import openai

        server = Server(_openai_error("Unknown parameter: 'tools'"))
        with pytest.raises(openai.BadRequestError):
            _call(openai_sdk(server))
        assert len(server.seen) == 1

    def test_an_effort_refusal_still_goes_to_the_effort_resend(
            self, openai_sdk):
        """Control: batch 258's resend is reached exactly as before."""
        server = Server(_openai_error('"local-model" does not support thinking'),
                        _openai_stream())
        response = _call(openai_sdk(server), effort="high")[-1].final_response
        assert response.text == "Hello."
        assert "reasoning_effort" in server.seen[0]
        assert "reasoning_effort" not in server.seen[1]
        assert server.seen[1]["max_completion_tokens"] == SHIPPED

    def test_an_accepted_ceiling_sends_one_request(self, openai_sdk):
        """Control: nothing changes for a model that takes 32,000."""
        server = Server(_openai_stream())
        response = _call(openai_sdk(server))[-1].final_response
        assert [seen["max_completion_tokens"] for seen in server.seen] == [
            SHIPPED]
        assert response.ceiling == SHIPPED


@pytest.fixture
def anthropic_sdk(monkeypatch):
    monkeypatch.setattr("core.client.load_provider_data", lambda: {})
    with real_package("anthropic", "httpx"):
        import anthropic

        def build(server):
            return anthropic.Anthropic(
                api_key="unused", base_url="http://localhost", max_retries=0,
                http_client=httpx2.Client(
                    transport=httpx2.MockTransport(server.handler)))
        yield build


class TestTheAnthropicBranch:

    def test_an_overflow_is_resent_under_the_window(self, anthropic_sdk):
        _, _, body = _anthropic_stream("end_turn", ["Hello."])
        server = Server((400, {"type": "error", "error": {
            "type": "invalid_request_error", "message": ANTHROPIC_FIT}}),
            (200, body))
        response = _call(anthropic_sdk(server),
                         provider="ANTHROPIC")[-1].final_response
        fitted = 200000 - 188240 - WINDOW_MARGIN
        assert [seen["max_tokens"] for seen in server.seen] == [
            SHIPPED, fitted]
        assert response.text == "Hello."
        assert response.ceiling == fitted
        assert ceiling_for("ANTHROPIC", MODEL) == SHIPPED

    def test_an_accepted_ceiling_is_one_request(self, anthropic_sdk):
        _, _, body = _anthropic_stream("end_turn", ["Hello."])
        server = Server((200, body))
        response = _call(anthropic_sdk(server),
                         provider="ANTHROPIC")[-1].final_response
        assert [seen["max_tokens"] for seen in server.seen] == [SHIPPED]
        assert response.ceiling == SHIPPED


@pytest.fixture
def google_sdk(monkeypatch):
    monkeypatch.setattr("core.client.load_provider_data", lambda: {})
    with real_package("google", "httpx"):
        import httpx
        from google import genai
        from google.genai import types

        def build(server):
            def handler(request):
                server.seen.append(json.loads(request.content or b"{}"))
                status, body = (server.answers.pop(0)
                                if len(server.answers) > 1
                                else server.answers[0])
                if isinstance(body, dict):
                    return httpx.Response(status, json=body)
                return httpx.Response(
                    status, headers={"content-type": EVENT_STREAM},
                    content=body)
            return genai.Client(api_key="unused", http_options=types.HttpOptions(
                base_url="http://localhost", httpx_client=httpx.Client(
                    transport=httpx.MockTransport(handler))))
        yield build


def _google_reply(text="Hello."):
    return 200, _sse({"candidates": [{"index": 0, "finishReason": "STOP",
                                      "content": {"role": "model", "parts": [
                                          {"text": text}]}}]}, done=False)


class TestTheGoogleBranch:

    def test_a_stated_cap_is_resent_before_anything_is_read(self, google_sdk):
        """google-genai sends nothing until its generator is iterated, so
        the request is primed: a refusal arrives where it can be resent."""
        server = Server((400, {"error": {
            "code": 400, "status": "INVALID_ARGUMENT",
            "message": "max_output_tokens must be less than or equal to "
                       "8192"}}), _google_reply())
        response = _call(google_sdk(server),
                         provider="GOOGLE")[-1].final_response
        sent = [seen["generationConfig"]["maxOutputTokens"]
                for seen in server.seen]
        assert sent == [SHIPPED, 8192]
        assert response.text == "Hello."
        assert ceiling_for("GOOGLE", MODEL) == 8192

    def test_an_accepted_ceiling_is_one_request(self, google_sdk):
        server = Server(_google_reply())
        response = _call(google_sdk(server),
                         provider="GOOGLE")[-1].final_response
        assert len(server.seen) == 1
        assert response.ceiling == SHIPPED


@pytest.fixture
def chatgpt_sdk(monkeypatch):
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


def _responses_reply(text="Hello."):
    response = {"id": "r1", "object": "response", "created_at": 0,
                "model": "m", "output": [], "status": "completed",
                "usage": {"input_tokens": 3, "output_tokens": 1,
                          "total_tokens": 4}}
    return 200, _sse(
        {"type": "response.output_text.delta", "sequence_number": 0,
         "item_id": "i1", "output_index": 0, "content_index": 0,
         "delta": text},
        {"type": "response.completed", "sequence_number": 1,
         "response": response})


class TestTheChatgptBranch:

    def test_a_stated_cap_is_resent_and_kept(self, chatgpt_sdk):
        server = Server(_openai_error(
            "Invalid 'max_output_tokens': integer above maximum value. "
            "Expected a value <= 16384, but got 32000 instead."),
            _responses_reply())
        response = _call(chatgpt_sdk(server),
                         provider="CHATGPT")[-1].final_response
        assert [seen["max_output_tokens"] for seen in server.seen] == [
            SHIPPED, 16384]
        assert response.text == "Hello."
        assert ceiling_for("CHATGPT", MODEL) == 16384


# ===========================================================================
# ---- What a cut reply's message names ----------------------------------------
# ===========================================================================

class TestTheCeilingAReplyReached:

    def test_a_lower_ceiling_is_named_as_the_model_s(self):
        assert output_ceiling(16384) == (
            "the 16,384-token output ceiling this model took in place of "
            "max_tokens (32,000) in config.yaml")

    @pytest.mark.parametrize("sent", [None, SHIPPED])
    def test_the_key_s_own_figure_reads_as_before(self, sent):
        assert output_ceiling(sent) == (
            "the 32,000-token output ceiling (max_tokens in config.yaml)")

    def test_the_stopped_early_line_names_what_was_sent(self):
        assert stop_note("max_tokens", 16384) == (
            " — the reply reached the 16,384-token output ceiling this model "
            "took in place of max_tokens (32,000) in config.yaml")
        assert stop_note("max_steps_reached", 16384) == ""


LOWERED = ("the 16,384-token output ceiling this model took in place of "
           "max_tokens (32,000) in config.yaml")


def _cut_at_16384(text):
    """A reply the loop stopped at an output ceiling OC8 lowered."""
    from tests.conftest import make_model_response

    response = make_model_response(text=text)
    response.finish_reason = "length"
    response.ceiling = 16384
    response.stop_reason = "max_tokens"
    return response


class TestAResearchPassNamesTheCeilingItWasSent:
    """§104's three research messages, each now reading the response's
    ceiling: raising `max_tokens` would not move a ceiling the model
    asked for."""

    def test_a_cut_json_answer_that_fails(self):
        from core.reasoning import json_retry
        from tests.conftest import drain

        with pytest.raises(ValueError) as caught:
            drain(json_retry.stream_until_json(
                _cut_at_16384('{"claims": ['), "Pass 2",
                turn=lambda message: None))
        assert str(caught.value).startswith(
            f"Pass 2's reply was cut off at {LOWERED} before it finished")

    def test_a_cut_json_answer_that_parses(self):
        from core.reasoning import json_retry
        from tests.conftest import drain

        trace = []
        drain(json_retry.stream_until_json(
            _cut_at_16384("[]"), "Pass 2", turn=lambda message: None,
            trace=trace))
        assert trace == [f"Pass 2: its reply was cut off at {LOWERED}, and "
                         f"what it returned still parses and passes its "
                         f"check; using it."]

    def test_a_cut_prose_pass(self, mocker):
        from core.loop import RunAgentLoop
        from core.reasoning import orchestrator
        from tests.conftest import drain, pass_stream

        mocker.patch.object(RunAgentLoop, "stream_deep_research_mode",
                            side_effect=pass_stream(
                                _cut_at_16384("A partial answer")))
        trace = []
        drain(orchestrator._run_pass("Pass 1", "in", "m", "p", trace=trace))
        assert trace == [f"Pass 1: TRUNCATED (max_tokens) -- its reply "
                         f"reached {LOWERED} before it finished; continuing "
                         f"with what it returned."]

    def test_a_cut_pass_with_no_text(self, mocker):
        from core.loop import RunAgentLoop
        from core.reasoning import orchestrator
        from tests.conftest import drain, pass_stream

        mocker.patch.object(RunAgentLoop, "stream_deep_research_mode",
                            side_effect=pass_stream(_cut_at_16384("")))
        with pytest.raises(ValueError) as caught:
            drain(orchestrator._run_pass("Pass 2", "in", "m", "p"))
        assert str(caught.value).startswith(
            f"Pass 2 ended on 'max_tokens' with no text: its reply reached "
            f"{LOWERED}")


# ===========================================================================
# ---- OC9: the shipped figures ------------------------------------------------
# ===========================================================================

def _shipped():
    with open(config.__file__.replace("config.py", "config.yaml"),
              encoding="utf-8") as handle:
        return yaml.safe_load(handle)


class TestTheShippedCeilings:

    def test_the_step_ceiling_ships_at_250(self):
        assert _shipped()["max_iterations"] == 250

    def test_the_output_ceiling_ships_at_32000(self):
        assert _shipped()["max_tokens"] == 32000

    def test_the_fetch_cache_still_holds_one_pass(self):
        """RB6's derivation, as a relation rather than a number: one pass
        that asks for a page a step makes at most `max_iterations` calls, and
        a redirecting fetch keeps two keys for one body, so the cap must sit
        above twice the shipped step ceiling or an eviction lands inside a
        pass."""
        from tools.builtin._net_common import MAX_ENTRIES

        assert MAX_ENTRIES > 2 * _shipped()["max_iterations"]
