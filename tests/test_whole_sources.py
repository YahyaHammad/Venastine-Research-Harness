"""
test_whole_sources.py

ROADMAP_v3 §116 (QA3, QA5): `read_whole_sources`, which has Pass 1 read the
whole of each source it relies on and search for a citation rather than recall
it, within the replies a pass is given.

DRIVEN THROUGH THE REAL PIPELINE, with test_trial_arms.py's harness: every
pass on the real loop with the real prompts, and only the model scripted, so
what is held is what a provider would be sent.

THE PROPERTY A STUDY RESTS ON, as for the other settings with an arm
(test_synthesis_outline.py, test_out_of_network.py), is that the setting sends
exactly what its trial arm (§115, ME10) sends. It is held byte for byte.
"""

from uuid import UUID

import pytest

import config
import prompts.system_prompts as system_prompts
from core import doctor
from core.approval import RunAuthorization
from core.reasoning import run_variance, study, trial_arms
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
from tools.builtin import fetch_url
from tools.registry import registry

SETTING = "read_whole_sources"
ARM = trial_arms.WITH_WHOLE_SOURCES
WORDS = system_prompts.SETTING_PROMPTS[SETTING]["Pass 1"]


@pytest.fixture
def on(monkeypatch):
    monkeypatch.setattr(config, "READ_WHOLE_SOURCES", True)


def _settings(result, attempt=0):
    return load_pipeline_run(result.run_id)["settings_history"][attempt]["settings"]


# ===========================================================================
# ---- The setting and its words ----------------------------------------------
# ===========================================================================

class TestTheSetting:

    def test_it_ships_off_and_config_offers_it(self):
        import config_edit
        assert config.READ_WHOLE_SOURCES is False
        assert config_edit.propose(SETTING, True).lines
        with pytest.raises(ValueError, match=SETTING):
            config_edit.propose(SETTING, "yes please")

    def test_off_sends_nothing(self, harness):  # noqa: F811
        result, calls = _ran(harness)
        assert not any(WORDS in prompt for _p, _t, prompt in calls)
        assert SETTING not in _settings(result)

    @pytest.mark.parametrize("value, said", [(True, "on"), (False, "off")])
    def test_the_doctor_says_which(self, monkeypatch, value, said):
        monkeypatch.setattr(config, "READ_WHOLE_SOURCES", value)
        assert f"{SETTING}: {said}  |" in "\n".join(
            doctor._section_research_services(False))

    def test_the_words_page_a_document_as_the_tool_does(self):
        """They say how to ask for the pages that are left, with an example,
        so the tool, the length of a page, the field that says how long the
        document is and the example's offsets have to be the tool's own."""
        offered = {schema["name"]: schema for schema in registry.schemas(callable_only=True)}
        assert "offset" in offered["fetch_url"]["input_schema"]["properties"]
        page = fetch_url.MAX_CONTENT_CHARS
        assert f"`fetch_url` gives a document in pages of {page:,} characters" in WORDS
        first = fetch_url._held_page(
            fetch_url._Held(url="https://example.com/a", text="x" * 48_000,
                            start=0, total=48_000, more=False,
                            read_limit=fetch_url.MAX_CONTENT_BYTES), 0)
        assert "`chars_available`" in WORDS and first["chars_available"] == 48_000
        *others, last = range(page, 48_000, page)
        assert ("document of 48,000 characters that is the offsets "
                f"{', '.join(map(str, others))} and {last}, all in the same reply") in WORDS


# ===========================================================================
# ---- What a run sends with it on -----------------------------------------------
# ===========================================================================

class TestOn:

    def test_pass_1_is_given_it_and_nothing_else_changes(
            self, harness, monkeypatch):  # noqa: F811
        _off, plain = _ran(harness)
        monkeypatch.setattr(config, "READ_WHOLE_SOURCES", True)
        _on, calls = _ran(harness)
        assert [c[0] for c in calls] == [c[0] for c in plain] == PASS_ORDER
        for (pass_id, text, prompt), (_p, was_text, was_prompt) in zip(calls, plain):
            assert text == was_text, pass_id
            if pass_id == "Pass 1":
                own = system_prompts.passes_prompts[pass_id]
                assert prompt == f"{own}\n\n{WORDS}{was_prompt[len(own):]}"
            else:
                assert prompt == was_prompt, pass_id

    def test_it_sends_what_the_study_s_arm_sends(self, harness, monkeypatch):  # noqa: F811
        _arm, tried = _ran(harness, trial=ARM)
        monkeypatch.setattr(config, "READ_WHOLE_SOURCES", True)
        _run_on, calls = _ran(harness)
        assert calls == tried

    def test_the_arm_run_with_it_on_is_given_it_once(self, harness, on):  # noqa: F811
        result, _ = _ran(harness, trial=ARM)
        (prompt,) = harness.model.prompts("Pass 1")
        assert prompt.count(WORDS) == 1
        assert SETTING not in _settings(result)

    def test_every_ensemble_candidate_is_given_it(
            self, harness, on, monkeypatch):  # noqa: F811
        monkeypatch.setattr(config, "ENSEMBLE_MODELS", [
            {"provider_name": "TESTV1", "model": "one"},
            {"provider_name": "TESTV1", "model": "two"}])
        harness.model.ensemble = True
        _ran(harness, ensemble_mode=True)
        prompts = harness.model.prompts("Pass 1")
        assert len(prompts) == 2 and all(WORDS in prompt for prompt in prompts)

    def test_a_resume_that_drafts_is_given_it(self, harness, on):  # noqa: F811
        harness.model.broken.add("Pass 1")
        failed = harness.drive()
        assert failed.error is not None
        harness.model.broken.clear()
        resumed, calls = _ran(harness, resume=failed.run_id)
        assert calls[0][0] == "Pass 1" and WORDS in calls[0][2]
        assert SETTING in _settings(resumed, 1)

    def test_it_follows_the_plan_s_searches_in_the_draft_s_prompt(
            self, harness, on, monkeypatch):  # noqa: F811
        """Two settings change Pass 1, and the bundle holds one text a pass."""
        monkeypatch.setattr(config, "PLAN_WIDER_QUERIES", True)
        harness.model.plan = {"key_entities_or_subjects": ["X"],
                              trial_arms.QUERIES_KEY: ["q one"]}
        result, _ = _ran(harness)
        (prompt,) = harness.model.prompts("Pass 1")
        wider = system_prompts.SETTING_PROMPTS["plan_wider_queries"]["Pass 1"]
        assert f"{wider}\n\n{WORDS}" in prompt
        assert {SETTING, "plan_wider_queries"} <= set(_settings(result))

    def test_another_arm_s_words_for_the_draft_follow_it(self, harness, on):  # noqa: F811
        trial = trial_arms.BY_ARM[trial_arms.WITH_PAGES_AT_ONCE]
        _ran(harness, trial=trial.arm)
        (prompt,) = harness.model.prompts("Pass 1")
        assert f"{WORDS}\n\n{trial.additions['Pass 1']}" in prompt

    def test_a_bundle_used_again_with_it_off_carries_nothing_over(
            self, harness, on, monkeypatch):  # noqa: F811
        bundle = RunAuthorization()
        _ran(harness, authorization=bundle)
        assert bundle.pass_additions == {"Pass 1": WORDS}
        monkeypatch.setattr(config, "READ_WHOLE_SOURCES", False)
        _ran(harness, authorization=bundle)
        assert bundle.pass_additions == {}


# ===========================================================================
# ---- What its record says --------------------------------------------------------
# ===========================================================================

class TestTheRecord:

    def test_it_is_recorded_with_a_digest_of_its_words(
            self, harness, on, monkeypatch):  # noqa: F811
        before = _settings(_ran(harness)[0])[SETTING]
        arm = trial_arms.settings(trial_arms.BY_ARM[ARM])
        assert before == {"prompt_sha256": arm["prompt_sha256"]}
        monkeypatch.setitem(system_prompts.SETTING_PROMPTS, SETTING,
                            {"Pass 1": "Other words."})
        assert _settings(_ran(harness)[0])[SETTING] != before

    def test_compare_names_it_as_the_difference(self, harness, monkeypatch):  # noqa: F811
        off, _ = _ran(harness)
        monkeypatch.setattr(config, "READ_WHOLE_SOURCES", True)
        with_it, _ = _ran(harness)
        runs = [load_pipeline_run(r.run_id) for r in (off, with_it)]
        with pytest.raises(ComparisonError, match=SETTING):
            run_variance._configuration(runs, same_config=True)


# ===========================================================================
# ---- A study beside it --------------------------------------------------------------
# ===========================================================================

def _history(*attempts):
    """Attempts as a run stores them: (the stage each started after, the
    settings that were on)."""
    history = []
    for after, *given in attempts:
        attempt = dict(_attempt(), after_stage=after)
        attempt["settings"].update({key: {"prompt_sha256": "0" * 16} for key in given})
        history.append(attempt)
    return history


class TestAStudy:

    def _ready(self, tmp_path, store, history):  # noqa: F811
        """Case `a`'s pipeline run done, under `history`."""
        st = _study(tmp_path, f"[pipeline, {ARM}]")
        ids = _cells(st, store, pipeline={})
        store.runs[UUID(ids["pipeline"])]["settings_history"] = history
        return st

    def test_the_arm_is_refused_before_a_run_that_would_match_it(
            self, tmp_path, store, on):  # noqa: F811
        st = _study(tmp_path, f"[pipeline, {ARM}]")
        calls = []
        with pytest.raises(study.StudyError, match=f"{SETTING}: false") as refused:
            _run(st, store, calls)
        assert ARM in str(refused.value)
        assert calls == [] and study.load_state(st)["cells"] == {}

    @pytest.mark.parametrize("arm", ["with-pages-at-once", "without-plan"])
    def test_another_arm_is_not_refused(self, tmp_path, store, on, arm):  # noqa: F811
        calls = []
        _run(_study(tmp_path, f"[pipeline, {arm}]"), store, calls)
        assert calls

    @pytest.mark.parametrize("attempts", [
        [(None, SETTING)],
        [(None,), ("Pass 0", SETTING)],
        [(None, SETTING), ("Pass 1",)],
    ])
    def test_a_pipeline_run_that_had_it_leaves_the_arm_nothing_to_change(
            self, tmp_path, store, attempts):  # noqa: F811
        st = self._ready(tmp_path, store, _history(*attempts))
        calls = []
        events = _run(st, store, calls)
        assert calls == []
        assert study.cell(study.load_state(st), "a", ARM)["status"] == study.NOT_APPLICABLE
        assert any("does not apply" in line and f"{SETTING} was on" in line
                   for line in _lines(events)), _lines(events)

    @pytest.mark.parametrize("attempts", [
        [(None,)],
        [(None,), ("Pass 1", SETTING)],
        [(None, SETTING), ("Pass 0",)],
        [(None, "plan_wider_queries")],
    ])
    def test_one_whose_draft_was_written_without_it_is_a_fair_comparison(
            self, tmp_path, store, attempts):  # noqa: F811
        st = self._ready(tmp_path, store, _history(*attempts))
        calls = []
        _run(st, store, calls)
        assert [c["trial"] for c in calls] == [ARM]
