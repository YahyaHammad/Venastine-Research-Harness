"""
test_missing_reasoning.py

ROADMAP_v3 §152 (batch 373): a turn that reaches a provider without the
reasoning that provider wants back.

§44 sends reasoning only to the model that wrote it. One OpenAI-compatible
provider refuses, with a 400, a tool call that comes back without any, so a
thread another model wrote, or a call its own model made without reasoning
first, could not go on. So:

  RP2  such a turn can carry a blank, one space, in place of its reasoning,
       and no turn carries another model's
  RP3  it is sent only after the model refused the request without it, once,
       and believed only if that is accepted
  RP4  a model that took it is sent it for the rest of the session
  RP5  where `echoes_reasoning` is off, the refusal says to turn it on

Two servers stand in for the provider, over the real SDK and a MockTransport:
`now` checks the tool calls it is answering, which is what was measured, and
`every` checks every earlier turn, which is what was documented.
"""

import copy
import json
import logging

import httpx2
import pytest

import config
import core.client as client
import credentials
from core import provider_errors
from core.client import _messages_for_provider, call_model_stream
from core.loop import RunAgentLoop
from tests.conftest import drain, make_model_response
from tests.test_empty_reply_refusal import EVENT_STREAM, _chunk, _sse
from tests.test_sdk_conformance import real_package

ECHO, PLAIN, MODEL = "ECHO", "PLAIN", "m"
BLANK = " "

#: The measured wording, and the one another server of the kind was reported
#: to use.
MEASURED = ("The `reasoning_content` in the thinking mode must be passed "
            "back to the API.")
REPORTED = ("If thinking mode and tool_calls, `reasoning_content` must be "
            "passed back to the API.")
#: The opposite rule: a server that will not be SENT the field.
UNWANTED = "reasoning_content is not a permitted input field."


def _record(provider=PLAIN, model=MODEL, text="Mine alone."):
    return {"provider": provider, "model": model,
            "blocks": [{"type": "reasoning_content", "text": text}]}


def _called(thinking=None, call_id="c1", text=""):
    """An assistant turn that called a tool, and the result it is waiting on."""
    turn = {"role": "assistant", "text": text, "tool_calls": [
        {"id": call_id, "name": "probe", "input": {}}]}
    if thinking:
        turn["thinking"] = thinking
    return [turn, {"role": "tool", "tool_call_id": call_id, "content": "ok"}]


def _said(text="Done.", thinking=None):
    turn = {"role": "assistant", "text": text, "tool_calls": []}
    if thinking:
        turn["thinking"] = thinking
    return [turn]


def _user(text="Go on."):
    return [{"role": "user", "content": text}]


#: A pass another model wrote, stopped between a tool's result and the reply.
HALF_DONE = _user("Go.") + _called(_record())


# ===========================================================================
# ---- RP3: reading the refusal ----------------------------------------------
# ===========================================================================

class Refusal(Exception):
    def __init__(self, message, status=400, body=None):
        super().__init__(message)
        self.status_code = status
        self.body = body


class TestWhatARefusalSays:

    @pytest.mark.parametrize("error", [
        Refusal(MEASURED),
        Refusal(REPORTED),
        Refusal(MEASURED, status=422),
        Refusal("Error code: 400", body={"error": {"message": MEASURED}}),
        Refusal("Error code: 400", body=MEASURED),
        Refusal(UNWANTED),
    ])
    def test_a_refusal_that_names_the_field(self, error):
        assert provider_errors.wants_reasoning(error)

    @pytest.mark.parametrize("error", [
        Refusal('"m" does not support thinking'),
        Refusal("Unknown parameter: 'reasoning_effort'"),
        Refusal("context too long"),
        Refusal(MEASURED, status=401),
        Refusal(MEASURED, status=500),
        Refusal(MEASURED, status=None),
        ValueError(MEASURED),
    ])
    def test_anything_else_does_not(self, error):
        assert not provider_errors.wants_reasoning(error)


# ===========================================================================
# ---- RP2: which turns carry a blank ----------------------------------------
# ===========================================================================

def _wire(messages, *, fill, provider=ECHO, echo=True):
    return _messages_for_provider(provider, messages, MODEL, echo,
                                  fill_reasoning=fill)


class TestWhichTurnsCarryABlank:

    @pytest.mark.parametrize("record", [
        _record(provider=PLAIN),
        _record(provider=ECHO, model="another"),
        {"provider": "ANTHROPIC", "model": MODEL, "blocks": [
            {"type": "thinking", "thinking": "Hm.", "signature": "s"}]},
        {"provider": "GOOGLE", "model": MODEL, "blocks": [
            {"type": "thought_signature", "call_id": "c1", "signature": None}]},
        {"provider": ECHO, "model": MODEL, "blocks": []},
        None,
    ], ids=["other-provider", "other-model", "signed-blocks", "a-signature",
            "own-and-empty", "no-record"])
    def test_a_turn_with_nothing_this_model_may_be_sent(self, record):
        messages = _user() + _called(record) + _said(thinking=record)

        filled = _wire(messages, fill=True)

        assert [m.get("reasoning_content") for m in filled] == [
            None, BLANK, None, BLANK]

    def test_no_other_model_s_reasoning_is_sent(self):
        """§44's WS4, which this batch leaves as it was."""
        messages = _user() + _called(_record(text="Mine alone."))
        assert "Mine alone." not in json.dumps(_wire(messages, fill=True))

    def test_a_turn_this_model_wrote_goes_back_as_it_did(self):
        own = _record(ECHO, text="I looked.")
        messages = _user() + _called(own) + _called(_record(), "c2")

        assert [m.get("reasoning_content") for m in _wire(
            messages, fill=True) if m["role"] == "assistant"] == [
                "I looked.", BLANK]

    def test_nothing_else_in_the_message_changes(self):
        messages = _user() + _called(_record(), text="Looking.") + _said()
        plain, filled = _wire(messages, fill=False), _wire(messages, fill=True)

        for message in filled:
            message.pop("reasoning_content", None)
        assert filled == plain

    def test_it_is_off_unless_it_is_asked_for(self):
        assert "reasoning_content" not in json.dumps(
            _messages_for_provider(ECHO, HALF_DONE, MODEL, True))

    @pytest.mark.parametrize("provider, echo", [
        (PLAIN, False), ("ANTHROPIC", True), ("GOOGLE", True),
        ("CHATGPT", True)])
    def test_a_provider_that_is_not_sent_the_field_is_not_sent_a_blank(
            self, provider, echo):
        """The flag being off is the user's word (RO7), and the other three
        wires carry reasoning their own way."""
        def spelled(fill):
            # google-genai's types are objects, and the bytes are in them.
            return json.dumps(
                _wire(HALF_DONE, fill=fill, provider=provider, echo=echo),
                default=lambda o: getattr(o, "__dict__", None) or repr(o))
        assert "probe" in spelled(True)
        assert spelled(True) == spelled(False)


# ===========================================================================
# ---- The provider, over the real SDK ---------------------------------------
# ===========================================================================

def _no_reasoning(message):
    """As a server that tests the field for truth reads it, which is why the
    stand-in is not the empty string."""
    return not message.get("reasoning_content")


class Provider:
    """An OpenAI-compatible server that refuses a turn without its reasoning,
    and keeps each request's bytes. `rule` is `now`, `every`, or None for a
    server that does not mind. `first` answers the first requests itself:
    each a (body) -> response or None, None meaning "ask the rule"."""

    def __init__(self, rule, *replies, first=()):
        self.rule, self.replies, self.first = rule, list(replies), list(first)
        self.raw = []

    @property
    def seen(self):
        return [json.loads(raw) for raw in self.raw]

    def handler(self, request):
        if request.method == "GET":
            # The loop asking for the model's window, which is not a call.
            return httpx2.Response(404, json={"error": {"message": "no"}})
        self.raw.append(request.content)
        body = json.loads(request.content)
        if self.first:
            answer = self.first.pop(0)(body)
            if answer is not None:
                return answer
        turns = body["messages"]
        if self.rule == "now":
            asked = max(i for i, m in enumerate(turns) if m["role"] == "user")
            turns = [m for m in turns[asked:] if m.get("tool_calls")]
        elif self.rule is None:
            turns = []
        if any(m["role"] == "assistant" and _no_reasoning(m) for m in turns):
            return error(MEASURED)
        reply = self.replies.pop(0) if self.replies else says("Fine.")
        return httpx2.Response(200, headers={"content-type": EVENT_STREAM},
                               content=reply)


def error(message, status=400):
    return httpx2.Response(status, json={"error": {
        "message": message, "type": "invalid_request_error"}})


def refuse(message, status=400):
    return lambda body: error(message, status)


def says(text, reasoning=None):
    chunks = [_chunk(text), _chunk(finish="stop")]
    if reasoning:
        first = _chunk()
        first["choices"][0]["delta"] = {"reasoning_content": reasoning}
        chunks.insert(0, first)
    return _sse(*chunks)


def calls(reasoning=None, call_id="c1"):
    delta = {"tool_calls": [{
        "index": 0, "id": call_id, "type": "function",
        "function": {"name": "probe", "arguments": "{}"}}]}
    if reasoning:
        delta["reasoning_content"] = reasoning
    first = _chunk()
    first["choices"][0]["delta"] = delta
    return _sse(first, _chunk(finish="tool_calls"))


@pytest.fixture
def sdk(monkeypatch):
    """`sdk(server)`: the pinned openai client over that server."""
    monkeypatch.setattr("core.client.load_provider_data", lambda: {
        ECHO: {"is_v1_compatible": True, "echoes_reasoning": True},
        PLAIN: {"is_v1_compatible": True, "echoes_reasoning": False}})
    with real_package("openai", "httpx"):
        import openai

        def build(server):
            return openai.OpenAI(
                base_url="http://localhost:9/v1", api_key="unused",
                max_retries=0, http_client=httpx2.Client(
                    transport=httpx2.MockTransport(server.handler)))
        yield build


def _ask(api, messages, provider=ECHO, model=MODEL, effort=None):
    return list(call_model_stream(api, provider, model, messages, "sys", [],
                                  effort=effort))[-1].final_response


def _blanks(body):
    return [m.get("reasoning_content") for m in body["messages"]
            if m["role"] == "assistant"]


def _warnings(caplog):
    return [r.getMessage() for r in caplog.records
            if r.name == "core.client" and r.levelno >= logging.WARNING]


# ===========================================================================
# ---- RP3 and RP4: once, after a refusal, and remembered --------------------
# ===========================================================================

class TestARefusalIsAnsweredOnce:

    @pytest.mark.parametrize("rule", ["now", "every"])
    def test_a_thread_another_model_wrote_is_answered(self, sdk, rule):
        server = Provider(rule)

        response = _ask(sdk(server), HALF_DONE)

        assert response.text == "Fine."
        assert [_blanks(body) for body in server.seen] == [[None], [BLANK]]

    def test_the_second_request_is_the_first_with_the_blank_in_it(self, sdk):
        server = Provider("now")
        _ask(sdk(server), HALF_DONE, effort="high")

        first, second = server.seen
        for message in second["messages"]:
            message.pop("reasoning_content", None)
        assert second == first
        assert first["reasoning_effort"] == "high", (
            "the refusal says 'thinking' too, and it was not the effort's")

    def test_it_is_said_once(self, sdk, caplog):
        caplog.set_level(logging.WARNING, logger="core.client")
        api = sdk(Provider("now"))
        _ask(api, HALF_DONE)
        _ask(api, HALF_DONE)

        (said,) = _warnings(caplog)
        assert said.startswith(
            f"{ECHO}/{MODEL} refused a request because earlier turns in this "
            f"thread came without reasoning (")
        assert MEASURED in said

    def test_the_model_is_sent_the_blanks_from_then_on(self, sdk):
        """And needs to be: a pass picked up half way has the turn in front
        of every later step."""
        server = Provider("now")
        api = sdk(server)
        _ask(api, HALF_DONE)
        _ask(api, HALF_DONE + _called(_record(ECHO, text="Again."), "c2"))

        assert [_blanks(body) for body in server.seen] == [
            [None], [BLANK], [BLANK, "Again."]]

    def test_another_model_is_asked_for_itself(self, sdk):
        server = Provider("now")
        api = sdk(server)
        _ask(api, HALF_DONE)
        _ask(api, HALF_DONE, model="other")

        assert [_blanks(body) for body in server.seen] == [
            [None], [BLANK], [None], [BLANK]]

    @pytest.mark.parametrize("messages", [
        HALF_DONE,
        _user() + _called(_record(ECHO)),
        _user() + _said(thinking=_record()) + _user(),
        _user(),
    ], ids=["another-model-s", "its-own", "text-only", "first-message"])
    def test_a_request_that_is_accepted_is_not_changed(self, sdk, messages):
        """The owner's rule: what a provider takes today is sent today's
        bytes, by one request, and nothing is remembered."""
        server = Provider(None)
        before = copy.deepcopy(messages)
        _ask(sdk(server), messages)

        (body,) = server.seen
        assert body["messages"][1:] == _wire(before, fill=False)
        assert not client._wants_every_reasoning

    def test_a_plain_switch_is_accepted_by_the_rule_that_was_measured(
            self, sdk):
        """`/model`, then a message: the calls another model made are behind
        it, and that server looks only at what it is answering now."""
        server = Provider("now")
        _ask(sdk(server), HALF_DONE + _said(thinking=_record()) + _user())
        assert len(server.raw) == 1

    def test_and_answered_by_the_rule_that_was_documented(self, sdk):
        server = Provider("every")
        _ask(sdk(server), HALF_DONE + _said(thinking=_record()) + _user())
        assert [_blanks(body) for body in server.seen] == [
            [None, None], [BLANK, BLANK]]


class TestARefusalTheBlanksDoNotAnswer:

    def test_no_turn_to_fill_in_is_one_request(self, sdk):
        import openai

        server = Provider(None, first=[refuse(MEASURED)] * 2)
        with pytest.raises(openai.BadRequestError):
            _ask(sdk(server), _user() + _called(_record(ECHO)))
        assert len(server.raw) == 1

    def test_a_server_that_will_not_be_sent_the_field(self, sdk):
        """The refusal of the opposite kind names the field too. The resend
        is refused as the first was, and that is the end of it."""
        import openai

        server = Provider(None, first=[refuse(UNWANTED),
                                       refuse(UNWANTED + " (again)")] * 2)
        api = sdk(server)
        with pytest.raises(openai.BadRequestError) as caught:
            _ask(api, HALF_DONE)

        assert UNWANTED in str(caught.value)
        assert "(again)" not in str(caught.value)
        assert len(server.raw) == 2
        assert not client._wants_every_reasoning

    def test_one_refused_for_something_else_raises_that(self, sdk):
        """The reasoning was one of two things wrong, and the second is what
        the person has left to put right."""
        import openai

        server = Provider(None, first=[refuse(MEASURED),
                                       refuse("context too long")])
        with pytest.raises(openai.BadRequestError) as caught:
            _ask(sdk(server), HALF_DONE)

        assert "context too long" in str(caught.value)
        assert MEASURED in str(caught.value.__cause__)
        assert not client._wants_every_reasoning

    def test_one_that_failed_in_transit_is_left_to_the_retry(self, sdk):
        """§118's ER1: a 5xx answered nothing about the reasoning."""
        import openai

        server = Provider(None, first=[refuse(MEASURED),
                                       refuse("overloaded", 503)])
        with pytest.raises(openai.InternalServerError) as caught:
            _ask(sdk(server), HALF_DONE)

        assert provider_errors.is_transient(caught.value)
        assert not client._wants_every_reasoning

    def test_an_answer_that_is_not_a_stream_is_not_an_acceptance(self, sdk):
        """§126's NR1, as the effort resend has it."""
        server = Provider(None, first=[
            refuse(MEASURED),
            lambda body: httpx2.Response(200, json={"code": "-1"})])
        with pytest.raises(client.NoReply):
            _ask(sdk(server), HALF_DONE)
        assert not client._wants_every_reasoning


class TestAModelThatRefusesTwoThings:
    """Innermost of the resends, so each of the others is sent through it."""

    def test_the_effort_as_well(self, sdk, monkeypatch):
        def no_thinking(body):
            if "reasoning_effort" in body:
                return error('"m" does not support thinking')

        server = Provider("now", first=[no_thinking] * 9)
        response = _ask(sdk(server), HALF_DONE, effort="high")

        assert response.text == "Fine."
        last = server.seen[-1]
        assert "reasoning_effort" not in last and _blanks(last) == [BLANK]
        assert len(server.raw) == 3

    def test_the_output_ceiling_as_well(self, sdk, monkeypatch):
        monkeypatch.setattr(config, "MAX_TOKENS", 32000)

        def capped(body):
            if body["max_completion_tokens"] > 16384 and _blanks(body) == [
                    BLANK]:
                return error("max_tokens is too large: 32000. This model "
                             "supports at most 16384 completion tokens.")

        server = Provider("now", first=[capped] * 9)
        response = _ask(sdk(server), HALF_DONE)

        assert response.text == "Fine."
        last = server.seen[-1]
        assert last["max_completion_tokens"] == 16384
        assert _blanks(last) == [BLANK]
        assert len(server.raw) == 4


# ===========================================================================
# ---- RP5: where the flag is off --------------------------------------------
# ===========================================================================

class TestWhereTheFlagIsOff:
    """No turn carries reasoning there, so the provider's own first tool loop
    is refused, on its second request, with no switch at all."""

    def _refused(self, api, effort=None):
        import openai

        with pytest.raises(openai.BadRequestError) as caught:
            _ask(api, _user() + _called(_record(PLAIN)), provider=PLAIN,
                 effort=effort)
        return caught.value

    def test_the_error_says_which_flag_and_where(self, sdk, tmp_path,
                                                 monkeypatch):
        monkeypatch.setattr(credentials, "LLM_PROVIDERS_FILE",
                            str(tmp_path / "keys.json"))
        server = Provider("now")
        refusal = self._refused(sdk(server))

        assert MEASURED in str(refusal)
        assert str(refusal).endswith(
            f"-- {PLAIN} needs each turn's reasoning sent back, and the "
            f"harness does that only where echoes_reasoning is on: set "
            f"\"echoes_reasoning\": true for {PLAIN} in "
            f"{tmp_path / 'keys.json'}.")
        assert refusal.status_code == 400
        assert provider_errors.describe(refusal).endswith("keys.json.")
        assert len(server.raw) == 1

    def test_in_the_store_it_names_the_command(self, sdk, monkeypatch):
        monkeypatch.setattr(credentials, "LLM_PROVIDERS_FILE", None)
        assert str(self._refused(sdk(Provider("now")))).endswith(
            f"turn on echoes_reasoning for {PLAIN} in "
            f"{credentials.location()} with /providers in the TUI.")

    def test_it_is_said_once_when_the_effort_is_tried_too(self, sdk):
        """Batch 258's resend still goes first here, as it always has: a
        model that thinks only when it is asked to is answered by it."""
        server = Provider("now")
        said = str(self._refused(sdk(server), effort="high"))

        assert said.count("echoes_reasoning is on") == 1
        assert [("reasoning_effort" in body) for body in server.seen] == [
            True, False]

    def test_another_refusal_is_left_as_it_was(self, sdk):
        server = Provider(None, first=[refuse("context too long")])
        assert "echoes_reasoning" not in str(self._refused(sdk(server)))

    def test_nothing_is_filled_in(self, sdk):
        server = Provider("now")
        self._refused(sdk(server))
        assert b"reasoning_content" not in b"".join(server.raw)


# ===========================================================================
# ---- The whole way, through the loop and a stored thread -------------------
# ===========================================================================

class TestTheThreadGoesOn:

    @pytest.fixture
    def on(self, sdk, monkeypatch, fake_storage):
        """`on(provider, server)`: that provider is answered by that server."""
        clients = {}
        monkeypatch.setattr("core.loop.api_initialization",
                            clients.__getitem__)
        monkeypatch.setattr("tools.registry.registry.dispatch",
                            lambda *a, **kw: {"result": "ok"})

        def add(provider, server):
            clients[provider] = sdk(server)
            return server
        return add

    def _chat(self, provider, thread=None):
        return RunAgentLoop.run_agent_conversation(
            user_goal="Go.", model=MODEL, provider_name=provider,
            thread_id=thread)

    def test_a_pass_resumed_on_another_provider(self, on):
        """§98: a resume runs on the session's model (RS8) in the failed
        pass's own thread (RS4), and adds no message, so the calls the first
        model made are the ones being answered."""
        from core.memory import ConversationMemory

        memory = ConversationMemory(kind="research_pass", agent_name="Pass 1")
        memory.add_user_message("the pass input")
        wrote = make_model_response(
            text="", tool_calls=[{"id": "c1", "name": "probe", "input": {}}])
        wrote.thinking = _record()
        memory.add_assistant_message(wrote)
        memory.add_tool_result("c1", {"result": "ok"})
        server = on(ECHO, Provider("now", calls("Once more.", "c2")))

        response = drain(RunAgentLoop.stream_deep_research_mode(
            pass_input=None, model=MODEL, pass_id="Pass 1",
            provider_name=ECHO, resume_thread=memory.thread_id))

        assert response.text == "Fine."
        assert [_blanks(body) for body in server.seen] == [
            [None], [BLANK], [BLANK, "Once more."]]

    def test_its_own_call_that_came_with_no_reasoning(self, on):
        """No switch in it: the model called a tool without thinking first,
        and its own turn was refused on the next request."""
        server = on(ECHO, Provider("now", calls()))

        assert self._chat(ECHO).text == "Fine."
        assert [_blanks(body) for body in server.seen] == [
            [], [None], [BLANK]]

    def test_a_chat_switched_to_it_with_model(self, on):
        on(PLAIN, Provider(None, calls("Hm."), says("Done.", "Hm.")))
        server = on(ECHO, Provider("every"))
        thread = self._chat(PLAIN).thread_id

        assert self._chat(ECHO, thread).text == "Fine."
        assert [_blanks(body) for body in server.seen] == [
            [None, None], [BLANK, BLANK]]

    def test_the_blank_is_not_stored(self, on, fake_storage):
        """It is what one request says, not what the turn was: a switch back
        sends the first model its own reasoning again."""
        on(PLAIN, Provider(None, calls("Hm."), says("Done.", "Hm.")))
        on(ECHO, Provider("every"))
        thread = self._chat(PLAIN).thread_id
        stored = copy.deepcopy(fake_storage.archive_history(thread))
        self._chat(ECHO, thread)

        assert fake_storage.archive_history(thread)[:len(stored)] == stored


# ===========================================================================
# ---- A research run's own record -------------------------------------------
# ===========================================================================

def test_a_run_records_that_it_was_sent_blanks(sdk, monkeypatch):
    """Beside a lowered ceiling and a dropped effort (§115, ME1): what the
    run was sent that its settings do not say."""
    recorded = []
    monkeypatch.setattr(client, "_research_adjustment",
                        lambda *row: recorded.append(row))
    api = sdk(Provider("now"))
    _ask(api, HALF_DONE)
    _ask(api, HALF_DONE)
    _ask(api, _user() + _called(_record(ECHO)))

    assert [row for row in recorded if row[2] == "reasoning_content"] == [
        (ECHO, MODEL, "reasoning_content", "absent", "blank",
         "provider_accepted_filled_reasoning"),
        (ECHO, MODEL, "reasoning_content", "absent", "blank",
         "remembered_filled_reasoning")]
