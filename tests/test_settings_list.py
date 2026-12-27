"""ROADMAP_v4 §177 (CV15 to CV20): every setting can be found, understood and
changed in `/config`, without its name and without opening config.yaml.

The walk is the rule the section rests on: each setting is in one group, has a
line that says what it does, is found by a search for that line, and opens an
editor. Then the list and the editors, driven at 80 columns.
"""

import shutil

import pytest

import config_catalog
import config_edit
import config_schema
from core.reasoning import confidence_scoring, source_scoring
from tests.conftest import settle
from tui.app import VenastineApp, _cmd_config
from tui.settings_screens import ADDABLE, SettingEditor, SettingsScreen

NAMES = list(config_schema.HarnessConfig.model_fields)


@pytest.fixture
def config_file(tmp_path, monkeypatch):
    """A copy of config.yaml that the tests may write."""
    target = tmp_path / "config.yaml"
    shutil.copyfile(config_schema.CONFIG_PATH, target)
    monkeypatch.setattr(config_schema, "CONFIG_PATH", str(target))
    config_edit.forget_document()
    yield target
    config_edit.forget_document()


def _set(name, typed):
    """What `/config <name> <typed>` writes."""
    row = config_edit.find(name)
    proposal = config_edit.propose(name, config_edit.parse_value(row, typed))
    config_edit.write(proposal.text, proposal.newline, expected=proposal.base)
    return proposal


class TestEverySettingHasAPlace:

    def test_the_catalog_and_the_schema_and_the_file_are_one_list(self):
        assert list(config_catalog.SETTINGS) == NAMES
        assert list(config_schema.read_document()) == NAMES

    def test_every_group_has_settings_and_they_are_together_in_the_file(self):
        seen = [config_catalog.SETTINGS[name].group for name in NAMES]
        order = [group for index, group in enumerate(seen)
                 if not index or group != seen[index - 1]]
        assert order == list(config_catalog.GROUPS)

    def test_the_everyday_settings_come_first_in_each_group(self):
        for group in config_catalog.GROUPS:
            levels = [config_catalog.SETTINGS[name].level
                      for name in config_catalog.names(group)]
            assert levels == sorted(levels, reverse=True), group

    def test_a_summary_is_one_plain_line_that_fits(self):
        for name in NAMES:
            summary = config_catalog.SETTINGS[name].summary
            assert summary and summary[0].isupper(), name
            assert summary[-1] != "." and len(summary) <= 90, name

    def test_a_search_for_what_it_does_finds_it(self):
        for name in NAMES:
            assert name in [row.name for row in config_edit.search(
                config_catalog.SETTINGS[name].summary)], name

    @pytest.mark.parametrize("old, name", [
        ("max_tokens", "max_output_tokens"),
        ("allow_insecure_sandbox_fallback", "host_fallback"),
        ("domain_authority_suffixes", "sites"),
        ("tool_approvals", "tools")])
    def test_a_search_for_an_old_name_finds_the_new_one(self, old, name):
        assert name in [row.name for row in config_edit.search(old)]

    def test_every_setting_can_be_changed_there(self):
        """With a field or a list of its answers, or as a table, which opens
        its entries or shows them together."""
        for name in NAMES:
            row = config_edit.find(name)
            if name in ("tools", *config_schema.OPEN_TABLES):
                assert name == "tools" or name in ADDABLE
                continue
            assert row.settable or (row.kind == "table" and row.in_file), name
            editor = SettingEditor(row, [], lambda key, value: "")
            ids = {button.id for button in editor._buttons()}
            assert "setting-save" in ids or row.choices, name


class TestTheKeysThatWereOnlyInSettingsJson:
    """CV13. They ship at what the code used, so moving them into config.yaml
    changed nothing."""

    def test_the_confidence_values_are_the_code_s(self):
        cfg = config_schema.current()
        cs = confidence_scoring
        assert cfg.confidence_grounding_weight_factor == \
            cs.GROUNDING_WEIGHT_FACTOR
        assert cfg.confidence_critic_weight_factor == cs.CRITIC_WEIGHT_FACTOR
        assert cfg.confidence_assumption_flag_penalty == \
            cs.ASSUMPTION_FLAG_PENALTY
        assert cfg.confidence_non_factual_score_cap == \
            cs.NON_FACTUAL_SCORE_CAP
        assert cfg.confidence_source_quality_floor == cs.SOURCE_QUALITY_FLOOR
        assert cfg.confidence_authority_full_credit == \
            cs.AUTHORITY_FULL_CREDIT
        assert {**cfg.confidence_grounding_weights.model_dump(),
                None: 0.0} == cs.GROUNDING_WEIGHTS
        assert cfg.confidence_tier_thresholds.model_dump() == {
            name: value for value, name in cs.TIER_THRESHOLDS
            if name in ("HIGH", "MEDIUM", "LOW")}

    def test_the_source_windows_are_the_code_s(self):
        cfg = config_schema.current()
        assert (cfg.source_window_chars, cfg.source_max_windows,
                cfg.source_claim_min_chars, cfg.source_top_k) == (
            source_scoring.WINDOW_CHARS, source_scoring.MAX_WINDOWS,
            source_scoring.CLAIM_MIN_CHARS, source_scoring.TOP_K)


class TestAListIsEditedInPlace:
    """CV20. Every comment outside the entries stays, whichever one goes."""

    @pytest.mark.parametrize("at", [0, 5, -1])
    def test_taking_out_the_first_a_middle_and_the_last(self, config_file, at):
        before = config_file.read_text(encoding="utf-8")
        entry = config_edit.file_value("read_only_commands")[at]
        _set("read_only_commands", f"remove {entry}")
        after = config_file.read_text(encoding="utf-8")
        assert entry not in config_edit.file_value("read_only_commands")
        assert after.count("#") == before.count("#")
        gone = set(before.split("\n")) - set(after.split("\n"))
        assert len(gone) <= 1, gone

    def test_adding_one(self, config_file):
        before = config_file.read_text(encoding="utf-8")
        _set("network_allowed_commands", "add uv")
        after = config_file.read_text(encoding="utf-8")
        assert config_edit.file_value("network_allowed_commands")[-1] == "uv"
        assert len(after.split("\n")) == len(before.split("\n")) + 1
        assert after.count("#") == before.count("#")

    def test_a_website_and_a_model_of_your_own(self, config_file):
        _set("sites.domains.mylab.org", "0.8")
        _set("models.my-model.context_window", "64000")
        cfg = config_schema.load(path=str(config_file))
        assert config_schema.site_scores(cfg) == {"mylab.org": 0.8}
        assert config_schema.effective_facts(cfg)[
            "model_context_windows"]["my-model"] == 64000
        assert _set("sites.domains.mylab.org", "remove")
        assert config_edit.file_value("sites")["domains"] == {}


# ---------------------------------------------------------------------------
# ---- On screen ------------------------------------------------------------
# ---------------------------------------------------------------------------

def _options(app) -> list:
    listing = app.screen.query_one("#settings-list")
    return [listing.get_option_at_index(index)
            for index in range(listing.option_count)]


def _drawn(app) -> str:
    return "\n".join(str(option.prompt) for option in _options(app))


async def _opened(pilot, app):
    _cmd_config(app, "")
    assert await settle(pilot, lambda: isinstance(app.screen, SettingsScreen))
    await pilot.pause()


async def _searched(pilot, app, text):
    box = app.screen.query_one("#settings-search")
    box.focus()
    box.value = text
    await pilot.pause()


@pytest.mark.asyncio
class TestTheListAtEightyColumns:

    async def test_it_opens_on_the_everyday_settings_in_their_groups(self):
        app = VenastineApp("ANTHROPIC", "test-model", {})
        async with app.run_test(size=(80, 24)) as pilot:
            await _opened(pilot, app)
            drawn = _drawn(app)
            everyday = [name for name in NAMES if config_catalog.SETTINGS[
                name].level == config_catalog.EVERYDAY]
            shown = [option.id for option in _options(app) if option.id]
            assert shown[:len(everyday)] == everyday
            assert f"Show all {len(NAMES)} settings" in drawn
            assert "/plugin config" in drawn

    async def test_showing_all_shows_every_one(self):
        app = VenastineApp("ANTHROPIC", "test-model", {})
        async with app.run_test(size=(80, 24)) as pilot:
            await _opened(pilot, app)
            listing = app.screen.query_one("#settings-list")
            at = next(index for index, option in enumerate(_options(app))
                      if "Show all" in str(option.prompt))
            listing.focus()
            listing.highlighted = at
            await pilot.press("enter")
            await pilot.pause()
            assert [option.id for option in _options(app)
                    if option.id in NAMES] == NAMES

    async def test_a_search_looks_through_all_of_them_and_says_advanced(self):
        app = VenastineApp("ANTHROPIC", "test-model", {})
        async with app.run_test(size=(80, 24)) as pilot:
            await _opened(pilot, app)
            await _searched(pilot, app, "largest image")
            assert "max_image_bytes" in _drawn(app)
            assert "advanced" in _drawn(app)
            await _searched(pilot, app, "nothing has this")
            assert "Nothing matches." in _drawn(app)

    async def test_a_setting_of_every_shape_opens_its_editor(self):
        """One of each, since opening 176 takes half a minute. That each has
        an editor at all is `test_every_setting_can_be_changed_there`'s."""
        shapes = {}
        for row in config_edit.catalogue():
            if "." not in row.name:
                shapes.setdefault((row.kind, bool(row.choices), row.nullable,
                                   row.settable), row.name)
        assert {"scalar", "pair", "words", "ordered", "table"} <= {
            shape[0] for shape in shapes}
        app = VenastineApp("ANTHROPIC", "test-model", {})
        async with app.run_test(size=(80, 24)) as pilot:
            await _opened(pilot, app)
            screen = app.screen
            listing = screen.query_one("#settings-list")
            screen._everything = True
            screen.refresh_rows()
            for name in (*shapes.values(), "tools", "models", "sites"):
                listing.highlighted = next(
                    index for index, option in enumerate(_options(app))
                    if option.id == name)
                listing.action_select()
                assert await settle(pilot, lambda: app.screen is not screen), \
                    name
                top = app.screen
                if isinstance(top, SettingEditor):
                    assert top._row.name == name
                    assert (top.query("#setting-save")
                            or top.query("#setting-choices")), name
                else:
                    assert isinstance(top, SettingsScreen), name
                    assert top._inside == name
                top.dismiss(None if isinstance(top, SettingEditor) else [])
                assert await settle(pilot, lambda: app.screen is screen), name

    async def test_a_value_is_written_and_a_restart_is_asked_about_once(
            self, config_file):
        app = VenastineApp("ANTHROPIC", "test-model", {})
        async with app.run_test(size=(80, 24)) as pilot:
            await _opened(pilot, app)
            screen = app.screen
            for name, value in (("max_output_tokens", "20000"),
                                ("max_steps", "100")):
                await _searched(pilot, app, name)
                await pilot.press("down", "enter")
                assert await settle(
                    pilot, lambda: isinstance(app.screen, SettingEditor))
                app.screen.query_one("#setting-value").value = value
                app.screen.query_one("#setting-save").press()
                assert await settle(pilot, lambda: app.screen is screen)
                assert f"now {value}" in str(
                    screen.query_one("#settings-notice").render())
            assert config_edit.file_value("max_output_tokens") == 20000
            assert config_edit.file_value("max_steps") == 100
            await pilot.press("escape")
            assert await settle(
                pilot, lambda: getattr(app.screen, "_title", "")
                == "Restart now?")
            await pilot.press("escape")
            assert await settle(pilot, lambda: len(app.screen_stack) == 1)

    async def test_a_refused_value_says_why_and_keeps_what_was_typed(
            self, config_file):
        before = config_file.read_text(encoding="utf-8")
        app = VenastineApp("ANTHROPIC", "test-model", {})
        async with app.run_test(size=(80, 24)) as pilot:
            await _opened(pilot, app)
            await _searched(pilot, app, "max_output_tokens")
            await pilot.press("down", "enter")
            assert await settle(
                pilot, lambda: isinstance(app.screen, SettingEditor))
            field = app.screen.query_one("#setting-value")
            field.value = "-5"
            app.screen.query_one("#setting-save").press()
            await pilot.pause()
            assert isinstance(app.screen, SettingEditor)
            assert "greater than 0" in str(
                app.screen.query_one("#setting-error").render())
            assert field.value == "-5"
        assert config_file.read_text(encoding="utf-8") == before

    async def test_a_setting_that_decides_what_the_harness_may_do_still_asks(
            self, config_file):
        app = VenastineApp("ANTHROPIC", "test-model", {})
        async with app.run_test(size=(80, 24)) as pilot:
            await _opened(pilot, app)
            screen = app.screen
            await _searched(pilot, app, "host_commands")
            await pilot.press("down", "enter")
            assert await settle(
                pilot, lambda: isinstance(app.screen, SettingEditor))
            choices = app.screen.query_one("#setting-choices")
            choices.highlighted = next(
                index for index in range(choices.option_count)
                if choices.get_option_at_index(index).id == "allowed")
            choices.focus()
            await pilot.press("enter")
            assert await settle(
                pilot, lambda: getattr(app.screen, "_title", "")
                == "Change host_commands?")
            assert config_edit.file_value("host_commands") == "disabled"
            await pilot.press("escape")
            assert await settle(pilot, lambda: app.screen is screen)
            assert config_edit.file_value("host_commands") == "disabled"

    async def test_a_website_is_added_from_the_list(self, config_file):
        app = VenastineApp("ANTHROPIC", "test-model", {})
        async with app.run_test(size=(80, 24)) as pilot:
            await _opened(pilot, app)
            await _searched(pilot, app, "sites")
            await pilot.press("down", "enter")
            assert await settle(
                pilot, lambda: getattr(app.screen, "_inside", "") == "sites")
            await pilot.pause()
            inside = app.screen
            listing = inside.query_one("#settings-list")
            listing.focus()
            listing.highlighted = next(
                index for index, option in enumerate(_options(app))
                if str(option.prompt) == "Add a website")
            await pilot.press("enter")
            assert await settle(
                pilot, lambda: isinstance(app.screen, SettingEditor))
            app.screen.query_one("#setting-name").value = "mylab.org"
            app.screen.query_one("#setting-value").value = "0.8"
            app.screen.query_one("#setting-save").press()
            assert await settle(pilot, lambda: app.screen is inside)
            await pilot.pause()
            assert "sites.domains.mylab.org" in _drawn(app)
        assert config_edit.file_value("sites")["domains"] == {
            "mylab.org": 0.8}
