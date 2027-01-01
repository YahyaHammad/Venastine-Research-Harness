"""
test_ssh_import.py

ROADMAP_v3 §149, batch 342 (ST6, ST7, ST27-ST33): what fills an SSH target's
form for you -- an alias imported from `~/.ssh/config`, and a host key fetched
from the server or copied from `~/.ssh/known_hosts`, each confirmed by a
person before it is pinned.

The config reader is held to what `ssh -G` resolved for synthetic files
(measured in batch 342: 73 lines agreed, the one difference the `Match` block
the import skips and names). The fetch is held to the argv that measured
stopping before login against a real sshd; here `subprocess.run` is a fake
that answers as that server did, so nothing touches the network. HOME is
this test's own folder, so no real `~/.ssh` is read.
"""

import base64
import hashlib
import os
import subprocess  # nosec B404 - for the fake's CompletedProcess and TimeoutExpired; nothing is started
import threading

import pytest

import ssh_targets
from security import sandbox
from tests.conftest import settle
from tests.test_ssh_menu import (
    FINGERPRINT,
    HASHED_LINE,
    HOST,
    KEY_LINE,
    PORT,
    USER,
    _activate,
    _app,
    _error,
    _fill,
    _form,
    _new_form,
    _press,
    _saved,
    _target,
)

ED25519 = KEY_LINE.split(" ", 1)[1]          # "ssh-ed25519 AAAA..."
ESC = "\x1b"


def _blob(kind: str, filler: bytes) -> bytes:
    """A key's bytes as the parser checks them: its type, length-prefixed,
    then anything."""
    return len(kind).to_bytes(4, "big") + kind.encode() + filler


def _line(hosts: str, kind: str, filler: bytes = b"\x01" * 40) -> str:
    return f"{hosts} {kind} {base64.b64encode(_blob(kind, filler)).decode()}"


def _fp(kind: str, filler: bytes = b"\x01" * 40) -> str:
    digest = hashlib.sha256(_blob(kind, filler)).digest()
    return "SHA256:" + base64.b64encode(digest).decode().rstrip("=")


@pytest.fixture
def home(tmp_path, monkeypatch):
    """This test's own home, with an empty `.ssh` in it."""
    folder = tmp_path / "home"
    (folder / ".ssh").mkdir(parents=True)
    monkeypatch.setenv("HOME", str(folder))
    monkeypatch.setenv("USERPROFILE", str(folder))
    return folder


def _config(home, text: str, name: str = "config"):
    path = home / ".ssh" / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def _resolve(home, name: str, text: str = None) -> ssh_targets.Alias:
    if text is not None:
        _config(home, text)
    path = ssh_targets.ssh_config_path()
    reader = ssh_targets._ConfigReader(name, os.path.dirname(path), {})
    reader.read(path)
    return ssh_targets._alias(reader, name)


# ===========================================================================
class TestTheConfigIsReadAsSshReadsIt:
    """ST6: `Host` blocks in file order, the first value winning, `Include`
    followed. Each case is one `ssh -G` measured on the same text."""

    def test_the_first_value_wins_across_blocks(self, home):
        alias = _resolve(home, "box", "Host box\n  HostName 10.0.0.5\n"
                                      "  User alice\n  Port 2200\n"
                                      "Host *\n  User someone\n  Port 2299\n")
        assert (alias.host, alias.user, alias.port) == ("10.0.0.5", "alice",
                                                        2200)

    def test_a_star_block_first_wins_over_a_later_specific_one(self, home):
        alias = _resolve(home, "box", "Host *\n  User everyone\n"
                                      "Host box\n  User alice\n")
        assert alias.user == "everyone"

    def test_lines_before_the_first_host_apply_to_every_host(self, home):
        alias = _resolve(home, "box", "User early\nHost box\n  User late\n")
        assert alias.user == "early"

    def test_a_host_pattern_matches_the_name_as_typed(self, home):
        """Measured with `ssh -G`, on this machine's ssh and in WSL: `Host
        MyBox` does not apply to `mybox`."""
        text = "Host MyBox\n  HostName mixed.example\n"
        assert _resolve(home, "MyBox", text).host == "mixed.example"
        assert _resolve(home, "mybox").host == "mybox"

    def test_a_negated_pattern_rules_the_block_out(self, home):
        text = "Host * !box2\n  User notbox2\nHost box2\n  User u2\n"
        assert _resolve(home, "box2", text).user == "u2"
        assert _resolve(home, "other").user == "notbox2"

    def test_wildcards_and_several_patterns_on_one_line(self, home):
        text = "Host a b c?\n  HostName abc.example\n"
        assert _resolve(home, "b", text).host == "abc.example"
        assert _resolve(home, "c1").host == "abc.example"
        assert _resolve(home, "c12").host == "c12"

    def test_no_host_name_means_the_alias_is_the_host(self, home):
        assert _resolve(home, "plain", "Host plain\n  User me\n").host == \
            "plain"

    def test_equals_quotes_comments_and_a_windows_path(self, home):
        text = ("Host eq\n"
                "  HostName=10.1.1.1\n"
                "  User = equser   # who logs in\n"
                "  IdentityFile \"C:\\Users\\me\\.ssh\\my key\"\n")
        alias = _resolve(home, "eq", text)
        assert (alias.host, alias.user) == ("10.1.1.1", "equser")
        assert alias.identity_file == "C:\\Users\\me\\.ssh\\my key"

    @pytest.mark.parametrize("value, words", [
        ('a b', ["a", "b"]),
        ('"a b" c', ["a b", "c"]),
        ("'a \"b\"'", ['a "b"']),
        ('a\\ b', ["a b"]),
        ('C:\\x\\y', ["C:\\x\\y"]),
        ('a\\\\b', ["a\\b"]),
        ('a #rest', ["a"]),
        ('a#b', ["a#b"]),
    ])
    def test_values_are_split_as_ssh_splits_them(self, value, words):
        assert ssh_targets._config_words(value) == words


# ===========================================================================
class TestInclude:
    """ST6's `Include`, measured: read in the state of the block it sits
    in."""

    def test_a_relative_include_is_read_from_the_config_folder_in_order(
            self, home):
        _config(home, "Host inc1\n  HostName from-a\n  User auser\n",
                "conf.d/a.conf")
        _config(home, "Host inc1\n  HostName from-b\n  Port 2201\n",
                "conf.d/b.conf")
        alias = _resolve(home, "inc1", "Include conf.d/*.conf\n")
        assert (alias.host, alias.user, alias.port) == ("from-a", "auser",
                                                        2201)

    def test_an_include_in_a_block_that_applies_is_read(self, home):
        _config(home, "HostName from-inner.example\n", "inner.conf")
        text = "Host inner*\n  Include inner.conf\n"
        assert _resolve(home, "innerhost", text).host == "from-inner.example"

    def test_an_include_in_a_block_that_does_not_apply_reads_nothing(
            self, home):
        """Not even the included file's own `Host` blocks: measured,
        `ssh -G plainname` gave `hostname plainname`."""
        _config(home, "Host plainname\n  HostName from-inner.example\n",
                "inner.conf")
        text = "Host inner*\n  Include inner.conf\n"
        assert _resolve(home, "plainname", text).host == "plainname"
        assert [a.name for a in ssh_targets.config_aliases()] == []

    def test_an_include_that_loops_stops_at_ssh_s_depth_and_says_so(
            self, home):
        alias = _resolve(home, "box", "Include config\nHost box\n  User me\n")
        assert alias.user == "me"
        assert any("16 files deep" in note for note in alias.notes)

    def test_an_include_that_matches_nothing_is_silent(self, home):
        alias = _resolve(home, "box", "Include nothing/*.conf\n"
                                      "Host box\n  User me\n")
        assert alias.user == "me" and alias.notes == ()


# ===========================================================================
class TestWhatTheImportDoesNotCarry:
    """ST6's Match and jump hosts, ST30's list, ST32's key files."""

    def test_a_match_block_is_skipped_and_named(self, home):
        alias = _resolve(home, "matched", "Match host matched\n"
                                          "  User matchuser\n"
                                          "Host matched\n  User hostuser\n")
        assert alias.user == "hostuser"
        assert any("Match blocks are not read" in note and "line 1" in note
                   for note in alias.notes)

    def test_a_jump_host_refuses_the_import(self, home):
        alias = _resolve(home, "jump", "Host jump\n  ProxyJump bastion\n")
        assert "ProxyJump bastion" in alias.refusal
        assert "straight to its host" in alias.refusal
        assert alias.summary == alias.refusal

    def test_a_proxy_command_refuses_the_import(self, home):
        alias = _resolve(home, "p", "Host p\n  ProxyCommand nc %h %p\n")
        assert "ProxyCommand nc %h %p" in alias.refusal

    def test_proxy_jump_none_first_wins(self, home):
        alias = _resolve(home, "nojump", "Host nojump\n  ProxyJump none\n"
                                         "Host *\n  ProxyJump bastion\n")
        assert alias.refusal == ""

    def test_the_keywords_not_carried_are_listed_in_order(self, home):
        alias = _resolve(home, "box", "ForwardAgent yes\nHost box\n"
                                      "  HostName h\n  LocalForward 8080 x:80\n"
                                      "  IdentitiesOnly yes\n")
        (note,) = [n for n in alias.notes if n.startswith("Not carried")]
        assert note == ("Not carried, since commands run with `-F none`: "
                        "ForwardAgent, LocalForward, IdentitiesOnly.")

    def test_the_first_key_file_on_this_machine_is_taken(self, home):
        (home / ".ssh" / "id_second").write_text("k", encoding="utf-8")
        alias = _resolve(home, "box", "Host box\n"
                                      "  IdentityFile ~/.ssh/id_first\n"
                                      "  IdentityFile ~/.ssh/id_second\n"
                                      "Host *\n  IdentityFile ~/.ssh/id_all\n")
        assert alias.identity_file == "~/.ssh/id_second"
        (note,) = [n for n in alias.notes if "key files" in n]
        assert "names 3 key files" in note and "first on this machine" in note
        assert "~/.ssh/id_first, ~/.ssh/id_all" in note

    def test_with_no_key_file_here_the_first_is_taken_as_written(self, home):
        alias = _resolve(home, "box", "Host box\n  IdentityFile ~/.ssh/a\n"
                                      "  IdentityFile ~/.ssh/b\n")
        assert alias.identity_file == "~/.ssh/a"
        assert any("none is on this machine" in n for n in alias.notes)

    def test_no_key_file_leaves_the_field_empty(self, home):
        assert _resolve(home, "box", "Host box\n  User me\n").identity_file \
            == ""

    def test_tokens_are_filled_in_as_ssh_fills_them(self, home, monkeypatch):
        monkeypatch.setattr(ssh_targets.getpass, "getuser", lambda: "local")
        monkeypatch.setenv("KEYDIR", "keys")
        alias = _resolve(home, "tok", "Host tok\n  HostName %h.example.com\n"
                                      "  User tokuser\n  Port 2022\n"
                                      "  IdentityFile ~/${KEYDIR}/%h_%r_%p_%n_"
                                      "%u_%%\n")
        assert alias.host == "tok.example.com"
        assert alias.identity_file == \
            "~/keys/tok.example.com_tokuser_2022_tok_local_%"

    def test_a_token_the_import_does_not_know_is_named(self, home):
        alias = _resolve(home, "box", "Host box\n  IdentityFile ~/.ssh/%C\n")
        assert alias.identity_file == "~/.ssh/%C"
        assert any("%C" in note for note in alias.notes)

    def test_no_user_is_ssh_s_default_the_login_name(self, home, monkeypatch):
        monkeypatch.setattr(ssh_targets.getpass, "getuser", lambda: "local")
        alias = _resolve(home, "box", "Host box\n  HostName h\n")
        assert alias.user == "local"
        assert any("sets no User" in note for note in alias.notes)

    def test_a_port_that_is_not_one_is_left_at_22(self, home):
        alias = _resolve(home, "box", "Host box\n  Port ssh\n")
        assert alias.port == 22
        assert any("Port ssh is not a port number" in n for n in alias.notes)


# ===========================================================================
class TestTheAliasList:
    """ST29: the names the file spells out, in file order."""

    def test_literal_names_in_file_order_includes_too(self, home):
        _config(home, "Host inc2\n  HostName i2\n", "conf.d/x.conf")
        _config(home, "Host b a\n  HostName ab\nHost *.corp !x\n  User u\n"
                      "Host b\n  User again\nMatch all\n"
                      "Host *\nInclude conf.d/*\n")
        assert [a.name for a in ssh_targets.config_aliases()] == ["b", "a",
                                                                 "inc2"]

    def test_each_row_is_resolved(self, home):
        _config(home, "Host box\n  HostName 10.0.0.5\n  User alice\n"
                      "  Port 2200\n  IdentityFile ~/.ssh/id_box\n")
        (alias,) = ssh_targets.config_aliases()
        assert alias.summary == "alice@10.0.0.5:2200, key ~/.ssh/id_box"

    def test_a_missing_file_raises(self, home):
        with pytest.raises(FileNotFoundError):
            ssh_targets.config_aliases()

    def test_the_file_is_the_users_own(self, home):
        assert ssh_targets.ssh_config_path() == os.path.join(
            str(home), ".ssh", "config")


# ===========================================================================
class TestKnownHosts:
    """ST31: the user's own file, matched as ssh matches it, and the key
    pinned under the plain name."""

    def _write(self, home, *lines):
        (home / ".ssh" / "known_hosts").write_text("\n".join(lines) + "\n",
                                                   encoding="utf-8")

    def test_a_plain_entry_on_another_port(self, home):
        self._write(home, KEY_LINE)
        (key,) = ssh_targets.known_host_keys(HOST, PORT)
        assert key.line == KEY_LINE and key.fingerprint == FINGERPRINT

    def test_a_hashed_entry_is_pinned_under_the_plain_name(self, home):
        self._write(home, HASHED_LINE)
        (key,) = ssh_targets.known_host_keys(HOST, PORT)
        assert key.line == KEY_LINE

    def test_a_wildcard_entry_is_pinned_under_the_plain_name(self, home):
        self._write(home, f"[*.example.invalid]:2222 {ED25519}")
        (key,) = ssh_targets.known_host_keys(HOST, PORT)
        assert key.line == KEY_LINE

    def test_port_22_is_the_bare_host(self, home):
        self._write(home, f"{HOST},10.0.0.5 {ED25519}")
        (key,) = ssh_targets.known_host_keys(HOST, 22)
        assert key.line == f"{HOST} {ED25519}"
        assert ssh_targets.known_host_keys(HOST, PORT) == []

    def test_a_negated_pattern_rules_the_line_out(self, home):
        self._write(home, f"*.example.invalid,!{HOST} {ED25519}")
        assert ssh_targets.known_host_keys(HOST, 22) == []

    def test_a_revoked_key_is_never_offered(self, home):
        self._write(home, KEY_LINE, f"@revoked * {ED25519}")
        assert ssh_targets.known_host_keys(HOST, PORT) == []

    def test_a_cert_authority_line_is_not_a_host_key(self, home):
        self._write(home, f"@cert-authority *.example.invalid {ED25519}")
        assert ssh_targets.known_host_keys(HOST, 22) == []

    def test_several_types_in_order_a_repeat_once_bad_lines_skipped(
            self, home):
        rsa = _line(f"[{HOST}]:2222", "ssh-rsa")
        self._write(home, "# a comment", KEY_LINE, "garbage", rsa,
                    HASHED_LINE, f"[{HOST}]:2222 ssh-ed25519 !!notbase64",
                    _line("other.invalid", "ssh-rsa", b"\x02" * 40))
        keys = ssh_targets.known_host_keys(HOST, PORT)
        assert [k.kind for k in keys] == ["ssh-ed25519", "ssh-rsa"]
        assert keys[1].fingerprint == _fp("ssh-rsa")
        assert keys[1].server_check == \
            "ssh-keygen -lf /etc/ssh/ssh_host_rsa_key.pub"

    def test_a_missing_file_raises(self, home):
        with pytest.raises(FileNotFoundError):
            ssh_targets.known_host_keys(HOST, PORT)

    def test_a_pinned_line_whose_negation_matches_is_refused(self):
        """The same negation rule, now kept by the pin check too: ssh would
        never use such a line."""
        line = f"[*.example.invalid]:2222,![{HOST}]:2222 {ED25519}"
        assert "ssh looks this target's key up" in \
            ssh_targets.host_key_problem(line, HOST, PORT)


# ===========================================================================
class TestTheKeysOffered:
    """ST7, ST33: each key with its fingerprint and the server's check, and
    whether the pinned one is among them."""

    def test_each_type_names_the_server_file_that_prints_it(self):
        lines = "\n".join([KEY_LINE, _line("h", "ecdsa-sha2-nistp256"),
                           _line("h", "ssh-dss")])
        checks = [k.server_check for k in ssh_targets.host_keys(lines)]
        assert checks[0] == "ssh-keygen -lf /etc/ssh/ssh_host_ed25519_key.pub"
        assert checks[1] == "ssh-keygen -lf /etc/ssh/ssh_host_ecdsa_key.pub"
        assert "ssh_host_*_key.pub" in checks[2]

    def test_pinned_among(self):
        keys = ssh_targets.host_keys(KEY_LINE)
        assert ssh_targets.pinned_among("", keys) is None
        assert ssh_targets.pinned_among(KEY_LINE, keys) is True
        other = _line(f"[{HOST}]:2222", "ssh-ed25519")
        assert ssh_targets.pinned_among(other, keys) is False


# ===========================================================================
class FakeSsh:
    """`subprocess.run` for the fetch, answering as the measured sshd did:
    the key for the family asked written to the known_hosts file the argv
    names, and `Permission denied` -- or, for a family the server lacks,
    ssh's own "no matching host key type found"."""

    def __init__(self, keys: dict, fail: str = ""):
        self.keys = keys
        self.fail = fail
        self.calls = []

    @staticmethod
    def options(argv) -> dict:
        return dict(argv[i + 1].split("=", 1) for i, word in enumerate(argv)
                    if word == "-o")

    def __call__(self, argv, **kwargs):
        self.calls.append((list(argv), kwargs))
        if self.fail:
            return subprocess.CompletedProcess(argv, 255, b"",
                                               self.fail.encode())
        options = self.options(argv)
        line = self.keys.get(options["HostKeyAlgorithms"].split(",")[0])
        if line is None:
            return subprocess.CompletedProcess(
                argv, 255, b"", b"Unable to negotiate with 127.0.0.1 port "
                                b"2222: no matching host key type found. "
                                b"Their offer: ssh-rsa")
        with open(options["UserKnownHostsFile"], "w", encoding="utf-8") as f:
            f.write(line + "\n")
        return subprocess.CompletedProcess(
            argv, 255, b"", b"agent@host: Permission denied (publickey).")


THREE = {"ssh-ed25519": KEY_LINE,
         "ecdsa-sha2-nistp256": _line(f"[{HOST}]:2222", "ecdsa-sha2-nistp256"),
         "rsa-sha2-512": _line(f"[{HOST}]:2222", "ssh-rsa")}


@pytest.fixture
def fake_ssh(monkeypatch):
    def install(keys=THREE, fail=""):
        fake = FakeSsh(keys, fail)
        monkeypatch.setattr(sandbox, "_ssh_binary", lambda: "ssh-under-test")
        monkeypatch.setattr(sandbox.subprocess, "run", fake)
        return fake
    return install


class TestTheFetch:
    """ST7, ST27, ST28: the backend's own ssh, every login method off, one
    connection per key type."""

    def test_every_type_is_fetched_in_order(self, fake_ssh):
        fake = fake_ssh()
        text, problem = sandbox.fetch_host_keys(HOST, PORT, USER)
        assert problem == ""
        assert [k.kind for k in ssh_targets.host_keys(text)] == [
            "ssh-ed25519", "ecdsa-sha2-nistp256", "ssh-rsa"]
        families = [FakeSsh.options(argv)["HostKeyAlgorithms"]
                    for argv, _kw in fake.calls]
        assert families == list(sandbox._SSH_FETCH_FAMILIES)

    def test_the_argv_stops_before_login(self, fake_ssh):
        """The options that measured ending at `Permission denied` with no
        credential offered and nothing run."""
        fake = fake_ssh()
        sandbox.fetch_host_keys(HOST, PORT, USER)
        argv, kwargs = fake.calls[0]
        options = FakeSsh.options(argv)
        assert argv[:3] == ["ssh-under-test", "-F", "none"]
        for name in ("PubkeyAuthentication", "PasswordAuthentication",
                     "KbdInteractiveAuthentication", "GSSAPIAuthentication",
                     "HostbasedAuthentication"):
            assert options[name] == "no", name
        assert options["BatchMode"] == "yes"
        assert options["StrictHostKeyChecking"] == "accept-new"
        assert options["HashKnownHosts"] == "no"
        assert argv[-3:] == ["-N", "--", f"{USER}@{HOST}"]
        assert argv[argv.index("-p") + 1] == str(PORT)
        assert kwargs["stdin"] is subprocess.DEVNULL
        assert kwargs["timeout"] > int(options["ConnectTimeout"])

    def test_the_known_hosts_files_are_throwaway_and_removed(self, fake_ssh):
        fake = fake_ssh()
        sandbox.fetch_host_keys(HOST, PORT, USER)
        options = FakeSsh.options(fake.calls[0][0])
        known, empty = options["UserKnownHostsFile"], \
            options["GlobalKnownHostsFile"]
        assert os.path.dirname(known) == os.path.dirname(empty)
        assert not os.path.exists(os.path.dirname(known))
        assert os.path.expanduser("~") not in known

    def test_a_type_the_server_lacks_is_skipped(self, fake_ssh):
        fake_ssh({"rsa-sha2-512": THREE["rsa-sha2-512"]})
        text, problem = sandbox.fetch_host_keys(HOST, PORT, USER)
        assert problem == "" and text == THREE["rsa-sha2-512"]

    def test_a_host_that_does_not_answer_is_asked_once(self, fake_ssh):
        fake = fake_ssh(fail="ssh: connect to host 192.0.2.1 port 22: "
                             "Connection timed out")
        text, problem = sandbox.fetch_host_keys(HOST, PORT, USER)
        assert text == "" and len(fake.calls) == 1
        assert "Connection timed out" in problem and HOST in problem

    def test_no_key_at_all_says_so(self, fake_ssh):
        fake_ssh({})
        text, problem = sandbox.fetch_host_keys(HOST, PORT, USER)
        assert text == "" and "offered no ed25519, ECDSA or RSA" in problem

    @pytest.mark.parametrize("host, user, words", [
        ("-oProxyCommand=calc", USER, "option"),
        (HOST, "-oProxyCommand=calc", "option"),
        (HOST, "", "user"),
        ("two words", USER, "space"),
    ])
    def test_a_host_or_user_ssh_would_misread_is_never_run(
            self, fake_ssh, host, user, words):
        fake = fake_ssh()
        text, problem = sandbox.fetch_host_keys(host, PORT, user)
        assert text == "" and words in problem and fake.calls == []

    def test_no_ssh_program(self, fake_ssh, monkeypatch):
        fake = fake_ssh()
        monkeypatch.setattr(sandbox, "_ssh_binary", lambda: "")
        text, problem = sandbox.fetch_host_keys(HOST, PORT, USER)
        assert "ssh_binary" in problem and fake.calls == []

    def test_a_timeout_still_reads_what_was_written(self, fake_ssh,
                                                    monkeypatch):
        """A server that let the account in with no credential: `-N` runs
        nothing, the bound ends it, and the key it wrote is kept."""
        fake = fake_ssh()

        def hangs(argv, **kwargs):
            fake(argv, **kwargs)
            raise subprocess.TimeoutExpired(argv, kwargs["timeout"])

        monkeypatch.setattr(sandbox.subprocess, "run", hangs)
        text, problem = sandbox.fetch_host_keys(HOST, PORT, USER)
        assert problem == "" and len(ssh_targets.host_keys(text)) == 3

    def test_ssh_that_cannot_start(self, fake_ssh, monkeypatch):
        fake_ssh()

        def cannot(argv, **kwargs):
            raise OSError("no such file")

        monkeypatch.setattr(sandbox.subprocess, "run", cannot)
        text, problem = sandbox.fetch_host_keys(HOST, PORT, USER)
        assert text == "" and "could not be run" in problem


# ===========================================================================
async def _aliases(app, pilot, form):
    from tui.screens import SshAliasScreen

    await _press(pilot, form, "import")
    assert await settle(pilot, lambda: isinstance(app.screen, SshAliasScreen))
    return app.screen


async def _key_list(app, pilot):
    from tui.screens import SshHostKeyScreen

    assert await settle(pilot, lambda: isinstance(app.screen,
                                                  SshHostKeyScreen))
    return app.screen


def _value(form, field: str) -> str:
    from textual.widgets import Input, TextArea

    widget = form.query_one(f"#ssh-{field}")
    return widget.text if isinstance(widget, TextArea) else \
        form.query_one(f"#ssh-{field}", Input).value


def _static(screen, widget_id: str) -> str:
    from textual.widgets import Static

    return str(screen.query_one(f"#{widget_id}", Static).visual)


class TestTheFormImports:
    """ST6, ST29, ST30, ST32, through the form."""

    @pytest.mark.asyncio
    async def test_picking_an_alias_fills_the_address(self, home,
                                                      monkeypatch):
        from tui.screens import SshFormScreen

        monkeypatch.setattr(ssh_targets.getpass, "getuser", lambda: "local")
        _config(home, "ForwardAgent yes\nHost box\n  HostName 10.0.0.5\n"
                      "  Port 2200\n")
        app = _app()
        async with app.run_test() as pilot:
            form = await _new_form(app, pilot)
            picker = await _aliases(app, pilot, form)
            picker.dismiss(picker._aliases[0])
            assert await settle(pilot, lambda: app.screen is form)
            assert [_value(form, f) for f in ("name", "host", "user", "port",
                                              "identity")] == [
                "box", "10.0.0.5", "local", "2200", ""]
            note = _static(form, "ssh-note")
            assert form.query_one("#ssh-note").display
            assert "Filled in from box" in note and "ForwardAgent" in note
            assert "sets no User" in note
            assert isinstance(app.screen, SshFormScreen)
        assert ssh_targets.load().empty

    @pytest.mark.asyncio
    async def test_an_edited_target_keeps_its_name(self, home):
        _config(home, "Host other\n  HostName o.example\n  User u\n")
        _activate()
        app = _app()
        async with app.run_test() as pilot:
            form = await _form(app, pilot, "box")
            picker = await _aliases(app, pilot, form)
            picker.dismiss(picker._aliases[0])
            assert await settle(pilot, lambda: app.screen is form)
            assert _value(form, "name") == "box"
            assert _value(form, "host") == "o.example"
            assert _value(form, "folder") == "/home/agent/work"
            assert _value(form, "host-key") == KEY_LINE
        assert _saved().host == HOST

    @pytest.mark.asyncio
    async def test_a_jump_host_alias_fills_nothing(self, home):
        _config(home, "Host jump\n  HostName internal\n  ProxyJump bastion\n")
        app = _app()
        async with app.run_test() as pilot:
            form = await _new_form(app, pilot)
            picker = await _aliases(app, pilot, form)
            assert "ProxyJump bastion" in _plain_rows(picker)
            picker.dismiss(picker._aliases[0])
            assert await settle(pilot, lambda: app.screen is form)
            assert _value(form, "host") == "" and _value(form, "name") == ""
            assert "jump was not imported" in _error(form)
            assert "Nothing was filled in" in _error(form)

    @pytest.mark.asyncio
    async def test_no_config_file_says_so(self, home):
        app = _app()
        async with app.run_test() as pilot:
            form = await _new_form(app, pilot)
            await _press(pilot, form, "import")
            assert app.screen is form
            assert "There is no" in _error(form) and "to import from" in \
                _error(form)

    @pytest.mark.asyncio
    async def test_only_wildcards_is_nothing_to_import(self, home):
        _config(home, "Host *\n  User u\n")
        app = _app()
        async with app.run_test() as pilot:
            form = await _new_form(app, pilot)
            await _press(pilot, form, "import")
            assert "names no host without a wildcard" in _error(form)

    @pytest.mark.asyncio
    async def test_a_control_sequence_in_the_file_never_reaches_a_field(
            self, home):
        _config(home, f"Host box\n  HostName a{ESC}[31mb\n  User u\n")
        app = _app()
        async with app.run_test() as pilot:
            form = await _new_form(app, pilot)
            picker = await _aliases(app, pilot, form)
            picker.dismiss(picker._aliases[0])
            assert await settle(pilot, lambda: app.screen is form)
            assert ESC not in _value(form, "host")

    @pytest.mark.asyncio
    async def test_escape_on_the_list_changes_nothing(self, home):
        _config(home, "Host box\n  HostName h\n  User u\n")
        app = _app()
        async with app.run_test() as pilot:
            form = await _new_form(app, pilot)
            await _aliases(app, pilot, form)
            await pilot.press("escape")
            assert await settle(pilot, lambda: app.screen is form)
            assert _value(form, "host") == ""


def _plain_rows(screen) -> str:
    from textual.widgets import Static

    return " ".join(str(s.visual) for s in screen.query(Static))


class TestTheFormFetches:
    """ST7, ST27, ST28, ST33, through the form."""

    @pytest.mark.asyncio
    async def test_a_fetched_key_is_picked_and_saving_pins_it(
            self, monkeypatch):
        asked = []

        def fetch(host, port, user):
            asked.append((host, port, user))
            return "\n".join(THREE.values()), ""

        monkeypatch.setattr(sandbox, "fetch_host_keys", fetch)
        _activate(_target(host_key=""))
        app = _app()
        async with app.run_test() as pilot:
            form = await _form(app, pilot, "box")
            await _press(pilot, form, "fetch")
            keys = await _key_list(app, pilot)
            rows = _plain_rows(keys)
            assert FINGERPRINT in rows and "ssh_host_ed25519_key.pub" in rows
            assert not keys.query("#ssh-keys-changed")
            keys.dismiss(keys._keys[2].line)
            assert await settle(pilot, lambda: app.screen is form)
            assert _value(form, "host-key") == THREE["rsa-sha2-512"]
            assert "picked" in _static(form, "ssh-key-words")
            assert _saved().host_key == ""
            await _press(pilot, form, "save")
            assert await settle(pilot, lambda: app.screen is not form)
        assert asked == [(HOST, PORT, USER)]
        assert _saved().host_key == THREE["rsa-sha2-512"]

    @pytest.mark.asyncio
    async def test_cancel_after_a_pick_pins_nothing(self, monkeypatch):
        monkeypatch.setattr(sandbox, "fetch_host_keys",
                            lambda *a: (KEY_LINE, ""))
        _activate(_target(host_key=""))
        app = _app()
        async with app.run_test() as pilot:
            form = await _form(app, pilot, "box")
            await _press(pilot, form, "fetch")
            keys = await _key_list(app, pilot)
            keys.dismiss(keys._keys[0].line)
            assert await settle(pilot, lambda: app.screen is form)
            await _press(pilot, form, "cancel")
        assert _saved().host_key == ""

    @pytest.mark.asyncio
    async def test_a_changed_key_is_said_plainly(self, monkeypatch):
        """ST33: the pinned fingerprint is named, and the pin is replaced
        only by a pick and a save."""
        other = _line(f"[{HOST}]:2222", "ssh-ed25519", b"\x09" * 32)
        monkeypatch.setattr(sandbox, "fetch_host_keys",
                            lambda *a: (other, ""))
        _activate()
        app = _app()
        async with app.run_test() as pilot:
            form = await _form(app, pilot, "box")
            await _press(pilot, form, "fetch")
            keys = await _key_list(app, pilot)
            changed = _static(keys, "ssh-keys-changed")
            assert FINGERPRINT in changed and "has changed" in changed
            assert "(pinned now)" not in _plain_rows(keys)

    @pytest.mark.asyncio
    async def test_the_pinned_key_is_marked(self, monkeypatch):
        monkeypatch.setattr(sandbox, "fetch_host_keys",
                            lambda *a: ("\n".join(THREE.values()), ""))
        _activate()
        app = _app()
        async with app.run_test() as pilot:
            form = await _form(app, pilot, "box")
            await _press(pilot, form, "fetch")
            keys = await _key_list(app, pilot)
            assert "(pinned now)" in _plain_rows(keys)
            assert not keys.query("#ssh-keys-changed")

    @pytest.mark.asyncio
    @pytest.mark.parametrize("fields, words", [
        ({"host": ""}, "Type the host first"),
        ({"user": ""}, "Type the user first"),
        ({"port": "70000"}, "whole number"),
    ])
    async def test_what_the_fetch_needs_first(self, monkeypatch, fields,
                                              words):
        asked = []
        monkeypatch.setattr(sandbox, "fetch_host_keys",
                            lambda *a: asked.append(a) or ("", "x"))
        _activate()
        app = _app()
        async with app.run_test() as pilot:
            form = await _form(app, pilot, "box")
            _fill(form, **fields)
            await _press(pilot, form, "fetch")
            assert words in _error(form)
        assert asked == []

    @pytest.mark.asyncio
    async def test_a_failed_fetch_is_said_under_the_form(self, monkeypatch):
        from textual.widgets import Button

        monkeypatch.setattr(sandbox, "fetch_host_keys",
                            lambda *a: ("", "No host key was fetched: nope"))
        _activate()
        app = _app()
        async with app.run_test() as pilot:
            form = await _form(app, pilot, "box")
            await _press(pilot, form, "fetch")
            assert await settle(pilot, lambda: "nope" in _error(form))
            assert app.screen is form
            assert not form.query_one("#ssh-fetch", Button).disabled

    @pytest.mark.asyncio
    async def test_the_button_waits_while_the_network_does(self,
                                                           monkeypatch):
        from textual.widgets import Button

        release = threading.Event()

        def slow(*args):
            release.wait(10)
            return KEY_LINE, ""

        monkeypatch.setattr(sandbox, "fetch_host_keys", slow)
        _activate()
        app = _app()
        async with app.run_test() as pilot:
            form = await _form(app, pilot, "box")
            await _press(pilot, form, "fetch")
            assert form.query_one("#ssh-fetch", Button).disabled
            assert "Fetching the host keys of [build.example.invalid]:2222" \
                in _error(form)
            release.set()
            await _key_list(app, pilot)
            assert not form.query_one("#ssh-fetch", Button).disabled


class TestTheFormCopies:
    """ST31, through the form."""

    @pytest.mark.asyncio
    async def test_a_hashed_entry_is_offered_and_picked(self, home):
        (home / ".ssh" / "known_hosts").write_text(HASHED_LINE + "\n",
                                                   encoding="utf-8")
        _activate(_target(host_key=""))
        app = _app()
        async with app.run_test() as pilot:
            form = await _form(app, pilot, "box")
            await _press(pilot, form, "known-hosts")
            keys = await _key_list(app, pilot)
            assert FINGERPRINT in _plain_rows(keys)
            keys.dismiss(keys._keys[0].line)
            assert await settle(pilot, lambda: app.screen is form)
            assert _value(form, "host-key") == KEY_LINE

    @pytest.mark.asyncio
    async def test_no_file_and_no_entry_are_said(self, home):
        _activate()
        app = _app()
        async with app.run_test() as pilot:
            form = await _form(app, pilot, "box")
            await _press(pilot, form, "known-hosts")
            assert "There is no" in _error(form)
            (home / ".ssh" / "known_hosts").write_text(
                f"other.invalid {ED25519}\n", encoding="utf-8")
            await _press(pilot, form, "known-hosts")
            assert "holds no key for [build.example.invalid]:2222" in \
                _error(form)
