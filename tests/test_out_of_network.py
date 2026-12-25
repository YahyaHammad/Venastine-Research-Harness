"""
test_out_of_network.py

ROADMAP_v3 §112 (LG4, LG21-LG23): `plan_wider_queries`, which has the plan
write searches in another field's words and Pass 1 try them, and
`completeness_lineage`, which gives Pass 3c the run's citation lineage and asks
what is missing from it.

DRIVEN THROUGH THE REAL PIPELINE, with test_trial_arms.py's harness: every
pass on the real loop with the real prompts, and only the model scripted, so
what is held is what a provider would be sent. What a lineage says as data is
lineage.summary()'s, tested beside the rest of that module.

THE PROPERTY A STUDY RESTS ON, as for `synthesis_outline`
(test_synthesis_outline.py), is that each setting sends exactly what its trial
arm (§115, ME10) sends. It is held byte for byte.
"""

import json
from uuid import UUID

import pytest

import config
import prompts.system_prompts as system_prompts
from core import doctor
from core.approval import RunAuthorization
from core.reasoning import (
    knockout,
    lineage,
    run_variance,
    study,
    study_run,
    trial_arms,
)
from core.reasoning.pipeline_storage import load_pipeline_run
from core.reasoning.run_variance import ComparisonError
from tests.test_knockout_arms import (
    PASS_ORDER,
    _attempt,
    _full_with_points,
    _lines,
    _run,
    _study,
    store,  # noqa: F401 -- the fixture
)
from tests.test_trial_arms import (
    RECORD,
    _cells,
    _ran,
    harness,  # noqa: F401 -- the fixture
    with_lineage,  # noqa: F401 -- the fixture
)

WIDER = "plan_wider_queries"
LINEAGE = "completeness_lineage"
ARM = {setting: arm for arm, setting in trial_arms.SETTING_OF.items()}
WORDS = system_prompts.SETTING_PROMPTS
PLAN = {"key_entities_or_subjects": ["X"],
        "out_of_network_queries": ["q one", "q two"]}
BLOCK = ("\n\nCitation lineage of the papers this run read or cited, from OpenAlex:\n"
         + json.dumps(lineage.summary(RECORD), ensure_ascii=False))


@pytest.fixture
def turn(monkeypatch):
    def _turn(*settings, value=True):
        for setting in settings:
            monkeypatch.setattr(config, setting.upper(), value)
    return _turn


def _settings(result, attempt=0):
    return load_pipeline_run(result.run_id)["settings_history"][attempt]["settings"]


def _trace(result):
    return "\n".join(result.run.trace)


# ===========================================================================
# ---- The two settings --------------------------------------------------------
# ===========================================================================

class TestTheSettings:

    @pytest.mark.parametrize("setting", [WIDER, LINEAGE])
    def test_each_ships_off_and_config_offers_it(self, setting):
        import config_edit
        assert getattr(config, setting.upper()) is False
        assert config_edit.propose(setting, True).lines
        with pytest.raises(ValueError, match=setting):
            config_edit.propose(setting, "yes please")

    def test_off_says_and_sends_nothing(self, harness, with_lineage):  # noqa: F811
        harness.model.plan = PLAN
        result, calls = _ran(harness)
        added = [words for setting in (WIDER, LINEAGE) for words in WORDS[setting].values()]
        assert not any(words in prompt for _p, _t, prompt in calls for words in added)
        assert not any("Citation lineage" in text for _p, text, _prompt in calls)
        assert "search(es) outside" not in _trace(result)
        assert "Pass 3c was given" not in _trace(result)
        assert not {WIDER, LINEAGE} & set(_settings(result))

    @pytest.mark.parametrize("lookup, wider, held, said", [
        (True, True, True, "plan_wider_queries: on  |  completeness_lineage: on"),
        (True, False, False, "plan_wider_queries: off  |  completeness_lineage: off"),
        (False, False, True, "completeness_lineage: on, but does nothing while "
                             "scholar_lookup is off"),
        (False, False, False, "completeness_lineage: off"),
    ])
    def test_the_doctor_says_which(self, monkeypatch, lookup, wider, held, said):
        for key, value in (("SCHOLAR_LOOKUP", lookup), ("PLAN_WIDER_QUERIES", wider),
                           ("COMPLETENESS_LINEAGE", held)):
            monkeypatch.setattr(config, key, value)
        line = next(line for line in doctor._section_research_services(False)
                    if "completeness_lineage" in line)
        assert line.strip().endswith(said)


# ===========================================================================
# ---- What a run sends with one on ---------------------------------------------
# ===========================================================================

class TestOn:

    @pytest.mark.parametrize("setting, blocks", [
        (WIDER, {}), (LINEAGE, {"Pass 3c": BLOCK})])
    def test_its_passes_are_given_it_and_no_other_pass_changes(
            self, harness, with_lineage, turn, setting, blocks):  # noqa: F811
        harness.model.plan = PLAN
        _off, plain = _ran(harness)
        turn(setting)
        _on, calls = _ran(harness)
        assert [c[0] for c in calls] == [c[0] for c in plain] == PASS_ORDER
        for (pass_id, text, prompt), (_p, was_text, was_prompt) in zip(calls, plain):
            assert text == was_text + blocks.get(pass_id, ""), pass_id
            if pass_id in WORDS[setting]:
                own = system_prompts.passes_prompts[pass_id]
                assert prompt == (f"{own}\n\n{WORDS[setting][pass_id]}"
                                  f"{was_prompt[len(own):]}")
            else:
                assert prompt == was_prompt, pass_id

    @pytest.mark.parametrize("setting", [WIDER, LINEAGE])
    def test_it_sends_what_the_study_s_arm_sends(
            self, harness, with_lineage, turn, setting):  # noqa: F811
        harness.model.plan = PLAN
        _arm, tried = _ran(harness, trial=ARM[setting])
        turn(setting)
        _run_on, calls = _ran(harness)
        assert calls == tried

    @pytest.mark.parametrize("setting", [WIDER, LINEAGE])
    def test_the_arm_run_with_it_on_is_given_it_once(
            self, harness, with_lineage, turn, setting):  # noqa: F811
        harness.model.plan = PLAN
        turn(setting)
        result, calls = _ran(harness, trial=ARM[setting])
        for pass_id, words in WORDS[setting].items():
            assert [p.count(words) for ran, _t, p in calls if ran == pass_id] == [1]
        assert sum(text.count("Citation lineage") for _p, text, _q in calls) == (
            setting == LINEAGE)
        assert setting not in _settings(result)
        said = {WIDER: "the plan wrote 2 search(es)",
                LINEAGE: "was given the citation lineage"}[setting]
        assert [line for line in result.run.trace if said in line] == [
            line for line in result.run.trace if said in line and line.startswith("Trial: ")]
        assert _trace(result).count(said) == 1

    @pytest.mark.parametrize("setting, pass_id", [
        (WIDER, "Pass 0"), (LINEAGE, "Pass 3c")])
    def test_a_corrective_retry_is_given_it_too(
            self, harness, with_lineage, turn, setting, pass_id):  # noqa: F811
        turn(setting)
        harness.model.garbled.add(pass_id)
        _ran(harness)
        prompts = harness.model.prompts(pass_id)
        assert len(prompts) == 2
        assert all(WORDS[setting][pass_id] in prompt for prompt in prompts)

    def test_every_ensemble_candidate_is_told_to_try_the_searches(
            self, harness, turn, monkeypatch):  # noqa: F811
        monkeypatch.setattr(config, "ENSEMBLE_MODELS", [
            {"provider_name": "TESTV1", "model": "one"},
            {"provider_name": "TESTV1", "model": "two"}])
        turn(WIDER)
        harness.model.plan, harness.model.ensemble = PLAN, True
        _ran(harness, ensemble_mode=True)
        prompts = harness.model.prompts("Pass 1")
        assert len(prompts) == 2
        assert all(WORDS[WIDER]["Pass 1"] in prompt for prompt in prompts)

    def test_every_setting_at_once(self, harness, with_lineage, turn):  # noqa: F811
        """Three of them change Pass 1, and one of those two other passes with
        the same text, so each setting is held to its own words in each pass.
        `recheck_conclusions` has none to give a run that sends nothing back
        (§111, DG14)."""
        harness.model.plan = PLAN
        turn(*WORDS)
        result, calls = _ran(harness)
        assert {named for given in WORDS.values() for named in given} == {
            "Pass 0", "Pass 1", "Pass 3a", "Pass 3c", "Pass 6a", "Pass 6b",
            "Final synthesis"}
        assert result.run.rechecked == {}
        for pass_id, _text, prompt in calls:
            for setting, given in WORDS.items():
                for words in set(given.values()):
                    assert prompt.count(words) == (
                        given.get(pass_id) == words and setting != "recheck_conclusions"), (
                        setting, pass_id)
        assert set(WORDS) <= set(_settings(result))

    def test_an_arm_that_changes_the_same_pass_keeps_its_words_after_them(
            self, harness, turn):  # noqa: F811
        """Pass 1 is changed by the setting and by two arms. The bundle holds
        one text a pass, so one of them would otherwise be lost."""
        turn(WIDER)
        harness.model.plan = PLAN
        trial = trial_arms.BY_ARM[trial_arms.WITH_WHOLE_SOURCES]
        _ran(harness, trial=trial.arm)
        prompt = harness.model.prompts("Pass 1")[0]
        assert f"{WORDS[WIDER]['Pass 1']}\n\n{trial.additions['Pass 1']}" in prompt

    def test_a_bundle_used_again_with_them_off_carries_nothing_over(
            self, harness, with_lineage, turn):  # noqa: F811
        bundle = RunAuthorization()
        turn(WIDER, LINEAGE)
        _ran(harness, authorization=bundle)
        assert bundle.pass_additions == {**WORDS[WIDER], **WORDS[LINEAGE]}
        turn(WIDER, LINEAGE, value=False)
        _ran(harness, authorization=bundle)
        assert bundle.pass_additions == {}
        # Nor was the table the words come from changed by a run using it.
        assert WORDS[WIDER]["Pass 1"].startswith("## The plan's wider searches")


# ===========================================================================
# ---- The plan's searches -------------------------------------------------------
# ===========================================================================

class TestTheWiderQueries:

    @pytest.mark.parametrize("plan, said", [
        (PLAN, "Pass 0: the plan wrote 2 search(es) outside the question's own "
               "literature, which Pass 1 is given with the plan and told to try."),
        ({"key_entities_or_subjects": []},
         "Pass 0: the plan wrote 0 search(es) outside the question's own "
         "literature, so Pass 1 has none to try."),
    ])
    def test_the_trace_counts_them(self, harness, turn, plan, said):  # noqa: F811
        turn(WIDER)
        harness.model.plan = plan
        result, _ = _ran(harness)
        assert said in result.run.trace

    @pytest.mark.parametrize("plan, told", [(PLAN, True), ({}, False)])
    def test_a_resume_tells_pass_1_of_searches_its_plan_holds_and_only_those(
            self, harness, turn, plan, told):  # noqa: F811
        """The plan came back from before the stop, written under the setting
        of that day."""
        harness.model.plan = {"key_entities_or_subjects": ["X"], **plan}
        harness.model.broken.add("Pass 1")
        failed = harness.drive()
        assert failed.error is not None
        harness.model.broken.clear()
        turn(WIDER)
        resumed, calls = _ran(harness, resume=failed.run_id)
        assert calls[0][0] == "Pass 1"
        assert (WORDS[WIDER]["Pass 1"] in calls[0][2]) is told
        assert (WIDER in _settings(resumed, 1)) is told

    def test_a_run_with_no_plan_is_told_of_no_searches(self, harness, turn):  # noqa: F811
        turn(WIDER)
        result, _ = _ran(harness, knock_out=knockout.WITHOUT_PLAN)
        assert WORDS[WIDER]["Pass 1"] not in harness.model.prompts("Pass 1")[0]
        assert "search(es) outside" not in _trace(result)
        assert WIDER not in _settings(result)


# ===========================================================================
# ---- The lineage -----------------------------------------------------------------
# ===========================================================================

class TestTheLineage:

    def test_the_trace_says_what_pass_3c_was_given(
            self, harness, with_lineage, turn):  # noqa: F811
        turn(LINEAGE)
        result, _ = _ran(harness)
        assert ("Pass 3c was given the citation lineage: 1 paper(s), 0 line(s) of work "
                "and 1 work(s) the field cites beyond them.") in result.run.trace

    def test_with_the_lookup_off_the_pass_is_what_it_was_and_the_trace_says_why(
            self, harness, turn):  # noqa: F811
        _off, plain = _ran(harness)
        turn(LINEAGE)
        result, calls = _ran(harness)
        assert calls == plain
        assert ("Pass 3c was given no citation lineage, because this run has none: "
                "scholar_lookup is off.") in result.run.trace
        assert LINEAGE not in _settings(result)

    def test_papers_openalex_does_not_know_leave_nothing_to_give(
            self, harness, with_lineage, turn, mocker):  # noqa: F811
        turn(LINEAGE)
        mocker.patch.object(lineage, "build", side_effect=lambda *a, **k:
                            dict(RECORD, seeds=[], candidates=0))
        result, _ = _ran(harness)
        assert "Citation lineage" not in harness.model.inputs("Pass 3c")[0]
        assert ("Pass 3c was given no citation lineage, because this run has none."
                ) in result.run.trace

    def test_one_that_cannot_be_made_costs_the_run_nothing_else(
            self, harness, with_lineage, turn, mocker, caplog):  # noqa: F811
        turn(LINEAGE)
        mocker.patch.object(lineage, "summary", side_effect=KeyError("papers"))
        result, _ = _ran(harness)
        assert load_pipeline_run(result.run_id)["status"] == "complete"
        assert "Citation lineage" not in harness.model.inputs("Pass 3c")[0]
        assert "was given no citation lineage, because it could not be made." in _trace(result)
        assert "citation lineage was skipped" in caplog.text and "papers" in caplog.text

    def test_a_resume_gives_one_built_before_the_lookup_was_turned_off(
            self, harness, with_lineage, turn):  # noqa: F811
        turn(LINEAGE)
        harness.model.broken.add("Pass 3c")
        failed = harness.drive()
        assert failed.error is not None
        harness.model.broken.clear()
        turn("scholar_lookup", value=False)
        resumed, calls = _ran(harness, resume=failed.run_id)
        assert calls[0][0] == "Pass 3c"
        assert calls[0][1].endswith(BLOCK) and WORDS[LINEAGE]["Pass 3c"] in calls[0][2]
        assert LINEAGE in _settings(resumed, 1)

    def test_the_gaps_are_asked_for_without_a_word_of_the_lineage(self):
        """Final synthesis is given the gaps and told to disclose them, and has
        not seen the lineage. On a live model the first wording had 27 of 100
        gaps talk about it or about the run; this sentence had none of 103."""
        words = " ".join(WORDS[LINEAGE]["Pass 3c"].split())
        assert "do not mention it, this run, or what was or was not read" in words

    def test_pass_3c_still_sees_nothing_of_the_answer(
            self, harness, with_lineage, turn):  # noqa: F811
        """Its prompt says the draft is withheld on purpose. The lineage names
        the papers the draft drew on, and not a word of what it said."""
        turn(LINEAGE)
        result, _ = _ran(harness)
        text = harness.model.inputs("Pass 3c")[0]
        assert result.run.raw_response not in text
        assert not any(claim.text in text for claim in result.run.claims)


# ===========================================================================
# ---- What its record says --------------------------------------------------------
# ===========================================================================

class TestTheRecord:

    @pytest.mark.parametrize("setting", [WIDER, LINEAGE])
    def test_it_is_recorded_with_a_digest_of_its_words(
            self, harness, with_lineage, turn, monkeypatch, setting):  # noqa: F811
        turn(setting)
        before = _settings(_ran(harness)[0])[setting]
        arm = trial_arms.settings(trial_arms.BY_ARM[ARM[setting]])
        assert before == {"prompt_sha256": arm["prompt_sha256"]}
        monkeypatch.setitem(WORDS, setting,
                            {pass_id: "Other words." for pass_id in WORDS[setting]})
        assert _settings(_ran(harness)[0])[setting] != before

    @pytest.mark.parametrize("setting", [WIDER, LINEAGE])
    def test_compare_names_it_as_the_difference(
            self, harness, with_lineage, turn, setting):  # noqa: F811
        off, _ = _ran(harness)
        turn(setting)
        with_it, _ = _ran(harness)
        runs = [load_pipeline_run(r.run_id) for r in (off, with_it)]
        with pytest.raises(ComparisonError, match=setting):
            run_variance._configuration(runs, same_config=True)


# ===========================================================================
# ---- A study beside them ------------------------------------------------------------
# ===========================================================================

SEEDS = {"lineage": {"seeds": [{"id": "W1"}]}}


def _history(*attempts):
    """Attempts as a run stores them: (the stage each started after, the
    settings that were on)."""
    history = []
    for after, *on in attempts:
        attempt = dict(_attempt(), after_stage=after)
        attempt["settings"].update({key: {"prompt_sha256": "0" * 16} for key in on})
        history.append(attempt)
    return history


class TestAStudy:

    def _ready(self, tmp_path, store, arm, history):  # noqa: F811
        """Case `a`'s pipeline run done, under `history`, with a lineage."""
        st = _study(tmp_path, f"[pipeline, {arm}]")
        ids = _cells(st, store, pipeline={})
        record = store.runs[UUID(ids["pipeline"])]
        record["settings_history"], record["resume"] = history, SEEDS
        return st

    @pytest.mark.parametrize("setting", [WIDER, LINEAGE])
    def test_the_arm_is_refused_before_a_run_that_would_match_it(
            self, tmp_path, store, turn, setting):  # noqa: F811
        turn(setting, "scholar_lookup")
        st = _study(tmp_path, f"[pipeline, {ARM[setting]}]")
        calls = []
        with pytest.raises(study.StudyError, match=f"{setting}: false") as refused:
            _run(st, store, calls)
        assert ARM[setting] in str(refused.value)
        assert calls == [] and study.load_state(st)["cells"] == {}

    @pytest.mark.parametrize("on, arm", [
        (WIDER, "with-pages-at-once"), (WIDER, "with-lineage"),
        (LINEAGE, "with-wider-queries"), (LINEAGE, "without-completeness")])
    def test_another_arm_is_not_refused(self, tmp_path, store, turn, on, arm):  # noqa: F811
        turn(on, "scholar_lookup")
        calls = []
        _run(_study(tmp_path, f"[pipeline, {arm}]"), store, calls)
        assert calls

    @pytest.mark.parametrize("setting, attempts", [
        (WIDER, [(None, WIDER)]),
        # Only Pass 1 had it: half the arm's change is not the arm's absence.
        (WIDER, [(None,), ("Pass 0", WIDER)]),
        (WIDER, [(None, WIDER), ("Pass 0",)]),
        (LINEAGE, [(None, LINEAGE)]),
        (LINEAGE, [(None,), ("Pass 3b", LINEAGE)]),
        (LINEAGE, [(None, LINEAGE), ("Pass 5",)]),
    ])
    def test_a_pipeline_run_that_had_it_leaves_the_arm_nothing_to_change(
            self, tmp_path, store, setting, attempts):  # noqa: F811
        st = self._ready(tmp_path, store, ARM[setting], _history(*attempts))
        calls = []
        events = _run(st, store, calls)
        assert calls == []
        cell = study.cell(study.load_state(st), "a", ARM[setting])
        assert cell["status"] == study.NOT_APPLICABLE
        assert any("does not apply" in line and f"{setting} was on" in line
                   for line in _lines(events)), _lines(events)

    @pytest.mark.parametrize("setting, attempts", [
        (WIDER, [(None,)]),
        (WIDER, [(None,), ("Pass 1", WIDER)]),
        (WIDER, [(None, LINEAGE, "synthesis_outline")]),
        (LINEAGE, [(None,), ("Pass 3c", LINEAGE)]),
        (LINEAGE, [(None, LINEAGE), ("Pass 3b",)]),
        ("synthesis_outline", [(None,), ("Final synthesis", "synthesis_outline")]),
    ])
    def test_one_whose_pass_ran_without_it_is_a_fair_comparison(
            self, tmp_path, store, setting, attempts):  # noqa: F811
        """What counts is the attempt that ran the pass, not whether any
        attempt of the run had the setting on."""
        st = self._ready(tmp_path, store, ARM[setting], _history(*attempts))
        calls = []
        _run(st, store, calls)
        assert [c["trial"] for c in calls] == [ARM[setting]]

    def test_a_run_with_no_recorded_attempts_had_no_setting(self):
        assert study_run._settings_for(None, "Pass 3c") == []
        assert study_run._settings_for([], "Pass 3c") == []
        assert study_run._settings_for([{"after_stage": None}], "Pass 3c") == [{}]

    def test_a_branch_from_a_run_with_the_setting_on_has_it_too(
            self, harness, with_lineage, turn):  # noqa: F811
        """A knock-out arm beside a pipeline run that had the setting differs
        from it by the pass removed and nothing else."""
        turn(LINEAGE)
        full, kept = _full_with_points(harness)
        stage, point = knockout.BY_ARM[knockout.WITHOUT_CRITIQUE].branch_point(kept)
        assert stage == "Pass 3a"
        branched, calls = _ran(harness, knock_out=knockout.WITHOUT_CRITIQUE,
                               branch=(full.run_id, point))
        assert calls[0][0] == "Pass 3c" and branched.run_id != full.run_id
        assert calls[0][1].endswith(BLOCK)
        assert WORDS[LINEAGE]["Pass 3c"] in calls[0][2]
