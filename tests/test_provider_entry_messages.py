"""Batch 329: what the harness prints about provider entries says where they are.

ROADMAP_v3 §124 moved provider entries into the encrypted per-user store, and
a plaintext file is used only when AGENT_PROVIDERS_FILE names one. Batch 328
brought the README and config.yaml's comments up to that; this batch does the
same for the sentences the harness itself prints, which still sent a reader
to `providers.json` -- a file that, under the store, does not exist, and that
the launch deletes once it has imported it.

Each message is driven twice, once per route: with no file named it must name
the store and its path, and with AGENT_PROVIDERS_FILE naming a file it must
name THAT file. The file is called `keys.json` here, so a message that still
spells `providers.json` cannot pass by coincidence. The census at the end
holds every production string to the same rule, so a new message cannot
bring the old name back.

THE SUITE'S DEFAULT IS THE FILE ROUTE, which is why `store_route` below is
autouse: `isolate_provider_check` points every test at a keyed copy of the
checkout's providers.json, which CI makes from the example. Every test here
starts on the store instead -- `isolate_provider_store`'s throwaway store,
keyed by a keystore in memory -- and `file_route` moves it back.
"""

import json
import logging
from types import SimpleNamespace

import pytest

import config
import credentials
import provider_store
from core import connect
from core import decision_classifier as dc
from tests.conftest import (
    FakeMemory,
    make_model_response,
    make_stream_sequence,
)

#: A name that is not a provider anyone ships, for the classifier's entry.
CREDENTIAL = "CLASSIFIER"


@pytest.fixture(autouse=True)
def store_route(isolate_provider_check, isolate_provider_store, monkeypatch):
    """No file named: entries are in the encrypted store, as on a launch
    with AGENT_PROVIDERS_FILE unset. Names both conftest fixtures so it runs
    after them, whatever order autouse fixtures are set up in."""
    monkeypatch.setattr(credentials, "LLM_PROVIDERS_FILE", None)


def _store_location() -> str:
    """`credentials.location()` under the store route, checked to BE that
    route first: a test that silently ran on the file route would prove
    nothing about the store."""
    assert credentials.using_store(), "store_route did not take effect"
    where = credentials.location()
    assert where == (f"the encrypted provider store "
                     f"({provider_store.store_path()})")
    return where


@pytest.fixture
def file_route(store_route, tmp_path, monkeypatch):
    """AGENT_PROVIDERS_FILE naming `keys.json`, the way a user's variable
    does: `using_store()` reads the attribute. Returns a writer for its
    entries and the path."""
    path = tmp_path / "keys.json"

    def write(entries: dict) -> str:
        path.write_text(json.dumps(entries), encoding="utf-8")
        return str(path)

    write({})
    monkeypatch.setattr(credentials, "LLM_PROVIDERS_FILE", str(path))
    assert not credentials.using_store()
    assert credentials.location() == str(path)
    return SimpleNamespace(path=str(path), write=write)


@pytest.fixture
def locked_store():
    """A passphrase store that exists and is not open this session (KS5):
    the store route's way for a write to fail. `_require_store` reaches
    `open_store()` with no passphrase, which raises StoreLocked."""
    provider_store.create(passphrase="a passphrase for a test",
                          use_keystore=False)
    provider_store.close_all()
    assert provider_store.exists() and not provider_store.is_open()


def _put(name: str, key: str = "k-test", **fields) -> None:
    """One entry in whichever place entries are kept now."""
    fields.setdefault("API_URL", "http://127.0.0.1:9/v1")
    credentials.update_provider(name, fields, key=key)


def _classifier_settings(credential: str = CREDENTIAL) -> dc.Settings:
    return dc.Settings(style=dc.STYLE_SYSTEMONE, url="http://127.0.0.1:9",
                       model="m", credential=credential, timeout_s=1.0,
                       on_fail=dc.ON_FAIL_ASK,
                       thresholds=tuple((name, 0.5)
                                        for name in dc.METRIC_NAMES))


# ===========================================================================
# ---- /classifier, and the classifier's own refusals (ROADMAP_v3 §56) -------
# ===========================================================================

class TestTheClassifierSaysWhereItsKeyIs:

    @staticmethod
    def _key_line(monkeypatch) -> str:
        """The line `/classifier` prints about the key, from the real
        `status_lines` under a posture that has the classifier configured."""
        from security import posture

        monkeypatch.setattr(posture, "current", lambda: SimpleNamespace(
            shell_approval_mode="classified",
            shell_classifier=_classifier_settings()))
        lines = dc.status_lines()
        assert not [line for line in lines if "providers.json" in line]
        (line,) = [line for line in lines if "the key in" in line]
        return line

    def test_the_status_line_names_the_store(self, monkeypatch):
        _put(CREDENTIAL)
        where = _store_location()

        line = self._key_line(monkeypatch)

        assert line.endswith(f", the key in the {CREDENTIAL!r} entry in "
                             f"{where}."), line

    def test_a_missing_key_is_said_against_the_store(self, monkeypatch):
        _put(CREDENTIAL, key="")
        where = _store_location()

        line = self._key_line(monkeypatch)

        assert line.endswith(f", the key in the {CREDENTIAL!r} entry in "
                             f"{where} -- MISSING: that entry has no "
                             f"API_KEY."), line

    def test_the_status_line_names_the_file(self, monkeypatch, file_route):
        file_route.write({CREDENTIAL: {"API_URL": "", "API_KEY": "k-test"}})

        line = self._key_line(monkeypatch)

        assert line.endswith(f", the key in the {CREDENTIAL!r} entry in "
                             f"{file_route.path}."), line

    def test_an_entry_that_is_not_there_is_refused_naming_the_store(
            self, tmp_path):
        where = _store_location()

        verdict = dc.classify("ls", str(tmp_path),
                              _classifier_settings("ABSENT"))

        assert verdict.outcome == dc.ERROR
        # Bounded like every reason the classifier gives (MAX_DETAIL_CHARS);
        # the name and the store come first, so they survive the bound.
        assert verdict.error == dc._clean(
            f"shell_classifier_credential names 'ABSENT', which is not an "
            f"entry in {where}")
        assert "'ABSENT'" in verdict.error
        assert "the encrypted provider store" in verdict.error

    def test_an_entry_with_no_key_is_refused_naming_the_store(self, tmp_path):
        _put(CREDENTIAL, key="")
        where = _store_location()

        verdict = dc.classify("ls", str(tmp_path), _classifier_settings())

        assert verdict.outcome == dc.ERROR
        assert verdict.error == dc._clean(
            f"the {CREDENTIAL!r} entry in {where} has no API_KEY")
        assert "the encrypted provider store" in verdict.error

    def test_the_refusals_name_the_file(self, tmp_path, file_route):
        file_route.write({CREDENTIAL: {"API_URL": "", "API_KEY": ""}})

        absent = dc.classify("ls", str(tmp_path),
                             _classifier_settings("ABSENT"))
        keyless = dc.classify("ls", str(tmp_path), _classifier_settings())

        assert absent.error == dc._clean(
            f"shell_classifier_credential names 'ABSENT', which is not an "
            f"entry in {file_route.path}")
        assert keyless.error == dc._clean(
            f"the {CREDENTIAL!r} entry in {file_route.path} has no API_KEY")

    def test_the_config_confirmation_names_a_provider_entry(self):
        """`/config shell_classifier_credential`'s AUTHORITY line. Route-
        neutral on purpose: it is a fixed sentence, and "a provider entry"
        is true under both routes, as batch 328 worded the README."""
        import config_edit

        said = " ".join(config_edit.explain("shell_classifier_credential"))

        assert ("This decides which provider entry's key is sent to the "
                "shell classifier's URL") in said
        assert "providers.json" not in said


# ===========================================================================
# ---- /model (both shells, core/connect.py) ---------------------------------
# ===========================================================================

class TestModelSaysWhereAKeyGoes:

    @pytest.fixture(autouse=True)
    def _plan_signed_out(self, mocker):
        mocker.patch("core.chatgpt_auth.status",
                     return_value=SimpleNamespace(signed_in=False))

    def test_no_key_anywhere_names_the_commands_that_write_the_store(self):
        _store_location()

        assert connect.configured_providers({}) == (
            "none (add a key with /providers or /connect in the TUI)")

    def test_no_key_anywhere_names_the_file(self, file_route):
        assert connect.configured_providers({}) == (
            f"none (add a key to {file_route.path}, or with /connect in the "
            f"TUI)")

    def test_a_provider_with_a_key_is_listed_as_before(self):
        assert connect.configured_providers(
            {"ONE": {"API_KEY": "k"}, "TWO": {"API_KEY": ""}}) == "ONE"


class TestRecordingTheChatgptEntrySaysWhereItFailed:
    """§83 (CG20): CHATGPT's keyless entry is written when a sign-in ends,
    and by `/model CHATGPT` for a sign-in made before it existed. Under the
    store a store that is not open (KS5) fails that write with a
    StoreError, which neither caller caught until batch 329: the sentence
    naming where the entry could not be recorded was never shown there."""

    @pytest.fixture(autouse=True)
    def _plan_signed_in(self, mocker):
        mocker.patch("core.chatgpt_auth.status",
                     return_value=SimpleNamespace(signed_in=True))

    def test_model_chatgpt_names_the_store_it_could_not_write(
            self, locked_store):
        where = _store_location()

        provider, model, providers, error = connect.model_switch(
            "CHATGPT some-model", "OPENAI")

        assert (provider, model, providers) == (None, None, None)
        assert error.startswith(f"Could not record CHATGPT in {where}: "), error
        assert "providers.json" not in error

    def test_model_chatgpt_names_the_file_it_could_not_write(
            self, file_route, mocker):
        mocker.patch("credentials._write_provider_data",
                     side_effect=OSError("no space left on device"))

        *_, error = connect.model_switch("CHATGPT some-model", "OPENAI")

        assert error == (f"Could not record CHATGPT in {file_route.path}: "
                         f"no space left on device")

    def test_the_sign_in_names_the_store_it_could_not_write(
            self, locked_store):
        from tui.app import _finish_chatgpt

        where = _store_location()
        errors = []
        app = SimpleNamespace(
            _transcript=SimpleNamespace(write_error=errors.append))

        _finish_chatgpt(app, None)

        (error,) = errors
        assert error.startswith(
            f"Signed in, but could not record CHATGPT in {where}: "), error
        assert "providers.json" not in error

    def test_the_sign_in_names_the_file_it_could_not_write(
            self, file_route, mocker):
        from tui.app import _finish_chatgpt

        mocker.patch("credentials._write_provider_data",
                     side_effect=OSError("no space left on device"))
        errors = []
        app = SimpleNamespace(
            _transcript=SimpleNamespace(write_error=errors.append))

        _finish_chatgpt(app, None)

        assert errors == [f"Signed in, but could not record CHATGPT in "
                          f"{file_route.path}: no space left on device"]


# ===========================================================================
# ---- The TUI's remembered provider (§43, RM3) -------------------------------
# ===========================================================================

class TestARememberedProviderThatIsGoneSaysWhereItLooked:

    @staticmethod
    def _start(mocker, caplog):
        from tui.app import VenastineApp

        mocker.patch("tui.app.preferences.load_model", return_value={
            "provider": "GONE", "model": "m-old",
            "settings_provider": None, "settings_model": None})
        app = SimpleNamespace(_cli_pinned=False, _settings={},
                              provider_name="ONE", model="m-now")
        caplog.set_level(logging.WARNING, logger="tui.app")

        pair = VenastineApp._startup_model(app)

        assert pair == ("ONE", "m-now")
        (record,) = [r for r in caplog.records
                     if "Remembered provider" in r.getMessage()]
        return record.getMessage()

    def test_it_names_the_store(self, mocker, caplog):
        _put("ONE")
        where = _store_location()

        assert self._start(mocker, caplog) == (
            f"Remembered provider 'GONE' is not in {where}; starting on "
            f"ONE | m-now instead.")

    def test_it_names_the_file(self, mocker, caplog, file_route):
        file_route.write({"ONE": {"API_URL": "", "API_KEY": "k"}})

        assert self._start(mocker, caplog) == (
            f"Remembered provider 'GONE' is not in {file_route.path}; "
            f"starting on ONE | m-now instead.")


# ===========================================================================
# ---- The loop's flag hints: echoes_reasoning (§95 RO7), accepts_images (§81)
# ===========================================================================

def _run(provider: str = "TESTV1"):
    from core.loop import RunAgentLoop

    return list(RunAgentLoop._run(
        memory=FakeMemory(), system_prompt="ignored", provider_name=provider,
        model="m", context=None, max_steps=10, max_total_tokens=None))


@pytest.fixture
def loop(mocker):
    """The real loop under a scripted provider; the provider's ENTRY is
    real, read from wherever entries are kept, and only the client and the
    stream are stood in for."""
    mocker.patch("core.loop.api_initialization", return_value=object())
    from tools.registry import registry
    mocker.patch.object(registry, "dispatch", return_value={"result": "12:00"})

    def script(*responses):
        mocker.patch("core.loop.call_model_stream",
                     side_effect=make_stream_sequence(*responses))
    return script


def _reasoning_only():
    response = make_model_response(text="")
    response.thinking = {"provider": "TESTV1", "model": "m", "blocks": [
        {"type": "reasoning_content", "text": "I will read the file."}]}
    return response


def _warning(caplog, needle: str) -> str:
    (record,) = [r for r in caplog.records
                 if r.name == "core.loop" and needle in r.getMessage()]
    return record.getMessage()


class TestTheLoopSaysWhereAFlagIsSet:

    def test_the_echo_hint_names_the_store_and_the_command(
            self, loop, caplog):
        _put("TESTV1", is_v1_compatible=True)
        where = _store_location()
        loop(_reasoning_only(), make_model_response(text="Noon."))
        caplog.set_level(logging.WARNING, logger="core.loop")

        _run()

        said = _warning(caplog, "echoes_reasoning")
        assert said.endswith(
            f"if this one does, turn on echoes_reasoning for TESTV1 in "
            f"{where} with /providers in the TUI."), said
        assert "providers.json" not in said

    def test_the_echo_hint_names_the_file(self, loop, caplog, file_route):
        file_route.write({"TESTV1": {"API_URL": "", "API_KEY": "k",
                                     "is_v1_compatible": True}})
        loop(_reasoning_only(), make_model_response(text="Noon."))
        caplog.set_level(logging.WARNING, logger="core.loop")

        _run()

        assert _warning(caplog, "echoes_reasoning").endswith(
            f"if this one does, set \"echoes_reasoning\": true for TESTV1 in "
            f"{file_route.path}.")

    @staticmethod
    def _enable_view_image(monkeypatch):
        """`view_image` ships disabled, and a disabled tool is not reported
        as hidden (test_image_input.py), so the warning needs it on."""
        import dataclasses

        real = config.ToolPermissions
        monkeypatch.setattr(config, "ToolPermissions",
                            lambda: dataclasses.replace(real(),
                                                        view_image=True))

    def test_the_image_notice_names_the_store(self, loop, caplog,
                                              monkeypatch):
        self._enable_view_image(monkeypatch)
        _put("TESTV1", is_v1_compatible=True)
        where = _store_location()
        loop(make_model_response(text="Noon."))
        caplog.set_level(logging.WARNING, logger="core.loop")

        _run()

        said = _warning(caplog, "Not advertising view_image")
        assert (f"(provider TESTV1 is not marked `accepts_images` in {where}, "
                f"or this is a research pass)") in said, said
        assert "providers.json" not in said

    def test_the_image_notice_names_the_file(self, loop, caplog, monkeypatch,
                                             file_route):
        self._enable_view_image(monkeypatch)
        file_route.write({"TESTV1": {"API_URL": "", "API_KEY": "k"}})
        loop(make_model_response(text="Noon."))
        caplog.set_level(logging.WARNING, logger="core.loop")

        _run()

        assert (f"(provider TESTV1 is not marked `accepts_images` in "
                f"{file_route.path}, or this is a research pass)") in (
            _warning(caplog, "Not advertising view_image"))


# ===========================================================================
# ---- view_image's refusal (§81, IM6) ---------------------------------------
# ===========================================================================

class TestViewImageSaysWhereItsFlagIs:
    """The backstop for a call the model makes without being offered the
    tool. Its text reaches the model and both transcripts."""

    @staticmethod
    def _refusal() -> str:
        from tools.builtin.file_ops import view_image_run

        return view_image_run({"path": "chart.png"}, parent_run=None)["error"]

    def test_it_names_the_store(self):
        where = _store_location()

        assert self._refusal() == (
            f"view_image is not available in this run: either the provider "
            f"is not marked `accepts_images` in {where}, or this is a "
            f"research pass, which does not take images.")

    def test_it_names_the_file(self, file_route):
        assert self._refusal() == (
            f"view_image is not available in this run: either the provider "
            f"is not marked `accepts_images` in {file_route.path}, or this "
            f"is a research pass, which does not take images.")


# ===========================================================================
# ---- The census ------------------------------------------------------------
# ===========================================================================

def _names_providers_json(text: str) -> bool:
    """Whether a string sends a reader to `providers.json`.

    Two spellings are not that. The bare filename is a path being built --
    the supervisor's session file, the name the launch imports from, the
    names the workspace walk refuses -- and `providers.json.example` is the
    template a person copies, which exists whichever route is in use."""
    if text == credentials.LEGACY_FILE_NAME:
        return False
    return "providers.json" in text.replace("providers.json.example", "")


class TestNoMessageSendsAReaderToProvidersJson:
    """Every production string a person or the model reads -- log formats,
    exceptions, transcript lines, tool results, the f-string pieces among
    them, but not docstrings -- read the way test_config_edit.py's
    `TestWhatAPersonReadsNamesConfigYaml` reads them, so the two censuses
    agree about what a message is. Under the store there is no
    `providers.json`; `credentials.location()` says where entries are."""

    def test_the_predicate_tells_a_message_from_a_file_name(self):
        """The control: the probe catches what it is for, and passes the
        two spellings that are not that."""
        assert _names_providers_json("the key in providers.json's ")
        assert _names_providers_json("Could not record CHATGPT in "
                                     "providers.json: ")
        assert not _names_providers_json("providers.json")
        assert not _names_providers_json(
            "with AGENT_PROVIDERS_FILE -- copy providers.json.example.")

    def test_no_production_string_names_providers_json(self):
        from tests import test_config_edit

        literals = list(
            test_config_edit.TestWhatAPersonReadsNamesConfigYaml._literals())
        assert any(text == credentials.LEGACY_FILE_NAME
                   for _rel, _line, text in literals), (
            "the census read no bare file name at all -- is it reading the "
            "production modules?")

        named = [f"{rel}:{line}: {text[:70]!r}"
                 for rel, line, text in literals if _names_providers_json(text)]

        assert not named, (
            "these strings send a reader to providers.json, which does not "
            "exist under the encrypted store (ROADMAP_v3 §124) -- say "
            "credentials.location() instead:\n  " + "\n  ".join(named))
