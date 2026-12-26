"""ROADMAP_v3 §115 (ME3): a study, run under arms and graded blind.

The case file is the user's and stays outside the repository; a study runs
each case under the pipeline and an agent baseline matched to the
pipeline's spend, writes a packet a grader can be sent with the arms
hidden, reads the grades back and reports by arm, the held-out half only
when asked and every showing recorded.

No model is called here: the pipeline and the agent loop are stand-ins
that record what they were asked and spend what they are told to.
Provider and model names are invented.
"""

import csv
import json
import os
import re
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock
from uuid import UUID, uuid4

import pytest

from core import usage_view
from core.client import ModelResponse
from core.reasoning import (
    lineage,
    pipeline_storage,
    study,
    study_grading,
    study_judge,
    study_run,
    thin_evidence,
    wanted_sources,
)
from core.reasoning.events import PIPELINE_EVENT_KINDS, PipelineEvent
from core.reasoning.resume import ResumeRefused
from prompts import system_prompts

ROOT = Path(__file__).resolve().parents[1]

CASES = """\
name: trial
cases:
  - id: roofs
    question: Do green roofs cool a street more than trees do?
    criteria: Names the measured studies.
  - id: tides
    question: How far inland do tides reach in a delta?
  - id: kept
    question: What sets the pace of glacier retreat?
    held_out: true
"""


def _write(tmp_path, text=CASES, name="cases.yaml"):
    path = tmp_path / name
    path.write_text(text, encoding="utf-8")
    return path


def _study(tmp_path, text=CASES):
    return study.load(_write(tmp_path, text))


def _refused(tmp_path, text, *fragments):
    with pytest.raises(study.StudyError) as caught:
        _study(tmp_path, text)
    for fragment in fragments:
        assert fragment in str(caught.value)
    return str(caught.value)


def _usage(tokens_in=9000, tokens_out=1000, *, calls=1, reported=None, reported_out=None):
    seen = calls if reported is None else reported
    seen_out = seen if reported_out is None else reported_out
    return {"version": 1, "seconds": 5.0, "passes": [
        {"pass": "Pass 1", "runs": 1, "seconds": 5.0, "models": [
            {"provider": "acme", "model": "model-1", "calls": calls,
             "totals": {"input_tokens": tokens_in, "output_tokens": tokens_out},
             "reported": {"input_tokens": seen, "output_tokens": seen_out}}]}]}


def _attempt(provider="acme", model="model-1", effort="high"):
    primary = {"provider": provider, "model": model, "effort": effort}
    return {"kind": "start", "adjustments": [], "settings": {"models": {
        "primary": primary, "critic": dict(primary), "ensemble": []}}}


class Store:
    """`load_pipeline_run` over a dict, as the run store answers."""

    def __init__(self):
        self.runs = {}

    def add(self, run_id=None, *, status="complete", report="The report.",
            usage=None, history=None):
        run_id = UUID(str(run_id)) if run_id else uuid4()
        self.runs[run_id] = {
            "id": run_id, "status": status, "final_report": report,
            "usage": _usage() if usage is None else usage,
            "settings_history": [_attempt()] if history is None else history}
        return str(run_id)

    def __call__(self, run_id):
        if run_id not in self.runs:
            raise ValueError(f"No pipeline run found with id {run_id}")
        return self.runs[run_id]


@pytest.fixture
def store(monkeypatch):
    found = Store()
    monkeypatch.setattr(pipeline_storage, "load_pipeline_run", found)
    return found


def _pipeline(calls, store, *, fail=False, refuse=False, report="The report."):
    """stream_deep_research_pipeline's stand-in: records its arguments, and
    stores the run it finishes, as the real one does."""
    def stream(**kwargs):
        calls.append(kwargs)
        if refuse and kwargs.get("resume") is not None:
            raise ResumeRefused("it cannot go on")
        run_id = kwargs.get("resume") or uuid4()
        store.add(run_id, status="running", report="")
        yield PipelineEvent(kind="run_started", text=str(run_id))
        yield PipelineEvent(kind="trace_line", text="Pass 0: planned.")
        if fail:
            store.runs[UUID(str(run_id))]["status"] = "failed"
            raise RuntimeError("the provider failed")
        store.add(run_id, report=report)
        yield PipelineEvent(kind="run_complete",
                            run=SimpleNamespace(run_id=UUID(str(run_id)), final_report=report))
    return stream


THREAD = uuid4()


def _agent(monkeypatch, replies):
    """The pass entry point's stand-in: each call is one round, answering
    (text, stop reason, input tokens, output tokens) in turn and spending
    them through usage_view, as a model call does."""
    calls = []

    def stream(**kwargs):
        calls.append(kwargs)
        text, stop, tokens_in, tokens_out = replies[len(calls) - 1]
        usage_view.record(kwargs["provider_name"], kwargs["model"],
                          {"input_tokens": tokens_in, "output_tokens": tokens_out})
        yield from ()
        return ModelResponse(text=text, stop_reason=stop, thread_id=THREAD)

    monkeypatch.setattr(study_run, "RunAgentLoop",
                        SimpleNamespace(stream_deep_research_mode=stream))
    return calls


def _drain(events):
    return list(events)


def _lines(events):
    return [e.text for e in events if e.kind == "trace_line"]


def _run_all(st, store, calls=None, **kwargs):
    calls = [] if calls is None else calls
    pipeline = kwargs.pop("pipeline", None) or _pipeline(calls, store)
    written = kwargs.pop("written", [])
    return _drain(study_run.run(
        st, provider_name="acme", model="model-1", effort="high",
        pipeline=pipeline, write_artifacts=written.append, **kwargs))


def _complete(st, store, *, answers=None, report="The report. [HIGH]"):
    """Every cell of `st` recorded complete, without running anything."""
    state = study.load_state(st)
    for case in st.cases:
        digest = study.question_digest(case.question)
        for arm in st.arms:
            if arm == study.PIPELINE:
                run_id = store.add(report=f"{report} ({case.id})")
                state["cells"][study.cell_key(case.id, arm)] = {
                    "status": "complete", "run_id": run_id, "question_sha256": digest}
            else:
                answer = (answers or {}).get((case.id, arm), f"An answer to {case.id}.")
                state["cells"][study.cell_key(case.id, arm)] = {
                    "status": "complete", "question_sha256": digest,
                    "answer": answer, "spent": 4000, "budget": 10000,
                    "stop": study_run.ANSWERED}
    study.save_state(st, state)
    return state


# ===========================================================================
# ---- The case file --------------------------------------------------------
# ===========================================================================

class TestTheCaseFile:

    def test_a_minimal_file_takes_the_defaults(self, tmp_path):
        st = _study(tmp_path, "cases:\n  - id: a\n    question: Why?\n")
        assert st.name == "cases"
        assert st.arms == (study.PIPELINE, study.AGENT)
        assert st.rubric == study.DEFAULT_RUBRIC
        assert st.cases == (study.Case("a", "Why?", "", False),)

    def test_the_default_rubric_is_the_proposals_four(self):
        assert [item.id for item in study.DEFAULT_RUBRIC] == [
            "correct", "overreach", "missed_literature", "would_cite"]
        assert study.DEFAULT_RUBRIC[0].values == ("0", "1", "2")
        assert study.DEFAULT_RUBRIC[0].numeric
        assert not study.DEFAULT_RUBRIC[1].numeric

    def test_the_pushed_arm_is_off_unless_named(self, tmp_path):
        assert study.AGENT_PUSHED not in study.DEFAULT_ARMS
        st = _study(tmp_path, "arms: [agent-pushed, pipeline]\n"
                              "cases:\n  - id: a\n    question: Why?\n")
        assert st.arms == (study.PIPELINE, study.AGENT_PUSHED)

    def test_the_agent_arms_need_the_pipeline(self, tmp_path):
        _refused(tmp_path, "arms: [agent]\ncases:\n  - id: a\n    question: Why?\n",
                 "must include pipeline")

    @pytest.mark.parametrize("arms, fragment", [
        ("[pipeline, robot]", "Unknown arm 'robot'"),
        ("[pipeline, pipeline]", "names an arm twice"),
        ("[]", "must be a list"),
    ])
    def test_an_arm_list_it_cannot_run_is_refused(self, tmp_path, arms, fragment):
        _refused(tmp_path, f"arms: {arms}\ncases:\n  - id: a\n    question: Why?\n", fragment)

    @pytest.mark.parametrize("text, fragment", [
        ("cases:\n  - id: a\n    question: Why?\nextra: 1\n", "Unknown key(s) in the case file: extra"),
        ("cases:\n  - id: a\n    question: Why?\n    answer: x\n", "Unknown key(s) in case 1: answer"),
        ("rubric:\n  - id: a\n    question: Q?\n    scale: [1, 2]\n    weight: 2\n"
         "cases:\n  - id: a\n    question: Why?\n", "Unknown key(s) in rubric question 1: weight"),
    ])
    def test_an_unknown_key_is_refused_by_name(self, tmp_path, text, fragment):
        _refused(tmp_path, text, fragment)

    @pytest.mark.parametrize("first, second", [("Roofs", "roofs"), ("roofs", "Roofs")])
    def test_a_case_id_used_twice_is_refused_ignoring_case(self, tmp_path, first, second):
        """Both orders: the one a comparison WITH case still catches and the
        one it lets through."""
        _refused(tmp_path, f"cases:\n  - id: {first}\n    question: A?\n"
                           f"  - id: {second}\n    question: B?\n", "used twice")

    @pytest.mark.parametrize("entry, fragment", [
        ("  - id: a\n", "needs a `question`"),
        ("  - id: a\n    question: '  '\n", "needs a `question`"),
        ("  - id: a b\n    question: Why?\n", "needs an `id`"),
        ("  - question: Why?\n", "needs an `id`"),
        ("  - id: a\n    question: Why?\n    held_out: maybe\n", "`held_out` is true or false"),
        ("  - id: a\n    question: Why?\n    criteria: [1]\n", "`criteria` must be text"),
    ])
    def test_a_case_it_cannot_ask_is_refused(self, tmp_path, entry, fragment):
        _refused(tmp_path, "cases:\n" + entry, fragment)

    @pytest.mark.parametrize("text, fragment", [
        ("", "must be a mapping"),
        ("- a\n- b\n", "must be a mapping"),
        ("cases: []\n", "at least one case"),
        ("cases: [\n", "not valid YAML (line"),
        ("name: ''\ncases:\n  - id: a\n    question: Why?\n", "`name` must be some text"),
    ])
    def test_a_file_that_is_not_a_case_set_is_refused(self, tmp_path, text, fragment):
        _refused(tmp_path, text, fragment)

    def test_a_missing_file_is_named(self, tmp_path):
        with pytest.raises(study.StudyError, match="No case file at"):
            study.load(tmp_path / "nowhere.yaml")

    def test_a_rubric_of_its_own_in_either_form(self, tmp_path):
        st = _study(tmp_path, (
            "rubric:\n"
            "  - id: depth\n    question: How deep?\n    scale: [1, 2, 3]\n"
            "  - id: tone\n    question: Fair tone?\n"
            "    scale: {'no': unfair, 'yes': fair}\n"
            "  - id: fit\n    question: Does it fit?\n    scale: [1, 2, n/a]\n"
            "cases:\n  - id: a\n    question: Why?\n"))
        depth, tone, fit = st.rubric
        assert depth.scale == (("1", ""), ("2", ""), ("3", ""))
        assert depth.numeric
        assert tone.scale == (("no", "unfair"), ("yes", "fair"))
        # A scale with a word in it has no mean, numbers or not.
        assert fit.values == ("1", "2", "n/a") and not fit.numeric

    def test_an_unquoted_yes_is_refused_saying_why(self, tmp_path):
        """YAML 1.1 reads yes and no unquoted as booleans, and a grades file
        holds the word the grader typed."""
        _refused(tmp_path, "rubric:\n  - id: t\n    question: Q?\n    scale: [no, yes]\n"
                           "cases:\n  - id: a\n    question: Why?\n",
                 "write the answer 'false' in quotes")

    @pytest.mark.parametrize("item, fragment", [
        ("  - id: note\n    question: Q?\n    scale: [1, 2]\n", "a column the grades file uses"),
        ("  - id: Code\n    question: Q?\n    scale: [1, 2]\n", "a column the grades file uses"),
        ("  - id: t\n    question: Q?\n    scale: [1]\n", "at least two answers"),
        ("  - id: t\n    question: Q?\n    scale: [1, 1]\n", "listed twice"),
        ("  - id: t\n    question: Q?\n    scale: 3\n", "needs a `scale`"),
        ("  - id: t\n    question: Q?\n    scale: [.nan, 1]\n", "not an answer a grader can give"),
        ("  - id: t\n    scale: [1, 2]\n", "needs a `question`"),
        ("  - id: t\n    question: Q?\n    scale: [1, 2]\n"
         "  - id: T\n    question: R?\n    scale: [1, 2]\n", "used twice"),
    ])
    def test_a_rubric_question_it_cannot_grade_is_refused(self, tmp_path, item, fragment):
        _refused(tmp_path, "rubric:\n" + item + "cases:\n  - id: a\n    question: Why?\n", fragment)

    def test_the_record_sits_beside_the_case_file(self, tmp_path):
        st = _study(tmp_path)
        assert st.folder == tmp_path.resolve() / "cases.study"
        assert study.state_path(st).parent == st.folder

    def test_the_shipped_example_is_a_case_file_this_reads(self):
        st = study.load(ROOT / "docs" / "study-example.yaml")
        assert any(case.held_out for case in st.cases)
        assert any(not case.held_out for case in st.cases)


# ===========================================================================
# ---- The study's record ---------------------------------------------------
# ===========================================================================

class TestTheRecord:

    def test_a_new_study_has_an_empty_record(self, tmp_path):
        st = _study(tmp_path)
        assert study.load_state(st) == study.empty_state()
        assert not st.folder.exists()

    def test_it_is_saved_whole_and_read_back(self, tmp_path):
        st = _study(tmp_path)
        state = study.empty_state()
        state["cells"]["roofs/pipeline"] = {
            "status": "complete", "run_id": "x",
            "question_sha256": study.question_digest(st.cases[0].question)}
        study.save_state(st, state)
        assert study.load_state(st) == state
        assert sorted(os.listdir(st.folder)) == ["state.json"]

    def test_a_question_changed_since_its_cell_ran_is_refused(self, tmp_path):
        st = _study(tmp_path)
        state = study.empty_state()
        state["cells"]["roofs/agent"] = {"status": "complete",
                                         "question_sha256": study.question_digest("Another?")}
        study.save_state(st, state)
        with pytest.raises(study.StudyError) as caught:
            study.load_state(st)
        assert "Case roofs's question has changed since its agent cell ran" in str(caught.value)
        assert str(st.folder) in str(caught.value)

    def test_a_record_of_another_version_is_left_as_it_is(self, tmp_path):
        st = _study(tmp_path)
        st.folder.mkdir()
        study.state_path(st).write_text(json.dumps({"version": 99}), encoding="utf-8")
        with pytest.raises(study.StudyError, match="another version"):
            study.load_state(st)

    def test_cells_run_case_by_case_pipeline_first(self, tmp_path):
        st = _study(tmp_path, "arms: [agent-pushed, agent, pipeline]\n" + CASES.split("\n", 1)[1])
        order = [(case.id, arm) for case, arm in study.missing_cells(st, study.empty_state())]
        assert order[:3] == [("roofs", "pipeline"), ("roofs", "agent"), ("roofs", "agent-pushed")]
        assert order[3][0] == "tides"


# ===========================================================================
# ---- The pipeline arm -----------------------------------------------------
# ===========================================================================

class TestARecordChangedWhileAStudyRuns:

    def test_a_packet_made_meanwhile_is_kept(self, tmp_path, store):
        """`--study packet` takes the cases that are ready while the rest
        still run, and its key from code to arm is only in the record."""
        st = _study(tmp_path, "arms: [pipeline]\ncases:\n  - id: a\n    question: Why?\n"
                              "  - id: b\n    question: How?\n")
        made = []
        for event in study_run.run(st, provider_name="acme", model="model-1",
                                   pipeline=_pipeline([], store), write_artifacts=lambda run: None):
            if event.kind == "study_cell" and event.text == "b/pipeline":
                made.append(study_grading.make_packet(st))
        state = study.load_state(st)
        assert "1 answer(s) to 1 question(s)" in made[0]
        assert list(state["packets"][0]["key"].values()) == ["a/pipeline"]
        assert study.missing_cells(st, state) == []


class TestThePipelineArm:

    def _one(self, tmp_path):
        return _study(tmp_path, "arms: [pipeline]\ncases:\n  - id: a\n    question: Why?\n")

    def test_a_cell_is_an_unattended_run_with_nothing_granted(self, tmp_path, store):
        calls = []
        _run_all(self._one(tmp_path), store, calls)
        (kwargs,) = calls
        assert kwargs["user_query"] == "Why?"
        assert kwargs["unattended"] is True and kwargs["ask"] is None
        assert kwargs["authorization"] is None and kwargs["review"] is None
        assert kwargs["subagent_review"] is False
        assert kwargs["resume"] is None
        assert (kwargs["provider_name"], kwargs["model"], kwargs["effort"]) == (
            "acme", "model-1", "high")

    def test_its_run_is_recorded_and_its_files_written(self, tmp_path, store):
        st, written = self._one(tmp_path), []
        events = _run_all(st, store, written=written)
        found = study.cell(study.load_state(st), "a", study.PIPELINE)
        assert found["status"] == "complete"
        assert UUID(found["run_id"]) in store.runs
        assert [str(run.run_id) for run in written] == [found["run_id"]]
        assert [e.text for e in events if e.kind == "study_cell"] == ["a/pipeline"]
        assert "study_cell" in PIPELINE_EVENT_KINDS

    def test_the_id_is_kept_the_moment_the_run_starts(self, tmp_path, store):
        st = self._one(tmp_path)
        with pytest.raises(RuntimeError, match="the provider failed"):
            _run_all(st, store, pipeline=_pipeline([], store, fail=True))
        found = study.cell(study.load_state(st), "a", study.PIPELINE)
        assert found["status"] == "started" and found["run_id"]

    def test_a_stopped_cell_is_resumed_not_started_again(self, tmp_path, store):
        st, calls = self._one(tmp_path), []
        with pytest.raises(RuntimeError):
            _run_all(st, store, pipeline=_pipeline([], store, fail=True))
        first = study.cell(study.load_state(st), "a", study.PIPELINE)["run_id"]
        events = _run_all(st, store, calls)
        assert calls[0]["resume"] == UUID(first)
        assert study.cell(study.load_state(st), "a", study.PIPELINE)["run_id"] == first
        assert any("resuming case a's pipeline run" in line for line in _lines(events))

    def test_a_run_that_finished_unrecorded_is_not_run_again(self, tmp_path, store):
        st, calls = self._one(tmp_path), []
        run_id = store.add()
        state = study.empty_state()
        state["cells"]["a/pipeline"] = {"status": "started", "run_id": run_id,
                                        "question_sha256": study.question_digest("Why?")}
        study.save_state(st, state)
        _run_all(st, store, calls)
        assert calls == []
        assert study.is_complete(study.load_state(st), "a", study.PIPELINE)

    def test_a_run_gone_from_the_store_starts_the_cell_again(self, tmp_path, store):
        st, calls = self._one(tmp_path), []
        state = study.empty_state()
        state["cells"]["a/pipeline"] = {"status": "started", "run_id": str(uuid4()),
                                        "question_sha256": study.question_digest("Why?")}
        study.save_state(st, state)
        events = _run_all(st, store, calls)
        assert [c["resume"] for c in calls] == [None]
        assert any("is no longer in the run store; starting the cell again" in line
                   for line in _lines(events))
        assert study.is_complete(study.load_state(st), "a", study.PIPELINE)

    def test_a_refused_resume_starts_the_cell_again_and_keeps_the_old(self, tmp_path, store):
        st, calls = self._one(tmp_path), []
        with pytest.raises(RuntimeError):
            _run_all(st, store, pipeline=_pipeline([], store, fail=True))
        old = study.cell(study.load_state(st), "a", study.PIPELINE)["run_id"]
        events = _run_all(st, store, calls, pipeline=_pipeline(calls, store, refuse=True))
        found = study.cell(study.load_state(st), "a", study.PIPELINE)
        assert [c["resume"] for c in calls] == [UUID(old), None]
        assert found["status"] == "complete" and found["run_id"] != old
        assert found["replaced"] == [old]
        assert any("cannot be resumed (it cannot go on)" in line for line in _lines(events))

    def test_a_file_write_failure_keeps_the_cell(self, tmp_path, store):
        st = self._one(tmp_path)

        def broken(run):
            raise OSError("disk full")

        events = _drain(study_run.run(st, provider_name="acme", model="model-1",
                                      pipeline=_pipeline([], store),
                                      write_artifacts=broken))
        assert study.is_complete(study.load_state(st), "a", study.PIPELINE)
        assert any("could not write the files of run" in line for line in _lines(events))

    def test_a_study_with_every_cell_run_runs_nothing(self, tmp_path, store):
        st, calls = self._one(tmp_path), []
        _run_all(st, store)
        events = _run_all(st, store, calls)
        assert calls == []
        assert _lines(events) == [
            "Study cases: all 1 cell(s) have run; --study packet makes the grading packet."]


# ===========================================================================
# ---- The agent arms -------------------------------------------------------
# ===========================================================================

def _agent_study(tmp_path, store, arms="[pipeline, agent]", **run):
    """A one-case study whose pipeline cell is complete, on run `run`."""
    st = _study(tmp_path, f"arms: {arms}\ncases:\n  - id: a\n    question: Why?\n")
    run_id = store.add(**run)
    state = study.empty_state()
    state["cells"]["a/pipeline"] = {"status": "complete", "run_id": run_id,
                                    "question_sha256": study.question_digest("Why?")}
    study.save_state(st, state)
    return st


class TestTheAgentArm:

    def test_it_is_matched_to_the_pipeline_runs_spend_and_model(self, tmp_path, store, monkeypatch):
        st = _agent_study(tmp_path, store, history=[_attempt("bolt", "model-9", "low")])
        calls = _agent(monkeypatch, [("An answer.", "complete", 3000, 500)])
        _drain(study_run.run(st, provider_name="acme", model="model-1", effort="high"))
        (kwargs,) = calls
        assert kwargs["max_total_tokens"] == 10000
        assert (kwargs["provider_name"], kwargs["model"], kwargs["effort"]) == (
            "bolt", "model-9", "low")
        assert kwargs["pass_id"] == system_prompts.BASELINE_ID
        assert kwargs["pass_input"] == "Why?"
        assert "follow_up" not in kwargs

    def test_its_spend_is_counted_as_the_budget_is(self, tmp_path, store, monkeypatch):
        st = _agent_study(tmp_path, store)
        _agent(monkeypatch, [("An answer.", "complete", 3000, 500)])
        _drain(study_run.run(st, provider_name="acme", model="model-1"))
        found = study.cell(study.load_state(st), "a", study.AGENT)
        assert (found["spent"], found["budget"]) == (3500, 10000)
        assert study.spent(found["usage"])[0] == 3500
        assert found["answer"] == "An answer."
        assert found["stop"] == "answered" and found["rounds"] == 1
        assert found["thread_id"] == str(THREAD)
        assert found["budget_note"] == ""
        assert len(found["prompt_sha256"]) == 16 and found["push_sha256"] is None

    @pytest.mark.parametrize("seen_in, seen_out", [(3, 3), (4, 3), (3, 4)])
    def test_a_budget_from_some_calls_says_so(self, tmp_path, store, monkeypatch, seen_in, seen_out):
        """A call counts as reported only when it reported both halves of
        what the budget adds up."""
        st = _agent_study(tmp_path, store, usage=_usage(
            calls=4, reported=seen_in, reported_out=seen_out))
        _agent(monkeypatch, [("An answer.", "complete", 10, 10)])
        _drain(study_run.run(st, provider_name="acme", model="model-1"))
        found = study.cell(study.load_state(st), "a", study.AGENT)
        assert found["budget_note"] == "from 3 of 4 calls; the rest reported no counts"

    @pytest.mark.parametrize("reason, said", [
        ("token_budget_exceeded", "stopped at the budget"),
        ("max_steps_reached", "stopped at the step limit"),
        ("max_tokens", "cut off at the output ceiling"),
    ])
    def test_a_stop_before_an_answer_is_recorded(self, tmp_path, store, monkeypatch, reason, said):
        st = _agent_study(tmp_path, store)
        _agent(monkeypatch, [("Half an", reason, 9000, 1500)])
        _drain(study_run.run(st, provider_name="acme", model="model-1"))
        found = study.cell(study.load_state(st), "a", study.AGENT)
        assert found["stop"] == said and found["answer"] == "Half an"

    def test_no_text_is_not_called_an_answer(self, tmp_path, store, monkeypatch):
        st = _agent_study(tmp_path, store)
        _agent(monkeypatch, [("  ", "complete", 10, 10)])
        _drain(study_run.run(st, provider_name="acme", model="model-1"))
        assert study.cell(study.load_state(st), "a", study.AGENT)["stop"] == "answered with no text"

    @pytest.mark.parametrize("pipeline_cell", [None, "started"])
    def test_it_waits_for_its_pipeline_run(self, tmp_path, store, monkeypatch, pipeline_cell):
        """Not run at all, and started but not finished: either way there
        is no spend to match yet."""
        st = _study(tmp_path, "cases:\n  - id: a\n    question: Why?\n")
        calls = _agent(monkeypatch, [])
        state = study.load_state(st)
        if pipeline_cell:
            state["cells"]["a/pipeline"] = {"status": pipeline_cell, "run_id": store.add(),
                                            "question_sha256": study.question_digest("Why?")}
        events = list(study_run._agent_cell(st, state, st.cases[0], study.AGENT, activity=None))
        assert calls == []
        assert "its pipeline run has not finished" in _lines(events)[0]

    @pytest.mark.parametrize("run, said", [
        ({"usage": {}}, "recorded no token counts"),
        ({"usage": _usage(0, 0)}, "recorded no token counts"),
        ({"history": [_attempt(), _attempt(model="model-2")]}, "no single main model and effort"),
        ({"history": []}, "no single main model and effort"),
    ])
    def test_it_is_skipped_when_it_cannot_be_matched(self, tmp_path, store, monkeypatch, run, said):
        st = _agent_study(tmp_path, store, **run)
        calls = _agent(monkeypatch, [])
        events = _drain(study_run.run(st, provider_name="acme", model="model-1"))
        assert calls == []
        assert any(said in line for line in _lines(events))
        assert not study.is_complete(study.load_state(st), "a", study.AGENT)
        assert "1 cell(s) could not run (1 skipped above)" in _lines(events)[-1]

    def test_a_pipeline_run_gone_from_the_store_is_said(self, tmp_path, store, monkeypatch):
        st = _agent_study(tmp_path, store)
        store.runs.clear()
        _agent(monkeypatch, [])
        events = _drain(study_run.run(st, provider_name="acme", model="model-1"))
        assert any("is no longer in the run store" in line for line in _lines(events))


class TestTheRealEntryPoints:
    """The stand-ins above take any keyword, so these hold what the runner
    passes to the real signatures: a misspelled argument would otherwise
    pass every test here and fail the first real study."""

    def test_the_pipeline_is_called_as_it_is_declared(self, tmp_path, store):
        import inspect

        from core.reasoning.orchestrator import stream_deep_research_pipeline

        calls = []
        _run_all(_study(tmp_path, "arms: [pipeline]\ncases:\n  - id: a\n    question: Why?\n"),
                 store, calls)
        inspect.signature(stream_deep_research_pipeline).bind(**calls[0])

    def test_the_agent_loop_is_called_as_it_is_declared(self, tmp_path, store, monkeypatch):
        import inspect

        from core.loop import RunAgentLoop

        signature = inspect.signature(RunAgentLoop.stream_deep_research_mode)
        st = _agent_study(tmp_path, store, arms="[pipeline, agent-pushed]")
        calls = _agent(monkeypatch, [("One.", "complete", 100, 100),
                                     ("Two.", "complete", 100, 100),
                                     ("Two.", "complete", 100, 100)])
        _drain(study_run.run(st, provider_name="acme", model="model-1"))
        assert len(calls) == 3
        for kwargs in calls:
            signature.bind(**kwargs)


class TestThePushedArm:

    def _pushed(self, tmp_path, store, monkeypatch, replies):
        st = _agent_study(tmp_path, store, arms="[pipeline, agent-pushed]")
        calls = _agent(monkeypatch, replies)
        _drain(study_run.run(st, provider_name="acme", model="model-1"))
        return calls, study.cell(study.load_state(st), "a", study.AGENT_PUSHED)

    def test_it_asks_again_in_its_own_thread_within_what_is_left(self, tmp_path, store, monkeypatch):
        calls, found = self._pushed(tmp_path, store, monkeypatch, [
            ("First.", "complete", 2000, 500), ("Second.", "complete", 2000, 500),
            ("Second.", "complete", 2000, 500)])
        assert [c.get("max_total_tokens") for c in calls] == [10000, 7500, 5000]
        assert [c.get("follow_up") for c in calls[1:]] == [system_prompts.BASELINE_PUSH] * 2
        assert {c.get("resume_thread") for c in calls[1:]} == {THREAD}
        assert found["answer"] == "Second." and found["rounds"] == 3
        assert found["push_stop"] == "round 3 returned the answer unchanged"
        assert found["spent"] == 7500
        assert len(found["push_sha256"]) == 16

    def test_it_stops_when_the_next_round_would_not_fit(self, tmp_path, store, monkeypatch):
        calls, found = self._pushed(tmp_path, store, monkeypatch, [
            ("First.", "complete", 2000, 500), ("Second.", "complete", 3500, 500)])
        assert len(calls) == 2
        assert found["answer"] == "Second."
        assert found["push_stop"] == "the next round would pass the budget"

    def test_a_round_that_does_not_finish_keeps_the_answer_before_it(self, tmp_path, store, monkeypatch):
        _calls, found = self._pushed(tmp_path, store, monkeypatch, [
            ("First.", "complete", 2000, 500), ("Half", "token_budget_exceeded", 7000, 500)])
        assert found["answer"] == "First."
        assert found["push_stop"] == "round 2 stopped at the budget; the answer before it is kept"

    def test_a_first_answer_that_did_not_finish_is_not_pushed(self, tmp_path, store, monkeypatch):
        calls, found = self._pushed(tmp_path, store, monkeypatch, [
            ("Half", "max_steps_reached", 100, 100)])
        assert len(calls) == 1
        assert found["push_stop"] == "the first answer did not finish"

    def test_the_round_limit_bounds_a_cheap_model(self, tmp_path, store, monkeypatch):
        monkeypatch.setattr(study_run, "MAX_PUSH_ROUNDS", 3)
        calls, found = self._pushed(tmp_path, store, monkeypatch, [
            (f"Answer {n}.", "complete", 10, 10) for n in range(5)])
        assert len(calls) == 3 and found["rounds"] == 3
        assert found["answer"] == "Answer 2."
        assert found["push_stop"] == "the round limit, 3"

    def test_both_baselines_run_beside_each_other(self, tmp_path, store, monkeypatch):
        st = _agent_study(tmp_path, store, arms="[pipeline, agent, agent-pushed]")
        calls = _agent(monkeypatch, [("One.", "complete", 100, 100),
                                     ("One.", "complete", 100, 100),
                                     ("One.", "complete", 100, 100)])
        _drain(study_run.run(st, provider_name="acme", model="model-1"))
        state = study.load_state(st)
        assert study.is_complete(state, "a", study.AGENT)
        assert study.is_complete(state, "a", study.AGENT_PUSHED)
        assert "follow_up" not in calls[0] and calls[2]["follow_up"] == system_prompts.BASELINE_PUSH


class TestTheBaselinePrompt:

    PROMPT = system_prompts.passes_prompts[system_prompts.BASELINE_ID]

    def test_it_keeps_the_injection_defence(self):
        assert system_prompts.UNTRUSTED_CONTENT_CORE in self.PROMPT
        assert system_prompts.BASELINE_INSTRUCTION_SOURCE in self.PROMPT

    def test_it_is_not_told_it_is_a_pipeline_stage(self):
        assert "multi-pass" not in self.PROMPT
        assert system_prompts.PIPELINE_INSTRUCTION_SOURCE not in self.PROMPT

    def test_it_is_not_one_of_the_pipelines_passes(self):
        assert system_prompts.BASELINE_ID not in system_prompts.passes_source_files

    def test_both_texts_are_the_files(self):
        folder = ROOT / "prompts"
        assert self.PROMPT.endswith(
            (folder / system_prompts.BASELINE_SOURCE_FILE).read_text(encoding="utf-8").strip())
        assert system_prompts.BASELINE_PUSH == (
            folder / system_prompts.BASELINE_PUSH_FILE).read_text(encoding="utf-8").strip()


# ===========================================================================
# ---- Blinding and the packet ----------------------------------------------
# ===========================================================================

class TestBlinding:

    def test_the_sections_the_harness_appends_are_removed(self):
        report = "\n".join(["The answer.", "", thin_evidence.HEADING, "", "a list",
                            "", wanted_sources.HEADING, "", "more"])
        assert study_grading.blind(report) == "The answer."

    def test_either_section_alone_is_removed(self):
        report = f"The answer.\n\n{wanted_sources.HEADING}\n\n- a source"
        assert study_grading.blind(report) == "The answer."

    @pytest.mark.parametrize("heading", lineage.HEADINGS)
    def test_a_lineage_section_is_removed(self, heading):
        """With `scholar_lookup` on, and no thin claim or unread source, these
        are the first thing after the answer (ROADMAP_v3 §112)."""
        report = f"The answer.\n\n{heading}\n\n- a work"
        assert study_grading.blind(report) == "The answer."

    def test_no_lineage_section_can_be_missed(self):
        """Every heading a lineage section opens with is one the packet cuts."""
        seeds = [{"id": "W1", "citers": []}]
        record = {"seeds": seeds, "works": {}, "citers_read": 3, "candidates": 1,
                  "literatures": {"status": lineage.ONE_PAPER},
                  "nearby": {"status": lineage.NOT_COMPARED, "reason": "spent"},
                  "field": [{"id": "W2", "citers": 3}]}
        opened = [line for line in lineage.section(record).splitlines()
                  if line.startswith("#")]
        assert len(opened) == 3
        assert set(opened) <= set(study_grading.APPENDED_HEADINGS)

    @pytest.mark.parametrize("tier", ["HIGH", "MEDIUM", "LOW", "UNVERIFIED", "UNVERIFIED_COVERAGE"])
    def test_a_tier_tag_is_removed(self, tier):
        assert study_grading.blind(f"Roofs cool streets [{tier}]. Trees do too.") == \
            "Roofs cool streets. Trees do too."

    def test_tiers_in_prose_stay_which_is_why_it_is_partial(self):
        text = "This is a HIGH confidence finding [High]."
        assert study_grading.blind(text) == text

    def test_an_empty_answer_stays_empty(self):
        assert study_grading.blind(None) == ""


def _packet_files(folder):
    return {path.relative_to(folder).as_posix(): path.read_text(encoding="utf-8-sig")
            for path in folder.rglob("*") if path.is_file()}


class TestThePacket:

    def test_it_holds_every_complete_case_outside_the_held_out_half(self, tmp_path, store):
        st = _study(tmp_path)
        _complete(st, store)
        said = study_grading.make_packet(st)
        folder = st.folder / "packet-1"
        files = _packet_files(folder)
        answers = [name for name in files if name.endswith(".md") and "/" in name]
        assert sorted({name.split("/")[0] for name in answers}) == ["roofs", "tides"]
        assert len(answers) == 4
        assert "The held-out cases are not in it" in said
        assert study.load_state(st)["held_out_shown"] == []

    def test_the_key_stays_in_the_record(self, tmp_path, store):
        st = _study(tmp_path)
        _complete(st, store)
        study_grading.make_packet(st)
        state = study.load_state(st)
        (packet,) = state["packets"]
        text = "\n".join(_packet_files(st.folder / "packet-1").values())
        for code, key in packet["key"].items():
            assert code in text
        for word in ("pipeline", "agent", *map(str, store.runs)):
            assert word not in text

    def test_answers_are_blinded_alike(self, tmp_path, store):
        st = _study(tmp_path)
        _complete(st, store, answers={("roofs", "agent"): "Agent text [LOW]."})
        study_grading.make_packet(st)
        bodies = [text for name, text in _packet_files(st.folder / "packet-1").items()
                  if name.startswith("roofs/")]
        assert any(body.endswith("Agent text.\n") for body in bodies)
        assert all("[HIGH]" not in body and "[LOW]" not in body for body in bodies)

    def test_an_empty_answer_says_so(self, tmp_path, store):
        st = _study(tmp_path)
        _complete(st, store, answers={("roofs", "agent"): ""})
        study_grading.make_packet(st)
        assert any(text.endswith(f"{study_grading.NO_ANSWER}\n")
                   for text in _packet_files(st.folder / "packet-1").values())

    def test_the_grades_file_lists_each_code_once(self, tmp_path, store):
        st = _study(tmp_path)
        _complete(st, store)
        study_grading.make_packet(st)
        with open(st.folder / "packet-1" / "grades.csv", encoding="utf-8-sig", newline="") as f:
            rows = list(csv.reader(f))
        assert rows[0] == ["code", "case", "correct", "overreach", "missed_literature",
                           "would_cite", "note"]
        key = study.load_state(st)["packets"][0]["key"]
        assert sorted(row[0] for row in rows[1:]) == sorted(key)
        assert all(row[1] == key[row[0]].split("/")[0] and row[2:] == [""] * 5
                   for row in rows[1:])

    def test_the_readme_holds_the_rubric_and_the_questions(self, tmp_path, store):
        st = _study(tmp_path)
        _complete(st, store)
        study_grading.make_packet(st)
        readme = (st.folder / "packet-1" / "README.md").read_text(encoding="utf-8")
        assert "### correct: Is the answer correct?" in readme
        assert "- `1`: partly correct" in readme
        assert "Do green roofs cool a street more than trees do?" in readme
        assert "Names the measured studies." in readme
        assert "What sets the pace of glacier retreat?" not in readme

    def test_codes_are_new_in_every_packet(self, tmp_path, store):
        st = _study(tmp_path)
        _complete(st, store)
        study_grading.make_packet(st)
        study_grading.make_packet(st)
        first, second = study.load_state(st)["packets"]
        assert not set(first["key"]) & set(second["key"])
        assert all(re.fullmatch(r"[0-9A-F]{6}", code) for code in first["key"])

    def test_a_code_drawn_twice_is_drawn_again(self, tmp_path, store, monkeypatch):
        """Codes are random, so a repeat is drawn here rather than waited
        for: the second packet's first four draws are the first packet's."""
        draws = iter(["0000a1", "0000a2", "0000a3", "0000a4"] * 2
                     + ["0000b1", "0000b2", "0000b3", "0000b4"])
        monkeypatch.setattr(study_grading.secrets, "token_hex", lambda _n: next(draws))
        st = _study(tmp_path)
        _complete(st, store)
        study_grading.make_packet(st)
        study_grading.make_packet(st)
        first, second = study.load_state(st)["packets"]
        assert sorted(first["key"]) == ["0000A1", "0000A2", "0000A3", "0000A4"]
        assert sorted(second["key"]) == ["0000B1", "0000B2", "0000B3", "0000B4"]

    def test_each_questions_answers_are_shuffled(self, tmp_path, store, monkeypatch):
        shuffled = []

        class Recorder:
            def shuffle(self, entries):
                shuffled.append([arm for arm, _text in entries])
                entries.reverse()

        monkeypatch.setattr(study_grading.secrets, "SystemRandom", Recorder)
        st = _study(tmp_path)
        _complete(st, store)
        study_grading.make_packet(st)
        assert shuffled == [["pipeline", "agent"], ["pipeline", "agent"]]
        readme = (st.folder / "packet-1" / "README.md").read_text(encoding="utf-8")
        key = study.load_state(st)["packets"][0]["key"]
        listed = re.search(r"### roofs\n.*?Answers: ([^\n]*)\n", readme, re.S).group(1).split(", ")
        assert [key[code] for code in listed] == ["roofs/agent", "roofs/pipeline"]

    def test_the_held_out_half_is_included_when_asked_and_recorded(self, tmp_path, store):
        st = _study(tmp_path)
        _complete(st, store)
        study_grading.make_packet(st, held_out=True)
        state = study.load_state(st)
        assert {key.split("/")[0] for key in state["packets"][0]["key"].values()} == {
            "roofs", "tides", "kept"}
        assert [entry["what"] for entry in state["held_out_shown"]] == ["packet"]

    def test_a_case_waiting_on_a_cell_is_left_out(self, tmp_path, store):
        st = _study(tmp_path)
        state = _complete(st, store)
        del state["cells"]["tides/agent"]
        study.save_state(st, state)
        said = study_grading.make_packet(st)
        cases = {key.split("/")[0] for key in study.load_state(st)["packets"][0]["key"].values()}
        assert cases == {"roofs"}
        assert "1 case(s) left out: not every arm has run." in said

    def test_a_graded_case_is_not_sent_again(self, tmp_path, store):
        st = _study(tmp_path)
        _complete(st, store)
        study_grading.make_packet(st)
        _grade_all(st, tmp_path)
        said = study_grading.make_packet(st)
        assert "no case is ready for a packet" in said and "2 graded already" in said
        assert len(study.load_state(st)["packets"]) == 1

    def test_a_case_partly_graded_goes_in_again_whole(self, tmp_path, store):
        st = _study(tmp_path)
        _complete(st, store)
        study_grading.make_packet(st)
        state = study.load_state(st)
        packet = state["packets"][0]
        code = next(c for c, k in packet["key"].items() if k == "roofs/agent")
        packet["grades"] = {code: {"correct": "2"}}
        study.save_state(st, state)
        study_grading.make_packet(st)
        second = study.load_state(st)["packets"][1]
        assert sorted(second["key"].values()) == [
            "roofs/agent", "roofs/pipeline", "tides/agent", "tides/pipeline"]

    def test_a_left_over_folder_is_not_written_into(self, tmp_path, store):
        st = _study(tmp_path)
        _complete(st, store)
        (st.folder / "packet-1").mkdir(parents=True)
        study_grading.make_packet(st)
        assert study.load_state(st)["packets"][0]["folder"] == "packet-2"

    def test_a_run_gone_from_the_store_is_named(self, tmp_path, store):
        st = _study(tmp_path)
        state = _complete(st, store)
        gone = UUID(state["cells"]["roofs/pipeline"]["run_id"])
        del store.runs[gone]
        said = study_grading.make_packet(st)
        assert "their runs gone from the store: roofs/pipeline" in said


# ===========================================================================
# ---- The grades and the results -------------------------------------------
# ===========================================================================

def _grades_file(tmp_path, rows, header=None, name="filled.csv"):
    path = tmp_path / name
    with open(path, "w", encoding="utf-8-sig", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(header or ["code", "case", "correct", "overreach",
                                   "missed_literature", "would_cite", "note"])
        writer.writerows(rows)
    return path


def _key(st, packet=0):
    return study.load_state(st)["packets"][packet]["key"]


def _code(st, cell_key, packet=0):
    return next(code for code, key in _key(st, packet).items() if key == cell_key)


def _grade_all(st, tmp_path, scores=None, packet=0):
    """Grade every answer of a packet: `scores` maps an arm to its
    `correct`, 2 for the pipeline and 1 for the rest by default."""
    scores = scores or {study.PIPELINE: "2"}
    rows = [[code, key.split("/")[0], scores.get(key.split("/")[1], "1"), "no", "yes", "no", ""]
            for code, key in _key(st, packet).items()]
    return study_grading.read_grades(st, _grades_file(tmp_path, rows, name=f"g{packet}.csv"))


class TestTheGrades:

    def _ready(self, tmp_path, store):
        st = _study(tmp_path)
        _complete(st, store)
        study_grading.make_packet(st)
        return st

    def test_each_answers_grades_are_read_onto_its_code(self, tmp_path, store):
        st = self._ready(tmp_path, store)
        code = _code(st, "roofs/pipeline")
        said = study_grading.read_grades(st, _grades_file(
            tmp_path, [[code, "roofs", "2", "No", "yes", "no", "Thorough."]]))
        packet = study.load_state(st)["packets"][0]
        assert packet["grades"] == {code: {"correct": "2", "overreach": "no",
                                           "missed_literature": "yes",
                                           "would_cite": "no", "note": "Thorough."}}
        assert packet["graded_at"] is not None
        assert "read grades for 1 answer(s) in packet(s) 1" in said

    def test_a_number_written_another_way_is_the_scales(self, tmp_path, store):
        st = self._ready(tmp_path, store)
        code = _code(st, "roofs/agent")
        study_grading.read_grades(st, _grades_file(tmp_path, [[code.lower(), "", "2.0", "", "", "", ""]]))
        assert study.load_state(st)["packets"][0]["grades"][code] == {"correct": "2"}

    def test_blank_rows_and_skipped_questions_are_counted(self, tmp_path, store):
        st = self._ready(tmp_path, store)
        a, b = _code(st, "roofs/agent"), _code(st, "tides/agent")
        said = study_grading.read_grades(st, _grades_file(
            tmp_path, [[a, "roofs", "1", "", "", "", ""], [b, "tides", "", "", "", "", "later"]]))
        assert "1 of them skip a question" in said
        assert "1 row(s) had no grades" in said
        assert b not in study.load_state(st)["packets"][0]["grades"]

    @pytest.mark.parametrize("row, fragment", [
        (["FFFFFF", "", "1", "", "", "", ""], "no packet of this study has the code 'FFFFFF'"),
        ([None, "roofs", "3", "", "", "", ""], "'3' is not on the scale (0, 1, 2)"),
        ([None, "roofs", "", "maybe", "", "", ""], "overreach: 'maybe' is not on the scale"),
        ([None, "tides", "1", "", "", "", ""], "is an answer to case roofs, not tides"),
    ])
    def test_a_bad_row_refuses_the_whole_file(self, tmp_path, store, row, fragment):
        st = self._ready(tmp_path, store)
        good = _code(st, "tides/pipeline")
        row = [row[0] or _code(st, "roofs/pipeline"), *row[1:]]
        with pytest.raises(study.StudyError) as caught:
            study_grading.read_grades(st, _grades_file(tmp_path, [[good, "tides", "2", "", "", "", ""], row]))
        assert fragment in str(caught.value) and "row 3" in str(caught.value)
        assert study.load_state(st)["packets"][0]["grades"] == {}

    def test_a_code_graded_twice_is_refused(self, tmp_path, store):
        st = self._ready(tmp_path, store)
        code = _code(st, "roofs/agent")
        with pytest.raises(study.StudyError, match="graded twice"):
            study_grading.read_grades(st, _grades_file(
                tmp_path, [[code, "", "1", "", "", "", ""], [code, "", "2", "", "", "", ""]]))

    def test_a_column_it_does_not_know_is_refused(self, tmp_path, store):
        st = self._ready(tmp_path, store)
        with pytest.raises(study.StudyError, match="it also has score"):
            study_grading.read_grades(st, _grades_file(tmp_path, [], header=["code", "score"]))

    def test_grades_read_again_replace_the_first(self, tmp_path, store):
        st = self._ready(tmp_path, store)
        code = _code(st, "roofs/agent")
        study_grading.read_grades(st, _grades_file(tmp_path, [[code, "", "0", "", "", "", ""]]))
        study_grading.read_grades(st, _grades_file(tmp_path, [[code, "", "2", "", "", "", ""]], name="b.csv"))
        assert study.load_state(st)["packets"][0]["grades"][code] == {"correct": "2"}


class TestTheResults:

    def _graded(self, tmp_path, store):
        st = _study(tmp_path)
        _complete(st, store)
        study_grading.make_packet(st, held_out=True)
        _grade_all(st, tmp_path)
        return st

    def _block(self, report, arm, title="Cases not held out"):
        lines = report.splitlines()
        start = next(i for i, line in enumerate(lines) if line.startswith(title))
        block = lines[start:]
        at = next(i for i, line in enumerate(block) if line.startswith(f"  {arm}:"))
        rest = [line for line in block[at + 1:]]
        end = next((i for i, line in enumerate(rest) if not line.startswith("    ")), len(rest))
        return [block[at]] + rest[:end]

    def test_grades_are_counted_by_arm(self, tmp_path, store):
        st = self._graded(tmp_path, store)
        report = study_grading.results(st)
        pipeline = self._block(report, "pipeline")
        assert pipeline[0] == "  pipeline: 2 of 2 cell(s) run, 2 graded."
        assert "    correct: 0 0, 1 0, 2 2 (of 2); mean 2.00" in pipeline
        assert "    overreach: no 2, yes 0 (of 2)" in pipeline
        agent = self._block(report, "agent")
        assert "    correct: 0 0, 1 2, 2 0 (of 2); mean 1.00" in agent

    def test_spend_is_shown_by_arm(self, tmp_path, store):
        st = self._graded(tmp_path, store)
        report = study_grading.results(st)
        assert "    tokens a cell: 10,000 on average" in self._block(report, "pipeline")
        agent = self._block(report, "agent")
        assert "    tokens a cell: 4,000 on average" in agent
        assert "    share of the matched budget spent: 40% on average" in agent
        assert "    ended: answered 2" in agent

    def test_the_held_out_half_is_hidden_and_its_showings_counted(self, tmp_path, store):
        st = self._graded(tmp_path, store)
        report = study_grading.results(st)
        assert "Held-out cases" not in report
        assert ("The held-out half (1 case(s)) is not shown; --held-out shows it. "
                "It has been shown 1 time(s), last on ") in report
        assert [e["what"] for e in study.load_state(st)["held_out_shown"]] == ["packet"]

    def test_showing_it_is_recorded(self, tmp_path, store):
        st = self._graded(tmp_path, store)
        report = study_grading.results(st, held_out=True)
        assert "  pipeline: 1 of 1 cell(s) run, 1 graded." in self._block(
            report, "pipeline", "Held-out cases")
        assert "it had been shown 1 time(s) before" in report
        assert [e["what"] for e in study.load_state(st)["held_out_shown"]] == ["packet", "results"]
        assert "It has been shown 2 time(s)" in study_grading.results(st)

    def test_a_later_packets_grades_replace_an_earlier_ones(self, tmp_path, store):
        st = self._graded(tmp_path, store)
        state = study.load_state(st)
        state["packets"].append({"number": 2, "key": {"ABCDEF": "roofs/agent"},
                                 "grades": {"ABCDEF": {"correct": "0"}}})
        study.save_state(st, state)
        agent = self._block(study_grading.results(st), "agent")
        assert "    correct: 0 1, 1 1, 2 0 (of 2); mean 0.50" in agent

    def test_nothing_graded_yet_still_reports_the_cells(self, tmp_path, store):
        st = _study(tmp_path)
        _complete(st, store)
        report = study_grading.results(st)
        assert "  agent: 2 of 2 cell(s) run, 0 graded." in report


# ===========================================================================
# ---- Both shells ----------------------------------------------------------
# ===========================================================================

@pytest.fixture
def launch(monkeypatch, tmp_path, tmp_path_factory):
    """main() in an empty folder with a home of its own, and nothing that
    touches a database or connects anything."""
    import main

    home = tmp_path_factory.mktemp("home")
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(main.config, "WORKSPACE_DIR_EXPLICIT", False)
    order = []

    def record(name, result=None):
        def fn(*args, **kwargs):
            order.append((name, args, kwargs))
            return result
        return fn

    import credentials
    monkeypatch.setattr(credentials, "LLM_PROVIDERS_FILE", "providers.json")
    monkeypatch.setattr(main, "configure_logging", record("logging"))
    monkeypatch.setattr(main, "create_db_and_tables", record("db"))
    monkeypatch.setattr(main, "_classify_legacy_threads", record("sweep"))
    monkeypatch.setattr(main, "load_project_config", lambda *a, **k: {})
    monkeypatch.setattr(main, "resolve_runtime_defaults", lambda *a, **k: ("ACME", "model-1"))
    monkeypatch.setattr(main, "setup_mcp", record("setup_mcp"))
    monkeypatch.setattr(main, "teardown_mcp", record("teardown_mcp"))
    monkeypatch.setattr(main, "run_chat", record("run_chat"))
    monkeypatch.setattr(main, "run_research", record("run_research"))
    return main, order


class TestTheCli:

    def test_status_prints_the_record(self, launch, tmp_path, capsys):
        main, order = launch
        path = _write(tmp_path)
        assert main.main(["--study", "status", str(path)]) == 0
        out = capsys.readouterr().out
        assert "Study trial" in out and "Cells complete: 0 of 6." in out
        assert not any(name == "setup_mcp" for name, *_ in order)

    def test_a_refusal_is_on_stderr(self, launch, tmp_path, capsys):
        main, _order = launch
        assert main.main(["--study", "status", str(tmp_path / "none.yaml")]) == 1
        assert "Study: No case file at" in capsys.readouterr().err

    @pytest.mark.parametrize("arguments", [["status", "x"], ["grades", "x", "y"]])
    def test_the_record_refuses_held_out_where_it_shows_nothing(self, tmp_path, arguments):
        """`act` is what both shells call, so it holds the rule itself
        rather than trusting each shell's own check, and refuses before it
        reads anything."""
        with pytest.raises(study.StudyError, match="--held-out goes with judge, packet or results"):
            study.act(arguments, held_out=True)

    @pytest.mark.parametrize("arguments", [["status", "x"], ["grades", "x", "y"], ["results", "x"]])
    def test_the_record_refuses_a_sample_of_anything_but_a_packet(self, arguments):
        with pytest.raises(study.StudyError, match="--sample goes with packet"):
            study.act(arguments, sample=2)

    @pytest.mark.parametrize("action", study.SENDS)
    def test_what_makes_model_calls_is_not_done_as_the_records_reading(self, tmp_path, action):
        """`act` returns a report, so a shell that sent it `run` or `judge`
        would show nothing of a run that takes hours."""
        with pytest.raises(study.StudyError, match="^takes status <case-file> . packet"):
            study.act([action, str(_write(tmp_path))])

    def test_the_record_takes_held_out_with_results(self, tmp_path):
        assert "Held-out cases (1):" in study.act(["results", str(_write(tmp_path))], held_out=True)

    def test_run_goes_through_the_research_setup(self, launch, tmp_path, monkeypatch):
        main, order = launch
        monkeypatch.setattr(main, "run_study", lambda *a, **k: order.append(("run_study", a, k)) or 0)
        path = _write(tmp_path)
        assert main.main(["--study", "run", str(path), "--effort", "low"]) == 0
        (name, args, kwargs), = [entry for entry in order if entry[0] == "run_study"]
        assert args == (str(path), "ACME", "model-1")
        assert kwargs["effort"] == "low"
        names = [entry[0] for entry in order]
        assert names.index("setup_mcp") < names.index("run_study")
        assert "run_research" not in names

    def test_judge_goes_the_same_way_and_takes_no_session_model(self, launch, tmp_path, monkeypatch):
        main, order = launch
        for name in ("run_study", "run_study_judge"):
            monkeypatch.setattr(main, name, lambda *a, _name=name, **k: order.append((_name, a, k)) or 0)
        path = _write(tmp_path)
        assert main.main(["--study", "judge", str(path), "--held-out"]) == 0
        names = [entry[0] for entry in order]
        assert "run_study" not in names and "run_research" not in names
        assert names.index("setup_mcp") < names.index("run_study_judge")
        (_name, args, kwargs), = [entry for entry in order if entry[0] == "run_study_judge"]
        assert (args, kwargs) == ((str(path),), {"held_out": True})

    @pytest.mark.parametrize("argv, said", [
        (["--study", "bogus", "x"], "--study takes one of: run, status, judge, packet, grades, results"),
        (["--sample", "3"], "--held-out and --sample go with --study"),
        (["--study", "results", "x", "--sample", "3"], "--sample goes with packet"),
        (["--study", "judge", "x", "--sample", "3"], "--sample goes with packet"),
        (["--study", "packet", "x", "--sample", "0"], "--sample takes how many questions"),
        (["--study", "packet", "x", "--sample", "-2"], "--sample takes how many questions"),
        (["--study", "packet", "x", "--sample", "two"], "argument --sample: invalid int value"),
        (["--study", "run", "x", "--held-out"], "--held-out goes with judge, packet or results"),
        (["--doctor", "--sample", "3"], "--sample"),
        (["--study", "grades", "x"], "Usage: --study grades <case-file> <grades.csv>"),
        (["--study", "status", "x", "y"], "Usage: --study status <case-file>"),
        (["--held-out"], "--held-out and --sample go with --study"),
        (["--study", "status", "x", "--held-out"], "--held-out goes with judge, packet or results"),
        (["a question", "--study", "run", "x"], "--study takes a case file and runs by itself"),
        # nargs="+" takes a question typed after the case file as one more
        # argument, which is refused as one too many.
        (["--study", "run", "x", "a question"], "Usage: --study run <case-file>"),
        (["--study", "status", "x", "--model-table"], "--study takes a case file and runs by itself"),
        (["--study", "status", "x", "--tui"], "use /research --study inside the TUI"),
    ])
    def test_what_it_cannot_be_given_with(self, argv, said, launch, monkeypatch, capsys):
        """Under `launch`, so a check that let one through would reach
        stubs, never a real setup or a real home."""
        main, order = launch
        monkeypatch.setattr(main, "run_study", lambda *a, **k: order.append(("run_study",)) or 0)
        with pytest.raises(SystemExit) as exit_info:
            main.main(argv)
        assert exit_info.value.code == 2
        assert said in capsys.readouterr().err
        assert order == []

    def test_held_out_reaches_the_results(self, launch, tmp_path, capsys):
        main, _order = launch
        path = _write(tmp_path)
        assert main.main(["--study", "results", str(path)]) == 0
        assert "Held-out cases (1):" not in capsys.readouterr().out
        assert main.main(["--study", "results", str(path), "--held-out"]) == 0
        assert "Held-out cases (1):" in capsys.readouterr().out

    def test_a_sample_reaches_the_packet(self, launch, tmp_path, monkeypatch, capsys):
        main, _order = launch
        seen = {}
        monkeypatch.setattr(study_grading, "make_packet",
                            lambda st, **kwargs: seen.update(kwargs) or "made")
        assert main.main(["--study", "packet", str(_write(tmp_path)), "--sample", "2"]) == 0
        assert (seen["sample"], seen["held_out"]) == (2, False)
        assert "made" in capsys.readouterr().out

    def test_a_judge_prints_as_a_run_does_and_says_how_to_go_on(self, tmp_path, monkeypatch, capsys):
        import main

        seen = {}

        def run(st, **kwargs):
            seen.update(kwargs, name=st.name)
            yield PipelineEvent(kind="study_cell", text="roofs/pipeline")
            yield PipelineEvent(kind="trace_line", text="Study trial: graded one.")
            raise RuntimeError("the provider failed")

        monkeypatch.setattr(study_judge, "run", run)
        monkeypatch.setattr(main, "_ModelWait", lambda: Mock())
        path = str(_write(tmp_path))
        assert main.run_study_judge(path, held_out=True) == 1
        out = capsys.readouterr().out
        assert seen == {"held_out": True, "name": "trial"}
        assert "- Study trial: graded one." in out
        assert "every answer graded" in out and "pipeline cell" not in out
        assert f"venastine --study judge {path} --held-out" in out

    def test_a_refused_judge_is_on_stderr(self, tmp_path, monkeypatch, capsys):
        import main

        monkeypatch.setattr(main, "_ModelWait", lambda: Mock())
        assert main.run_study_judge(str(_write(tmp_path))) == 1
        assert "names no judge" in capsys.readouterr().err
        assert main.run_study_judge(str(tmp_path / "none.yaml")) == 1
        assert "No case file at" in capsys.readouterr().err

    def test_a_study_prints_as_a_research_run_does(self, tmp_path, monkeypatch, capsys):
        import main

        def run(st, **kwargs):
            yield PipelineEvent(kind="study_cell", text="roofs/pipeline")
            yield PipelineEvent(kind="trace_line", text="Study trial: case roofs, arm pipeline.")
            yield PipelineEvent(kind="pass_start", pass_id="Pass 0")
            yield PipelineEvent(kind="tool_call", pass_id="Pass 0", tool="web_search", text="roofs")

        monkeypatch.setattr(study_run, "run", run)
        monkeypatch.setattr(main, "_ModelWait", lambda: Mock())
        assert main.run_study(str(_write(tmp_path)), "ACME", "model-1", effort="high") == 0
        out = capsys.readouterr().out.splitlines()
        assert out[-3:] == ["- Study trial: case roofs, arm pipeline.", "-> Pass 0",
                            "     > web_search  roofs"]

    def test_a_cell_that_fails_says_how_to_go_on(self, tmp_path, monkeypatch, capsys):
        import main

        def run(st, **kwargs):
            yield PipelineEvent(kind="trace_line", text="Study trial: case roofs, arm pipeline.")
            raise RuntimeError("the provider failed")

        monkeypatch.setattr(study_run, "run", run)
        monkeypatch.setattr(main, "_ModelWait", lambda: Mock())
        path = str(_write(tmp_path))
        assert main.run_study(path, "ACME", "model-1") == 1
        out = capsys.readouterr().out
        assert "The study stopped: the provider failed" in out
        assert f"venastine --study run {path}" in out
        # A path with a space is one argument only in quotes, and the command
        # is there to be copied.
        spaced = str(_write(tmp_path, name="my cases.yaml"))
        assert main.run_study(spaced, "ACME", "model-1") == 1
        assert f'venastine --study run "{spaced}"' in capsys.readouterr().out
        monkeypatch.setattr(study_judge, "run", run)
        assert main.run_study_judge(spaced) == 1
        assert f'venastine --study judge "{spaced}"' in capsys.readouterr().out

    def test_a_refused_record_is_said_and_nothing_else(self, tmp_path, monkeypatch, capsys):
        import main

        def run(st, **kwargs):
            raise study.StudyError("Case roofs's question has changed")
            yield

        monkeypatch.setattr(study_run, "run", run)
        monkeypatch.setattr(main, "_ModelWait", lambda: Mock())
        assert main.run_study(str(_write(tmp_path)), "ACME", "model-1") == 1
        captured = capsys.readouterr()
        assert "Study: Case roofs's question has changed" in captured.err
        assert "The study stopped" not in captured.out

    def test_the_printer_prints_what_a_research_run_printed(self, capsys):
        import main

        for event in (PipelineEvent(kind="pass_start", pass_id="Pass 1"),
                      PipelineEvent(kind="stage", pass_id="D1"),
                      PipelineEvent(kind="tool_result", tool="fetch_url", ok=False, text="403"),
                      PipelineEvent(kind="tool_result", tool="fetch_url", ok=True),
                      PipelineEvent(kind="trace_line", text="a line"),
                      PipelineEvent(kind="run_started", text="id"),
                      PipelineEvent(kind="pass_complete", pass_id="Pass 1", ok=True),
                      PipelineEvent(kind="study_cell", text="a/agent")):
            main._print_research_event(event)
        assert capsys.readouterr().out.splitlines() == [
            "-> Pass 1", ".. D1", "     x fetch_url  403", "- a line"]


@pytest.fixture
def tui(monkeypatch):
    import tui.app as tapp

    started = []
    monkeypatch.setattr(tapp, "_start_study",
                        lambda app, st, path, *how: started.append((st.name, path, *how)))
    monkeypatch.setattr(tapp.hosted, "is_shared", lambda: False)
    app = SimpleNamespace(
        _settings={}, _transcript=Mock(),
        refuse_if_occupied=Mock(return_value=False),
        call_from_thread=lambda fn, *args: fn(*args),
        run_worker=lambda worker, **_kwargs: worker())
    return tapp, app, started


class TestTheTui:

    def test_a_quoted_path_is_one_argument(self):
        import tui.app as tapp

        assert tapp._study_arguments(r' results "C:\My Studies\cases.yaml" --held-out') == (
            ["results", r"C:\My Studies\cases.yaml"], True, None)
        assert tapp._study_arguments(" status cases.yaml") == (["status", "cases.yaml"], False, None)

    @pytest.mark.parametrize("text, sample", [
        ("packet c.yaml --sample 3", 3), ("packet --sample 3 c.yaml", 3),
        ("packet c.yaml --sample=3", 3), ("packet c.yaml", None),
        # 0 is refused with what --sample takes, as each of these is.
        ("packet c.yaml --sample", 0), ("packet c.yaml --sample three", 0),
        ("packet c.yaml --sample -2", 0),
    ])
    def test_a_sample_is_read_wherever_it_is_typed(self, text, sample):
        import tui.app as tapp

        assert tapp._study_arguments(text) == (["packet", "c.yaml"], False, sample)

    def test_a_path_with_a_space_is_given_back_quoted(self):
        import tui.app as tapp

        assert tapp._quoted("C:/a b/c.yaml") == '"C:/a b/c.yaml"'
        assert tapp._quoted("c.yaml") == "c.yaml"

    def test_status_is_written(self, tui, tmp_path):
        tapp, app, started = tui
        folder = tmp_path / "my folder"
        folder.mkdir()
        path = _write(folder)
        tapp._cmd_research(app, f'--study status "{path}"')
        (text,), _ = app._transcript.write_system.call_args
        assert "Cells complete: 0 of 6." in text
        assert started == []
        app.refuse_if_occupied.assert_not_called()

    def test_run_starts_the_study_when_the_session_is_free(self, tui, tmp_path):
        tapp, app, started = tui
        path = _write(tmp_path)
        tapp._cmd_research(app, f"--study run {path}")
        app.refuse_if_occupied.assert_called_once_with("run a study")
        assert started == [("trial", str(path), "run", False)]

    def test_judge_starts_the_same_way(self, tui, tmp_path):
        tapp, app, started = tui
        path = _write(tmp_path)
        tapp._cmd_research(app, f"--study judge {path} --held-out")
        app.refuse_if_occupied.assert_called_once_with("grade a study")
        assert started == [("trial", str(path), "judge", True)]

    def test_a_sample_reaches_the_packet(self, tui, tmp_path, monkeypatch):
        tapp, app, _started = tui
        seen = {}
        monkeypatch.setattr(study_grading, "make_packet",
                            lambda st, **kwargs: seen.update(kwargs) or "made")
        tapp._cmd_research(app, f"--study packet {_write(tmp_path)} --sample 2")
        assert seen["sample"] == 2
        app._transcript.write_system.assert_called_once_with("made")

    def test_run_is_refused_while_the_session_is_busy(self, tui, tmp_path):
        tapp, app, started = tui
        app.refuse_if_occupied.return_value = True
        tapp._cmd_research(app, f"--study run {_write(tmp_path)}")
        assert started == []

    @pytest.mark.parametrize("text, said", [
        ("--study", "Usage: /research --study run <case-file> | status"),
        ("--study bogus x", "Usage: /research --study"),
        ("--study grades x", "Usage: /research --study"),
        ("--study status x --held-out", "--held-out goes with judge, packet or results."),
        ("--study run x --held-out", "--held-out goes with judge, packet or results."),
        ("--study results x --sample 2", "--sample goes with packet."),
        ("--study packet x --sample two", "--sample takes how many questions to choose"),
    ])
    def test_what_it_refuses(self, tui, text, said):
        tapp, app, started = tui
        tapp._cmd_research(app, text)
        (written,), _ = app._transcript.write_error.call_args
        assert written.startswith(said)
        assert started == []

    def test_a_missing_case_file_is_said(self, tui, tmp_path):
        tapp, app, started = tui
        tapp._cmd_research(app, f"--study run {tmp_path / 'none.yaml'}")
        (written,), _ = app._transcript.write_error.call_args
        assert written.startswith("[study: No case file at")
        assert started == []

    def test_it_is_off_in_a_shared_demo(self, tui, tmp_path, monkeypatch):
        tapp, app, started = tui
        monkeypatch.setattr(tapp.hosted, "is_shared", lambda: True)
        tapp._cmd_research(app, f"--study status {_write(tmp_path)}")
        (written,), _ = app._transcript.write_error.call_args
        assert written.startswith("Studies are off in this shared demo")
        app._transcript.write_system.assert_not_called()

    def test_the_registry_usage_names_it(self):
        from tui.app import research_usage

        assert "--study <run|status|judge|packet|grades|results> <case-file>" in research_usage()
        assert "[--sample N]" in research_usage()

    def test_a_quit_mid_study_is_reported_as_one(self, tmp_path, monkeypatch):
        import tui.app as tapp

        posted = []
        app = SimpleNamespace(
            _busy=False, _research_run_id=None, _shutting_down=True, _settings={},
            provider_name="ACME", model="model-1", effort=None,
            _transcript=Mock(), _raven=SimpleNamespace(state=None),
            _research_progress=Mock(), post_message=posted.append,
            run_worker=lambda worker, **_kwargs: worker())

        def run(st, **kwargs):
            yield PipelineEvent(kind="trace_line", text="a line")
            raise AssertionError("the study went on after the quit")

        monkeypatch.setattr(study_run, "run", run)
        tapp._start_study(app, _study(tmp_path), "cases.yaml")
        assert len(posted) == 1 and posted[0].abandoned is True
        assert posted[0].error is None

    def test_the_worker_forwards_each_event_and_says_it_ended(self, tmp_path, monkeypatch):
        import tui.app as tapp

        posted = []
        app = SimpleNamespace(
            _busy=False, _research_run_id="x", _shutting_down=False, _settings={},
            provider_name="ACME", model="model-1", effort="high",
            _transcript=Mock(), _raven=SimpleNamespace(state=None),
            _research_progress=Mock(), post_message=posted.append,
            run_worker=lambda worker, **_kwargs: worker())
        seen = {}

        def run(st, **kwargs):
            seen.update(kwargs)
            yield PipelineEvent(kind="study_cell", text="roofs/pipeline")
            yield PipelineEvent(kind="trace_line", text="a line")

        monkeypatch.setattr(study_run, "run", run)
        tapp._start_study(app, _study(tmp_path), "cases.yaml")
        kinds = [type(m).__name__ for m in posted]
        assert kinds == ["PipelineEventMessage", "PipelineEventMessage", "StudyFinished"]
        assert posted[-1].error is None and not posted[-1].abandoned
        assert (seen["provider_name"], seen["model"], seen["effort"]) == ("ACME", "model-1", "high")
        assert app._busy is True
        app._research_progress.start_run.assert_called_once()

    def test_the_worker_has_the_judge_grade_when_asked(self, tmp_path, monkeypatch):
        import tui.app as tapp

        posted, seen = [], {}
        app = SimpleNamespace(
            _busy=False, _research_run_id="x", _shutting_down=False, _settings={},
            provider_name="ACME", model="model-1", effort="high", _activity="sink",
            _transcript=Mock(), _raven=SimpleNamespace(state=None),
            _research_progress=Mock(), post_message=posted.append,
            run_worker=lambda worker, **_kwargs: worker())

        def judge(st, **kwargs):
            seen.update(kwargs)
            yield PipelineEvent(kind="trace_line", text="a line")

        monkeypatch.setattr(study_judge, "run", judge)
        monkeypatch.setattr(study_run, "run", Mock(side_effect=AssertionError("ran the cells")))
        tapp._start_study(app, _study(tmp_path), "cases.yaml", "judge", True)
        assert seen == {"held_out": True, "activity": "sink"}
        assert posted[-1].error is None
        assert posted[-1].command == "/research --study judge cases.yaml --held-out"
        app._transcript.write_user.assert_called_once_with(
            "/research --study judge cases.yaml --held-out")

    def test_a_refused_record_is_an_answer_not_a_crash(self, tmp_path, monkeypatch):
        import tui.app as tapp

        posted = []
        app = SimpleNamespace(
            _busy=False, _research_run_id=None, _shutting_down=False, _settings={},
            provider_name="ACME", model="model-1", effort=None,
            _transcript=Mock(), _raven=SimpleNamespace(state=None),
            _research_progress=Mock(), post_message=posted.append,
            run_worker=lambda worker, **_kwargs: worker())

        def run(st, **kwargs):
            raise study.StudyError("changed")
            yield

        monkeypatch.setattr(study_run, "run", run)
        tapp._start_study(app, _study(tmp_path), "cases.yaml")
        assert isinstance(posted[-1].error, study.StudyError)

    def _finished(self, **message):
        import tui.app as tapp

        host = SimpleNamespace(
            _busy=True, _write_turn_time=Mock(), _raven=SimpleNamespace(state=None),
            _research_progress=Mock(), _sync_sidebar_timer=Mock(),
            _transcript=Mock(), _write_failure=Mock())
        tapp.VenastineApp.on_study_finished(host, tapp.StudyFinished("C:/a b/c.yaml", **message))
        return host

    def test_an_ending_says_how_to_go_on(self):
        host = self._finished(error=RuntimeError("boom"))
        assert host._busy is False
        host._write_failure.assert_called_once()
        (text,), _ = host._transcript.write_system.call_args
        assert text.endswith('/research --study run "C:/a b/c.yaml"')

    @pytest.mark.parametrize("how, said", [
        ({"error": RuntimeError("boom")}, "Answers graded are kept, and the rest go on with"),
        ({"abandoned": True}, "Answers graded are kept"),
        ({}, '/research --study results "C:/a b/c.yaml" shows its grades'),
    ])
    def test_a_judge_s_ending_is_its_own(self, how, said):
        host = self._finished(action="judge", **how)
        (text,), _ = host._transcript.write_system.call_args
        assert said in text and "pipeline cell" not in text
        if how:
            assert '/research --study judge "C:/a b/c.yaml"' in text

    def test_a_quit_keeps_the_finished_cells(self):
        host = self._finished(abandoned=True)
        (text,), _ = host._transcript.write_system.call_args
        assert "Finished cells are kept" in text

    def test_a_refused_record_is_shown_as_an_error(self):
        host = self._finished(error=study.StudyError("changed"))
        host._transcript.write_error.assert_called_once_with("[study: changed]")
        host._write_failure.assert_not_called()

    def test_a_cell_starting_starts_the_panel_again(self):
        import tui.app as tapp

        host = SimpleNamespace(_research_progress=Mock(), _transcript=Mock(),
                               _raven=SimpleNamespace(state=None),
                               _sync_sidebar_timer=Mock())
        tapp.VenastineApp.on_pipeline_event_message(host, tapp.PipelineEventMessage(
            PipelineEvent(kind="study_cell", text="roofs/agent")))
        host._research_progress.start_run.assert_called_once()


class TestInTheMountedApp:
    """The command typed into a running app: its dispatch, its worker, the
    panel, the transcript and the ending, with only the pipeline and the
    agent loop stood in."""

    @pytest.mark.asyncio
    async def test_a_study_runs_and_reports_in_the_tui(self, tmp_path, store, monkeypatch):
        from tests.conftest import settle
        from tui.app import VenastineApp, _cmd_research

        calls = []
        monkeypatch.setattr("core.reasoning.orchestrator.stream_deep_research_pipeline",
                            _pipeline(calls, store))
        monkeypatch.setattr("core.reasoning.output_writer.write_run_artifacts",
                            lambda run: None)
        _agent(monkeypatch, [("An answer.", "complete", 100, 100)])
        folder = tmp_path / "my folder"
        folder.mkdir()
        path = _write(folder, "cases:\n  - id: a\n    question: Why?\n")

        def said(fragment):
            return any(fragment in text for _role, text in app._transcript._entries)

        app = VenastineApp("ANTHROPIC", "test-model", {})
        async with app.run_test() as pilot:
            _cmd_research(app, f'--study run "{path}"')
            assert await settle(pilot, lambda: said("its cells have run")), \
                "the study never said it ended"
            assert app._busy is False
            _cmd_research(app, f'--study status "{path}"')
            assert await settle(pilot, lambda: said("Cells complete: 2 of 2.")), \
                "status never arrived"

        assert said("Study cases: case a, arm agent: answered, 200 of 10,000 tokens.")
        assert [c["unattended"] for c in calls] == [True]


# ===========================================================================
# ---- The documents --------------------------------------------------------
# ===========================================================================

class TestTheGuide:

    TEXT = (ROOT / "docs" / "STUDIES.md").read_text(encoding="utf-8")

    def test_the_npm_package_ships_the_guide_and_the_example(self):
        files = json.loads((ROOT / "package.json").read_text(encoding="utf-8"))["files"]
        assert "docs/STUDIES.md" in files and "docs/study-example.yaml" in files

    def test_the_readme_links_it(self):
        assert "docs/STUDIES.md" in (ROOT / "README.md").read_text(encoding="utf-8")

    def test_the_clis_help_names_it(self):
        import main

        action = next(a for a in main.build_parser()._actions if a.dest == "study")
        assert "docs/STUDIES.md" in action.help

    def test_it_names_every_action_and_arm(self):
        for action, args in study.ACTIONS.items():
            assert f"`{action} {' '.join(args)}`" in self.TEXT, action
        for arm in study.ARMS:
            assert f"`{arm}`" in self.TEXT, arm

    def test_the_default_rubric_it_shows_is_the_codes(self):
        for item in study.DEFAULT_RUBRIC:
            assert f"`{item.id}`" in self.TEXT, item.id

    def test_the_round_limit_it_states_is_the_codes(self):
        assert f"{study_run.MAX_PUSH_ROUNDS} rounds" in self.TEXT
