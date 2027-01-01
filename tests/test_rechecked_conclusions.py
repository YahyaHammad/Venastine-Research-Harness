"""
test_rechecked_conclusions.py

ROADMAP_v3 §111 (DG3, DG11-DG14): `recheck_conclusions`, which sends a
conclusion through Passes 6a and 6b once more when a claim it names as a
premise came out of the revision loop LOW or UNVERIFIED.

WHICH CLAIMS is a pure function, `claim_graph.to_recheck`, held on claims
built by hand. WHAT A RUN DOES is driven through the real pipeline, with
test_trial_arms.py's harness: every pass on the real loop with the real
prompts, and only the model scripted.

The scripted run: C1 is grounded, C2 is a factual claim no source supports,
and C3 is a synthesis claim resting on both. The loop fails C2 for both of its
rounds, so with the setting on C3 goes back once, told about C2 and not C1.
"""

import json
from types import SimpleNamespace
from uuid import UUID

import pytest

import config
import prompts.system_prompts as system_prompts
from core import doctor
from core.approval import RunAuthorization
from core.reasoning import (
    annotated_draft,
    claim_graph,
    knockout,
    output_writer,
    resume,
    study,
    study_grading,
    study_run,
    trial_arms,
)
from core.reasoning.base import Claim, PipelineRun
from core.reasoning.pipeline_storage import load_pipeline_run
from tests import test_trial_arms as arms
from tests.test_knockout_arms import (
    PASS_ORDER,
    _answer,
    _full_with_points,
    _lines,
    _outcome,
    _pipeline,
    _run,
    _study,
    store,  # noqa: F401 -- the fixture
)
from tests.test_trial_arms import (
    _cells,
    _ran,
    _usage,
    harness,  # noqa: F401 -- the fixture
)

SETTING = "recheck_conclusions"
ARM = trial_arms.WITH_RECHECK
WORDS = system_prompts.SETTING_PROMPTS[SETTING]["Pass 6a"]

#: The passes of a run whose loop goes both its rounds, and of one that then
#: sends a conclusion back.
LOOPED = PASS_ORDER[:-1] + ["Pass 6a", "Pass 6b", PASS_ORDER[-1]]
RECHECKED = LOOPED[:-1] + ["Pass 6a", "Pass 6b", LOOPED[-1]]


def _claim(claim_id, tier, rests_on=(), kind="factual", **more):
    return Claim(id=claim_id, text=f"{claim_id} says so.", type=kind,
                 depends_on=list(rests_on), confidence_tier=tier, **more)


# ===========================================================================
# ---- Which claims go back ----------------------------------------------------
# ===========================================================================

class TestWhichGoBack:

    @pytest.mark.parametrize("kind", ["synthesis", "speculative"])
    @pytest.mark.parametrize("tier", ["LOW", "UNVERIFIED"])
    def test_a_conclusion_on_a_weak_premise(self, kind, tier):
        claims = [_claim("a", "HIGH"), _claim("b", tier),
                  _claim("c", "MEDIUM", ["a", "b"], kind)]
        assert claim_graph.to_recheck(claims) == {"c": ["b"]}

    @pytest.mark.parametrize("premise", ["MEDIUM", "HIGH", None])
    def test_not_one_whose_premise_held_or_was_never_tiered(self, premise):
        """A MEDIUM premise is below a HIGH conclusion's tier, so the views
        call it weaker; it is not weak."""
        claims = [_claim("a", premise), _claim("c", "HIGH", ["a"], "synthesis")]
        assert claim_graph.to_recheck(claims) == {}

    def test_not_a_factual_claim(self):
        """It has sources of its own, and half the premises recorded for one
        were none."""
        assert claim_graph.to_recheck(
            [_claim("a", "LOW"), _claim("b", "HIGH", ["a"])]) == {}

    @pytest.mark.parametrize("tier", ["LOW", "UNVERIFIED", None])
    def test_not_a_conclusion_the_loop_has_already_had(self, tier):
        assert claim_graph.to_recheck(
            [_claim("a", "LOW"), _claim("c", tier, ["a"], "synthesis")]) == {}

    def test_a_weak_conclusion_is_a_weak_premise(self):
        claims = [_claim("b", "LOW", kind="speculative"),
                  _claim("c", "MEDIUM", ["b"], "synthesis")]
        assert claim_graph.to_recheck(claims) == {"c": ["b"]}

    def test_only_the_premises_it_names_itself(self):
        """DG13: the floor a view shows follows the chain and this does not."""
        claims = [_claim("a", "LOW"), _claim("b", "MEDIUM", ["a"], "synthesis"),
                  _claim("c", "MEDIUM", ["b"], "synthesis")]
        assert claim_graph.derive(claims)["c"].floor.tier == "LOW"
        assert claim_graph.to_recheck(claims) == {"b": ["a"]}

    def test_no_link_inside_a_cycle_and_every_link_out_of_one(self):
        claims = [_claim("a", "LOW"), _claim("b", "LOW", ["c"], "synthesis"),
                  _claim("c", "MEDIUM", ["b"], "synthesis")]
        assert claim_graph.to_recheck(claims) == {}
        claims[2].depends_on.append("a")
        assert claim_graph.to_recheck(claims) == {"c": ["a"]}

    def test_a_stored_run_s_claims_and_what_is_not_a_claim_list(self):
        stored = [dict(vars(c)) for c in (
            _claim("a", "LOW"), _claim("c", "MEDIUM", ["a", "gone"], "synthesis"))]
        assert claim_graph.to_recheck(stored) == {"c": ["a"]}
        assert claim_graph.to_recheck([{"id": ["c"]}, {}]) == {}
        assert claim_graph.to_recheck(None) == {}

    def test_the_trace_names_three_and_counts_the_rest(self):
        line = claim_graph.recheck_line({f"c{n}": ["a", "b"] for n in range(5)})
        assert line.startswith("Recheck: 5 conclusion(s)")
        assert "(c0 on a, b; c1 on a, b; c2 on a, b; and 2 more)" in line
        assert "none is revised again" in claim_graph.recheck_line({})


# ===========================================================================
# ---- The setting ---------------------------------------------------------------
# ===========================================================================

@pytest.fixture
def on(monkeypatch):
    monkeypatch.setattr(config, "RECHECK_CONCLUSIONS", True)


@pytest.fixture
def script(monkeypatch):
    """The model's answers: C3 rests on C1 and C2, `weak` claims are never
    grounded, `severity` is what the critic gives a claim, in turn. `text`
    is what Pass 6a makes of one."""
    told = SimpleNamespace(weak={"C2"}, severity={}, rests_on={"C3": ["C1", "C2"]},
                           extra=[])

    def answer(pass_id, pass_input):
        reply = _answer(pass_id, pass_input)
        if pass_id == "Pass 2":
            return json.dumps([dict(entry, depends_on=told.rests_on.get(entry["id"], []))
                               for entry in json.loads(reply) + told.extra])
        if pass_id == "Pass 6b":
            payload = json.loads(reply)
            for entry in payload["grounding"]:
                if entry["claim_id"] in told.weak:
                    entry.update(status="ungrounded", sources=[])
            for entry in payload["critic"]:
                given = told.severity.get(entry["claim_id"])
                if given:
                    entry["severity"] = given.pop(0)
            return json.dumps(payload)
        return reply
    monkeypatch.setattr(arms, "_answer", answer)
    return told


def _settings(result, attempt=0):
    return load_pipeline_run(result.run_id)["settings_history"][attempt]["settings"]


def _sent(text):
    """{claim id: its entry} of a Pass 6a input."""
    return {entry["claim"]["id"]: entry for entry in json.loads(text)}


def _passes(calls):
    return [pass_id for pass_id, _text, _prompt in calls]


def _line(run):
    return [line for line in run.trace if line.startswith("Recheck:")]


class TestTheSetting:

    def test_it_ships_off_and_config_offers_it(self):
        import config_edit
        assert config.RECHECK_CONCLUSIONS is False
        assert config_edit.propose(SETTING, True).lines
        with pytest.raises(ValueError, match=SETTING):
            config_edit.propose(SETTING, "yes please")

    @pytest.mark.parametrize("value, said", [(True, "on"), (False, "off")])
    def test_the_doctor_says_which(self, monkeypatch, value, said):
        monkeypatch.setattr(config, "RECHECK_CONCLUSIONS", value)
        assert f"{SETTING}: {said}  |" in "\n".join(
            doctor._section_research_services(False))

    def test_the_words_name_what_an_entry_carries(self, harness, on, script):  # noqa: F811
        _ran(harness)
        (feedback,) = _sent(harness.model.inputs("Pass 6a")[-1])["C3"]["premise_feedback"]
        assert set(feedback) == {"claim_id", "text", "tier", "limited_by"}
        assert "`premise_feedback`" in WORDS
        assert "`LOW` or `UNVERIFIED`" in WORDS

    def test_off_sends_nothing_back_and_records_nothing(self, harness, script):  # noqa: F811
        result, calls = _ran(harness)
        assert _passes(calls) == LOOPED
        assert not any(WORDS in prompt or "premise_feedback" in text
                       for _p, text, prompt in calls)
        assert result.run.rechecked is None and _line(result.run) == []
        assert SETTING not in _settings(result)


# ===========================================================================
# ---- What a run does with it on ---------------------------------------------------
# ===========================================================================

class TestOn:

    def test_the_conclusion_goes_back_once_told_which_premise(
            self, harness, on, script):  # noqa: F811
        result, calls = _ran(harness)
        assert _passes(calls) == RECHECKED
        _pass, text, prompt = calls[RECHECKED.index("Final synthesis") - 2]
        sent = _sent(text)
        assert list(sent) == ["C3"]
        assert sent["C3"]["premise_feedback"] == [{
            "claim_id": "C2", "text": "C2, revised.", "tier": "UNVERIFIED",
            "limited_by": "the lack of any source that supports it"}]
        assert WORDS in prompt
        (line,) = _line(result.run)
        assert "1 conclusion(s)" in line and "C3 on C2" in line
        assert result.run.rechecked == {"C3": ["C2"]}

    def test_up_to_that_round_the_run_is_what_it_was(
            self, harness, script, monkeypatch):  # noqa: F811
        """Every call before the round, prompt and input, byte for byte: the
        words are not in the loop's own Pass 6a."""
        _off, plain = _ran(harness)
        monkeypatch.setattr(config, "RECHECK_CONCLUSIONS", True)
        _on, calls = _ran(harness)
        before = len(LOOPED) - 1
        assert calls[:before] == plain[:before]

    def test_its_words_end_that_pass_s_own_prompt_and_no_other_s(
            self, harness, on, script):  # noqa: F811
        _result, calls = _ran(harness)
        own = system_prompts.passes_prompts["Pass 6a"]
        assert calls[-3][2].startswith(f"{own}\n\n{WORDS}")
        assert [n for n, call in enumerate(calls) if WORDS in call[2]] == [len(calls) - 3]

    def test_a_premise_the_loop_repaired_sends_nothing_back(
            self, harness, on, script):  # noqa: F811
        """DG12, and what picking at gate D1 would have got wrong: C2 was
        UNVERIFIED there."""
        script.weak.clear()
        result, calls = _ran(harness)
        assert _passes(calls) == PASS_ORDER
        assert result.run.rechecked == {}
        assert _line(result.run) == [claim_graph.recheck_line({})]
        assert SETTING in _settings(result)

    def test_its_tier_is_not_lowered_for_the_premise(self, harness, on, script):  # noqa: F811
        """DG11: the round scores it as any revised claim is scored."""
        claim = _ran(harness)[0].run.claim_by_id("C3")
        assert (claim.confidence_tier, claim.retry_count) == ("MEDIUM", 1)
        assert claim.final_text == "C3, revised." and not claim.loop_exhausted

    def test_one_the_critic_then_fails_stays_in_the_loop_to_its_cap(
            self, harness, on, script):  # noqa: F811
        script.severity["C3"] = [0.9, 0.9]
        result, calls = _ran(harness)
        assert _passes(calls) == RECHECKED[:-1] + ["Pass 6a", "Pass 6b", "Final synthesis"]
        claim = result.run.claim_by_id("C3")
        assert claim.loop_exhausted and claim.retry_count == config.MAX_PIPELINE_RETRIES
        # Its second round is still told which premise.
        again = _sent(harness.model.inputs("Pass 6a")[-1])["C3"]
        assert [p["claim_id"] for p in again["premise_feedback"]] == ["C2"]

    def test_the_run_looks_once(self, harness, on, script):  # noqa: F811
        """C4 rests on C3 alone, which the round lowers. It is not sent back
        in turn: the round is one, whatever it does to its claims."""
        script.extra.append({"id": "C4", "text": "So W.", "type": "speculative",
                             "entities": [], "source_span": "So W."})
        script.rests_on["C4"] = ["C3"]
        script.severity["C3"] = [0.9, 0.9]
        result, _calls = _ran(harness)
        assert claim_graph.to_recheck(result.run.claims) == {"C4": ["C3"]}
        assert result.run.rechecked == {"C3": ["C2"]}
        assert result.run.claim_by_id("C4").revision_text is None
        assert len(_line(result.run)) == 1

    def test_a_run_without_the_loop_has_no_round_to_add(
            self, harness, on, script):  # noqa: F811
        result, calls = _ran(harness, knock_out=knockout.WITHOUT_REVISION)
        assert not {"Pass 6a", "Pass 6b"} & set(_passes(calls))
        assert result.run.rechecked is None and SETTING not in _settings(result)

    def test_a_bundle_used_again_with_it_off_carries_nothing_over(
            self, harness, on, script, monkeypatch):  # noqa: F811
        bundle = RunAuthorization()
        _ran(harness, authorization=bundle)
        assert bundle.pass_additions == {"Pass 6a": WORDS}
        monkeypatch.setattr(config, "RECHECK_CONCLUSIONS", False)
        _ran(harness, authorization=bundle)
        assert bundle.pass_additions == {}


# ===========================================================================
# ---- A run that stopped -------------------------------------------------------------
# ===========================================================================

class TestAResume:

    @pytest.fixture
    def stop_in(self, harness, monkeypatch):  # noqa: F811
        """Fail the run at the `nth` call of `pass_id`, then let it go on."""
        def stop(pass_id, nth, **kwargs):
            def down(*args, **more):
                if harness.model.passes.count(pass_id) == nth - 1 and \
                        args[4].startswith(f"[[{pass_id}]]"):
                    raise RuntimeError("the provider is down")
                return harness.model(*args, **more)
            harness.model.calls.clear()
            with monkeypatch.context() as patched:
                patched.setattr("core.loop.call_model_stream", down)
                failed = harness.drive(**kwargs)
            assert failed.error is not None
            return failed.run_id
        return stop

    @pytest.mark.parametrize("still_on", [True, False])
    @pytest.mark.parametrize("pass_id", ["Pass 6a", "Pass 6b"])
    def test_the_round_is_finished_as_it_began_whatever_the_setting_says_now(
            self, harness, on, script, stop_in, monkeypatch, pass_id, still_on):  # noqa: F811
        whole, all_calls = _ran(harness)
        failed = stop_in(pass_id, 3)
        monkeypatch.setattr(config, "RECHECK_CONCLUSIONS", still_on)
        resumed, calls = _ran(harness, resume=failed)
        left = all_calls[RECHECKED.index("Final synthesis") - 2:]
        assert calls == (left if pass_id == "Pass 6a" else left[1:])
        assert _outcome(resumed.run) == _outcome(whole.run)
        assert len(_line(resumed.run)) == 1
        assert SETTING in _settings(resumed, 1)

    def test_one_that_stopped_after_the_round_does_not_look_again(
            self, harness, on, script, stop_in):  # noqa: F811
        failed = stop_in("Final synthesis", 1)
        resumed, calls = _ran(harness, resume=failed)
        assert _passes(calls) == ["Final synthesis"]
        assert resumed.run.rechecked == {"C3": ["C2"]}
        assert len(_line(resumed.run)) == 1
        assert SETTING not in _settings(resumed, 1)

    def test_one_that_stopped_in_the_loop_looks_when_the_loop_is_over(
            self, harness, script, stop_in, monkeypatch):  # noqa: F811
        """Started with it off, resumed with it on: the loop's last round and
        then the round it adds."""
        failed = stop_in("Pass 6a", 2)
        monkeypatch.setattr(config, "RECHECK_CONCLUSIONS", True)
        _resumed, calls = _ran(harness, resume=failed)
        assert _passes(calls) == ["Pass 6a", "Pass 6b"] * 2 + ["Final synthesis"]
        assert [WORDS in prompt for _p, _t, prompt in calls] == [
            False, False, True, False, False]

    @pytest.mark.parametrize("held", [None, [], "C3", 1])
    def test_a_point_without_the_record_never_looked(self, harness, script, held):  # noqa: F811
        full, kept = _full_with_points(harness)
        point = dict(kept["Pass 6b"], rechecked=held)
        assert resume.branch(full.run_id, point).run.rechecked is None
        point.pop("rechecked")
        assert resume.branch(full.run_id, point).run.rechecked is None


# ===========================================================================
# ---- The study's arm ------------------------------------------------------------------
# ===========================================================================

class TestTheArm:

    def test_it_branches_where_the_loop_ended_and_runs_only_the_round(
            self, harness, script, monkeypatch):  # noqa: F811
        full, kept = _full_with_points(harness)
        stage, point = trial_arms.BY_ARM[ARM].branch_point(kept)
        assert stage == "Pass 6b" and point["round"] == config.MAX_PIPELINE_RETRIES
        branched, calls = _ran(harness, trial=ARM, branch=(full.run_id, point))
        assert _passes(calls) == ["Pass 6a", "Pass 6b", "Final synthesis"]

        # And what it sends and ends with is what the setting does.
        monkeypatch.setattr(config, "RECHECK_CONCLUSIONS", True)
        run_on, all_calls = _ran(harness)
        assert calls == all_calls[-3:]
        assert _outcome(branched.run) == _outcome(run_on.run)

    def test_a_fresh_run_of_it_is_the_setting_s_run(
            self, harness, script, monkeypatch):  # noqa: F811
        tried, calls = _ran(harness, trial=ARM)
        assert _passes(calls) == RECHECKED
        monkeypatch.setattr(config, "RECHECK_CONCLUSIONS", True)
        assert _ran(harness)[1] == calls
        # With both, the words are given once and the run is the arm's.
        both, again = _ran(harness, trial=ARM)
        assert again == calls and SETTING not in _settings(both)
        assert _settings(both)["trial"] == _settings(tried)["trial"]

    def test_the_other_arms_start_where_they_did(self):
        """The point kept at the loop's end is for this arm: an arm that
        changes a later pass has Merge's, and one of an earlier pass its own."""
        kept = {stage: {"stage": stage, "round": 2 * (stage == "Pass 6b")}
                for stage in knockout.BRANCH_STAGES}
        starts = {arm.arm: (arm.branch_point(kept) or (None,))[0]
                  for arm in (*knockout.KNOCK_OUTS, *trial_arms.TRIALS)}
        assert [arm for arm, stage in starts.items() if stage == "Pass 6b"] == [ARM]
        assert starts[knockout.WITHOUT_REVISION] == "Pass 5"

    def test_a_run_from_before_there_was_a_point_starts_before_the_loop(self):
        kept = {stage: {"stage": stage} for stage in knockout.BRANCH_STAGES
                if stage != "Pass 6b"}
        assert trial_arms.BY_ARM[ARM].branch_point(kept)[0] == "Pass 5"


class TestTheStudy:

    def _ready(self, tmp_path, store, claims):  # noqa: F811
        st = _study(tmp_path, f"[pipeline, {ARM}]")
        ids = _cells(st, store, pipeline={})
        record = store.runs[UUID(ids["pipeline"])]
        record["claims"] = [vars(c) for c in claims]
        return st, record

    WEAK = [_claim("a", "LOW"), _claim("c", "MEDIUM", ["a"], "synthesis")]
    SOUND = [_claim("a", "HIGH"), _claim("c", "MEDIUM", ["a"], "synthesis")]

    def test_a_case_with_nothing_to_send_back_is_graded_without_it(
            self, tmp_path, store):  # noqa: F811
        st, _record = self._ready(tmp_path, store, self.SOUND)
        calls = []
        events = _run(st, store, calls)
        assert calls == []
        assert study.cell(study.load_state(st), "a", ARM)["status"] == study.NOT_APPLICABLE
        assert any("names as a premise a claim that run left LOW" in line
                   for line in _lines(events)), _lines(events)

    def test_a_case_with_one_runs(self, tmp_path, store):  # noqa: F811
        st, _record = self._ready(tmp_path, store, self.WEAK)
        calls = []
        _run(st, store, calls)
        assert [c["trial"] for c in calls] == [ARM]

    @pytest.mark.parametrize("started_after, given", [
        (None, True), ("D1", True), ("Pass 6b", True), ("Pass 6c", False),
        ("Merge", False)])
    def test_a_pipeline_run_that_was_given_it_is_seen(
            self, tmp_path, store, started_after, given):  # noqa: F811
        """A resume that started before the loop was over may have added the
        round; one that started after it cannot have."""
        _st, record = self._ready(tmp_path, store, self.WEAK)
        attempts = [arms._attempt() for _ in range(2)]
        attempts[1]["after_stage"] = started_after
        attempts[1]["settings"][SETTING] = {"prompt_sha256": "0" * 16}
        record["settings_history"] = attempts
        why = study_run._nothing_to_change(ARM, record)
        assert (why is not None and f"{SETTING} was on" in why) == given, why

    def test_its_branch_line_names_the_round(self, tmp_path, store):  # noqa: F811
        st, record = self._ready(tmp_path, store, self.WEAK)
        study.keep_point(st, "a", "Pass 6b", {
            "stage": "Pass 6b", "round": 2, "run_id": str(record["id"]),
            "trace_length": 0, "threads": 0})
        calls = []
        events = _run(st, store, calls, pipeline=_pipeline(calls, store))
        assert calls[0]["branch"][1]["stage"] == "Pass 6b"
        assert any("after Pass 6b of round 2" in line for line in _lines(events))

    def _results(self, tmp_path, store, after):  # noqa: F811
        st = _study(tmp_path, f"[pipeline, {ARM}]")
        ids = _cells(st, store, **{"pipeline": {}, ARM: {
            "after_stage": after, "branched_from": "x"}})
        store.runs[UUID(ids["pipeline"])]["usage"] = _usage(
            Pass_5=(9, 9), Pass_6a=(500, 50), Pass_6b=(700, 70), Final_synthesis=(300, 30))
        store.runs[UUID(ids[ARM])]["usage"] = _usage(
            Pass_6a=(20, 2), Pass_6b=(40, 4), Final_synthesis=(310, 31))
        return study_grading.results(st)

    def test_the_results_leave_out_the_loop_that_was_before_the_branch(
            self, tmp_path, store):  # noqa: F811
        text = self._results(tmp_path, store, "Pass 6b")
        assert ("the same passes: 370 tokens in and 37 out a cell, where the "
                "pipeline run spent 300 and 30 (1 cell(s))") in text, text
        assert "1 of them started where the revision loop ended" in text

    def test_and_count_it_where_the_arm_ran_a_loop_of_its_own(
            self, tmp_path, store):  # noqa: F811
        text = self._results(tmp_path, store, "Pass 5")
        assert "where the pipeline run spent 1,500 and 150" in text, text
        assert "where the revision loop ended" not in text


# ===========================================================================
# ---- What a reader is shown -------------------------------------------------------------
# ===========================================================================

class TestTheFiles:

    def _run(self, rechecked):
        run = PipelineRun(user_query="Why?", raw_response="A. B. So C.")
        run.claims = [_claim("a", "LOW", source_span="A."),
                      _claim("c", "MEDIUM", ["a"], "synthesis", source_span="So C."),
                      _claim("d", "MEDIUM", ["a"], "synthesis", source_span="nowhere at all")]
        run.rechecked = rechecked
        return run

    def test_the_annotated_draft_says_which_was_checked_again(self):
        """Placed in the draft or not."""
        text = annotated_draft.render(self._run({"c": ["a"], "d": ["a"]}))
        assert text.count("checked again for a weak premise: a") == 2
        for looked in (None, {}):
            assert "checked again" not in annotated_draft.render(self._run(looked))

    def test_02_claims_json_carries_it_on_every_claim(self, harness, on, script):  # noqa: F811
        run = _ran(harness)[0].run
        folder = output_writer.write_run_artifacts(run)
        with open(f"{folder}/02_claims.json", encoding="utf-8") as file:
            held = {c["id"]: c["rechecked_for"] for c in json.load(file)}
        assert held == {"C1": [], "C2": [], "C3": ["C2"]}
