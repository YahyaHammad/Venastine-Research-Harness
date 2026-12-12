"""
test_ssh_menu.py

ROADMAP_v3 §149, batch 341 (ST1, ST3, ST4, ST8, ST19-ST26): `/ssh`, the TUI's
menu of saved SSH targets -- a picker, one form per target holding its
address, settings and secrets, `/ssh use NAME`, and the sidebar line and the
launch line that name where SSH commands go.

What the owner asked §149 for: one place where a target's details are set
together, the secrets kept encrypted and named by nobody, and several targets
switched between. The flows are driven through the pilot, the way a person
answers them -- fields, buttons, the master passphrase prompt -- except where
a test is about what the app does with an answer rather than how the screen
builds one.

No network: nothing here runs `ssh`. The secrets store is a throwaway file per
test, and the passwords are made-up strings.
"""

import base64
import dataclasses
import hashlib
import os

import pytest

import ssh_targets
from security import hosted, sandbox, secrets
from tests.conftest import save_ssh_target, set_posture, settle

HOST = "build.example.invalid"
PORT = 2222
USER = "agent"
FOLDER = "/home/agent/work"
KEY_LINE = ("[build.example.invalid]:2222 ssh-ed25519 "
            "AAAAC3NzaC1lZDI1NTE5AAAAIBrp9674VRsuSNyu4Pwz3XphVg4rHD+BU0k1xLTPhT8G")
#: What `ssh-keyscan` prints: a comment, then the key.
KEYSCAN = f"# {HOST}:{PORT} SSH-2.0-OpenSSH_9.6\n{KEY_LINE}\n"
#: `ssh-keygen -lf` on KEY_LINE (OpenSSH for Windows 9.5p2, measured).
FINGERPRINT = "SHA256:o84DVKnyFYgwI0TsIJArX4A9V9UJpAfn5hjy29FrEw8"
#: `ssh-keygen -H` on KEY_LINE, measured: the host field hashed.
HASHED_LINE = ("|1|3eRhSLCIeWrxKetm8bOICb/Kmd4=|RGF0PqC7tysoh5z43nuh2m2H+EU= "
               + KEY_LINE.split(" ", 1)[1])
MASTER = "a master passphrase"
LOGIN = "the-login-password"
KEYPASS = "the-key-passphrase"
SUDO = "the-sudo-password"


def _target(**over) -> ssh_targets.Target:
    """`box`, complete, with nothing stored -- `save_ssh_target`'s state."""
    fields = dict(name="box", host=HOST, user=USER, port=PORT,
                  remote_workspace=FOLDER, host_key=KEY_LINE,
                  stored=(False, False, False))
    fields.update(over)
    return ssh_targets.Target(**fields)


def _activate(target=None) -> ssh_targets.Target:
    """Save *target* (`box` by default) and make it the active one."""
    target = target or _target()
    return save_ssh_target(**{field.name: getattr(target, field.name)
                              for field in dataclasses.fields(target)})


def _saved(name="box"):
    return ssh_targets.load().get(name)


@pytest.fixture
def store(tmp_path, monkeypatch):
    """A secrets store of this test's own, made and then LOCKED, as every
    launch begins."""
    monkeypatch.setenv("AGENT_SECRETS_FILE", str(tmp_path / "secrets.json"))
    secrets.lock()
    secrets.create(MASTER)
    secrets.lock()
    yield secrets
    secrets.lock()


@pytest.fixture
def no_store(tmp_path, monkeypatch):
    """No secrets file at all."""
    monkeypatch.setenv("AGENT_SECRETS_FILE", str(tmp_path / "secrets.json"))
    secrets.lock()
    yield
    secrets.lock()


def _held() -> list:
    """The store's entry names, opening it for the look and locking again
    if it was locked."""
    was_open = secrets.is_unlocked()
    if not was_open:
        secrets.unlock(MASTER)
    try:
        return secrets.names()
    finally:
        if not was_open:
            secrets.lock()


def _value(name: str) -> bytes:
    secrets.unlock(MASTER)
    try:
        held = secrets.get(name)
        return held.reveal() if held is not None else b""
    finally:
        secrets.lock()


# ===========================================================================
class TestWhatTheFormSaves:
    """ST22, ST23: `ssh_targets.form_problem`, which the form and the CLI's
    later `--ssh` share."""

    def test_a_complete_target_has_nothing_against_it(self):
        assert ssh_targets.form_problem(_target()) == ""

    @pytest.mark.parametrize("field,words", [
        ("host", "needs a host"),
        ("user", "user to log in as"),
        ("remote_workspace", "needs a remote folder"),
    ])
    def test_the_host_the_user_and_the_folder_are_required(self, field,
                                                           words):
        assert words in ssh_targets.form_problem(_target(**{field: ""}))

    def test_the_host_key_may_be_left_for_later(self):
        """ST22: pinned later; the backend refuses until it is."""
        assert ssh_targets.form_problem(_target(host_key="")) == ""

    @pytest.mark.parametrize("folder", ["~/work", "work", "./work"])
    def test_a_folder_that_is_not_absolute_is_refused(self, folder):
        """The backend quotes it (SS51), so `~` would never expand."""
        problem = ssh_targets.form_problem(_target(remote_workspace=folder))
        assert "absolute path" in problem and "`~`" in problem

    def test_a_key_file_that_is_not_there_is_refused(self, tmp_path):
        """ST23, the owner's choice: a typo is the usual cause."""
        missing = str(tmp_path / "id_missing")
        problem = ssh_targets.form_problem(_target(identity_file=missing))
        assert missing in problem and "default keys" in problem

    def test_a_key_file_that_is_there_is_taken(self, tmp_path):
        key = tmp_path / "id_ed25519"
        key.write_text("not read, only found", encoding="utf-8")
        assert ssh_targets.form_problem(
            _target(identity_file=str(key))) == ""

    def test_the_store_s_own_rules_still_apply(self):
        """A host ssh would read as an option is refused here as on load."""
        problem = ssh_targets.form_problem(_target(host="-oProxyCommand=x"))
        assert "option" in problem

    def test_a_name_that_cannot_be_one_is_refused(self):
        assert "name" in ssh_targets.form_problem(_target(name="two words"))

    def test_a_host_key_for_another_host_is_refused(self):
        line = KEY_LINE.replace(HOST, "other.invalid")
        problem = ssh_targets.form_problem(_target(host_key=line))
        assert "other.invalid" in problem and "fetch the key again" in problem


# ===========================================================================
class TestTheHostKey:
    """The pasted line, checked before it is pinned: what `ssh-keyscan`
    prints, for the name ssh looks this target up by."""

    def test_keyscan_output_with_its_comment_is_taken(self):
        assert ssh_targets.host_key_problem(KEYSCAN, HOST, PORT) == ""

    def test_a_line_for_another_port_is_refused_with_the_name_ssh_uses(self):
        problem = ssh_targets.host_key_problem(KEY_LINE, HOST, 22)
        assert f"looks this target's key up as {HOST}:" in problem
        assert "[build.example.invalid]:2222" in problem

    def test_a_hashed_line_is_matched(self):
        """`ssh-keygen -H`'s output, measured: HMAC-SHA1 under the salt."""
        assert ssh_targets.host_key_problem(HASHED_LINE, HOST, PORT) == ""
        assert ssh_targets.host_key_problem(HASHED_LINE, "other.invalid",
                                            PORT) != ""

    def test_a_wildcard_matches(self):
        line = "[*.example.invalid]:2222 " + KEY_LINE.split(" ", 1)[1]
        assert ssh_targets.host_key_problem(line, HOST, PORT) == ""

    def test_brackets_are_not_a_character_class(self):
        """`fnmatch` would read `[build...]` as a set of letters and match
        neither this host nor its port."""
        line = "[b]:2222 " + KEY_LINE.split(" ", 1)[1]
        assert ssh_targets.host_key_problem(line, "b", PORT) == ""
        assert ssh_targets.host_key_problem(line, "x", PORT) != ""

    @pytest.mark.parametrize("text,words", [
        (f"[{HOST}]:{PORT} ssh-ed25519 not!base64", "not base64"),
        (f"[{HOST}]:{PORT} ssh-rsa " + KEY_LINE.split()[-1], "not a ssh-rsa"),
        ("# only a comment\n", "no key line"),
        (f"[{HOST}]:{PORT} ssh-ed25519", "not `host type key`"),
        ("@cert-authority " + KEY_LINE, "marker"),
    ])
    def test_a_line_that_is_not_one_is_refused(self, text, words):
        assert words in ssh_targets.host_key_problem(text, HOST, PORT)

    def test_the_fingerprint_is_the_one_ssh_keygen_prints(self):
        assert ssh_targets.host_key_fingerprints(KEYSCAN) == [
            f"ssh-ed25519 {FINGERPRINT}"]

    def test_the_fingerprint_is_the_hash_of_the_key_bytes(self):
        """Not only one pinned case: sha256 over the decoded key."""
        blob = base64.b64decode(KEY_LINE.split()[-1])
        digest = base64.b64encode(hashlib.sha256(blob).digest()).decode()
        assert FINGERPRINT == "SHA256:" + digest.rstrip("=")


# ===========================================================================
class TestRename:
    """ST3: one write, and the active mark follows."""

    def test_the_record_and_the_active_mark_move_together(self):
        _activate()
        writes = []
        ssh_targets.on_change(lambda: writes.append(1))
        ssh_targets.rename("box", _target(name="box2"))
        store = ssh_targets.load()
        assert store.names == ["box2"] and store.active == "box2"
        assert len(writes) == 1

    def test_a_name_already_saved_is_refused(self):
        ssh_targets.put(_target(name="a"))
        ssh_targets.put(_target(name="b"))
        with pytest.raises(ssh_targets.TargetsError, match="already"):
            ssh_targets.rename("a", _target(name="b"))
        assert ssh_targets.load().names == ["a", "b"]

    def test_a_target_that_is_not_there_is_refused(self):
        with pytest.raises(ssh_targets.TargetsError, match="no SSH target"):
            ssh_targets.rename("gone", _target(name="new"))


# ===========================================================================
class TestTheSecretsUpdate:
    """`secrets.update`: a rename's copies and removals, and a form's
    values, in ONE write, with `put`'s rules."""

    def test_a_copy_carries_the_value_and_the_old_name_goes(self, store):
        secrets.unlock(MASTER)
        secrets.put("ssh.a.login", LOGIN)
        secrets.update(copies={"ssh.b.login": "ssh.a.login"},
                       remove=["ssh.a.login"])
        assert secrets.names() == ["ssh.b.login"]
        assert secrets.get("ssh.b.login").reveal() == LOGIN.encode()

    def test_it_is_one_write(self, store, monkeypatch):
        secrets.unlock(MASTER)
        secrets.put("ssh.a.login", LOGIN)
        writes = []
        real = secrets._write
        monkeypatch.setattr(secrets, "_write",
                            lambda *a, **k: (writes.append(1), real(*a, **k)))
        secrets.update(values={"ssh.b.sudo": SUDO},
                       copies={"ssh.b.login": "ssh.a.login"},
                       remove=["ssh.a.login"])
        assert len(writes) == 1
        assert secrets.names() == ["ssh.b.login", "ssh.b.sudo"]

    def test_it_lands_on_disk(self, store):
        secrets.unlock(MASTER)
        secrets.update(values={"ssh.b.login": LOGIN})
        secrets.lock()
        assert _value("ssh.b.login") == LOGIN.encode()

    def test_a_value_put_would_refuse_writes_nothing(self, store):
        secrets.unlock(MASTER)
        with pytest.raises(secrets.SecretsError, match="at least"):
            secrets.update(values={"ssh.b.login": LOGIN, "ssh.b.sudo": "x"})
        assert secrets.names() == []

    def test_a_copy_from_nothing_writes_nothing(self, store):
        secrets.unlock(MASTER)
        secrets.put("ssh.a.login", LOGIN)
        with pytest.raises(secrets.SecretsError, match="no secret named"):
            secrets.update(values={"ssh.b.sudo": SUDO},
                           copies={"ssh.b.login": "ssh.gone.login"})
        assert secrets.names() == ["ssh.a.login"]

    def test_a_failed_write_changes_nothing_in_memory(self, store,
                                                      monkeypatch):
        """`put`'s rule: memory follows disk, and nothing is zeroed until
        the write lands."""
        secrets.unlock(MASTER)
        secrets.put("ssh.a.login", LOGIN)

        def fail(*_a, **_k):
            raise OSError("disk full")

        monkeypatch.setattr(secrets, "_write", fail)
        with pytest.raises(OSError):
            secrets.update(copies={"ssh.b.login": "ssh.a.login"},
                           remove=["ssh.a.login"])
        assert secrets.names() == ["ssh.a.login"]
        assert secrets.get("ssh.a.login").reveal() == LOGIN.encode()

    def test_a_removed_value_is_zeroed_once_written(self, store):
        secrets.unlock(MASTER)
        secrets.put("ssh.a.login", LOGIN)
        held = secrets.get("ssh.a.login")
        secrets.update(remove=["ssh.a.login"])
        assert held.reveal() == b"\x00" * len(LOGIN)

    def test_the_listeners_hear_once(self, store, monkeypatch):
        heard = []
        monkeypatch.setattr(secrets, "_listeners", [heard.append])
        secrets.unlock(MASTER)
        heard.clear()
        secrets.update(values={"ssh.b.login": LOGIN, "ssh.b.sudo": SUDO})
        assert heard == [["ssh.b.login", "ssh.b.sudo"]]


# ===========================================================================
# The TUI.

def _app():
    from tui.app import VenastineApp

    return VenastineApp("ANTHROPIC", "test-model", {})


def _text(app) -> str:
    return app._transcript.as_text()


async def _picker(app, pilot):
    from tui.app import _cmd_ssh
    from tui.screens import SshPickerScreen

    _cmd_ssh(app, "")
    assert await settle(pilot, lambda: isinstance(app.screen,
                                                  SshPickerScreen))
    return app.screen


async def _form(app, pilot, chosen):
    from tui.screens import SshFormScreen

    picker = await _picker(app, pilot)
    picker.dismiss(chosen)
    assert await settle(pilot, lambda: isinstance(app.screen, SshFormScreen))
    return app.screen


async def _new_form(app, pilot):
    from tui.screens import NEW_SSH_TARGET

    return await _form(app, pilot, NEW_SSH_TARGET)


def _fill(form, **values):
    from textual.widgets import Checkbox, Input, TextArea

    for field, value in values.items():
        widget = form.query_one(f"#ssh-{field.replace('_', '-')}")
        if isinstance(widget, TextArea):
            widget.load_text(value)
        else:
            assert isinstance(widget, (Input, Checkbox))
            widget.value = value


def _fill_complete(form, name="box"):
    _fill(form, name=name, host=HOST, user=USER, port=str(PORT),
          folder=FOLDER, host_key=KEYSCAN)


async def _press(pilot, form, button):
    from textual.widgets import Button

    form.query_one(f"#ssh-{button}", Button).press()
    await pilot.pause()


async def _answer_secret(app, pilot, value):
    """Answer the master passphrase prompt the save or delete put up."""
    from tui.screens import SecretScreen

    assert await settle(pilot, lambda: isinstance(app.screen, SecretScreen))
    title = str(app.screen._title)
    app.screen.dismiss(value)
    await pilot.pause()
    return title


def _error(form) -> str:
    from textual.widgets import Static

    return str(form.query_one("#ssh-error", Static).visual)


# ===========================================================================
class TestTheCommand:
    """ST1, ST25."""

    @pytest.mark.asyncio
    async def test_it_is_refused_in_a_shared_demo(self, monkeypatch):
        from tui.app import _cmd_ssh

        monkeypatch.setattr(hosted, "is_shared", lambda: True)
        app = _app()
        async with app.run_test():
            _cmd_ssh(app, "")
            assert "shared demo" in _text(app)
            assert type(app.screen).__name__ != "SshPickerScreen"

    @pytest.mark.asyncio
    async def test_it_is_refused_while_a_turn_runs(self):
        """ST25, the owner's choice: a turn's later commands must not go to
        a machine it did not start on."""
        from tui.app import _cmd_ssh

        ssh_targets.put(_target())
        app = _app()
        async with app.run_test():
            app._busy = True
            _cmd_ssh(app, "use box")
            _cmd_ssh(app, "")
            assert "wait for this turn" in _text(app)
            assert ssh_targets.load().active is None
            assert type(app.screen).__name__ != "SshPickerScreen"

    @pytest.mark.asyncio
    @pytest.mark.parametrize("args", ["list", "use", "use a b", "delete x"])
    async def test_anything_else_prints_the_usage(self, args):
        from tui.app import _cmd_ssh

        app = _app()
        async with app.run_test():
            _cmd_ssh(app, args)
            assert "Usage: /ssh" in _text(app)

    @pytest.mark.asyncio
    async def test_an_unreadable_file_is_named_and_kept(self):
        from tui.app import _cmd_ssh

        path = ssh_targets.store_path()
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            f.write("{ not json")
        app = _app()
        async with app.run_test():
            _cmd_ssh(app, "")
            assert path in _text(app) and "never writes" in _text(app)
        with open(path, encoding="utf-8") as f:
            assert f.read() == "{ not json"

    @pytest.mark.asyncio
    async def test_the_picker_says_what_is_held_and_never_a_value(self,
                                                                 store):
        ssh_targets.put(_target())
        secrets.unlock(MASTER)
        secrets.put("ssh.box.login", LOGIN)
        ssh_targets.use("box")
        app = _app()
        async with app.run_test() as pilot:
            picker = await _picker(app, pilot)
            rows = [label for _name, label in picker._rows]
        assert len(rows) == 1
        assert "(active)" in rows[0] and "stored: login password" in rows[0]
        assert f"{USER}@{HOST}:{PORT}" in rows[0]
        assert LOGIN not in rows[0]

    @pytest.mark.asyncio
    async def test_use_is_completed_with_the_saved_names(self):
        from tui.app import _ssh_rows

        ssh_targets.put(_target(name="alpha"))
        ssh_targets.put(_target(name="beta"))
        offers = [row.name for row in _ssh_rows("use a")]
        assert offers == ["ssh use alpha"]


# ===========================================================================
class TestANewTarget:

    @pytest.mark.asyncio
    async def test_keys_only_asks_for_no_passphrase_and_stores_nothing(
            self, store):
        """ST26, the owner's choice: a new target with no secret typed
        records nothing stored, even with a locked store beside it -- it
        runs on keys from the first command, with no prompt."""
        from tui.screens import SecretScreen

        app = _app()
        async with app.run_test() as pilot:
            form = await _new_form(app, pilot)
            _fill_complete(form)
            await _press(pilot, form, "save")
            assert await settle(pilot, lambda: _saved() is not None)
            assert not isinstance(app.screen, SecretScreen)
            assert "Saved the new SSH target `box`" in _text(app)
        target = _saved()
        assert target.stored == (False, False, False)
        assert target.host_key == KEYSCAN.strip()
        assert ssh_targets.load().active is None
        assert not secrets.is_unlocked()

    @pytest.mark.asyncio
    async def test_save_and_use_makes_it_the_active_one(self, store):
        app = _app()
        async with app.run_test() as pilot:
            form = await _new_form(app, pilot)
            _fill_complete(form)
            await _press(pilot, form, "save-use")
            assert await settle(pilot, lambda: ssh_targets.load().active
                                == "box")
            assert "It is the active target" in _text(app)

    @pytest.mark.asyncio
    async def test_a_typed_password_asks_for_the_master_passphrase(self,
                                                                  store):
        app = _app()
        async with app.run_test() as pilot:
            form = await _new_form(app, pilot)
            _fill_complete(form)
            _fill(form, secret_login=LOGIN)
            await _press(pilot, form, "save")
            title = await _answer_secret(app, pilot, MASTER)
            assert await settle(pilot, lambda: _saved() is not None)
            assert "login password stored" in _text(app)
            assert LOGIN not in _text(app)
        assert title == "Unlock the secrets store"
        assert _saved().stored == (False, True, False)
        assert _value("ssh.box.login") == LOGIN.encode()

    @pytest.mark.asyncio
    async def test_with_no_store_the_first_secret_makes_one(self, no_store):
        app = _app()
        async with app.run_test() as pilot:
            form = await _new_form(app, pilot)
            _fill_complete(form)
            _fill(form, secret_key_passphrase=KEYPASS)
            await _press(pilot, form, "save")
            title = await _answer_secret(app, pilot, MASTER)
            assert await settle(pilot, lambda: _saved() is not None)
        assert title == "Choose a master passphrase"
        assert secrets.exists()
        assert _saved().stored == (True, False, False)
        assert _value("ssh.box.key_passphrase") == KEYPASS.encode()

    @pytest.mark.asyncio
    async def test_a_refusal_keeps_the_form_open_with_the_reason(self):
        from tui.screens import SshFormScreen

        app = _app()
        async with app.run_test() as pilot:
            form = await _new_form(app, pilot)
            _fill_complete(form)
            _fill(form, user="")
            await _press(pilot, form, "save")
            assert isinstance(app.screen, SshFormScreen)
            assert "user to log in as" in _error(form)
        assert _saved() is None

    @pytest.mark.asyncio
    async def test_a_name_already_saved_is_refused_in_the_form(self):
        ssh_targets.put(_target())
        app = _app()
        async with app.run_test() as pilot:
            form = await _new_form(app, pilot)
            _fill_complete(form)
            await _press(pilot, form, "save")
            assert "already an SSH target called `box`" in _error(form)

    @pytest.mark.asyncio
    async def test_a_secret_the_store_would_refuse_is_refused_in_the_form(
            self, store):
        app = _app()
        async with app.run_test() as pilot:
            form = await _new_form(app, pilot)
            _fill_complete(form)
            _fill(form, secret_sudo="ab")
            await _press(pilot, form, "save")
            assert "sudo password cannot be stored" in _error(form)
        assert _saved() is None


# ===========================================================================
class TestALockedSaveSavesNothing:
    """ST19, the owner's choice: the store stays shut, nothing is saved, and
    the form comes back with what was typed apart from the secrets."""

    @pytest.mark.asyncio
    @pytest.mark.parametrize("answer,words", [
        (None, "stayed locked"),
        ("", "stayed locked"),
        ("not the passphrase", "did not open"),
    ])
    async def test_the_form_reopens_and_nothing_is_written(self, store,
                                                           answer, words):
        from textual.widgets import Input

        from tui.screens import SshFormScreen

        app = _app()
        async with app.run_test() as pilot:
            form = await _new_form(app, pilot)
            _fill_complete(form)
            _fill(form, secret_login=LOGIN)
            await _press(pilot, form, "save")
            await _answer_secret(app, pilot, answer)
            assert await settle(pilot, lambda: isinstance(app.screen,
                                                          SshFormScreen)
                                and app.screen is not form)
            again = app.screen
            assert words in _error(again) and "Nothing was saved" in \
                _error(again)
            assert again.query_one("#ssh-host", Input).value == HOST
            assert again.query_one("#ssh-name", Input).value == "box"
            assert again.query_one("#ssh-folder", Input).value == FOLDER
            assert again.query_one("#ssh-secret-login", Input).value == ""
        assert _saved() is None
        assert _held() == []


# ===========================================================================
class TestEditingATarget:

    @pytest.fixture
    def held(self, store):
        """`box`, active, with its login and sudo passwords stored; the
        store locked again."""
        _activate()
        secrets.unlock(MASTER)
        secrets.put("ssh.box.login", LOGIN)
        secrets.put("ssh.box.sudo", SUDO)
        secrets.lock()
        assert _saved().stored == (False, True, True)
        return store

    @pytest.mark.asyncio
    async def test_an_edit_with_no_secret_touched_asks_for_nothing(self,
                                                                   held):
        from tui.screens import SecretScreen

        app = _app()
        async with app.run_test() as pilot:
            form = await _form(app, pilot, "box")
            _fill(form, folder="/srv/other")
            await _press(pilot, form, "save")
            assert await settle(pilot, lambda: _saved().remote_workspace
                                == "/srv/other")
            assert not isinstance(app.screen, SecretScreen)
        assert _saved().stored == (False, True, True)

    @pytest.mark.asyncio
    async def test_the_remove_box_removes_the_secret(self, held):
        app = _app()
        async with app.run_test() as pilot:
            form = await _form(app, pilot, "box")
            _fill(form, clear_sudo=True)
            await _press(pilot, form, "save")
            await _answer_secret(app, pilot, MASTER)
            assert await settle(pilot, lambda: _saved().stored
                                == (False, True, False))
            assert "sudo password removed" in _text(app)
        assert _held() == ["ssh.box.login"]

    @pytest.mark.asyncio
    async def test_a_rename_moves_its_secrets_and_the_active_mark(self,
                                                                  held):
        """ST3: renaming renames the entries, so the store is opened."""
        app = _app()
        async with app.run_test() as pilot:
            form = await _form(app, pilot, "box")
            _fill(form, name="box2")
            await _press(pilot, form, "save")
            await _answer_secret(app, pilot, MASTER)
            assert await settle(pilot, lambda: _saved("box2") is not None)
            assert "Renamed the SSH target `box` to `box2`" in _text(app)
        store = ssh_targets.load()
        assert store.names == ["box2"] and store.active == "box2"
        assert store.get("box2").stored == (False, True, True)
        assert _held() == ["ssh.box2.login", "ssh.box2.sudo"]
        assert _value("ssh.box2.sudo") == SUDO.encode()

    @pytest.mark.asyncio
    async def test_renaming_a_key_only_target_asks_for_nothing(self, store):
        from tui.screens import SecretScreen

        ssh_targets.put(_target(stored=(False, False, False)))
        app = _app()
        async with app.run_test() as pilot:
            form = await _form(app, pilot, "box")
            _fill(form, name="box2")
            await _press(pilot, form, "save")
            assert await settle(pilot, lambda: _saved("box2") is not None)
            assert not isinstance(app.screen, SecretScreen)

    @pytest.mark.asyncio
    async def test_a_rename_of_an_unchecked_target_moves_what_is_there(
            self, store):
        """Imported targets say "not yet checked" (ST13); the store opened
        for the rename says which of the three really exist."""
        secrets.unlock(MASTER)
        secrets.put("ssh.box.login", LOGIN)
        secrets.lock()
        _activate(_target(stored=(None, None, None)))
        app = _app()
        async with app.run_test() as pilot:
            form = await _form(app, pilot, "box")
            _fill(form, name="box2")
            await _press(pilot, form, "save")
            await _answer_secret(app, pilot, MASTER)
            assert await settle(pilot, lambda: _saved("box2") is not None)
        assert _held() == ["ssh.box2.login"]
        assert _saved("box2").stored == (False, True, False)

    @pytest.mark.asyncio
    async def test_sudo_from_an_unchecked_login_that_is_not_there(self,
                                                                  store):
        """The form allows it while the flags cannot say; the open store
        can, and the form comes back with the reason."""
        from tui.screens import SshFormScreen

        _activate(_target(stored=(None, None, None)))
        app = _app()
        async with app.run_test() as pilot:
            form = await _form(app, pilot, "box")
            _fill(form, sudo_from_login=True)
            await _press(pilot, form, "save")
            await _answer_secret(app, pilot, MASTER)
            assert await settle(pilot, lambda: isinstance(app.screen,
                                                          SshFormScreen)
                                and app.screen is not form)
            assert "no stored login password for sudo" in _error(app.screen)
        assert _held() == []

    @pytest.mark.asyncio
    async def test_a_declined_rename_leaves_both_alone(self, held):
        app = _app()
        async with app.run_test() as pilot:
            form = await _form(app, pilot, "box")
            _fill(form, name="box2")
            await _press(pilot, form, "save")
            await _answer_secret(app, pilot, None)
            await pilot.pause()
        assert ssh_targets.load().names == ["box"]
        assert _held() == ["ssh.box.login", "ssh.box.sudo"]

    @pytest.mark.asyncio
    async def test_sudo_can_take_the_typed_login_password(self, store):
        """SS58's twin: one value, two entries."""
        ssh_targets.put(_target())
        app = _app()
        async with app.run_test() as pilot:
            form = await _form(app, pilot, "box")
            _fill(form, secret_login=LOGIN, sudo_from_login=True)
            await _press(pilot, form, "save")
            await _answer_secret(app, pilot, MASTER)
            assert await settle(pilot, lambda: _saved().stored
                                == (False, True, True))
            assert "sudo password set to the login password" in _text(app)
        assert _value("ssh.box.sudo") == LOGIN.encode()

    @pytest.mark.asyncio
    async def test_sudo_can_take_the_stored_login_password(self, held):
        app = _app()
        async with app.run_test() as pilot:
            form = await _form(app, pilot, "box")
            _fill(form, sudo_from_login=True)
            await _press(pilot, form, "save")
            await _answer_secret(app, pilot, MASTER)
            assert await settle(pilot, lambda: "sudo password set" in
                                _text(app))
        assert _value("ssh.box.sudo") == LOGIN.encode()

    @pytest.mark.asyncio
    async def test_sudo_from_a_login_password_that_is_not_there_is_refused(
            self, store):
        ssh_targets.put(_target(stored=(False, False, False)))
        app = _app()
        async with app.run_test() as pilot:
            form = await _form(app, pilot, "box")
            _fill(form, sudo_from_login=True)
            await _press(pilot, form, "save")
            assert "no login password for sudo" in _error(form)

    @pytest.mark.asyncio
    async def test_the_form_never_holds_a_stored_value(self, held):
        from textual.widgets import Input

        secrets.unlock(MASTER)
        app = _app()
        async with app.run_test() as pilot:
            form = await _form(app, pilot, "box")
            for suffix in ssh_targets.SECRET_SUFFIXES:
                assert form.query_one(f"#ssh-secret-{suffix.replace('_', '-')}",
                                      Input).value == ""
            # Static, which a Label is too: every line of words the form
            # draws.
            drawn = " ".join(str(widget.render())
                             for widget in form.query("Static"))
        assert LOGIN not in drawn and SUDO not in drawn
        assert "Login password -- stored" in drawn
        assert FINGERPRINT in drawn


# ===========================================================================
class TestDeleting:
    """ST20, ST21."""

    @pytest.fixture
    def held(self, store):
        _activate()
        secrets.unlock(MASTER)
        secrets.put("ssh.box.login", LOGIN)
        secrets.put("ssh.other.login", LOGIN + "-other")
        secrets.lock()
        return store

    async def _delete(self, app, pilot, confirm=True):
        from tui.screens import ConfirmScreen

        form = await _form(app, pilot, "box")
        await _press(pilot, form, "delete")
        assert await settle(pilot, lambda: isinstance(app.screen,
                                                      ConfirmScreen))
        body = str(app.screen._body)
        app.screen.dismiss(confirm)
        await pilot.pause()
        return body

    @pytest.mark.asyncio
    async def test_its_secrets_go_with_it(self, held):
        """ST20, the owner's choice: left behind, they would attach to the
        next target given the name."""
        app = _app()
        async with app.run_test() as pilot:
            await self._delete(app, pilot)
            await _answer_secret(app, pilot, MASTER)
            assert await settle(pilot, lambda: _saved() is None)
            assert "and its 1 stored secret" in _text(app)
        assert _held() == ["ssh.other.login"]

    @pytest.mark.asyncio
    async def test_a_declined_passphrase_deletes_nothing(self, held):
        app = _app()
        async with app.run_test() as pilot:
            await self._delete(app, pilot)
            await _answer_secret(app, pilot, None)
            assert await settle(pilot, lambda: "was not deleted" in
                                _text(app))
        assert _saved() is not None
        assert "ssh.box.login" in _held()

    @pytest.mark.asyncio
    async def test_the_active_one_may_go_and_the_question_says_so(self,
                                                                 held):
        """ST21, the owner's choice: allowed, after a question that says
        SSH commands are refused until another is picked."""
        app = _app()
        async with app.run_test() as pilot:
            body = await self._delete(app, pilot)
            await _answer_secret(app, pilot, MASTER)
            assert await settle(pilot, lambda: _saved() is None)
            assert "No target is active now" in _text(app)
        assert "active target" in body and "refused" in body
        assert ssh_targets.load().active is None

    @pytest.mark.asyncio
    async def test_a_key_only_target_goes_without_a_passphrase(self, store):
        from tui.screens import SecretScreen

        ssh_targets.put(_target(stored=(False, False, False)))
        app = _app()
        async with app.run_test() as pilot:
            await self._delete(app, pilot)
            assert await settle(pilot, lambda: _saved() is None)
            assert not isinstance(app.screen, SecretScreen)

    @pytest.mark.asyncio
    async def test_no_kept_means_kept(self, held):
        app = _app()
        async with app.run_test() as pilot:
            await self._delete(app, pilot, confirm=False)
            assert "is kept" in _text(app)
        assert _saved() is not None


# ===========================================================================
class TestTheSidebarLine:
    """ST8, ST24: its own line under the posture badge, redrawn by /ssh."""

    def _line(self, app):
        from tui.widgets import SshTargetLine

        line = app.query_one("#ssh-target-line", SshTargetLine)
        return line.display, str(line.render())

    @pytest.mark.asyncio
    async def test_hidden_with_the_backend_off(self, monkeypatch):
        set_posture(monkeypatch, allow_ssh_backend=False)
        _activate()
        app = _app()
        async with app.run_test():
            assert self._line(app)[0] is False

    @pytest.mark.asyncio
    async def test_it_names_the_active_target(self, monkeypatch):
        set_posture(monkeypatch, allow_ssh_backend=True)
        monkeypatch.setattr(sandbox, "_ssh_binary", lambda: "/usr/bin/ssh")
        _activate()
        app = _app()
        async with app.run_test():
            shown, words = self._line(app)
        assert shown is True
        assert words == f"SSH: box ({USER}@{HOST})"

    @pytest.mark.asyncio
    async def test_it_says_when_there_is_none(self, monkeypatch):
        set_posture(monkeypatch, allow_ssh_backend=True)
        app = _app()
        async with app.run_test():
            assert self._line(app) == (True, "SSH: no target -- /ssh")

    @pytest.mark.asyncio
    async def test_it_says_when_the_target_is_not_ready(self, monkeypatch):
        set_posture(monkeypatch, allow_ssh_backend=True)
        monkeypatch.setattr(sandbox, "_ssh_binary", lambda: "/usr/bin/ssh")
        _activate(_target(host_key=""))
        app = _app()
        async with app.run_test():
            assert "not ready -- /ssh" in self._line(app)[1]

    @pytest.mark.asyncio
    async def test_use_switches_and_redraws_it(self, monkeypatch):
        from tui.app import _cmd_ssh

        set_posture(monkeypatch, allow_ssh_backend=True)
        monkeypatch.setattr(sandbox, "_ssh_binary", lambda: "/usr/bin/ssh")
        _activate()
        ssh_targets.put(_target(name="other", host="other.invalid",
                                host_key=KEY_LINE.replace(
                                    HOST, "other.invalid")))
        app = _app()
        async with app.run_test() as pilot:
            _cmd_ssh(app, "use other")
            await pilot.pause()
            words = self._line(app)[1]
            assert "SSH commands now go to `other`" in _text(app)
        assert words == f"SSH: other ({USER}@other.invalid)"
        assert ssh_targets.load().active == "other"

    @pytest.mark.asyncio
    async def test_use_of_a_name_not_saved_is_refused(self):
        from tui.app import _cmd_ssh

        app = _app()
        async with app.run_test():
            _cmd_ssh(app, "use nowhere")
            assert "no SSH target called `nowhere`" in _text(app)

    @pytest.mark.asyncio
    async def test_use_with_the_backend_off_says_so(self, monkeypatch):
        from tui.app import _cmd_ssh

        set_posture(monkeypatch, allow_ssh_backend=False)
        ssh_targets.put(_target())
        app = _app()
        async with app.run_test():
            _cmd_ssh(app, "use box")
            assert "The SSH backend is off" in _text(app)


# ===========================================================================
class TestTheTargetIsNamed:
    """ST8: the approval, the result and the launch say WHICH target, by
    the name the person gave it, as well as its address."""

    @pytest.fixture
    def ssh_on(self, monkeypatch):
        import config

        _activate()
        monkeypatch.setattr(config, "SSH_BINARY", "/usr/bin/ssh")
        set_posture(monkeypatch, allow_ssh_backend=True)
        probe = sandbox.SshProbe(f"{USER}@{HOST}", binary="/usr/bin/ssh",
                                 version="OpenSSH_9.5",
                                 remote="Linux bash timeout",
                                 known_hosts="/run/venastine-kh")
        monkeypatch.setattr(sandbox, "_ssh_probe", probe)

    def test_the_approval_names_it(self, ssh_on):
        from tools.builtin import shell

        notice = shell._shell_approval_notice({"command": "ls",
                                               "backend": "ssh"})
        assert f"on box ({USER}@{HOST}) over SSH" in notice

    def test_the_result_names_it(self, ssh_on, monkeypatch, tmp_path):
        monkeypatch.setattr(sandbox, "_run_ssh", lambda *a, **k: {
            "stdout": "ok", "stderr": "", "return_code": 0})
        result = sandbox.run_sandboxed("ls", str(tmp_path),
                                       backend=sandbox.BACKEND_SSH)
        assert result["ran_on"] == "ssh"
        assert result["ssh_target"] == f"box ({USER}@{HOST})"

    def test_the_launch_line_names_it(self, ssh_on, monkeypatch):
        import main

        monkeypatch.setattr(sandbox, "_ssh_binary", lambda: "/usr/bin/ssh")
        line = main._ssh_target_line()
        assert line.startswith("[ssh] SSH commands go to the target box ")
        assert f"port {PORT}" in line and FOLDER in line

    def test_the_launch_says_nothing_with_the_backend_off(self, monkeypatch):
        import main

        set_posture(monkeypatch, allow_ssh_backend=False)
        _activate()
        assert main._ssh_target_line() == ""

    def test_the_launch_says_when_there_is_no_target(self, monkeypatch):
        import main

        set_posture(monkeypatch, allow_ssh_backend=True)
        line = main._ssh_target_line()
        assert "SSH commands are refused" in line and "/ssh" in line
