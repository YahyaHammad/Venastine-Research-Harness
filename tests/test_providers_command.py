"""
test_providers_command.py

ROADMAP_v3 §125 (PE1-PE7): `/providers`, the TUI's editor for the provider
entries -- pick one to change or delete, or make a new one -- with no
restart.

EVERY FLOW RUNS TWICE, once on each place entries are kept since §124: the
encrypted store (the default), and the plaintext file AGENT_PROVIDERS_FILE
names. The editor writes through `credentials`, which chooses between them,
so a flow that worked on one and not the other is the defect these tests
exist to see.

Driven through the pilot. The picker and the form are dismissed the way a
person dismisses them -- keys, field values and buttons -- except where a
test is about what the app does with an answer rather than how the screen
builds one.

The fake keys are assembled at runtime from pieces, as test_connect.py's
are, so the secret scanner that gates every push has nothing to match and
no fingerprint needs adding for them.
"""

import json

import pytest

import credentials
import provider_store
from tests.conftest import settle

LOCAL_KEY = "-".join(("k", "local", "1"))
ANTHROPIC_KEY = "-".join(("k", "anthropic", "1"))
LOCAL_URL = "http://localhost:1234/v1"


def _entries():
    return {
        "ANTHROPIC": {"API_URL": "", "is_v1_compatible": False,
                      "supports_stream_usage": True},
        "LOCAL": {"API_URL": LOCAL_URL, "is_v1_compatible": True,
                  "supports_stream_usage": False},
    }


class _Roster:
    """The entries a test starts with, wherever this run keeps them."""

    def __init__(self, mode, path=None):
        self.mode = mode
        self.path = path

    def read(self) -> dict:
        if self.mode == "store":
            return provider_store.entries(with_keys=True)
        with open(self.path, encoding="utf-8") as f:
            return json.load(f)

    def location(self) -> str:
        return self.path if self.mode == "file" else "encrypted provider store"


@pytest.fixture(params=["store", "file"])
def roster(request, tmp_path, monkeypatch):
    keys = {"ANTHROPIC": ANTHROPIC_KEY, "LOCAL": LOCAL_KEY}
    if request.param == "store":
        monkeypatch.setattr(credentials, "LLM_PROVIDERS_FILE", None)
        provider_store.create()
        for name, fields in _entries().items():
            provider_store.put(name, fields, key=keys[name])
        return _Roster("store")
    path = tmp_path / "providers.json"
    # Written out of order, so it is the picker's sort that lists ANTHROPIC
    # first (the store answers in name order by itself).
    data = {name: {"API_KEY": keys[name], **fields}
            for name, fields in reversed(list(_entries().items()))}
    path.write_text(json.dumps(data), encoding="utf-8")
    monkeypatch.setattr(credentials, "LLM_PROVIDERS_FILE", str(path))
    return _Roster("file", str(path))


def _app(provider="ANTHROPIC"):
    from tui.app import VenastineApp

    return VenastineApp(provider, "test-model", {})


def _shown(widget) -> str:
    visual = widget.visual
    return getattr(visual, "plain", str(visual))


def _text(app) -> str:
    return app._transcript.as_text()


async def _open_picker(app, pilot):
    from tui.app import _cmd_providers
    from tui.screens import ProviderPickerScreen

    _cmd_providers(app, "")
    assert await settle(pilot, lambda: isinstance(app.screen,
                                                  ProviderPickerScreen))
    return app.screen


async def _open_form(app, pilot, chosen):
    from tui.screens import ProviderFormScreen

    picker = await _open_picker(app, pilot)
    picker.dismiss(chosen)
    assert await settle(pilot, lambda: isinstance(app.screen,
                                                  ProviderFormScreen))
    return app.screen


def _fill(form, **values):
    from textual.widgets import Checkbox, Input

    for field, value in values.items():
        widget = form.query_one(f"#provider-{field.replace('_', '-')}")
        if isinstance(widget, Input):
            widget.value = value
        else:
            assert isinstance(widget, Checkbox)
            widget.value = value


def _flag(form, flag, value):
    from textual.widgets import Checkbox

    form.query_one(f"#provider-flag-{flag}", Checkbox).value = value


async def _press(pilot, form, button):
    from textual.widgets import Button

    form.query_one(f"#provider-{button}", Button).press()
    await pilot.pause()


async def _save_and_wait(app, pilot, form, said):
    await _press(pilot, form, "save")
    assert await settle(pilot, lambda: said in _text(app)), _text(app)


# ---------------------------------------------------------------------------
# PE1: the picker
# ---------------------------------------------------------------------------

class TestThePicker:
    @pytest.mark.asyncio
    async def test_typing_the_command_opens_the_picker(self, roster):
        """The wiring: the command is bound, not merely defined."""
        from tui.screens import ProviderPickerScreen

        app = _app()
        async with app.run_test() as pilot:
            app.query_one("#prompt").value = "/providers"
            await pilot.press("enter")
            assert await settle(pilot, lambda: isinstance(
                app.screen, ProviderPickerScreen))

    @pytest.mark.asyncio
    async def test_each_row_says_where_and_whether_a_key_is_held(self, roster):
        """PE1. Never the key itself: a picker is on screen, and a screen is
        shared, recorded and photographed."""
        from textual.widgets import Label

        app = _app()
        async with app.run_test() as pilot:
            picker = await _open_picker(app, pilot)
            rows = [_shown(label) for label in picker.query(Label)
                    if label.id != "provider-picker-title"]
        assert rows == [
            "ANTHROPIC  --  its own SDK  --  key held",
            f"LOCAL  --  {LOCAL_URL}  --  key held",
            "+ New provider",
        ]
        assert not any(LOCAL_KEY in row or ANTHROPIC_KEY in row
                       for row in rows)

    @pytest.mark.asyncio
    async def test_a_provider_with_no_key_says_so(self, roster):
        credentials.update_provider("LOCAL", _entries()["LOCAL"], key="")
        from textual.widgets import Label

        app = _app()
        async with app.run_test() as pilot:
            picker = await _open_picker(app, pilot)
            rows = [_shown(label) for label in picker.query(Label)]
        assert f"LOCAL  --  {LOCAL_URL}  --  no key" in rows

    @pytest.mark.asyncio
    async def test_the_plan_says_it_signs_in(self, roster):
        """CHATGPT holds no key by design (CG4), so "no key" would read as a
        fault."""
        from textual.widgets import Label

        credentials.update_provider(
            "CHATGPT", {"API_URL": "", "is_v1_compatible": False}, key="")
        app = _app()
        async with app.run_test() as pilot:
            picker = await _open_picker(app, pilot)
            rows = [_shown(label) for label in picker.query(Label)]
        assert "CHATGPT  --  its own SDK  --  signs in, no key" in rows

    @pytest.mark.asyncio
    async def test_the_keys_choose_a_row(self, roster):
        """Down then Enter is the second row, LOCAL; the rows are sorted."""
        from tui.screens import ProviderFormScreen

        app = _app()
        async with app.run_test() as pilot:
            await _open_picker(app, pilot)
            await pilot.press("down", "enter")
            assert await settle(pilot, lambda: isinstance(
                app.screen, ProviderFormScreen))
            assert app.screen._name == "LOCAL"

    @pytest.mark.asyncio
    async def test_the_last_row_makes_a_new_provider(self, roster):
        from tui.screens import ProviderFormScreen

        app = _app()
        async with app.run_test() as pilot:
            await _open_picker(app, pilot)
            await pilot.press("down", "down", "enter")
            assert await settle(pilot, lambda: isinstance(
                app.screen, ProviderFormScreen))
            assert app.screen.is_new

    @pytest.mark.asyncio
    async def test_escape_changes_nothing(self, roster):
        before = roster.read()
        app = _app()
        async with app.run_test() as pilot:
            await _open_picker(app, pilot)
            await pilot.press("escape")
            assert await settle(
                pilot, lambda: "No provider changed." in _text(app))
        assert roster.read() == before


# ---------------------------------------------------------------------------
# PE2/PE3: creating one
# ---------------------------------------------------------------------------

class TestANewProvider:
    @pytest.mark.asyncio
    async def test_it_is_named_given_a_url_and_saved(self, roster):
        from tui.screens import NEW_PROVIDER

        app = _app()
        async with app.run_test() as pilot:
            form = await _open_form(app, pilot, NEW_PROVIDER)
            _fill(form, name="acme", url="https://llm.acme.example/v1",
                  key="k-acme-1")
            _flag(form, "echoes_reasoning", True)
            await _save_and_wait(app, pilot, form, "Saved ACME")
            text = _text(app)
        entry = roster.read()["ACME"]
        assert entry["API_URL"] == "https://llm.acme.example/v1"
        assert entry["API_KEY"] == "k-acme-1"
        assert entry["is_v1_compatible"] is True
        assert entry["echoes_reasoning"] is True
        assert entry["supports_stream_usage"] is False
        assert entry["accepts_images"] is False
        assert roster.location() in text
        assert "added at https://llm.acme.example/v1" in text
        assert "key set" in text
        assert "k-acme-1" not in text

    @pytest.mark.asyncio
    async def test_the_key_is_optional(self, roster):
        """A local server needs none (credentials.missing_key_message)."""
        from tui.screens import NEW_PROVIDER

        app = _app()
        async with app.run_test() as pilot:
            form = await _open_form(app, pilot, NEW_PROVIDER)
            _fill(form, name="lab", url="http://127.0.0.1:8080/v1")
            await _save_and_wait(app, pilot, form, "Saved LAB")
            text = _text(app)
        assert roster.read()["LAB"]["API_KEY"] == ""
        assert ": added at http://127.0.0.1:8080/v1. The next request" in text

    @pytest.mark.asyncio
    async def test_the_form_asks_for_a_name_a_url_and_a_key(self, roster):
        from tui.screens import NEW_PROVIDER

        app = _app()
        async with app.run_test() as pilot:
            form = await _open_form(app, pilot, NEW_PROVIDER)
            ids = {w.id for w in form.query("*") if w.id}
        assert {"provider-name", "provider-url", "provider-key",
                "provider-flag-supports_stream_usage",
                "provider-flag-echoes_reasoning",
                "provider-flag-accepts_images"} <= ids
        # Nothing is stored yet, so there is nothing to remove or delete.
        assert "provider-clear-key" not in ids
        assert "provider-delete" not in ids

    @pytest.mark.asyncio
    @pytest.mark.parametrize("name,url,refusal", [
        ("", "https://llm.acme.example/v1", "needs a name"),
        ("acme", "", "needs its base URL"),
        ("bad name!", "https://llm.acme.example/v1",
         "is not a usable provider name"),
        ("anthropic", "https://llm.acme.example/v1",
         "reserved for its own SDK"),
        ("acme", "http://llm.acme.example/v1", "is not an https URL"),
        ("acme", "ftp://llm.acme.example/v1", "is not an https URL"),
        ("local", "https://llm.acme.example/v1", "LOCAL is already configured"),
    ], ids=["no-name", "no-url", "bad-name", "native-name", "http-remote",
            "not-http", "duplicate"])
    async def test_a_refusal_keeps_the_form_open_and_says_why(
            self, roster, name, url, refusal):
        """PE7. The form stays, with what was typed in it, and the reason
        under it -- not closed with a line in the transcript and everything
        to type again."""
        from tui.screens import NEW_PROVIDER, ProviderFormScreen

        before = roster.read()
        app = _app()
        async with app.run_test() as pilot:
            form = await _open_form(app, pilot, NEW_PROVIDER)
            _fill(form, name=name, url=url, key="k-acme-1")
            await _press(pilot, form, "save")
            await pilot.pause()
            assert app.screen is form
            assert isinstance(app.screen, ProviderFormScreen)
            assert refusal in _shown(form.query_one("#provider-error"))
            assert form.query_one("#provider-url").value == url
        assert roster.read() == before

    @pytest.mark.asyncio
    async def test_enter_in_a_field_saves(self, roster):
        from tui.screens import NEW_PROVIDER

        app = _app()
        async with app.run_test() as pilot:
            form = await _open_form(app, pilot, NEW_PROVIDER)
            _fill(form, name="acme", url="https://llm.acme.example/v1")
            form.query_one("#provider-url").focus()
            await pilot.press("enter")
            assert await settle(pilot, lambda: "Saved ACME" in _text(app))
        assert "ACME" in roster.read()

    @pytest.mark.asyncio
    async def test_the_new_provider_is_usable_at_once(self, roster):
        """PE3: no restart. The next client is built from the new entry."""
        from core.client import api_initialization
        from tui.screens import NEW_PROVIDER

        app = _app()
        async with app.run_test() as pilot:
            form = await _open_form(app, pilot, NEW_PROVIDER)
            _fill(form, name="acme", url="https://llm.acme.example/v1",
                  key="k-acme-1")
            await _save_and_wait(app, pilot, form, "Saved ACME")
        # The suite's stub of the openai SDK keeps what it was built with.
        client = api_initialization("ACME")
        assert client.kwargs["base_url"] == "https://llm.acme.example/v1"
        assert client.api_key == "k-acme-1"


# ---------------------------------------------------------------------------
# PE2/PE3: editing one
# ---------------------------------------------------------------------------

class TestEditingAProvider:
    @pytest.mark.asyncio
    async def test_the_form_shows_the_entry_but_never_its_key(self, roster):
        from textual.widgets import Checkbox, Input

        app = _app()
        async with app.run_test() as pilot:
            form = await _open_form(app, pilot, "LOCAL")
            url = form.query_one("#provider-url", Input).value
            key = form.query_one("#provider-key", Input)
            stream = form.query_one("#provider-flag-supports_stream_usage",
                                    Checkbox).value
            labels = " ".join(_shown(w) for w in form.query("Label"))
            assert form.query("#provider-clear-key")
            assert form.query("#provider-delete")
        assert url == LOCAL_URL
        assert key.value == "" and key.password
        assert stream is False
        assert "leave empty to keep the stored one" in labels
        assert LOCAL_KEY not in labels

    @pytest.mark.asyncio
    async def test_a_flag_changed_keeps_the_key_and_the_url(self, roster):
        """An empty key field KEEPS the key: changing one flag must not
        also mean losing the key."""
        app = _app()
        async with app.run_test() as pilot:
            form = await _open_form(app, pilot, "LOCAL")
            _flag(form, "accepts_images", True)
            await _save_and_wait(app, pilot, form, "Saved LOCAL")
            text = _text(app)
        entry = roster.read()["LOCAL"]
        assert entry["API_KEY"] == LOCAL_KEY
        assert entry["API_URL"] == LOCAL_URL
        assert entry["accepts_images"] is True
        assert entry["is_v1_compatible"] is True
        assert ": accepts_images on. The next request" in text
        assert LOCAL_KEY not in text

    @pytest.mark.asyncio
    async def test_a_flag_turned_off_is_saved_off(self, roster):
        credentials.update_provider(
            "LOCAL", dict(_entries()["LOCAL"], echoes_reasoning=True))
        app = _app()
        async with app.run_test() as pilot:
            form = await _open_form(app, pilot, "LOCAL")
            _flag(form, "echoes_reasoning", False)
            await _save_and_wait(app, pilot, form, "echoes_reasoning off")
        assert roster.read()["LOCAL"]["echoes_reasoning"] is False

    @pytest.mark.asyncio
    async def test_a_typed_key_replaces_the_stored_one(self, roster):
        app = _app()
        async with app.run_test() as pilot:
            form = await _open_form(app, pilot, "LOCAL")
            _fill(form, key="  k-local-2  ")
            await _save_and_wait(app, pilot, form, "key replaced")
            text = _text(app)
        assert roster.read()["LOCAL"]["API_KEY"] == "k-local-2"
        assert "k-local-2" not in text and LOCAL_KEY not in text

    @pytest.mark.asyncio
    async def test_the_box_removes_the_stored_key(self, roster):
        app = _app()
        async with app.run_test() as pilot:
            form = await _open_form(app, pilot, "LOCAL")
            _fill(form, clear_key=True)
            await _save_and_wait(app, pilot, form, "key removed")
        entry = roster.read()["LOCAL"]
        assert entry["API_KEY"] == ""
        assert entry["API_URL"] == LOCAL_URL

    @pytest.mark.asyncio
    async def test_the_box_wins_over_a_typed_key(self, roster):
        """Both at once is ambiguous, and the safer reading is the one that
        stores no secret."""
        app = _app()
        async with app.run_test() as pilot:
            form = await _open_form(app, pilot, "LOCAL")
            _fill(form, key="k-local-2", clear_key=True)
            await _save_and_wait(app, pilot, form, "key removed")
        assert roster.read()["LOCAL"]["API_KEY"] == ""

    @pytest.mark.asyncio
    @pytest.mark.parametrize("typed", ["k-local\n-2", "k-local -2"],
                             ids=["line-break", "space"])
    async def test_a_key_with_whitespace_inside_keeps_the_form_open(
            self, roster, typed):
        """`clean_key`'s rule, as /connect applies it: whitespace inside a
        key makes every request a 401 far from the paste that caused it.
        Refused while the form is open (PE7), so nothing typed is lost."""
        app = _app()
        async with app.run_test() as pilot:
            form = await _open_form(app, pilot, "LOCAL")
            _fill(form, url="http://localhost:5678/v1", key=typed)
            await _press(pilot, form, "save")
            await pilot.pause()
            assert app.screen is form
            assert "is not a key" in _shown(form.query_one("#provider-error"))
            assert form.query_one("#provider-url").value \
                == "http://localhost:5678/v1"
            text = _text(app)
        entry = roster.read()["LOCAL"]
        assert entry["API_KEY"] == LOCAL_KEY
        assert entry["API_URL"] == LOCAL_URL
        assert "Saved LOCAL" not in text

    @pytest.mark.asyncio
    async def test_a_new_providers_key_answers_to_the_same_rule(self, roster):
        from tui.screens import NEW_PROVIDER

        app = _app()
        async with app.run_test() as pilot:
            form = await _open_form(app, pilot, NEW_PROVIDER)
            _fill(form, name="acme", url="https://llm.acme.example/v1",
                  key="k acme")
            await _press(pilot, form, "save")
            await pilot.pause()
            assert app.screen is form
            assert "is not a key" in _shown(form.query_one("#provider-error"))
        assert "ACME" not in roster.read()

    @pytest.mark.asyncio
    async def test_the_url_is_changed(self, roster):
        app = _app()
        async with app.run_test() as pilot:
            form = await _open_form(app, pilot, "LOCAL")
            _fill(form, url="http://localhost:5678/v1")
            await _save_and_wait(app, pilot, form,
                                 "URL now http://localhost:5678/v1")
        entry = roster.read()["LOCAL"]
        assert entry["API_URL"] == "http://localhost:5678/v1"
        assert entry["API_KEY"] == LOCAL_KEY

    @pytest.mark.asyncio
    @pytest.mark.parametrize("url,refusal", [
        ("", "cannot be empty"),
        ("http://llm.acme.example/v1", "is not an https URL"),
    ], ids=["empty", "http-remote"])
    async def test_a_bad_url_keeps_the_form_open(self, roster, url, refusal):
        """PE7: an edited URL answers to the rule it was added under."""
        before = roster.read()
        app = _app()
        async with app.run_test() as pilot:
            form = await _open_form(app, pilot, "LOCAL")
            _fill(form, url=url)
            await _press(pilot, form, "save")
            await pilot.pause()
            assert app.screen is form
            assert refusal in _shown(form.query_one("#provider-error"))
        assert roster.read() == before

    @pytest.mark.asyncio
    async def test_saving_nothing_new_says_so_and_keeps_every_flag(
            self, roster):
        """The boxes start as the entry has them: ANTHROPIC's
        supports_stream_usage is on, and a save that touches nothing keeps
        it on. Every box the form showed is written at its value, so a flag
        the entry left out is now stated, at the same meaning."""
        before = roster.read()["ANTHROPIC"]
        app = _app()
        async with app.run_test() as pilot:
            form = await _open_form(app, pilot, "ANTHROPIC")
            await _save_and_wait(app, pilot, form, "nothing changed")
        assert roster.read()["ANTHROPIC"] == dict(before, accepts_images=False)

    @pytest.mark.asyncio
    async def test_a_native_provider_has_no_url_or_echo_field(self, roster):
        """PE2. ANTHROPIC, GOOGLE and CHATGPT are routed by NAME
        (core/client.py) and speak their own wire, so a base URL or the
        OpenAI-compatible reasoning echo would be a field that does
        nothing."""
        app = _app()
        async with app.run_test() as pilot:
            form = await _open_form(app, pilot, "ANTHROPIC")
            ids = {w.id for w in form.query("*") if w.id}
            _flag(form, "supports_stream_usage", False)
            await _save_and_wait(app, pilot, form, "Saved ANTHROPIC")
        assert "provider-url" not in ids
        assert "provider-flag-echoes_reasoning" not in ids
        assert "provider-flag-accepts_images" in ids
        entry = roster.read()["ANTHROPIC"]
        assert entry["supports_stream_usage"] is False
        assert entry["API_KEY"] == ANTHROPIC_KEY
        assert entry["is_v1_compatible"] is False
        assert "echoes_reasoning" not in entry

    @pytest.mark.asyncio
    async def test_a_native_name_is_never_asked_a_url(self, roster):
        """Not even with the flag set by hand: the stream path picks
        GOOGLE's and ANTHROPIC's SDKs by name (core/client.py), so a URL or
        an echo on one would be a field that changes nothing."""
        credentials.update_provider(
            "GOOGLE", {"API_URL": "https://g.example/v1",
                       "is_v1_compatible": True})
        app = _app()
        async with app.run_test() as pilot:
            form = await _open_form(app, pilot, "GOOGLE")
            ids = {w.id for w in form.query("*") if w.id}
        assert "provider-url" not in ids
        assert "provider-flag-echoes_reasoning" not in ids

    @pytest.mark.asyncio
    async def test_the_next_request_uses_the_change(self, roster):
        """PE3, the reason for the command: no restart. The cached client is
        forgotten on save, so the next one is built from the new entry."""
        from core.client import api_initialization

        before = api_initialization("LOCAL")
        assert before.kwargs["base_url"] == LOCAL_URL
        app = _app()
        async with app.run_test() as pilot:
            form = await _open_form(app, pilot, "LOCAL")
            _fill(form, url="http://localhost:5678/v1", key="k-local-2")
            await _save_and_wait(app, pilot, form, "Saved LOCAL")
        after = api_initialization("LOCAL")
        assert after is not before
        assert after.kwargs["base_url"] == "http://localhost:5678/v1"
        assert after.api_key == "k-local-2"

    @pytest.mark.asyncio
    async def test_escape_in_the_form_changes_nothing(self, roster):
        before = roster.read()
        app = _app()
        async with app.run_test() as pilot:
            form = await _open_form(app, pilot, "LOCAL")
            _fill(form, url="http://localhost:5678/v1", key="k-local-2")
            await pilot.press("escape")
            assert await settle(
                pilot, lambda: "No provider changed." in _text(app))
        assert roster.read() == before

    @pytest.mark.asyncio
    async def test_cancel_changes_nothing(self, roster):
        before = roster.read()
        app = _app()
        async with app.run_test() as pilot:
            form = await _open_form(app, pilot, "LOCAL")
            _fill(form, key="k-local-2")
            await _press(pilot, form, "cancel")
            assert await settle(
                pilot, lambda: "No provider changed." in _text(app))
        assert roster.read() == before


# ---------------------------------------------------------------------------
# PE4: deleting one
# ---------------------------------------------------------------------------

class TestDeletingAProvider:
    @pytest.mark.asyncio
    async def test_delete_asks_then_removes_the_whole_entry(self, roster):
        from core.client import api_initialization
        from tui.screens import ConfirmScreen

        api_initialization("LOCAL")
        app = _app()
        async with app.run_test() as pilot:
            form = await _open_form(app, pilot, "LOCAL")
            await _press(pilot, form, "delete")
            assert await settle(pilot, lambda: isinstance(app.screen,
                                                          ConfirmScreen))
            app.screen.dismiss(True)
            assert await settle(pilot, lambda: "Deleted LOCAL" in _text(app))
            text = _text(app)
        assert "LOCAL" not in roster.read()
        assert "ANTHROPIC" in roster.read()
        assert LOCAL_KEY not in text
        # The cached client went with it.
        with pytest.raises(ValueError):
            api_initialization("LOCAL")

    @pytest.mark.asyncio
    async def test_declining_keeps_it(self, roster):
        from tui.screens import ConfirmScreen

        before = roster.read()
        app = _app()
        async with app.run_test() as pilot:
            form = await _open_form(app, pilot, "LOCAL")
            await _press(pilot, form, "delete")
            assert await settle(pilot, lambda: isinstance(app.screen,
                                                          ConfirmScreen))
            app.screen.dismiss(False)
            assert await settle(pilot, lambda: "LOCAL is kept." in _text(app))
        assert roster.read() == before

    @pytest.mark.asyncio
    async def test_the_provider_in_use_is_not_deleted(self, roster):
        """PE4. Deleting the provider this session is talking to would fail
        its next request with "unknown provider"; switching first is one
        command."""
        from tui.screens import ConfirmScreen

        app = _app("LOCAL")
        async with app.run_test() as pilot:
            form = await _open_form(app, pilot, "LOCAL")
            await _press(pilot, form, "delete")
            assert await settle(
                pilot, lambda: "this session's provider" in _text(app))
            assert not isinstance(app.screen, ConfirmScreen)
        assert "LOCAL" in roster.read()

    @pytest.mark.asyncio
    async def test_deleting_chatgpt_says_the_sign_in_stays(self, roster):
        credentials.update_provider(
            "CHATGPT", {"API_URL": "", "is_v1_compatible": False}, key="")
        from tui.screens import ConfirmScreen

        app = _app()
        async with app.run_test() as pilot:
            form = await _open_form(app, pilot, "CHATGPT")
            await _press(pilot, form, "delete")
            assert await settle(pilot, lambda: isinstance(app.screen,
                                                          ConfirmScreen))
            app.screen.dismiss(True)
            assert await settle(pilot, lambda: "Deleted CHATGPT" in _text(app))
            text = _text(app)
        assert "/disconnect chatgpt signs out" in text
        assert "CHATGPT" not in roster.read()


# ---------------------------------------------------------------------------
# PE5/PE6: what it refuses
# ---------------------------------------------------------------------------

class TestWhatItRefuses:
    @pytest.mark.asyncio
    async def test_arguments_are_refused(self, roster):
        from tui.app import _cmd_providers
        from tui.screens import ProviderPickerScreen

        app = _app()
        async with app.run_test() as pilot:
            _cmd_providers(app, "LOCAL")
            await pilot.pause()
            assert "Usage: /providers" in _text(app)
            assert not isinstance(app.screen, ProviderPickerScreen)

    @pytest.mark.asyncio
    async def test_the_shared_demo_edits_nothing(self, roster, monkeypatch):
        """PE5. A shared deployment keeps a connected key in this session's
        memory only (HD5) and writes none, so there is nothing to edit."""
        from security import hosted
        from tui.app import _cmd_providers
        from tui.screens import ProviderPickerScreen

        monkeypatch.setattr(hosted, "MODE", hosted.SHARED)
        app = _app()
        async with app.run_test() as pilot:
            _cmd_providers(app, "")
            await pilot.pause()
            assert "edits none" in _text(app)
            assert not isinstance(app.screen, ProviderPickerScreen)

    @pytest.mark.asyncio
    async def test_a_running_turn_refuses_it(self, roster):
        from tui.app import _cmd_providers
        from tui.screens import ProviderPickerScreen

        app = _app()
        async with app.run_test() as pilot:
            app._busy = True
            _cmd_providers(app, "")
            await pilot.pause()
            assert "Still working" in _text(app)
            assert not isinstance(app.screen, ProviderPickerScreen)
            app._busy = False

    @pytest.mark.asyncio
    async def test_a_session_only_provider_is_listed_not_edited(self, roster):
        """PE6. Its key is in memory only (HD5); a form that saved it would
        write it to disk."""
        from textual.widgets import Label

        from tui.screens import ProviderFormScreen

        credentials.set_session_provider(
            "TEMP", {"API_URL": "https://t.example/v1", "API_KEY": "k-temp",
                     "is_v1_compatible": True})
        app = _app()
        async with app.run_test() as pilot:
            picker = await _open_picker(app, pilot)
            rows = [_shown(label) for label in picker.query(Label)]
            picker.dismiss("TEMP")
            assert await settle(
                pilot, lambda: "connected for this session only" in _text(app))
            assert not isinstance(app.screen, ProviderFormScreen)
            text = _text(app)
        assert "TEMP  --  https://t.example/v1  --  this session only" in rows
        assert "/disconnect temp" in text
        assert "TEMP" not in roster.read()
        assert "k-temp" not in text

    def test_the_cli_names_the_tui(self):
        """TUI only, /connect's reason: the editor is a form."""
        from core.commands import CLI, TUI, absent_reason

        assert absent_reason("providers", CLI)
        assert "TUI" in absent_reason("providers", CLI)
        assert absent_reason("providers", TUI) is None


# ---------------------------------------------------------------------------
# §124: the store /providers writes
# ---------------------------------------------------------------------------

class TestTheFirstProvider:
    @pytest.mark.asyncio
    async def test_a_new_provider_with_no_store_yet_makes_one(
            self, monkeypatch):
        """§124 makes the store at the first write, asking nothing where a
        keystore answers, and /providers can be that first write."""
        from tui.screens import NEW_PROVIDER

        monkeypatch.setattr(credentials, "LLM_PROVIDERS_FILE", None)
        assert not provider_store.exists()
        app = _app()
        async with app.run_test() as pilot:
            form = await _open_form(app, pilot, NEW_PROVIDER)
            _fill(form, name="acme", url="https://llm.acme.example/v1",
                  key="k-acme-1")
            await _save_and_wait(app, pilot, form, "Saved ACME")
        assert provider_store.exists()
        assert provider_store.entries(with_keys=True)["ACME"]["API_KEY"] \
            == "k-acme-1"


# ---------------------------------------------------------------------------
# §124 KS5: a store that is not open this session
# ---------------------------------------------------------------------------

class TestALockedStore:
    @pytest.mark.asyncio
    async def test_it_lists_and_refuses_the_save_saying_why(self, monkeypatch):
        """A passphrase store nobody unlocked at launch still lists its
        providers (KS5), and a save says it could not be made rather than
        writing a row the store cannot read back."""
        from textual.widgets import Label

        monkeypatch.setattr(credentials, "LLM_PROVIDERS_FILE", None)
        monkeypatch.setattr(provider_store, "keystore_factory", lambda: None)
        provider_store.create("a long passphrase")
        provider_store.put("LOCAL", _entries()["LOCAL"], key=LOCAL_KEY)
        provider_store.close_all()

        app = _app()
        async with app.run_test() as pilot:
            picker = await _open_picker(app, pilot)
            rows = [_shown(label) for label in picker.query(Label)]
            picker.dismiss("LOCAL")
            from tui.screens import ProviderFormScreen
            assert await settle(pilot, lambda: isinstance(
                app.screen, ProviderFormScreen))
            form = app.screen
            _flag(form, "accepts_images", True)
            await _press(pilot, form, "save")
            assert await settle(pilot, lambda: "Could not save LOCAL"
                                in _text(app))
        assert f"LOCAL  --  {LOCAL_URL}  --  key held" in rows
        provider_store.open_store("a long passphrase")
        entry = provider_store.entries(with_keys=True)["LOCAL"]
        assert entry["API_KEY"] == LOCAL_KEY
        assert "accepts_images" not in entry


# ---------------------------------------------------------------------------
# PE3/PE4: the two writes, where they land
# ---------------------------------------------------------------------------

class TestTheWrites:
    def test_a_key_in_the_fields_is_not_a_key(self, roster):
        """The key goes in `key` or nowhere, so a caller handing a whole
        entry back cannot rewrite the key -- or, on the store, write one in
        the clear -- by accident."""
        credentials.update_provider(
            "LOCAL", dict(_entries()["LOCAL"], API_KEY="k-not-this"))
        assert roster.read()["LOCAL"]["API_KEY"] == LOCAL_KEY

    def test_a_session_only_entry_is_not_written_by_another_save(
            self, roster):
        """HD5. The save reads what is persisted, never the merged view."""
        credentials.set_session_provider(
            "TEMP", {"API_URL": "https://t.example/v1", "API_KEY": "k-temp",
                     "is_v1_compatible": True})
        credentials.update_provider("LOCAL", _entries()["LOCAL"])
        assert "TEMP" not in roster.read()

    def test_deleting_an_absent_entry_says_so_and_changes_nothing(
            self, roster):
        before = roster.read()
        assert credentials.delete_provider("NONESUCH") is False
        assert roster.read() == before

    def test_deleting_leaves_a_session_only_entry_alone(self, roster):
        """/disconnect is what drops one; it is not in either place."""
        credentials.set_session_provider(
            "TEMP", {"API_URL": "https://t.example/v1", "API_KEY": "k-temp",
                     "is_v1_compatible": True})
        assert credentials.delete_provider("TEMP") is False
        assert "TEMP" in credentials.session_provider_names()

    def test_a_new_entry_on_the_file_route_starts_with_url_and_key(
            self, tmp_path, monkeypatch):
        """The file keeps the shape providers.json.example shows."""
        path = tmp_path / "providers.json"
        monkeypatch.setattr(credentials, "LLM_PROVIDERS_FILE", str(path))
        credentials.update_provider(
            "ACME", {"is_v1_compatible": True,
                     "API_URL": "https://llm.acme.example/v1"}, key="k-acme")
        entry = json.loads(path.read_text(encoding="utf-8"))["ACME"]
        assert list(entry)[:2] == ["API_URL", "API_KEY"]
        assert entry["API_KEY"] == "k-acme"


# ---------------------------------------------------------------------------
# PE1/PE2: the layout, at the 80x24 floor
# ---------------------------------------------------------------------------

class TestTheLayout:
    @pytest.mark.asyncio
    async def test_the_last_row_of_a_long_list_can_be_reached(self):
        """Thirty providers: the list scrolls inside the dialog, so
        "+ New provider" is on screen when it is highlighted. Without the
        list's own bound the dialog's still holds the box on screen, and the
        rows below its edge are then clipped rather than scrolled to --
        measured: a 31-row list in 16 rows of dialog, nothing to scroll."""
        from textual.widgets import ListView

        from tui.screens import NEW_PROVIDER, ProviderPickerScreen

        rows = [(f"P{i:02d}", f"P{i:02d}  --  https://p{i}.example/v1  --  "
                              f"key held") for i in range(30)]
        chosen = []
        app = _app()
        async with app.run_test(size=(80, 24)) as pilot:
            app.push_screen(ProviderPickerScreen(rows), chosen.append)
            await pilot.pause()
            await pilot.press(*["down"] * 30)
            await pilot.pause()
            await pilot.pause()
            listing = app.screen.query_one("#provider-picker-list", ListView)
            dialog = app.screen.query_one("#provider-picker-dialog")
            shown = listing.highlighted_child.region
            assert listing.index == 30
            assert dialog.content_region.contains_region(shown), (
                shown, dialog.content_region)
            await pilot.press("enter")
            await pilot.pause()
        assert chosen == [NEW_PROVIDER]

    @pytest.mark.asyncio
    async def test_a_short_form_draws_a_short_dialog(self):
        """The fields' box reserves what they take, not its bound -- batch
        49's rule for every bounded box here. A fraction or a definite height
        would make every form the dialog's full cap, measured at 22 rows
        against the edit form's 18."""
        from tui.screens import ProviderFormScreen

        app = _app()
        async with app.run_test(size=(80, 24)) as pilot:
            app.push_screen(ProviderFormScreen(
                "LOCAL", {"API_URL": LOCAL_URL, "has_key": True,
                          "is_v1_compatible": True}), lambda _a: None)
            await pilot.pause()
            await pilot.pause()
            fields = app.screen.query_one("#provider-fields")
            dialog = app.screen.query_one("#permission-dialog")
            taken = sum(child.outer_size.height for child in fields.children)
            assert fields.region.height == taken
            assert dialog.outer_size.height < dialog.styles.max_height.value
