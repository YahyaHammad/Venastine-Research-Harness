"""
test_trial_arms.py

ROADMAP_v3 §115 (ME10-ME14): a study's trial arms, the pipeline with one
proposed change added.

THE ENGINE TESTS DRIVE THE REAL PIPELINE, as test_knockout_arms.py does:
every pass on the real loop, with real pass threads and real run records, and
only the model scripted. Unlike there, `pass_prompt` is the REAL one with the
pass's name put in front, so what is held is what a provider would be sent:

  * the arm's text is in the prompt of every call of the passes it names --
    the first attempt, a corrective retry, each batch, each ensemble
    candidate, a resume -- and in no other call;
  * every other prompt is byte for byte the one a full run sends;
  * a branch from the full run's kept save point ends exactly where a fresh
    run of the same arm ends, having run only what follows the point.

What the `with-outline` and `with-lineage` arms add to an input is built by
annotated_draft.outline() and lineage.summary(), which are tested beside the
rest of those modules. The study tests use test_knockout_arms.py's stand-ins
for the run store and the pipeline.
"""

import hashlib
import inspect
import json
import os
import re
from types import SimpleNamespace
from uuid import UUID, uuid4

import pytest

import config
import prompts.system_prompts as system_prompts
from core import usage_view
from core.approval import RunAuthorization
from core.client import ModelResponse, StreamToken
from core.reasoning import (
    constant_sweep,
    knockout,
    lineage,
    model_table,
    orchestrator,
    pipeline_storage,
    resume,
    run_variance,
    scholar,
    study,
    study_grading,
    trial_arms,
)
from core.reasoning.pipeline_storage import load_pipeline_run
from core.reasoning.resume import ResumeRefused
from core.reasoning.run_variance import ComparisonError
from tests.test_knockout_arms import (
    PASS_ORDER,
    QUESTION,
    _answer,
    _attempt,
    _full_with_points,
    _lines,
    _outcome,
    _pipeline,
    _run,
    _study,
    store,  # noqa: F401 -- the fixture
)

WIDER = trial_arms.WITH_WIDER_QUERIES
WHOLE = trial_arms.WITH_WHOLE_SOURCES
PAGES = trial_arms.WITH_PAGES_AT_ONCE
LINEAGE = trial_arms.WITH_LINEAGE
OUTLINE = trial_arms.WITH_OUTLINE
RECHECK = trial_arms.WITH_RECHECK

#: The arms whose words are in every call of the passes they name. RECHECK's are
#: in a round it adds once the revision loop is over, and only in a run with a
#: conclusion to send back, so test_rechecked_conclusions.py drives it.
THROUGHOUT = [arm for arm in trial_arms.ARMS if arm != RECHECK]

#: The boundary each arm branches at, from a run that kept every point.
BRANCHES_AFTER = {WIDER: None, WHOLE: "Pass 0", PAGES: "Pass 0",
                  LINEAGE: "Pass 3b", RECHECK: "Pass 6b", OUTLINE: "Merge"}

_NAMED = re.compile(r"\[\[(.+?)\]\]\n")


def _entries(pass_input):
    """The claims a batched pass is asked about: the input's first list."""
    return json.JSONDecoder().raw_decode(pass_input, pass_input.index("["))[0]


def _asked(pass_input):
    return [entry["id"] for entry in _entries(pass_input)]


class Model:
    """The scripted provider: test_knockout_arms.py's answers, by the pass
    named at the head of the prompt. Records (pass, first input, prompt) for
    every call, answers in prose once for each pass in `garbled`, and fails
    a pass in `broken`. `plan` replaces Pass 0's answer."""

    def __init__(self):
        self.calls = []
        self.broken = set()
        self.garbled = set()
        self.plan = None
        self.batched = self.ensemble = False

    @property
    def passes(self):
        return [pass_id for pass_id, _text, _prompt in self.calls]

    def prompts(self, pass_id):
        return [prompt for ran, _text, prompt in self.calls if ran == pass_id]

    def inputs(self, pass_id):
        return [text for ran, text, _prompt in self.calls if ran == pass_id]

    def __call__(self, client, provider_name, model, messages, system_prompt,
                 tool_schemas, temperature=None, effort=None):
        named = _NAMED.match(system_prompt)
        pass_id, prompt = named.group(1), system_prompt[named.end():]
        first = next(m["content"] for m in messages if m.get("role") == "user")
        self.calls.append((pass_id, first, prompt))
        if pass_id in self.broken:
            raise RuntimeError(f"{pass_id}: the provider is down")
        if pass_id in self.garbled:
            self.garbled.discard(pass_id)
            text = "Here is what I found, in prose."
        elif pass_id == "Pass 0" and self.plan is not None:
            text = json.dumps(self.plan)
        elif self.batched and pass_id in ("Pass 3a", "Pass 3b"):
            # Asked about one claim, the shared script would answer for two.
            text = json.dumps([entry for entry in json.loads(_answer(pass_id, first))
                               if entry["claim_id"] in _asked(first)])
        elif self.batched and pass_id in ("Pass 6a", "Pass 6b"):
            text = _answer(pass_id, json.dumps(_entries(first)))
        elif self.ensemble and pass_id == "Pass 2":
            # Two candidates drafted: every claim says who asserted it.
            text = json.dumps([dict(entry, asserted_by_candidates=[1, 2])
                               for entry in json.loads(_answer(pass_id, first))])
        else:
            text = _answer(pass_id, first)
        yield StreamToken(text_delta=text)
        yield StreamToken(final_response=ModelResponse(
            text=text, usage={"input_tokens": 1, "output_tokens": 1}))


@pytest.fixture
def harness(mocker, fake_storage, tmp_path):
    """The pipeline on the real loop and the real prompts, with the scripted
    Model. `drive` also returns the calls that run made."""
    mocker.patch("core.loop.api_initialization", return_value=object())
    mocker.patch.object(config, "OUTPUT_DIR", str(tmp_path))
    real = system_prompts.pass_prompt
    mocker.patch.object(system_prompts, "pass_prompt",
                        side_effect=lambda pass_id, *a, **k:
                        f"[[{pass_id}]]\n{real(pass_id, *a, **k)}")
    model = Model()
    mocker.patch("core.loop.call_model_stream", side_effect=model)
    mocker.patch("core.loop.registry.url_question", return_value=None)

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


def _ran(harness, **kwargs):
    """A run that must complete, and the calls it made, in order."""
    harness.model.calls.clear()
    result = harness.drive(**kwargs)
    assert result.error is None, result.error
    return result, list(harness.model.calls)


RECORD = {
    "status": lineage.COMPLETE, "candidates": 1, "citers_read": 0,
    "seeds": [{"id": "W1", "from": "read"}],
    "works": {"W1": {"id": "W1", "title": "The paper it read", "year": 2020},
              "W2": {"id": "W2", "title": "The work it did not", "year": 1995}},
    "field": [{"id": "W2", "citers": 4}],
    "literatures": {"status": lineage.ONE_PAPER, "groups": []}, "nearby": None,
}


@pytest.fixture
def with_lineage(mocker, monkeypatch):
    """`scholar_lookup` on, the stage returning RECORD, OpenAlex knowing
    nothing else, and no request sent."""
    monkeypatch.setattr(config, "SCHOLAR_LOOKUP", True)
    mocker.patch.object(lineage, "build", side_effect=lambda *a, **k:
                        json.loads(json.dumps(RECORD)))
    mocker.patch.object(lineage, "trace_line", return_value="Lineage: built.")

    def unknown(self, path, params):
        raise scholar.OpenAlexStatus(404, path)
    monkeypatch.setattr(scholar.ScholarLookup, "_http_get", unknown)


# ===========================================================================
# ---- The arms themselves ---------------------------------------------------
# ===========================================================================

class TestTheArms:

    def test_six_arms_and_the_passes_each_changes(self):
        assert {t.arm: t.passes for t in trial_arms.TRIALS} == {
            WIDER: ("Pass 0", "Pass 1"), WHOLE: ("Pass 1",),
            PAGES: ("Pass 1", "Pass 3a", "Pass 6b"),
            LINEAGE: ("Pass 3c",), RECHECK: ("Pass 6a",),
            OUTLINE: ("Final synthesis",)}

    def test_every_pass_named_is_a_model_pass_in_pipeline_order(self):
        for trial in trial_arms.TRIALS:
            assert set(trial.passes) <= resume.LLM_PASSES, trial.arm
            assert list(trial.passes) == [p for p in PASS_ORDER if p in trial.passes]
        firsts = [PASS_ORDER.index(t.first) for t in trial_arms.TRIALS]
        assert firsts == sorted(firsts)

    def test_no_arm_shares_a_name_with_another_kind(self):
        assert len(set(study.ARMS)) == len(study.ARMS) == 3 + 7 + 6

    def test_an_arm_with_no_setting_has_one_file_in_trials_and_every_file_an_arm(self):
        assert set(system_prompts.TRIAL_FILES) == set(trial_arms.ARMS)
        folder = os.path.join(os.path.dirname(system_prompts.__file__), "trials")
        # An arm with a setting (§106, SO8; §110, AD4; §112, LG21) reads the
        # setting's words, which are not among the ones no ordinary run can be
        # given. Since batch 372 that is every arm, and there is no folder.
        held = os.listdir(folder) if os.path.isdir(folder) else []
        assert sorted(held) == sorted(
            f"{arm}.md" for arm in trial_arms.ARMS if arm not in trial_arms.SETTING_OF)
        for trial in trial_arms.TRIALS:
            assert all(words.strip() for words in trial.additions.values()), trial.arm

    def test_an_arm_with_a_setting_has_the_setting_s_words(self):
        assert set(trial_arms.SETTING_OF.values()) == set(system_prompts.SETTING_FILES)
        for arm, setting in trial_arms.SETTING_OF.items():
            assert trial_arms.BY_ARM[arm].additions == system_prompts.SETTING_PROMPTS[setting]
            assert getattr(config, setting.upper()) is False, setting

    def test_no_arm_s_text_is_in_an_ordinary_prompt(self):
        for trial in trial_arms.TRIALS:
            for pass_id in PASS_ORDER:
                ordinary = system_prompts.pass_prompt(pass_id)
                assert not any(words in ordinary for words in trial.additions.values())

    def test_the_plan_is_asked_for_the_key_the_run_reads(self):
        """And Pass 1 is told of them under the name the plan gives them."""
        words = trial_arms.BY_ARM[WIDER].additions
        assert f'"{trial_arms.QUERIES_KEY}"' in words["Pass 0"]
        assert f"`{trial_arms.QUERIES_KEY}`" in words["Pass 1"]

    def test_words_two_changes_give_one_pass_are_joined_in_order(self):
        first, then = {"Pass 0": "a", "Pass 1": "b"}, {"Pass 1": "c", "Pass 3a": "d"}
        assert trial_arms.joined(first, then) == {
            "Pass 0": "a", "Pass 1": "b\n\nc", "Pass 3a": "d"}
        assert trial_arms.joined({}, {}) == {}
        assert first == {"Pass 0": "a", "Pass 1": "b"}

    def test_an_arm_s_words_cannot_be_changed_through_what_it_hands_out(self):
        trial = trial_arms.BY_ARM[WHOLE]
        trial.additions["Pass 1"] = "other"
        assert trial.additions["Pass 1"] != "other"

    @pytest.mark.parametrize("arm", trial_arms.ARMS)
    def test_where_it_branches_and_that_it_reruns_nothing_it_shares(self, arm):
        trial = trial_arms.BY_ARM[arm]
        kept = {stage: {"stage": stage} for stage in knockout.BRANCH_STAGES}
        chosen = trial.branch_point(kept)
        assert (chosen[0] if chosen else None) == BRANCHES_AFTER[arm]
        if chosen:
            between = [p for p in resume.LLM_PASSES
                       if resume.position(chosen[0]) < resume.position(p, 1)
                       < resume.position(trial.first, 1)]
            assert between == []

    def test_an_addition_ends_the_pass_s_own_prompt_before_the_catalogs(self, monkeypatch):
        # A stand-in catalog: the suite's own workspace advertises none, and
        # with none there is no order to hold.
        monkeypatch.setattr(system_prompts, "with_catalogs",
                            lambda base, **kwargs: f"{base}\n\nCATALOGS")
        own = system_prompts.passes_prompts["Pass 1"]
        assert system_prompts.pass_prompt("Pass 1", addition="ADDED") == \
            f"{own}\n\nADDED\n\nCATALOGS"
        assert system_prompts.pass_prompt("Pass 1", addition=None) == \
            system_prompts.pass_prompt("Pass 1") == f"{own}\n\nCATALOGS"

    def test_its_settings_change_with_its_words(self, monkeypatch):
        trial = trial_arms.BY_ARM[PAGES]
        before = trial_arms.settings(trial)
        assert before["arm"] == PAGES and before["passes"] == list(trial.passes)
        monkeypatch.setitem(system_prompts.TRIAL_PROMPTS, PAGES,
                            dict.fromkeys(trial.passes, "Other words."))
        after = trial_arms.settings(trial)
        assert after["prompt_sha256"] != before["prompt_sha256"]

    def test_the_digest_reads_every_pass_s_words_and_shared_ones_once(self):
        """Once, so an arm whose passes share one text keeps the digest its
        stored runs recorded before a pass could have words of its own."""
        words = trial_arms.BY_ARM[PAGES].additions["Pass 1"]
        assert trial_arms.settings(trial_arms.BY_ARM[PAGES])["prompt_sha256"] == \
            hashlib.sha256(words.encode("utf-8")).hexdigest()[:16]
        wider = trial_arms.BY_ARM[WIDER].additions
        for pass_id in wider:
            assert trial_arms.digest(dict(wider, **{pass_id: "Other words."})) != \
                trial_arms.digest(wider)

    def test_which_study_arm_a_stored_run_was(self):
        trial = [{"settings": {"trial": trial_arms.settings(trial_arms.BY_ARM[WHOLE])}}]
        knock = [{"settings": {"knock_out": {"arm": knockout.WITHOUT_PLAN}}}]
        assert trial_arms.recorded_arm(trial) == WHOLE
        assert trial_arms.recorded_arm(knock) is None
        assert trial_arms.study_arm(trial) == WHOLE
        assert trial_arms.study_arm(knock) == knockout.WITHOUT_PLAN
        assert trial_arms.study_arm([{"settings": {}}]) is None
        assert trial_arms.study_arm(None) is None


# ===========================================================================
# ---- The real pipeline, one change added --------------------------------------
# ===========================================================================

class TestAChangeOnTrial:

    @pytest.mark.parametrize("arm", THROUGHOUT)
    def test_its_text_reaches_its_passes_and_nothing_else_changes(
            self, harness, with_lineage, arm):
        trial = trial_arms.BY_ARM[arm]
        _full, plain = _ran(harness)
        result, calls = _ran(harness, trial=arm)

        assert [c[0] for c in calls] == [c[0] for c in plain] == PASS_ORDER
        assert load_pipeline_run(result.run_id)["status"] == "complete"
        for (pass_id, text, prompt), (_p, plain_text, plain_prompt) in zip(calls, plain):
            if pass_id in trial.passes:
                own = system_prompts.passes_prompts[pass_id]
                assert prompt == (f"{own}\n\n{trial.additions[pass_id]}"
                                  f"{plain_prompt[len(own):]}")
                assert text.startswith(plain_text)
            else:
                # ME11: no other pass is told, in its prompt or its input.
                assert (prompt, text) == (plain_prompt, plain_text), pass_id

    @pytest.mark.parametrize("arm", trial_arms.ARMS)
    def test_the_trace_says_what_was_on_trial(self, harness, with_lineage, arm):
        run = _ran(harness, trial=arm)[0].run
        line = next(line for line in run.trace if line.startswith("Trial: this run"))
        assert arm in line and trial_arms.BY_ARM[arm].what in line
        assert "fresh run" in line

    def test_a_full_run_s_trace_names_no_trial(self, harness, with_lineage):
        assert not any(line.startswith("Trial") for line in _ran(harness)[0].run.trace)

    @pytest.mark.parametrize("arm, pass_id", [
        (WIDER, "Pass 0"), (PAGES, "Pass 3a"), (LINEAGE, "Pass 3c")])
    def test_a_corrective_retry_is_given_it_too(self, harness, with_lineage, arm, pass_id):
        harness.model.garbled.add(pass_id)
        _ran(harness, trial=arm)
        prompts = harness.model.prompts(pass_id)
        assert len(prompts) == 2 and prompts[0] == prompts[1]
        assert trial_arms.BY_ARM[arm].additions[pass_id] in prompts[1]

    def test_every_batch_of_a_pass_is_given_it(self, harness, monkeypatch):
        monkeypatch.setattr(config, "RESEARCH_CLAIMS_PER_CALL", 1)
        harness.model.batched = True
        _ran(harness, trial=PAGES)
        prompts = harness.model.prompts("Pass 3a")
        assert len(prompts) == 2
        assert all(trial_arms.BY_ARM[PAGES].additions["Pass 3a"] in p for p in prompts)

    def test_every_ensemble_candidate_is_given_it(self, harness, monkeypatch):
        monkeypatch.setattr(config, "ENSEMBLE_MODELS", [
            {"provider_name": "TESTV1", "model": "one"},
            {"provider_name": "TESTV1", "model": "two"}])
        harness.model.ensemble = True
        _ran(harness, trial=WHOLE, ensemble_mode=True)
        prompts = harness.model.prompts("Pass 1")
        assert len(prompts) == 2
        assert all(trial_arms.BY_ARM[WHOLE].additions["Pass 1"] in p for p in prompts)

    def test_a_bundle_used_by_two_runs_carries_nothing_over(self, harness):
        bundle = RunAuthorization()
        _ran(harness, trial=WHOLE, authorization=bundle)
        _ran(harness, authorization=bundle)
        assert trial_arms.BY_ARM[WHOLE].additions["Pass 1"] not in \
            harness.model.prompts("Pass 1")[0]
        assert bundle.pass_additions == {}

    def test_it_has_no_review_however_it_is_called(self, harness, mocker):
        review = mocker.patch.object(orchestrator, "_review_stage",
                                     side_effect=orchestrator._review_stage)
        _ran(harness, trial=WHOLE, subagent_review=True)
        assert review.call_args.kwargs["enabled"] is False

    @pytest.mark.parametrize("kwargs, said", [
        ({"trial": "with-everything"}, "no trial arm"),
        ({"trial": WHOLE, "scout": True}, "not a study's arm"),
        ({"trial": WHOLE, "knock_out": knockout.WITHOUT_PLAN}, "one study arm"),
        ({"trial": WHOLE, "branch": (uuid4(), {}), "resume": uuid4()},
         "starts a new run"),
    ])
    def test_what_it_refuses_before_any_record(self, harness, kwargs, said):
        result = harness.drive(**kwargs)
        assert isinstance(result.error, ValueError) and said in str(result.error)
        assert result.run_id is None


class TestTheWiderQueries:

    PLAN = {"key_entities_or_subjects": ["X"], "out_of_network_queries": ["q one", "q two"]}

    def test_pass_1_is_given_them_with_the_plan_and_the_trace_counts_them(self, harness):
        harness.model.plan = self.PLAN
        run = _ran(harness, trial=WIDER)[0].run
        assert run.plan["out_of_network_queries"] == ["q one", "q two"]
        assert "q one" in harness.model.inputs("Pass 1")[0]
        assert any("Trial: the plan wrote 2 search(es)" in line and "told to try" in line
                   for line in run.trace)

    @pytest.mark.parametrize("plan", [
        {}, {"out_of_network_queries": "one"}, {"out_of_network_queries": []}])
    def test_a_plan_that_wrote_none_says_pass_1_has_none_to_try(self, harness, plan):
        harness.model.plan = {"key_entities_or_subjects": ["X"], **plan}
        run = _ran(harness, trial=WIDER)[0].run
        assert any("wrote 0 search(es)" in line and "Pass 1 has none to try" in line
                   for line in run.trace), run.trace

    @pytest.mark.parametrize("arm", [None, WHOLE])
    def test_no_other_run_counts_them(self, harness, arm):
        harness.model.plan = self.PLAN
        assert not any("search(es) outside" in line
                       for line in _ran(harness, trial=arm)[0].run.trace)


class TestTheLineage:

    def test_pass_3c_s_input_ends_with_it(self, harness, with_lineage):
        run = _ran(harness, trial=LINEAGE)[0].run
        text = harness.model.inputs("Pass 3c")[0]
        head, held = text.rsplit("from OpenAlex:\n", 1)
        assert json.loads(held) == lineage.summary(RECORD)
        assert head.startswith("Original query:")
        assert any("was given the citation lineage: 1 paper(s), 0 line(s) of work "
                   "and 1 work(s)" in line for line in run.trace), run.trace

    def test_with_none_the_pass_runs_as_it_was_and_the_trace_says_so(self, harness):
        _full, plain = _ran(harness)
        run = _ran(harness, trial=LINEAGE)[0].run
        assert harness.model.inputs("Pass 3c") == [
            text for pass_id, text, _ in plain if pass_id == "Pass 3c"]
        assert any("given no citation lineage" in line and "changed nothing" in line
                   for line in run.trace)


class TestTheOutline:

    def test_the_synthesis_s_input_ends_with_it(self, harness):
        run = _ran(harness, trial=OUTLINE)[0].run
        text = harness.model.inputs("Final synthesis")[0]
        assert text.endswith(
            "\n\nOutline of the draft these claims were taken from:\nThe draft "
            "has no headings. Its claims, in the order it makes them: C1, C2, C3")
        assert any("the draft's outline: 0 heading(s), 3 of 3 claim(s) placed" in line
                   for line in run.trace), run.trace

    def test_a_draft_it_can_place_nothing_in_says_so(self, harness, mocker):
        from core.reasoning import annotated_draft
        mocker.patch.object(annotated_draft, "outline", return_value=("Not placed: C1", 0, 0))
        run = _ran(harness, trial=OUTLINE)[0].run
        assert "Outline of the draft" not in harness.model.inputs("Final synthesis")[0]
        assert any("given no outline" in line and "changed nothing" in line
                   for line in run.trace)


# ===========================================================================
# ---- What its record says, and a resume ---------------------------------------
# ===========================================================================

class TestTheRecord:

    def test_the_arm_is_in_its_settings_and_a_full_run_s_have_no_such_key(self, harness):
        full, _ = _ran(harness)
        tried, _ = _ran(harness, trial=WHOLE)
        settings = [load_pipeline_run(r.run_id)["settings_history"][0]["settings"]
                    for r in (full, tried)]
        assert "trial" not in settings[0]
        assert settings[1]["trial"] == trial_arms.settings(trial_arms.BY_ARM[WHOLE])
        assert tried.run.trial == WHOLE and full.run.trial is None

    def test_compare_refuses_to_set_it_beside_a_full_run(self, harness):
        full, _ = _ran(harness)
        tried, _ = _ran(harness, trial=WHOLE)
        runs = [load_pipeline_run(full.run_id), load_pipeline_run(tried.run_id)]
        with pytest.raises(ComparisonError, match="trial"):
            run_variance._configuration(runs, same_config=True)

    @pytest.mark.parametrize("failed_at", ["Pass 3a", "Pass 6b"])
    def test_a_plain_resume_goes_on_with_the_same_text(self, harness, failed_at):
        harness.model.broken.add(failed_at)
        failed = harness.drive(trial=PAGES)
        assert failed.error is not None
        assert load_pipeline_run(failed.run_id)["resume"]["trial"] == PAGES
        harness.model.broken.clear()
        # As /research --resume makes one: it names no arm.
        resumed, calls = _ran(harness, resume=failed.run_id)
        assert calls[0][0] == failed_at
        for pass_id, _text, prompt in calls:
            assert (trial_arms.BY_ARM[PAGES].additions["Pass 1"] in prompt) == (
                pass_id in trial_arms.BY_ARM[PAGES].passes), pass_id
        assert resumed.run.trial == PAGES

    @pytest.mark.parametrize("other", [{"trial": WHOLE}, {"knock_out": knockout.WITHOUT_PLAN}])
    def test_a_resume_cannot_change_the_arm(self, harness, other):
        harness.model.broken.add("Final synthesis")
        failed = harness.drive(trial=PAGES)
        harness.model.broken.clear()
        result = harness.drive(resume=failed.run_id, **other)
        assert isinstance(result.error, ValueError)
        assert load_pipeline_run(failed.run_id)["status"] == "failed"

    def test_a_full_run_cannot_be_resumed_as_one(self, harness):
        harness.model.broken.add("Final synthesis")
        failed = harness.drive()
        harness.model.broken.clear()
        result = harness.drive(resume=failed.run_id, trial=OUTLINE)
        assert isinstance(result.error, ValueError)
        assert "keeps the arm" in str(result.error)

    def test_a_point_naming_an_arm_this_build_lacks_is_refused(self, harness):
        harness.model.broken.add("Final synthesis")
        failed = harness.drive(trial=PAGES)
        point = load_pipeline_run(failed.run_id)["resume"]
        pipeline_storage.save_resume_point(failed.run_id, dict(point, trial="with-x"))
        result = harness.drive(resume=failed.run_id)
        assert isinstance(result.error, ResumeRefused) and "with-x" in str(result.error)
        assert load_pipeline_run(failed.run_id)["status"] == "failed"

    def test_a_point_from_before_there_were_trials_names_none(self, harness):
        harness.model.broken.add("Final synthesis")
        failed = harness.drive()
        point = load_pipeline_run(failed.run_id)["resume"]
        del point["trial"]
        pipeline_storage.save_resume_point(failed.run_id, point)
        harness.model.broken.clear()
        assert _ran(harness, resume=failed.run_id)[0].run.trial is None

    def test_a_stand_in_s_attribute_names_no_arm(self, harness, mocker):
        harness.model.broken.add("Final synthesis")
        failed = harness.drive()
        harness.model.broken.clear()
        prepare = resume.prepare

        def stand_in(run_id):
            point = prepare(run_id)
            point.trial = mocker.MagicMock()
            return point
        mocker.patch.object(resume, "prepare", side_effect=stand_in)
        assert _ran(harness, resume=failed.run_id)[0].run.trial is None


# ===========================================================================
# ---- A branch ----------------------------------------------------------------
# ===========================================================================

class TestABranch:

    @pytest.mark.parametrize("arm", [a for a in THROUGHOUT if BRANCHES_AFTER[a]])
    def test_it_ends_as_a_fresh_run_of_the_arm_running_only_what_follows(
            self, harness, with_lineage, arm):
        fresh, all_calls = _ran(harness, trial=arm)
        full, kept = _full_with_points(harness)
        stage, point = trial_arms.BY_ARM[arm].branch_point(kept)
        assert stage == BRANCHES_AFTER[arm]

        branched, calls = _ran(harness, trial=arm, branch=(full.run_id, point))

        assert branched.run_id not in (full.run_id, fresh.run_id)
        assert _outcome(branched.run) == _outcome(fresh.run)
        # Exactly the fresh run's calls from the boundary on, prompts and
        # inputs alike: the lineage and the draft came back from the point.
        assert calls == [c for c in all_calls
                         if resume.position(c[0], 1) > resume.position(stage)]
        assert calls

    def test_its_trace_says_where_it_branched(self, harness):
        full, kept = _full_with_points(harness)
        branched, _ = _ran(harness, trial=OUTLINE, branch=(full.run_id, kept["Merge"]))
        line = next(line for line in branched.run.trace if line.startswith("Trial: this run"))
        assert str(full.run_id)[:8] in line and "after Merge" in line
        attempt = load_pipeline_run(branched.run_id)["settings_history"][0]
        assert attempt["branched_from"] == str(full.run_id)
        assert attempt["after_stage"] == "Merge"

    def test_a_branch_that_fails_resumes_as_the_same_arm(self, harness):
        full, kept = _full_with_points(harness)
        harness.model.broken.add("Final synthesis")
        failed = harness.drive(trial=PAGES, branch=(full.run_id, kept["Pass 0"]))
        assert failed.error is not None
        harness.model.broken.clear()
        resumed, calls = _ran(harness, resume=failed.run_id)
        assert [c[0] for c in calls] == ["Final synthesis"]
        assert resumed.run.trial == PAGES

    def test_the_results_set_its_tokens_beside_the_same_passes(self, harness):
        """ME13, on the figures two real runs stored. Every scripted call
        spends one token each way, so the count is of calls."""
        full, kept = _full_with_points(harness)
        branched, calls = _ran(harness, trial=PAGES, branch=(full.run_id, kept["Pass 0"]))
        spent = [study_grading._tokens_after(load_pipeline_run(r.run_id)["usage"], "Pass 0")
                 for r in (branched, full)]
        assert spent == [(len(calls), len(calls), True)] * 2
        assert len(calls) == len(PASS_ORDER) - 1

    def test_a_point_kept_by_a_run_of_an_arm_starts_no_arm_of_its_own(self, harness):
        """`branch` clears both: the new run's arm is the one it is given."""
        full, kept = _full_with_points(harness)
        point = dict(kept["Pass 0"], trial=WHOLE, knock_out=knockout.WITHOUT_PLAN)
        built = resume.branch(full.run_id, point)
        assert built.trial is None and built.knock_out is None


# ===========================================================================
# ---- What reads every run leaves a trial run out -------------------------------
# ===========================================================================

def _stored(arm=None):
    attempt = _attempt()
    if arm:
        attempt["settings"]["trial"] = trial_arms.settings(trial_arms.BY_ARM[arm])
    return {"status": "complete", "settings_history": [attempt], "usage": {},
            "trace": [], "resume": {}}


class TestWhatReadsEveryRun:

    def test_the_model_table_counts_it_out(self):
        text = model_table.table([_stored(), _stored(WHOLE)])
        assert "1 run made by a study with one pass removed or one change added" in text
        assert "1 run" in text.split("Left out:")[0]

    def test_the_sweep_leaves_it_out_and_sweeps_it_when_named(self, monkeypatch):
        ids = [uuid4(), uuid4()]
        runs = {str(ids[0]): {"id": ids[0], **_stored()},
                str(ids[1]): {"id": ids[1], **_stored(WHOLE)}}
        monkeypatch.setattr(pipeline_storage, "completed_run_ids", lambda: ids)
        monkeypatch.setattr(constant_sweep, "stored_run", lambda run_id: runs[run_id])
        selected, left = constant_sweep._select(None)
        assert [run["id"] for run in selected] == [ids[0]] and left == 1
        selected, left = constant_sweep._select([str(ids[1])])
        assert [run["id"] for run in selected] == [ids[1]] and left == 0


# ===========================================================================
# ---- The study's trial cells --------------------------------------------------
# ===========================================================================

def _usage(**passes):
    """A run's stored totals: {label: (input tokens, output tokens)}."""
    return {"version": usage_view.RUN_USAGE_VERSION, "seconds": 1.0, "passes": [
        {"pass": label.replace("_", " "), "runs": 1, "seconds": 1.0, "models": [{
            "provider": "acme", "model": "model-1", "calls": 1,
            "totals": {"input_tokens": tokens_in, "output_tokens": tokens_out},
            "reported": {"input_tokens": 1, "output_tokens": 1}}]}
        for label, (tokens_in, tokens_out) in passes.items()]}


def _cells(st, store, **cells):  # noqa: F811 -- the fixture's value
    """Record case `a`'s cells as complete runs; returns the run ids."""
    state, ids = study.load_state(st), {}
    for arm, extra in cells.items():
        arm = arm.replace("_", "-")
        ids[arm] = store.add()
        state["cells"][study.cell_key("a", arm)] = {
            "status": "complete", "run_id": ids[arm],
            "question_sha256": study.question_digest("Why?"), **extra}
    study.save_state(st, state)
    return ids


class TestTheCaseFile:

    def test_the_trial_arms_are_off_unless_named_and_run_last(self, tmp_path):
        assert not set(trial_arms.ARMS) & set(study.DEFAULT_ARMS)
        st = _study(tmp_path, "[with-outline, without-plan, pipeline]")
        assert st.arms == (study.PIPELINE, knockout.WITHOUT_PLAN, OUTLINE)


class TestATrialCell:

    def test_it_branches_and_is_asked_for_by_name(self, tmp_path, store):  # noqa: F811
        st = _study(tmp_path, "[pipeline, with-pages-at-once]")
        calls = []
        events = _run(st, store, calls, pipeline=_pipeline(
            calls, store, keep=knockout.BRANCH_STAGES))
        parent, tried = calls
        assert parent.get("trial") is None and parent.get("knock_out") is None
        assert tried["trial"] == PAGES and "knock_out" not in tried
        assert tried["branch"][1]["stage"] == "Pass 0"
        assert tried["unattended"] is True and tried["subagent_review"] is False
        assert tried["model"] == "model-1" and tried["effort"] == "high"
        cell = study.cell(study.load_state(st), "a", PAGES)
        assert cell["status"] == "complete" and cell["after_stage"] == "Pass 0"
        assert any("branches from pipeline run" in line for line in _lines(events))
        signature = inspect.signature(orchestrator.stream_deep_research_pipeline)
        for kwargs in calls:
            signature.bind(**kwargs)

    def test_with_no_point_kept_it_names_the_pass_it_changes(self, tmp_path, store):  # noqa: F811
        st = _study(tmp_path, "[pipeline, with-outline]")
        calls = []
        events = _run(st, store, calls)
        assert calls[1]["branch"] is None
        assert any("kept no save point before Final synthesis, the first pass it "
                   "changes" in line for line in _lines(events)), _lines(events)

    def test_the_wider_queries_are_always_a_fresh_run(self, tmp_path, store):  # noqa: F811
        st = _study(tmp_path, "[pipeline, with-wider-queries]")
        calls = []
        events = _run(st, store, calls, pipeline=_pipeline(
            calls, store, keep=knockout.BRANCH_STAGES))
        assert calls[1]["branch"] is None
        assert any("the plan is the first pass" in line for line in _lines(events))

    def test_a_stopped_cell_is_resumed_as_its_arm(self, tmp_path, store):  # noqa: F811
        st = _study(tmp_path, "[pipeline, with-outline]")
        _cells(st, store, pipeline={})
        state = study.load_state(st)
        stopped = store.add(status="failed")
        state["cells"]["a/with-outline"] = {
            "status": "started", "run_id": stopped,
            "question_sha256": study.question_digest("Why?")}
        study.save_state(st, state)
        calls = []
        _run(st, store, calls)
        assert len(calls) == 1 and str(calls[0]["resume"]) == stopped
        assert calls[0]["trial"] == OUTLINE


class TestALineageThatIsNotThere:

    SEEDS = {"lineage": {"seeds": [{"id": "W1"}]}}

    def _ready(self, tmp_path, store, resume_point):  # noqa: F811
        st = _study(tmp_path, "[pipeline, with-lineage]")
        ids = _cells(st, store, pipeline={})
        store.runs[UUID(ids["pipeline"])]["resume"] = resume_point
        return st, ids["pipeline"]

    @pytest.mark.parametrize("held", [None, {}, {"lineage": {}},
                                      {"lineage": {"seeds": []}}])
    def test_the_cell_does_not_apply_and_no_run_is_made(
            self, tmp_path, store, held):  # noqa: F811
        st, parent = self._ready(tmp_path, store, held)
        calls = []
        events = _run(st, store, calls)
        assert calls == []
        state = study.load_state(st)
        cell = study.cell(state, "a", LINEAGE)
        assert cell["status"] == study.NOT_APPLICABLE and cell["pipeline_run"] == parent
        assert study.missing_cells(st, state) == []
        lines = _lines(events)
        assert any("does not apply" in line and "graded without it" in line
                   for line in lines), lines
        assert any("have run, 1 of them not applicable" in line for line in lines), lines

    def test_with_one_the_cell_runs(self, tmp_path, store):  # noqa: F811
        st, _ = self._ready(tmp_path, store, self.SEEDS)
        calls = []
        _run(st, store, calls)
        assert calls[0]["trial"] == LINEAGE
        assert study.is_complete(study.load_state(st), "a", LINEAGE)

    def test_no_other_arm_asks_for_one(self, tmp_path, store):  # noqa: F811
        st = _study(tmp_path, "[pipeline, with-outline]")
        _cells(st, store, pipeline={})
        calls = []
        _run(st, store, calls)
        assert calls[0]["trial"] == OUTLINE

    def test_it_is_asked_again_when_the_case_has_another_pipeline_run(
            self, tmp_path, store):  # noqa: F811
        st, _ = self._ready(tmp_path, store, {})
        _run(st, store, [])
        ids = _cells(st, store, pipeline={})
        assert study.missing_cells(st, study.load_state(st)) == [(st.cases[0], LINEAGE)]
        assert f"{LINEAGE} not run" in study.status(st)
        store.runs[UUID(ids["pipeline"])]["resume"] = self.SEEDS
        calls = []
        _run(st, store, calls)
        assert calls[0]["trial"] == LINEAGE

    def test_the_study_is_refused_before_a_run_that_could_have_none(
            self, tmp_path, store, monkeypatch):  # noqa: F811
        monkeypatch.setattr(config, "SCHOLAR_LOOKUP", False)
        st = _study(tmp_path, "[pipeline, with-lineage]")
        calls = []
        with pytest.raises(study.StudyError, match="scholar_lookup: true"):
            _run(st, store, calls)
        assert calls == [] and study.load_state(st)["cells"] == {}

    def test_it_is_not_refused_once_every_pipeline_run_has_started(
            self, tmp_path, store, monkeypatch):  # noqa: F811
        monkeypatch.setattr(config, "SCHOLAR_LOOKUP", False)
        st, _ = self._ready(tmp_path, store, self.SEEDS)
        calls = []
        _run(st, store, calls)
        assert calls[0]["trial"] == LINEAGE

    @pytest.mark.parametrize("on, arms", [
        (True, "[pipeline, with-lineage]"), (False, "[pipeline, with-outline]")])
    def test_what_is_not_refused(self, tmp_path, store, monkeypatch, on, arms):  # noqa: F811
        monkeypatch.setattr(config, "SCHOLAR_LOOKUP", on)
        calls = []
        _run(_study(tmp_path, arms), store, calls)
        assert calls

    def test_the_case_is_graded_without_it(self, tmp_path, store):  # noqa: F811
        st, _ = self._ready(tmp_path, store, {})
        _run(st, store, [])
        said = study_grading.make_packet(st)
        assert "a/with-lineage" in said and "not applicable to the case" in said
        key = study.load_state(st)["packets"][0]["key"]
        assert list(key.values()) == ["a/pipeline"]
        assert "with-lineage not applicable (its pipeline run has no citation" in \
            study.status(st)
        assert "Cells complete: 1 of 2; 1 not applicable." in study.status(st)
        results = study_grading.results(st)
        assert "with-lineage: 0 of 1 cell(s) run, 0 graded, 1 not applicable." in results

    def test_a_case_whose_other_answers_are_graded_is_done(self, tmp_path, store):  # noqa: F811
        st, _ = self._ready(tmp_path, store, {})
        _run(st, store, [])
        state = study.load_state(st)
        state["packets"] = [{"key": {"AAAA": "a/pipeline"}, "grades": {"AAAA": {}}}]
        ready, waiting, done = study_grading._cases_to_grade(st, state, False)
        assert (ready, waiting, done) == ([], 0, 1)


class TestTheResults:

    FULL = _usage(Pass_0=(5, 1), Pass_1=(1000, 100), Pass_3c=(70, 7),
                  Pass_6a=(20, 2), Final_synthesis=(300, 30), Subagent=(9999, 9999))

    def _results(self, tmp_path, store, arm, usage, after):  # noqa: F811
        st = _study(tmp_path, f"[pipeline, {arm}]")
        ids = _cells(st, store, **{
            "pipeline": {}, arm: {"after_stage": after,
                                  "branched_from": "x" if after else None}})
        store.runs[UUID(ids["pipeline"])]["usage"] = self.FULL
        store.runs[UUID(ids[arm])]["usage"] = usage
        return study_grading.results(st)

    def test_the_tokens_are_of_the_passes_both_runs_made(self, tmp_path, store):  # noqa: F811
        """A branch's own passes beside the same passes of the run it left,
        never beside that run's whole total."""
        text = self._results(tmp_path, store, PAGES, _usage(
            Pass_1=(600, 90), Pass_3c=(70, 7), Pass_6a=(20, 2),
            Final_synthesis=(310, 31)), "Pass 0")
        assert ("the same passes: 1,000 tokens in and 130 out a cell, where the "
                "pipeline run spent 1,390 and 139 (1 cell(s))") in text, text
        assert "branched from the case's pipeline run: 1 of 1" in text

    def test_a_later_branch_counts_only_what_follows_it(self, tmp_path, store):  # noqa: F811
        text = self._results(tmp_path, store, OUTLINE,
                             _usage(Final_synthesis=(450, 25)), "Merge")
        assert ("the same passes: 450 tokens in and 25 out a cell, where the "
                "pipeline run spent 300 and 30") in text, text

    def test_a_fresh_run_is_compared_whole(self, tmp_path, store):  # noqa: F811
        text = self._results(tmp_path, store, WIDER, _usage(
            Pass_0=(6, 2), Pass_1=(10, 1)), None)
        assert ("the same passes: 16 tokens in and 3 out a cell, where the "
                "pipeline run spent 1,395 and 140") in text, text

    def test_calls_that_reported_no_counts_are_said(self, tmp_path, store):  # noqa: F811
        usage = _usage(Final_synthesis=(450, 25))
        usage["passes"][0]["models"][0].update(calls=2)
        text = self._results(tmp_path, store, OUTLINE, usage, "Merge")
        assert "some calls reported no counts and are not in it" in text

    def test_runs_that_stored_no_figures_print_no_line(self, tmp_path, store):  # noqa: F811
        st = _study(tmp_path, "[pipeline, with-outline]")
        _cells(st, store, pipeline={}, with_outline={"after_stage": "Merge"})
        assert "the same passes" not in study_grading.results(st)

    def test_a_knock_out_arm_has_no_such_line(self, tmp_path, store):  # noqa: F811
        text = self._results(tmp_path, store, knockout.WITHOUT_CRITIQUE,
                             _usage(Final_synthesis=(450, 25)), "Pass 3a")
        assert "the same passes" not in text
