"""ROADMAP_v4 §169: a tuning profile per (provider, model).

The decisions (MP1-MP6) are the owner's, so each has a test that a reversal
of it would fail: the profile lives in the user tier, it may hold only the
listed performance settings, nothing changes until one is set, it wins for
its own model and no other, runs record it so the model table can split by
it, and /profile is the one way it is written from the shell.
"""

import json
import os
from types import SimpleNamespace

import pytest

import config
from core import compaction, model_profiles, model_windows
from core.limits_line import RESULT_KEY
from core.loop import RunAgentLoop, run_to_completion
from core.reasoning import model_table, run_settings
from tests.conftest import FakeMemory, make_model_response, make_stream_sequence

PAIR = ("ANTHROPIC", "claude-sonnet-5")
OTHER = ("ANTHROPIC", "claude-haiku-5-5")


def _stored() -> dict:
    with open(model_profiles.store_path(), encoding="utf-8") as handle:
        return json.load(handle)


def _write_raw(profiles: dict) -> None:
    path = model_profiles.store_path()
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as handle:
        json.dump({"version": model_profiles.STORE_VERSION,
                   "profiles": profiles}, handle)


class TestWhereItLives:
    """MP1: the user's file, never the repository's."""

    def test_the_store_is_in_the_user_config_folder(self, monkeypatch):
        monkeypatch.undo()
        assert model_profiles.store_path() == os.path.expanduser(
            "~/.config/venastine/model_profiles.json")

    def test_a_saved_profile_is_keyed_on_the_pair(self):
        saved, _ = model_profiles.set_value(*PAIR, "show_limits_to_model", "on")
        assert saved
        assert _stored() == {"version": 1, "profiles": {
            "ANTHROPIC|claude-sonnet-5": {"show_limits_to_model": True}}}

    def test_an_unreadable_file_reads_as_no_profile(self):
        path = model_profiles.store_path()
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as handle:
            handle.write("{not json")
        assert model_profiles.profile_for(*PAIR) == {}
        assert model_profiles.value(*PAIR, "show_limits_to_model") is False

    def test_a_failed_write_is_reported_not_raised(self, mocker):
        mocker.patch("core.model_profiles.write_json_atomic",
                     side_effect=OSError("read-only"))
        saved, message = model_profiles.set_value(
            *PAIR, "show_limits_to_model", "on")
        assert not saved and "could not be saved" in message


class TestOnlyWhatIsListed:
    """MP2: a profile can change performance settings and nothing else."""

    def test_the_list_holds_no_permission(self):
        words = ("approv", "permi", "preset", "policy", "allow", "sandbox",
                 "trust", "grant", "network", "redact")
        for name in model_profiles.SETTINGS:
            assert not any(word in name for word in words), name

    def test_an_unlisted_name_is_refused_before_the_file_is_touched(self):
        saved, message = model_profiles.set_value(
            *PAIR, "auto_approve", "on")
        assert not saved
        assert "not a profile setting" in message
        assert not os.path.exists(model_profiles.store_path())

    def test_a_hand_edited_unlisted_key_is_ignored_on_read(self):
        _write_raw({"ANTHROPIC|claude-sonnet-5": {
            "auto_approve": True, "preset": "permissive",
            "show_limits_to_model": True}})
        assert model_profiles.profile_for(*PAIR) == {
            "show_limits_to_model": True}

    @pytest.mark.parametrize("bad", ["yes", 1, None, [True]])
    def test_a_hand_edited_bad_flag_is_ignored(self, bad):
        _write_raw({"ANTHROPIC|claude-sonnet-5": {"show_limits_to_model": bad}})
        assert model_profiles.value(*PAIR, "show_limits_to_model") is False

    @pytest.mark.parametrize("bad", [0, 0.0, -0.5, 1.5, float("nan"),
                                     float("inf"), True, "0.8"])
    def test_a_hand_edited_bad_fraction_is_ignored(self, bad):
        _write_raw({"ANTHROPIC|claude-sonnet-5": {
            "compaction_trigger_fraction": bad}})
        assert model_profiles.value(*PAIR, "compaction_trigger_fraction") \
            == config.COMPACTION_TRIGGER_FRACTION

    @pytest.mark.parametrize("text", ["0", "1.2", "-1", "nan", "inf", "x"])
    def test_a_bad_fraction_is_refused_on_set(self, text):
        saved, message = model_profiles.set_value(
            *PAIR, "compaction_trigger_fraction", text)
        assert not saved and "above 0 and at most 1" in message

    def test_a_bad_flag_is_refused_on_set(self):
        saved, message = model_profiles.set_value(
            *PAIR, "show_limits_to_model", "maybe")
        assert not saved and "on or off" in message

    def test_setting_one_key_drops_an_unlisted_one_already_in_the_file(self):
        _write_raw({"ANTHROPIC|claude-sonnet-5": {"auto_approve": True}})
        model_profiles.set_value(*PAIR, "show_limits_to_model", "on")
        assert _stored()["profiles"]["ANTHROPIC|claude-sonnet-5"] == {
            "show_limits_to_model": True}


class TestNothingUntilSet:
    """MP3: an empty store answers with config.yaml."""

    def test_every_setting_reads_config_yaml_when_unset(self):
        assert model_profiles.value(*PAIR, "show_limits_to_model") \
            is config.SHOW_LIMITS_TO_MODEL
        assert model_profiles.value(*PAIR, "compaction_trigger_fraction") \
            == config.COMPACTION_TRIGGER_FRACTION

    def test_the_derived_trigger_is_unchanged_when_unset(self):
        model_windows.remember_window(*PAIR, 1_000_000)
        assert compaction.derived_trigger(PAIR[1], PAIR[0]) \
            == 1_000_000 - compaction.headroom_for(1_000_000)

    def test_an_unknown_name_is_a_caller_bug(self):
        with pytest.raises(KeyError):
            model_profiles.value(*PAIR, "auto_approve")


class TestItsOwnModelOnly:
    """MP4: a profile wins over config.yaml, and only for its own pair."""

    def test_a_fraction_moves_this_models_trigger(self):
        model_windows.remember_window(*PAIR, 1_000_000)
        model_windows.remember_window(*OTHER, 1_000_000)
        model_profiles.set_value(*PAIR, "compaction_trigger_fraction", "0.8")
        assert compaction.derived_trigger(PAIR[1], PAIR[0]) == 800_000
        assert compaction.derived_trigger(OTHER[1], OTHER[0]) == 900_000

    def test_the_clamps_still_hold(self):
        """A profile moves the share, never past config.yaml's floor and cap."""
        window = 1_000_000
        model_windows.remember_window(*PAIR, window)
        model_profiles.set_value(*PAIR, "compaction_trigger_fraction", "0.05")
        cap = int(config.COMPACTION_MAX_HEADROOM_FRACTION * window)
        assert compaction.derived_trigger(PAIR[1], PAIR[0]) == window - cap
        model_profiles.set_value(*PAIR, "compaction_trigger_fraction", "1")
        assert compaction.derived_trigger(PAIR[1], PAIR[0]) \
            == window - config.COMPACTION_MIN_HEADROOM_TOKENS

    def test_an_explicit_trigger_still_wins(self):
        from core import session
        model_windows.remember_window(*PAIR, 1_000_000)
        model_profiles.set_value(*PAIR, "compaction_trigger_fraction", "0.8")
        assert compaction.thresholds(PAIR[1], provider_name=PAIR[0])[1] \
            == 800_000
        session.set_trigger(*PAIR, 700_000)
        try:
            assert compaction.thresholds(PAIR[1], provider_name=PAIR[0])[1] \
                == 700_000
        finally:
            session.clear()

    def test_a_flag_set_here_does_not_reach_another_model(self):
        model_profiles.set_value(*PAIR, "show_limits_to_model", "on")
        assert model_profiles.value(*PAIR, "show_limits_to_model") is True
        assert model_profiles.value(*OTHER, "show_limits_to_model") is False


def _step(call_id):
    return make_model_response(text="", tool_calls=[
        {"id": call_id, "name": "get_time", "input": {}}])


@pytest.fixture
def ran(mocker):
    mocker.patch("core.loop.registry.dispatch",
                 side_effect=lambda name, params, **_: {"time": "noon"})


def _carried(mocker, model):
    mocker.patch("core.loop.call_model_stream", side_effect=(
        make_stream_sequence(_step("t1"), _step("t2"), _step("t3"),
                             make_model_response(text="Done.", tool_calls=None))))
    memory = FakeMemory()
    run_to_completion(RunAgentLoop._run(
        memory=memory, system_prompt="p", provider_name="ANTHROPIC",
        model=model, context=None, max_steps=4))
    return {call_id: result.get(RESULT_KEY)
            for call_id, result in memory.tool_results}


class TestTheLoopReadsIt:
    """MP4 in the loop: the limits line follows the running model's profile."""

    def test_a_profile_turns_the_line_on_for_its_model(self, mocker, ran):
        model_profiles.set_value(*PAIR, "show_limits_to_model", "on")
        assert _carried(mocker, PAIR[1])["t3"].startswith("1 of 4 steps left")

    def test_another_model_keeps_config_yaml(self, mocker, ran):
        model_profiles.set_value(*PAIR, "show_limits_to_model", "on")
        assert _carried(mocker, OTHER[1])["t3"] is None

    def test_a_profile_turns_it_off_where_config_has_it_on(
            self, mocker, ran, monkeypatch):
        monkeypatch.setattr(config, "SHOW_LIMITS_TO_MODEL", True)
        model_profiles.set_value(*PAIR, "show_limits_to_model", "off")
        assert _carried(mocker, PAIR[1])["t3"] is None
        assert _carried(mocker, OTHER[1])["t3"] is not None


class TestRunsRecordIt:
    """MP5: a run keeps the profile it used, so the table can split by it."""

    def test_no_profile_writes_no_key(self):
        assert "profile" not in run_settings._model(*PAIR, "high")

    def test_a_profile_is_recorded_with_its_model(self):
        model_profiles.set_value(*PAIR, "compaction_trigger_fraction", "0.8")
        assert run_settings._model(*PAIR, "high")["profile"] == {
            "compaction_trigger_fraction": 0.8}

    def _run(self, profile=None):
        primary = {"provider": PAIR[0], "model": PAIR[1], "effort": "high"}
        if profile is not None:
            primary["profile"] = profile
        return {"status": "complete", "trace": [], "usage": None,
                "settings_history": [{"settings": {"models": {
                    "primary": primary, "critic": dict(primary),
                    "ensemble": []}}}]}

    def test_two_profiles_are_two_rows(self):
        table = model_table.table([
            self._run(), self._run(),
            self._run({"compaction_trigger_fraction": 0.8})])
        assert table.count("ANTHROPIC claude-sonnet-5, effort high") == 2
        assert "  profile: compaction_trigger_fraction=0.8" in table
        assert "2 runs: 2 completed" in table
        assert "1 run: 1 completed" in table

    def test_an_unlisted_recorded_key_does_not_split_or_show(self):
        table = model_table.table([self._run(),
                                   self._run({"auto_approve": True})])
        assert table.count("ANTHROPIC claude-sonnet-5, effort high") == 1
        assert "auto_approve" not in table


class _Transcript:
    def __init__(self):
        self.system, self.errors = [], []

    def write_system(self, text):
        self.system.append(text)

    def write_error(self, text):
        self.errors.append(text)


def _app():
    return SimpleNamespace(provider_name=PAIR[0], model=PAIR[1],
                           _transcript=_Transcript())


class TestTheCommand:
    """MP6: /profile shows, sets and clears, and widens nothing."""

    def test_no_arguments_reports_every_setting_and_the_table(self):
        from tui.app import _cmd_profile
        app = _app()
        _cmd_profile(app, "")
        text = app._transcript.system[0]
        for name in model_profiles.SETTINGS:
            assert f"{name} = " in text
        assert "config.yaml" in text and "/research --models" in text

    def test_set_then_default_then_clear(self):
        from tui.app import _cmd_profile
        app = _app()
        _cmd_profile(app, "compaction_trigger_fraction 0.8")
        _cmd_profile(app, "show_limits_to_model on")
        assert model_profiles.profile_for(*PAIR) == {
            "compaction_trigger_fraction": 0.8, "show_limits_to_model": True}
        _cmd_profile(app, "show_limits_to_model default")
        assert model_profiles.profile_for(*PAIR) == {
            "compaction_trigger_fraction": 0.8}
        _cmd_profile(app, "clear")
        assert model_profiles.profile_for(*PAIR) == {}
        _cmd_profile(app, "clear")
        assert app._transcript.system[-1].startswith("No profile was set")
        assert not app._transcript.errors

    def test_an_unlisted_setting_is_an_error(self):
        from tui.app import _cmd_profile
        app = _app()
        _cmd_profile(app, "preset permissive")
        assert app._transcript.errors and \
            "not a profile setting" in app._transcript.errors[0]
        assert model_profiles.profile_for(*PAIR) == {}

    def test_a_wrong_shape_shows_the_usage(self):
        from tui.app import _cmd_profile
        app = _app()
        _cmd_profile(app, "show_limits_to_model")
        assert app._transcript.errors[0].startswith("Usage: /profile")

    def test_the_cli_names_it_as_tui_only(self):
        from core.commands import CLI, TUI, lookup
        spec = lookup("profile")
        assert spec.in_shell(TUI) and not spec.in_shell(CLI)
