"""
test_synthesis_outline.py

ROADMAP_v3 §110 (AD3, AD4): `synthesis_outline`, which gives final synthesis
the outline of the draft its claims were taken from.

DRIVEN THROUGH THE REAL PIPELINE, with test_trial_arms.py's harness: every
pass on the real loop with the real prompts, and only the model scripted, so
what is held is what a provider would be sent. What an outline says is
annotated_draft.outline()'s, tested beside the rest of that module.

THE PROPERTY A STUDY RESTS ON is that the setting sends exactly what the
`with-outline` arm (§115, ME10) sends, so a study of the arm is evidence about
the setting. It is held byte for byte, not by both naming one function.
"""

from uuid import UUID, uuid4

import pytest

import config
import prompts.system_prompts as system_prompts
from core.approval import RunAuthorization
from core.interaction import ResponseChannel
from core.reasoning import (
    annotated_draft,
    knockout,
    review,
    run_settings,
    run_variance,
    study,
    trial_arms,
)
from core.reasoning.pipeline_storage import load_pipeline_run
from core.reasoning.run_variance import ComparisonError
from tests.test_knockout_arms import (
    PASS_ORDER,
    _attempt,
    _lines,
    _run,
    _study,
    store,  # noqa: F401 -- the fixture
)
from tests.test_trial_arms import (
    _cells,
    _ran,
    harness,  # noqa: F401 -- the fixture
)

SYNTHESIS = "Final synthesis"
OUTLINE = trial_arms.WITH_OUTLINE
WORDS = system_prompts.SYNTHESIS_OUTLINE
BLOCK = ("\n\nOutline of the draft these claims were taken from:\nThe draft has no "
         "headings. Its claims, in the order it makes them: C1, C2, C3")


@pytest.fixture
def on(monkeypatch):
    monkeypatch.setattr(config, "SYNTHESIS_OUTLINE", True)


def _settings(result, attempt=0):
    return load_pipeline_run(result.run_id)["settings_history"][attempt]["settings"]


# ===========================================================================
# ---- The setting -------------------------------------------------------------
# ===========================================================================

class TestTheSetting:

    def test_it_ships_off(self):
        assert config.SYNTHESIS_OUTLINE is False

    def test_off_says_and_sends_nothing(self, harness):  # noqa: F811
        result, calls = _ran(harness)
        assert not any(WORDS in prompt or "Outline of the draft" in text
                       for _pass, text, prompt in calls)
        assert not any("outline" in line for line in result.run.trace)
        assert "synthesis_outline" not in _settings(result)

    def test_config_offers_it(self):
        import config_edit
        assert config_edit.propose("synthesis_outline", True).lines
        with pytest.raises(ValueError, match="synthesis_outline"):
            config_edit.propose("synthesis_outline", "yes please")

    @pytest.mark.parametrize("value, said", [(True, "on"), (False, "off")])
    def test_the_doctor_says_which(self, monkeypatch, value, said):
        from core import doctor
        monkeypatch.setattr(config, "SYNTHESIS_OUTLINE", value)
        assert f"synthesis_outline: {said}" in "\n".join(
            doctor._section_research_services(False))


# ===========================================================================
# ---- What a run sends with it on ----------------------------------------------
# ===========================================================================

class TestOn:

    def test_the_synthesis_is_given_it_and_no_other_pass_changes(
            self, harness, monkeypatch):  # noqa: F811
        _off, plain = _ran(harness)
        monkeypatch.setattr(config, "SYNTHESIS_OUTLINE", True)
        result, calls = _ran(harness)
        assert [c[0] for c in calls] == [c[0] for c in plain] == PASS_ORDER
        for (pass_id, text, prompt), (_p, was_text, was_prompt) in zip(calls, plain):
            if pass_id == SYNTHESIS:
                own = system_prompts.passes_prompts[pass_id]
                assert prompt == f"{own}\n\n{WORDS}{was_prompt[len(own):]}"
                assert text == was_text + BLOCK
            else:
                assert (prompt, text) == (was_prompt, was_text), pass_id
        assert ("Final synthesis was given the draft's outline: 0 heading(s), "
                "3 of 3 claim(s) placed.") in "\n".join(result.run.trace)

    def test_it_sends_what_the_study_s_arm_sends(self, harness, monkeypatch):  # noqa: F811
        _arm, tried = _ran(harness, trial=OUTLINE)
        monkeypatch.setattr(config, "SYNTHESIS_OUTLINE", True)
        _run_on, calls = _ran(harness)
        assert calls == tried

    def test_the_arm_run_with_it_on_is_given_it_once(self, harness, on):  # noqa: F811
        result, _ = _ran(harness, trial=OUTLINE)
        (prompt,), (text,) = (harness.model.prompts(SYNTHESIS),
                              harness.model.inputs(SYNTHESIS))
        assert prompt.count(WORDS) == 1
        assert text.count("Outline of the draft") == 1
        assert sum("3 of 3 claim(s) placed" in line for line in result.run.trace) == 1
        assert "synthesis_outline" not in _settings(result)

    def test_another_arm_keeps_its_own_change_beside_it(self, harness, on):  # noqa: F811
        """A study's arms differ from its pipeline run by one change, so what
        the setting gives that run they are given too."""
        trial = trial_arms.BY_ARM[trial_arms.WITH_WHOLE_SOURCES]
        _ran(harness, trial=trial.arm)
        assert trial.text in harness.model.prompts("Pass 1")[0]
        assert WORDS in harness.model.prompts(SYNTHESIS)[0]
        _ran(harness, knock_out=knockout.WITHOUT_PLAN)
        assert harness.model.inputs(SYNTHESIS)[0].endswith(BLOCK)

    def test_only_the_outline_arm_adds_to_the_synthesis(self):
        """The setting's words and an arm's have one place on the bundle for
        each pass; a second arm that changed this pass would lose its own."""
        assert [t.arm for t in trial_arms.TRIALS if SYNTHESIS in t.passes] == [OUTLINE]

    def test_a_bundle_used_again_with_it_off_carries_nothing_over(
            self, harness, monkeypatch):  # noqa: F811
        bundle = RunAuthorization()
        monkeypatch.setattr(config, "SYNTHESIS_OUTLINE", True)
        _ran(harness, authorization=bundle)
        assert bundle.pass_additions == {SYNTHESIS: WORDS}
        monkeypatch.setattr(config, "SYNTHESIS_OUTLINE", False)
        _ran(harness, authorization=bundle)
        assert bundle.pass_additions == {}

    def test_a_resume_is_given_what_the_setting_says_then(
            self, harness, monkeypatch):  # noqa: F811
        harness.model.broken.add(SYNTHESIS)
        failed = harness.drive()
        assert failed.error is not None
        harness.model.broken.clear()
        monkeypatch.setattr(config, "SYNTHESIS_OUTLINE", True)
        resumed, calls = _ran(harness, resume=failed.run_id)
        assert [c[0] for c in calls] == [SYNTHESIS]
        assert WORDS in calls[0][2]
        assert "synthesis_outline" not in _settings(resumed, 0)
        assert "synthesis_outline" in _settings(resumed, 1)


# ===========================================================================
# ---- A draft with no outline to give --------------------------------------------
# ===========================================================================

class TestNothingToGive:

    def test_a_draft_it_can_place_nothing_in_says_so(self, harness, on, mocker):  # noqa: F811
        mocker.patch.object(annotated_draft, "outline",
                            return_value=("Not placed: C1", 0, 0))
        result, _ = _ran(harness)
        assert "Outline of the draft" not in harness.model.inputs(SYNTHESIS)[0]
        assert any(line.startswith("Final synthesis was given no outline, because the "
                                   "draft has no heading") for line in result.run.trace)

    def test_one_that_cannot_be_made_costs_the_run_nothing_else(
            self, harness, on, mocker, caplog):  # noqa: F811
        mocker.patch.object(annotated_draft, "outline", side_effect=IndexError("a span"))
        result, _ = _ran(harness)
        assert load_pipeline_run(result.run_id)["status"] == "complete"
        assert "Outline of the draft" not in harness.model.inputs(SYNTHESIS)[0]
        assert any("because it could not be made" in line for line in result.run.trace)
        assert "outline was skipped" in caplog.text and "a span" in caplog.text


# ===========================================================================
# ---- The §20 review's second synthesis --------------------------------------------
# ===========================================================================

class TestTheReview:

    @pytest.mark.parametrize("value", [True, False])
    def test_the_re_synthesis_is_given_what_the_first_was(
            self, harness, monkeypatch, mocker, value):  # noqa: F811
        monkeypatch.setattr(config, "SYNTHESIS_OUTLINE", value)
        findings = [
            {"kind": "text", "claim_id": "C1", "proposed": "X is recorded.",
             "reason": "the source says so", "severity": "high"},
            {"kind": "synthesis", "claim_id": None, "proposed": "Lead with Z.",
             "reason": "it was the question", "severity": "medium"}]
        mocker.patch.object(review, "run_review", return_value=(findings, uuid4()))
        yes = ResponseChannel(ask=lambda request: ("accept", ""))
        result, _ = _ran(harness, review=yes, subagent_review=True)
        first, again = harness.model.inputs(SYNTHESIS)
        # The corrected claims and the reviewer's own request, and the outline
        # after both: its words say the input ends with it.
        assert "X is recorded." in again and "- Lead with Z." in again
        assert first.endswith(BLOCK) is value
        assert again.endswith(BLOCK) is value
        assert [WORDS in p for p in harness.model.prompts(SYNTHESIS)] == [value, value]
        assert any("final synthesis re-run" in line for line in result.run.trace)


# ===========================================================================
# ---- What its record says --------------------------------------------------------
# ===========================================================================

class TestTheRecord:

    def test_it_is_recorded_with_a_digest_of_its_words(
            self, harness, on, monkeypatch):  # noqa: F811
        before = _settings(_ran(harness)[0])["synthesis_outline"]
        assert len(before["prompt_sha256"]) == 16
        # The arm's words are the same file, so its digest is the same.
        arm = trial_arms.settings(trial_arms.BY_ARM[OUTLINE])
        assert before["prompt_sha256"] == arm["prompt_sha256"]
        monkeypatch.setattr(run_settings.system_prompts, "SYNTHESIS_OUTLINE", "Other words.")
        assert _settings(_ran(harness)[0])["synthesis_outline"] != before

    def test_compare_names_it_as_the_difference(self, harness, monkeypatch):  # noqa: F811
        off, _ = _ran(harness)
        monkeypatch.setattr(config, "SYNTHESIS_OUTLINE", True)
        with_it, _ = _ran(harness)
        runs = [load_pipeline_run(r.run_id) for r in (off, with_it)]
        with pytest.raises(ComparisonError, match="synthesis_outline"):
            run_variance._configuration(runs, same_config=True)


# ===========================================================================
# ---- A study beside it -------------------------------------------------------------
# ===========================================================================

class TestAStudy:

    def _ready(self, tmp_path, store, given, resumed_with=None):  # noqa: F811
        """Case `a`'s pipeline run done, its report written with the outline
        when `given`; `resumed_with` adds a second attempt."""
        st = _study(tmp_path, "[pipeline, with-outline]")
        ids = _cells(st, store, pipeline={})
        record = store.runs[UUID(ids["pipeline"])]
        for held in ([given] if resumed_with is None else [given, resumed_with]):
            attempt = _attempt()
            if held:
                attempt["settings"]["synthesis_outline"] = {"prompt_sha256": "0" * 16}
            record.setdefault("attempts", []).append(attempt)
        record["settings_history"] = record.pop("attempts")
        return st

    def test_the_arm_is_refused_before_a_run_that_would_match_it(
            self, tmp_path, store, on):  # noqa: F811
        st = _study(tmp_path, "[pipeline, with-outline]")
        calls = []
        with pytest.raises(study.StudyError, match="synthesis_outline: false"):
            _run(st, store, calls)
        assert calls == [] and study.load_state(st)["cells"] == {}

    @pytest.mark.parametrize("value, arms", [
        (True, "[pipeline, with-pages-at-once]"), (False, "[pipeline, with-outline]")])
    def test_what_is_not_refused(self, tmp_path, store, monkeypatch, value, arms):  # noqa: F811
        monkeypatch.setattr(config, "SYNTHESIS_OUTLINE", value)
        calls = []
        _run(_study(tmp_path, arms), store, calls)
        assert len(calls) == 2

    @pytest.mark.parametrize("given, resumed_with", [(True, None), (False, True)])
    def test_a_pipeline_run_that_had_it_leaves_the_arm_nothing_to_change(
            self, tmp_path, store, given, resumed_with):  # noqa: F811
        st = self._ready(tmp_path, store, given, resumed_with)
        calls = []
        events = _run(st, store, calls)
        assert calls == []
        cell = study.cell(study.load_state(st), "a", OUTLINE)
        assert cell["status"] == study.NOT_APPLICABLE
        assert any("does not apply" in line and "synthesis_outline was on" in line
                   for line in _lines(events)), _lines(events)

    @pytest.mark.parametrize("given, resumed_with", [(False, None), (True, False)])
    @pytest.mark.parametrize("now", [True, False])
    def test_one_that_did_not_is_a_fair_comparison_whatever_the_setting_is_now(
            self, tmp_path, store, monkeypatch, now, given, resumed_with):  # noqa: F811
        """The arm gives the outline once either way, and the run beside it
        was written without it."""
        monkeypatch.setattr(config, "SYNTHESIS_OUTLINE", now)
        st = self._ready(tmp_path, store, given, resumed_with)
        calls = []
        _run(st, store, calls)
        assert [c["trial"] for c in calls] == [OUTLINE]
