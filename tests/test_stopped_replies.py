"""
test_stopped_replies.py

ROADMAP_v4 §179 (#514): a reply the provider stopped for its content after
some of it had arrived ends the turn as `refused`, not as `complete`, and no
tool call in it is run. Before, each branch read the provider's signal only
when nothing had arrived (ROADMAP_v3 §126, NR3), so half an answer was
stored, printed and handed on as a whole one.

What this file holds, by decision:

  SF1  the signal is one value in all four branches, and one stop reason
  SF2  what the provider said about it is kept, redacted and bounded, and
       both shells print it
  SF3  no tool call in such a reply is run, and each is answered
  SF4  the stored turn says so, and replay and a resume read it
  SF5  a policy error code is the same stop, and is never retried
  SF6  a research pass, a study and a subagent's parent are told; a JSON
       answer that was stopped is never sent a corrective, nor in halves
  SF7  a summary that was stopped never replaces a conversation

The literal strings are spelled out rather than imported, for
test_output_ceiling.py's reason.
"""

import json
from types import SimpleNamespace
from uuid import uuid4

import pytest

import storage
from core import provider_errors
from core.client import NoReply, call_model_stream
from core.loop import RunAgentLoop
from core.reasoning import json_retry, orchestrator, resume, unread_pages
from tests.conftest import (
    FakeMemory,
    drain,
    make_model_response,
    make_stream_sequence,
    settle,
)
from tests.test_chatgpt_client import Plan, StatusError, ev
from tests.test_claim_batches import harness as harness
from tests.test_output_ceiling import (
    _anthropic,
    _google,
    _openai,
    _openai_chunks,
    _turns,
)
from tests.test_output_ceiling import pipeline as pipeline

SAID = "This request was declined because it could enable cyber harm."
RECORD = {"reason": "refusal", "category": "cyber", "said": SAID}
#: The end of every line that reports RECORD.
TOLD = f" (cyber). It said: {SAID}"
NOTE = f" — the provider stopped this reply for its content{TOLD}"
NOT_RUN = ("Not run: the provider stopped this reply for its content before "
           "it was finished, so none of its tool calls was made.")
HALF_JSON = '[{"id": "c1", "text": "The sky is blue because of Rayle'


def _stopped(text="half an answ", record=RECORD, **kwargs):
    """A reply as a provider branch hands it to the loop."""
    response = make_model_response(text=text, **kwargs)
    response.finish_reason = "refused"
    response.refusal = record
    return response


def _ended(text="half an answ", **kwargs):
    """The same as the LOOP hands it on: what a pass reads."""
    response = _stopped(text, **kwargs)
    response.stop_reason = "refused"
    return response


def _final(client, provider):
    final = None
    for token in call_model_stream(client, provider, "m", [], "sys", []):
        if token.final_response is not None:
            final = token.final_response
    return final


@pytest.fixture
def providers(monkeypatch):
    monkeypatch.setattr("core.client.load_provider_data", lambda: {})


@pytest.fixture
def plan_sign_in(monkeypatch):
    from core import chatgpt_auth
    monkeypatch.setattr(chatgpt_auth, "status", lambda: SimpleNamespace(
        signed_in=True, plan_usage=True))


# ===========================================================================
# ---- SF1, SF2: each branch says the provider stopped it --------------------
# ===========================================================================

def _anthropic_stopped(content, category="cyber", explanation=SAID,
                       details=True):
    client = _anthropic(content, "refusal")
    final = client.messages.stream().get_final_message()
    final.stop_details = (SimpleNamespace(
        type="refusal", category=category, explanation=explanation)
        if details else None)
    return client


def _incomplete(reason):
    return ev("response.incomplete", response=SimpleNamespace(
        usage=SimpleNamespace(input_tokens=5, output_tokens=6),
        incomplete_details=SimpleNamespace(reason=reason)))


TEXT = [SimpleNamespace(type="text", text="half")]


@pytest.mark.usefixtures("providers", "plan_sign_in")
class TestEachBranchSaysItWasStopped:

    def test_anthropic_with_its_category_and_sentence(self):
        reply = _final(_anthropic_stopped(TEXT), "ANTHROPIC")
        assert (reply.text, reply.finish_reason) == ("half", "refused")
        assert reply.refusal == RECORD

    @pytest.mark.parametrize("client", [
        _anthropic_stopped(TEXT, category=None, explanation=None),
        _anthropic_stopped(TEXT, details=False),
        _anthropic(TEXT, "refusal"),
    ], ids=["null fields", "null details", "an SDK without the field"])
    def test_anthropic_without_them_is_still_stopped(self, client):
        """Documented as a final value, not a placeholder."""
        reply = _final(client, "ANTHROPIC")
        assert reply.finish_reason == "refused"
        assert reply.refusal == {"reason": "refusal"}

    def test_a_thinking_block_the_stop_cut_is_not_kept(self):
        """It has no signature yet, and one sent back without is refused.
        One that finished before the text goes back as it came."""
        def block(text, signature):
            said = SimpleNamespace(type="thinking", thinking=text,
                                   signature=signature)
            said.model_dump = lambda: {"type": "thinking", "thinking": text,
                                       "signature": signature}
            return said
        reply = _final(_anthropic_stopped(
            [block("whole", "sig"), *TEXT, block("cut sho", "")]),
            "ANTHROPIC")
        assert reply.thinking["blocks"] == [
            {"type": "thinking", "thinking": "whole", "signature": "sig"}]

    @pytest.mark.parametrize("reason", ["SAFETY", "RECITATION", "SPII"])
    def test_google(self, reason):
        reply = _final(_google(reason), "GOOGLE")
        assert (reply.text, reply.finish_reason) == ("half", "refused")
        assert reply.refusal == {"reason": reason}

    def test_google_keeps_the_sentence_beside_the_reason(self):
        client = _google("SAFETY")
        chunk, = client.models.generate_content_stream()
        chunk.candidates[0].finish_message = "Stopped for safety."
        client.models.generate_content_stream = lambda **kw: iter([chunk])
        assert _final(client, "GOOGLE").refusal == {
            "reason": "SAFETY", "said": "Stopped for safety."}

    def test_openai_compatible(self):
        reply = _final(_openai(_openai_chunks("content_filter")), "OPENAI")
        assert (reply.text, reply.finish_reason) == ("half an answ", "refused")
        assert reply.refusal == {"reason": "content_filter"}

    def test_the_chatgpt_plan(self):
        reply = _final(Plan([ev("response.output_text.delta", delta="half"),
                             _incomplete("content_filter")]), "CHATGPT")
        assert (reply.text, reply.finish_reason) == ("half", "refused")
        assert reply.refusal == {"reason": "content_filter"}

    @pytest.mark.parametrize("client, provider", [
        (_anthropic(TEXT, "end_turn"), "ANTHROPIC"),
        (_anthropic(TEXT, "max_tokens"), "ANTHROPIC"),
        (_google("STOP"), "GOOGLE"),
        (_google("MAX_TOKENS"), "GOOGLE"),
        (_openai(_openai_chunks("stop")), "OPENAI"),
        (_openai(_openai_chunks("length")), "OPENAI"),
    ])
    def test_any_other_ending_carries_nothing(self, client, provider):
        reply = _final(client, provider)
        assert reply.finish_reason != "refused"
        assert reply.refusal is None

    def test_a_reply_withheld_whole_is_still_an_error(self):
        """§126's NR3, with the category it did not name before."""
        with pytest.raises(NoReply) as caught:
            _final(_anthropic_stopped([]), "ANTHROPIC")
        assert caught.value.kind == "refused"
        assert caught.value.refusal == RECORD
        assert ("ANTHROPIC withheld the reply (stop_reason refusal, category "
                "cyber): no text") in str(caught.value)
        assert f"It said: {SAID}" in str(caught.value)

    def test_what_it_said_is_redacted_one_line_and_bounded(self):
        """It is stored and printed, so it takes §126's excerpt rule."""
        said = ("see \x1b[2J\x07https://u:s3cret-planted@host.invalid/x\n"
                + "y" * 900)
        reply = _final(_anthropic_stopped(TEXT, explanation=said),
                       "ANTHROPIC")
        kept = reply.refusal["said"]
        assert "s3cret-planted" not in kept
        assert not {"\n", "\x1b", "\x07"} & set(kept)
        assert len(kept) <= 300


# ===========================================================================
# ---- SF5: a policy error code is the same stop ----------------------------
# ===========================================================================

class _StreamError(Exception):
    """What the openai SDK raises for an error inside an open stream: its
    base `APIError`, with the error object as `body` and no status."""

    def __init__(self, body):
        super().__init__(body.get("message"))
        self.body = body


_StreamError.__name__ = "APIError"

CYBER = {"code": "cyber_policy", "message": SAID}


def _breaks(chunks, error):
    def stream(**kwargs):
        yield from chunks
        raise error
    return SimpleNamespace(chat=SimpleNamespace(
        completions=SimpleNamespace(create=stream)))


def _refuses(error):
    calls = []

    def create(**kwargs):
        calls.append(kwargs)
        raise error
    client = SimpleNamespace(chat=SimpleNamespace(
        completions=SimpleNamespace(create=create)))
    return client, calls


class TestAPolicyCode:

    @pytest.mark.parametrize("body, expected", [
        (CYBER, ("cyber_policy", "cyber", SAID)),
        ({"error": CYBER}, ("cyber_policy", "cyber", SAID)),
        ({"code": "bio_policy"}, ("bio_policy", "bio", None)),
        ({"code": "content_filter"}, ("content_filter", None, None)),
        ({"code": 403, "message": "m",
          "metadata": {"error_type": "refusal"}}, ("refusal", None, "m")),
        # Not content: each of these keeps the rule it had.
        ({"code": "server_error", "message": "cyber_policy"}, None),
        ({"code": 403, "message": "Forbidden"}, None),
        ({"code": "invalid_prompt"}, None),
        ({"code": 403, "metadata": {"error_type": "permission_denied"}}, None),
        ({"code": ["cyber_policy"]}, None),
        ({"metadata": {"error_type": ["refusal"]}}, None),
        ("cyber_policy", None),
        (None, None),
    ])
    def test_which_error_objects_say_so(self, body, expected):
        assert provider_errors.content_refusal(body) == expected

    def test_the_persons_own_text_is_not_quoted_back(self, providers):
        """A moderation flag carries the flagged words beside its reason."""
        client, _ = _refuses(StatusError(403, {
            "code": 403, "message": "flagged",
            "metadata": {"error_type": "content_policy_violation",
                         "flagged_input": "the persons words"}}))
        with pytest.raises(NoReply) as caught:
            _final(client, "OPENAI")
        assert "the persons words" not in str(caught.value)

    def test_one_in_an_open_stream_keeps_the_text(self, providers,
                                                  monkeypatch):
        """And the usage that never came is not D21's missing count."""
        monkeypatch.setattr("core.client.load_provider_data", lambda: {
            "OPENAI": {"supports_stream_usage": True}})
        reply = _final(_breaks(_openai_chunks(None)[:1], _StreamError(CYBER)),
                       "OPENAI")
        assert (reply.text, reply.finish_reason) == ("half an answ", "refused")
        assert reply.refusal == {**RECORD, "reason": "cyber_policy"}
        assert set(reply.usage_unreported) == {"input_tokens",
                                               "output_tokens"}

    def test_one_before_any_text_is_the_clear_error(self, providers):
        with pytest.raises(NoReply) as caught:
            _final(_breaks([], _StreamError(CYBER)), "OPENAI")
        assert "(error code cyber_policy, category cyber)" in str(caught.value)
        assert not provider_errors.is_transient(caught.value)

    def test_one_that_refused_the_request_is_too(self, providers):
        """Asked before the effort resend, whose test is the word
        "reasoning" in a 400: this sentence has it, and one request goes."""
        client, calls = _refuses(StatusError(400, {
            "code": "cyber_policy", "message": "Flagged by reasoning checks"}))
        with pytest.raises(NoReply):
            for _ in call_model_stream(client, "OPENAI", "m", [], "sys", [],
                                       effort="high"):
                pass
        assert len(calls) == 1

    def test_any_other_stream_error_still_raises_as_it_was(self, providers):
        error = _StreamError({"code": "server_error", "message": "busy",
                              "type": "server_error"})
        with pytest.raises(_StreamError) as caught:
            _final(_breaks(_openai_chunks(None)[:1], error), "OPENAI")
        assert caught.value is error
        assert provider_errors.is_transient(error)

    @pytest.mark.parametrize("event", [
        ev("error", code="cyber_policy", message=SAID),
        ev("response.failed", response=SimpleNamespace(
            error=ev("x", code="cyber_policy", message=SAID))),
    ], ids=["error", "response.failed"])
    def test_the_plans_two_error_events(self, providers, plan_sign_in, event):
        """Neither names a type, so both were read as a dropped connection
        and the same request was sent twice more."""
        reply = _final(Plan([ev("response.output_text.delta", delta="half"),
                             event]), "CHATGPT")
        assert (reply.text, reply.finish_reason) == ("half", "refused")
        assert reply.refusal["category"] == "cyber"
        with pytest.raises(NoReply):
            _final(Plan([event]), "CHATGPT")

    def test_the_plan_refusing_the_request(self, providers, plan_sign_in):
        plan = Plan(StatusError(400, {"error": CYBER}))
        with pytest.raises(NoReply):
            _final(plan, "CHATGPT")
        assert len(plan.requests) == 1


# ===========================================================================
# ---- SF1, SF3: the loop ends the turn and runs nothing --------------------
# ===========================================================================

CALLS = [{"id": "t1", "name": "get_time", "input": {}},
         {"id": "t2", "name": "write", "input": {"path": "a"}}]


@pytest.fixture
def loop(mocker):
    mocker.patch("core.loop.api_initialization", return_value=object())
    from tools.registry import registry
    dispatch = mocker.patch.object(registry, "dispatch",
                                   return_value={"result": "12:00"})

    def script(*responses, memory=None, max_total_tokens=None):
        fake = make_stream_sequence(*responses)
        mocker.patch("core.loop.call_model_stream", side_effect=fake)
        events = list(RunAgentLoop._run(
            memory=memory or FakeMemory(), system_prompt="ignored",
            provider_name="ANTHROPIC", model="m", context=None, max_steps=10,
            max_total_tokens=max_total_tokens))
        return SimpleNamespace(calls=fake.calls, events=events,
                               last=events[-1], dispatch=dispatch)
    return script


class TestTheLoop:

    def test_it_ends_as_refused_with_the_text(self, loop):
        ran = loop(_stopped(), make_model_response(text="never sent"))
        assert ran.calls == 1
        assert ran.last.stop_reason == "refused"
        assert ran.last.final_response.stop_reason == "refused"
        assert ran.last.final_response.text == "half an answ"

    def test_a_reply_that_finished_is_still_complete(self, loop):
        assert loop(make_model_response(text="x")).last.stop_reason \
            == "complete"

    def test_no_call_in_it_runs_and_each_is_answered(self, loop,
                                                     fake_storage):
        from core.memory import ConversationMemory
        memory = ConversationMemory()
        ran = loop(_stopped(tool_calls=CALLS), memory=memory)
        ran.dispatch.assert_not_called()
        assert ran.calls == 1
        assert not [e for e in ran.events if e.tool_call_start]
        assert [e.tool_result for e in ran.events if e.tool_result] == [
            {"id": "t1", "result": {"error": NOT_RUN}},
            {"id": "t2", "result": {"error": NOT_RUN}}]
        rows = fake_storage.archive_history(memory.thread_id)
        assert [(r["role"], r.get("tool_call_id")) for r in rows] == [
            ("assistant", None), ("tool", "t1"), ("tool", "t2")]

    def test_the_rows_are_written_before_a_reader_can_leave(
            self, loop, mocker, fake_storage):
        """#42: a consumer gone at the first event leaves every call
        answered, or the thread can't be continued."""
        from core.memory import ConversationMemory
        memory = ConversationMemory()
        mocker.patch("core.loop.api_initialization", return_value=object())
        mocker.patch("core.loop.call_model_stream", side_effect=
                     make_stream_sequence(_stopped("", tool_calls=CALLS)))
        run = RunAgentLoop._run(
            memory=memory, system_prompt="s", provider_name="ANTHROPIC",
            model="m", context=None, max_steps=2)
        assert next(run).tool_result["id"] == "t1"
        run.close()
        assert [r["role"] for r in fake_storage.archive_history(
            memory.thread_id)] == ["assistant", "tool", "tool"]

    def test_it_is_told_before_the_spend_cap(self, loop):
        ran = loop(_stopped(tool_calls=CALLS, usage={
            "input_tokens": 50, "output_tokens": 50}), max_total_tokens=10)
        assert ran.last.stop_reason == "refused"
        assert ran.last.final_response.turn_billed_tokens == 100

    def test_a_call_in_a_reply_that_finished_still_runs(self, loop):
        ran = loop(make_model_response(tool_calls=CALLS[:1]),
                   make_model_response(text="noon"))
        assert ran.dispatch.call_count == 1
        assert ran.last.stop_reason == "complete"


def test_the_sixth_stop_reason_is_named_in_the_event_comment():
    import inspect

    import core.events
    assert '"cancelled" | "max_tokens" | "refused"' in inspect.getsource(
        core.events)


# ===========================================================================
# ---- SF4: stored, replayed, resumed ---------------------------------------
# ===========================================================================

def _thread(reply, kind="chat"):
    from core.memory import ConversationMemory
    memory = ConversationMemory(kind=kind)
    memory.add_user_message("the question")
    memory.add_assistant_message(reply)
    return memory


class TestTheStoredTurn:

    def test_it_says_it_was_stopped_and_why(self, fake_storage):
        memory = _thread(_stopped())
        row = fake_storage.archive_history(memory.thread_id)[-1]
        assert (row["finish_reason"], row["refusal"]) == ("refused", RECORD)
        assert memory.messages[-1] == row

    def test_a_reply_that_finished_is_written_as_before(self, fake_storage):
        memory = _thread(make_model_response(text="whole"))
        assert fake_storage.archive_history(memory.thread_id)[-1] == {
            "role": "assistant", "text": "whole", "tool_calls": []}

    @pytest.mark.parametrize("stored, extra", [
        ({"finish_reason": "refused", "refusal": RECORD},
         {"finish_reason": "refused", "refusal": RECORD}),
        ({"finish_reason": "refused"}, {"finish_reason": "refused"}),
        ({"finish_reason": "refused", "refusal": "text"},
         {"finish_reason": "refused"}),
        ({"finish_reason": "length"}, {"finish_reason": "length"}),
        ({"finish_reason": "other"}, {}),
        ({}, {}),
    ])
    def test_storage_reads_back_what_was_written(self, stored, extra):
        message = storage._to_neutral({
            "role": "assistant", "tool_call_id": None, "thinking": None,
            "name": None, "content": json.dumps({"text": "a", "tool_calls": [], **stored})})
        assert message == {"role": "assistant", "text": "a",
                           "tool_calls": [], **extra}

    @pytest.mark.parametrize("provider", ["ANTHROPIC", "OPENAI", "CHATGPT"])
    def test_the_mark_never_reaches_a_provider(self, provider):
        from core.client import _messages_for_provider
        row = {"role": "assistant", "text": "half", "tool_calls": []}
        marked = {**row, "finish_reason": "refused", "refusal": RECORD}
        assert _messages_for_provider(provider, [marked], "m", False) \
            == _messages_for_provider(provider, [row], "m", False)

    def test_replay_draws_the_line_the_live_turn_drew(self, fake_storage):
        from core.replay import replay_entries
        memory = _thread(_stopped())
        assert [entry[:2] for entry in replay_entries(memory.thread_id)] == [
            ("user", "the question"), ("assistant", "half an answ"),
            ("system", f"[stopped early: refused{NOTE}]")]

    def test_replay_of_a_finished_or_cut_turn_is_as_it_was(self,
                                                           fake_storage):
        from core.replay import replay_entries
        cut = make_model_response(text="cut")
        cut.finish_reason = "length"
        for reply in (make_model_response(text="whole"), cut):
            entries = replay_entries(_thread(reply).thread_id)
            assert "system" not in [entry[0] for entry in entries]


class TestAResumedPass:

    def _model(self, mocker, *replies):
        mocker.patch("core.loop.api_initialization", return_value=object())
        sent, fake = [], make_stream_sequence(*replies)

        def model_call(*args, **kw):
            sent.append(args[3][-1]["content"])
            return fake(*args, **kw)
        mocker.patch("core.loop.call_model_stream", side_effect=model_call)
        return sent

    def test_the_tail_says_it_was_stopped(self, fake_storage):
        assert resume.thread_tail(_thread(_stopped()).thread_id) == (
            "refused", "half an answ")

    def test_it_asks_once_for_the_whole_answer(self, mocker, fake_storage):
        thread = _thread(_stopped(HALF_JSON), "research_pass").thread_id
        sent = self._model(mocker, make_model_response(text="[]"))
        trace = []
        assert drain(orchestrator._run_pass_with_json_retry(
            "Pass 2", None, "m", "TESTV1", trace=trace,
            resume_thread=thread)) == "[]"
        assert sent == [
            "Your last answer was stopped by the provider before it "
            "finished, so none of it can be used. Give your complete answer "
            "again, from the beginning, in the form the task asks for."]
        assert trace[0].startswith(
            "Pass 2: resumed in its own thread; the answer stored there was "
            "stopped by its provider")

    def test_stopped_again_it_fails(self, mocker, fake_storage):
        thread = _thread(_stopped(HALF_JSON), "research_pass").thread_id
        sent = self._model(mocker, _stopped(HALF_JSON),
                           make_model_response(text="[]"))
        with pytest.raises(ValueError) as caught:
            drain(orchestrator._run_pass_with_json_retry(
                "Pass 2", None, "m", "TESTV1", resume_thread=thread))
        assert type(caught.value).__name__ == "RefusedAnswer"
        assert len(sent) == 1


# ===========================================================================
# ---- SF6: a pass, a study, a subagent -------------------------------------
# ===========================================================================

class TestAJsonAnswerThatWasStopped:

    def test_it_fails_with_no_corrective(self):
        turn = _turns(make_model_response(text="[]"))
        with pytest.raises(ValueError) as caught:
            drain(json_retry.stream_until_json(
                _ended(HALF_JSON), "Pass 2", turn=turn))
        assert turn.sent == []
        assert type(caught.value).__name__ == "RefusedAnswer"
        message = str(caught.value)
        assert message.startswith(
            f"Pass 2's provider stopped the reply for its content before it "
            f"finished{TOLD} -- what it returned is not usable (")
        assert "max_tokens" not in message

    def test_one_that_still_parses_is_used_and_traced(self):
        trace = []
        assert drain(json_retry.stream_until_json(
            _ended("[]"), "Pass 2", turn=_turns(), trace=trace)) == "[]"
        assert trace == [
            f"Pass 2: its provider stopped the reply for its content{TOLD} "
            f"-- what it returned still parses and passes its check; using "
            f"it."]

    @pytest.mark.parametrize("retries", [1, 2])
    def test_a_stopped_corrective_reply_ends_the_retries(self, retries):
        turn = _turns(_ended(HALF_JSON), make_model_response(text="[]"))
        with pytest.raises(ValueError) as caught:
            drain(json_retry.stream_until_json(
                make_model_response(text="not json"), "Pass 2", turn=turn,
                max_retries=retries))
        assert type(caught.value).__name__ == "RefusedAnswer"
        assert len(turn.sent) == 1

    def test_the_pass_leaves_it_to_that_loop(self, mocker, fake_storage):
        """One line about it, and not one that says it carries on with a
        half answer."""
        mocker.patch("core.loop.api_initialization", return_value=object())
        mocker.patch("core.loop.call_model_stream",
                     side_effect=make_stream_sequence(_stopped("[]")))
        trace = []
        assert drain(orchestrator._run_pass_with_json_retry(
            "Pass 2", "in", "m", "TESTV1", trace=trace)) == "[]"
        assert not [line for line in trace if "STOPPED" in line]
        assert len([line for line in trace if "using it" in line]) == 1

    def test_it_is_not_a_cut_answer(self):
        """A batched pass asks a `CutOffAnswer` again in halves."""
        assert not issubclass(json_retry.RefusedAnswer,
                              json_retry.CutOffAnswer)


class TestThePipeline:

    def test_a_stopped_pass_2_fails_the_run_after_one_call(self, pipeline):
        result = pipeline(_stopped(HALF_JSON), make_model_response(text="[]"),
                          real={"Pass 2"})
        assert type(result.error).__name__ == "RefusedAnswer"
        assert len(result.sent) == 1
        assert [s for s, _ in result.statuses] == ["failed"]

    def test_from_the_wire(self, pipeline):
        result = pipeline(chunks=[
            _openai_chunks("content_filter", text=HALF_JSON),
            _openai_chunks("stop", text="[]")], real={"Pass 2"})
        assert type(result.error).__name__ == "RefusedAnswer"
        assert len(result.sent) == 1

    def test_a_stopped_pass_1_is_traced_and_feeds_pass_2(self, pipeline):
        """The locked rule for a pass that ended early with text."""
        result = pipeline(_stopped("The answer, stopped in the mid"),
                          real={"Pass 1"})
        assert result.error is None
        assert "stopped in the mid" in result.inputs["Pass 2"][0]
        assert (f"Pass 1: STOPPED (refused) -- its provider stopped the "
                f"reply for its content before it finished{TOLD} -- "
                f"continuing with what it returned.") in result.run.trace

    def test_a_pass_1_stopped_at_its_calls_fails_at_once(self, pipeline):
        result = pipeline(_stopped("", tool_calls=CALLS[:1]),
                          make_model_response(text="never sent"),
                          real={"Pass 1"})
        assert type(result.error).__name__ == "RefusedAnswer"
        assert "it had written no text" in str(result.error)
        assert len(result.sent) == 1


def test_a_stopped_batch_is_not_asked_in_halves(harness):
    """The control is test_claim_batches.py's own: the same batch, cut by
    the ceiling, is."""
    harness.model.cut_as = "refused"
    harness.model.cut["Pass 3a"] = lambda ids: len(ids) > 1
    run = harness.drive()
    assert type(run.error).__name__ == "RefusedAnswer"
    assert harness.model.asked_by("Pass 3a") == [["C1", "C3"]]


def test_a_stopped_second_draft_leaves_the_first_standing():
    rows = [{"role": "assistant", "text": "The first draft."},
            {"role": "user", "content": "read on",
             "harness": {"kind": unread_pages.KIND}},
            {"role": "assistant", "text": "The second dr", "tool_calls": [],
             "finish_reason": "refused"}]
    standing = unread_pages.standing(rows)
    assert standing.text == "The first draft."
    assert standing.why == (
        "the provider stopped the second draft for its content")


def test_a_study_names_the_ending():
    from core.reasoning.study_run import _stop
    assert _stop(_ended(), "half") == "stopped by the provider for its content"


def test_a_subagents_parent_is_told():
    from agents.subagent_tool import _stopped_early
    assert _stopped_early(_ended(), 5) == (
        f"The subagent did not finish: its provider stopped its last reply "
        f"for its content{TOLD}. What it returned is its last message, not a "
        f"finished answer.")


# ===========================================================================
# ---- SF7: a stopped summary replaces nothing ------------------------------
# ===========================================================================

class TestAStoppedSummary:

    def _fold(self, mocker, fake_storage, tier, *replies):
        from core import compaction, config_loader
        from core.memory import ConversationMemory
        from tests.test_compaction import OVERRIDES
        from tests.test_compaction import _thread as long_thread
        config_loader.initialize(str(tier))
        fake = make_stream_sequence(*replies)
        mocker.patch("core.loop.api_initialization", return_value=object())
        mocker.patch("core.loop.call_model_stream", side_effect=fake)
        memory = ConversationMemory()
        long_thread(memory)
        outcome = compaction.compact(memory, "claude-sonnet-5", "ANTHROPIC",
                                     overrides=OVERRIDES)
        stored = fake_storage.latest_checkpoint(memory.thread_id)
        return outcome, stored, fake.calls

    def test_it_skips_the_fold_and_asks_once(self, mocker, fake_storage,
                                            real_harness_tier):
        outcome, stored, calls = self._fold(
            mocker, fake_storage, real_harness_tier,
            _stopped("The first half of a"),
            make_model_response(text="never sent"))
        assert outcome["kind"] == "compaction_failed"
        assert stored is None
        assert calls == 1

    def test_a_whole_one_before_it_is_used(self, mocker, fake_storage,
                                           real_harness_tier):
        _, stored, calls = self._fold(
            mocker, fake_storage, real_harness_tier,
            make_model_response(text="w" * 5000),
            _stopped("Shorter, but on"), make_model_response(text="never"))
        assert stored["summary_text"].endswith("w" * 5000)
        assert calls == 2


# ===========================================================================
# ---- SF2: both shells say it ----------------------------------------------
# ===========================================================================

class TestTheShells:

    def test_the_cli(self, mocker, capsys, fake_storage, cli_stdin):
        import main
        response = _ended(turn_billed_tokens=70_020)
        response.thread_id = uuid4()
        mocker.patch.object(main.RunAgentLoop, "run_agent_conversation",
                            return_value=response)
        cli_stdin("hello")
        main.run_chat(response.thread_id, "ANTHROPIC", "m")
        out = capsys.readouterr().out
        assert (f"[stopped early: refused{NOTE} — billed 70,020 this "
                f"turn") in out, out[-400:]

    def test_the_cli_prints_no_control_the_provider_sent(
            self, mocker, capsys, fake_storage, cli_stdin):
        import main
        response = _ended(record={"reason": "refusal",
                                  "said": "no\x1b[2J\x07 thanks"})
        response.thread_id = uuid4()
        mocker.patch.object(main.RunAgentLoop, "run_agent_conversation",
                            return_value=response)
        cli_stdin("hello")
        main.run_chat(response.thread_id, "ANTHROPIC", "m")
        out = capsys.readouterr().out
        assert "It said: no thanks" in out
        assert "\x1b[2J" not in out and "\x07" not in out

    @pytest.mark.asyncio
    async def test_the_tui(self):
        from core.events import LoopEvent
        from tui.app import LoopEventMessage, VenastineApp

        app = VenastineApp("ANTHROPIC", "test-model", {})
        async with app.run_test(size=(120, 24)) as pilot:
            app._busy = True
            app.post_message(LoopEventMessage(LoopEvent(
                final_response=_ended(), stop_reason="refused")))

            def lines():
                return [t for r, t in app._transcript._entries
                        if r == "system" and "stopped early" in t]
            assert await settle(pilot, lambda: bool(lines()))
            assert lines() == [f"[stopped early: refused{NOTE}]"]
