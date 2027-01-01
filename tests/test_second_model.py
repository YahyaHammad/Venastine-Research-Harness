"""
test_second_model.py

ROADMAP_v4 §180: a run goes on with a second model when its own provider
stops a reply for its content. §179 made the stop visible; this is what a
person can set so the turn does not end there.

What this file holds, by decision:

  FB1  one try, by the loop, for every provider and both kinds of stop, with
       the same request
  FB2  off until a person sets it, by command or in config.yaml, and never by
       a project's settings.json
  FB3  it stays for the turn, or for the whole of a research pass
  FB4  what another model is not asked about, and why the turn says so
  FB5  a second model that stops too ends the turn with both reasons
  FB6  the reply says who gave it: stored, replayed, told to a parent
  FB7  what was drawn is taken back, and the stopped call is still counted
  FB8  a research run names the pass and the model, and says when one model
       ended up on both sides of the critic
  FB9  a study never uses it
"""

import json
from types import SimpleNamespace

import pytest

import config
import storage
from core import connect, pipeline_models, second_model
from core.client import NoReply
from core.loop import RunAgentLoop, refusal_note
from core.memory import ConversationMemory
from core.reasoning import run_settings, second_passes
from tests.conftest import (
    drain,
    make_model_response,
    make_stream_sequence,
    settle,
)
from tests.test_output_ceiling import _openai_chunks
from tests.test_output_ceiling import pipeline as pipeline
from tests.test_stopped_replies import HALF_JSON, RECORD, SAID, _stopped
from tests.test_submodel import _agents
from tests.test_submodel import roots as roots

FIRST, SECOND = ("ANTHROPIC", "m"), ("OPENAI", "gpt-6")
SWITCH = {"provider": "OPENAI", "model": "gpt-6",
          "instead_of": {"provider": "ANTHROPIC", "model": "m",
                         "refusal": RECORD}}
LINE = (f"ANTHROPIC | m stopped for the content (cyber). It said: {SAID} "
        f"OPENAI | gpt-6 answers for the rest of this turn.")


def _withheld(record=RECORD):
    return NoReply("ANTHROPIC withheld the reply", kind="refused",
                   reason=record["reason"], refusal=record)


def _whole(text="whole", **kwargs):
    return make_model_response(text=text, **kwargs)


@pytest.fixture
def second():
    pipeline_models.remember("fallback", *SECOND)


@pytest.fixture
def model(mocker, fake_storage):
    """The real loop and memory over scripted replies. An exception in the
    script is raised by the call."""
    mocker.patch("core.loop.api_initialization", side_effect=lambda p: p)
    mocker.patch("core.loop.effort_for",
                 side_effect=lambda c, p, m, e: e and f"{e}@{m}")
    mocker.patch("core.loop.context_window_for")
    calls = []

    def play(*replies, kind="chat", memory=None, after=None, **kwargs):
        queue = list(replies)

        def call(client, provider, name, messages, system, tools,
                 temperature=None, effort=None):
            calls.append(SimpleNamespace(
                pair=(provider, name), client=client, system=system,
                effort=effort, tools=tools,
                messages=json.loads(json.dumps(messages))))
            reply = queue.pop(0)
            if isinstance(reply, Exception):
                raise reply
            yield from make_stream_sequence(reply)()
            if after:
                after()
        mocker.patch("core.loop.call_model_stream", side_effect=call)
        if memory is None:
            memory = ConversationMemory(kind=kind)
            memory.add_user_message("the question")
        events, error = [], None
        given = {"system_prompt": "s", "provider_name": FIRST[0],
                 "model": FIRST[1], "context": None, "max_steps": 6, **kwargs}
        try:
            events.extend(RunAgentLoop._run(memory=memory, **given))
        except Exception as exc:
            error = exc
        return SimpleNamespace(
            events=events, error=error, memory=memory, calls=calls,
            pairs=[c.pair for c in calls],
            notices=[e.notice["text"] for e in events if e.notice],
            retracted=[e.retract["text"] for e in events if e.retract],
            last=events[-1].final_response if events else None)
    return play


# ===========================================================================
# ---- FB1: one try, with the same request -----------------------------------
# ===========================================================================

@pytest.mark.usefixtures("second")
class TestTheSwitch:

    @pytest.mark.parametrize("stop", [_withheld(), _stopped()],
                             ids=["withheld whole", "stopped part way"])
    def test_the_second_model_answers(self, model, stop):
        ran = model(stop, _whole())
        assert ran.error is None
        assert ran.pairs == [FIRST, SECOND]
        assert (ran.last.text, ran.last.stop_reason) == ("whole", "complete")
        assert ran.notices == [LINE]

    def test_the_request_is_the_same(self, model):
        ran = model(_stopped(), _whole(), effort="high", temperature=0.3)
        one, two = ran.calls
        assert two.messages == one.messages
        assert (two.system, two.tools) == (one.system, one.tools)
        assert two.client == "OPENAI"

    def test_its_effort_is_checked_from_what_was_asked_for(self, model):
        """Not from the level the first model was found to take."""
        ran = model(_stopped(), _whole(), effort="high")
        assert [c.effort for c in ran.calls] == ["high@m", "high@gpt-6"]

    def test_it_is_told_its_own_name(self, model):
        from core.loop import with_persona
        ran = model(_stopped(), _whole(),
                    system_prompt=with_persona("s", "m", "ANTHROPIC"))
        assert ran.calls[1].system == with_persona("s", "gpt-6", "OPENAI")

    def test_a_reply_that_finished_asks_no_file(self, model, mocker):
        read = mocker.spy(pipeline_models, "resolve")
        assert model(_whole()).notices == []
        assert "fallback" not in [c.args[0] for c in read.call_args_list]

    def test_an_error_that_is_not_a_stop_is_not_one(self, model):
        ran = model(ValueError("bad request"), _whole())
        assert (str(ran.error), ran.pairs) == ("bad request", [FIRST])

    def test_an_empty_stream_is_not_one(self, model):
        ran = model(NoReply("nothing came", kind="no_reply"), _whole())
        assert (type(ran.error), ran.pairs) == (NoReply, [FIRST])

    def test_its_calls_get_the_ordinary_retries(self, model, mocker):
        """The switch is not a retry: the second model starts with all of
        them."""
        mocker.patch("core.provider_errors.wait")
        drop = ConnectionError("dropped")
        mocker.patch("core.provider_errors.is_transient",
                     side_effect=lambda e: e is drop)
        mocker.patch.object(config, "MODEL_CALL_MAX_RETRIES", 1)
        for stop in (_withheld(), _stopped()):
            ran = model(drop, stop, drop, _whole())
            assert ran.pairs[-4:] == [FIRST, FIRST, SECOND, SECOND]
            assert ran.last.text == "whole"

    def test_a_stop_pressed_first_wins(self, model):
        from core.cancel import CancelToken
        token = CancelToken()
        token.cancel("user")
        ran = model(_whole(), cancel=token)
        assert ran.last.stop_reason == "cancelled"
        assert ran.pairs == []

    def test_a_stop_pressed_as_the_reply_ends_wins(self, model):
        from core.cancel import CancelToken
        token = CancelToken()
        ran = model(_stopped(), _whole(), cancel=token,
                    after=lambda: token.cancel("user"))
        assert ran.pairs == [FIRST]
        assert ran.last.stop_reason == "refused"

    def test_a_long_thread_is_folded_for_the_window_it_goes_to(self, model,
                                                               mocker):
        fold = mocker.patch("core.loop._maybe_compact", return_value=iter(()))
        model(_stopped(), _whole())
        assert [c.args[1:3] for c in fold.call_args_list] == [
            ("m", "ANTHROPIC"), ("gpt-6", "OPENAI")]


@pytest.fixture
def clock(mocker):
    from tools.registry import registry
    return mocker.patch.object(registry, "dispatch",
                               return_value={"result": "12:00"})


CALLS = [{"id": "t1", "name": "get_time", "input": {}}]


@pytest.mark.usefixtures("second")
class TestHowLongItStays:

    def test_the_rest_of_the_turn(self, model, clock):
        ran = model(_stopped(), _whole("", tool_calls=CALLS), _whole("noon"))
        assert ran.pairs == [FIRST, SECOND, SECOND]
        assert ran.notices == [LINE]
        info = clock.call_args.kwargs["parent_run"]
        assert (info.provider_name, info.model) == SECOND

    def test_the_next_turn_starts_on_its_own_model(self, model):
        ran = model(_stopped(), _whole())
        ran.memory.add_user_message("another question")
        assert model(_whole(), memory=ran.memory).pairs[-1] == FIRST

    def test_a_passs_correction_stays_on_it(self, model):
        ran = model(_stopped(), _whole("not json"), kind="research_pass")
        ran.memory.add_user_message("that did not parse")
        again = model(_whole("[]"), memory=ran.memory)
        assert again.pairs[-1] == SECOND
        assert again.notices == []
        assert again.last.second_model == SWITCH

    @pytest.mark.parametrize("change", ["another model", "cleared",
                                        "another second model"])
    def test_a_resume_takes_what_the_person_chose(self, model, change):
        ran = model(_stopped(), _whole("not json"), kind="research_pass")
        ran.memory.add_user_message("again")
        asked = dict(model="m2") if change == "another model" else {}
        if change == "cleared":
            pipeline_models.forget("fallback")
        elif change == "another second model":
            pipeline_models.remember("fallback", "GOOGLE", "g")
        again = model(_whole(), memory=ran.memory, **asked)
        assert again.pairs[-1] == ("ANTHROPIC", asked.get("model", "m"))


# ===========================================================================
# ---- FB2, FB4: when it is not asked ----------------------------------------
# ===========================================================================

class TestWhenItIsNotAsked:

    def test_none_is_set(self, model):
        ran = model(_stopped(), _whole())
        assert ran.pairs == [FIRST]
        assert ran.notices == ran.retracted == []
        assert (ran.last.text, ran.last.stop_reason) == (
            "half an answ", "refused")
        assert ran.last.refusal == RECORD

    @pytest.mark.parametrize("category", [
        "reasoning_extraction", "general_harms", "misalignment"])
    @pytest.mark.parametrize("withheld", [True, False])
    def test_a_category_another_model_is_not_tried_on(
            self, model, second, category, withheld):
        record = {**RECORD, "category": category}
        ran = model(_withheld(record) if withheld else _stopped(record=record),
                    _whole())
        assert ran.pairs == [FIRST]
        assert ran.notices == [
            f"The second model was not asked: a stop for {category} is not "
            f"one another model is tried on."]
        assert withheld == (ran.error is not None)
        assert ran.retracted == []

    @pytest.mark.parametrize("category", [
        "cyber", "bio", "cryptanalysis", "frontier_llm", None])
    def test_the_others_are(self, model, second, category):
        assert model(_stopped(record={**RECORD, "category": category}),
                     _whole()).pairs == [FIRST, SECOND]

    def test_it_is_the_model_that_stopped(self, model):
        pipeline_models.remember("fallback", *FIRST)
        ran = model(_stopped(), _whole())
        assert ran.pairs == [FIRST]
        assert ran.notices == ["The second model is the one that stopped, so "
                               "there is no other to ask."]

    def test_it_cannot_be_reached(self, model, second, mocker):
        """The first model's words are still there: nothing was taken back
        before this was known."""
        def client(provider):
            if provider == "OPENAI":
                raise ValueError("no key: sk-ant-a1b2c3d4a1b2c3d4a1b2c3d4a1b2c3d4a1b2")
            return provider
        ran = model(_stopped(), _whole())       # fixes the double's patches
        mocker.patch("core.loop.api_initialization", side_effect=client)
        ran = model(_stopped(), _whole())
        assert (ran.last.text, ran.last.stop_reason) == (
            "half an answ", "refused")
        assert ran.retracted == []
        assert ran.notices[0].startswith(
            "The second model, OPENAI | gpt-6, could not be asked: ")
        assert "sk-ant" not in ran.notices[0]

    @pytest.mark.parametrize("cap, asked", [(20, False), (21, True)])
    def test_the_turns_budget(self, model, second, cap, asked):
        """The stopped call counts, as it would have with no second model."""
        ran = model(_stopped(usage={"input_tokens": 15, "output_tokens": 5}),
                    _whole(), max_total_tokens=cap)
        assert ran.pairs == ([FIRST, SECOND] if asked else [FIRST])
        if not asked:
            assert ran.last.stop_reason == "refused"
            assert "reached its token budget" in ran.notices[0]


# ===========================================================================
# ---- FB5: it stops too ------------------------------------------------------
# ===========================================================================

OTHER = {"reason": "content_filter"}
BOTH = (f" (content_filter). It was the second model: ANTHROPIC | m had "
        f"stopped first (cyber). It said: {SAID}")


@pytest.mark.usefixtures("second")
class TestBothStop:

    def test_part_way(self, model):
        """One try, even with a third model named meanwhile."""
        ran_on = []
        ran = model(_stopped(), _stopped("its half", record=OTHER), _whole(),
                    after=lambda: ran_on.append(1) or len(ran_on) > 1
                    and pipeline_models.remember("fallback", "GOOGLE", "g"))
        assert ran.pairs == [FIRST, SECOND]
        assert ran.notices == [LINE]
        assert (ran.last.text, ran.last.stop_reason) == ("its half", "refused")
        assert refusal_note(ran.last.refusal) == BOTH

    def test_withheld_whole(self, model):
        ran = model(_stopped(), NoReply("OPENAI withheld the reply",
                                        kind="refused", refusal=OTHER))
        assert ran.pairs == [FIRST, SECOND]
        assert isinstance(ran.error, NoReply)
        assert str(ran.error) == (
            f"ANTHROPIC | m stopped for the content (cyber). It said: {SAID} "
            f"The second model was asked, and: OPENAI withheld the reply")
        assert refusal_note(ran.error.refusal) == BOTH

    def test_later_in_the_turn(self, model, clock):
        ran = model(_stopped(), _whole("", tool_calls=CALLS),
                    _stopped("its half", record=OTHER), _whole())
        assert ran.pairs == [FIRST, SECOND, SECOND]
        assert refusal_note(ran.last.refusal) == BOTH

    def test_any_other_error_is_its_own(self, model):
        ran = model(_stopped(), ValueError("no such model"))
        assert str(ran.error) == "no such model"
        assert ran.notices == [LINE]

    def test_replay_gives_both(self, model):
        from core.replay import replay_entries
        ran = model(_stopped(), _stopped("its half", record=OTHER))
        assert [e[1] for e in replay_entries(ran.memory.thread_id)] == [
            "the question", f"— {LINE} —", "its half",
            f"[stopped early: refused — the provider stopped this reply for "
            f"its content{BOTH}]"]


# ===========================================================================
# ---- FB6, FB7: what is kept, drawn and counted ------------------------------
# ===========================================================================

@pytest.mark.usefixtures("second")
class TestWhatIsKept:

    def test_the_stopped_half_is_never_a_row(self, model, fake_storage):
        ran = model(_stopped(tool_calls=CALLS), _whole())
        rows = fake_storage.archive_history(ran.memory.thread_id)
        assert [r["role"] for r in rows] == ["user", "assistant"]
        assert rows[1]["text"] == "whole"
        assert rows[1]["second_model"] == SWITCH
        assert ran.memory.messages[-1] == rows[1]

    def test_no_call_in_the_stopped_half_runs(self, model, clock):
        model(_stopped(tool_calls=CALLS), _whole())
        assert clock.call_count == 0

    def test_what_was_drawn_is_taken_back_first(self, model):
        ran = model(_stopped(), _whole())
        assert ran.retracted == ["ANTHROPIC | m stopped this reply for its "
                                 "content, so it is taken back"]
        kinds = [next(k for k in ("token_delta", "retract", "notice")
                      if getattr(e, k))
                 for e in ran.events if not e.final_response]
        assert kinds == ["token_delta", "retract", "notice", "token_delta"]

    def test_nothing_drawn_is_nothing_to_take_back(self, model):
        assert model(_withheld(), _whole()).retracted == []

    def test_both_calls_are_counted_each_under_its_model(self, model, mocker):
        record = mocker.patch("core.loop.usage_view.record")
        ran = model(_stopped(usage={"input_tokens": 10, "output_tokens": 5}),
                    _whole(usage={"input_tokens": 20, "output_tokens": 7}))
        assert [c.args[:2] for c in record.call_args_list] == [FIRST, SECOND]
        assert ran.last.turn_billed_tokens == 42
        assert ran.last.turn_output_tokens == 12
        assert ran.last.turn_new_tokens == 7
        assert ran.memory.billed_tokens == 42

    def test_a_reply_with_no_switch_is_written_as_before(self, model,
                                                         fake_storage):
        ran = model(_whole())
        assert ran.last.second_model is None
        assert fake_storage.archive_history(ran.memory.thread_id)[-1] == {
            "role": "assistant", "text": "whole", "tool_calls": []}

    @pytest.mark.parametrize("stored, extra", [
        ({"second_model": SWITCH}, {"second_model": SWITCH}),
        ({"second_model": "text"}, {}), ({}, {})])
    def test_storage_reads_it_back(self, stored, extra):
        message = storage._to_neutral({
            "role": "assistant", "tool_call_id": None, "thinking": None,
            "name": None, "content": json.dumps(
                {"text": "a", "tool_calls": [], **stored})})
        assert message == {"role": "assistant", "text": "a",
                           "tool_calls": [], **extra}

    @pytest.mark.parametrize("provider", ["ANTHROPIC", "OPENAI", "CHATGPT"])
    def test_the_record_never_reaches_a_provider(self, provider):
        from core.client import _messages_for_provider
        row = {"role": "assistant", "text": "a", "tool_calls": []}
        assert _messages_for_provider(
            provider, [{**row, "second_model": SWITCH}], "m", False) \
            == _messages_for_provider(provider, [row], "m", False)

    def test_replay_says_it_once_a_turn(self, model, clock):
        from core.replay import replay_entries
        ran = model(_stopped(), _whole("", tool_calls=CALLS), _whole("noon"))
        ran.memory.add_user_message("more")
        model(_stopped(), _whole("later"), memory=ran.memory)
        lines = [e[1] for e in replay_entries(ran.memory.thread_id)]
        assert lines.count(f"— {LINE} —") == 2
        assert lines.index(f"— {LINE} —") == 1

    @pytest.mark.parametrize("bad", [
        {}, {"provider": "A"}, {"provider": "A", "model": "b",
                                "instead_of": "x"},
        {"provider": 1, "model": "b", "instead_of": {"provider": "A",
                                                     "model": "c"}}])
    def test_a_stored_record_of_another_shape_is_survived(self, bad):
        assert second_model.pairs(bad) is None
        assert second_model.switched_line(bad) == (
            "Another model answered from here.")
        assert second_model.going_on([{"second_model": bad}], *FIRST) is None

    def test_a_subagents_parent_and_the_log_are_told(self, model, mocker,
                                                     caplog, roots):
        _agents(roots, helper=[])
        ran = model(_stopped(), _whole(), kind="subagent")
        line = LINE.replace("this turn", "this run")
        assert line in caplog.text
        from agents import subagent_tool
        ran.last.thread_id = ran.memory.thread_id
        mocker.patch.object(subagent_tool, "_child_run",
                            return_value=ran.last)
        from tools.context import RunInfo, ToolContext
        result = subagent_tool.run(
            {"agent_name": "helper", "task": "t"},
            parent_context=ToolContext(), parent_run=RunInfo(model="m", provider_name="ANTHROPIC"))
        assert result["second_model"] == line

    def test_a_chats_line_is_not_logged_as_well(self, model, caplog):
        model(_stopped(), _whole())
        assert LINE not in caplog.text


# ===========================================================================
# ---- FB8: a research run says which pass -----------------------------------
# ===========================================================================

def _models(writer="ANTHROPIC m", critic="GOOGLE g", ensemble=()):
    def pair(text):
        provider, name = text.split()
        return {"provider": provider, "model": name}
    return {"primary": pair(writer), "critic": pair(critic),
            "ensemble": [pair(e) for e in ensemble]}


def _attempt(*passes, second="OPENAI | gpt-6", **models):
    return {"settings": {"models": _models(**models)}, "adjustments": [
        {"setting": "model", "requested": "ANTHROPIC | m", "applied": second,
         "reason": "stopped for its content (cyber)", "pass": name}
        for name in passes]}


class TestTheResearchRecord:

    @pytest.mark.usefixtures("second")
    def test_the_report_the_trace_and_the_settings_name_the_pass(
            self, pipeline):
        result = pipeline(_stopped(HALF_JSON), _whole(json.dumps([])),
                          real={"Pass 2"})
        assert result.error is None
        line = (f"Pass 2: OPENAI | gpt-6 answered in place of TESTV1 | m, "
                f"which stopped for its content (cyber). It said: {SAID}")
        report = result.run.final_report
        assert "## Answered by the second model" in report
        assert f"- {line}" in report
        assert line in result.run.trace
        attempt = result.run.settings_history[-1]
        assert [a["pass"] for a in second_passes.switched(attempt)] == [
            "Pass 2"]
        assert attempt["settings"]["models"]["second_model"] == {
            "provider": "OPENAI", "model": "gpt-6"}
        live = [e.text for e in result.events if e.kind == "trace_line"]
        assert any(t.startswith("notice during Pass 2: TESTV1 | m stopped")
                   and t.endswith("for the rest of this pass.") for t in live)

    @pytest.mark.usefixtures("second")
    def test_the_correction_goes_to_the_second_model(self, pipeline, mocker):
        import core.loop
        mocker.patch("core.loop.effort_for", return_value=None)
        result = pipeline(_stopped(HALF_JSON), _whole("not json"),
                          _whole("[]"), real={"Pass 2"})
        assert result.error is None
        assert [c.args[1] for c in
                core.loop.call_model_stream.call_args_list] == [
            "TESTV1", "OPENAI", "OPENAI"]
        assert result.run.final_report.count("Pass 2: OPENAI") == 1

    @pytest.mark.usefixtures("second")
    def test_a_run_that_fails_after_it_still_says_so(self, pipeline):
        result = pipeline(_stopped(HALF_JSON),
                          _stopped(HALF_JSON, record=OTHER), real={"Pass 2"})
        assert type(result.error).__name__ == "RefusedAnswer"
        assert BOTH.replace("ANTHROPIC", "TESTV1") in str(result.error)
        assert second_passes.switched(result.run.settings_history[-1])

    @pytest.mark.usefixtures("second")
    def test_from_the_wire(self, pipeline):
        result = pipeline(chunks=[
            _openai_chunks("content_filter", text=HALF_JSON),
            _openai_chunks("stop", text="[]")], real={"Pass 2"})
        assert result.error is None
        assert len(result.sent) == 2
        assert result.sent[0] == result.sent[1]

    def test_a_run_with_no_switch_says_nothing(self, pipeline):
        result = pipeline(_whole("[]"), real={"Pass 2"})
        assert "second model" not in result.run.final_report
        assert "second_model" not in (
            result.run.settings_history[-1]["settings"]["models"])

    @pytest.mark.parametrize("attempt, both", [
        # It is the critic, and it wrote.
        (_attempt("Pass 1", critic="OPENAI gpt-6"), "OPENAI | gpt-6"),
        # It wrote, and it checked.
        (_attempt("Pass 1", "Pass 3b"), "OPENAI | gpt-6"),
        # The critic stopped, and the writer checks.
        (_attempt("Pass 3a", second="ANTHROPIC | m"), "ANTHROPIC | m"),
        (_attempt("Pass 3a (claims 1 to 9)", second="ANTHROPIC | m"),
         "ANTHROPIC | m"),
        (_attempt("Pass 6b", second="XAI | x", ensemble=["XAI x"]),
         "XAI | x"),
        # Neither side met.
        (_attempt("Pass 1"), None),
        (_attempt("Pass 3b"), None),
        (_attempt(second_passes.HELPER, critic="OPENAI gpt-6"), None),
        # No critic of its own: one model was on both sides from the start.
        (_attempt("Pass 1", "Pass 3b", critic="ANTHROPIC m"), None),
        (_attempt(critic="OPENAI gpt-6"), None),
        (None, None),
    ])
    def test_one_model_on_both_sides_of_the_critic(self, attempt, both):
        said = second_passes.own_check(attempt)
        assert said == (both and f"{both} both wrote and checked part of this "
                                 f"run, so those checks are not independent "
                                 f"of what they check.")

    def test_the_critic_is_said_as_it_happens(self, pipeline, second):
        pipeline_models.remember("critic", *SECOND)
        result = pipeline(_stopped("The draft, stopped"), _whole("The draft."),
                          real={"Pass 1"})
        said = ("OPENAI | gpt-6 both wrote and checked part of this run, so "
                "those checks are not independent of what they check.")
        live = [e.text for e in result.events if e.kind == "trace_line"]
        assert said in live and f"- {said}" in result.run.final_report

    def test_a_switch_outside_a_run_records_nothing(self):
        assert run_settings.current_attempt() is None
        assert second_passes.note("Pass 1", SWITCH) is None
        assert second_passes.note("Pass 1", {}) is None

    def test_the_model_table_leaves_such_a_run_out(self):
        from core.reasoning import model_table
        attempt = {"kind": "start", **_attempt("Pass 1")}
        shown = model_table.table([{"status": "complete", "trace": [],
                                    "settings_history": [attempt]}])
        assert "answered in part by the second model" in shown
        assert "ANTHROPIC m, effort" not in shown


# ===========================================================================
# ---- FB9: a study never uses it ---------------------------------------------
# ===========================================================================

@pytest.mark.usefixtures("second")
class TestAStudy:

    @pytest.mark.parametrize("module", ["study_run", "study_judge"])
    def test_its_runs_are_wrapped(self, module):
        import importlib
        run = importlib.import_module(f"core.reasoning.{module}").run
        assert run.__wrapped__.__name__ == "run"

    def test_no_second_model_while_it_runs(self, model):
        seen = []

        @second_model.never_used
        def study():
            seen.append(second_model.chosen())
            yield "cell"
            seen.append(model(_stopped(), _whole()).pairs)
            return "done"
        assert drain(study()) == "done"
        assert seen == [None, [FIRST]]
        assert second_model.chosen() == SECOND

    def test_one_left_early_gives_it_back(self):
        @second_model.never_used
        def study():
            yield "cell"
        left = study()
        next(left)
        left.close()
        assert second_model.chosen() == SECOND


# ===========================================================================
# ---- FB2: setting it --------------------------------------------------------
# ===========================================================================

@pytest.fixture
def providers(mocker):
    known = {"ANTHROPIC": {"API_KEY": "k"}, "OPENAI": {"API_KEY": "k"},
             "LOCAL": {"API_URL": "http://localhost:1/v1"}}
    mocker.patch("credentials.load_provider_data", return_value=known)


def _cli(line, capsys):
    from cli_commands import ChatSession, run_command
    run_command(ChatSession("ANTHROPIC", "m"), line)
    return capsys.readouterr().out


@pytest.mark.usefixtures("providers")
class TestTheCommand:

    def test_set_report_and_clear(self, capsys):
        out = _cli("/fallback openai gpt-6", capsys)
        assert "Second model set to OPENAI | gpt-6" in out
        assert connect.FALLBACK_SENDS in out
        assert second_model.chosen() == SECOND
        out = _cli("/fallback", capsys)
        assert "Second model: OPENAI | gpt-6 (remembered)." in out
        assert connect.FALLBACK_SENDS in out
        assert "Second model cleared." in _cli("/fallback off", capsys)
        assert second_model.chosen() is None
        assert "No second model was remembered." in _cli("/fallback off",
                                                         capsys)
        assert "No second model set" in _cli("/fallback", capsys)

    def test_the_sessions_own_model_is_kept_and_said(self, capsys):
        out = _cli("/fallback m", capsys)
        assert second_model.chosen() == FIRST
        assert "the model this session already runs on" in out
        assert "already runs on" not in _cli("/fallback OPENAI m", capsys)

    @pytest.mark.parametrize("line, says", [
        ("/fallback OPENAOI x", "Unknown provider 'OPENAOI'"),
        ("/fallback a b c", connect.FALLBACK_USAGE)])
    def test_a_mistake_sets_nothing(self, capsys, line, says):
        assert says in _cli(line, capsys)
        assert second_model.chosen() is None

    def test_a_write_that_failed_is_not_announced(self, capsys, mocker):
        mocker.patch.object(pipeline_models, "write_json_atomic",
                            side_effect=OSError("read-only"))
        out = _cli("/fallback OPENAI gpt-6", capsys)
        assert "could not be saved" in out and "set to" not in out

    def test_config_yaml_answers_when_nothing_is_remembered(
            self, capsys, monkeypatch):
        monkeypatch.setattr(config, "FALLBACK_MODEL", {
            "provider_name": "LOCAL", "model": "q"}, raising=False)
        assert second_model.chosen() == ("LOCAL", "q")
        assert connect.fallback_line() == (
            "Second model: LOCAL | q (config.yaml; /config fallback_model "
            "off clears it)")
        _cli("/fallback OPENAI gpt-6", capsys)
        assert second_model.chosen() == SECOND
        assert connect.fallback_line() == (
            "Second model: OPENAI | gpt-6 (remembered; /fallback off clears "
            "it)")
        out = _cli("/fallback off", capsys)
        assert "config.yaml still sets one: LOCAL | q" in out

    @pytest.mark.asyncio
    async def test_the_tui(self):
        from tui.app import VenastineApp, _cmd_fallback
        app = VenastineApp("ANTHROPIC", "m", {})
        async with app.run_test() as pilot:
            app.query_one("#prompt").value = "/fallback OPENAI gpt-6"
            await pilot.press("enter")
            assert await settle(pilot,
                                lambda: second_model.chosen() == SECOND)
            app._busy = True
            _cmd_fallback(app, "off")
            _cmd_fallback(app, "")
            app._busy = False
            text = app._transcript.as_text()
        assert second_model.chosen() == SECOND
        assert "Second model: OPENAI | gpt-6 (remembered)." in text

    @pytest.mark.asyncio
    async def test_the_tui_opens_by_naming_it(self, second):
        from tui.app import VenastineApp
        app = VenastineApp("ANTHROPIC", "m", {})
        async with app.run_test() as pilot:
            assert await settle(
                pilot, lambda: "Second model:" in app._transcript.as_text())

    def test_the_cli_opens_by_naming_it(self, second, capsys, cli_stdin,
                                        fake_storage):
        import main
        cli_stdin()
        main.run_chat(None, "ANTHROPIC", "m")
        assert "Second model: OPENAI | gpt-6 (remembered" in (
            capsys.readouterr().out)

    def test_refused_while_a_turn_waits_unless_it_only_reports(self):
        import cli_commands
        assert "fallback" in cli_commands.REFUSED_WHILE_WAITING

    def test_doctor_says_it(self, second):
        from core import doctor
        from tests.test_doctor import _ctx
        said = "Second model, when a provider stops a reply: "
        assert f"{said}OPENAI/gpt-6 (remembered)" in "\n".join(
            doctor.report_lines(_ctx()))
        pipeline_models.forget("fallback")
        assert f"{said}none (no /fallback" in "\n".join(
            doctor.report_lines(_ctx()))


class TestTheSetting:

    def test_a_project_cannot_set_it(self):
        from core import config_loader
        with pytest.raises(ValueError, match="fallback_model is deliberately "
                                             "not supported"):
            config_loader._validate_settings({"fallback_model": {
                "provider_name": "OPENAI", "model": "x"}}, "settings.json")

    def test_config_reaches_it_and_asks_first(self):
        import config_edit
        import config_schema
        row = config_edit.find("fallback_model")
        assert (row.kind, row.settable) == ("pair", True)
        assert "fallback_model" in config_schema.HARNESS_AUTHORITY_KEYS
        assert config_edit.PAIR_COMMANDS["fallback_model"] == "fallback"
        assert any("/fallback sets this" in line
                   for line in config_edit.explain("fallback_model"))

    @pytest.mark.asyncio
    async def test_config_parses_it_as_a_pair(self, providers, mocker):
        from tui import app as tui_app
        applied = mocker.patch.object(tui_app, "_config_apply")
        import config_edit
        app = tui_app.VenastineApp("ANTHROPIC", "m", {})
        async with app.run_test():
            tui_app._config_set(app, config_edit.find("fallback_model"),
                                "OPENAI gpt-6")
        assert applied.call_args.args[1:] == (
            "fallback_model", {"provider_name": "OPENAI", "model": "gpt-6"})
