"""
test_ssh_cli.py

ROADMAP_v3 §149, batch 343 (ST10, ST34-ST41): SSH targets from the command
line. `venastine --ssh list | use NAME | add | edit NAME | delete NAME`, the
TUI's /ssh form as prompts on the ONE stdin reader, with every secret typed at
a masked prompt (SS59); and `--ssh-target NAME`, a saved target picked for one
launch without being remembered.

The reader here is a script. It holds plain answers and masked ones apart and
FAILS a test that asks for a plain line where a masked one was scripted, or
the other way round: a secret read at a plain prompt is the defect SS59 exists
to prevent, and it would pass any test that only checked what was saved.
HOME is this test's own folder, so no real `~/.ssh` is read.
"""

import argparse
import base64
import os
import sys
import types

import pytest

import ssh_targets
from security import sandbox, secrets
from tests.conftest import set_posture, settle
from tests.test_cli import startup, tui_launch  # noqa: F401 -- fixtures
from tests.test_ssh_import import THREE, _config, _fp, _line, home  # noqa: F401
from tests.test_ssh_menu import (
    FINGERPRINT,
    FOLDER,
    HOST,
    KEY_LINE,
    LOGIN,
    MASTER,
    PORT,
    USER,
    _activate,
    _app,
    _form,
    _held,
    _picker,
    _press,
    _saved,
    _target,
    _text,
    _value,
    no_store,  # noqa: F401 -- fixture
    store,  # noqa: F401 -- fixture
)

ESC = "\x1b"
#: The three host keys the measured server offered, as one text.
KEYS = "\n".join(THREE.values())


class Masked:
    """A scripted answer to a MASKED prompt; a bare string answers a plain
    one. None is what a masked read gives with no terminal behind it."""

    def __init__(self, value):
        self.value = value


class Script:
    """The one stdin reader, answering from a list. `EOFError` or
    `KeyboardInterrupt` in the list is raised at that point, as Ctrl+D and
    Ctrl+C are. Running out of answers fails the test: a question the test
    did not expect is a finding."""

    def __init__(self, *answers):
        self.answers = list(answers)
        self.prompts = []

    def _next(self, prompt, masked):
        self.prompts.append(("masked" if masked else "line", prompt))
        assert self.answers, f"an unexpected question: {prompt!r}"
        answer = self.answers.pop(0)
        if answer in (EOFError, KeyboardInterrupt):
            raise answer
        if masked:
            assert isinstance(answer, Masked), \
                f"a masked prompt where a plain answer was scripted: {prompt!r}"
            return answer.value
        assert not isinstance(answer, Masked), \
            f"a SECRET was scripted for a plain prompt: {prompt!r}"
        return answer

    def readline(self, prompt):
        return self._next(prompt, masked=False)

    def readline_masked(self, prompt):
        return self._next(prompt, masked=True)

    def asked(self, words) -> bool:
        return any(words in prompt for _kind, prompt in self.prompts)


class _Terminal:
    def isatty(self):
        return True


@pytest.fixture
def cli(monkeypatch, capsys):
    """Run `--ssh ...` with a scripted reader at a terminal; returns
    `run(argv_words, *answers) -> (code, out, script)`."""
    import main

    monkeypatch.setattr(sys, "stdin", _Terminal())
    set_posture(monkeypatch, allow_ssh_backend=True)

    def run(words, *answers):
        script = Script(*answers)
        monkeypatch.setattr(main, "_stdin_reader", lambda: script)
        code = main.run_ssh_command(argparse.Namespace(ssh=list(words)))
        out = capsys.readouterr().out
        assert not script.answers, f"answers left unasked: {script.answers}"
        return code, out, script

    return run


def _flags(name="box"):
    return _saved(name).stored


#: The plain answers for a complete key-only target with a pasted key, after
#: the import question (none, without ~/.ssh/config): name, host, user, port,
#: key file, folder, host key "p" and the line, three secrets declined.
def _fields(name="box", key_file=""):
    return [name, HOST, USER, str(PORT), key_file, FOLDER, "p", KEY_LINE,
            "", "", ""]


# ===========================================================================
class TestTheLaunchPick:
    """ST10, ST37, ST39: `--ssh-target`'s pick, kept in this process only."""

    def test_the_pick_is_active_and_nothing_is_written(self):
        _activate()
        ssh_targets.put(_target(name="other"))
        before = open(ssh_targets.store_path(), "rb").read()
        ssh_targets.pick_for_launch("other")
        target, reason = ssh_targets.active()
        assert (target.name, reason) == ("other", "")
        assert ssh_targets.active_name() == "other"
        assert ssh_targets.load().active == "box"
        assert open(ssh_targets.store_path(), "rb").read() == before

    @pytest.mark.parametrize("setup, words", [
        ("none", "there is no SSH target called `ghost` (saved: none)"),
        ("box", "(saved: `box`). `--ssh list` lists them"),
    ])
    def test_a_name_not_saved_is_refused_with_what_is(self, setup, words):
        if setup == "box":
            _activate()
        assert words in ssh_targets.launch_pick_problem("ghost")
        with pytest.raises(ssh_targets.TargetsError, match="ghost"):
            ssh_targets.pick_for_launch("ghost")
        assert ssh_targets.launch_pick() is None

    def test_a_record_that_cannot_be_read_is_refused(self):
        _activate()
        path = ssh_targets.store_path()
        import json
        data = json.loads(open(path, encoding="utf-8").read())
        data["targets"]["bad"] = {"host": "-oProxyCommand=x"}
        open(path, "w", encoding="utf-8").write(json.dumps(data))
        assert "cannot be used" in ssh_targets.launch_pick_problem("bad")

    def test_an_unreadable_file_is_refused(self):
        os.makedirs(os.path.dirname(ssh_targets.store_path()), exist_ok=True)
        open(ssh_targets.store_path(), "w").write("not json")
        assert "cannot be read" in ssh_targets.launch_pick_problem("box")

    def test_a_use_ends_the_pick_and_is_remembered(self):
        """ST37, the owner's choice: the newer choice wins."""
        _activate()
        ssh_targets.put(_target(name="other"))
        ssh_targets.put(_target(name="third"))
        ssh_targets.pick_for_launch("other")
        ssh_targets.use("third")
        assert ssh_targets.launch_pick() is None
        assert ssh_targets.active()[0].name == "third"
        assert ssh_targets.load().active == "third"

    def test_a_rename_follows_the_pick(self):
        _activate()
        ssh_targets.put(_target(name="other"))
        ssh_targets.pick_for_launch("other")
        ssh_targets.rename("other", _target(name="renamed"))
        assert ssh_targets.launch_pick() == "renamed"
        assert ssh_targets.active()[0].name == "renamed"

    def test_deleting_the_pick_leaves_no_target_active(self):
        """ST39, the owner's choice: the remembered target does not take
        over on a machine the session did not start on."""
        _activate()
        ssh_targets.put(_target(name="other"))
        ssh_targets.pick_for_launch("other")
        ssh_targets.delete("other")
        target, reason = ssh_targets.active()
        assert target is None
        assert "picked for this launch with `--ssh-target` was deleted" in reason
        assert "`/ssh use NAME`" in reason
        assert ssh_targets.active_name() is None
        assert ssh_targets.launch_pick() is None
        assert ssh_targets.load().active == "box"

    def test_a_new_target_of_the_deleted_name_is_not_picked(self):
        """ST20's reason for the pick too: a name given again is another
        machine, maybe."""
        _activate()
        ssh_targets.put(_target(name="other"))
        ssh_targets.pick_for_launch("other")
        ssh_targets.delete("other")
        ssh_targets.put(_target(name="other", host="elsewhere.invalid"))
        assert ssh_targets.active()[0] is None

    def test_deleting_another_target_keeps_the_pick(self):
        _activate()
        ssh_targets.put(_target(name="other"))
        ssh_targets.pick_for_launch("other")
        ssh_targets.delete("box")
        assert ssh_targets.active()[0].name == "other"

    def test_a_failed_write_leaves_the_pick_as_it_was(self, monkeypatch):
        _activate()
        ssh_targets.put(_target(name="other"))
        ssh_targets.pick_for_launch("other")

        def refuse(*_a, **_k):
            raise OSError("read-only")

        monkeypatch.setattr(ssh_targets, "write_json_atomic", refuse)
        with pytest.raises(ssh_targets.TargetsError):
            ssh_targets.use("box")
        with pytest.raises(ssh_targets.TargetsError):
            ssh_targets.delete("other")
        assert ssh_targets.launch_pick() == "other"

    def test_the_backend_rereads_when_the_pick_is_made(self, monkeypatch):
        """The pick writes nothing, and still reaches a backend that had
        read the remembered target (ST12)."""
        set_posture(monkeypatch, allow_ssh_backend=True)
        _activate()
        ssh_targets.put(_target(name="other", host="other.invalid",
                                host_key=KEY_LINE.replace(HOST,
                                                          "other.invalid")))
        assert sandbox.ssh_target_status()[0].startswith("SSH: box")
        ssh_targets.pick_for_launch("other")
        assert sandbox.ssh_target_status()[0].startswith("SSH: other")


class TestTheListSaysWhichIsForThisLaunch:
    """ST41: the picker's rows and `--ssh list`'s say it."""

    def test_the_pick_and_the_remembered_one_are_marked(self):
        _activate()
        ssh_targets.put(_target(name="other"))
        ssh_targets.pick_for_launch("other")
        saved = ssh_targets.load()
        assert ssh_targets.row(saved, "other").startswith(
            "other (active for this launch) -- ")
        assert ssh_targets.row(saved, "box").startswith(
            "box (remembered for the next launch) -- ")

    def test_a_pick_that_is_the_remembered_one_is_just_active(self):
        _activate()
        ssh_targets.pick_for_launch("box")
        assert ssh_targets.row(ssh_targets.load(), "box").startswith(
            "box (active) -- ")

    def test_after_a_deleted_pick_nothing_is_marked_active(self):
        _activate()
        ssh_targets.put(_target(name="other"))
        ssh_targets.pick_for_launch("other")
        ssh_targets.delete("other")
        row = ssh_targets.row(ssh_targets.load(), "box")
        assert "(active" not in row
        assert "(remembered for the next launch)" in row

    def test_the_launch_line_says_so_and_the_sidebar_does_not(
            self, monkeypatch):
        set_posture(monkeypatch, allow_ssh_backend=True)
        monkeypatch.setattr(sandbox, "_ssh_binary", lambda: "/usr/bin/ssh")
        _activate()
        ssh_targets.put(_target(name="other", host="other.invalid",
                                host_key=KEY_LINE.replace(HOST,
                                                          "other.invalid")))
        ssh_targets.pick_for_launch("other")
        label, detail = sandbox.ssh_target_status()
        assert label == f"SSH: other ({USER}@other.invalid)"
        assert detail.endswith("It was picked for this launch with "
                               "--ssh-target; `box` is remembered for the "
                               "next launch.")

    def test_with_none_remembered_it_says_so(self, monkeypatch):
        set_posture(monkeypatch, allow_ssh_backend=True)
        ssh_targets.put(_target())
        ssh_targets.pick_for_launch("box")
        assert sandbox.ssh_target_status()[1].endswith(
            "none is remembered for the next launch.")

    def test_a_pick_that_is_remembered_adds_nothing(self, monkeypatch):
        set_posture(monkeypatch, allow_ssh_backend=True)
        _activate()
        ssh_targets.pick_for_launch("box")
        assert "--ssh-target" not in sandbox.ssh_target_status()[1]


# ===========================================================================
class TestTheLaunchFlag:
    """`--ssh-target NAME` through main(): checked before anything runs."""

    def test_the_pick_holds_for_the_launch_and_is_not_written(
            self, startup, monkeypatch):  # noqa: F811
        import main

        set_posture(monkeypatch, allow_ssh_backend=True)
        _activate()
        ssh_targets.put(_target(name="other"))
        assert main.main(["--ssh-target", "other"]) in (0, None)
        assert "run_chat" in startup
        assert ssh_targets.launch_pick() == "other"
        assert ssh_targets.load().active == "box"

    def test_with_the_backend_off_it_is_refused(self, startup, monkeypatch,  # noqa: F811
                                                capsys):
        """ST38, the owner's choice: a flag that would do nothing is
        refused, naming the setting."""
        import main

        set_posture(monkeypatch, allow_ssh_backend=False)
        _activate()
        assert main.main(["--ssh-target", "box"]) == 2
        err = capsys.readouterr().err
        assert "the SSH backend is off" in err
        assert "allow_ssh_backend" in err
        assert "run_chat" not in startup and "create_db" not in startup
        assert ssh_targets.launch_pick() is None

    def test_a_name_not_saved_is_an_argument_error(self, startup,  # noqa: F811
                                                   monkeypatch, capsys):
        import main

        set_posture(monkeypatch, allow_ssh_backend=True)
        _activate()
        with pytest.raises(SystemExit) as exit_info:
            main.main(["--ssh-target", "ghost"])
        assert exit_info.value.code == 2
        assert startup == []
        err = capsys.readouterr().err
        assert "--ssh-target ghost: there is no SSH target called `ghost`" \
            in err
        assert "`--ssh list`" in err

    def test_a_preset_that_turns_ssh_off_is_refused_before_it_is_written(
            self, startup, monkeypatch, capsys):  # noqa: F811
        """CP9: a refused command line writes nothing, and every preset
        turns the SSH backend off."""
        import main

        written = []
        monkeypatch.setattr(main, "_stage_preset",
                            lambda name: written.append(name) or (None, {}))
        set_posture(monkeypatch, allow_ssh_backend=True)
        _activate()
        with pytest.raises(SystemExit) as exit_info:
            main.main(["--preset", "hardened", "--ssh-target", "box"])
        assert exit_info.value.code == 2
        assert written == [] and startup == []
        assert "--preset hardened turns the SSH backend off" in \
            capsys.readouterr().err

    def test_with_ssh_it_is_refused(self, startup, capsys):  # noqa: F811
        import main

        _activate()
        with pytest.raises(SystemExit):
            main.main(["--ssh", "list", "--ssh-target", "box"])
        assert "--ssh runs by itself" in capsys.readouterr().err
        assert startup == []

    def test_it_reaches_the_tui(self, startup, tui_launch,  # noqa: F811
                                monkeypatch):
        """§101: the pick is made below the posture, before the branch, so
        the TUI's backend reads it."""
        import main

        set_posture(monkeypatch, allow_ssh_backend=True)
        _activate()
        ssh_targets.put(_target(name="other"))
        main.main(["--tui", "--ssh-target", "other"])
        assert "run_tui" in startup
        assert ssh_targets.launch_pick() == "other"

    def test_the_ssh_launch_line_names_the_pick(self, monkeypatch):
        import main

        set_posture(monkeypatch, allow_ssh_backend=True)
        _activate()
        ssh_targets.put(_target(name="other"))
        ssh_targets.pick_for_launch("other")
        line = main._ssh_target_line()
        assert line.startswith("[ssh] SSH commands go to the target other")
        assert "picked for this launch with --ssh-target" in line


class TestTheRelaunch:
    """ST37, ST39: a /config restart carries the pick only while it
    holds."""

    REQUEST = types.SimpleNamespace(thread_id=None, provider=None, model=None)

    def _argv(self, *flags):
        import main

        return main.relaunch_argv(self.REQUEST, ["main.py", *flags])[2:]

    def test_the_pick_is_carried(self):
        _activate()
        ssh_targets.put(_target(name="other"))
        ssh_targets.pick_for_launch("other")
        assert self._argv("--tui", "--ssh-target", "other") == [
            "--tui", "--ssh-target", "other"]

    def test_a_renamed_pick_is_carried_under_its_new_name(self):
        _activate()
        ssh_targets.put(_target(name="other"))
        ssh_targets.pick_for_launch("other")
        ssh_targets.rename("other", _target(name="renamed"))
        assert self._argv("--tui", "--ssh-target=other") == [
            "--tui", "--ssh-target", "renamed"]

    @pytest.mark.parametrize("ended_by", ["use", "delete"])
    def test_an_ended_pick_is_not_carried(self, ended_by):
        _activate()
        ssh_targets.put(_target(name="other"))
        ssh_targets.pick_for_launch("other")
        if ended_by == "use":
            ssh_targets.use("box")
        else:
            ssh_targets.delete("other")
        assert self._argv("--tui", "--ssh-target", "other") == ["--tui"]

    def test_without_a_pick_nothing_is_added(self):
        assert self._argv("--tui") == ["--tui"]


# ===========================================================================
class TestTheVerbs:
    """`--ssh`'s usage, and what it refuses before asking anything."""

    @pytest.mark.parametrize("words", [["frob"], ["use"], ["edit"],
                                       ["delete"], ["add", "extra"],
                                       ["list", "x"]])
    def test_a_wrong_spelling_prints_the_usage(self, cli, words):
        code, out, _ = cli(words)
        assert code == 2
        assert out.strip() == ("Usage: --ssh list | use NAME | add | edit "
                               "NAME | delete NAME")

    def test_an_unreadable_file_is_never_written(self, cli):
        os.makedirs(os.path.dirname(ssh_targets.store_path()), exist_ok=True)
        open(ssh_targets.store_path(), "w").write("not json")
        code, out, _ = cli(["use", "box"])
        assert code == 1
        assert "cannot be read" in out and "never writes over it" in out
        assert open(ssh_targets.store_path()).read() == "not json"

    def test_the_tui_command_names_the_flag_in_the_cli_chat(self):
        from core.commands import CLI, absent_reason

        reason = absent_reason("ssh", CLI)
        assert "venastine --ssh list" in reason


class TestList:
    def test_an_empty_store_says_how_to_add_one(self, cli):
        code, out, _ = cli(["list"])
        assert code == 0
        assert "No SSH targets are saved. `venastine --ssh add` adds one" \
            in out
        assert ssh_targets.store_path() in out

    def test_each_target_with_what_it_holds_and_never_a_value(self, cli):
        _activate()
        ssh_targets.put(_target(name="other", host_key="",
                                stored=(False, True, None)))
        code, out, _ = cli(["list"])
        assert code == 0
        assert f"box (active) -- {USER}@{HOST}:{PORT} in {FOLDER}; keys or " \
               f"agent only" in out
        assert "other -- " in out
        assert "stored: login password; the rest unchecked; no host key" \
            in out

    def test_no_active_target_is_said(self, cli):
        ssh_targets.put(_target())
        _code, out, _ = cli(["list"])
        assert "No target is active: `venastine --ssh use NAME` picks one." \
            in out

    def test_the_backend_off_is_said(self, cli, monkeypatch):
        set_posture(monkeypatch, allow_ssh_backend=False)
        _activate()
        _code, out, _ = cli(["list"])
        assert "The SSH backend is off" in out

    def test_a_name_that_would_redraw_the_terminal_is_shown_clean(self, cli):
        """Batch 152's rule: a record someone else wrote is printed
        through `_Visible`, which strips the escape and says so."""
        _activate()
        import json
        path = ssh_targets.store_path()
        data = json.loads(open(path, encoding="utf-8").read())
        data["targets"][f"x{ESC}[2Ky"] = {"host": HOST}
        open(path, "w", encoding="utf-8").write(json.dumps(data))
        _code, out, _ = cli(["list"])
        assert ESC not in out
        assert "[!]" in out


class TestUse:
    def test_it_switches_from_the_next_launch(self, cli):
        _activate()
        ssh_targets.put(_target(name="other"))
        code, out, _ = cli(["use", "other"])
        assert code == 0
        assert f"SSH commands now go to `other` ({USER}@{HOST}), from the " \
               f"next launch." in out
        assert ssh_targets.load().active == "other"

    def test_the_active_one_is_said_to_be(self, cli):
        _activate()
        code, out, _ = cli(["use", "box"])
        assert (code, out.strip()) == (0, "`box` is already the active SSH "
                                          "target.")

    def test_a_name_not_saved_is_refused(self, cli):
        code, out, _ = cli(["use", "ghost"])
        assert code == 1
        assert "There is no SSH target called `ghost`." in out

    def test_the_backend_off_is_said(self, cli, monkeypatch):
        set_posture(monkeypatch, allow_ssh_backend=False)
        ssh_targets.put(_target())
        _code, out, _ = cli(["use", "box"])
        assert "The SSH backend is off" in out


class TestDelete:
    """ST20, ST21: asked first; the secrets go with it."""

    def test_no_keeps_it(self, cli):
        _activate()
        code, out, _ = cli(["delete", "box"], "")
        assert code == 1
        assert "`box` is kept." in out
        assert _saved() is not None

    def test_a_key_only_target_asks_no_passphrase(self, cli, store):  # noqa: F811
        ssh_targets.put(_target())
        code, out, script = cli(["delete", "box"], "y")
        assert code == 0
        assert "Deleted the SSH target `box`." in out
        assert _saved() is None
        assert [kind for kind, _ in script.prompts] == ["line"]

    def test_its_secrets_go_with_it(self, cli, store):  # noqa: F811
        secrets.unlock(MASTER)
        secrets.put("ssh.box.login", LOGIN)
        secrets.put("ssh.other.login", LOGIN + "-other")
        secrets.lock()
        ssh_targets.put(_target(stored=(False, True, False)))
        code, out, _ = cli(["delete", "box"], "y", Masked(MASTER))
        assert code == 0
        assert "and the secrets the store holds for it (stored: login " \
               "password)" in out
        assert "Deleted the SSH target `box` and its 1 stored secret." in out
        assert _held() == ["ssh.other.login"]

    def test_a_wrong_passphrase_deletes_nothing(self, cli, store):  # noqa: F811
        ssh_targets.put(_target(stored=(False, None, False)))
        code, out, _ = cli(["delete", "box"], "y", Masked("wrong"))
        assert code == 1
        assert "did not open the secrets store" in out
        assert "`box` was not deleted." in out
        assert _saved() is not None

    def test_the_active_one_says_what_that_leaves(self, cli):
        _activate()
        _code, out, _ = cli(["delete", "box"], "yes")
        assert "It is the active target: SSH commands are refused" in out
        assert "No target is active now" in out

    def test_a_record_that_cannot_be_read_can_be_deleted(self, cli,
                                                         no_store):  # noqa: F811
        import json
        os.makedirs(os.path.dirname(ssh_targets.store_path()), exist_ok=True)
        open(ssh_targets.store_path(), "w", encoding="utf-8").write(
            json.dumps({"version": 1, "targets": {"bad": {"host": "-x"}}}))
        code, _out, _ = cli(["delete", "bad"], "y")
        assert code == 0
        assert ssh_targets.load().empty

    def test_a_name_not_saved_is_said(self, cli):
        code, out, _ = cli(["delete", "ghost"])
        assert (code, "There is no SSH target called `ghost`." in out) == \
            (1, True)


# ===========================================================================
class TestAdd:
    """ST34: the form's fields asked one at a time, each checked as it is
    given, at a terminal only."""

    def test_without_a_terminal_nothing_is_asked(self, cli, monkeypatch):
        monkeypatch.setattr(sys, "stdin", types.SimpleNamespace(
            isatty=lambda: False))
        code, out, script = cli(["add"])
        assert code == 1
        assert "asks its questions at a terminal" in out
        assert script.prompts == []

    def test_a_key_only_target_is_saved_and_made_active(self, cli, home,  # noqa: F811
                                                        no_store):  # noqa: F811
        code, out, script = cli(["add"], *_fields(), "")
        assert code == 0
        saved = _saved()
        assert (saved.host, saved.user, saved.port, saved.remote_workspace,
                saved.host_key, saved.stored) == (
            HOST, USER, PORT, FOLDER, KEY_LINE, (False, False, False))
        assert ssh_targets.load().active == "box"
        assert "Saved the new SSH target `box`" in out
        assert "It is the active target: SSH commands go there from the " \
               "next launch." in out
        assert all(kind == "line" for kind, _ in script.prompts)

    def test_the_prompts_come_in_the_form_s_order(self, cli, home, no_store):  # noqa: F811
        _code, _out, script = cli(["add"], *_fields(), "")
        labels = [prompt.split(" [")[0].split(":")[0].split(" (")[0]
                  for _kind, prompt in script.prompts[:6]]
        assert labels == ["Name", "Host", "User to log in as", "Port",
                          "Key file", "Remote folder"]

    def test_a_bad_answer_is_explained_and_asked_again(self, cli, home,  # noqa: F811
                                                       no_store):  # noqa: F811
        code, out, _ = cli(
            ["add"], "box", HOST, USER, "abc", str(PORT), "", "~/work",
            FOLDER, "p", KEY_LINE, "", "", "", "")
        assert code == 0
        assert "The port is a whole number from 1 to 65535." in out
        assert "The remote folder must be an absolute path" in out
        assert _saved().remote_workspace == FOLDER

    def test_a_required_field_left_empty_is_asked_again(self, cli, home,  # noqa: F811
                                                        no_store):  # noqa: F811
        code, out, _ = cli(["add"], "box", "", HOST, *_fields()[2:], "")
        assert code == 0
        assert "A target needs a host." in out

    def test_a_name_already_saved_is_asked_again(self, cli, home, no_store):  # noqa: F811
        ssh_targets.put(_target())
        code, out, _ = cli(["add"], "box", "box2", *_fields()[1:], "")
        assert code == 0
        assert "There is already an SSH target called `box`; `--ssh edit " \
               "box` edits it." in out
        assert _saved("box2") is not None

    def test_a_key_file_not_on_this_machine_is_asked_again(self, cli, home,  # noqa: F811
                                                           no_store, tmp_path):  # noqa: F811
        key = tmp_path / "id_test"
        key.write_text("k")
        answers = _fields()
        answers[4:5] = [str(tmp_path / "missing"), str(key)]
        code, out, _ = cli(["add"], *answers, "")
        assert code == 0
        assert "is not a file on this machine" in out
        assert _saved().identity_file == str(key)

    @pytest.mark.parametrize("ended", [EOFError, KeyboardInterrupt])
    def test_ctrl_d_or_ctrl_c_saves_nothing(self, cli, home, ended):  # noqa: F811
        code, out, _ = cli(["add"], "box", HOST, ended)
        assert code == 1
        assert "Nothing was saved." in out
        assert ssh_targets.load().empty

    def test_enter_does_not_move_commands_off_an_active_target(
            self, cli, home, no_store):  # noqa: F811
        """ST40, the owner's choice: [y/N] when another is active."""
        _activate(_target(name="first"))
        _code, _out, script = cli(["add"], *_fields(), "")
        assert script.asked("in place of `first`? [y/N]")
        assert ssh_targets.load().active == "first"

    def test_yes_moves_them(self, cli, home, no_store):  # noqa: F811
        _activate(_target(name="first"))
        cli(["add"], *_fields(), "y")
        assert ssh_targets.load().active == "box"

    def test_with_none_active_enter_makes_it_active(self, cli, home,  # noqa: F811
                                                    no_store):  # noqa: F811
        _code, _out, script = cli(["add"], *_fields(), "")
        assert script.asked("Make it the active target, where SSH commands "
                            "go? [Y/n]")
        assert ssh_targets.load().active == "box"

    def test_no_keeps_none_active(self, cli, home, no_store):  # noqa: F811
        cli(["add"], *_fields(), "n")
        assert ssh_targets.load().active is None

    def test_a_target_saved_with_no_key_says_so(self, cli, home, no_store):  # noqa: F811
        answers = _fields()
        answers[6:8] = [""]
        code, out, _ = cli(["add"], *answers, "")
        assert code == 0
        assert "no host key pinned yet" in out


class TestTheSecrets:
    """ST36: a question about each, a value only at a masked prompt."""

    def _answers(self, *secret_answers):
        return [*_fields()[:8], *secret_answers]

    def test_a_login_password_makes_a_store_and_is_stored(self, cli, home,  # noqa: F811
                                                          no_store):  # noqa: F811
        code, out, script = cli(
            ["add"], *self._answers("", "y", Masked(LOGIN), "", ""),
            Masked(MASTER))
        assert code == 0
        assert script.asked("Choose a master passphrase")
        assert _value("ssh.box.login") == LOGIN.encode()
        assert _flags() == (False, True, False)
        assert "login password stored" in out
        assert LOGIN not in out

    def test_sudo_can_use_the_login_password(self, cli, home, store):  # noqa: F811
        code, out, script = cli(
            ["add"], *self._answers("", "y", Masked(LOGIN), "l", ""),
            Masked(MASTER))
        assert code == 0
        assert script.asked("Store one, use the login password, or neither? "
                            "[y/l/N]")
        assert _value("ssh.box.sudo") == LOGIN.encode()
        assert "sudo password set to the login password" in out

    def test_sudo_is_not_offered_the_login_password_without_one(
            self, cli, home, no_store):  # noqa: F811
        _code, _out, script = cli(["add"], *self._answers("", "", ""), "")
        assert script.asked("sudo password: none stored. Store one? [y/N]")
        assert not script.asked("use the login password")

    def test_a_value_the_store_refuses_is_explained_and_asked_again(
            self, cli, home, no_store):  # noqa: F811
        code, out, _ = cli(
            ["add"], *self._answers("y", Masked("ab"), Masked("long-enough"),
                                    "", ""), "", Masked(MASTER))
        assert code == 0
        assert "The key passphrase cannot be stored" in out
        assert _value("ssh.box.key_passphrase") == b"long-enough"

    def test_nothing_typed_keeps_what_is_there(self, cli, home, no_store):  # noqa: F811
        code, out, _ = cli(["add"], *self._answers("y", Masked(""), "", ""),
                           "")
        assert code == 0
        assert "Nothing was typed, so the key passphrase is unchanged." in out
        assert _flags() == (False, False, False)

    def test_no_terminal_at_the_masked_prompt_saves_nothing(self, cli, home,  # noqa: F811
                                                            no_store):  # noqa: F811
        code, out, _ = cli(["add"], *self._answers("y", Masked(None)))
        assert code == 1
        assert "Nothing was saved." in out
        assert ssh_targets.load().empty

    def test_a_declined_new_passphrase_saves_nothing(self, cli, home,  # noqa: F811
                                                     no_store):  # noqa: F811
        """ST19: a dismissal saves nothing, the target included."""
        code, out, _ = cli(
            ["add"], *self._answers("", "y", Masked(LOGIN), "", ""),
            Masked(""))
        assert code == 1
        assert "No master passphrase was chosen" in out
        assert ssh_targets.load().empty

    def test_a_wrong_passphrase_saves_nothing(self, cli, home, store):  # noqa: F811
        code, out, _ = cli(
            ["add"], *self._answers("", "y", Masked(LOGIN), "", ""),
            Masked("wrong"))
        assert code == 1
        assert "did not open the secrets store" in out
        assert ssh_targets.load().empty


class TestEdit:
    def test_enter_keeps_every_field(self, cli, home, no_store):  # noqa: F811
        _activate()
        before = _saved()
        code, out, script = cli(["edit", "box"], "", "", "", "", "", "", "",
                                "", "", "")
        assert code == 0
        assert _saved() == before
        assert script.asked(f"Host [{HOST}]: ")
        assert not script.asked("Make it the active target")

    def test_dash_clears_the_key_file(self, cli, home, no_store, tmp_path):  # noqa: F811
        key = tmp_path / "id_test"
        key.write_text("k")
        _activate(_target(identity_file=str(key)))
        _code, _out, script = cli(["edit", "box"], "", "", "", "", "-", "",
                                  "", "", "", "")
        assert script.asked(f"[{key}] (- clears it): ")
        assert _saved().identity_file == ""

    def test_a_rename_moves_its_secrets(self, cli, home, store):  # noqa: F811
        secrets.unlock(MASTER)
        secrets.put("ssh.box.login", LOGIN)
        secrets.lock()
        _activate(_target(stored=(False, True, False)))
        code, out, _ = cli(["edit", "box"], "renamed", "", "", "", "", "",
                           "", "", "", "", Masked(MASTER))
        assert code == 0
        assert _held() == ["ssh.renamed.login"]
        assert ssh_targets.load().active == "renamed"
        assert "Renamed the SSH target `box` to `renamed`" in out

    def test_a_stored_secret_can_be_removed(self, cli, home, store):  # noqa: F811
        secrets.unlock(MASTER)
        secrets.put("ssh.box.login", LOGIN)
        secrets.lock()
        _activate(_target(stored=(False, True, False)))
        _code, out, script = cli(["edit", "box"], *[""] * 7, "", "d", "",
                                 Masked(MASTER))
        assert script.asked("Login password: stored. Keep, replace or "
                            "remove it? [K/r/d]")
        assert _held() == []
        assert _flags() == (False, False, False)
        assert "login password removed" in out

    def test_an_unchecked_secret_is_kept_without_a_passphrase(self, cli,
                                                              home, store):  # noqa: F811
        _activate(_target(stored=(None, None, None)))
        code, _out, script = cli(["edit", "box"], *[""] * 10)
        assert code == 0
        assert script.asked("not yet checked (the secrets store is locked)")
        assert all(kind == "line" for kind, _ in script.prompts)

    def test_a_name_not_saved_is_said(self, cli):
        code, out, _ = cli(["edit", "ghost"])
        assert code == 1
        assert "There is no SSH target called `ghost`." in out

    def test_a_record_that_cannot_be_read_points_at_delete(self, cli):
        import json
        os.makedirs(os.path.dirname(ssh_targets.store_path()), exist_ok=True)
        open(ssh_targets.store_path(), "w", encoding="utf-8").write(
            json.dumps({"version": 1, "targets": {"bad": {"host": "-x"}}}))
        code, out, _ = cli(["edit", "bad"])
        assert code == 1
        assert "`--ssh delete bad`" in out


# ===========================================================================
class TestTheImport:
    """ST35: the aliases of ~/.ssh/config, offered first."""

    def test_no_config_means_no_question(self, cli, home, no_store):  # noqa: F811
        _code, _out, script = cli(["add"], *_fields(), "")
        assert not script.asked("Number to import")

    def test_an_alias_fills_the_fields_and_the_empty_name(self, cli, home,  # noqa: F811
                                                          no_store):  # noqa: F811
        _config(home, f"Host mybox\n  HostName {HOST}\n  User {USER}\n"
                      f"  Port {PORT}\n  ForwardAgent yes\n")
        code, out, script = cli(["add"], "1", *[""] * 5, FOLDER, "p",
                                KEY_LINE, "", "", "", "")
        assert code == 0
        assert f"1  mybox -- {USER}@{HOST}:{PORT}" in out
        assert "Filled in from mybox in ~/.ssh/config" in out
        assert "forwardagent" in out.lower()
        saved = _saved("mybox")
        assert (saved.host, saved.user, saved.port) == (HOST, USER, PORT)
        assert script.asked("Name [mybox]: ")

    def test_a_jump_host_alias_fills_nothing_and_asks_again(self, cli, home,  # noqa: F811
                                                            no_store):  # noqa: F811
        _config(home, "Host inner\n  ProxyJump bastion\n"
                      f"Host plain\n  HostName {HOST}\n")
        code, out, _ = cli(["add"], "1", "", *_fields(), "")
        assert code == 0
        assert "inner was not imported: it needs ProxyJump" in out
        assert "Nothing was filled in." in out

    def test_a_number_out_of_range_is_asked_again(self, cli, home, no_store):  # noqa: F811
        _config(home, f"Host mybox\n  HostName {HOST}\n")
        _code, out, _ = cli(["add"], "9", "", *_fields(), "")
        assert "Type a number from 1 to 1, or press Enter." in out


class TestTheHostKey:
    """ST35: fetch, copy from known_hosts, paste, or later; nothing pinned
    until the save."""

    def _fields_to_key(self, name="box"):
        return [name, HOST, USER, str(PORT), "", FOLDER]

    @pytest.fixture
    def fetched(self, monkeypatch):
        calls = []

        def fake(host, port, user):
            calls.append((host, port, user))
            return KEYS, ""

        monkeypatch.setattr(sandbox, "fetch_host_keys", fake)
        return calls

    def test_a_fetched_key_is_listed_with_its_check_and_pinned(
            self, cli, home, no_store, fetched):  # noqa: F811
        keys = ssh_targets.host_keys(KEYS)
        code, out, _ = cli(["add"], *self._fields_to_key(), "f", "2",
                           "", "", "", "")
        assert code == 0
        assert fetched == [(HOST, PORT, USER)]
        for number, key in enumerate(keys, 1):
            assert f"  {number}  {key.kind}  {key.fingerprint}" in out
            assert f"on the server: {key.server_check}" in out
        assert _saved().host_key == keys[1].line

    def test_enter_at_the_list_pins_nothing_and_asks_again(
            self, cli, home, no_store, fetched):  # noqa: F811
        code, _out, _ = cli(["add"], *self._fields_to_key(), "f", "", "",
                            "", "", "", "")
        assert code == 0
        assert _saved().host_key == ""

    def test_a_fetch_that_fails_is_said(self, cli, home, no_store,  # noqa: F811
                                        monkeypatch):
        monkeypatch.setattr(sandbox, "fetch_host_keys", lambda *a: (
            "", "No host key was fetched from x port 22. ssh said: refused"))
        _code, out, _ = cli(["add"], *self._fields_to_key(), "f", "", "",
                            "", "", "")
        assert "ssh said: refused" in out

    def test_a_changed_key_is_said_plainly(self, cli, home, no_store,  # noqa: F811
                                           monkeypatch):
        """ST33: the pinned key is none of those offered."""
        others = "\n".join(line for line in THREE.values()
                           if line != KEY_LINE)
        monkeypatch.setattr(sandbox, "fetch_host_keys",
                            lambda *a: (others, ""))
        _activate()
        _code, out, _ = cli(["edit", "box"], *[""] * 6, "f", "1", "", "",
                            "")
        assert f"[!] None of these is the key pinned now (ssh-ed25519 " \
               f"{FINGERPRINT})" in out
        assert "check on the server before you pick one" in out
        assert _saved().host_key == ssh_targets.host_keys(others)[0].line

    def test_the_pinned_key_among_them_is_marked_and_not_warned(
            self, cli, home, no_store, fetched):  # noqa: F811
        _activate()
        _code, out, _ = cli(["edit", "box"], *[""] * 6, "f", "", "", "",
                            "", "")
        assert f"{FINGERPRINT}  (pinned now)" in out
        assert "None of these" not in out
        assert _saved().host_key == KEY_LINE

    def test_a_key_is_copied_from_known_hosts(self, cli, home, no_store):  # noqa: F811
        (home / ".ssh" / "known_hosts").write_text(KEY_LINE + "\n")
        code, out, _ = cli(["add"], *self._fields_to_key(), "k", "1", "",
                           "", "", "")
        assert code == 0
        assert _saved().host_key == KEY_LINE
        assert FINGERPRINT in out

    def test_known_hosts_with_no_key_for_it_is_said(self, cli, home,  # noqa: F811
                                                    no_store):  # noqa: F811
        (home / ".ssh" / "known_hosts").write_text(
            _line("elsewhere.invalid", "ssh-ed25519") + "\n")
        _code, out, _ = cli(["add"], *self._fields_to_key(), "k", "", "",
                            "", "", "")
        assert f"holds no key for [{HOST}]:{PORT}" in out

    def test_a_pasted_line_for_another_host_is_refused(self, cli, home,  # noqa: F811
                                                       no_store):  # noqa: F811
        wrong = _line("elsewhere.invalid", "ssh-ed25519")
        code, out, _ = cli(["add"], *self._fields_to_key(), "p", wrong,
                           "p", KEY_LINE, "", "", "", "")
        assert code == 0
        assert "That line cannot be pinned" in out
        assert _saved().host_key == KEY_LINE

    def test_dash_removes_the_pin(self, cli, home, no_store):  # noqa: F811
        _activate()
        _code, _out, script = cli(["edit", "box"], *[""] * 6, "-", "", "",
                                  "")
        assert script.asked("Choice, or Enter to keep it: ")
        assert _saved().host_key == ""

    def test_an_unknown_choice_is_asked_again(self, cli, home, no_store):  # noqa: F811
        _code, out, _ = cli(["add"], *self._fields_to_key(), "x", "", "",
                            "", "", "")
        assert "Type one of" in out


# ===========================================================================
class TestTheTuiFollowsThePick:
    """ST37, ST39, ST41 in the TUI."""

    @pytest.fixture
    def picked(self, monkeypatch):
        set_posture(monkeypatch, allow_ssh_backend=True)
        monkeypatch.setattr(sandbox, "_ssh_binary", lambda: "/usr/bin/ssh")
        _activate()
        ssh_targets.put(_target(name="other", host="other.invalid",
                                host_key=KEY_LINE.replace(HOST,
                                                          "other.invalid")))
        ssh_targets.pick_for_launch("other")

    @pytest.mark.asyncio
    async def test_ssh_use_ends_the_pick_and_remembers(self, picked):
        from tui.app import _cmd_ssh

        ssh_targets.put(_target(name="third"))
        app = _app()
        async with app.run_test() as pilot:
            _cmd_ssh(app, "use third")
            await pilot.pause()
            said = _text(app)
        assert "It replaces `other`, which --ssh-target picked for this " \
               "launch, and is remembered for the next." in said
        assert ssh_targets.launch_pick() is None
        assert ssh_targets.load().active == "third"

    @pytest.mark.asyncio
    async def test_ssh_use_of_the_pick_remembers_it(self, picked):
        from tui.app import _cmd_ssh

        app = _app()
        async with app.run_test() as pilot:
            _cmd_ssh(app, "use other")
            await pilot.pause()
            said = _text(app)
        assert "It is remembered for the next launch too." in said
        assert ssh_targets.load().active == "other"

    @pytest.mark.asyncio
    async def test_the_picker_marks_both(self, picked):
        app = _app()
        async with app.run_test() as pilot:
            picker = await _picker(app, pilot)
            rows = " | ".join(text for _name, text in picker._rows)
        assert "other (active for this launch)" in rows
        assert "box (remembered for the next launch)" in rows

    @pytest.mark.asyncio
    async def test_deleting_the_pick_leaves_none_active(self, picked):
        from tui.screens import ConfirmScreen
        from tui.widgets import SshTargetLine

        app = _app()
        async with app.run_test() as pilot:
            form = await _form(app, pilot, "other")
            await _press(pilot, form, "delete")
            assert await settle(pilot, lambda: isinstance(app.screen,
                                                          ConfirmScreen))
            body = str(app.screen._body)
            app.screen.dismiss(True)
            assert await settle(pilot, lambda: _saved("other") is None)
            line = str(app.query_one("#ssh-target-line",
                                     SshTargetLine).render())
        assert "It is the active target: SSH commands are refused" in body
        assert line == "SSH: no target -- /ssh"
        assert ssh_targets.active()[0] is None

    @pytest.mark.asyncio
    async def test_the_form_of_the_pick_offers_save_and_use(self, picked):
        """"Save and use" would remember it, so it is offered."""
        from textual.widgets import Button

        app = _app()
        async with app.run_test() as pilot:
            form = await _form(app, pilot, "other")
            assert form.query("#ssh-save-use").first(Button) is not None


# ===========================================================================
class TestOneCopyForBothShells:
    """ST10: what a save means is `ssh_targets`', so the shells cannot
    drift."""

    def test_the_words_for_the_secrets_are_one_tuple(self):
        from tui import screens

        assert screens.SSH_SECRET_WORDS is ssh_targets.SECRET_WORDS

    @pytest.mark.parametrize("field, value, form_field", [
        ("name", "has space", {"name": "has space"}),
        ("host", "", {"host": ""}),
        ("host", "-oProxyCommand=x", {"host": "-oProxyCommand=x"}),
        ("user", "", {"user": ""}),
        ("user", "bad user", {"user": "bad user"}),
        ("remote_workspace", "", {"remote_workspace": ""}),
        ("remote_workspace", "~/work", {"remote_workspace": "~/work"}),
        ("identity_file", "/no/such/key", {"identity_file": "/no/such/key"}),
    ])
    def test_a_field_s_sentence_is_the_form_s(self, field, value,
                                              form_field):
        """`field_problem` says what `form_problem` says for the same
        mistake, so the CLI and the TUI explain it alike."""
        whole = ssh_targets.form_problem(_target(host_key="", **form_field))
        assert ssh_targets.field_problem(field, value) == whole

    @pytest.mark.parametrize("field, value", [
        ("name", "box"), ("host", HOST), ("user", USER), ("port", "22"),
        ("identity_file", ""), ("remote_workspace", FOLDER)])
    def test_a_good_value_has_no_problem(self, field, value):
        assert ssh_targets.field_problem(field, value) == ""

    @pytest.mark.parametrize("value", ["0", "65536", "x", "", "-1"])
    def test_a_port_that_is_not_one(self, value):
        assert ssh_targets.field_problem("port", value) == \
            "The port is a whole number from 1 to 65535."

    def test_an_unknown_field_is_a_bug(self):
        with pytest.raises(ValueError):
            ssh_targets.field_problem("colour", "red")

    def test_the_key_rows_are_the_screen_s(self):
        keys = ssh_targets.host_keys(KEYS)
        row = ssh_targets.key_row(keys[0], keys[0].line)
        assert row == (f"{keys[0].kind}  {keys[0].fingerprint}  (pinned now)\n"
                       f"  on the server: {keys[0].server_check}")

    def test_no_warning_without_a_pin_or_with_it_among_them(self):
        keys = ssh_targets.host_keys(KEYS)
        assert ssh_targets.changed_key_warning("", keys) == ""
        assert ssh_targets.changed_key_warning(keys[2].line, keys) == ""


def test_base64_line_helpers_agree():
    """The fixtures' own sanity: `_line` and `_fp` describe one key."""
    line = _line("h", "ssh-ed25519")
    key = ssh_targets.host_keys(line)[0]
    assert key.fingerprint == _fp("ssh-ed25519")
    assert base64.b64decode(line.split()[2])
