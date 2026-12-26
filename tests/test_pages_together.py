"""
test_pages_together.py

ROADMAP_v3 §106 (SO4, SO8): `read_pages_together`, which has the three passes
that read sources ask for a long document's pages in one reply.

DRIVEN THROUGH THE REAL PIPELINE, with test_trial_arms.py's harness: every
pass on the real loop with the real prompts, and only the model scripted, so
what is held is what a provider would be sent.

TWO THINGS ARE ITS OWN beside the other settings with an arm
(test_whole_sources.py, test_out_of_network.py, test_synthesis_outline.py). It
changes three passes and not one, so each is held. And two of the three are
done in parts, a batch or a round at a time, which a resume keeps: a study has
to see a run that was given the words for some of the parts.
"""

from uuid import UUID

import pytest

import config
import prompts.system_prompts as system_prompts
from core import doctor
from core.approval import RunAuthorization
from core.reasoning import run_variance, study, study_run, trial_arms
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

SETTING = "read_pages_together"
ARM = trial_arms.WITH_PAGES_AT_ONCE
PASSES = ("Pass 1", "Pass 3a", "Pass 6b")
WORDS = system_prompts.SETTING_PROMPTS[SETTING]["Pass 1"]


@pytest.fixture
def on(monkeypatch):
    monkeypatch.setattr(config, "READ_PAGES_TOGETHER", True)


def _settings(result, attempt=0):
    return load_pipeline_run(result.run_id)["settings_history"][attempt]["settings"]


# ===========================================================================
# ---- The setting and its words ----------------------------------------------
# ===========================================================================

class TestTheSetting:

    def test_it_ships_off_and_config_offers_it(self):
        import config_edit
        assert config.READ_PAGES_TOGETHER is False
        assert config_edit.propose(SETTING, True).lines
        with pytest.raises(ValueError, match=SETTING):
            config_edit.propose(SETTING, "yes please")

    def test_off_sends_nothing(self, harness):  # noqa: F811
        result, calls = _ran(harness)
        assert not any(WORDS in prompt for _p, _t, prompt in calls)
        assert SETTING not in _settings(result)

    @pytest.mark.parametrize("value, said", [(True, "on"), (False, "off")])
    def test_the_doctor_says_which(self, monkeypatch, value, said):
        monkeypatch.setattr(config, "READ_PAGES_TOGETHER", value)
        assert f"{SETTING}: {said}  |" in "\n".join(
            doctor._section_research_services(False))

    def test_the_three_passes_that_read_sources_share_one_text(self):
        assert system_prompts.SETTING_PROMPTS[SETTING] == dict.fromkeys(PASSES, WORDS)

    def test_the_words_page_a_document_as_the_tool_does(self):
        """They give the length of a page, the field that says how long the
        document is, and an example's offsets, so each has to be the tool's."""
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
        assert ("a document of 48,000 characters that is the offsets "
                f"{', '.join(map(str, others))} and {last}, all in the same reply") in WORDS


# ===========================================================================
# ---- What a run sends with it on -----------------------------------------------
# ===========================================================================

class TestOn:

    def test_its_passes_are_given_it_and_nothing_else_changes(
            self, harness, monkeypatch):  # noqa: F811
        _off, plain = _ran(harness)
        monkeypatch.setattr(config, "READ_PAGES_TOGETHER", True)
        _on, calls = _ran(harness)
        assert [c[0] for c in calls] == [c[0] for c in plain] == PASS_ORDER
        for (pass_id, text, prompt), (_p, was_text, was_prompt) in zip(calls, plain):
            assert text == was_text, pass_id
            if pass_id in PASSES:
                own = system_prompts.passes_prompts[pass_id]
                assert prompt == f"{own}\n\n{WORDS}{was_prompt[len(own):]}", pass_id
            else:
                assert prompt == was_prompt, pass_id

    def test_it_sends_what_the_study_s_arm_sends(self, harness, monkeypatch):  # noqa: F811
        _arm, tried = _ran(harness, trial=ARM)
        monkeypatch.setattr(config, "READ_PAGES_TOGETHER", True)
        _run_on, calls = _ran(harness)
        assert calls == tried

    def test_the_arm_run_with_it_on_is_given_it_once(self, harness, on):  # noqa: F811
        result, _ = _ran(harness, trial=ARM)
        for pass_id in PASSES:
            (prompt,) = harness.model.prompts(pass_id)
            assert prompt.count(WORDS) == 1, pass_id
        assert SETTING not in _settings(result)

    def test_every_batch_and_a_corrective_retry_are_given_it(
            self, harness, on, monkeypatch):  # noqa: F811
        monkeypatch.setattr(config, "RESEARCH_CLAIMS_PER_CALL", 1)
        harness.model.batched = True
        harness.model.garbled.add("Pass 3a")
        _ran(harness)
        prompts = harness.model.prompts("Pass 3a")
        assert len(prompts) == 3 and all(WORDS in prompt for prompt in prompts)

    @pytest.mark.parametrize("failed_at", PASSES)
    def test_a_resume_is_given_it_in_the_passes_it_runs(
            self, harness, on, failed_at):  # noqa: F811
        harness.model.broken.add(failed_at)
        failed = harness.drive()
        assert failed.error is not None
        harness.model.broken.clear()
        resumed, calls = _ran(harness, resume=failed.run_id)
        assert calls[0][0] == failed_at
        for pass_id, _text, prompt in calls:
            assert (WORDS in prompt) == (pass_id in PASSES), pass_id
        assert SETTING in _settings(resumed, 1)

    def test_it_follows_the_whole_sources_words_in_the_draft_s_prompt(
            self, harness, on, monkeypatch):  # noqa: F811
        """Both settings change Pass 1, and only this one the other two."""
        monkeypatch.setattr(config, "READ_WHOLE_SOURCES", True)
        result, _ = _ran(harness)
        whole = system_prompts.SETTING_PROMPTS["read_whole_sources"]["Pass 1"]
        assert f"{whole}\n\n{WORDS}" in harness.model.prompts("Pass 1")[0]
        for pass_id in ("Pass 3a", "Pass 6b"):
            (prompt,) = harness.model.prompts(pass_id)
            assert WORDS in prompt and whole not in prompt, pass_id
        assert {SETTING, "read_whole_sources"} <= set(_settings(result))

    def test_a_bundle_used_again_with_it_off_carries_nothing_over(
            self, harness, on, monkeypatch):  # noqa: F811
        bundle = RunAuthorization()
        _ran(harness, authorization=bundle)
        assert bundle.pass_additions == dict.fromkeys(PASSES, WORDS)
        monkeypatch.setattr(config, "READ_PAGES_TOGETHER", False)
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
                            dict.fromkeys(PASSES, "Other words."))
        assert _settings(_ran(harness)[0])[SETTING] != before

    def test_compare_names_it_as_the_difference(self, harness, monkeypatch):  # noqa: F811
        off, _ = _ran(harness)
        monkeypatch.setattr(config, "READ_PAGES_TOGETHER", True)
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


#: Runs that were given the words for some of what the arm changes. The last
#: five were given them for one part of a pass that is done in parts.
GIVEN = {
    "all through": [(None, SETTING)],
    "grounding and after": [(None,), ("Pass 1", SETTING)],
    "the draft only": [(None, SETTING), ("Pass 1",)],
    "re-validation only": [(None,), ("Pass 5", SETTING)],
    "one batch of grounding": [(None,), ("D0", SETTING), ("D0",)],
    "a first batch, begun after the draft": [(None,), ("Pass 1", SETTING), ("D0",)],
    "a round after the first": [(None,), ("Pass 6b", SETTING)],
    "a round between two": [(None,), ("Pass 6a", SETTING), ("Pass 6a",)],
    "the first round only": [(None,), ("D1", SETTING), ("Pass 6b",)],
}

#: Runs whose three passes ran without them.
NOT_GIVEN = {
    "never": [(None,)],
    "after the last round": [(None,), ("Pass 6c", SETTING)],
    "an attempt that ended before the draft was done": [(None, SETTING), ("Pass 0",)],
    "attempts that ran none of the three": [(None,), ("Pass 3a", SETTING), ("Pass 4",)],
    "another setting": [(None, "read_whole_sources")],
}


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

    @pytest.mark.parametrize("arm", ["with-whole-sources", "without-plan"])
    def test_another_arm_is_not_refused(self, tmp_path, store, on, arm):  # noqa: F811
        calls = []
        _run(_study(tmp_path, f"[pipeline, {arm}]"), store, calls)
        assert calls

    @pytest.mark.parametrize("attempts", GIVEN.values(), ids=GIVEN)
    def test_a_pipeline_run_given_any_of_it_leaves_the_arm_nothing_to_change(
            self, tmp_path, store, attempts):  # noqa: F811
        st = self._ready(tmp_path, store, _history(*attempts))
        calls = []
        events = _run(st, store, calls)
        assert calls == []
        assert study.cell(study.load_state(st), "a", ARM)["status"] == study.NOT_APPLICABLE
        assert any("does not apply" in line and f"{SETTING} was on" in line
                   for line in _lines(events)), _lines(events)

    @pytest.mark.parametrize("attempts", NOT_GIVEN.values(), ids=NOT_GIVEN)
    def test_one_whose_passes_ran_without_it_is_a_fair_comparison(
            self, tmp_path, store, attempts):  # noqa: F811
        st = self._ready(tmp_path, store, _history(*attempts))
        calls = []
        _run(st, store, calls)
        assert [c["trial"] for c in calls] == [ARM]

    def test_every_pass_an_arm_with_a_setting_changes_in_parts_is_known(self):
        """The passes a run asks in batches (§104, OC2). One of them given to
        an arm with a setting and missing from the table would be judged by
        its last attempt alone."""
        in_batches = {"Pass 3a", "Pass 3b", "Pass 4", "Pass 6a", "Pass 6b"}
        changed = {pass_id for arm in trial_arms.SETTING_OF
                   for pass_id in trial_arms.BY_ARM[arm].passes}
        assert set(study_run._IN_PARTS) == changed & in_batches

    def test_a_real_run_given_it_for_one_batch_is_seen(
            self, harness, mocker, monkeypatch):  # noqa: F811
        """The history a run really records: it fails before grounding, is
        resumed with the setting on and fails between two batches, and is
        resumed with it off. The first batch had the words and is kept."""
        monkeypatch.setattr(config, "RESEARCH_CLAIMS_PER_CALL", 1)
        harness.model.batched = True
        harness.model.broken.add("Pass 3a")
        failed = harness.drive()
        harness.model.broken.clear()

        def down_after_one_batch(*args, **kwargs):
            if len(harness.model.prompts("Pass 3a")) == 1:
                raise RuntimeError("the provider is down")
            return harness.model(*args, **kwargs)

        harness.model.calls.clear()
        monkeypatch.setattr(config, "READ_PAGES_TOGETHER", True)
        with monkeypatch.context() as patched:
            patched.setattr("core.loop.call_model_stream", down_after_one_batch)
            again = harness.drive(resume=failed.run_id)
        assert again.error is not None
        (first,) = harness.model.prompts("Pass 3a")
        monkeypatch.setattr(config, "READ_PAGES_TOGETHER", False)
        _done, calls = _ran(harness, resume=failed.run_id)
        (second,) = harness.model.prompts("Pass 3a")
        assert WORDS in first and WORDS not in second

        record = load_pipeline_run(failed.run_id)
        assert [a["after_stage"] for a in record["settings_history"]] == [None, "D0", "D0"]
        assert SETTING in study_run._nothing_to_change(ARM, record)
