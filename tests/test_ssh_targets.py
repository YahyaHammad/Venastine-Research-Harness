"""
test_ssh_targets.py

ROADMAP_v3 §149, batch 339: the SSH targets store (ST2), the names its
secrets go by (ST3), the active target and a switch (ST8, ST12), and the
retired `ssh_*` keys of `config.yaml` -- imported once, then not read
(ST9, ST13-ST15).

Every test here writes the store `isolate_ssh_targets` points
`AGENT_SSH_TARGETS_FILE` at, a file per test. Nothing connects anywhere:
the sandbox tests ask the argv builders and the memo, never `ssh`.
"""

import json
import os

import pytest

import config
import config_edit
import config_schema
import main
import ssh_targets
from security import sandbox
from tests.conftest import save_ssh_target, set_posture

HOST = "box.example.invalid"
OTHER = "other.example.invalid"
KEY = ("# box.example.invalid:22 SSH-2.0-OpenSSH_9.6\n"
       "box.example.invalid ssh-ed25519 "
       "AAAAC3NzaC1lZDI1NTE5AAAAIBrp9674VRsuSNyu4Pwz3XphVg4rHD+BU0k1xLTPhT8G\n")
OTHER_KEY = ("other.example.invalid ssh-ed25519 "
             "AAAAC3NzaC1lZDI1NTE5AAAAIOtherOtherOtherOtherOtherOtherOtherOth\n")


def _target(**over):
    fields = dict(host=HOST, user="agent", port=22, identity_file="",
                  remote_workspace="/srv/work", host_key=KEY)
    fields.update(over)
    return save_ssh_target(**fields)


def _file():
    return ssh_targets.store_path()


def _write_raw(payload):
    os.makedirs(os.path.dirname(_file()), exist_ok=True)
    with open(_file(), "w", encoding="utf-8") as handle:
        handle.write(payload if isinstance(payload, str)
                     else json.dumps(payload))


def _read_raw():
    with open(_file(), encoding="utf-8") as handle:
        return json.load(handle)


# ===========================================================================
class TestWhereTheStoreIs:

    def test_the_variable_names_the_file(self, isolate_ssh_targets):
        assert _file() == str(isolate_ssh_targets)

    def test_without_it_the_file_is_in_the_user_config_folder(
            self, monkeypatch):
        """ST2: `~/.config/venastine`, a critical path, so neither the
        container nor the file tools reach it."""
        from security import protected_paths

        monkeypatch.delenv(ssh_targets.FILE_VARIABLE)
        assert _file() == os.path.join(protected_paths.user_config_dir(),
                                       "ssh_targets.json")

    def test_it_is_resolved_at_call_time(self, monkeypatch, tmp_path):
        monkeypatch.setenv(ssh_targets.FILE_VARIABLE,
                           str(tmp_path / "moved.json"))
        assert _file() == str(tmp_path / "moved.json")

    def test_nothing_is_made_until_something_is_saved(self):
        assert ssh_targets.load().empty
        assert not os.path.exists(_file())


# ===========================================================================
class TestSavingAndReading:

    def test_a_target_round_trips(self):
        saved = _target(identity_file="~/.ssh/id_box", port=2222)
        store = ssh_targets.load()
        assert store.get(HOST) == saved
        assert store.active == HOST

    def test_the_file_holds_no_secret_only_whether_one_is_stored(self):
        """ST2: three flags, never a value."""
        _target(stored=(True, False, None))
        record = _read_raw()["targets"][HOST]
        assert record["stored"] == {"key_passphrase": True, "login": False,
                                    "sudo": None}
        assert set(record) == {"host", "user", "port", "identity_file",
                               "remote_workspace", "host_key", "stored"}

    @pytest.mark.skipif(os.name == "nt", reason="POSIX modes")
    def test_only_its_owner_may_read_or_change_it(self):
        """As the stores beside it, and whatever the umask: it says which
        host a saved secret goes to."""
        old = os.umask(0o002)
        try:
            _target()
        finally:
            os.umask(old)
        assert os.stat(_file()).st_mode & 0o777 == 0o600

    def test_a_record_without_stored_reads_as_not_yet_checked(self):
        """ST13: the reading that asks rather than the one that guesses."""
        _write_raw({"version": 1, "active": HOST,
                    "targets": {HOST: {"host": HOST, "user": "agent"}}})
        target = ssh_targets.load().get(HOST)
        assert target.stored == (None, None, None)
        assert target.holds("login") is None

    def test_deleting_the_active_target_clears_the_choice(self):
        _target()
        assert ssh_targets.delete(HOST)
        store = ssh_targets.load()
        assert store.active is None and store.get(HOST) is None
        assert not ssh_targets.delete(HOST)

    def test_use_refuses_a_name_that_is_not_saved(self):
        with pytest.raises(ssh_targets.TargetsError, match="no SSH target"):
            ssh_targets.use("nowhere")

    def test_use_none_clears_the_choice(self):
        _target()
        ssh_targets.use(None)
        assert ssh_targets.load().active is None

    def test_another_target_is_kept_beside_it(self):
        _target()
        _target(name="second", host=OTHER, host_key=OTHER_KEY)
        store = ssh_targets.load()
        assert store.names == [HOST, "second"]
        assert store.active == "second"


# ===========================================================================
class TestWhatARecordMayHold:
    """A record is read back from a file a person can edit, so each field
    is checked on the way in as well as on the way out."""

    @pytest.mark.parametrize("field, value, says", [
        ("user", "-oProxyCommand=calc", "option"),
        ("host", "-oProxyCommand=calc", "option"),
        ("host", "two words", "space"),
        ("host", "user@box", "@"),
        ("user", "tab\there", "space"),
        ("host", "", "no host"),
        ("remote_workspace", "/srv/\x1b[2Jwork", "control"),
        ("identity_file", "/keys/id\nrm", "control"),
        ("host", "box&calc.invalid", "metacharacter"),
        ("user", "agent|id", "metacharacter"),
        ("identity_file", "C:\\keys\\id%TEMP%", "metacharacter"),
        ("identity_file", "C:\\keys\\id&evil", "metacharacter"),
    ])
    def test_a_field_that_could_change_what_runs_is_refused(
            self, field, value, says):
        """A leading `-` matters most: the target is one argv element, and
        `-oProxyCommand=...` there would be read by ssh as an OPTION and
        run a command on this machine before any connection."""
        with pytest.raises(ssh_targets.TargetsError, match=says):
            _target(name="t", **{field: value})
        assert not os.path.exists(_file())

    @pytest.mark.parametrize("port", [0, 65536, True, "22", 22.0])
    def test_a_port_is_a_whole_number_in_range(self, port):
        with pytest.raises(ssh_targets.TargetsError, match="port"):
            _target(port=port)

    def test_a_host_key_may_span_lines(self):
        """`ssh-keyscan` prints a banner comment above the key, and what it
        prints is what a person pastes."""
        assert _target(host_key=KEY).host_key == KEY

    def test_a_host_key_with_another_control_character_is_refused(self):
        with pytest.raises(ssh_targets.TargetsError, match="control"):
            _target(host_key=KEY + "\x07")

    def test_a_name_follows_the_hosts_rules(self):
        """A host is always a valid name, which is what lets the import
        name a target after its host (ST9)."""
        for host in (HOST, "192.0.2.7", "fe80::1%eth0", "[::1]"):
            assert ssh_targets.name_problem(host) == ""
        assert "space" in ssh_targets.name_problem("my box")

    @pytest.mark.parametrize("host, why", [
        ("ssh://box.example.invalid", "`/`"), ("box/x", "`/`"),
        ("box.example.invalid:2222", "port has a field"),
        ("192.0.2.7:22", "port has a field"), ("[::1]:22", "port has a field")])
    def test_a_host_is_a_host_and_nothing_else(self, host, why):
        assert why in ssh_targets.field_problem("host", host)
        with pytest.raises(ssh_targets.TargetsError, match=why):
            ssh_targets.target_from_record("t", {"host": host, "user": "u"})

    def test_an_address_in_the_users_place_is_refused(self):
        assert "read as an address" in ssh_targets.field_problem(
            "user", "ssh://agent")

    @pytest.mark.parametrize("host, user", [
        (HOST, "agent"), ("192.0.2.7", "DOMAIN\\agent"), ("::1", "agent"),
        ("[2001:db8::1]", "agent"), ("fe80::1%eth0", "agent"),
        ("gateway.example.invalid", "agent:box"),
        ("gateway.example.invalid", "agent/box")])
    def test_what_ssh_takes_there_still_passes(self, host, user):
        assert ssh_targets.field_problem("host", host) == ""
        assert ssh_targets.field_problem("user", user) == ""

    def test_one_bad_record_does_not_take_the_rest_with_it(self):
        _write_raw({"version": 1, "active": "good", "targets": {
            "good": {"host": HOST, "user": "agent"},
            "bad": {"host": "-oProxyCommand=calc"}}})
        store = ssh_targets.load()
        assert store.get("good") is not None
        assert "option" in store.problems["bad"]
        assert store.names == ["bad", "good"]

    def test_a_write_leaves_a_record_it_cannot_read_as_it_was(self):
        bad = {"host": "-oProxyCommand=calc", "future_field": 1}
        _write_raw({"version": 1, "active": None,
                    "targets": {"bad": bad}})
        _target()
        assert _read_raw()["targets"]["bad"] == bad

    def test_use_refuses_a_record_that_does_not_validate(self):
        _write_raw({"version": 1, "active": None, "targets": {
            "bad": {"host": "-oProxyCommand=calc"}}})
        with pytest.raises(ssh_targets.TargetsError, match="cannot be used"):
            ssh_targets.use("bad")


# ===========================================================================
class TestAFileThatCannotBeRead:
    """It is reported and never written over: overwriting it would lose
    every target saved in it."""

    @pytest.mark.parametrize("content, says", [
        ("{not json", "not valid JSON"),
        ("[1, 2]", "not a JSON object"),
        (json.dumps({"version": 2, "targets": {}}), "version 2"),
        (json.dumps({"version": 1, "targets": []}), "`targets`"),
        (json.dumps({"version": 1, "active": 3, "targets": {}}), "`active`"),
    ])
    def test_it_is_reported_with_the_reason(self, content, says):
        _write_raw(content)
        store = ssh_targets.load()
        assert says in store.unreadable
        target, reason = ssh_targets.active()
        assert target is None and says in reason and _file() in reason

    def test_no_write_replaces_it(self):
        _write_raw("{not json")
        for change in (lambda: _target(),
                       lambda: ssh_targets.use(None),
                       lambda: ssh_targets.delete(HOST)):
            with pytest.raises(ssh_targets.TargetsError,
                               match="never written over"):
                change()
        with open(_file(), encoding="utf-8") as handle:
            assert handle.read() == "{not json"


# ===========================================================================
class TestTheActiveTarget:

    def test_nothing_saved_says_how_to_add_one(self):
        target, reason = ssh_targets.active()
        assert target is None
        assert "/ssh" in reason and "set up" in reason

    def test_saved_but_none_chosen_says_how_to_pick_one(self):
        _target()
        ssh_targets.use(None)
        target, reason = ssh_targets.active()
        assert target is None and "/ssh use" in reason

    def test_an_active_name_with_no_record_says_so(self):
        _write_raw({"version": 1, "active": "gone", "targets": {
            HOST: {"host": HOST}}})
        target, reason = ssh_targets.active()
        assert target is None and "`gone`" in reason and "not in" in reason

    def test_an_active_record_that_does_not_validate_says_why(self):
        _write_raw({"version": 1, "active": "bad", "targets": {
            "bad": {"host": HOST, "port": 0}}})
        target, reason = ssh_targets.active()
        assert target is None and "`bad`" in reason and "port" in reason


# ===========================================================================
class TestSecretNames:
    """ST3, amending SS58: the TARGET's name, not the host's."""

    def test_each_secret_has_its_name(self):
        assert [ssh_targets.secret_name("box", s)
                for s in ssh_targets.SECRET_SUFFIXES] == [
            "ssh.box.key_passphrase", "ssh.box.login", "ssh.box.sudo"]

    def test_there_is_no_fourth(self):
        with pytest.raises(ValueError):
            ssh_targets.secret_name("box", "token")

    def test_the_sudo_entry_follows_the_active_target(self):
        _target(name="build")
        assert sandbox._sudo_secret_name(sandbox.BACKEND_SSH) == \
            "ssh.build.sudo"

    def test_with_no_target_there_is_no_entry_to_read(self):
        assert sandbox._ssh_secret_name("login") == ""
        assert sandbox._sudo_secret_name(sandbox.BACKEND_SSH) == ""
        assert sandbox._ssh_stored_secrets() == {}


# ===========================================================================
class TestTheBackendReadsTheActiveTarget:
    """ST8 and ST12. Read at the first SSH question, and again only after
    this process changes the store."""

    def test_the_reason_names_the_store_when_nothing_is_set_up(self):
        assert "/ssh" in sandbox._ssh_config_reason()

    def test_a_target_s_missing_fields_name_the_target(self):
        _target(user="", host_key="")
        reason = sandbox._ssh_config_reason()
        assert f"`{HOST}`" in reason and "remote user" in reason

    def test_a_target_with_no_pin_is_told_where_to_fetch_it(self):
        _target(host_key="", port=2200)
        reason = sandbox._ssh_config_reason()
        assert f"`{HOST}`" in reason and "Fetch host key" in reason

    def test_the_target_is_read_once(self):
        _target()
        assert sandbox.ssh_target() == f"agent@{HOST}"
        # Another process rewrites the file: not seen until next launch.
        data = _read_raw()
        data["targets"][HOST]["user"] = "somebody-else"
        _write_raw(data)
        assert sandbox.ssh_target() == f"agent@{HOST}"

    def test_a_change_this_process_writes_is_seen_at_the_next_question(self):
        _target()
        assert sandbox.ssh_target() == f"agent@{HOST}"
        _target(name="second", host=OTHER, host_key=OTHER_KEY)
        assert sandbox.ssh_target() == f"agent@{OTHER}"

    def test_a_switch_forgets_the_probe_and_the_quarantines(self):
        _target()
        sandbox._ssh_active()
        sandbox._ssh_probe = sandbox.SshProbe(f"agent@{HOST}")
        sandbox._ssh_auth_rejected = "refused"
        sandbox._sudo_rejected[sandbox.BACKEND_SSH] = "refused"
        sandbox._sudo_rejected[sandbox.BACKEND_WSL] = "refused too"
        _target(name="second", host=OTHER, host_key=OTHER_KEY)
        assert sandbox._ssh_probe is None
        assert sandbox._ssh_auth_rejected == ""
        assert sandbox.BACKEND_SSH not in sandbox._sudo_rejected
        # A WSL refusal is about another machine and stays.
        assert sandbox._sudo_rejected[sandbox.BACKEND_WSL] == "refused too"

    def test_saving_another_target_resets_nothing(self):
        """The quarantine is there so a refused password is not tried
        again, and adding an unrelated target is no reason to try it."""
        _target()
        sandbox._ssh_active()
        probe = sandbox.SshProbe(f"agent@{HOST}")
        sandbox._ssh_probe = probe
        sandbox._ssh_auth_rejected = "refused"
        before = ssh_targets.load().active
        ssh_targets.put(ssh_targets.Target(name="spare", host=OTHER,
                                           stored=(False, False, False)))
        assert ssh_targets.load().active == before
        assert sandbox._ssh_probe is probe
        assert sandbox._ssh_auth_rejected == "refused"

    def test_a_probe_that_began_before_a_switch_does_not_keep_its_answer(
            self, monkeypatch):
        _target()
        sandbox._ssh_active()
        sandbox._ssh_probe = None
        stale = sandbox.SshProbe(f"agent@{HOST}")

        def probe_then_switch():
            _target(name="second", host=OTHER, host_key=OTHER_KEY)
            return stale

        monkeypatch.setattr(sandbox, "_probe_ssh", probe_then_switch)
        assert sandbox._ssh() is stale
        assert sandbox._ssh_probe is None

    def test_a_known_hosts_file_is_never_handed_to_another_target(self):
        """A probe for the old target that finishes after a switch writes
        its file once the switch has forgotten the old one. The fallback is
        kept against the key it holds, so that file is not handed to the
        new target -- whose pin it does not hold, and against which ssh
        would refuse the host."""
        _target()
        sandbox._ssh_active()
        _target(name="second", host=OTHER, host_key=OTHER_KEY)
        sandbox._ssh_probe = None
        stale = sandbox._write_known_hosts(KEY)
        current = sandbox._ssh_known_hosts()
        try:
            assert current != stale
            with open(current, encoding="utf-8") as handle:
                assert OTHER in handle.read()
        finally:
            for path in (stale, current):
                try:
                    os.unlink(path)
                except OSError:
                    pass

    def test_the_backend_off_reads_no_file(self, monkeypatch):
        """`ssh_enabled()` is asked first everywhere, so a user who never
        turned SSH on pays nothing."""
        set_posture(monkeypatch, allow_ssh_backend=False)
        _write_raw("{not json")
        assert "turned off" in sandbox.ssh_unavailable_reason()
        assert sandbox._ssh_active_memo is None


# ===========================================================================
RETIRED = config_schema.RETIRED_KEYS

#: The six keys as a slice 4 user set them.
OLD_KEYS = {
    "ssh_host": HOST,
    "ssh_user": "agent",
    "ssh_port": 2222,
    "ssh_identity_file": "/keys/id_ed25519",
    "ssh_remote_workspace": "/srv/work",
    "ssh_host_key": KEY,
}


def _import(values, *, secrets_exist=False):
    cleared = []
    lines = ssh_targets.import_retired_keys(
        values, RETIRED, secrets_exist=secrets_exist,
        clear=cleared.extend)
    return lines, cleared


class TestTheRetiredKeysAreImportedOnce:
    """ST9 and ST14."""

    def test_nothing_set_says_nothing_and_writes_nothing(self):
        lines, cleared = _import(dict(RETIRED))
        assert lines == [] and cleared == []
        assert not os.path.exists(_file())

    def test_a_set_host_becomes_the_active_target_named_after_it(self):
        lines, cleared = _import(OLD_KEYS)
        target = ssh_targets.load().get(HOST)
        assert target == ssh_targets.Target(
            name=HOST, host=HOST, user="agent", port=2222,
            identity_file="/keys/id_ed25519", remote_workspace="/srv/work",
            host_key=KEY.strip(), stored=(False, False, False))
        assert ssh_targets.load().active == HOST
        assert sorted(cleared) == sorted(OLD_KEYS)
        assert len(lines) == 1 and f"`{HOST}`" in lines[0]

    def test_its_secrets_keep_the_names_slice_5a_stored_them_under(self):
        _import(OLD_KEYS)
        assert sandbox._ssh_secret_name("login") == f"ssh.{HOST}.login"

    def test_with_a_secrets_store_the_flags_are_not_yet_checked(self):
        """ST13: a locked store cannot say what it holds."""
        _import(OLD_KEYS, secrets_exist=True)
        assert ssh_targets.load().get(HOST).stored == (None, None, None)

    def test_only_the_keys_that_were_set_are_cleared(self):
        values = dict(RETIRED, ssh_host=HOST, ssh_user="agent")
        _, cleared = _import(values)
        assert sorted(cleared) == ["ssh_host", "ssh_user"]

    def test_once_a_target_exists_the_keys_are_not_read(self):
        """ST14. Set again after the import, they are said to be unread
        at every launch until they are cleared."""
        _target(name="mine", host=OTHER, host_key=OTHER_KEY)
        before = _read_raw()
        lines, cleared = _import(OLD_KEYS)
        assert cleared == []
        assert _read_raw() == before
        assert len(lines) == 1 and "not read" in lines[0]
        assert "`ssh_host`" in lines[0] and "/ssh" in lines[0]

    def test_keys_set_without_a_host_import_nothing(self):
        lines, cleared = _import(dict(RETIRED, ssh_user="agent"))
        assert cleared == [] and not os.path.exists(_file())
        assert "not read" in lines[0] and "`ssh_user`" in lines[0]

    def test_a_store_that_cannot_be_read_is_not_written_over(self):
        _write_raw("{not json")
        lines, cleared = _import(OLD_KEYS)
        assert cleared == []
        assert "not imported" in lines[0] and "not valid JSON" in lines[0]
        with open(_file(), encoding="utf-8") as handle:
            assert handle.read() == "{not json"

    def test_a_value_the_store_refuses_is_not_imported(self):
        lines, cleared = _import(dict(OLD_KEYS, ssh_user="-oProxyCommand=x"))
        assert cleared == []
        assert "could not be imported" in lines[0] and "option" in lines[0]
        assert ssh_targets.load().empty

    def test_a_clear_that_fails_keeps_the_import_and_says_so(self):
        def refuse(names):
            raise OSError("read-only install")

        lines = ssh_targets.import_retired_keys(
            OLD_KEYS, RETIRED, secrets_exist=False, clear=refuse)
        assert ssh_targets.load().active == HOST
        assert len(lines) == 2 and "read-only install" in lines[1]

    def test_the_launch_imports_the_values_this_process_bound(
            self, monkeypatch, tmp_path):
        """main.py's half: the values `config` bound at import -- the file
        as the launcher's merge left it -- and `config_edit` clearing them
        in the file."""
        cleared = []
        for name, value in OLD_KEYS.items():
            monkeypatch.setattr(config, name.upper(), value)
        monkeypatch.setattr(config_edit, "clear_retired", cleared.extend)
        monkeypatch.setenv("AGENT_SECRETS_FILE", str(tmp_path / "none.json"))
        lines = main._import_retired_ssh_keys()
        assert ssh_targets.load().active == HOST
        assert sorted(cleared) == sorted(OLD_KEYS)
        assert lines and f"`{HOST}`" in lines[0]


# ===========================================================================
class TestAnImportedTargetConnectsAsTheKeysDid:
    """The pin batch 339 was planned around: a key-and-agent user's argv
    after the import is byte-identical to the one their keys built. The
    literal is slice 4's, written out (commit 84c886b's shape), never
    rebuilt from the module under test."""

    def test_the_whole_argv_is_unchanged(self, monkeypatch):
        _import(OLD_KEYS)
        monkeypatch.setattr(config, "SSH_BINARY", "/usr/bin/ssh")
        monkeypatch.setattr(sandbox, "_ssh_probe", sandbox.SshProbe(
            f"agent@{HOST}", binary="/usr/bin/ssh",
            known_hosts="/run/venastine-kh"))
        argv = sandbox._ssh_argv("true")
        assert argv[:-1] == [
            "/usr/bin/ssh", "-F", "none",
            "-o", "BatchMode=yes",
            "-o", "PreferredAuthentications=publickey",
            "-o", "StrictHostKeyChecking=yes",
            "-o", "UserKnownHostsFile=/run/venastine-kh",
            "-o", "GlobalKnownHostsFile=none",
            "-o", "UpdateHostKeys=no",
            "-o", "ConnectTimeout=10",
            "-o", "ServerAliveInterval=15",
            "-o", "ServerAliveCountMax=3",
            "-i", "/keys/id_ed25519",
            "-o", "IdentitiesOnly=yes",
            "-p", "2222", f"agent@{HOST}",
        ]
        assert argv[-1].startswith("cd -- /srv/work || ")


# ===========================================================================
class TestTheRetiredKeysInConfig:
    """ST9's other half and ST15."""

    def test_each_retired_key_is_still_a_setting(self):
        """Known, so the launcher's merge keeps a user's value for the
        launch that imports it -- the trap measured in batch 338."""
        fields = config_schema.HarnessConfig.model_fields
        assert set(RETIRED) <= set(fields)
        assert "ssh_binary" not in RETIRED
        assert "allow_ssh_backend" not in RETIRED

    def test_the_shipped_file_holds_each_unset(self):
        document = config_schema.read_document(None)
        for name, unset in RETIRED.items():
            assert document[name] == unset, name

    def test_the_shipped_comment_says_they_are_not_read(self):
        with open(config_schema.CONFIG_PATH, encoding="utf-8") as handle:
            text = handle.read()
        block = text[:text.index("ssh_host:")]
        assert "RETIRED" in block[-1500:] and "/ssh" in block[-1500:]
        assert "NEVER asks for, holds or stores a" not in text

    def test_config_shows_them_as_retired(self):
        rows = {row.name: row for row in config_edit.catalogue()}
        for name in RETIRED:
            assert rows[name].retired
            assert rows[name].summary.startswith("retired, see /ssh")
        assert not rows["ssh_binary"].retired

    def test_explain_points_at_ssh(self):
        lines = config_edit.explain("ssh_user")
        assert any("retired and not read" in line and "/ssh" in line
                   for line in lines)

    @pytest.mark.parametrize("name, value", [
        ("ssh_host", HOST), ("ssh_port", 2222), ("ssh_host_key", KEY)])
    def test_a_value_is_refused_and_names_ssh(self, name, value):
        with pytest.raises(ValueError, match="/ssh"):
            config_edit.propose(name, value)

    @pytest.mark.parametrize("name", sorted(RETIRED))
    def test_clearing_is_taken(self, name):
        """ST15: what stops the launch line about a set retired key."""
        proposal = config_edit.propose(name, RETIRED[name])
        assert proposal.after == RETIRED[name]

    def test_clear_retired_writes_them_back_and_keeps_every_comment(
            self, tmp_path, monkeypatch):
        target = tmp_path / "config.yaml"
        with open(config_schema.CONFIG_PATH, encoding="utf-8",
                  newline="") as handle:
            original = handle.read()
        assert original.count("ssh_host: ''") == 1
        assert original.count("ssh_port: 22\n") + \
            original.count("ssh_port: 22\r\n") == 1
        changed = original.replace("ssh_host: ''", f"ssh_host: {HOST}")
        changed = changed.replace("ssh_port: 22", "ssh_port: 2222")
        with open(target, "w", encoding="utf-8", newline="") as handle:
            handle.write(changed)
        monkeypatch.setattr(config_schema, "CONFIG_PATH", str(target))
        config_edit.forget_document()
        config_edit.clear_retired(["ssh_host", "ssh_port"])
        with open(target, encoding="utf-8", newline="") as handle:
            assert handle.read() == original

    def test_clear_retired_refuses_a_key_that_is_not_retired(self):
        with pytest.raises(ValueError, match="not retired"):
            config_edit.clear_retired(["ssh_binary"])


def test_wildcard_matches_is_linear_on_adversarial_patterns():
    """M-08: known_hosts wildcard matching must not backtrack exponentially."""
    import time

    pattern = "*a" * 30 + "b"
    name = "a" * 60
    start = time.monotonic()
    assert ssh_targets._wildcard_matches(name, pattern) is False
    assert time.monotonic() - start < 0.2
    assert ssh_targets._wildcard_matches("[box.example]:2222", "[*.example]:222?") is True
    assert ssh_targets._wildcard_matches("[box.example]:2222", "[*.example]:222") is False
