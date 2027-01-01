"""ROADMAP_v4 §178: the guided installer.

It opens by itself once and only where somebody can answer (GI1 to GI4), stays
out of the way when it fails (GI5), writes nothing until its last screen
(GI11), never shows or keeps a key anywhere but the store (GI13), and asks
about an update only when that has something worth asking (GI3). And `--set`,
which is the same write for a script (GI19).
"""

import json
import logging
import os
import shutil
import types

import pytest

import config_edit
import config_schema
import config_update
import credentials
from core import setup
from tests.conftest import settle
from tests.test_cli import (  # noqa: F401 -- fixtures, used by name below
    startup,
    tui_launch,
)
from tests.test_config_update import _read, _set_scalar, _write
from tui import preferences
from tui.app import VenastineApp, _cmd_model, _cmd_setup
from tui.screens import ConfirmScreen, SecretScreen
from tui.settings_screens import SettingEditor
from tui.setup_screens import (
    FULL_ROUTE,
    QUICK_ROUTE,
    ConnectScreen,
    FinishScreen,
    GroupScreen,
    ModelScreen,
    NoteScreen,
    SandboxScreen,
    UpdateScreen,
    WelcomeScreen,
)

KEY = "sk-typed-into-the-setup-0123456789"


@pytest.fixture
def box(tmp_path, monkeypatch):
    """An install with nothing set up: its own config.yaml, state, provider
    entries and setup record."""
    root = tmp_path / "package"
    root.mkdir()
    live = root / "config.yaml"
    shutil.copyfile(config_schema.CONFIG_PATH, live)
    monkeypatch.setattr(config_schema, "CONFIG_PATH", str(live))
    monkeypatch.setattr(config_update, "LIVE", str(live))
    monkeypatch.setattr(config_update, "CONFIG_HOME", str(tmp_path / "home"))
    monkeypatch.setattr(setup, "state_path",
                        lambda: str(tmp_path / "setup.json"))
    monkeypatch.setattr(setup, "check_key", lambda provider: setup.KeyCheck(
        True, f"{provider} accepted the key.", ("model-a", "model-b", "one")))
    monkeypatch.setattr(setup, "check_sandbox",
                        lambda: (False, "No container program answers."))
    providers = tmp_path / "providers.json"
    providers.write_text("{}", encoding="utf-8")
    monkeypatch.setattr(credentials, "LLM_PROVIDERS_FILE", str(providers))
    config_edit.forget_document()
    box = types.SimpleNamespace(root=root, live=live, providers=providers)
    box.bump = lambda version: (root / "package.json").write_text(
        json.dumps({"version": version}), encoding="utf-8")
    box.bump("0.4.0")
    box.run = lambda **kw: config_update.reconcile(live=str(live), **kw)
    yield box
    config_edit.forget_document()


@pytest.fixture
def restarted(monkeypatch):
    """What the app asked `main.py` to relaunch for, instead of leaving."""
    asked = []
    monkeypatch.setattr(VenastineApp, "restart_for_config",
                        lambda self, key: asked.append(key))
    return asked


def _connected(box, name="OPENAI"):
    box.providers.write_text(json.dumps({name: {
        "API_URL": "https://api.openai.com/v1", "API_KEY": "k",
        "is_v1_compatible": True}}), encoding="utf-8")


def _update(box, **changed):
    """A release whose shipped file has other values, over this install."""
    box.run(first_run=True)
    for name, value in changed.items():
        _set_scalar(str(box.live), name, value)
    box.bump("0.5.0")
    return box.run()


# ---------------------------------------------------------------------------
# ---- When it opens --------------------------------------------------------
# ---------------------------------------------------------------------------

class TestWhenItOpensByItself:

    def test_a_first_launch_with_no_provider(self, box):
        assert setup.opens_by_itself(True) == setup.FIRST

    def test_not_with_a_provider(self, box):
        _connected(box)
        assert setup.opens_by_itself(True) is None

    def test_not_with_a_server_of_your_own_that_needs_no_key(self, box):
        box.providers.write_text(json.dumps({"MINE": {
            "API_URL": "http://localhost:8000/v1", "API_KEY": "",
            "is_v1_compatible": True}}), encoding="utf-8")
        assert setup.opens_by_itself(True) is None

    def test_an_entry_that_lacks_its_key_is_not_a_provider(self, box):
        shutil.copyfile("providers.json.example", box.providers)
        assert setup.opens_by_itself(True) == setup.FIRST

    def test_not_without_a_terminal(self, box):
        assert setup.opens_by_itself(False) is None

    @pytest.mark.parametrize("variable", ["VENASTINE_HOSTED",
                                          "VENASTINE_SINGLE_USER"])
    def test_not_in_a_hosted_deployment(self, box, monkeypatch, variable):
        monkeypatch.setattr(setup.hosted, "is_hosted", lambda: True)
        assert setup.opens_by_itself(True) is None

    def test_not_in_a_checkout(self, box):
        (box.root / ".git").mkdir()
        assert setup.opens_by_itself(True) is None

    def test_not_once_it_was_closed(self, box):
        setup.record(setup.FINISHED)
        assert setup.opens_by_itself(True) is None

    def test_again_when_it_was_cut_off_after_the_key(self, box):
        """GI20. The key is saved, so a provider is set up; what is missing
        is the rest."""
        _connected(box)
        setup.record("note")
        setup.record("connect")
        assert setup.opens_by_itself(True) == setup.FIRST

    def test_not_while_the_store_with_the_keys_is_locked(
            self, box, monkeypatch):
        monkeypatch.setattr(credentials, "store_problem", lambda: "locked")
        assert setup.opens_by_itself(True) is None

    def test_anything_it_cannot_tell_keeps_it_closed(self, box, monkeypatch):
        def broken():
            raise RuntimeError("no")

        monkeypatch.setattr(setup, "provider_is_set_up", broken)
        assert setup.opens_by_itself(True) is None


class TestWhatAnUpdateBrought:
    """GI3 and GI16."""

    def test_an_everyday_default_that_moved(self, box):
        _connected(box)
        _update(box, max_steps=100)
        assert [(row.name, row.before, row.after) for row in
                setup.whats_new()] == [("max_steps", 250, 100)]
        assert setup.opens_by_itself(True) == setup.UPDATE

    def test_a_security_default_that_moved(self, box):
        _connected(box)
        _update(box, sandbox_run_as_user="true")
        (row,) = setup.whats_new()
        assert row.security

    def test_an_advanced_one_opens_nothing(self, box):
        _connected(box)
        _update(box, max_image_bytes=1000)
        assert config_update.last_changes()["defaults"]
        assert setup.whats_new() == []
        assert setup.opens_by_itself(True) is None

    def test_one_that_you_had_set_is_not_told(self, box):
        """Yours is kept, so nothing changed for you."""
        _connected(box)
        shipped = _read(box.live)
        box.run(first_run=True)
        _set_scalar(str(box.live), "max_steps", 77)
        config_update.mirror(live=str(box.live))
        _write(box.live, shipped)
        _set_scalar(str(box.live), "max_steps", 100)
        box.bump("0.5.0")
        box.run()
        assert config_edit.file_value("max_steps") == 77
        assert setup.whats_new() == []

    def test_a_setting_that_is_new(self, box):
        _connected(box)
        shipped = _read(box.live)
        _write(box.live, shipped.replace("\nmax_steps: 250\n", "\n", 1))
        box.run(first_run=True)
        _write(box.live, shipped)
        box.bump("0.5.0")
        report = box.run()
        (row,) = setup.whats_new()
        assert (row.name, row.added, row.after) == ("max_steps", True, 250)
        assert "max_steps" in "\n".join(
            config_update.Report(action="updated", restored=[("a", 1, False)],
                                 added=report.added).lines())

    def test_two_updates_nobody_looked_at_are_told_as_one(self, box):
        _connected(box)
        _update(box, max_steps=100)
        _set_scalar(str(box.live), "max_steps", 120)
        _set_scalar(str(box.live), "effort", "low")
        box.bump("0.6.0")
        config_edit.forget_document()
        box.run()
        changes = config_update.last_changes()
        assert (changes["from"], changes["to"]) == ("0.4.0", "0.6.0")
        assert sorted((row.name, row.before, row.after)
                      for row in setup.whats_new()) == [
            ("effort", "high", "low"), ("max_steps", 250, 120)]

    def test_a_damaged_record_is_no_menu(self, box):
        _connected(box)
        _update(box, max_steps=100)
        _write(os.path.join(config_update.state_dir(), "changes.json"),
               '{"from": 1')
        assert setup.opens_by_itself(True) is None


# ---------------------------------------------------------------------------
# ---- The draft ------------------------------------------------------------
# ---------------------------------------------------------------------------

class TestTheDraft:
    """GI11: several changes, one write."""

    def test_the_editor_s_readers_see_it_and_the_file_does_not(self, box):
        before = _read(box.live)
        draft = config_edit.Draft()
        draft.set("max_steps", 99)
        with draft.reading():
            assert config_edit.find("max_steps").in_file == 99
        assert config_edit.find("max_steps").in_file == 250
        assert _read(box.live) == before
        assert draft.differences() == [("max_steps", 250, 99)]
        assert draft.touches("max_steps") and not draft.touches("effort")

    def test_a_value_set_back_is_no_change(self, box):
        draft = config_edit.Draft()
        draft.set("max_steps", 99)
        draft.set("max_steps", 250)
        assert draft.differences() == [] and draft.write() is False

    def test_it_writes_them_together_and_keeps_every_comment(self, box):
        before = _read(box.live)
        draft = config_edit.Draft()
        draft.set("max_steps", 99)
        draft.set("tools.read", "ask")
        draft.set("sites.domains.mylab.org", 0.8)
        assert draft.write()
        after = _read(box.live)
        assert after.count("#") == before.count("#")
        assert config_edit.file_value("tools.read") == "ask"
        assert config_edit.file_value("max_steps") == 99

    def test_a_refused_value_leaves_it_as_it_was(self, box):
        draft = config_edit.Draft()
        draft.set("max_steps", 99)
        with pytest.raises(ValueError):
            draft.set("max_output_tokens", -5)
        assert draft.differences() == [("max_steps", 250, 99)]

    def test_an_edit_saved_meanwhile_is_kept(self, box):
        draft = config_edit.Draft()
        draft.set("max_steps", 99)
        _set_scalar(str(box.live), "effort", "low")
        assert draft.write()
        assert config_edit.file_value("effort") == "low"
        assert config_edit.file_value("max_steps") == 99

    def test_an_edit_of_the_same_setting_stops_it(self, box):
        draft = config_edit.Draft()
        draft.set("max_steps", 99)
        _set_scalar(str(box.live), "max_steps", 120)
        with pytest.raises(config_edit.KeyMoved):
            draft.write()
        assert config_edit.file_value("max_steps") == 120

    def test_a_preset_brings_its_settings(self, box):
        draft = config_edit.Draft()
        draft.set("preset", "hardened")
        draft.set("sandbox_run_as_user", False)
        assert draft.write()
        state = config_schema.preset_state(config_schema.read_document())
        assert state.differs == ("sandbox_run_as_user",)


# ---------------------------------------------------------------------------
# ---- Starting over, and from another install ------------------------------
# ---------------------------------------------------------------------------

class TestStartingOver:
    """GI17."""

    def test_the_shipped_file_is_back_and_yours_is_kept(self, box):
        shipped = _read(box.live)
        box.run(first_run=True)
        _set_scalar(str(box.live), "max_steps", 99)
        mine = _read(box.live)
        kept = config_update.reset()
        assert _read(box.live) == shipped
        assert _read(kept) == mine
        # The next launch must not take it for a reinstall.
        assert box.run().action == "mirrored"
        assert _read(box.live) == shipped

    def test_there_is_none_in_a_checkout(self, box):
        (box.root / ".git").mkdir()
        assert config_update.shipped_text() is None
        with pytest.raises(ValueError):
            config_update.reset()


class TestAnotherInstall:
    """GI18."""

    def _other(self, tmp_path, monkeypatch, **edits):
        live = tmp_path / "other" / "config.yaml"
        live.parent.mkdir()
        shutil.copyfile(os.path.join(os.path.dirname(__file__),
                                     "config_0_4_2.yaml"), live)
        (live.parent / "package.json").write_text(
            '{"version": "0.4.2"}', encoding="utf-8")
        state = config_update.state_dir(str(live))
        os.makedirs(state)
        shutil.copyfile(live, os.path.join(state, "shipped.yaml"))
        for name, value in edits.items():
            _set_scalar(str(live), name, value)
        shutil.copyfile(live, os.path.join(state, "yours.yaml"))
        _write(os.path.join(state, "version"), "0.4.2")
        config_update._record_install(str(live))
        return str(live.parent)

    def test_its_changes_are_offered_under_the_new_names(
            self, box, tmp_path, monkeypatch):
        folder = self._other(tmp_path, monkeypatch, max_tokens=20000,
                             allow_host_backend="true")
        assert config_update.other_installs() == [
            (os.path.realpath(folder), "0.4.2",
             {"max_output_tokens": 20000, "host_commands": "ask"})]

    @pytest.mark.asyncio
    @pytest.mark.parametrize("bring", [True, False])
    async def test_its_security_settings_need_their_own_yes(
            self, box, tmp_path, monkeypatch, restarted, bring):
        self._other(tmp_path, monkeypatch, max_tokens=20000,
                    allow_host_backend="true")
        _connected(box)
        app = _app()
        async with app.run_test(size=(80, 24)) as pilot:
            await _on(pilot, app, WelcomeScreen)
            await _pick(pilot, app, "install-0")
            question = await _on(pilot, app, ConfirmScreen)
            assert "host_commands: ask" in question._body
            assert "max_output_tokens" not in question._body
            question.dismiss(bring)
            await _on(pilot, app, FinishScreen)
            await _press(pilot, app, "next")
            assert await settle(pilot, lambda: restarted)
        assert config_edit.file_value("max_output_tokens") == 20000
        assert config_edit.file_value("host_commands") == (
            "ask" if bring else "disabled")

    def test_an_install_nobody_changed_is_not(self, box, tmp_path,
                                              monkeypatch):
        self._other(tmp_path, monkeypatch)
        assert config_update.other_installs() == []

    def test_a_list_that_points_out_of_the_folder_is_not_followed(self, box):
        base = config_update.state_base()
        os.makedirs(base)
        _write(os.path.join(base, "installs.json"),
               json.dumps({"/x": "../../elsewhere", "/y": 3}))
        assert config_update.other_installs() == []


# ---------------------------------------------------------------------------
# ---- The key check --------------------------------------------------------
# ---------------------------------------------------------------------------

class _Refused(Exception):
    def __init__(self, status):
        super().__init__(f"bad key {KEY}")
        self.status_code = status


class TestTheKeyCheck:
    """GI14."""

    def _asked(self, monkeypatch, provider, answer):
        def models():
            if isinstance(answer, Exception):
                raise answer
            return iter([types.SimpleNamespace(id=name) for name in answer])

        monkeypatch.setattr(
            "core.client.api_initialization",
            lambda name: types.SimpleNamespace(
                models=types.SimpleNamespace(list=models)))
        return setup.check_key(provider)

    def test_a_list_means_the_key_works(self, monkeypatch):
        check = self._asked(monkeypatch, "OPENAI", ["b", "a", "b"])
        assert check.works is True and check.models == ("a", "b")

    @pytest.mark.parametrize("status", [401, 403])
    def test_a_refusal_says_so_and_does_not_repeat_the_key(
            self, monkeypatch, status, caplog):
        with caplog.at_level(logging.DEBUG):
            check = self._asked(monkeypatch, "OPENAI", _Refused(status))
        assert check.works is False
        assert KEY not in check.says and KEY not in caplog.text

    @pytest.mark.parametrize("failure", [_Refused(404), _Refused(500),
                                         OSError("no network")])
    def test_anything_else_could_not_be_checked(self, monkeypatch, failure):
        assert self._asked(monkeypatch, "OPENAI", failure).works is None

    def test_a_list_that_anybody_gets_says_nothing_about_the_key(
            self, monkeypatch):
        check = self._asked(monkeypatch, "OPENROUTER", ["a"])
        assert check.works is None and check.models == ("a",)

    def test_a_plan_with_no_list_is_not_asked(self, monkeypatch):
        assert self._asked(monkeypatch, "CHATGPT",
                           AssertionError("asked")).works is None

    def test_a_list_that_never_ends_does(self, monkeypatch):
        import itertools

        endless = (f"m{index:06}" for index in itertools.count())
        monkeypatch.setattr(
            "core.client.api_initialization",
            lambda name: types.SimpleNamespace(models=types.SimpleNamespace(
                list=lambda: (types.SimpleNamespace(id=name)
                              for name in endless))))
        assert len(setup.check_key("OPENAI").models) == setup.MOST_MODELS


class TestTheSandboxCheck:
    """GI15."""

    def _with(self, monkeypatch, name, system="Linux", distro=""):
        from security import sandbox

        monkeypatch.setattr(sandbox, "runtime_status",
                            lambda: (name, "" if name else "none", False))
        monkeypatch.setattr(sandbox, "wsl_installed", lambda: distro)
        monkeypatch.setattr(setup.platform, "system", lambda: system)
        return setup.check_sandbox()

    def test_a_runtime_that_answers(self, monkeypatch):
        works, says = self._with(monkeypatch, "podman")
        assert works and "Podman" in says

    def test_with_none_it_never_offers_this_computer_s_own_shell(
            self, monkeypatch):
        works, says = self._with(monkeypatch, None)
        assert not works and "stay off" in says
        assert "host_commands" not in says and "fallback" not in says

    def test_wsl_on_windows_is_named_as_no_sandbox(self, monkeypatch):
        _works, says = self._with(monkeypatch, None, "Windows", "Ubuntu")
        assert "Ubuntu" in says and "not a sandbox" in says


# ---------------------------------------------------------------------------
# ---- On screen ------------------------------------------------------------
# ---------------------------------------------------------------------------

def _app(why="first"):
    return VenastineApp("ANTHROPIC", "test-model", {}, launch_setup=why)


async def _on(pilot, app, kind):
    assert await settle(pilot, lambda: isinstance(app.screen, kind)), \
        app.screen
    await pilot.pause()
    return app.screen


async def _pick(pilot, app, name):
    listing = app.screen.query_one("#setup-choices")
    listing.focus()
    listing.highlighted = next(
        index for index in range(listing.option_count)
        if listing.get_option_at_index(index).id == name)
    await pilot.press("enter")


async def _press(pilot, app, how):
    app.screen.query_one(f"#setup-{how}").press()
    await pilot.pause()


async def _to_the_model(pilot, app, route=QUICK_ROUTE):
    """The welcome, the note, and a key for OpenAI."""
    await _on(pilot, app, WelcomeScreen)
    await _pick(pilot, app, route)
    await _on(pilot, app, NoteScreen)
    await _press(pilot, app, "next")
    await _on(pilot, app, ConnectScreen)
    await _pick(pilot, app, "offer-openai")
    screen = await _on(pilot, app, SecretScreen)
    screen.query_one("#secret-value").value = KEY
    await pilot.press("enter")
    return await _on(pilot, app, ModelScreen)


async def _choose_model(pilot, app, name="model-b"):
    screen = await _on(pilot, app, ModelScreen)
    assert await settle(pilot, lambda: screen._models)
    screen.query_one("#setup-model").value = name
    screen.query_one("#setup-model").focus()
    await pilot.press("enter")


@pytest.mark.asyncio
class TestQuickSetup:

    async def test_a_key_and_a_model_and_one_write(
            self, box, restarted, caplog):
        before = _read(box.live)
        app = _app()
        with caplog.at_level(logging.DEBUG):
            async with app.run_test(size=(80, 24)) as pilot:
                await _to_the_model(pilot, app)
                # GI11: the key is saved, and nothing else is.
                assert json.loads(box.providers.read_text("utf-8"))[
                    "OPENAI"]["API_KEY"] == KEY
                await _choose_model(pilot, app)
                screen = await _on(pilot, app, FinishScreen)
                assert _read(box.live) == before
                said = "\n".join(screen.lines())
                assert "default_model" in said and "model-b" in said
                assert "Tools that are off: read," in said
                shown = "".join(
                    segment.text for strip in
                    screen._compositor.render_strips() for segment in strip)
                assert KEY not in shown
                await _press(pilot, app, "next")
                assert await settle(pilot, lambda: restarted)
        assert config_edit.file_value("default_provider") == "OPENAI"
        assert config_edit.file_value("default_model") == "model-b"
        assert setup.opens_by_itself(True) is None
        # GI13. Nowhere but the provider entries.
        assert KEY not in caplog.text
        for folder, _dirs, names in os.walk(box.root.parent):
            for name in names:
                path = os.path.join(folder, name)
                if path != str(box.providers):
                    assert KEY not in open(path, encoding="utf-8",
                                           errors="replace").read(), path

    async def test_it_continues_into_full_setup_after_the_model(
            self, box, restarted):
        app = _app()
        async with app.run_test(size=(80, 24)) as pilot:
            await _to_the_model(pilot, app)
            await _choose_model(pilot, app)
            await _on(pilot, app, FinishScreen)
            await _press(pilot, app, "full")
            screen = await _on(pilot, app, GroupScreen)
            assert screen._group == "Models"
            assert app.setup.draft.touches("default_model")

    async def test_a_part_of_a_name_goes_to_the_list(self, box, restarted):
        app = _app()
        async with app.run_test(size=(80, 24)) as pilot:
            screen = await _to_the_model(pilot, app)
            assert await settle(pilot, lambda: screen._models)
            field = screen.query_one("#setup-model")
            field.focus()
            await pilot.press(*"on")
            await pilot.press("enter")
            assert app.screen is screen
            await pilot.press("enter")
            await _on(pilot, app, FinishScreen)
            assert app.setup.model == "one"

    async def test_a_name_off_the_list_needs_continue(self, box, restarted):
        app = _app()
        async with app.run_test(size=(80, 24)) as pilot:
            screen = await _to_the_model(pilot, app)
            assert await settle(pilot, lambda: screen._models)
            screen.query_one("#setup-model").focus()
            await pilot.press(*"zz", "enter")
            assert app.screen is screen
            await _press(pilot, app, "next")
            await _on(pilot, app, FinishScreen)
            assert app.setup.model == "zz"


@pytest.mark.asyncio
class TestItNeverStopsALaunch:
    """GI5."""

    async def test_escape_on_any_screen_changes_nothing(
            self, box, restarted):
        """Every kind of screen, by walking Full setup and leaving at each."""
        _connected(box)
        before = _read(box.live)
        app = VenastineApp("OPENAI", "model-a", {})
        async with app.run_test(size=(80, 24)) as pilot:
            _cmd_setup(app, "")
            await _on(pilot, app, WelcomeScreen)
            owner = app.setup
            owner.draft.set("max_steps", 99)
            owner.start(FULL_ROUTE)
            total = len(owner._steps)
            assert total > 10
            kinds = set()
            for at in range(total):
                owner = app.setup
                owner._at = at
                owner._show_step()
                await pilot.pause()
                kinds.add(type(app.screen))
                await pilot.press("escape")
                assert await settle(pilot, lambda: app.setup is None), at
                assert _read(box.live) == before
                while len(app.screen_stack) > 1:
                    app.pop_screen()
                _cmd_setup(app, "")
                await _on(pilot, app, WelcomeScreen)
                app.setup.route = FULL_ROUTE
                app.setup._steps = app.setup.steps(FULL_ROUTE)
                if len(app.setup._steps) <= at + 1:
                    break
            assert {ConnectScreen, ModelScreen, GroupScreen,
                    SandboxScreen} <= kinds
        assert not restarted

    async def test_closing_says_so_and_it_does_not_come_back(
            self, box, restarted):
        app = _app()
        async with app.run_test(size=(80, 24)) as pilot:
            await _on(pilot, app, WelcomeScreen)
            await pilot.press("escape")
            assert await settle(pilot, lambda: len(app.screen_stack) == 1)
            assert app.setup is None
        assert setup.opens_by_itself(True) is None

    async def test_a_failure_inside_gives_the_app_back(
            self, box, restarted, monkeypatch, caplog):
        def broken(self):
            raise RuntimeError("a step that fails")

        monkeypatch.setattr(NoteScreen, "body", broken)
        app = _app()
        async with app.run_test(size=(80, 24)) as pilot:
            await _on(pilot, app, WelcomeScreen)
            await _pick(pilot, app, QUICK_ROUTE)
            assert await settle(pilot, lambda: app.setup is None)
            assert await settle(pilot, lambda: len(app.screen_stack) == 1)
            assert app.query_one("#prompt")
        assert "The setup failed" in caplog.text
        # Not again at the next launch, to fail the same way.
        assert setup.opens_by_itself(True) is None

    @pytest.mark.parametrize("module, name", [
        ("config_edit", "Draft"), ("core.connect", "connected_providers")])
    async def test_a_failure_opening_it_too(
            self, box, restarted, monkeypatch, module, name):
        def broken(*args, **kwargs):
            raise OSError("no")

        monkeypatch.setattr(f"{module}.{name}", broken)
        app = _app()
        async with app.run_test(size=(80, 24)) as pilot:
            await pilot.pause()
            assert len(app.screen_stack) == 1 and app.setup is None

    async def test_a_runtime_that_does_not_answer_can_be_passed(
            self, box, restarted, monkeypatch):
        import threading

        gate = threading.Event()
        monkeypatch.setattr(setup, "check_sandbox",
                            lambda: (gate.wait(20), "late"))
        _connected(box)
        app = VenastineApp("OPENAI", "model-a", {})
        async with app.run_test(size=(80, 24)) as pilot:
            _cmd_setup(app, "")
            await _on(pilot, app, WelcomeScreen)
            owner = app.setup
            setup.record("note")
            owner.start(FULL_ROUTE)
            owner._at = next(index for index, step in enumerate(owner._steps)
                             if step.name == "sandbox")
            owner._show_step()
            await _on(pilot, app, SandboxScreen)
            await _press(pilot, app, "next")
            await _on(pilot, app, GroupScreen)
            gate.set()

    async def test_a_setup_cut_off_after_the_key_goes_on_at_the_model(
            self, box, restarted):
        """GI20: the note and the key are not asked for twice."""
        _connected(box)
        setup.record("note")
        setup.record("connect")
        app = _app(setup.opens_by_itself(True))
        async with app.run_test(size=(80, 24)) as pilot:
            await _on(pilot, app, WelcomeScreen)
            await _pick(pilot, app, QUICK_ROUTE)
            await _on(pilot, app, ModelScreen)
            assert app.setup.provider == "OPENAI"


@pytest.mark.asyncio
class TestFullSetup:

    async def test_a_security_setting_asks_on_its_own_screen(
            self, box, restarted):
        """GI12. Asked where it is chosen, and still not written."""
        _connected(box)
        before = _read(box.live)
        app = VenastineApp("OPENAI", "model-a", {})
        async with app.run_test(size=(80, 24)) as pilot:
            _cmd_setup(app, "")
            await _on(pilot, app, WelcomeScreen)
            owner = app.setup
            setup.record("note")
            owner.start(FULL_ROUTE)
            owner._at = next(index for index, step in enumerate(owner._steps)
                             if step.name == "Shell and sandbox")
            owner._show_step()
            screen = await _on(pilot, app, GroupScreen)
            owner.host.edit(owner, "host_commands")
            editor = await _on(pilot, app, SettingEditor)
            editor.dismiss(("host_commands", "ask"))
            question = await _on(pilot, app, ConfirmScreen)
            assert "host_commands" in question._title
            question.dismiss(False)
            await pilot.pause()
            assert not owner.draft.touches("host_commands")
            owner.host.edit(owner, "host_commands")
            (await _on(pilot, app, SettingEditor)).dismiss(
                ("host_commands", "ask"))
            (await _on(pilot, app, ConfirmScreen)).dismiss(True)
            assert await settle(pilot, lambda: app.screen is screen)
            assert owner.draft.touches("host_commands")
            assert _read(box.live) == before
            await _press(pilot, app, "end")
            finish = await _on(pilot, app, FinishScreen)
            assert "host_commands: disabled → ask" in "\n".join(finish.lines())

    async def test_every_group_with_an_everyday_setting_has_a_screen(
            self, box):
        import config_catalog
        from tui.setup_screens import Setup

        owner = Setup(None, None)
        names = [step.name for step in owner.steps(FULL_ROUTE)]
        for group in config_catalog.GROUPS:
            if config_catalog.names(group, config_catalog.EVERYDAY):
                assert group in names
        assert "Display" in names
        assert names.index("sandbox") == names.index("Shell and sandbox") - 1


@pytest.mark.asyncio
class TestAfterAnUpdate:
    """GI3's four choices."""

    async def _menu(self, pilot, app):
        screen = await _on(pilot, app, UpdateScreen)
        return screen

    async def test_keep_as_is(self, box, restarted):
        _connected(box)
        _update(box, max_steps=100)
        before = _read(box.live)
        app = _app(setup.opens_by_itself(True))
        async with app.run_test(size=(80, 24)) as pilot:
            await self._menu(pilot, app)
            await _pick(pilot, app, "keep")
            assert await settle(pilot, lambda: app.setup is None)
        assert _read(box.live) == before and not restarted
        assert setup.opens_by_itself(True) is None

    async def test_review_what_is_new(self, box, restarted):
        _connected(box)
        setup.record("note")
        setup.record(setup.FINISHED)
        _update(box, max_steps=100)
        app = _app(setup.opens_by_itself(True))
        async with app.run_test(size=(80, 24)) as pilot:
            await self._menu(pilot, app)
            await _pick(pilot, app, "What's new")
            screen = await _on(pilot, app, GroupScreen)
            listing = screen.query_one("#settings-list")
            assert [listing.get_option_at_index(index).id
                    for index in range(listing.option_count)] == ["max_steps"]

    async def test_walk_through_everything(self, box, restarted):
        _connected(box)
        setup.record("note")
        setup.record(setup.FINISHED)
        _update(box, max_steps=100)
        app = _app(setup.opens_by_itself(True))
        async with app.run_test(size=(80, 24)) as pilot:
            await self._menu(pilot, app)
            await _pick(pilot, app, FULL_ROUTE)
            await _on(pilot, app, ConnectScreen)

    async def test_start_over_asks_and_names_the_security_settings(
            self, box, restarted):
        _connected(box)
        _update(box, max_steps=100)
        shipped = _read(box.live)
        _set_scalar(str(box.live), "allow_git_writes", "true")
        config_edit.forget_document()
        app = _app(setup.opens_by_itself(True))
        async with app.run_test(size=(80, 24)) as pilot:
            await self._menu(pilot, app)
            await _pick(pilot, app, "reset")
            question = await _on(pilot, app, ConfirmScreen)
            assert "allow_git_writes" in question._body
            question.dismiss(True)
            assert await settle(pilot, lambda: restarted)
        assert _read(box.live) == shipped


# ---------------------------------------------------------------------------
# ---- `--set` --------------------------------------------------------------
# ---------------------------------------------------------------------------

class TestSet:
    """GI19."""

    def _run(self, *pairs):
        import main

        return main.main([part for pair in pairs for part in ("--set", pair)])

    def test_it_writes_all_of_them(self, box, capsys):
        assert self._run("max_steps=99", "max_tokens = 20000",
                         "models.mine.context_window=64000") == 0
        assert config_edit.file_value("max_steps") == 99
        assert config_edit.file_value("max_output_tokens") == 20000
        assert "max_steps: 250 -> 99" in capsys.readouterr().out

    @pytest.mark.parametrize("bad", [
        "max_steps=lots", "no_such_setting=1", "max_steps", "=3",
        "host_commands=ask", "tools.shell=allowed", "preset=permissive",
        "ssh_host=box"])
    def test_one_bad_value_writes_none(self, box, capsys, bad):
        before = _read(box.live)
        assert self._run("max_output_tokens=20000", bad, "effort=low") == 2
        assert _read(box.live) == before
        assert "Nothing was written." in capsys.readouterr().err

    def test_a_security_setting_points_to_the_preset(self, box, capsys):
        self._run("allow_git_writes=true")
        assert "--preset" in capsys.readouterr().err

    def test_a_value_it_holds_already(self, box, capsys):
        assert self._run("max_steps=250") == 0
        assert "already" in capsys.readouterr().out

    def test_it_runs_by_itself(self, box):
        import main

        with pytest.raises(SystemExit) as caught:
            main.main(["--set", "max_steps=9", "--thread",
                       "6b1f1f0e-0000-4000-8000-000000000000"])
        assert caught.value.code == 2


class TestAPlainLaunchFirst:
    """A launch without `--tui` has no screen for the setup. It says so, and
    it doesn't count as having been through one."""

    @pytest.fixture
    def launched(self, box, tui_launch, monkeypatch):  # noqa: F811
        """`main.main`, with what the TUI was asked to open on."""
        import main

        monkeypatch.setattr(credentials, "LLM_PROVIDERS_FILE",
                            str(box.providers))
        monkeypatch.setattr(main, "_has_terminal", lambda: True)

        def launch(*argv):
            tui_launch.clear()
            main.main(list(argv))
            return tui_launch[0].get("setup") if tui_launch else "plain"

        return launch

    @pytest.mark.parametrize("argv", [
        [], ["--mode", "research", "q"], ["--trust-project"],
        ["--set", "max_steps=9"], ["--memories"], ["--doctor"],
        ["--thread", "6b1f1f0e-0000-4000-8000-000000000000"]],
        ids=lambda argv: argv[0] if argv else "chat")
    def test_the_next_tui_launch_still_offers_it(self, launched, argv):
        assert launched(*argv) == "plain"
        assert setup.steps_done() == set()
        assert launched("--tui") == setup.FIRST

    def test_ten_of_them_still_do_not_count(self, launched):
        for _ in range(10):
            launched()
        assert launched("--tui") == setup.FIRST

    def test_nor_does_an_update_that_came_on_one(self, box, launched):
        """The launch that merges an update writes the version it saw. That
        is a record of the merge, and the setup reads another."""
        launched()
        _update(box, max_steps=100)
        launched()
        assert launched("--tui") == setup.FIRST

    def test_the_menu_after_an_update_waits_for_a_tui_launch(
            self, box, launched):
        _connected(box)
        _update(box, max_steps=100)
        launched()
        box.run()
        launched()
        assert launched("--tui") == setup.UPDATE

    @pytest.mark.parametrize("argv", [[], ["--mode", "research", "q"]])
    def test_it_says_in_one_line_how_to_open_it(
            self, launched, capsys, argv):
        launched(*argv)
        lines = [line for line in capsys.readouterr().out.splitlines()
                 if "guided setup" in line]
        assert len(lines) == 1
        assert lines[0].startswith("[warning] ")
        assert "venastine --setup" in lines[0]

    def test_it_says_nothing_with_a_provider(self, box, launched, capsys):
        _connected(box)
        launched()
        assert "guided setup" not in capsys.readouterr().out

    def test_nor_beside_a_command_that_is_no_session(self, launched, capsys):
        launched("--memories")
        launched("--summary", "--thread",
                 "6b1f1f0e-0000-4000-8000-000000000000")
        launched("--tui")
        assert "guided setup" not in capsys.readouterr().out

    @pytest.mark.parametrize("name, value", [
        ("security.hosted.is_shared", True),
        ("credentials.store_problem", "locked")])
    def test_nor_where_it_would_be_no_help(self, box, monkeypatch, name,
                                           value):
        assert setup.plain_launch_line()
        monkeypatch.setattr(name, lambda: value)
        assert setup.plain_launch_line() == ""

    def test_a_failure_to_tell_is_silence(self, box, monkeypatch):
        def broken():
            raise RuntimeError("no")

        monkeypatch.setattr(setup, "provider_is_set_up", broken)
        assert setup.plain_launch_line() == ""


@pytest.mark.asyncio
class TestTheModelIsWhicheverWasChosenLast:
    """The setup and `/model` write one remembered field."""

    #: What a launch resolves with no flag and no settings.json: the pair in
    #: config.yaml, which the remembered one outranks in the TUI.
    def _next_launch(self):
        app = VenastineApp(config_edit.file_value("default_provider"),
                           config_edit.file_value("default_model"), {})
        return app.provider_name, app.model

    def _two(self, box):
        entry = {"API_URL": "https://api.example/v1", "API_KEY": "k",
                 "is_v1_compatible": True}
        box.providers.write_text(json.dumps(
            {"OPENAI": entry, "DEEPSEEK": entry, "ANTHROPIC": entry}),
            encoding="utf-8")

    async def _by_model(self, *pair):
        app = VenastineApp("OPENAI", "model-a", {})
        async with app.run_test(size=(80, 24)) as pilot:
            _cmd_model(app, " ".join(pair))
            await pilot.pause()

    async def _by_setup(self, name, app=None, provider="keep"):
        """Quick setup, with a provider that is connected already."""
        app = app or VenastineApp("OPENAI", "model-a", {})
        setup.record("note")
        async with app.run_test(size=(80, 24)) as pilot:
            _cmd_setup(app, "")
            await _on(pilot, app, WelcomeScreen)
            await _pick(pilot, app, QUICK_ROUTE)
            await _on(pilot, app, ConnectScreen)
            await _pick(pilot, app, provider)
            screen = await _on(pilot, app, ModelScreen)
            assert await settle(pilot, lambda: screen._models)
            screen.query_one("#setup-model").value = name
            await _press(pilot, app, "next")
            await _on(pilot, app, FinishScreen)
            await _press(pilot, app, "next")
            assert await settle(pilot, lambda: app.setup is None)
        return app

    async def test_setup_then_model(self, box, restarted):
        self._two(box)
        await self._by_setup("model-b")
        assert self._next_launch() == ("OPENAI", "model-b")
        await self._by_model("DEEPSEEK", "deep")
        assert self._next_launch() == ("DEEPSEEK", "deep")
        # The line-based CLI reads no remembered pair: the setup's is there.
        assert config_edit.file_value("default_model") == "model-b"

    async def test_model_then_setup(self, box, restarted):
        self._two(box)
        await self._by_model("DEEPSEEK", "deep")
        # The app itself starts on that one, so the setup turns to the other.
        app = await self._by_setup("model-b", provider="use-OPENAI")
        assert app.provider_name == "DEEPSEEK"
        assert self._next_launch() == ("OPENAI", "model-b")

    async def test_model_then_a_setup_that_picks_the_unchanged_default(
            self, box, restarted):
        """Nothing in config.yaml changes, so the field alone can say it."""
        self._two(box)
        default = (config_edit.file_value("default_provider"),
                   config_edit.file_value("default_model"))
        await self._by_model("DEEPSEEK", "deep")
        assert self._next_launch() == ("DEEPSEEK", "deep")
        before = _read(box.live)
        app = await self._by_setup(
            default[1], VenastineApp(*default, {}, cli_pinned=True))
        assert _read(box.live) == before
        assert not app._cli_pinned
        assert self._next_launch() == default

    async def test_what_settings_json_names_does_not_win_over_it(
            self, box, restarted):
        self._two(box)
        named = {"default_provider": "DEEPSEEK", "default_model": "team"}
        await self._by_setup(
            "model-b", VenastineApp("OPENAI", "x", dict(named),
                                    cli_pinned=True))
        app = VenastineApp("DEEPSEEK", "team", named)
        assert (app.provider_name, app.model) == ("OPENAI", "model-b")

    async def test_a_setup_that_asks_for_no_model_remembers_none(
            self, box, restarted):
        """A review of an update, on a launch whose model came from a flag:
        that model was for this launch."""
        self._two(box)
        setup.record("note")
        setup.record(setup.FINISHED)
        _update(box, max_steps=100)
        app = VenastineApp("DEEPSEEK", "for-now", {}, cli_pinned=True,
                           launch_setup=setup.UPDATE)
        async with app.run_test(size=(80, 24)) as pilot:
            await _on(pilot, app, UpdateScreen)
            await _pick(pilot, app, "What's new")
            await _on(pilot, app, GroupScreen)
            app.setup.draft.set("max_steps", 50)
            await _press(pilot, app, "next")
            await _on(pilot, app, FinishScreen)
            await _press(pilot, app, "next")
            assert await settle(pilot, lambda: restarted)
        assert preferences.load_model() is None
        assert app._cli_pinned


class TestTheFlag:
    """GI2."""

    def test_the_command_is_off_in_a_shared_demo(self, box, monkeypatch):
        said = []
        monkeypatch.setattr("tui.app.hosted.is_shared", lambda: True)
        app = types.SimpleNamespace(setup=None, _transcript=types
                                    .SimpleNamespace(write_error=said.append))
        _cmd_setup(app, "")
        assert app.setup is None and "shared demo" in said[0]

    def test_it_needs_a_terminal(self, box, monkeypatch, capsys):
        import main

        monkeypatch.setattr(main, "_has_terminal", lambda: False)
        with pytest.raises(SystemExit) as caught:
            main.main(["--setup"])
        assert caught.value.code == 2
        assert "--set" in capsys.readouterr().err

    def test_a_relaunch_does_not_open_it_again(self):
        import main

        argv = main.relaunch_argv(
            config_edit.RestartRequest(key="your setup"),
            ["main.py", "--setup", "--tui"])
        assert "--setup" not in argv and "--tui" in argv
