"""
ROADMAP_v3 §49, slice 4: a command on a remote host (SS46-SS55).

No remote here except where a test says so. `subprocess.Popen` and
`subprocess.run` are patched and the argv, the environment and the
refusals are what is asserted -- test_session_backends.py's discipline for
the container and test_wsl_backend.py's for the distro, for the same
reason: CI has none of the three.

The exceptions are marked `needs_ssh` and run only when the environment
names a host to measure against (VEN_TEST_SSH_*). Each has a synthetic
sibling that runs everywhere, so a CI that skips them still fails if the
rule is removed.

WHAT THIS FILE IS MOSTLY ABOUT is one sentence: nothing on this route is
auto-approved (SS48). Every other backend runs a read-only in-workspace
command unasked, and the reason this one cannot is that "in the
workspace" is a question about a filesystem this process cannot resolve.
"""

import contextlib
import os
import shlex
from unittest.mock import MagicMock, patch

import pytest

import config
from core.session_wake import WHERE_RAN, where_ran
from security import capability, sandbox
from security.capability import CommandProfile
from security.sandbox import (
    BACKEND_CONTAINER,
    BACKEND_SSH,
    BACKEND_WSL,
    HOST_READ,
    INERT,
    SANDBOXED,
    SANDBOXED_NET,
    SandboxUnavailable,
    declared_backend,
)
from tests.conftest import save_ssh_target, set_posture
from tools.builtin import shell

# `subprocess` is reached through `sandbox.subprocess` rather than
# imported here -- test_wsl_backend.py's rule, for its reasons: the
# monkeypatch sites already name it that way, and importing it would add
# a B404 to a file bandit has no baseline entry for.

HOST = "build.example.invalid"
USER = "agent"
PORT = 2222
REMOTE_WS = "/srv/work"
IDENTITY = "/keys/id_ed25519"
# A real `ssh-keyscan` line, shape and all. The `#` banner above it is
# what the tool actually prints and what a user pastes (SS49).
HOST_KEY = (
    "# build.example.invalid:2222 SSH-2.0-OpenSSH_10.2p1\n"
    "[build.example.invalid]:2222 ssh-ed25519 "
    "AAAAC3NzaC1lZDI1NTE5AAAAIBrp9674VRsuSNyu4Pwz3XphVg4rHD+BU0k1xLTPhT8G\n")

# What a healthy remote answers the identity question (SS50), recorded
# from the real one rather than invented.
IDENTITY_ANSWER = b"Linux 6.6.114.1-microsoft-standard-WSL2\n" \
                  b"/usr/bin/bash\n/usr/bin/timeout\n"


def _env(name, default=None):
    return os.environ.get(name, default)


needs_ssh = pytest.mark.skipif(
    not all(_env(n) for n in ("VEN_TEST_SSH_HOST", "VEN_TEST_SSH_USER",
                              "VEN_TEST_SSH_KEY", "VEN_TEST_SSH_HOSTKEY",
                              "VEN_TEST_SSH_WS")),
    reason="no SSH host configured for tests (set VEN_TEST_SSH_*)")


def _target(**over):
    """This file's host as the active SSH target (ROADMAP_v3 §149), with
    *over* in place of any field."""
    fields = dict(host=HOST, user=USER, port=PORT, identity_file=IDENTITY,
                  remote_workspace=REMOTE_WS, host_key=HOST_KEY)
    fields.update(over)
    return save_ssh_target(**fields)


def _live_target(**over):
    """The VEN_TEST_SSH_* host as the active target, *over* applied."""
    fields = dict(host=_env("VEN_TEST_SSH_HOST"),
                  user=_env("VEN_TEST_SSH_USER"),
                  port=int(_env("VEN_TEST_SSH_PORT", "22")),
                  identity_file=_env("VEN_TEST_SSH_KEY") or "",
                  remote_workspace=_env("VEN_TEST_SSH_WS"),
                  host_key=open(_env("VEN_TEST_SSH_HOSTKEY"),
                                encoding="utf-8").read())
    fields.update(over)
    return save_ssh_target(**fields)


def _profile(tier=SANDBOXED, network=False, measured=True):
    return CommandProfile(
        tier=tier, measured=measured,
        escapes_workspace=(tier == HOST_READ),
        writes=tier not in (INERT, HOST_READ),
        runs_code=tier not in (INERT, HOST_READ),
        network=network,
        reason="test profile")


@pytest.fixture
def ssh_on(monkeypatch):
    """The backend enabled, a host configured, and a probe that answered.

    The probe is SET rather than run: `ssh_target()` and `_ssh_argv` read
    it without probing (`wsl_distro()`'s rule), so a test that patches
    availability never opens a connection.
    """
    _target()
    monkeypatch.setattr(config, "SSH_BINARY", "/usr/bin/ssh")
    set_posture(monkeypatch, allow_ssh_backend=True)
    monkeypatch.setattr(
        sandbox, "_ssh_probe",
        sandbox.SshProbe(f"{USER}@{HOST}", binary="/usr/bin/ssh",
                         version="OpenSSH_9.5", remote="Linux bash timeout",
                         known_hosts="/run/venastine-kh"))
    return sandbox._ssh_probe


@pytest.fixture
def ssh_off(monkeypatch):
    """A host that WOULD answer, and a user who has not allowed it.

    The probe is set to a REACHABLE one on purpose. Two reasons, and the
    mutation pass found both: leaving it None made `ssh_available()` fall
    through to a real `_probe_ssh()`, so these tests were quietly doing
    network IO in a file whose first paragraph says they do not; and with
    an unreachable probe every assertion below would have held for the
    wrong reason -- "no host answered" rather than "the user said no",
    which are the two sentences SS46 keeps apart.
    """
    _target(port=22, identity_file="")
    set_posture(monkeypatch, allow_ssh_backend=False)
    monkeypatch.setattr(
        sandbox, "_ssh_probe",
        sandbox.SshProbe(f"{USER}@{HOST}", binary="/usr/bin/ssh",
                         remote="Linux bash timeout",
                         known_hosts="/run/venastine-kh"))


# ===========================================================================
class TestTheProbeAnswersBeforeItConnects:
    """SS46. The target first, IO second: a machine with nothing set up
    pays no round trip to be told so. Since ROADMAP_v3 §149 the fields are
    a saved target's, and no target at all is the empty machine."""

    _FIELDS = {"SSH_USER": "user", "SSH_PORT": "port",
               "SSH_REMOTE_WORKSPACE": "remote_workspace",
               "SSH_HOST_KEY": "host_key",
               "SSH_IDENTITY_FILE": "identity_file"}

    def _cfg(self, monkeypatch, **over):
        monkeypatch.setattr(config, "SSH_BINARY", "/usr/bin/ssh")
        if over.get("SSH_HOST") == "":
            return
        fields = {"identity_file": ""}
        fields.update({self._FIELDS[key]: value
                       for key, value in over.items()})
        _target(**fields)

    def test_a_complete_configuration_has_nothing_to_complain_about(
            self, monkeypatch):
        self._cfg(monkeypatch)
        assert sandbox._ssh_config_reason() == ""

    @pytest.mark.parametrize("missing, word", [
        ("SSH_HOST", "/ssh"),
        ("SSH_USER", "remote user"),
        ("SSH_REMOTE_WORKSPACE", "remote folder"),
        ("SSH_HOST_KEY", "host key"),
    ])
    def test_each_missing_key_names_itself(self, monkeypatch, missing, word):
        self._cfg(monkeypatch, **{missing: ""})
        assert word in sandbox._ssh_config_reason()

    def test_nothing_configured_opens_no_connection(self, monkeypatch):
        """The whole point of answering from config first."""
        self._cfg(monkeypatch, SSH_HOST="")
        with patch.object(sandbox.subprocess, "run") as run:
            probe = sandbox._probe_ssh()
        assert probe.target is None
        assert run.call_count == 0

    def test_the_host_key_refusal_says_where_to_fetch_it(
            self, monkeypatch):
        """SS49. A refusal a user cannot act on is a refusal that gets
        turned off rather than fixed. It points at the form's fetch
        (ROADMAP_v3 §149, ST27), not `ssh-keyscan`, which measured failing
        against a current server from Windows."""
        self._cfg(monkeypatch, SSH_HOST_KEY="")
        reason = sandbox._ssh_config_reason()
        assert "Fetch host key" in reason and "/ssh" in reason
        assert "ssh-keyscan" not in reason
        assert f"`{HOST}`" in reason

    def test_the_missing_workspace_refusal_says_why_there_is_no_default(
            self, monkeypatch):
        """SS52. `--cd`'s silent relocation is the measured reason, and a
        refusal that does not say so reads as pedantry."""
        self._cfg(monkeypatch, SSH_REMOTE_WORKSPACE="")
        assert "not defaulted" in sandbox._ssh_config_reason()


# ===========================================================================
class TestTheProbeValidatesTheRemote:
    """SS50. The remote is POSIX, disclosed rather than assumed."""

    def _probe_with(self, monkeypatch, stdout, returncode=0):
        _target(identity_file="")
        monkeypatch.setattr(config, "SSH_BINARY", "/usr/bin/ssh")
        answers = [MagicMock(returncode=0, stdout=b"", stderr=b"OpenSSH_9.5"),
                   MagicMock(returncode=returncode, stdout=stdout,
                             stderr=b"" if returncode == 0 else stdout)]
        with patch.object(sandbox.subprocess, "run", side_effect=answers):
            return sandbox._probe_ssh()

    def test_a_posix_remote_is_accepted_and_disclosed(self, monkeypatch):
        probe = self._probe_with(monkeypatch, IDENTITY_ANSWER)
        assert probe.target == f"{USER}@{HOST}"
        assert probe.reason == ""
        # SS50: what it said is KEPT, so the notice and the result can name
        # it instead of implying it.
        assert "Linux" in probe.remote
        assert "timeout" in probe.remote

    def test_a_non_posix_remote_is_refused_not_guessed_at(self, monkeypatch):
        """A Windows OpenSSH server is the known case, and every line this
        backend sends is a POSIX shell line."""
        probe = self._probe_with(monkeypatch, b"Windows_NT\n\n\n")
        assert probe.target is None
        assert "Windows OpenSSH" in probe.reason
        assert "POSIX" in probe.reason

    def test_a_remote_answering_nothing_is_refused(self, monkeypatch):
        probe = self._probe_with(monkeypatch, b"")
        assert probe.target is None

    @pytest.mark.parametrize("stdout, missing", [
        (b"Linux 6.6\n/usr/bin/bash\n", "timeout"),
        (b"Linux 6.6\n/usr/bin/timeout\n", "bash"),
    ])
    def test_a_remote_missing_a_tool_says_which_and_why_it_needs_it(
            self, monkeypatch, stdout, missing):
        probe = self._probe_with(monkeypatch, stdout)
        assert probe.target is None
        assert missing in probe.reason

    def test_a_darwin_remote_is_accepted(self, monkeypatch):
        """The list is POSIX systems, not Linux -- an over-narrow check
        would refuse a Mac build host for no reason anyone measured."""
        probe = self._probe_with(
            monkeypatch, b"Darwin 23.5.0\n/bin/bash\n/usr/bin/timeout\n")
        assert probe.target == f"{USER}@{HOST}"


# ===========================================================================
class TestAConnectionFailureNamesItsOwnCause:
    """SS36's lesson on a third route: ssh's own text is generic or
    absent, so the reason is COMPOSED here rather than quoted."""

    @pytest.mark.parametrize("detail, expected", [
        ("Permission denied (publickey).", "ssh-add"),
        ("Host key verification failed.", "pinned for the active SSH target"),
        ("ssh: connect to host x port 22: Connection refused",
         "host and port of the active SSH target"),
        ("ssh: connect to host x port 22: Connection timed out", "did not answer"),
    ])
    def test_each_shape_gets_its_own_sentence(self, detail, expected):
        reason = sandbox._ssh_connect_failure_reason("me@host", detail)
        assert expected in reason
        # The raw text is kept AFTER the interpretation, never instead.
        assert detail.split(":")[-1].strip()[:20] in reason

    def test_an_empty_stderr_still_produces_a_sentence(self):
        """Measured: a refused port answers rc 255 with NOTHING on stderr
        when LogLevel is raised, which is the case that would otherwise
        reach the model as a blank."""
        reason = sandbox._ssh_connect_failure_reason("me@host", "")
        assert "me@host" in reason
        assert reason.strip().endswith("(nothing)")

    def test_the_permission_denied_reason_explains_the_key_only_rule(self):
        """SS47. Every auth failure says 'Permission denied (publickey)',
        so the fix has to come from us: three different causes, one text.

        ROADMAP_v3 §149 (ST11) corrected what it says: it claimed the
        harness never holds a passphrase, untrue since slice 5a."""
        reason = sandbox._ssh_connect_failure_reason(
            "me@host", "Permission denied (publickey).")
        assert "never asks for a passphrase" not in reason
        assert "default keys" in reason and "ssh-add" in reason

    def test_with_a_target_the_reason_names_the_form_not_entry_names(
            self, ssh_on):
        """ROADMAP_v3 §149 (ST3, ST11): `/ssh` writes the entries, so the
        refusal names the form's fields and both shells' way to it, and
        never an entry name a person would have to type."""
        reason = sandbox._ssh_connect_failure_reason(
            "me@host", "Permission denied (publickey).")
        assert f"`{HOST}`" in reason
        assert "key passphrase" in reason and "login password" in reason
        assert "`/ssh`" in reason
        assert f"`venastine --ssh edit {HOST}`" in reason
        assert f"ssh.{HOST}." not in reason
        assert "~/.ssh/config is not read" in reason


# ===========================================================================
class TestTheGoldenArgv:

    def test_the_connection_argv_in_full(self, ssh_on):
        argv = sandbox._ssh_argv("ls -la")
        assert argv[0] == "/usr/bin/ssh"
        # SS51: no dotfiles, the property `bash --norc --noprofile` gives
        # on the far end. The client's config file lives where this
        # harness cannot redirect it.
        assert argv[1:3] == ["-F", "none"]
        opts = [argv[i + 1] for i, a in enumerate(argv) if a == "-o"]
        assert "BatchMode=yes" in opts
        assert "StrictHostKeyChecking=yes" in opts
        assert "PreferredAuthentications=publickey" in opts
        assert "UserKnownHostsFile=/run/venastine-kh" in opts
        assert "GlobalKnownHostsFile=none" in opts
        assert "UpdateHostKeys=no" in opts
        # ... -p <port> <target> <one script>. The script is last, which
        # is SS51's whole constraint.
        assert argv[-4:-1] == ["-p", str(PORT), f"{USER}@{HOST}"]

    def test_known_hosts_path_with_spaces_is_quoted_for_openssh(self, ssh_on):
        argv = sandbox._ssh_connection_argv(
            "/usr/bin/ssh", f"{USER}@{HOST}", "/run/my dir/venastine-kh"
        )
        assert 'UserKnownHostsFile="/run/my dir/venastine-kh"' in argv

    @pytest.mark.parametrize("bad_known", [
        '/run/bad"quote/kh',
        "/run/bad\nline/kh",
        "/run/bad\rline/kh",
        "/run/bad\x00nul/kh",
    ])
    def test_known_hosts_path_with_quotes_or_newlines_is_refused(
            self, ssh_on, bad_known):
        with pytest.raises(SandboxUnavailable):
            sandbox._ssh_connection_argv(
                "/usr/bin/ssh", f"{USER}@{HOST}", bad_known
            )

    def test_batch_mode_is_present_because_without_it_ssh_hangs(self, ssh_on):
        """SS47, and the measurement the whole key-only decision rests on:
        without BatchMode an encrypted key with no agent waits FOREVER for
        a passphrase on a terminal this process does not own -- measured
        at 20s and still waiting, against 0.12s with it."""
        argv = sandbox._ssh_argv("true")
        assert "BatchMode=yes" in argv

    def test_the_log_level_is_not_raised(self, ssh_on):
        """Measured: LogLevel=ERROR SWALLOWS the reason a connection
        failed -- a refused port answered rc 255 with an empty stderr,
        which is SS36's shape exactly. The default is silent on success
        and loud on failure, so it is what a refusal is built from."""
        argv = sandbox._ssh_argv("true")
        assert not any(a.startswith("LogLevel") for a in argv)

    def test_an_identity_brings_identities_only(self, ssh_on):
        argv = sandbox._ssh_argv("true")
        assert "-i" in argv and IDENTITY in argv
        opts = [argv[i + 1] for i, a in enumerate(argv) if a == "-o"]
        assert "IdentitiesOnly=yes" in opts

    def test_no_identity_leaves_the_agent_its_chance(self, ssh_on,
                                                    monkeypatch):
        """SS47's other half. `IdentitiesOnly=yes` with no `-i` would rule
        OUT the agent, which is the one way to authenticate with an
        encrypted key without this harness ever holding the passphrase."""
        _target(identity_file="")
        argv = sandbox._ssh_argv("true")
        assert "-i" not in argv
        opts = [argv[i + 1] for i, a in enumerate(argv) if a == "-o"]
        assert "IdentitiesOnly=yes" not in opts

    def test_the_command_is_one_single_argument(self, ssh_on):
        """SS51. ssh joins its trailing argv with spaces and the remote
        login shell re-parses, so everything after the target must be ONE
        element -- two would be re-split by a shell we do not control."""
        argv = sandbox._ssh_argv("echo hello world")
        target_at = argv.index(f"{USER}@{HOST}")
        assert len(argv) - target_at == 2


# ===========================================================================
class TestTheRemoteScript:
    """SS51/SS52. One quoting boundary and a loud `cd`."""

    def test_the_command_runs_without_the_remote_users_dotfiles(self):
        script = sandbox._ssh_remote_script("ls", REMOTE_WS)
        assert "bash --norc --noprofile -c" in script

    def test_it_enters_the_workspace_first(self):
        script = sandbox._ssh_remote_script("ls", REMOTE_WS)
        assert script.startswith(f"cd -- {REMOTE_WS} ||")

    def test_a_failed_cd_exits_with_its_own_code_and_marker(self):
        """Both, not either: 125 alone is inside `timeout`'s vocabulary
        and a marker alone could be printed by any command."""
        script = sandbox._ssh_remote_script("ls", REMOTE_WS)
        assert str(sandbox._SSH_NO_WORKSPACE_CODE) in script
        assert sandbox._SSH_NO_WORKSPACE_MARKER in script
        assert ">&2" in script

    def test_a_session_carries_the_in_guest_backstop(self):
        """Measured, and this route needs it MORE than the others: killing
        the local ssh does NOT end the remote command."""
        script = sandbox._ssh_remote_script("sleep 5", REMOTE_WS,
                                            session_timeout_s=90)
        assert f"timeout -k {sandbox._KILL_GRACE_S} 90" in script

    def test_a_one_shot_carries_no_backstop(self):
        assert "timeout -k" not in sandbox._ssh_remote_script("ls", REMOTE_WS)

    def test_a_workspace_with_a_space_is_quoted(self):
        script = sandbox._ssh_remote_script("ls", "/srv/my work")
        assert "'/srv/my work'" in script

    @pytest.mark.parametrize("command", [
        'x "y" z',
        "a\\b",
        'a\\"b',
        "pct %PATH% and ^caret",
        "trailing backslash \\",
        "dollar $HOME tick `id`",
        "semi ; pipe | amp & sub $(id)",
        "single 'quoted' word",
        "newline\nin the middle",
        "* ? [glob]",
    ])
    def test_the_command_survives_the_one_quoting_boundary(self, command):
        """SS51's corpus, the synthetic sibling of the live test below.

        `shlex.split` is the POSIX shell's own tokeniser, and the remote
        login shell is the thing that re-parses this string -- so
        recovering the command from the script's last token is exactly the
        question the remote will answer.
        """
        script = sandbox._ssh_remote_script(command, REMOTE_WS)
        assert shlex.split(script)[-1] == command

    def test_a_command_cannot_break_out_of_its_quoting(self):
        """The failure this corpus exists to catch: a command that ends
        the quoting and appends its own words would run something the
        approval prompt never showed."""
        evil = "ls'; rm -rf /; echo '"
        script = sandbox._ssh_remote_script(evil, REMOTE_WS)
        tokens = shlex.split(script)
        assert tokens[-1] == evil
        assert "rm" not in tokens[:-1]


# ===========================================================================
class TestTheRouteAndTheContainment:

    def test_ssh_routes_to_ssh(self, ssh_on):
        assert sandbox._route(_profile(), True, BACKEND_SSH) == \
            sandbox.ROUTE_SSH

    def test_ssh_is_uncontained_for_every_tier(self, ssh_on):
        for tier in (INERT, HOST_READ, SANDBOXED, SANDBOXED_NET):
            assert sandbox.containment_for(
                _profile(tier), True, BACKEND_SSH) == capability.UNCONTAINED

    def test_a_host_read_asked_for_on_ssh_goes_to_ssh(self, ssh_on):
        """SS38's argument, stronger here. `cat /etc/passwd` asked for on
        SSH classifies HOST_READ; the old ladder would have answered
        ROUTE_HOST_READ and read THIS machine's /etc/passwd, which is a
        different file on a different computer from the one the prompt
        named."""
        assert sandbox._route(_profile(HOST_READ), True, BACKEND_SSH) == \
            sandbox.ROUTE_SSH

    def test_a_reachable_host_is_still_unavailable_when_the_user_said_no(
            self, ssh_off):
        """SS46. `ssh_enabled()` and `ssh_available()` are two questions and
        the first is asked FIRST everywhere.

        The fixture's probe holds a live target, so nothing here can pass
        because the host is unreachable -- the only thing answering is the
        posture flag. A mutation pass found this missing: dropping the
        `ssh_enabled()` half of `ssh_available()` survived every other test
        in the file.
        """
        assert sandbox._ssh().target is not None
        assert sandbox.ssh_enabled() is False
        assert sandbox.ssh_available() is False

    def test_the_route_refuses_a_reachable_host_the_user_did_not_allow(
            self, ssh_off):
        assert sandbox._route(_profile(), True, BACKEND_SSH) == \
            sandbox.ROUTE_UNAVAILABLE
        assert sandbox.containment_for(_profile(), True, BACKEND_SSH) == \
            capability.UNAVAILABLE

    def test_an_unavailable_ssh_is_never_served_by_another_backend(
            self, ssh_off):
        """SS37. Not the container, not the host -- refused."""
        assert sandbox._route(_profile(), True, BACKEND_SSH) == \
            sandbox.ROUTE_UNAVAILABLE
        assert sandbox.containment_for(_profile(), True, BACKEND_SSH) == \
            capability.UNAVAILABLE

    def test_an_unavailable_ssh_refuses_even_an_inert_command(self, ssh_off):
        assert sandbox._route(_profile(INERT), True, BACKEND_SSH) == \
            sandbox.ROUTE_UNAVAILABLE

    def test_the_container_route_is_untouched_by_any_of_this(self, ssh_on):
        assert sandbox._route(_profile(), True, BACKEND_CONTAINER) == \
            sandbox.ROUTE_CONTAINER
        assert sandbox._route(_profile(HOST_READ), True, BACKEND_CONTAINER) \
            == sandbox.ROUTE_CONTAINER

    def test_the_unavailable_message_answers_about_ssh_only(self, ssh_off):
        """SS37. Offering the container's install instructions to a call
        that asked for SSH is what makes a model retry the same call."""
        message = sandbox._unavailable_message(BACKEND_SSH)
        assert "SSH" in message
        assert "Docker" not in message and "Podman" not in message


# ===========================================================================
class TestNothingIsAutoApproved:
    """SS48, and the centre of this file.

    Every other backend runs a read-only in-workspace command unasked.
    This one does not, and the two reasons are independent: `_within`
    resolves against the LOCAL filesystem, and ssh has no execve path.
    """

    def _asks(self, command, backend=BACKEND_SSH, **params):
        return shell._shell_approval_check(
            "shell", {"command": command, "backend": backend, **params})

    def test_an_inert_command_that_runs_unasked_everywhere_else_asks_here(
            self, ssh_on, monkeypatch):
        set_posture(monkeypatch, allow_ssh_backend=True,
                    shell_approval_mode="tiered")
        # The control: the identical command, in the container.
        assert self._asks("ls", backend=BACKEND_CONTAINER) is False
        assert self._asks("ls") is True

    def test_it_still_asks_under_contained(self, ssh_on, monkeypatch):
        """`contained` trusts the container, and this is not one."""
        set_posture(monkeypatch, allow_ssh_backend=True,
                    shell_approval_mode="contained")
        assert self._asks("ls") is True
        assert self._asks("cat notes.md") is True

    def test_it_still_asks_when_the_fallback_auto_approval_is_on(
            self, ssh_on, monkeypatch):
        """The hole this step exists above. `auto_approve_host_commands` answers
        BEFORE the capability rule, so a synthesized profile tuned to fail
        the last test would still have walked through this one."""
        set_posture(monkeypatch, allow_ssh_backend=True,
                    shell_approval_mode="tiered",
                    allow_host_backend=True, allow_insecure_fallback=True, auto_approve_host_commands=True)
        assert self._asks("pytest -x") is True
        assert self._asks("ls") is True

    @pytest.mark.parametrize("command", [
        "ls", "cat notes.md", "grep -r x .", "pwd", "wc -l notes.md",
        "pytest -x", "echo hi > f", "curl https://x", "true",
    ])
    def test_every_shape_of_command_asks(self, ssh_on, monkeypatch, command):
        set_posture(monkeypatch, allow_ssh_backend=True,
                    shell_approval_mode="tiered")
        assert self._asks(command) is True

    def test_never_still_means_never(self, ssh_on, monkeypatch):
        """SS1, unchanged and deliberately not widened here: `never` is a
        documented opt-out of ALL approval and already auto-approves a
        host read of /etc/shadow. This slice does not make it stricter,
        and a step that did would be a second answer to a settled
        question."""
        set_posture(monkeypatch, allow_ssh_backend=True,
                    shell_approval_mode="never")
        assert self._asks("ls") is False

    def test_always_still_asks(self, ssh_on, monkeypatch):
        set_posture(monkeypatch, allow_ssh_backend=True,
                    shell_approval_mode="always")
        assert self._asks("ls") is True


# ===========================================================================
class TestTheRefusalFunnel:
    """One `uncontained_refusal` for the gate, `run` and the session
    start handler -- three sites deciding this separately is the drift
    #157 came from."""

    def test_the_backend_off_refuses_and_names_the_flag(self, ssh_off):
        refusal = shell.uncontained_refusal("ls", BACKEND_SSH)
        assert refusal is not None
        assert "allow_ssh_backend" in refusal

    def test_the_backend_off_does_not_ask(self, ssh_off, monkeypatch):
        """A call that will be refused must not spend a human decision
        first."""
        set_posture(monkeypatch, allow_ssh_backend=False,
                    shell_approval_mode="tiered")
        assert shell._shell_approval_check(
            "shell", {"command": "ls", "backend": "ssh"}) is False

    @pytest.mark.parametrize("command", [
        "cat .venastine/settings.json",
        "python .venastine/x.py",
        "ls .venastine",
    ])
    def test_a_protected_segment_is_refused_not_asked(self, ssh_on, command):
        """SS54. SS40's answer by a different road: this harness cannot
        tell that the remote is not this machine."""
        refusal = shell.uncontained_refusal(command, BACKEND_SSH)
        assert refusal is not None
        assert ".venastine" in refusal
        assert "localhost" in refusal

    def test_the_gate_does_not_ask_about_a_protected_segment_over_ssh(
            self, ssh_on, monkeypatch):
        """The trap batch 101's M12 fell into: assert the REFUSAL branch
        is reached, not merely that the answer is False. With the backend
        ON, `UNAVAILABLE` cannot be what answered."""
        set_posture(monkeypatch, allow_ssh_backend=True,
                    shell_approval_mode="tiered")
        assert shell._shell_approval_check(
            "shell", {"command": "cat .venastine/settings.json",
                      "backend": "ssh"}) is False

    def test_the_same_command_merely_asks_in_the_container(self, ssh_on,
                                                           monkeypatch):
        set_posture(monkeypatch, allow_ssh_backend=True,
                    shell_approval_mode="tiered")
        assert shell.uncontained_refusal("cat .venastine/settings.json",
                                         BACKEND_CONTAINER) is None
        assert shell._shell_approval_check(
            "shell", {"command": "cat .venastine/settings.json",
                      "backend": "container"}) is True

    def test_an_ordinary_ssh_command_is_not_refused(self, ssh_on):
        assert shell.uncontained_refusal("ls", BACKEND_SSH) is None

    def test_the_container_is_never_refused_by_this(self, ssh_on):
        assert shell.uncontained_refusal("ls", BACKEND_CONTAINER) is None

    def test_wsl_still_answers_for_itself(self, monkeypatch):
        """The rename widened this function; it did not merge the two
        backends' reasons into one."""
        set_posture(monkeypatch, allow_wsl_backend=False,
                    allow_ssh_backend=True)
        refusal = shell.uncontained_refusal("ls", BACKEND_WSL)
        assert refusal is not None and "allow_wsl_backend" in refusal


# ===========================================================================
class TestTheCoercionIsStrict:
    """`declared_backend` reads the model's raw input BEFORE Pydantic."""

    def test_the_exact_string_selects_ssh(self):
        assert declared_backend({"backend": "ssh"}) == BACKEND_SSH

    @pytest.mark.parametrize("value", [
        "SSH", "ssh ", " ssh", "Ssh", "s s h", True, 1, ["ssh"], {"x": "ssh"},
        None, "", "sshh", "wsl-ssh",
    ])
    def test_everything_else_is_the_container(self, value):
        """The safe direction: a lenient reading runs a command outside
        the sandbox because the model typed `"SSH "`."""
        assert declared_backend({"backend": value}) == BACKEND_CONTAINER

    def test_an_absent_field_is_the_container(self):
        assert declared_backend({}) is None

    def test_a_non_dict_is_the_container(self):
        assert declared_backend(None) == BACKEND_CONTAINER
        assert declared_backend("ssh") == BACKEND_CONTAINER

    def test_wsl_is_unaffected(self):
        assert declared_backend({"backend": "wsl"}) == BACKEND_WSL


# ===========================================================================
class TestTheEnvironment:

    def test_the_client_gets_the_scrubbed_environment_plus_one(self,
                                                               monkeypatch):
        """Measured: `_scrubbed_env()` ALONE breaks Windows OpenSSH -- rc
        255 with an empty stderr, SS36's no-reason-at-all shape. Bisected
        over twelve candidates, PROGRAMDATA is the only one that changes
        the answer."""
        monkeypatch.setenv("PROGRAMDATA", r"C:\ProgramData")
        env = sandbox._ssh_env()
        assert env["PROGRAMDATA"] == r"C:\ProgramData"
        for key in sandbox._scrubbed_env():
            assert key in env

    def test_a_secret_in_the_parent_does_not_reach_the_client(self,
                                                              monkeypatch):
        monkeypatch.setenv("VEN_PROBE_SECRET", "s3cr3t")
        assert "VEN_PROBE_SECRET" not in sandbox._ssh_env()

    def test_the_shared_allowlist_was_not_widened_for_this(self):
        """The distinction the separate function exists for:
        `_SAFE_ENV_KEYS` says what a sandboxed COMMAND may see, and
        widening it would have loosened three other routes to fix one."""
        assert "PROGRAMDATA" not in sandbox._SAFE_ENV_KEYS

    def test_a_run_passes_it(self, ssh_on):
        with patch.object(sandbox.subprocess, "Popen") as popen:
            popen.return_value.communicate.return_value = ("", "")
            popen.return_value.returncode = 0
            sandbox._run_ssh("ls", "C:/ws")
        assert popen.call_args.kwargs["env"] == sandbox._ssh_env()


# ===========================================================================
class TestTheRunPath:

    def _run(self, command="ls", stdout="", stderr="", rc=0):
        with patch.object(sandbox.subprocess, "Popen") as popen:
            popen.return_value.communicate.return_value = (stdout, stderr)
            popen.return_value.returncode = rc
            return sandbox._run_ssh(command, "C:/ws"), popen

    def test_a_normal_result_carries_the_remote_exit_code(self, ssh_on):
        result, _ = self._run(stdout="hi\n", rc=42)
        assert result["return_code"] == 42
        assert result["stdout"] == "hi\n"

    def test_stdin_is_never_the_console(self, ssh_on):
        _, popen = self._run()
        assert popen.call_args.kwargs["stdin"] == sandbox.subprocess.DEVNULL

    def test_a_missing_remote_workspace_is_refused_by_code_and_marker(
            self, ssh_on):
        with pytest.raises(SandboxUnavailable) as caught:
            self._run(stderr=f"bash: cd: no\n{sandbox._SSH_NO_WORKSPACE_MARKER}",
                      rc=sandbox._SSH_NO_WORKSPACE_CODE)
        assert REMOTE_WS in str(caught.value)

    def test_the_code_alone_is_not_enough(self, ssh_on):
        """125 is inside `timeout`'s own vocabulary, so a command that
        genuinely exits 125 must not be reported as a missing directory."""
        result, _ = self._run(stderr="something else", rc=125)
        assert result["return_code"] == 125

    def test_the_marker_alone_is_not_enough(self, ssh_on):
        """A command is free to print any string it likes."""
        result, _ = self._run(
            stdout=sandbox._SSH_NO_WORKSPACE_MARKER, rc=0)
        assert result["return_code"] == 0

    def test_a_connection_that_never_happened_is_refused_not_returned(
            self, ssh_on):
        """255 is ssh's own 'I never got there'. Returning it as a command
        result would tell the model its command ran and failed."""
        with pytest.raises(SandboxUnavailable) as caught:
            self._run(stderr="Permission denied (publickey).", rc=255)
        assert "ssh-add" in str(caught.value)

    def test_a_remote_command_may_still_exit_255_with_output(self, ssh_on):
        """The other side of the same coin: ssh reports 255 for its OWN
        failures, and a remote command that exits 255 after printing is
        not one of them."""
        result, _ = self._run(stdout="I ran\n", rc=255)
        assert result["return_code"] == 255


# ===========================================================================
class TestTheSession:

    # `tmp_path`, never a literal like "C:/ws". The local workspace is
    # IRRELEVANT on this route -- the command runs in `ssh_remote_workspace`
    # -- but `start_sandboxed` still checks it, and a Windows-shaped literal
    # is an ABSOLUTE path on Windows and a RELATIVE one on POSIX, where it
    # joins onto the install tree and is refused by the workspace guard
    # before the SSH route is reached. Found by running the suite under WSL;
    # all three of these passed on Windows while asserting nothing.
    def test_a_session_argv_carries_the_backstop(self, ssh_on, tmp_path):
        with patch.object(sandbox, "_popen_session") as popen:
            sandbox.start_sandboxed("sleep 60", str(tmp_path),
                                    profile=_profile(),
                                    docker_available=True, timeout_s=60,
                                    backend=BACKEND_SSH)
        argv = popen.call_args.args[0]
        assert f"timeout -k {sandbox._KILL_GRACE_S} " \
               f"{60 + sandbox.SESSION_TIMEOUT_MARGIN_S}" in argv[-1]

    def test_a_session_reports_where_it_ran(self, ssh_on, tmp_path):
        with patch.object(sandbox, "_popen_session"):
            session = sandbox.start_sandboxed(
                "sleep 60", str(tmp_path), profile=_profile(),
                docker_available=True, timeout_s=60, backend=BACKEND_SSH)
        assert session.ran_on == "ssh"

    def test_the_prose_surfaces_know_the_new_backend(self):
        """One mapping, both surfaces -- the conditional they replaced
        would have rendered 'on the ssh'."""
        assert WHERE_RAN["ssh"]
        assert where_ran("ssh") == " on the remote host over SSH"

    def test_an_interactive_session_refuses_ssh_by_name(self, ssh_on,
                                                        tmp_path):
        with pytest.raises(SandboxUnavailable) as caught:
            sandbox.start_interactive(str(tmp_path), profile=_profile(),
                                      docker_available=True, timeout_s=60,
                                      prompt_token="VEN123>",
                                      backend=BACKEND_SSH)
        message = str(caught.value)
        assert "SSH" in message
        # The measured reason, not a vague one: a remote pty is the only
        # way to get a prompt and it merges the streams.
        assert "CRLF" in message

    def test_the_session_tools_offer_the_backend(self):
        from tools.builtin import shell_sessions
        for model in (shell_sessions.BackgroundParams,
                      shell_sessions.MonitorParams):
            assert "ssh" in str(model.model_fields["backend"].annotation)

    def test_the_interactive_tool_does_not_offer_it(self):
        """A parameter whose only legal value is the default is one the
        model will spend a call discovering."""
        from tools.builtin import shell_sessions
        assert "backend" not in shell_sessions.InteractiveParams.model_fields


# ===========================================================================
class TestTheApprovalNotice:

    def test_it_names_the_machine(self, ssh_on):
        notice = shell._shell_approval_notice(
            {"command": "ls", "backend": "ssh"})
        assert f"{USER}@{HOST}" in notice
        assert "ANOTHER MACHINE" in notice

    def test_it_says_nothing_was_checked(self, ssh_on):
        """The honest half: no argument of this command has been resolved
        against anything, because the filesystem it names is not visible
        from here."""
        notice = shell._shell_approval_notice(
            {"command": "cat notes.md", "backend": "ssh"})
        assert "filesystem" in notice

    def test_the_container_notice_is_unchanged(self, ssh_on):
        notice = shell._shell_approval_notice(
            {"command": "ls", "backend": "container"})
        assert "ANOTHER MACHINE" not in notice


# ===========================================================================
class TestTheBadge:
    """SS55. UN3: one source for the banner, the launch WARNING and the
    sidebar."""

    def test_the_enabled_backend_is_reported(self, monkeypatch):
        from security import posture
        set_posture(monkeypatch, allow_ssh_backend=True)
        labels = [label for label, _ in posture.current().unsafe_reasons()]
        assert "ssh backend" in labels

    def test_it_is_silent_when_off(self, monkeypatch):
        from security import posture
        set_posture(monkeypatch, allow_ssh_backend=False)
        labels = [label for label, _ in posture.current().unsafe_reasons()]
        assert "ssh backend" not in labels

    def test_it_is_its_own_pair_not_the_wsl_one(self, monkeypatch):
        """Three different weakenings: the host when there is no
        container, a Linux userland beside a running one, and a machine
        that is not this machine at all."""
        from security import posture
        set_posture(monkeypatch, allow_ssh_backend=True,
                    allow_wsl_backend=True)
        labels = [label for label, _ in posture.current().unsafe_reasons()]
        assert "ssh backend" in labels and "wsl backend" in labels

    def test_the_detail_names_the_local_write_trap(self, monkeypatch):
        from security import posture
        set_posture(monkeypatch, allow_ssh_backend=True)
        detail = dict(posture.current().unsafe_reasons())["ssh backend"]
        assert "write" in detail and "locally" in detail


# ===========================================================================
class TestTheKnownHostsFile:
    """SS49."""

    def test_the_keyscan_banner_comment_is_ignored(self, tmp_path,
                                                   monkeypatch):
        """What `ssh-keyscan` prints is what a user pastes, comment and
        all."""
        monkeypatch.setattr(sandbox, "_ssh_known_hosts_path", None)
        path = sandbox._write_known_hosts(HOST_KEY)
        try:
            written = open(path, encoding="utf-8").read()
        finally:
            os.unlink(path)
        assert not written.startswith("#")
        assert "ssh-ed25519" in written
        assert written.count("\n") == 1

    def test_the_user_s_own_known_hosts_is_never_named(self, ssh_on):
        argv = sandbox._ssh_argv("true")
        opts = [a for a in argv if a.startswith("UserKnownHostsFile=")]
        assert len(opts) == 1
        assert ".ssh" not in opts[0]

    def test_the_argv_is_built_even_when_nothing_probed_first(
            self, monkeypatch, tmp_path):
        """The defect a LIVE test found and no mocked one could.

        `_ssh_argv` used to read the probe's path and fall back to "",
        emitting `UserKnownHostsFile=` with no value -- which ssh rejects
        with `no argument after keyword`, surfaced as "the host could not
        be reached". It was unreachable in production only because
        `_route` probes first, and every test above hands the builder a
        path, so all of them asserted the assumption.
        """
        _target(identity_file="")
        monkeypatch.setattr(config, "SSH_BINARY", "/usr/bin/ssh")
        monkeypatch.setattr(sandbox, "_ssh_probe", None)
        monkeypatch.setattr(sandbox, "_ssh_known_hosts_path", None)
        argv = sandbox._ssh_argv("true")
        written = [a for a in argv if a.startswith("UserKnownHostsFile=")]
        assert len(written) == 1
        path = written[0].split("=", 1)[1].strip('"')
        assert path, "an empty UserKnownHostsFile= is an argv ssh refuses"
        try:
            assert "ssh-ed25519" in open(path, encoding="utf-8").read()
        finally:
            os.unlink(path)

    def test_no_pinned_key_yields_no_option_value_rather_than_a_bad_one(
            self, monkeypatch):
        """With nothing pinned there is nothing to write. The call never
        reaches here in practice -- `_ssh_config_reason` refuses an empty
        pin upstream, which
        `test_the_host_key_refusal_carries_the_command_to_run` holds --
        so what this pins is that the builder does not INVENT one."""
        _target(host_key="")
        monkeypatch.setattr(sandbox, "_ssh_probe", None)
        monkeypatch.setattr(sandbox, "_ssh_known_hosts_path", None)
        assert sandbox._ssh_known_hosts() == ""


# ===========================================================================
class TestTheDeclarationsThatDoNotApply:

    def test_requires_network_does_not_change_the_argv(self, ssh_on):
        """SS54. The network belongs to the remote and no `--network none`
        reaches it, so the field is a fiction here -- and the tool
        description says so rather than implying a control."""
        plain = sandbox._ssh_argv("curl https://x")
        assert "--network" not in " ".join(plain)

    def test_the_tool_description_says_so(self, ssh_on):
        description = shell.advertised_schema(shell.TOOL_SCHEMA)[
            "input_schema"]["properties"]["backend"]["description"]
        assert "requires_network" in description
        assert "DIFFERENT MACHINE" in description

    def test_the_tool_description_warns_about_the_local_write(self, ssh_on):
        """The trap a model walks into: `write` saves here, the shell runs
        there."""
        description = shell.advertised_schema(shell.TOOL_SCHEMA)[
            "input_schema"]["properties"]["backend"]["description"]
        assert "LOCALLY" in description


# ===========================================================================
@needs_ssh
class TestAgainstARealHost:
    """The measurements that cannot be faked without asserting the
    assumption instead of the fact. Every one has a synthetic sibling
    above, so a CI that skips these still fails if the rule is removed."""

    @pytest.fixture(autouse=True)
    def live(self, monkeypatch):
        _live_target()
        monkeypatch.setattr(config, "SSH_BINARY", "")
        set_posture(monkeypatch, allow_ssh_backend=True)
        sandbox._reset_ssh_probe()
        yield
        sandbox._reset_ssh_probe()

    def test_the_probe_reaches_it_and_it_is_posix(self):
        assert sandbox.ssh_available()
        assert "Linux" in sandbox._ssh().remote

    @pytest.mark.parametrize("token", [
        'x "y" z',
        "a\\b",
        "trailing backslash \\",
        "dollar $HOME tick `id`",
        "semi ; pipe | amp & sub $(id)",
        "single 'quoted' word",
        "* ? [glob]",
    ])
    def test_the_quoting_round_trips_byte_for_byte(self, token):
        """SS51 through the REAL argv builder and a real remote shell --
        `list2cmdline` -> ssh -> the login shell -> `bash -c`. Two
        tokenisers this process does not own are between the two ends."""
        result = sandbox._run_ssh(
            "printf '%s' " + shlex.quote(token), "C:/ws")
        assert result["stdout"] == token

    def test_the_streams_stay_separate(self):
        """The property `-tt` would have destroyed, and the reason this
        route allocates no pty."""
        result = sandbox._run_ssh("echo out; echo err >&2", "C:/ws")
        assert result["stdout"].strip() == "out"
        assert result["stderr"].strip() == "err"

    def test_a_missing_remote_workspace_refuses(self, monkeypatch):
        _live_target(remote_workspace="/no/such/dir")
        with pytest.raises(SandboxUnavailable) as caught:
            sandbox._run_ssh("pwd", "C:/ws")
        assert "/no/such/dir" in str(caught.value)

    def test_the_exit_code_propagates(self):
        assert sandbox._run_ssh("exit 42", "C:/ws")["return_code"] == 42

    def test_no_local_environment_crosses(self, monkeypatch):
        """SS42's analogue: measured, an SSH session's environment is the
        server's alone."""
        monkeypatch.setenv("VEN_PROBE_SECRET", "s3cr3t-must-not-cross")
        result = sandbox._run_ssh("printenv || true", "C:/ws")
        assert "VEN_PROBE_SECRET" not in result["stdout"]


# ===========================================================================
# ---- Slice 5a: stored credentials (SS63, SS64) ----------------------------
# ===========================================================================

@pytest.fixture
def ssh_secrets(tmp_path, monkeypatch):
    """A store holding both of this host's credentials.

    Clears the quarantine on the way in AND out: it is module state that
    outlives a test, and a test that tripped it would otherwise make every
    later test in the file assert against an unavailable backend.
    """
    from security import secrets

    monkeypatch.setenv("AGENT_SECRETS_FILE", str(tmp_path / "secrets.json"))
    secrets.lock()
    sandbox._reset_ssh_auth_quarantine()
    secrets.create("a master passphrase")
    secrets.put("ssh.%s.key_passphrase" % HOST, "the-key-passphrase")
    secrets.put("ssh.%s.login" % HOST, "the-login-password")
    yield secrets
    secrets.lock()
    sandbox._reset_ssh_auth_quarantine()


@pytest.fixture
def no_store(tmp_path, monkeypatch):
    """No secrets file at all -- slice 4's world."""
    from security import secrets

    monkeypatch.setenv("AGENT_SECRETS_FILE", str(tmp_path / "absent.json"))
    secrets.lock()
    sandbox._reset_ssh_auth_quarantine()
    yield
    sandbox._reset_ssh_auth_quarantine()


#: The literal slice 4 shipped, in order (commit 84c886b). Written out
#: rather than rebuilt from the module, because a test that derives the
#: expected argv from the code under test cannot notice the code changing.
SLICE_4_ARGV = [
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
    "-i", IDENTITY,
    "-o", "IdentitiesOnly=yes",
    "-p", str(PORT), "%s@%s" % (USER, HOST),
]


def _connection_argv():
    return sandbox._ssh_connection_argv(
        "/usr/bin/ssh", "%s@%s" % (USER, HOST), "/run/venastine-kh")


class TestNothingStoredIsExactlySliceFour:
    """The regression this batch is most able to cause. A user on
    key-and-agent auth must not be moved by a single option."""

    def test_the_connection_argv_is_byte_identical(self, ssh_on, no_store):
        assert _connection_argv() == SLICE_4_ARGV

    def test_a_LOCKED_store_with_nothing_flagged_is_the_same_as_no_store(
            self, ssh_on, ssh_secrets):
        """The secrets exist, this process has closed them, and the
        target's flags say none is its own. Slice 4's argv is the right
        answer: turning `BatchMode` off with nothing to serve would re-open
        SS47's hang for no benefit at all. ROADMAP_v3 §149 (ST5) reads
        "nothing stored" from the flags, never from the locked store."""
        ssh_secrets.lock()
        _target(stored=(False, False, False))
        assert _connection_argv() == SLICE_4_ARGV

    def test_a_LOCKED_store_the_target_needs_refuses_rather_than_key_only(
            self, ssh_on, ssh_secrets):
        """ROADMAP_v3 §149 (ST5). Until batch 340 this was the case above:
        the store answered empty while locked, the argv dropped to key-only,
        and a target that needs its password failed with a sentence about
        keys. Its flags say what it holds, so the command is refused and
        nothing is sent."""
        ssh_secrets.lock()
        with pytest.raises(SandboxUnavailable) as caught:
            _connection_argv()
        assert "secrets store is locked" in str(caught.value)
        assert "/ssh" in str(caught.value)

    def test_a_store_holding_ANOTHER_hosts_secrets_changes_nothing(
            self, ssh_on, ssh_secrets):
        ssh_secrets.delete("ssh.%s.key_passphrase" % HOST)
        ssh_secrets.delete("ssh.%s.login" % HOST)
        ssh_secrets.put("ssh.some.other.host.login", "not this host")
        assert _connection_argv() == SLICE_4_ARGV


class TestAStoredCredentialChangesTheAuthOptions:

    def test_batchmode_comes_off_and_askpass_takes_over(self, ssh_on,
                                                        ssh_secrets):
        argv = _connection_argv()
        assert "BatchMode=no" in argv
        assert "BatchMode=yes" not in argv
        assert "NumberOfPasswordPrompts=1" in argv
        # Both key_passphrase and login are stored: keyboard-interactive is
        # disabled so a compromised server cannot spoof a local key prompt
        # (M-03) and on Windows cannot inject into the `.cmd` shim (M-02).
        assert "KbdInteractiveAuthentication=no" in argv
        assert "PreferredAuthentications=publickey,password" in argv

    def test_the_options_sit_where_slice_four_had_them(self, ssh_on,
                                                       ssh_secrets):
        """Position, not merely presence. An option that quietly moved is
        how an argv test stops testing the argv."""
        argv = _connection_argv()
        assert argv[:5] == ["/usr/bin/ssh", "-F", "none", "-o",
                            "BatchMode=no"]

    def test_the_measured_preference_order_is_what_ships(self, ssh_on,
                                                         ssh_secrets,
                                                         monkeypatch):
        """On POSIX with ONLY a login password stored (no key passphrase),
        keyboard-interactive stays preferred before password; on Windows or
        when a key passphrase is stored, keyboard-interactive is disabled."""
        ssh_secrets.delete("ssh.%s.key_passphrase" % HOST)
        monkeypatch.setattr(sandbox.os, "name", "posix")
        argv = _connection_argv()
        index = argv.index("PreferredAuthentications="
                           "publickey,keyboard-interactive,password")
        assert argv[index - 1] == "-o"
        assert "KbdInteractiveAuthentication=no" not in argv

    def test_only_a_passphrase_stored_disables_password_and_kbdint(
            self, ssh_on, ssh_secrets, monkeypatch):
        """M-03: with only a key passphrase stored, neither password nor
        keyboard-interactive may be negotiated with the remote server."""
        ssh_secrets.delete("ssh.%s.login" % HOST)
        for platform_name in ("posix", "nt"):
            monkeypatch.setattr(sandbox.os, "name", platform_name)
            argv = _connection_argv()
            assert "BatchMode=no" in argv
            assert "KbdInteractiveAuthentication=no" in argv
            assert "PasswordAuthentication=no" in argv
            assert "PreferredAuthentications=publickey" in argv

    def test_only_a_login_stored_disables_kbdint_on_windows(
            self, ssh_on, ssh_secrets, monkeypatch):
        """M-02: on Windows, keyboard-interactive is disabled even when only
        a login password is stored, so no server-controlled prompt reaches
        the `.cmd` askpass shim."""
        ssh_secrets.delete("ssh.%s.key_passphrase" % HOST)
        monkeypatch.setattr(sandbox.os, "name", "nt")
        argv = _connection_argv()
        assert "BatchMode=no" in argv
        assert "KbdInteractiveAuthentication=no" in argv
        assert "PreferredAuthentications=publickey,password" in argv

    def test_windows_connection_argv_refuses_cmd_metacharacters_when_askpass_used(
            self, ssh_on, ssh_secrets, monkeypatch):
        monkeypatch.setattr(sandbox.os, "name", "nt")
        with pytest.raises(SandboxUnavailable, match="Windows askpass"):
            sandbox._ssh_connection_argv(
                "/usr/bin/ssh", "agent&calc@build.example.invalid",
                "/run/venastine-kh")

    def test_the_probe_and_the_run_read_the_same_decision(self, ssh_on,
                                                          ssh_secrets):
        """EP6 on the half of this route that can now differ: if the probe
        and `_ssh_argv` disagreed about how to authenticate, the connection
        the probe measured would not be the connection a command gets."""
        built = sandbox._ssh_argv("echo hi")
        connection = _connection_argv()
        assert built[:len(connection)] == connection


class TestTheStoredSecretsLookup:

    def test_it_finds_both_under_the_hosts_names(self, ssh_on, ssh_secrets):
        from security import askpass

        found = sandbox._ssh_stored_secrets()
        assert set(found) == {askpass.KEY_PASSPHRASE, askpass.LOGIN}
        assert found[askpass.LOGIN].reveal() == b"the-login-password"

    def test_a_locked_store_finds_nothing_when_nothing_is_flagged(
            self, ssh_on, ssh_secrets):
        ssh_secrets.lock()
        _target(stored=(False, False, False))
        assert sandbox._ssh_stored_secrets() == {}

    def test_a_locked_store_the_flags_name_raises_instead(self, ssh_on,
                                                          ssh_secrets):
        """ROADMAP_v3 §149 (ST5): empty would build the key-only argv and
        send the command anyway."""
        ssh_secrets.lock()
        with pytest.raises(SandboxUnavailable):
            sandbox._ssh_stored_secrets()

    def test_no_active_target_finds_nothing(self, ssh_on, ssh_secrets):
        import ssh_targets

        ssh_targets.use(None)
        sandbox._reset_ssh_probe()
        assert sandbox._ssh_stored_secrets() == {}

    def test_the_name_is_built_from_the_target(self, ssh_on):
        """ROADMAP_v3 §149 (ST3): the TARGET's name. `_target()` names
        it after the host, as the import of the retired keys does, which
        is what keeps the names slice 5a's users stored resolving."""
        assert sandbox._ssh_secret_name("login") == "ssh.%s.login" % HOST

    def test_a_target_not_named_after_its_host_uses_its_own_name(
            self, ssh_on):
        """Two users of one host are two targets, and two sets of
        entries -- the collision ST3 was amended for."""
        _target(name="build-as-agent")
        sandbox._reset_ssh_probe()
        assert sandbox._ssh_secret_name("login") == \
            "ssh.build-as-agent.login"

    def test_the_name_does_not_move_when_the_user_changes(self, ssh_on):
        """Built from the target's NAME, so editing its user does not
        orphan the entry stored for it."""
        before = sandbox._ssh_secret_name("login")
        _target(user="someone-else")
        sandbox._reset_ssh_probe()
        assert sandbox._ssh_secret_name("login") == before


class TestTheQuarantine:
    """A wrong stored password must not be replayed. Measured: one refused
    call makes TWO authentication attempts, so retrying on every command
    would walk a real account into a lockout at four attempts a call."""

    def test_a_refusal_that_used_stored_secrets_quarantines(self, ssh_on,
                                                            ssh_secrets):
        sandbox._note_ssh_auth_failure(
            "agent@build: Permission denied (publickey,password).", True)
        assert not sandbox.ssh_available()
        assert "stored credentials" in sandbox.ssh_unavailable_reason()

    def test_the_reason_names_the_command_that_fixes_it(self, ssh_on,
                                                        ssh_secrets):
        """ROADMAP_v3 §149 (ST42): `/ssh` lifts the quarantine, so the
        sentence says to replace the secret there, not to restart."""
        sandbox._note_ssh_auth_failure("Permission denied", True)
        reason = sandbox.ssh_unavailable_reason()
        assert f"the SSH target `{HOST}`" in reason
        assert "in `/ssh` and the next command tries the new one" in reason
        assert f"`venastine --ssh edit {HOST}` and launch again" in reason
        assert "/secrets set" not in reason
        assert "restart" not in reason

    def test_a_refusal_that_used_NO_stored_secret_does_not(self, ssh_on,
                                                           no_store):
        sandbox._note_ssh_auth_failure("Permission denied (publickey).",
                                       False)
        assert sandbox.ssh_available()

    def test_an_ordinary_command_failure_does_not(self, ssh_on, ssh_secrets):
        sandbox._note_ssh_auth_failure("bash: nope: command not found", True)
        assert sandbox.ssh_available()

    def test_a_quarantined_host_stops_offering_the_secrets(self, ssh_on,
                                                            ssh_secrets):
        """So the next call does not build a BatchMode=no argv that will
        fail the same way: it refuses before connecting at all."""
        sandbox._note_ssh_auth_failure("Permission denied", True)
        assert sandbox._ssh_stored_secrets() == {}

    def test_it_does_NOT_lock_the_whole_store(self, ssh_on, ssh_secrets):
        """One typo must not cost the master passphrase. The attacker such
        a lock would defend against is not involved: the server refused,
        which means the value was wrong, not that anyone was reading it."""
        sandbox._note_ssh_auth_failure("Permission denied", True)
        assert ssh_secrets.is_unlocked()

    def test_it_is_recorded_once_and_not_overwritten(self, ssh_on,
                                                     ssh_secrets):
        sandbox._note_ssh_auth_failure("Permission denied", True)
        first = sandbox.ssh_unavailable_reason()
        sandbox._note_ssh_auth_failure("Permission denied again", True)
        assert sandbox.ssh_unavailable_reason() == first



class TestAFixInSshLiftsTheQuarantine:
    """ROADMAP_v3 §149, ST42 (the owner's choice in batch 344). The
    quarantine stops a refused password being offered again while a model
    retries; a person replacing it in `/ssh` ends it, where before only a
    restart did. Driven through `ssh_targets.save_form`, the one function
    both shells' forms call."""

    REFUSED_SUDO = "sudo: Authentication failed, try again.\n"

    @staticmethod
    def _answer(name=HOST, **secrets_typed):
        return {"name": name, "host": HOST, "user": USER, "port": str(PORT),
                "identity_file": IDENTITY, "remote_workspace": REMOTE_WS,
                "host_key": HOST_KEY, "secrets": secrets_typed,
                "sudo_from_login": False, "use": False}

    @staticmethod
    def _save(answer, old=HOST):
        import ssh_targets
        return ssh_targets.save_form(answer, old, (True, True, False))

    def _refuse_the_login(self):
        sandbox._note_ssh_auth_failure("Permission denied", True)
        assert sandbox._ssh_auth_rejected

    @pytest.mark.parametrize("answer, old", [
        (dict(login="a-new-login-password"), HOST),
        (dict(login=""), HOST), (dict(name="renamed"), HOST)],
        ids=["typed", "cleared", "renamed"])
    def test_a_locked_store_refuses_a_save_it_would_be_part_of(
            self, ssh_on, ssh_secrets, answer, old):
        """Both shells open it first. A caller that did not would have had
        the record saved and the secret dropped, or left under a name the
        next target could take."""
        import ssh_targets

        before = ssh_targets.load()
        ssh_secrets.lock()
        with pytest.raises(ssh_targets.FormRefused, match="is locked"):
            self._save(self._answer(**answer), old)
        assert ssh_targets.load().targets == before.targets

    def test_a_locked_store_refuses_a_delete_it_would_be_part_of(
            self, ssh_on, ssh_secrets):
        import ssh_targets

        ssh_secrets.lock()
        with pytest.raises(ssh_targets.TargetsError, match="is locked"):
            ssh_targets.delete_with_secrets(HOST)
        assert ssh_targets.load().get(HOST) is not None

    def test_a_save_that_changes_no_secret_needs_no_open_store(
            self, ssh_on, ssh_secrets):
        ssh_secrets.lock()
        assert self._save(self._answer()).name == HOST

    def test_replacing_the_login_password_lifts_it(self, ssh_on, ssh_secrets):
        self._refuse_the_login()
        self._save(self._answer(login="a-new-login-password"))
        assert sandbox._ssh_auth_rejected == ""
        from security import askpass
        served = sandbox._ssh_stored_secrets()
        assert askpass.LOGIN in served and askpass.KEY_PASSPHRASE in served

    def test_replacing_the_key_passphrase_lifts_it_too(self, ssh_on,
                                                       ssh_secrets):
        """The two share the connection quarantine, so either is a fix."""
        self._refuse_the_login()
        self._save(self._answer(key_passphrase="a-new-key-passphrase"))
        assert sandbox._ssh_auth_rejected == ""

    def test_removing_the_refused_secret_lifts_it(self, ssh_on, ssh_secrets):
        self._refuse_the_login()
        self._save(self._answer(login=""))
        assert sandbox._ssh_auth_rejected == ""
        assert "ssh.%s.login" % HOST not in ssh_secrets.names()

    def test_the_lift_forgets_the_probe(self, ssh_on, ssh_secrets):
        """A probe that served the refused value remembers its failure
        for the process; the next command must probe with the new one."""
        self._refuse_the_login()
        self._save(self._answer(login="a-new-login-password"))
        assert sandbox._ssh_probe is None

    def test_a_save_that_keeps_the_secrets_lifts_nothing(self, ssh_on,
                                                         ssh_secrets):
        """Empty fields keep what is stored: the refused value is still
        the one that would be offered."""
        self._refuse_the_login()
        self._save(self._answer())
        assert sandbox._ssh_auth_rejected
        assert sandbox._ssh_probe is not None

    def test_a_save_of_another_target_lifts_nothing(self, ssh_on,
                                                    ssh_secrets):
        self._refuse_the_login()
        self._save(self._answer(name="other-box", login="its-own-password"),
                   old=None)
        assert sandbox._ssh_auth_rejected

    def test_replacing_the_sudo_password_leaves_the_login_quarantined(
            self, ssh_on, ssh_secrets):
        self._refuse_the_login()
        self._save(self._answer(sudo="a-sudo-password"))
        assert sandbox._ssh_auth_rejected

    def test_replacing_the_sudo_password_lifts_its_own(self, ssh_on,
                                                       ssh_secrets):
        ssh_secrets.put("ssh.%s.sudo" % HOST, "the-sudo-password")
        sandbox._note_sudo_auth_failure(self.REFUSED_SUDO, BACKEND_SSH, True)
        assert sandbox._sudo_rejected.get(BACKEND_SSH)
        self._save(self._answer(sudo="a-new-sudo-password"))
        assert not sandbox._sudo_rejected.get(BACKEND_SSH)

    def test_replacing_the_login_leaves_sudo_quarantined(self, ssh_on,
                                                         ssh_secrets):
        ssh_secrets.put("ssh.%s.sudo" % HOST, "the-sudo-password")
        sandbox._note_sudo_auth_failure(self.REFUSED_SUDO, BACKEND_SSH, True)
        self._save(self._answer(login="a-new-login-password"))
        assert sandbox._sudo_rejected.get(BACKEND_SSH)

    def test_the_sudo_quarantine_says_to_replace_it_in_ssh(self, ssh_on,
                                                           ssh_secrets):
        ssh_secrets.put("ssh.%s.sudo" % HOST, "the-sudo-password")
        sandbox._note_sudo_auth_failure(self.REFUSED_SUDO, BACKEND_SSH, True)
        reason = sandbox.sudo_refusal(BACKEND_SSH)
        assert f"the SSH target `{HOST}`" in reason
        assert "in `/ssh` and the next command tries the new one" in reason
        assert f"`venastine --ssh edit {HOST}` and launch again" in reason
        assert "/secrets set" not in reason and "restart" not in reason


class _FakeProc:
    returncode = 0
    # What was written to this process's stdin, so a test can assert the
    # ABSENCE as easily as the presence. Slice 5b gave `communicate` an
    # `input` -- a sudo password on the root path and None everywhere
    # else -- and a double that simply swallowed it would let the
    # no-secret claims below pass without being about anything.
    last_input = None

    def communicate(self, input=None, timeout=None):     # noqa: A002
        _FakeProc.last_input = input
        return ("ok", "")


class TestTheRunPathServesTheSecrets:

    @staticmethod
    def _capture(monkeypatch):
        seen = {}

        def _popen(args, **kwargs):
            seen["env"] = kwargs.get("env") or {}
            seen["args"] = list(args)
            return _FakeProc()

        monkeypatch.setattr(sandbox.subprocess, "Popen", _popen)
        return seen

    def test_an_ordinary_run_writes_nothing_to_the_remote_stdin(
            self, ssh_on, ssh_secrets, monkeypatch):
        """Slice 5b put an `input` on this call for the sudo password.
        This route carries a LOGIN secret and no root, so the answer must
        still be None -- the askpass socket is how a login password
        travels, and stdin stays the command's."""
        self._capture(monkeypatch)
        _FakeProc.last_input = "not-overwritten"
        sandbox._run_ssh("echo hi", "/local/ws")
        assert _FakeProc.last_input is None

    def test_the_env_carries_the_token_and_never_a_value(
            self, ssh_on, ssh_secrets, monkeypatch):
        seen = self._capture(monkeypatch)
        sandbox._run_ssh("echo hi", "/local/ws")
        env = seen["env"]
        assert "VEN_ASKPASS_TOKEN" in env
        assert env["SSH_ASKPASS_REQUIRE"] == "force"
        joined = "".join(env.values()) + " ".join(seen["args"])
        assert "the-login-password" not in joined
        assert "the-key-passphrase" not in joined
        assert "a master passphrase" not in joined

    def test_the_scrubbed_environment_is_still_the_base(
            self, ssh_on, ssh_secrets, monkeypatch):
        """SS42's scrub is not given up to make room for the token."""
        seen = self._capture(monkeypatch)
        sandbox._run_ssh("echo hi", "/local/ws")
        assert "PROGRAMDATA" in seen["env"] or os.name != "nt"
        assert "ANTHROPIC_API_KEY" not in seen["env"]

    def test_with_nothing_stored_no_askpass_variables_appear(
            self, ssh_on, no_store, monkeypatch):
        seen = self._capture(monkeypatch)
        sandbox._run_ssh("echo hi", "/local/ws")
        assert "VEN_ASKPASS_TOKEN" not in seen["env"]
        assert "SSH_ASKPASS" not in seen["env"]
        assert "SSH_ASKPASS_REQUIRE" not in seen["env"]

    def test_the_helper_is_cleaned_up_after_the_run(self, ssh_on,
                                                     ssh_secrets,
                                                     monkeypatch):
        seen = self._capture(monkeypatch)
        sandbox._run_ssh("echo hi", "/local/ws")
        assert not os.path.exists(seen["env"]["SSH_ASKPASS"])


# ===========================================================================

class _FakeSessionProc:
    """What `SessionProcess` actually calls, which is not what
    `_FakeProc` above offers: a one-shot is driven through
    `communicate`, a session through `poll`, `wait`, `terminate` and
    `kill`."""

    returncode = 0
    pid = 4242
    stdout = None
    stdin = None

    def __init__(self, alive=True) -> None:
        self._alive = alive

    def poll(self):
        return None if self._alive else self.returncode

    def wait(self, timeout=None):
        self._alive = False
        return self.returncode

    def terminate(self):
        self._alive = False

    def kill(self):
        self._alive = False


class TestTheSessionGetsTheSameWindowAsTheOneShot:
    """S02-02 and S02-04, batch 142.

    EP6 one layer down. `_ssh_auth_options` is the ONE place the auth
    mode is decided and it takes `BatchMode=yes` off as soon as anything
    is stored -- because BatchMode suppresses askpass too, so the
    anti-hang property moves to the listener. But the ENVIRONMENT that
    mode depends on was composed at two call sites, and only `_run_ssh`
    knew: a background session on the same host got the argv whose
    anti-hang property is a listener, with no listener, and waited for a
    password it had no way to answer.

    So the tests below are mostly ONE RELATION rather than two
    assertions. `TestTheRunPathServesTheSecrets` above pins the one-shot
    environment; what was missing is anything holding the session
    against it for the same store.
    """

    #: What `askpass.serving` contributes. Named here rather than read
    #: off `Serving.env`, so dropping a variable from the module is what
    #: goes red instead of being adopted as the new expectation.
    ASKPASS_KEYS = frozenset({
        "SSH_ASKPASS", "SSH_ASKPASS_REQUIRE",
        "VEN_ASKPASS_PORT", "VEN_ASKPASS_TOKEN",
    })

    @staticmethod
    def _session(monkeypatch, tmp_path, alive=True, **kwargs):
        """Start a background session, capturing what `_popen_session`
        was about to hand the operating system."""
        seen = {}

        def _popen(args, **popen_kwargs):
            seen["env"] = dict(popen_kwargs.get("env") or {})
            seen["args"] = list(args)
            return _FakeSessionProc(alive=alive)

        monkeypatch.setattr(sandbox, "_popen_session", _popen)
        session = sandbox.start_sandboxed(
            "sleep 60", str(tmp_path), profile=_profile(),
            docker_available=True, timeout_s=60, backend=BACKEND_SSH,
            **kwargs)
        return seen, session

    @staticmethod
    def _one_shot(monkeypatch):
        """The control path, which has been right since slice 5a."""
        seen = {}

        def _popen(args, **popen_kwargs):
            seen["env"] = dict(popen_kwargs.get("env") or {})
            return _FakeProc()

        monkeypatch.setattr(sandbox.subprocess, "Popen", _popen)
        sandbox._run_ssh("echo hi", "/local/ws")
        return seen

    def test_the_session_environment_carries_the_askpass_window(
            self, ssh_on, ssh_secrets, monkeypatch, tmp_path):
        """The defect, directly: four variables on the one-shot path and
        none on the session path, same store and same host."""
        seen, session = self._session(monkeypatch, tmp_path)
        try:
            assert self.ASKPASS_KEYS.issubset(seen["env"])
            assert seen["env"]["SSH_ASKPASS_REQUIRE"] == "force"
        finally:
            session.release_credentials()

    def test_the_session_and_the_one_shot_agree_for_the_same_store(
            self, ssh_on, ssh_secrets, monkeypatch, tmp_path):
        """THE RELATION, and the reason it is a relation rather than two
        copies of a list: what must hold is that the two paths compose
        the SAME window, so a variable added to one and not the other is
        a failure here no matter which one it was."""
        session_seen, session = self._session(monkeypatch, tmp_path)
        session.release_credentials()
        one_shot_seen = self._one_shot(monkeypatch)

        def askpass_keys(env):
            return {k for k in env if "ASKPASS" in k}

        assert askpass_keys(session_seen["env"]) == \
            askpass_keys(one_shot_seen["env"])
        # And the values that are not per-connection must match too: the
        # port and the token differ by construction, the requirement
        # does not.
        assert session_seen["env"]["SSH_ASKPASS_REQUIRE"] == \
            one_shot_seen["env"]["SSH_ASKPASS_REQUIRE"]

    def test_the_session_argv_and_the_window_come_from_one_decision(
            self, ssh_on, ssh_secrets, monkeypatch, tmp_path):
        """The two halves that must not drift: if the argv says
        `BatchMode=no` -- which is what a stored credential buys -- then
        the environment has to carry the listener that replaces it. This
        is the pair `_ssh_auth_options` documents and nothing held."""
        seen, session = self._session(monkeypatch, tmp_path)
        try:
            assert "BatchMode=no" in seen["args"]
            assert "VEN_ASKPASS_TOKEN" in seen["env"]
        finally:
            session.release_credentials()

    def test_no_secret_value_reaches_the_argv_or_the_environment(
            self, ssh_on, ssh_secrets, monkeypatch, tmp_path):
        seen, session = self._session(monkeypatch, tmp_path)
        try:
            joined = "".join(seen["env"].values()) + " ".join(seen["args"])
            assert "the-login-password" not in joined
            assert "the-key-passphrase" not in joined
            assert "a master passphrase" not in joined
        finally:
            session.release_credentials()

    def test_with_nothing_stored_the_session_opens_no_listener(
            self, ssh_on, no_store, monkeypatch, tmp_path):
        """The control, and the half that keeps slice 4 intact: with
        nothing stored the argv is `BatchMode=yes` and no socket is
        opened at all."""
        seen, session = self._session(monkeypatch, tmp_path)
        try:
            assert not self.ASKPASS_KEYS.intersection(seen["env"])
            assert "BatchMode=yes" in seen["args"]
        finally:
            session.release_credentials()

    def test_the_listener_is_closed_when_the_session_is_killed(
            self, ssh_on, ssh_secrets, monkeypatch, tmp_path):
        """A session OUTLIVES the call that started it, so the window
        cannot be a block -- and a window nobody closes is a listener
        holding a password until its own deadline."""
        seen, session = self._session(monkeypatch, tmp_path)
        helper = seen["env"]["SSH_ASKPASS"]
        assert os.path.exists(helper)
        session.kill()
        assert not os.path.exists(helper)

    def test_the_listener_is_closed_when_the_session_ends_by_itself(
            self, ssh_on, ssh_secrets, monkeypatch, tmp_path):
        """Not every session is killed. The first `poll` that sees the
        process gone releases it, so the ordinary end of a short command
        is not the path that leaks."""
        seen, session = self._session(monkeypatch, tmp_path,
                                      alive=False)
        helper = seen["env"]["SSH_ASKPASS"]
        assert os.path.exists(helper)
        assert session.poll() == 0   # _FakeSessionProc.returncode
        assert not os.path.exists(helper)

    def test_releasing_twice_is_not_an_error(
            self, ssh_on, ssh_secrets, monkeypatch, tmp_path):
        """`kill`, `poll` and `wait` can all reach it, from more than
        one thread."""
        _, session = self._session(monkeypatch, tmp_path)
        session.release_credentials()
        session.release_credentials()
        session.kill()

    def test_killing_a_session_that_already_ended_still_releases(
            self, ssh_on, ssh_secrets, monkeypatch, tmp_path):
        """`kill` returns early when the process has already gone,
        and that exit skipped the release until batch 142 put the
        release in a `finally` round the whole method. A session
        that ends by itself and is then reaped is the ORDINARY
        shape, not the corner."""
        seen, session = self._session(monkeypatch, tmp_path,
                                      alive=False)
        helper = seen["env"]["SSH_ASKPASS"]
        assert os.path.exists(helper)
        session.kill()
        assert not os.path.exists(helper)

    def test_a_root_session_holds_the_plaintext_inside_a_guard(
            self, ssh_on, ssh_secrets, monkeypatch, tmp_path):
        """S02-04. SS60 locks the store on anything that is not "still
        working normally", and an exception escaping a secret consumer
        is one of its triggers. Both one-shot routes wrap the window;
        the session route wrapped nothing, on the route that holds the
        plaintext LONGEST -- `start_sandboxed` returns while the
        password is still being written.

        Asserted as an ORDER rather than as a call count, because what
        was wrong was not that `guarded` was missing from the file but
        that the span was outside it."""
        order = []

        @contextlib.contextmanager
        def _guarded(reason):
            order.append("enter:%s" % reason)
            try:
                yield
            finally:
                order.append("exit")

        def _popen(args, **kwargs):
            order.append("popen")
            return _FakeSessionProc()

        monkeypatch.setattr(sandbox.secrets, "guarded", _guarded)
        monkeypatch.setattr(sandbox, "_popen_session", _popen)
        # The sudo GATE is test_sudo.py's subject; what is under test
        # here is only where the plaintext is held relative to the
        # guard, so the gate is answered and the secret is a sentinel.
        monkeypatch.setattr(sandbox, "sudo_refusal", lambda backend: "")
        monkeypatch.setattr(sandbox, "_sudo_secret",
                            lambda backend: "sentinel-secret")
        monkeypatch.setattr(sandbox, "_feed_sudo_password",
                            lambda proc, secret: order.append("feed"))
        session = sandbox.start_sandboxed(
            "whoami", str(tmp_path), profile=_profile(),
            docker_available=True, timeout_s=60, backend=BACKEND_SSH,
            needs_root=True)
        session.release_credentials()
        assert order == ["enter:a root command over SSH", "popen",
                         "feed", "exit"]

    def test_a_failure_inside_the_window_still_closes_it(
            self, ssh_on, ssh_secrets, monkeypatch, tmp_path):
        """The listener is hand-held rather than `with`-held, so the
        failure path is the one that has to be written down. `serving`'s
        `__exit__` is what locks the store (SS60), which is why the
        cleanup goes through it rather than through `_cleanup`."""
        helpers = []

        def _popen(args, **kwargs):
            helpers.append(kwargs["env"]["SSH_ASKPASS"])
            raise OSError("no route to host")

        monkeypatch.setattr(sandbox, "_popen_session", _popen)
        with pytest.raises(SandboxUnavailable):
            sandbox.start_sandboxed(
                "sleep 60", str(tmp_path), profile=_profile(),
                docker_available=True, timeout_s=60,
                backend=BACKEND_SSH)
        assert helpers and not os.path.exists(helpers[0])


# ===========================================================================
@pytest.mark.skipif(not os.environ.get("VEN_TEST_SSH_HOST"),
                    reason="no SSH host configured for tests "
                           "(set VEN_TEST_SSH_*)")
class TestAgainstARealHostWithStoredCredentials:
    """Slice 5a against a real sshd (SS63, SS64).

    Batch 102 earned this file's live section on its first run: the mocked
    tests all handed `_ssh_argv` a known_hosts path, so all 122 of them
    asserted an assumption that production did not hold. These three auth
    shapes are the same kind of claim -- a prompt string, an option
    interaction and a subprocess boundary -- and none of them can be proved
    by a mock that decides what ssh would have asked.

    Needs, beyond the slice 4 variables: VEN_TEST_SSH_ENCKEY (a passphrase-
    protected identity), VEN_TEST_SSH_KEYPASS, VEN_TEST_SSH_PASSWORD, and
    VEN_TEST_SSH_STACKED_PORT / VEN_TEST_SSH_STACKED_HOSTKEY for a server
    requiring `publickey,password`.
    """

    @pytest.fixture(autouse=True)
    def live(self, tmp_path, monkeypatch):
        from security import secrets

        _live_target(identity_file="")
        monkeypatch.setattr(config, "SSH_BINARY", "")
        set_posture(monkeypatch, allow_ssh_backend=True)
        monkeypatch.setenv("AGENT_SECRETS_FILE",
                           str(tmp_path / "secrets.json"))
        secrets.lock()
        sandbox._reset_ssh_auth_quarantine()
        secrets.create("a live master passphrase")
        sandbox._reset_ssh_probe()
        yield secrets
        secrets.lock()
        sandbox._reset_ssh_probe()
        sandbox._reset_ssh_auth_quarantine()

    @staticmethod
    def _name(suffix):
        return "ssh.%s.%s" % (_env("VEN_TEST_SSH_HOST"), suffix)

    @pytest.mark.skipif(not os.environ.get("VEN_TEST_SSH_ENCKEY"),
                        reason="no encrypted key configured")
    def test_an_encrypted_key_is_unlocked_from_the_store(self, live,
                                                         monkeypatch):
        """Slice 4 could not use this key at all: `BatchMode=yes` made an
        encrypted key with no agent fail in 0.12 s, which was the whole
        point. The harness holding the passphrase is what changes it."""
        _live_target(identity_file=_env("VEN_TEST_SSH_ENCKEY"))
        live.put(self._name("key_passphrase"), _env("VEN_TEST_SSH_KEYPASS"))
        sandbox._reset_ssh_probe()
        result = sandbox._run_ssh("id -un", _env("VEN_TEST_SSH_WS"))
        assert result["return_code"] == 0
        assert result["stdout"].strip() == _env("VEN_TEST_SSH_USER")

    @pytest.mark.skipif(not os.environ.get("VEN_TEST_SSH_ENCKEY"),
                        reason="no encrypted key configured")
    def test_the_same_key_WITHOUT_the_stored_passphrase_refuses_fast(
            self, live, monkeypatch):
        """SS47's measurement, still true: with nothing stored the argv is
        slice 4's, and an encrypted key with no agent FAILS rather than
        hanging. The bound is what makes key-only safe rather than
        limiting, and it must survive slice 5."""
        import time

        _live_target(identity_file=_env("VEN_TEST_SSH_ENCKEY"))
        sandbox._reset_ssh_probe()
        started = time.monotonic()
        with pytest.raises(SandboxUnavailable):
            sandbox._run_ssh("id -un", _env("VEN_TEST_SSH_WS"))
        assert time.monotonic() - started < 15

    @staticmethod
    def _unlock_at_first_use(live):
        """Lock the store, then do what the loop does before the gate
        (ROADMAP_v3 §149, ST5): the shell tool's `prepare` hook, answered
        with the master passphrase the fixture created the store with."""
        from core import interaction

        live.lock()
        sandbox._reset_ssh_probe()
        assert not sandbox.ssh_available(), \
            "probed with the store locked: the key-only drop ST5 removes"
        asked = []
        refusal = shell.shell_prepare(
            {"command": "id -un", "backend": "ssh"}, None,
            interaction.ResponseChannel(ask=lambda request: (
                asked.append(request.kind), "a live master passphrase")[1]))
        assert refusal is None
        assert asked == [interaction.SECRET]
        assert live.is_unlocked()
        # The probe runs now, with the store open. One made while it was
        # locked would have failed key-only and been kept for the process.
        assert sandbox.ssh_available(), sandbox.ssh_unavailable_reason()

    @pytest.mark.skipif(not os.environ.get("VEN_TEST_SSH_ENCKEY"),
                        reason="no encrypted key configured")
    def test_a_locked_stores_key_passphrase_is_asked_for_then_used(
            self, live, monkeypatch):
        """ROADMAP_v3 §149 (ST5) end to end. Before batch 340 this command
        went out key-only and failed in 0.12 s, the passphrase it needed
        sitting in a store nobody was asked to open."""
        _live_target(identity_file=_env("VEN_TEST_SSH_ENCKEY"))
        live.put(self._name("key_passphrase"), _env("VEN_TEST_SSH_KEYPASS"))
        self._unlock_at_first_use(live)
        result = sandbox._run_ssh("id -un", _env("VEN_TEST_SSH_WS"))
        assert result["return_code"] == 0
        assert result["stdout"].strip() == _env("VEN_TEST_SSH_USER")

    @pytest.mark.skipif(not os.environ.get("VEN_TEST_SSH_PASSWORD"),
                        reason="no account password configured")
    def test_a_locked_stores_login_password_is_asked_for_then_used(
            self, live, monkeypatch):
        live.put(self._name("login"), _env("VEN_TEST_SSH_PASSWORD"))
        self._unlock_at_first_use(live)
        result = sandbox._run_ssh("id -un", _env("VEN_TEST_SSH_WS"))
        assert result["return_code"] == 0
        assert result["stdout"].strip() == _env("VEN_TEST_SSH_USER")

    @pytest.mark.skipif(not os.environ.get("VEN_TEST_SSH_PASSWORD"),
                        reason="no account password configured")
    def test_a_password_only_host_authenticates_from_the_store(
            self, live, monkeypatch):
        live.put(self._name("login"), _env("VEN_TEST_SSH_PASSWORD"))
        sandbox._reset_ssh_probe()
        result = sandbox._run_ssh("id -un", _env("VEN_TEST_SSH_WS"))
        assert result["return_code"] == 0
        assert result["stdout"].strip() == _env("VEN_TEST_SSH_USER")

    @pytest.mark.skipif(not os.environ.get("VEN_TEST_SSH_STACKED_PORT"),
                        reason="no stacked-auth server configured")
    def test_a_stacked_host_needs_BOTH_and_gets_both(self, live,
                                                     monkeypatch):
        """`AuthenticationMethods publickey,password` -- the owner's case.
        Measured: two askpass invocations, the key passphrase then the
        account password, in that order."""
        _live_target(port=int(_env("VEN_TEST_SSH_STACKED_PORT")),
                     host_key=open(_env("VEN_TEST_SSH_STACKED_HOSTKEY"),
                                   encoding="utf-8").read(),
                     identity_file=_env("VEN_TEST_SSH_ENCKEY"))
        live.put(self._name("key_passphrase"), _env("VEN_TEST_SSH_KEYPASS"))
        live.put(self._name("login"), _env("VEN_TEST_SSH_PASSWORD"))
        sandbox._reset_ssh_probe()
        result = sandbox._run_ssh("id -un", _env("VEN_TEST_SSH_WS"))
        assert result["return_code"] == 0
        assert result["stdout"].strip() == _env("VEN_TEST_SSH_USER")

    @pytest.mark.skipif(not os.environ.get("VEN_TEST_SSH_PASSWORD"),
                        reason="no account password configured")
    def test_a_WRONG_stored_password_refuses_and_quarantines(
            self, live, monkeypatch):
        """The lockout guard, against a real server that really refuses.
        Measured: one refused call makes TWO authentication attempts, so
        the value that matters is that the SECOND call makes none."""
        live.put(self._name("login"), "definitely-not-the-password")
        sandbox._reset_ssh_probe()
        with pytest.raises(SandboxUnavailable):
            sandbox._run_ssh("id -un", _env("VEN_TEST_SSH_WS"))
        assert not sandbox.ssh_available()
        assert "stored credentials" in sandbox.ssh_unavailable_reason()
        assert sandbox._ssh_stored_secrets() == {}

    @pytest.mark.skipif(not os.environ.get("VEN_TEST_SSH_PASSWORD"),
                        reason="no account password configured")
    def test_the_password_does_not_reach_the_remote_environment(
            self, live, monkeypatch):
        """The askpass variables are the LOCAL client's. Nothing about
        them may cross, and the token is spent by the time this runs."""
        live.put(self._name("login"), _env("VEN_TEST_SSH_PASSWORD"))
        sandbox._reset_ssh_probe()
        result = sandbox._run_ssh("printenv || true",
                                  _env("VEN_TEST_SSH_WS"))
        assert _env("VEN_TEST_SSH_PASSWORD") not in result["stdout"]
        assert "VEN_ASKPASS_TOKEN" not in result["stdout"]
        assert "SSH_ASKPASS" not in result["stdout"]

# ===========================================================================
# ---- TECHNICAL_DEBT 36 (batch 117): the known_hosts file nothing removed --
# ===========================================================================

class TestTheKnownHostsFileIsCleanedUp:
    """`_write_known_hosts` mkstemps a file and stored the path; the only
    `os.unlink` was in `_reset_ssh_probe`, which no production code calls --
    conftest and this file are its only two callers. One file per process
    rather than per call, so it never grew unbounded, but every SSH-using
    run left a `venastine_known_hosts_*` behind in TMPDIR.

    The pinned host key is public, so this is hygiene rather than exposure.
    Registration and removal are asserted separately because an `atexit`
    handler cannot be watched firing from inside the process that
    registered it.
    """

    def test_writing_the_file_registers_its_removal(self, monkeypatch):
        registered = []
        monkeypatch.setattr(sandbox.atexit, "register",
                            lambda fn, *a: registered.append((fn, a)))

        path = sandbox._write_known_hosts("example.com ssh-ed25519 AAAAC3Nz")
        try:
            assert registered, "nothing was registered for cleanup"
            handler, args = registered[-1]
            assert handler is sandbox._remove_known_hosts
            assert args == (path,)
        finally:
            if os.path.exists(path):
                os.unlink(path)

    def test_the_handler_removes_the_file(self):
        path = sandbox._write_known_hosts("example.com ssh-ed25519 AAAAC3Nz")
        assert os.path.exists(path)

        sandbox._remove_known_hosts(path)

        assert not os.path.exists(path)

    def test_the_handler_is_quiet_about_a_file_already_gone(self):
        """It runs at interpreter shutdown, where `_reset_ssh_probe` may
        already have unlinked the file in a test run -- and a cleanup that
        raises on the way out turns a tidy-up into a traceback.
        """
        path = sandbox._write_known_hosts("example.com ssh-ed25519 AAAAC3Nz")
        sandbox._remove_known_hosts(path)

        sandbox._remove_known_hosts(path)       # must not raise
        sandbox._remove_known_hosts(path + "-never-existed")


class TestASessionsRefusedLoginIsQuarantinedToo:
    """TECHNICAL_DEBT 51, batch 160. `_note_ssh_auth_failure` read a
    one-shot's stderr, and a session has none to read. One refused call is
    two authentication attempts, so a model starting background sessions
    against a host whose stored password is wrong was exactly "a harness
    that retried on every command", and the quarantine did not reach it.
    The session manager now hands the first output to `note_exit`, and the
    matching stays in the sandbox."""

    @staticmethod
    def _session(monkeypatch, tmp_path):
        monkeypatch.setattr(sandbox, "_popen_session",
                            lambda args, **kwargs: _FakeSessionProc())
        return sandbox.start_sandboxed(
            "sleep 60", str(tmp_path), profile=_profile(),
            docker_available=True, timeout_s=60, backend=BACKEND_SSH)

    def test_a_refused_login_quarantines_the_stored_credentials(
            self, ssh_on, ssh_secrets, monkeypatch, tmp_path):
        session = self._session(monkeypatch, tmp_path)
        try:
            session.note_exit(
                255, "agent@build: Permission denied (publickey,password).\n")
        finally:
            session.release_credentials()
        assert not sandbox.ssh_available()
        assert sandbox._ssh_stored_secrets() == {}

    def test_a_remote_program_printing_it_does_not(
            self, ssh_on, ssh_secrets, monkeypatch, tmp_path):
        """The gate: a session's stream is everything the remote program
        printed, and "Permission denied" is an ordinary thing for one to
        print. Only 255 -- ssh's own status -- says the login failed."""
        session = self._session(monkeypatch, tmp_path)
        try:
            session.note_exit(1, "cat: /root/notes: Permission denied\n")
        finally:
            session.release_credentials()
        assert sandbox.ssh_available()

    def test_a_session_that_offered_nothing_has_nothing_to_quarantine(
            self, ssh_on, no_store, monkeypatch, tmp_path):
        session = self._session(monkeypatch, tmp_path)
        session.note_exit(255, "agent@build: Permission denied (publickey).\n")
        assert sandbox.ssh_available()
