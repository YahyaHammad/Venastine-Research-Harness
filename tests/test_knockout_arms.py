"""
test_knockout_arms.py

ROADMAP_v3 §115 (ME5-ME9): a study's knock-out arms, the pipeline with one
model pass removed.

THE ENGINE TESTS DRIVE THE REAL PIPELINE, as test_research_resume.py does:
every pass on the real loop, real pass threads (the suite's fake storage)
and real run records; only the model is scripted. It answers by the pass its
system prompt names and records each call's input, so a test can ask which
passes ran and what each was told. Three things are held for every arm:

  * the pass it removes makes no model call, and the run still completes;
  * every pass AFTER it is told (its input ends with the arm's line), and
    no pass before it is (ME7);
  * a branch from a full run's kept save point ends exactly where a fresh
    run of the same arm ends, having run only what follows the point (ME6).

The study tests use test_study.py's stand-ins for the run store and the
pipeline, which take any keyword, so the call is also bound to the real
signature once.
"""

import inspect
import json
from types import SimpleNamespace
from uuid import UUID, uuid4

import pytest

import config
import prompts.system_prompts as system_prompts
from core.client import ModelResponse, StreamToken, ToolCallRequest
from core.memory import ConversationMemory
from core.reasoning import (
    annotated_draft,
    constant_sweep,
    knockout,
    model_table,
    orchestrator,
    output_writer,
    pipeline_storage,
    resume,
    run_variance,
    study,
    study_grading,
    study_run,
)
from core.reasoning.events import PipelineEvent
from core.reasoning.pipeline_storage import load_pipeline_run
from core.reasoning.resume import ResumeRefused
from core.reasoning.run_variance import ComparisonError

QUESTION = "What does the evidence say about Z?"
DRAFT = "X is documented. Y is claimed. Together they suggest Z."
STRONG = "https://www.nature.com/articles/knockout-test"
QUOTE = "the passage that supports it"

#: Every model pass, in the order the pipeline runs them.
PASS_ORDER = ["Pass 0", "Pass 1", "Pass 2", "Pass 3a", "Pass 3b", "Pass 3c",
              "Pass 4", "Pass 6a", "Pass 6b", "Final synthesis"]


def _source():
    return {"url": STRONG, "quote": QUOTE, "similarity_score": 0.9,
            "authority_adjustment": 0.0, "authority_reason": ""}


def _untold(text):
    """A pass's input without the line a knock-out run adds to it."""
    return text.split("\n\n[About this run: ")[0]


def _batch_ids(pass_id, pass_input):
    entries = json.loads(_untold(pass_input))
    if pass_id == "Pass 6a":
        return [e["claim"]["id"] for e in entries]
    return [e["id"] for e in entries]


def _answer(pass_id, pass_input):
    """test_research_resume.py's well-behaved model: C2 is factual and 3a
    leaves it ungrounded, so gate D1 flags it and the loop runs once."""
    if pass_id == "Pass 0":
        return json.dumps({"key_entities_or_subjects": ["X", "Y"], "outline": ["a"]})
    if pass_id == "Pass 1":
        return DRAFT
    if pass_id == "Pass 2":
        return json.dumps([
            {"id": "C1", "text": "X is documented.", "type": "factual",
             "entities": ["X"], "source_span": "X is documented."},
            {"id": "C2", "text": "Y is claimed.", "type": "factual",
             "entities": ["Y"], "source_span": "Y is claimed."},
            {"id": "C3", "text": "Together they suggest Z.", "type": "synthesis",
             "entities": [], "source_span": "Together they suggest Z."},
        ])
    if pass_id == "Pass 3a":
        return json.dumps([
            {"claim_id": "C1", "sources": [_source()], "status": "grounded"},
            {"claim_id": "C2", "sources": [], "status": "ungrounded"},
        ])
    if pass_id == "Pass 3b":
        return json.dumps([{"claim_id": c, "fallacies": [], "contradictions": [],
                            "severity": 0.0} for c in ("C1", "C2")])
    if pass_id == "Pass 3c":
        return json.dumps({"coverage_score": 0.9, "gaps": []})
    if pass_id == "Pass 4":
        return json.dumps({"per_claim_flags": {}})
    if pass_id == "Pass 6a":
        return json.dumps([{"claim_id": i, "revised_text": f"{i}, revised."}
                           for i in _batch_ids(pass_id, pass_input)])
    if pass_id == "Pass 6b":
        ids = _batch_ids(pass_id, pass_input)
        return json.dumps({
            "grounding": [{"claim_id": i, "sources": [_source()], "status": "grounded"}
                          for i in ids],
            "critic": [{"claim_id": i, "fallacies": [], "contradictions": [],
                        "severity": 0.0} for i in ids]})
    if pass_id == "Final synthesis":
        return "The report."
    raise AssertionError(f"no scripted answer for {pass_id!r}")


class Model:
    """The scripted provider: answers by pass, records (pass, first input)
    for every call, and fails a pass named in `broken` with a provider error."""

    def __init__(self):
        self.calls = []
        self.broken = set()

    @property
    def passes(self):
        return [pass_id for pass_id, _text in self.calls]

    def __call__(self, client, provider_name, model, messages, system_prompt,
                 tool_schemas, temperature=None, effort=None):
        pass_id = system_prompt[2:-2]
        first = next(m["content"] for m in messages if m.get("role") == "user")
        self.calls.append((pass_id, first))
        if pass_id in self.broken:
            raise RuntimeError(f"{pass_id}: the provider is down")
        text = _answer(pass_id, first)
        response = ModelResponse(text=text, usage={"input_tokens": 1, "output_tokens": 1})
        yield StreamToken(text_delta=text)
        yield StreamToken(final_response=response)


@pytest.fixture
def harness(mocker, fake_storage, tmp_path):
    """The pipeline on the real loop with the scripted Model."""
    mocker.patch("core.loop.api_initialization", return_value=object())
    mocker.patch.object(config, "OUTPUT_DIR", str(tmp_path))
    mocker.patch.object(system_prompts, "pass_prompt",
                        side_effect=lambda pass_id, *a, **k: f"[[{pass_id}]]")
    model = Model()
    mocker.patch("core.loop.call_model_stream", side_effect=model)
    mocker.patch("core.loop.registry.composed_url", return_value=None)

    def drive(**kwargs):
        events, error = [], None
        stream = orchestrator.stream_deep_research_pipeline(
            user_query=QUESTION, model="m", provider_name="TESTV1", **kwargs)
        try:
            events.extend(stream)
        except Exception as exc:  # noqa: BLE001 -- the outcome under test
            error = exc
        started = next((e.text for e in events if e.kind == "run_started"), None)
        return SimpleNamespace(
            events=events, error=error, run_id=UUID(started) if started else None,
            run=next((e.run for e in events if e.kind == "run_complete"), None))

    return SimpleNamespace(drive=drive, model=model)


def _outcome(run):
    """What a run's result is made of, without its trace and its times."""
    claims = [(c.id, c.text, c.type, c.grounding_status, c.confidence_tier,
               c.retry_count, c.revision_text, c.final_text, c.annotation,
               c.assumption_flags, c.critic_severity)
              for c in run.claims]
    return claims, run.final_report


def _block(arm):
    return knockout.block(knockout.BY_ARM[arm])


def _full_with_points(harness):
    """A full run that keeps its save points, as a study's pipeline cell does."""
    kept = {}
    full = harness.drive(keep_points=kept.__setitem__)
    assert full.error is None, full.error
    harness.model.calls.clear()
    return full, kept


def _reads(full, pass_id, url, text):
    """Store a page read in the thread `pass_id` ran in, as the loop stores
    one: the scripted model calls no tool of its own."""
    entry = next(e for e in full.run.pass_threads if e["pass"] == pass_id)
    memory = ConversationMemory(thread_id=UUID(entry["thread_id"]))
    memory.add_assistant_message(ModelResponse(text="", tool_calls=[
        ToolCallRequest(id="read-1", name="fetch_url", input={"url": url})]))
    memory.add_tool_result("read-1", {"url": url, "content": text})


# ===========================================================================
# ---- The arms themselves ---------------------------------------------------
# ===========================================================================

class TestTheArms:

    def test_seven_arms_one_for_every_model_pass_but_the_draft_and_the_claims(self):
        removed = [p for knock in knockout.KNOCK_OUTS for p in knock.removed]
        assert sorted(removed) == sorted(set(PASS_ORDER) - {"Pass 1", "Pass 2"})
        assert len(knockout.KNOCK_OUTS) == 7

    def test_every_branch_stage_is_a_stage_a_resume_point_names(self):
        stages = (resume.STAGES_BEFORE_LOOP + resume.LOOP_STAGES
                  + resume.STAGES_AFTER_LOOP)
        assert set(knockout.BRANCH_STAGES) <= set(stages)

    @pytest.mark.parametrize("knock", knockout.KNOCK_OUTS, ids=lambda k: k.arm)
    def test_every_arm_but_the_plan_has_a_boundary_right_before_its_pass(self, knock):
        """The nearest stage before the removed pass that makes a model
        call is a kept boundary, so a branch reruns nothing it shares."""
        before = [s for s in resume.STAGES_BEFORE_LOOP + resume.STAGES_AFTER_LOOP
                  if resume.position(s) < resume.position(knock.first)]
        if knock.first == "Pass 0":
            assert before == []
            return
        nearest = max((s for s in knockout.BRANCH_STAGES
                       if resume.position(s) < resume.position(knock.first)),
                      key=resume.position)
        between = [s for s in before
                   if resume.position(nearest) < resume.position(s)
                   and s in resume.LLM_PASSES]
        assert between == [], (knock.arm, nearest, between)

    def test_a_pass_after_the_removed_one_is_told_and_none_before(self):
        knock = knockout.BY_ARM[knockout.WITHOUT_COMPLETENESS]
        assert [p for p in PASS_ORDER if knock.later(p)] == [
            "Pass 4", "Pass 6a", "Pass 6b", "Final synthesis"]
        assert knockout.told(knock, "Pass 3b", "input") == "input"
        assert knockout.told(knock, "Pass 4", "input") == f"input\n\n{_block(knock.arm)}"
        assert knockout.told(None, "Pass 4", "input") == "input"

    def test_the_revision_loop_s_arm_tells_only_the_synthesis(self):
        knock = knockout.BY_ARM[knockout.WITHOUT_REVISION]
        assert [p for p in PASS_ORDER if knock.later(p)
                and p not in knock.removed] == ["Final synthesis"]

    def test_a_branch_starts_at_the_newest_kept_point_before_the_pass(self):
        knock = knockout.BY_ARM[knockout.WITHOUT_ASSUMPTIONS]
        kept = {stage: {"stage": stage} for stage in knockout.BRANCH_STAGES}
        assert knock.branch_point(kept)[0] == "Pass 3c"
        del kept["Pass 3c"]
        assert knock.branch_point(kept)[0] == "Pass 3b"
        # A stage no arm branches from is never chosen, kept or not.
        assert knock.branch_point({"Pass 4": {"stage": "Pass 4"}}) is None
        assert knock.branch_point({}) is None

    def test_the_plan_s_arm_never_branches(self):
        knock = knockout.BY_ARM[knockout.WITHOUT_PLAN]
        kept = {stage: {"stage": stage} for stage in knockout.BRANCH_STAGES}
        assert knock.branch_point(kept) is None

    def test_the_told_line_is_taken_out_word_for_word(self):
        knock = knockout.BY_ARM[knockout.WITHOUT_CRITIQUE]
        text = f"The answer. {knock.note} More.\n\n{knockout.block(knock)}"
        stripped = knockout.strip_notes(text)
        assert knock.note not in stripped and "About this run" not in stripped
        assert stripped.startswith("The answer.") and "More." in stripped

    def test_a_run_s_arm_is_read_from_its_first_attempt(self):
        knock = knockout.BY_ARM[knockout.WITHOUT_PLAN]
        history = [{"settings": {"knock_out": knockout.settings(knock)}},
                   {"settings": {}}]
        assert knockout.recorded_arm(history) == knockout.WITHOUT_PLAN
        assert knockout.recorded_arm([{"settings": {}}]) is None
        assert knockout.recorded_arm(None) is None


# ===========================================================================
# ---- The real pipeline, one pass removed -------------------------------------
# ===========================================================================

class TestARemovedPass:

    @pytest.mark.parametrize("arm", knockout.ARMS)
    def test_it_makes_no_call_and_every_later_pass_is_told(self, harness, arm):
        knock = knockout.BY_ARM[arm]
        result = harness.drive(knock_out=arm)

        assert result.error is None, result.error
        assert load_pipeline_run(result.run_id)["status"] == "complete"
        assert not set(harness.model.passes) & set(knock.removed), harness.model.passes
        assert harness.model.calls, "no pass ran at all"
        for pass_id, text in harness.model.calls:
            assert text.endswith(_block(arm)) == knock.later(pass_id), (pass_id, text[-120:])
        assert any(line.startswith(f"{knock.removed[0]}: removed in this run")
                   or line.startswith("D1: ") and "is removed in this run" in line
                   for line in result.run.trace), result.run.trace

    def test_a_full_run_tells_no_pass(self, harness):
        assert harness.drive().error is None
        assert not any("[About this run: " in text for _p, text in harness.model.calls)

    def test_without_grounding_the_factual_claims_go_through_the_loop(self, harness):
        full = harness.drive().run
        without = harness.drive(knock_out=knockout.WITHOUT_GROUNDING).run
        by_id = {c.id: c for c in full.claims}
        # C1 was grounded by 3a in the full run and needed no revision;
        # without 3a it is flagged, revised and grounded by 6b.
        assert by_id["C1"].retry_count == 0
        assert next(c for c in without.claims if c.id == "C1").retry_count == 1

    def test_without_revision_a_flagged_claim_keeps_its_pass_5_tier(self, harness):
        run = harness.drive(knock_out=knockout.WITHOUT_REVISION).run
        c2 = next(c for c in run.claims if c.id == "C2")
        assert c2.retry_count == 0 and c2.revision_text is None
        assert c2.annotation == f"[{c2.confidence_tier}]"
        assert any(line.startswith("D1: 1 claim(s) flagged; the revision loop")
                   for line in run.trace), run.trace

    def test_without_completeness_pass_4_is_handed_no_findings(self, harness):
        run = harness.drive(knock_out=knockout.WITHOUT_COMPLETENESS).run
        assert run.completeness == {}
        pass_4 = next(text for p, text in harness.model.calls if p == "Pass 4")
        assert "Completeness findings:\n{}" in pass_4

    def test_without_the_plan_pass_1_is_handed_none(self, harness):
        run = harness.drive(knock_out=knockout.WITHOUT_PLAN).run
        assert run.plan == {}
        pass_1 = next(text for p, text in harness.model.calls if p == "Pass 1")
        assert "Preliminary plan (loose context, may deviate freely):\n{}" in pass_1

    def test_without_assumptions_no_claim_is_flagged_for_one(self, harness):
        run = harness.drive(knock_out=knockout.WITHOUT_ASSUMPTIONS).run
        assert run.assumptions == {}
        assert all(not c.assumption_flags for c in run.claims)

    def test_without_the_synthesis_the_report_is_the_annotated_draft(self, harness, tmp_path):
        run = harness.drive(knock_out=knockout.WITHOUT_SYNTHESIS).run
        assert run.final_report.startswith("# Annotated draft")
        assert "without-synthesis arm" in run.final_report
        assert annotated_draft.shown_report(run) == run.final_report
        # Graded, it is the draft Pass 1 wrote, with nothing the harness added.
        assert study_grading.blind(run.final_report) == DRAFT

    def test_without_the_synthesis_report_md_is_the_draft(self, harness, tmp_path, mocker):
        run = harness.drive(knock_out=knockout.WITHOUT_SYNTHESIS).run
        written = {}
        report = output_writer._write_reports(run, written.__setitem__)
        assert report == run.final_report == written["report.md"]
        assert "without-synthesis arm" in written[annotated_draft.FILENAME]
        assert annotated_draft.LINK_LINE not in written["report.md"]

    def test_it_has_no_review_however_it_is_called(self, harness, mocker):
        review = mocker.patch.object(orchestrator, "_review_stage",
                                     side_effect=orchestrator._review_stage)
        harness.drive(knock_out=knockout.WITHOUT_CRITIQUE, subagent_review=True)
        assert review.call_args.kwargs["enabled"] is False

    @pytest.mark.parametrize("kwargs, said", [
        ({"knock_out": "without-everything"}, "no knock-out arm"),
        ({"knock_out": knockout.WITHOUT_PLAN, "scout": True}, "not a study's arm"),
        ({"branch": (uuid4(), {})}, "starts a new run of a study's arm"),
    ])
    def test_what_it_refuses_before_any_record(self, harness, kwargs, said):
        result = harness.drive(**kwargs)
        assert isinstance(result.error, ValueError) and said in str(result.error)
        assert result.run_id is None


class TestTheRecord:

    def test_the_arm_is_in_its_settings_and_a_full_run_s_have_no_such_key(self, harness):
        full = harness.drive()
        knocked = harness.drive(knock_out=knockout.WITHOUT_PLAN)
        full_settings = load_pipeline_run(full.run_id)["settings_history"][0]["settings"]
        knocked_settings = load_pipeline_run(knocked.run_id)["settings_history"][0]["settings"]
        assert "knock_out" not in full_settings
        assert knocked_settings["knock_out"] == knockout.settings(
            knockout.BY_ARM[knockout.WITHOUT_PLAN])

    def test_compare_refuses_to_set_it_beside_a_full_run(self, harness):
        full = harness.drive()
        knocked = harness.drive(knock_out=knockout.WITHOUT_PLAN)
        runs = [load_pipeline_run(full.run_id), load_pipeline_run(knocked.run_id)]
        with pytest.raises(ComparisonError, match="knock_out"):
            run_variance._configuration(runs, same_config=True)

    def test_every_resume_point_carries_the_arm(self, harness):
        knocked = harness.drive(knock_out=knockout.WITHOUT_CRITIQUE)
        assert load_pipeline_run(knocked.run_id)["resume"]["knock_out"] == \
            knockout.WITHOUT_CRITIQUE

    def test_a_resume_goes_on_without_the_same_pass(self, harness):
        harness.model.broken.add("Final synthesis")
        failed = harness.drive(knock_out=knockout.WITHOUT_ASSUMPTIONS)
        assert failed.error is not None
        harness.model.broken.clear()
        harness.model.calls.clear()
        # A plain resume, as /research --resume makes one, names no arm.
        resumed = harness.drive(resume=failed.run_id)
        assert resumed.error is None, resumed.error
        assert harness.model.passes == ["Final synthesis"]
        assert harness.model.calls[0][1].endswith(_block(knockout.WITHOUT_ASSUMPTIONS))
        assert resumed.run.knock_out == knockout.WITHOUT_ASSUMPTIONS

    def test_a_resume_cannot_change_the_arm(self, harness):
        harness.model.broken.add("Final synthesis")
        failed = harness.drive(knock_out=knockout.WITHOUT_ASSUMPTIONS)
        harness.model.broken.clear()
        result = harness.drive(resume=failed.run_id, knock_out=knockout.WITHOUT_PLAN)
        assert isinstance(result.error, ValueError)
        assert load_pipeline_run(failed.run_id)["status"] == "failed"

    def test_a_point_naming_an_arm_this_build_lacks_is_refused(self, harness):
        harness.model.broken.add("Final synthesis")
        failed = harness.drive(knock_out=knockout.WITHOUT_ASSUMPTIONS)
        point = load_pipeline_run(failed.run_id)["resume"]
        pipeline_storage.save_resume_point(failed.run_id, dict(point, knock_out="without-x"))
        result = harness.drive(resume=failed.run_id)
        assert isinstance(result.error, ResumeRefused)
        assert "without-x" in str(result.error)
        assert load_pipeline_run(failed.run_id)["status"] == "failed"

    def test_a_stand_in_s_attribute_names_no_arm(self, harness, mocker):
        # A point built from a MagicMock answers every attribute with a
        # truthy stand-in; only a string is an arm, as only True is a scout.
        harness.model.broken.add("Final synthesis")
        failed = harness.drive()
        harness.model.broken.clear()
        harness.model.calls.clear()
        prepare = resume.prepare

        def stand_in(run_id):
            point = prepare(run_id)
            point.knock_out = mocker.MagicMock()
            return point

        mocker.patch.object(resume, "prepare", side_effect=stand_in)
        resumed = harness.drive(resume=failed.run_id)
        assert resumed.error is None, resumed.error
        assert harness.model.passes == ["Final synthesis"]
        assert resumed.run.knock_out is None
        assert "[About this run:" not in harness.model.calls[0][1]


# ===========================================================================
# ---- The points a full run keeps, and a branch from one ----------------------
# ===========================================================================

class TestTheKeptPoints:

    def test_a_run_keeps_a_point_at_every_branch_stage_it_reaches(self, harness):
        full, kept = _full_with_points(harness)
        assert sorted(kept, key=resume.position) == list(knockout.BRANCH_STAGES)
        for stage, point in kept.items():
            assert point["stage"] == stage
            assert point["run_id"] == str(full.run_id)
            assert point["trace_length"] <= len(full.run.trace)

    def test_each_point_is_the_run_as_it_stood_at_its_boundary(self, harness):
        _full, kept = _full_with_points(harness)
        grounded = {s: {c["id"]: c["grounding_status"] for c in p["claims"]}
                    for s, p in kept.items()}
        assert grounded["D0"]["C1"] != "grounded"
        assert grounded["Pass 3a"]["C1"] == "grounded"

    def test_a_run_given_nothing_to_keep_with_keeps_nothing(self, harness):
        assert harness.drive().error is None  # and nothing to call

    def test_a_point_that_cannot_be_kept_does_not_fail_the_run(self, harness):
        def refuse(stage, point):
            raise OSError("disk full")
        assert harness.drive(keep_points=refuse).error is None


class TestABranch:

    @pytest.mark.parametrize("arm", [a for a in knockout.ARMS
                                     if a != knockout.WITHOUT_PLAN])
    def test_it_ends_as_a_fresh_run_of_the_arm_ends_running_only_what_follows(
            self, harness, arm):
        knock = knockout.BY_ARM[arm]
        fresh = harness.drive(knock_out=arm)
        harness.model.calls.clear()
        full, kept = _full_with_points(harness)
        stage, point = knock.branch_point(kept)

        branched = harness.drive(knock_out=arm, branch=(full.run_id, point))

        assert branched.error is None, branched.error
        assert branched.run_id not in (full.run_id, fresh.run_id)
        assert _outcome(branched.run) == _outcome(fresh.run)
        boundary = resume.position(stage)
        ran_again = [p for p in harness.model.passes
                     if resume.position(p, 1) <= boundary]
        assert ran_again == [], ran_again

    def test_its_record_starts_with_the_parent_s_trace_and_says_so(self, harness):
        full, kept = _full_with_points(harness)
        point = kept["Pass 3c"]
        branched = harness.drive(knock_out=knockout.WITHOUT_ASSUMPTIONS,
                                 branch=(full.run_id, point))
        record = load_pipeline_run(branched.run_id)
        parent = load_pipeline_run(full.run_id)
        assert record["trace"][:point["trace_length"]] == parent["trace"][:point["trace_length"]]
        line = next(line for line in record["trace"][point["trace_length"]:]
                    if line.startswith("Knock-out: "))
        assert line.startswith("Knock-out: this run is the study arm without-assumptions")
        assert str(full.run_id)[:8] in line and "after Pass 3c" in line
        # Cut at the boundary: nothing the parent logged after it is carried
        # over, so the branch's own synthesis is the only one in its trace.
        assert parent["trace"].count("Final synthesis complete.") == 1
        assert record["trace"].count("Final synthesis complete.") == 1
        between = record["trace"][point["trace_length"]:record["trace"].index(line)]
        assert not any(entry.startswith(("Pass 4", "Pass 5", "D1", "Final"))
                       for entry in between), between
        # The same cut for the pass threads: the parent's up to the point,
        # then only the branch's own, never a thread the parent opened later.
        cut = point["threads"]
        assert record["pass_threads"][:cut] == parent["pass_threads"][:cut]
        later = {e["thread_id"] for e in parent["pass_threads"][cut:]}
        assert later, "the parent opened no thread after Pass 3c"
        assert not later & {e["thread_id"] for e in record["pass_threads"]}
        attempt = record["settings_history"][0]
        assert attempt["kind"] == "branch"
        assert attempt["branched_from"] == str(full.run_id)
        assert attempt["after_stage"] == "Pass 3c"

    @pytest.mark.parametrize("arm", [a for a in knockout.ARMS
                                     if a != knockout.WITHOUT_PLAN])
    def test_it_holds_the_pages_its_parent_read_before_the_boundary(
            self, harness, arm):
        """A branch starts past the passes that read, as a resume does, so
        it reads their pages back from the threads it carries. Without them
        a revision round had nothing to check a quote against, and the
        run's own record named no source at all."""
        full, kept = _full_with_points(harness)
        read_in = "Pass 1" if arm == knockout.WITHOUT_GROUNDING else "Pass 3a"
        _reads(full, read_in, STRONG, f"Before it. {QUOTE} After it.")
        _stage, point = knockout.BY_ARM[arm].branch_point(kept)

        branched = harness.drive(knock_out=arm, branch=(full.run_id, point))

        assert branched.error is None, branched.error
        assert [d["url"] for d in branched.run.source_documents] == [STRONG]
        assert "Branch: rebuilt the source corpus from 1 stored tool " \
            "result(s)." in branched.run.trace
        if arm not in (knockout.WITHOUT_REVISION, knockout.WITHOUT_SYNTHESIS):
            checked = [s["quote_verified"] for c in branched.run.claims
                       if c.retry_count for s in c.grounding_sources]
            assert checked and set(checked) == {True}, checked

    def test_a_page_read_after_the_boundary_is_not_carried(self, harness):
        full, kept = _full_with_points(harness)
        _reads(full, "Pass 3a", STRONG, QUOTE)
        branched = harness.drive(knock_out=knockout.WITHOUT_GROUNDING,
                                 branch=(full.run_id, kept["D0"]))
        assert branched.run.source_documents == []

    def test_the_parent_is_read_and_never_written(self, harness):
        full, kept = _full_with_points(harness)
        before = load_pipeline_run(full.run_id)
        harness.drive(knock_out=knockout.WITHOUT_SYNTHESIS, branch=(full.run_id, kept["Merge"]))
        assert load_pipeline_run(full.run_id) == before

    def test_it_counts_only_what_it_spent(self, harness):
        full, kept = _full_with_points(harness)
        branched = harness.drive(knock_out=knockout.WITHOUT_SYNTHESIS,
                                 branch=(full.run_id, kept["Merge"]))
        assert harness.model.calls == []
        assert study.spent(load_pipeline_run(branched.run_id)["usage"])[0] == 0
        assert study.spent(load_pipeline_run(full.run_id)["usage"])[0] > 0

    def test_a_branch_that_fails_resumes_from_its_own_boundary(self, harness):
        full, kept = _full_with_points(harness)
        harness.model.broken.add("Final synthesis")
        failed = harness.drive(knock_out=knockout.WITHOUT_ASSUMPTIONS,
                               branch=(full.run_id, kept["Pass 3c"]))
        assert failed.error is not None
        harness.model.broken.clear()
        harness.model.calls.clear()
        resumed = harness.drive(resume=failed.run_id)
        assert resumed.error is None, resumed.error
        assert harness.model.passes == ["Final synthesis"]

    @pytest.mark.parametrize("change, said", [
        (lambda p: dict(p, trace_length=10 ** 6), "covers more of run"),
        (lambda p: dict(p, threads=None), "does not say how much"),
        (lambda p: {"claims": []}, "names no stage"),
    ])
    def test_a_point_it_cannot_use_is_refused_before_any_record(self, harness, change, said):
        full, kept = _full_with_points(harness)
        with pytest.raises(ResumeRefused, match=said):
            resume.branch(full.run_id, change(kept["Pass 3c"]))

    def test_a_parent_that_is_gone_is_refused(self, harness):
        with pytest.raises(ResumeRefused, match="no research run"):
            resume.branch(uuid4(), {"stage": "D0", "trace_length": 0, "threads": 0})


# ===========================================================================
# ---- What reads every run leaves a knock-out run out --------------------------
# ===========================================================================

def _stored(arm=None, status="complete"):
    settings = {"models": {"primary": {"provider": "acme", "model": "model-1",
                                       "effort": "high"},
                           "critic": {"provider": "acme", "model": "model-1"},
                           "ensemble": []}}
    if arm:
        settings["knock_out"] = knockout.settings(knockout.BY_ARM[arm])
    return {"status": status, "settings_history": [{"kind": "start", "settings": settings,
                                                    "adjustments": []}],
            "usage": {}, "trace": [], "resume": {}}


class TestTheModelTable:

    def test_a_knock_out_run_is_in_no_row_and_is_counted(self):
        text = model_table.table([_stored(), _stored(knockout.WITHOUT_PLAN)])
        assert "1 run made by a study with one pass removed or one change added" in text
        assert "1 run" in text.split("Left out:")[0]


class TestTheSweep:

    def test_every_completed_run_means_every_full_one(self, monkeypatch):
        ids = [uuid4(), uuid4()]
        runs = {str(ids[0]): {"id": ids[0], "settings_history": []},
                str(ids[1]): {"id": ids[1], "settings_history": _stored(
                    knockout.WITHOUT_PLAN)["settings_history"]}}
        monkeypatch.setattr(pipeline_storage, "completed_run_ids", lambda: ids)
        monkeypatch.setattr(constant_sweep, "stored_run", lambda run_id: runs[run_id])
        selected, left = constant_sweep._select(None)
        assert [run["id"] for run in selected] == [ids[0]] and left == 1

    def test_only_knock_out_runs_stored_says_so(self, monkeypatch):
        ids = [uuid4()]
        monkeypatch.setattr(pipeline_storage, "completed_run_ids", lambda: ids)
        monkeypatch.setattr(constant_sweep, "stored_run", lambda run_id: {
            "id": ids[0], "settings_history": _stored(knockout.WITHOUT_PLAN)["settings_history"]})
        with pytest.raises(ComparisonError, match="name one to sweep it"):
            constant_sweep.sweep()


# ===========================================================================
# ---- The annotated draft, taken back to the draft -----------------------------
# ===========================================================================

class TestUnannotated:

    def test_text_that_is_not_a_draft_comes_back_as_it_was(self):
        assert annotated_draft.unannotated("# Report\n\n---\n\nBody") == "# Report\n\n---\n\nBody"

    def test_a_candidate_s_heading_loses_the_models_it_names(self):
        text = ("# Annotated draft\n\nIntro.\n\n---\n\n## Candidate 1 (acme model-1)\n\n"
                "X. `C1 HIGH`\n\n---\n\n## The claims, in the order they were made\n\n- C1")
        assert annotated_draft.unannotated(text) == "## Candidate 1\n\nX."

    def test_an_untiered_code_span_in_the_draft_stays(self):
        text = "# Annotated draft\n\nIntro.\n\n---\n\nRun `pytest` now. `C1 LOW`"
        assert annotated_draft.unannotated(text) == "Run `pytest` now."


# ===========================================================================
# ---- The study's knock-out cells ----------------------------------------------
# ===========================================================================

def _usage(tokens_in=9000, tokens_out=1000):
    return {"calls": 1, "seconds": 1.0, "passes": [], "models": [{
        "provider": "acme", "model": "model-1", "calls": 1,
        "totals": {"input_tokens": tokens_in, "output_tokens": tokens_out},
        "reported": {"input_tokens": 1, "output_tokens": 1}}]}


def _attempt(model="model-1"):
    primary = {"provider": "acme", "model": model, "effort": "high"}
    return {"kind": "start", "adjustments": [], "settings": {"models": {
        "primary": primary, "critic": dict(primary), "ensemble": []}}}


class Store:
    """`load_pipeline_run` over a dict, as the run store answers."""

    def __init__(self):
        self.runs = {}

    def add(self, run_id=None, *, status="complete", report="The report.", model="model-1"):
        run_id = UUID(str(run_id)) if run_id else uuid4()
        self.runs[run_id] = {"id": run_id, "status": status, "final_report": report,
                             "usage": _usage(), "settings_history": [_attempt(model)]}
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


def _pipeline(calls, store, *, refuse=False, keep=()):
    """The orchestrator's stand-in: records its arguments, keeps the points
    named in `keep` as the real one would, and stores the run it finishes."""
    def stream(**kwargs):
        calls.append(kwargs)
        if refuse and (kwargs.get("resume") or kwargs.get("branch")):
            raise ResumeRefused("it cannot go on")
        run_id = kwargs.get("resume") or uuid4()
        store.add(run_id, status="running", report="")
        yield PipelineEvent(kind="run_started", text=str(run_id))
        for stage in keep:
            if kwargs.get("keep_points"):
                kwargs["keep_points"](stage, {"stage": stage, "run_id": str(run_id),
                                              "trace_length": 0, "threads": 0})
        report = f"The report of {kwargs.get('knock_out') or 'the pipeline'}."
        store.add(run_id, report=report)
        yield PipelineEvent(kind="run_complete",
                            run=SimpleNamespace(run_id=UUID(str(run_id)), final_report=report))
    return stream


def _study(tmp_path, arms):
    path = tmp_path / "cases.yaml"
    path.write_text(f"arms: {arms}\ncases:\n  - id: a\n    question: Why?\n",
                    encoding="utf-8")
    return study.load(path)


def _run(st, store, calls, **kwargs):
    pipeline = kwargs.pop("pipeline", None) or _pipeline(calls, store)
    return list(study_run.run(st, provider_name="acme", model="shell-model", effort="low",
                              pipeline=pipeline, write_artifacts=lambda run: None, **kwargs))


def _lines(events):
    return [e.text for e in events if e.kind == "trace_line"]


class TestTheCaseFile:

    def test_the_knock_out_arms_are_off_unless_named(self, tmp_path):
        assert not set(knockout.ARMS) & set(study.DEFAULT_ARMS)
        st = _study(tmp_path, "[without-revision, pipeline]")
        assert st.arms == (study.PIPELINE, knockout.WITHOUT_REVISION)

    def test_they_need_the_pipeline(self, tmp_path):
        path = tmp_path / "cases.yaml"
        path.write_text("arms: [without-plan]\ncases:\n  - id: a\n    question: Why?\n",
                        encoding="utf-8")
        with pytest.raises(study.StudyError, match="a knock-out or trial arm to the run it branches from"):
            study.load(path)


class TestThePoints:

    def test_a_point_is_kept_and_read_back_for_its_run(self, tmp_path):
        st = _study(tmp_path, "[pipeline]")
        study.keep_point(st, "a", "D0", {"stage": "D0", "run_id": "r1"})
        study.keep_point(st, "a", "Pass 3a", {"stage": "Pass 3a", "run_id": "r1"})
        assert set(study.kept_points(st, "a", "r1")) == {"D0", "Pass 3a"}
        assert study.kept_points(st, "a", "r2") == {}

    def test_a_point_from_another_run_replaces_them(self, tmp_path):
        st = _study(tmp_path, "[pipeline]")
        study.keep_point(st, "a", "D0", {"stage": "D0", "run_id": "r1"})
        study.keep_point(st, "a", "Merge", {"stage": "Merge", "run_id": "r2"})
        assert set(study.kept_points(st, "a", "r2")) == {"Merge"}
        assert study.kept_points(st, "a", "r1") == {}

    def test_an_unreadable_file_is_no_points(self, tmp_path):
        st = _study(tmp_path, "[pipeline]")
        path = study.points_path(st, "a")
        path.parent.mkdir(parents=True)
        path.write_text("{not json", encoding="utf-8")
        assert study.kept_points(st, "a", "r1") == {}

    def test_the_pipeline_cell_keeps_its_points(self, tmp_path, store):
        st = _study(tmp_path, "[pipeline]")
        calls = []
        _run(st, store, calls, pipeline=_pipeline(calls, store, keep=("D0", "Pass 5")))
        run_id = study.cell(study.load_state(st), "a", study.PIPELINE)["run_id"]
        assert set(study.kept_points(st, "a", run_id)) == {"D0", "Pass 5"}


class TestAKnockOutCell:

    def test_it_branches_from_the_newest_point_before_its_pass(self, tmp_path, store):
        st = _study(tmp_path, "[pipeline, without-assumptions]")
        calls = []
        events = _run(st, store, calls, pipeline=_pipeline(
            calls, store, keep=knockout.BRANCH_STAGES))
        parent = calls[0]
        knocked = calls[1]
        cell = study.cell(study.load_state(st), "a", knockout.WITHOUT_ASSUMPTIONS)
        pipeline_id = study.cell(study.load_state(st), "a", study.PIPELINE)["run_id"]
        assert parent.get("knock_out") is None and parent["keep_points"] is not None
        assert knocked["knock_out"] == knockout.WITHOUT_ASSUMPTIONS
        assert knocked["branch"][0] == pipeline_id
        assert knocked["branch"][1]["stage"] == "Pass 3c"
        assert knocked["resume"] is None and knocked["unattended"] is True
        assert cell["status"] == "complete" and cell["branched_from"] == pipeline_id
        assert cell["after_stage"] == "Pass 3c"
        assert any("branches from pipeline run" in line and "after Pass 3c" in line
                   for line in _lines(events))

    def test_it_runs_on_the_pipeline_run_s_setup_not_the_shell_s(self, tmp_path, store):
        st = _study(tmp_path, "[pipeline, without-plan]")
        calls = []
        _run(st, store, calls)
        assert calls[1]["model"] == "model-1" and calls[1]["effort"] == "high"
        assert calls[0]["model"] == "shell-model"

    def test_with_no_point_kept_it_is_a_fresh_run_and_says_why(self, tmp_path, store):
        st = _study(tmp_path, "[pipeline, without-critique]")
        calls = []
        events = _run(st, store, calls)
        assert calls[1]["branch"] is None
        cell = study.cell(study.load_state(st), "a", knockout.WITHOUT_CRITIQUE)
        assert cell["branched_from"] is None
        assert any("is a fresh run: pipeline run" in line and "kept no save point" in line
                   for line in _lines(events))

    def test_the_plan_s_arm_is_always_fresh(self, tmp_path, store):
        st = _study(tmp_path, "[pipeline, without-plan]")
        calls = []
        events = _run(st, store, calls, pipeline=_pipeline(
            calls, store, keep=knockout.BRANCH_STAGES))
        assert calls[1]["branch"] is None
        assert any("the plan is the first pass" in line for line in _lines(events))

    def test_it_waits_for_its_pipeline_run(self, tmp_path, store):
        st = _study(tmp_path, "[pipeline, without-plan]")
        state = study.load_state(st)
        state["cells"]["a/pipeline"] = {"status": "started", "run_id": store.add(
            status="failed"), "question_sha256": study.question_digest("Why?")}
        calls = []
        generator = study_run._arm_cell(
            st, state, st.cases[0], knockout.WITHOUT_PLAN,
            pipeline=_pipeline(calls, store), write_artifacts=lambda run: None,
            ensemble_mode=None, ensemble_n=None, activity=None)
        events = []
        try:
            while True:
                events.append(next(generator))
        except StopIteration as stop:
            ran = stop.value
        assert ran is False and calls == []
        assert any("skipped: its pipeline run has not finished" in line
                   for line in _lines(events))

    def test_a_stopped_cell_is_resumed_as_its_arm(self, tmp_path, store):
        st = _study(tmp_path, "[pipeline, without-plan]")
        pipeline_id = store.add()
        stopped = store.add(status="failed")
        digest = study.question_digest("Why?")
        state = study.load_state(st)
        state["cells"]["a/pipeline"] = {"status": "complete", "run_id": pipeline_id,
                                        "question_sha256": digest}
        state["cells"]["a/without-plan"] = {"status": "started", "run_id": stopped,
                                            "question_sha256": digest,
                                            "branched_from": None}
        study.save_state(st, state)
        calls = []
        _run(st, store, calls)
        assert calls == [calls[0]]
        assert str(calls[0]["resume"]) == stopped
        assert calls[0]["knock_out"] == knockout.WITHOUT_PLAN

    def test_a_refused_branch_starts_a_fresh_run(self, tmp_path, store):
        st = _study(tmp_path, "[pipeline, without-assumptions]")
        calls = []
        events = _run(st, store, calls, pipeline=_pipeline(
            calls, store, keep=knockout.BRANCH_STAGES, refuse=True))
        assert calls[1]["branch"] is not None and calls[2]["branch"] is None
        assert any("cannot be branched from" in line for line in _lines(events))
        cell = study.cell(study.load_state(st), "a", knockout.WITHOUT_ASSUMPTIONS)
        assert cell["status"] == "complete" and cell["branched_from"] is None

    def test_a_run_finished_unrecorded_is_not_run_again(self, tmp_path, store):
        st = _study(tmp_path, "[pipeline, without-plan]")
        digest = study.question_digest("Why?")
        state = study.load_state(st)
        state["cells"]["a/pipeline"] = {"status": "complete", "run_id": store.add(),
                                        "question_sha256": digest}
        state["cells"]["a/without-plan"] = {"status": "started", "run_id": store.add(),
                                            "question_sha256": digest}
        study.save_state(st, state)
        calls = []
        _run(st, store, calls)
        assert calls == []
        assert study.is_complete(study.load_state(st), "a", knockout.WITHOUT_PLAN)

    def test_it_is_skipped_when_its_pipeline_run_cannot_be_matched(self, tmp_path, store):
        st = _study(tmp_path, "[pipeline, without-plan]")
        pipeline_id = store.add()
        store.runs[UUID(pipeline_id)]["settings_history"] = [_attempt("a"), _attempt("b")]
        state = study.load_state(st)
        state["cells"]["a/pipeline"] = {"status": "complete", "run_id": pipeline_id,
                                        "question_sha256": study.question_digest("Why?")}
        study.save_state(st, state)
        calls = []
        events = _run(st, store, calls)
        assert calls == []
        assert any("skipped" in line and "single main model" in line
                   for line in _lines(events))

    def test_the_call_binds_to_the_real_signature(self, tmp_path, store):
        st = _study(tmp_path, "[pipeline, without-assumptions]")
        calls = []
        _run(st, store, calls, pipeline=_pipeline(calls, store, keep=knockout.BRANCH_STAGES))
        signature = inspect.signature(orchestrator.stream_deep_research_pipeline)
        for kwargs in calls:
            signature.bind(**kwargs)


class TestGradingAndResults:

    def _ran(self, tmp_path, store):
        st = _study(tmp_path, "[pipeline, without-assumptions]")
        calls = []
        _run(st, store, calls, pipeline=_pipeline(calls, store, keep=knockout.BRANCH_STAGES))
        return st

    def test_its_answer_is_its_run_s_report(self, tmp_path, store):
        st = self._ran(tmp_path, store)
        found = study.cell(study.load_state(st), "a", knockout.WITHOUT_ASSUMPTIONS)
        assert study_grading.answer_of(found, knockout.WITHOUT_ASSUMPTIONS) == \
            "The report of without-assumptions."

    def test_the_packet_blinds_the_told_line(self):
        knock = knockout.BY_ARM[knockout.WITHOUT_ASSUMPTIONS]
        assert study_grading.blind(f"The answer.\n\n{knock.note}") == "The answer."

    def test_the_results_say_how_many_cells_branched(self, tmp_path, store):
        st = self._ran(tmp_path, store)
        text = study_grading.results(st)
        assert "branched from the case's pipeline run: 1 of 1" in text
        assert "share of the matched budget" not in text.split("without-assumptions")[1]

    def test_status_says_branched_or_fresh(self, tmp_path, store):
        st = self._ran(tmp_path, store)
        text = study.status(st)
        assert "without-assumptions complete (run" in text and "branched from" in text
