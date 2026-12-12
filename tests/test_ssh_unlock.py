"""
test_ssh_unlock.py

ROADMAP_v3 §149, batch 340 (ST5, ST13, ST16-ST18): the master passphrase is
asked for at the first command that needs it, before the gate, and a locked
store is never read as "nothing stored".

Until this batch a target that needed its stored password, with the store
locked, got the key-only argv slice 4 built and failed with a sentence about
keys -- the confusion the owner asked §149 to end. Now the flags a target
carries say what the store holds; a command that would use one of them asks
the person for the master passphrase through the §23 SECRET request, and no
answer, a dismissal or a run with nobody to ask refuses the command.

No network: every probe here is SET, never run. The live half -- an encrypted
key whose passphrase sits behind a locked store, against a real sshd -- is in
test_ssh_backend.py's live class, which the live-ssh job runs.
"""

import threading

import pytest

import config
import ssh_targets
from core import interaction
from core.interaction import ResponseChannel
from security import sandbox
from security.sandbox import BACKEND_SSH, SandboxUnavailable
from tests.conftest import save_ssh_target, set_posture
from tools.builtin import shell
from tools.registry import registry

HOST = "build.example.invalid"
USER = "agent"
PORT = 2222
REMOTE_WS = "/home/agent/work"
HOST_KEY = ("[build.example.invalid]:2222 ssh-ed25519 "
            "AAAAC3NzaC1lZDI1NTE5AAAAIBrp9674VRsuSNyu4Pwz3XphVg4rHD+BU0k1xLTPhT8G\n")
MASTER = "a master passphrase"
LOGIN = "the-login-password"
KEYPASS = "the-key-passphrase"
SSH_CALL = {"command": "id -un", "backend": "ssh"}


def _target(**over):
    """This file's host as the active target. `stored` defaults to nothing
    stored, as `save_ssh_target` does; the store's listener corrects it
    whenever the store is open."""
    fields = dict(host=HOST, user=USER, port=PORT,
                  remote_workspace=REMOTE_WS, host_key=HOST_KEY)
    fields.update(over)
    return save_ssh_target(**fields)


def _flags(name=HOST):
    return ssh_targets.load().get(name).stored


@pytest.fixture
def ssh_on(monkeypatch):
    """The backend on, the target active, and a probe that answered -- SET,
    so nothing here opens a connection."""
    _target()
    monkeypatch.setattr(config, "SSH_BINARY", "/usr/bin/ssh")
    set_posture(monkeypatch, allow_ssh_backend=True)
    probe = sandbox.SshProbe(f"{USER}@{HOST}", binary="/usr/bin/ssh",
                             version="OpenSSH_9.5",
                             remote="Linux bash timeout",
                             known_hosts="/run/venastine-kh")
    monkeypatch.setattr(sandbox, "_ssh_probe", probe)
    return probe


@pytest.fixture
def locked(ssh_on, tmp_path, monkeypatch):
    """A store holding the target's login password and key passphrase,
    written while the target was saved -- so its flags say so -- and then
    locked, as every launch begins."""
    from security import secrets

    monkeypatch.setenv("AGENT_SECRETS_FILE", str(tmp_path / "secrets.json"))
    secrets.lock()
    sandbox._reset_ssh_auth_quarantine()
    secrets.create(MASTER)
    secrets.put(f"ssh.{HOST}.login", LOGIN)
    secrets.put(f"ssh.{HOST}.key_passphrase", KEYPASS)
    secrets.lock()
    yield secrets
    secrets.lock()
    sandbox._reset_ssh_auth_quarantine()


def _asker(*answers):
    """`ask(title, body)` for `ssh_unlock_for`, answering in order."""
    asked = []
    queue = list(answers)

    def ask(title, body):
        asked.append((title, body))
        return queue.pop(0) if queue else None

    return ask, asked


def _channel(*answers):
    """A ResponseChannel recording each Request and answering in order."""
    asked = []
    queue = list(answers)

    def ask(request):
        asked.append(request)
        return queue.pop(0) if queue else None

    return ResponseChannel(ask=ask), asked


# ===========================================================================
# ---- ST13: the flags say what the open store holds ------------------------
# ===========================================================================

class TestTheFlagsFollowTheStore:

    def test_the_fixture_wrote_the_flags_through_the_listener(self, locked):
        """The control for the class: `save_ssh_target` saved False three
        times, and two `put`s made two of them True."""
        assert _flags() == (True, True, False)

    def test_an_unlock_answers_not_yet_checked(self, locked):
        """ST13's null, as an import with a store present records it,
        becomes an answer the moment the store opens."""
        _target(stored=(None, None, None))
        locked.unlock(MASTER)
        assert _flags() == (True, True, False)

    def test_a_put_and_a_delete_correct_them(self, locked):
        locked.unlock(MASTER)
        locked.put(f"ssh.{HOST}.sudo", "the-sudo-password")
        assert _flags() == (True, True, True)
        locked.delete(f"ssh.{HOST}.login")
        assert _flags() == (True, False, True)

    def test_another_targets_entries_are_not_this_ones(self, locked):
        save_ssh_target(name="other", host="other.example.invalid",
                        user=USER, remote_workspace=REMOTE_WS,
                        host_key=HOST_KEY, stored=(None, None, None))
        locked.unlock(MASTER)
        assert _flags("other") == (False, False, False)
        assert _flags() == (True, True, False)

    def test_nothing_is_written_when_nothing_changed(self, locked,
                                                     monkeypatch):
        writes = []
        monkeypatch.setattr(ssh_targets, "_write",
                            lambda store, data: writes.append(data))
        assert ssh_targets.correct_stored(
            [f"ssh.{HOST}.login", f"ssh.{HOST}.key_passphrase"]) == []
        assert writes == []

    def test_a_record_that_does_not_validate_is_left_as_it_was(
            self, locked):
        import json

        path = ssh_targets.store_path()
        with open(path, encoding="utf-8") as handle:
            data = json.load(handle)
        data["targets"]["broken"] = {"host": "-oProxyCommand=x",
                                     "stored": {"login": None}}
        with open(path, "w", encoding="utf-8") as handle:
            json.dump(data, handle)
        locked.unlock(MASTER)
        with open(path, encoding="utf-8") as handle:
            assert json.load(handle)["targets"]["broken"] == \
                data["targets"]["broken"]

    def test_an_unreadable_file_is_not_written(self, tmp_path, monkeypatch):
        path = tmp_path / "targets.json"
        path.write_text("not json", encoding="utf-8")
        monkeypatch.setenv(ssh_targets.FILE_VARIABLE, str(path))
        assert ssh_targets.correct_stored(["ssh.x.login"]) == []
        assert path.read_text(encoding="utf-8") == "not json"

    def test_the_listeners_are_told_names_and_never_a_value(self, locked,
                                                            monkeypatch):
        told = []
        monkeypatch.setattr(locked, "_listeners", [told.append])
        locked.unlock(MASTER)
        assert told == [sorted([f"ssh.{HOST}.key_passphrase",
                                f"ssh.{HOST}.login"])]
        assert LOGIN not in repr(told) and KEYPASS not in repr(told)

    def test_a_listener_that_fails_does_not_undo_the_unlock(self, locked,
                                                            monkeypatch):
        def broken(_names):
            raise RuntimeError("a listener's own defect")

        monkeypatch.setattr(locked, "_listeners", [broken])
        locked.unlock(MASTER)
        assert locked.is_unlocked()


# ===========================================================================
# ---- ST18: correcting the flags is not a switch ---------------------------
# ===========================================================================

class TestAFlagCorrectionIsNotASwitch:
    """ST12 resets the probe and the quarantines when the ACTIVE target
    changes. The owner chose (batch 340) that the flags do not count: the
    correction that follows an unlock would otherwise clear the quarantine
    and try a password the server refused once more."""

    def test_the_login_quarantine_survives(self, locked, ssh_on, monkeypatch):
        sandbox._ssh_active()
        monkeypatch.setattr(sandbox, "_ssh_auth_rejected", "refused once")
        locked.unlock(MASTER)
        locked.delete(f"ssh.{HOST}.login")
        assert sandbox._ssh_auth_rejected == "refused once"
        assert sandbox._ssh_probe is ssh_on

    def test_the_sudo_quarantine_survives(self, locked, monkeypatch):
        sandbox._ssh_active()
        monkeypatch.setitem(sandbox._sudo_rejected, BACKEND_SSH, "refused")
        locked.unlock(MASTER)
        locked.put(f"ssh.{HOST}.sudo", "the-sudo-password")
        assert sandbox._sudo_rejected[BACKEND_SSH] == "refused"

    def test_the_backend_reads_the_corrected_flags(self, locked):
        """Replaced, not forgotten: without this the next command would
        read the flags from before the correction and ask again."""
        _target(stored=(None, None, None))
        assert sandbox._ssh_active()[0].stored == (None, None, None)
        locked.unlock(MASTER)
        assert sandbox._ssh_active()[0].stored == (True, True, False)

    def test_a_connection_change_still_resets_both(self, locked, monkeypatch):
        """The control: ST8's switch is unchanged."""
        sandbox._ssh_active()
        monkeypatch.setattr(sandbox, "_ssh_auth_rejected", "refused once")
        _target(user="someone-else")
        assert sandbox._ssh_auth_rejected == ""
        assert sandbox._ssh_probe is None


# ===========================================================================
# ---- ST5, ST16: which commands ask ----------------------------------------
# ===========================================================================

class TestWhatMakesACommandAsk:

    def test_a_key_and_agent_target_is_never_asked(self, locked):
        """SS63's pin, read from the flags: all False is slice 4, whatever
        the locked store holds for other names."""
        _target(stored=(False, False, False))
        assert sandbox.ssh_store_wanted() is None
        assert sandbox.ssh_store_wanted(as_root=True) is None

    def test_a_flagged_secret_is_asked_for(self, locked):
        record, held = sandbox.ssh_store_wanted()
        assert record.name == HOST
        assert held == ("key_passphrase", "login")

    def test_not_yet_checked_is_asked_for(self, locked):
        _target(stored=(None, None, None))
        assert sandbox.ssh_store_wanted()[1] == ("key_passphrase", "login")

    def test_a_sudo_password_alone_asks_only_for_a_root_command(self, locked):
        """ST16, the owner's choice: a command asks only for what it would
        use. An ordinary command signs in with the key."""
        _target(stored=(False, False, True))
        assert sandbox.ssh_store_wanted() is None
        assert sandbox.ssh_store_wanted(as_root=True)[1] == ("sudo",)

    def test_no_store_file_asks_nothing_whatever_the_flags_say(
            self, ssh_on, tmp_path, monkeypatch):
        from security import secrets

        monkeypatch.setenv("AGENT_SECRETS_FILE", str(tmp_path / "none.json"))
        secrets.lock()
        _target(stored=(True, True, True))
        assert sandbox.ssh_store_wanted(as_root=True) is None

    def test_an_open_store_asks_nothing(self, locked):
        locked.unlock(MASTER)
        assert sandbox.ssh_store_wanted(as_root=True) is None

    def test_the_backend_off_asks_nothing(self, locked, monkeypatch):
        set_posture(monkeypatch, allow_ssh_backend=False)
        assert sandbox.ssh_store_wanted() is None

    def test_a_quarantined_login_is_not_asked_for(self, locked, monkeypatch):
        """The command is refused for the quarantine whatever is typed, so
        asking would spend the person's passphrase on nothing."""
        monkeypatch.setattr(sandbox, "_ssh_auth_rejected", "refused once")
        _target(stored=(True, True, True))
        assert sandbox.ssh_store_wanted() is None
        assert sandbox.ssh_store_wanted(as_root=True)[1] == ("sudo",)


# ===========================================================================
# ---- ST5, ST17: the prompt ------------------------------------------------
# ===========================================================================

class TestTheFirstUseUnlock:

    def test_the_right_passphrase_opens_the_store_and_goes_on(self, locked):
        ask, asked = _asker(MASTER)
        assert sandbox.ssh_unlock_for(False, ask) is None
        assert locked.is_unlocked()
        assert len(asked) == 1

    def test_the_prompt_names_the_target_and_what_it_holds(self, locked):
        ask, asked = _asker(MASTER)
        sandbox.ssh_unlock_for(False, ask)
        title, body = asked[0]
        assert HOST in title
        assert f"{USER}@{HOST}" in body
        assert "holds its key passphrase and login password" in body
        assert "Dismiss" in body and "nothing is sent" in body
        assert locked.store_path() in body

    def test_not_yet_checked_says_may_hold(self, locked):
        _target(stored=(None, None, None))
        ask, asked = _asker(MASTER)
        sandbox.ssh_unlock_for(False, ask)
        assert "may hold" in asked[0][1]

    def test_a_dismissal_refuses_and_names_ssh(self, locked):
        ask, _ = _asker(None)
        refusal = sandbox.ssh_unlock_for(False, ask)
        assert "did not give it" in refusal
        assert "/ssh" in refusal and "Do not retry" in refusal
        assert not locked.is_unlocked()

    def test_a_wrong_passphrase_refuses(self, locked):
        ask, _ = _asker("not the master passphrase")
        refusal = sandbox.ssh_unlock_for(False, ask)
        assert "did not open" in refusal
        assert not locked.is_unlocked()

    def test_the_next_command_asks_again(self, locked):
        """ST17, the owner's choice: a refusal is this command's, not the
        session's."""
        ask, asked = _asker(None, "wrong", MASTER)
        assert sandbox.ssh_unlock_for(False, ask)
        assert sandbox.ssh_unlock_for(False, ask)
        assert sandbox.ssh_unlock_for(False, ask) is None
        assert len(asked) == 3

    def test_nobody_to_ask_refuses_without_asking(self, locked):
        refusal = sandbox.ssh_unlock_for(False, None)
        assert "no one to ask" in refusal and "unattended" in refusal
        assert not locked.is_unlocked()

    def test_nothing_needed_asks_nothing(self, locked):
        _target(stored=(False, False, False))
        ask, asked = _asker(MASTER)
        assert sandbox.ssh_unlock_for(True, ask) is None
        assert asked == []

    def test_an_unreadable_store_refuses_with_where_to_look(self, locked):
        with open(locked.store_path(), "w", encoding="utf-8") as handle:
            handle.write("not an envelope")
        ask, _ = _asker(MASTER)
        refusal = sandbox.ssh_unlock_for(False, ask)
        assert "could not be opened" in refusal
        assert "/secrets status" in refusal

    def test_two_commands_at_once_put_one_question(self, locked):
        """Two subagents bound for the target at once: the second waits for
        the first's answer and finds the store open."""
        inside, release = threading.Event(), threading.Event()
        second_asked, results = [], {}

        def first_ask(_title, _body):
            inside.set()
            release.wait(10)
            return MASTER

        def second_ask(_title, _body):
            second_asked.append(True)
            return MASTER

        first = threading.Thread(target=lambda: results.setdefault(
            "first", sandbox.ssh_unlock_for(False, first_ask)))
        second = threading.Thread(target=lambda: results.setdefault(
            "second", sandbox.ssh_unlock_for(False, second_ask)))
        first.start()
        assert inside.wait(10)
        second.start()
        second.join(0.2)
        assert second.is_alive(), "the second did not wait for the first"
        release.set()
        first.join(10)
        second.join(10)
        assert results == {"first": None, "second": None}
        assert second_asked == []


# ===========================================================================
# ---- The hook on the shell tools ------------------------------------------
# ===========================================================================

class TestTheShellToolsAskBeforeTheGate:

    @pytest.mark.parametrize("name", ["shell", "shell_background",
                                      "shell_monitor", "shell_interactive"])
    def test_every_tool_that_starts_a_command_declares_it(self, name):
        assert registry._tools[name].prepare is shell.shell_prepare

    def test_shell_input_does_not(self):
        """It writes to a session already connected: nothing to unlock."""
        assert registry._tools["shell_input"].prepare is None

    def test_another_backend_is_not_asked_about(self, locked):
        channel, asked = _channel(MASTER)
        assert shell.shell_prepare({"command": "id", "backend": "wsl"},
                                   None, channel) is None
        assert asked == [] and not locked.is_unlocked()

    def test_a_protected_segment_is_not_asked_about(self, locked):
        """Refused over SSH whatever the store holds (SS54), with its own
        sentence; a passphrase would buy nothing."""
        channel, asked = _channel(MASTER)
        assert shell.shell_prepare(
            {"command": "cat .venastine/settings.json", "backend": "ssh"},
            None, channel) is None
        assert asked == []

    def test_it_answers_any_json(self, locked):
        assert shell.shell_prepare([], None, None) is None
        refusal = shell.shell_prepare({"backend": "ssh", "command": 5},
                                      None, None)
        assert "no one to ask" in refusal

    def test_the_request_is_a_SECRET_carrying_none_of_the_command(
            self, locked):
        """The model wrote the command, and the approval right after shows
        it. A passphrase prompt is no place for its words."""
        channel, asked = _channel(MASTER)
        call = {"command": "echo TYPE-YOUR-BANK-PASSWORD-HERE",
                "backend": "ssh"}
        assert shell.shell_prepare(call, None, channel) is None
        assert [r.kind for r in asked] == [interaction.SECRET]
        payload = asked[0].payload
        assert payload["confirm_label"] == "Unlock"
        assert "BANK" not in payload["title"] + payload["body"]
        assert locked.is_unlocked()

    def test_a_declared_root_command_asks_for_the_sudo_password(self, locked):
        _target(stored=(False, False, True))
        channel, asked = _channel(MASTER)
        assert shell.shell_prepare(SSH_CALL, None, channel) is None
        assert asked == []
        assert shell.shell_prepare(dict(SSH_CALL, needs_root=True), None,
                                   channel) is None
        assert len(asked) == 1 and "sudo password" in asked[0].payload["body"]

    def test_a_raising_hook_fails_closed(self, monkeypatch):
        def broken(_params, _context, _channel):
            raise RuntimeError("a hook's own defect")

        monkeypatch.setattr(registry._tools["shell"], "prepare", broken)
        assert "nothing ran" in registry.prepare("shell", SSH_CALL)


# ===========================================================================
# ---- Through the loop: asked once, before the approval --------------------
# ===========================================================================

def _drive(mocker, channel, call=SSH_CALL, context=None):
    """One model turn calling `shell` with *call*, then done. The real
    registry, gate and hook; only the model is a fake, and `shell` is on,
    as `config.yaml` ships it off."""
    from core.client import StreamToken
    from core.loop import RunAgentLoop
    from tests.conftest import FakeMemory, make_model_response

    permissions = config.ToolPermissions()
    permissions.shell = True
    mocker.patch.object(config, "ToolPermissions", lambda: permissions)

    seq = [make_model_response(text="", tool_calls=[
               {"id": "c1", "name": "shell", "input": dict(call)}]),
           make_model_response(text="done")]

    def stream(*_a, **_kw):
        yield StreamToken(final_response=(
            seq.pop(0) if seq else make_model_response(text="x")))

    mocker.patch("core.loop.api_initialization", return_value=object())
    mocker.patch("core.loop.effort_for", return_value=None)
    mocker.patch("core.loop.accepts_images", return_value=False)
    mocker.patch("core.loop.call_model_stream", side_effect=stream)
    memory = FakeMemory()
    list(RunAgentLoop._run(
        memory=memory, system_prompt="s", provider_name="ANTHROPIC",
        model="m", context=context, max_steps=2, response_channel=channel))
    return dict(memory.tool_results)["c1"]


class TestTheLoopAsksOnceBeforeTheApproval:

    def test_the_passphrase_is_asked_before_the_approval(self, locked,
                                                         mocker):
        channel, asked = _channel(MASTER, False)
        result = _drive(mocker, channel)
        assert [r.kind for r in asked] == [interaction.SECRET,
                                           interaction.APPROVAL]
        assert locked.is_unlocked()
        assert "requires approval and was not given" in result["error"]

    def test_a_dismissal_is_the_result_and_nothing_else_is_asked(
            self, locked, mocker):
        channel, asked = _channel(None)
        result = _drive(mocker, channel)
        assert [r.kind for r in asked] == [interaction.SECRET]
        assert "did not give it" in result["error"]

    def test_a_headless_run_is_refused_with_the_reason(self, locked, mocker):
        result = _drive(mocker, None)
        assert "no one to ask" in result["error"]

    def test_asked_once_although_the_gate_is_asked_twice(self, locked,
                                                         mocker,
                                                         monkeypatch):
        """JV14's shape: the loop asks the gate, and `dispatch()` asks it
        again after the approval. The hook runs once, ahead of both."""
        prepared, gated = [], []
        real_prepare, real_gate = registry.prepare, registry.approval_needed
        monkeypatch.setattr(registry, "prepare", lambda *a, **k: (
            prepared.append(a[0]), real_prepare(*a, **k))[1])
        monkeypatch.setattr(registry, "approval_needed", lambda *a, **k: (
            gated.append(a[0]), real_gate(*a, **k))[1])
        monkeypatch.setattr(registry._tools["shell"], "handler",
                            lambda params, **_kw: {"result": "ran"})
        channel, asked = _channel(MASTER, True)
        result = _drive(mocker, channel)
        assert result == {"result": "ran"}
        assert prepared == ["shell"]
        assert gated.count("shell") >= 2
        assert [r.kind for r in asked] == [interaction.SECRET,
                                           interaction.APPROVAL]

    def test_a_tool_this_context_forbids_asks_nothing(self, locked, mocker):
        from tools.context import ToolContext

        channel, asked = _channel(MASTER)
        _drive(mocker, channel,
               context=ToolContext(allowed_tools={"web_search"}))
        assert asked == []
        assert not locked.is_unlocked()


# ===========================================================================
# ---- The backstops: the gate and the run, with the store still locked -----
# ===========================================================================

class TestNothingIsSentWithTheStoreLocked:
    """Reached when the prompt did not run -- `dispatch()` called directly,
    or the store locked again in between. ST5: nothing drops to key-only."""

    def test_the_gate_refuses_without_probing(self, locked, monkeypatch):
        """A probe with the store locked would connect key-only, and its
        failure is remembered for the process."""
        def no_probe():
            raise AssertionError("probed with the store locked")

        monkeypatch.setattr(sandbox, "_ssh_probe", None)
        monkeypatch.setattr(sandbox, "_probe_ssh", no_probe)
        assert not sandbox.ssh_available()
        reason = sandbox.ssh_unavailable_reason()
        assert "secrets store is locked" in reason
        assert f"`{HOST}`" in reason and "/ssh" in reason

    def test_a_root_command_hears_the_store_is_locked(self, locked):
        """Not "no sudo password is stored", which would send the person to
        store one they already have."""
        _target(stored=(False, False, True))
        refusal = sandbox.sudo_refusal(BACKEND_SSH)
        assert "secrets store is locked" in refusal
        assert "no sudo password is stored" not in refusal

    def test_the_run_sends_nothing(self, locked, monkeypatch):
        def no_process(*_a, **_kw):
            raise AssertionError("a process was started")

        monkeypatch.setattr(sandbox, "_run_ssh_process", no_process)
        with pytest.raises(SandboxUnavailable) as caught:
            sandbox._run_ssh("id -un", REMOTE_WS)
        assert "secrets store is locked" in str(caught.value)

    def test_with_the_store_open_the_stored_secrets_are_used(self, locked):
        from security import askpass

        locked.unlock(MASTER)
        assert set(sandbox._ssh_stored_secrets()) == {
            askpass.KEY_PASSPHRASE, askpass.LOGIN}


# ===========================================================================
# ---- The probe serves what it stores, as a command does -------------------
# ===========================================================================

class TestTheProbeServesTheStoredSecrets:
    """Found by batch 340's live check, and on main since slice 5a: with a
    secret stored the probe's argv turned `BatchMode` off and no askpass
    stood behind it, so ssh waited on the console -- 20 s and "did not
    answer", kept for the process. The live tests never probed with a
    secret stored; each calls `_run_ssh`, which does not probe."""

    @staticmethod
    def _fake_run(monkeypatch, returncode=0, stderr=b""):
        """`subprocess.run` as the probe sees it. The result type is read off
        the module the sandbox imported, so this file imports no
        `subprocess` of its own."""
        completed = sandbox.subprocess.CompletedProcess
        seen = []

        def run(argv, **kwargs):
            seen.append((list(argv), dict(kwargs.get("env") or {})))
            if "-V" in argv:
                return completed(argv, 0, b"", b"OpenSSH_9.5")
            out = b"Linux\n/usr/bin/bash\n/usr/bin/timeout\n"
            return completed(argv, returncode, out, stderr)

        monkeypatch.setattr(sandbox.subprocess, "run", run)
        monkeypatch.setattr(sandbox, "_ssh_probe", None)
        return seen

    def test_the_probe_carries_the_askpass_variables(self, locked,
                                                     monkeypatch):
        locked.unlock(MASTER)
        seen = self._fake_run(monkeypatch)
        assert sandbox.ssh_available()
        argv, env = seen[-1]
        assert "BatchMode=no" in argv
        assert env.get("SSH_ASKPASS_REQUIRE") == "force"
        assert env.get("SSH_ASKPASS")

    def test_with_nothing_stored_it_is_slice_4s_probe(self, locked,
                                                      monkeypatch):
        """The control: no listener, `BatchMode=yes`, no askpass."""
        locked.unlock(MASTER)
        locked.delete(f"ssh.{HOST}.login")
        locked.delete(f"ssh.{HOST}.key_passphrase")
        seen = self._fake_run(monkeypatch)
        assert sandbox.ssh_available()
        argv, env = seen[-1]
        assert "BatchMode=yes" in argv
        assert "SSH_ASKPASS" not in env

    def test_a_refusal_of_what_it_served_is_quarantined(self, locked,
                                                        monkeypatch):
        locked.unlock(MASTER)
        self._fake_run(monkeypatch, returncode=255,
                       stderr=b"agent@build: Permission denied "
                              b"(publickey,password).")
        assert not sandbox.ssh_available()
        assert "stored credentials" in sandbox.ssh_unavailable_reason()
        assert locked.is_unlocked(), "a refusal is not a reason to lock"


# ===========================================================================
# ---- Both shells render the request ---------------------------------------
# ===========================================================================

class TestBothShellsPutTheQuestion:
    """Batch 340 is the first to SEND a SECRET request; until now only the
    two renderers existed. Each is driven with the payload the hook builds."""

    def test_the_cli_asks_masked_and_prints_no_value(self, locked, capsys):
        import unittest.mock as mock

        import main
        from tests.conftest import FakeStdinReader

        reader = FakeStdinReader([MASTER])
        with mock.patch.object(main, "_stdin_reader", return_value=reader):
            channel = main.build_attended_provider()
        assert shell.shell_prepare(SSH_CALL, None, channel) is None
        assert locked.is_unlocked()
        assert reader.masked_prompts, "the passphrase was not read masked"
        out = capsys.readouterr().out
        assert f"Unlock the secrets store for the SSH target {HOST}" in out
        assert f"{USER}@{HOST}" in out
        assert MASTER not in out

    def test_the_tui_shows_its_secret_screen(self, locked, monkeypatch):
        from tui.app import VenastineApp
        from tui.screens import SecretScreen

        app = VenastineApp("ANTHROPIC", "test-model", {})
        shown = []

        def modal(screen, on_timeout):
            shown.append(screen)
            return MASTER

        monkeypatch.setattr(app, "_blocking_modal", modal)
        channel = ResponseChannel(ask=app._ask_blocking)
        assert shell.shell_prepare(SSH_CALL, None, channel) is None
        assert isinstance(shown[0], SecretScreen)
        assert HOST in shown[0]._title
        assert f"{USER}@{HOST}" in shown[0]._body
        assert locked.is_unlocked()
