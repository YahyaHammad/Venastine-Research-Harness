"""
ROADMAP_v3 §132: the container's own flags, and a `.venastine/` the
container cannot read (CH1-CH6).

CH1 `sandbox_no_new_privileges` ships ON: `--security-opt no-new-privileges`
    on every container, and the badge says so when it is off;
CH2 `sandbox_drop_capabilities` ships off: `--cap-drop ALL` when on;
CH3 `sandbox_run_as_user` ships off: Docker `--user` with this process's
    uid and gid, or 1000:1000 on a host with none, and Podman
    `--userns=keep-id`;
CH4 `sandbox_read_only_root` ships off: `--read-only` and a /tmp that can
    run programs when on;
CH5 the four are authority keys, bound once into the frozen posture, and no
    settings file can set one;
CH6 a `.venastine/` in the workspace is covered by an empty read-only
    tmpfs, so a command can neither change it nor read it.

Every flag is checked on the one builder the one-shot, the background
session and the interactive shell share, so none of them can run in a
laxer container than the others.
"""

import dataclasses
import os

import pytest

import config
import config_edit
import config_schema
from core import config_loader
from security import posture, sandbox
from security.posture import ContainerHardening
from tests.conftest import set_posture

ALL_ON = ContainerHardening(no_new_privileges=True, drop_capabilities=True,
                            run_as_user=True, read_only_root=True,
                            drop_mknod_setfcap=True)
ALL_OFF = ContainerHardening(no_new_privileges=False, drop_capabilities=False,
                             run_as_user=False, read_only_root=False,
                             drop_mknod_setfcap=False)

KEYS = ("sandbox_no_new_privileges", "sandbox_drop_capabilities",
        "sandbox_run_as_user", "sandbox_read_only_root")


def _harden(monkeypatch, **fields):
    set_posture(monkeypatch,
                container_hardening=ContainerHardening(**fields))


def _argv(workspace, runtime=sandbox.DOCKER, **kwargs):
    return sandbox._docker_argv("ls", str(workspace), False, False, runtime,
                                "n", **kwargs)


def _options(argv):
    """The runtime's own options: everything before the image. A flag after
    it would be an argument to the command, not to the runtime."""
    return argv[:argv.index(config.SANDBOX_DOCKER_IMAGE)]


def _has(argv, *flags):
    """Whether *flags* appear in order, side by side, among the options."""
    options = _options(argv)
    width = len(flags)
    return any(tuple(options[i:i + width]) == flags
               for i in range(len(options) - width + 1))


SHAPES = {
    "one-shot": {},
    "session": {"session_timeout_s": 600},
    "interactive": {"session_timeout_s": 600,
                    "prompt_token": "VEN0123abcd>"},
}


# ===========================================================================
# ---- CH1: no-new-privileges ships on -----------------------------------------
# ===========================================================================

class TestNoNewPrivilegesShipsOn:

    def test_the_shipped_value_is_on(self):
        assert config.SANDBOX_NO_NEW_PRIVILEGES is True
        assert posture._from_config().container_hardening == \
            ContainerHardening()
        assert ContainerHardening().no_new_privileges is True

    @pytest.mark.parametrize("shape", sorted(SHAPES))
    def test_every_container_shape_carries_it(self, tmp_path, shape):
        """The test process's own posture is the shipped one, so this is
        the argv an unchanged install builds."""
        assert _has(_argv(tmp_path, **SHAPES[shape]),
                    "--security-opt", "no-new-privileges")

    @pytest.mark.parametrize("runtime", [sandbox.DOCKER, sandbox.PODMAN])
    def test_both_runtimes_get_the_same_flag(self, tmp_path, runtime):
        assert _has(_argv(tmp_path, runtime),
                    "--security-opt", "no-new-privileges")

    def test_off_leaves_it_out(self, tmp_path, monkeypatch):
        _harden(monkeypatch, no_new_privileges=False)
        assert "no-new-privileges" not in _argv(tmp_path)
        assert "--security-opt" not in _argv(tmp_path)

    def test_off_is_on_the_badge(self, monkeypatch):
        _harden(monkeypatch, no_new_privileges=False)
        reasons = dict(posture.current().unsafe_reasons())
        assert "new privs allowed" in reasons
        assert "sandbox_no_new_privileges is off" in reasons[
            "new privs allowed"]

    def test_on_says_nothing(self, monkeypatch):
        _harden(monkeypatch)
        labels = dict(posture.current().unsafe_reasons())
        assert "new privs allowed" not in labels

    def test_the_label_fits_the_sidebar(self):
        """The sidebar is twenty columns, which is why the pair carries a
        label at all (UN3)."""
        reasons = dataclasses.replace(
            posture.current(), container_hardening=ALL_OFF).unsafe_reasons()
        (label,) = [label for label, _ in reasons
                    if label == "new privs allowed"]
        assert len(label) <= 20

    @pytest.mark.parametrize("field", ["drop_capabilities", "run_as_user",
                                       "read_only_root"])
    def test_the_three_that_tighten_are_not_on_the_badge(self, monkeypatch,
                                                         field):
        """On, each of the other three is STRICTER than the shipped
        container, so it is not a weakening for the badge to report."""
        _harden(monkeypatch, **{field: True})
        assert posture.current().unsafe_reasons() == []


# ===========================================================================
# ---- CH2: --cap-drop ALL ships off ---------------------------------------------
# ===========================================================================

class TestDropCapabilities:

    def test_it_ships_off(self, tmp_path):
        assert config.SANDBOX_DROP_CAPABILITIES is False
        # Since ROADMAP_v3 §140 (CD1) two named capabilities are dropped
        # by default; ALL is not.
        assert not _has(_argv(tmp_path), "--cap-drop", "ALL")

    @pytest.mark.parametrize("runtime", [sandbox.DOCKER, sandbox.PODMAN])
    def test_on_drops_every_capability(self, tmp_path, monkeypatch, runtime):
        _harden(monkeypatch, drop_capabilities=True)
        assert _has(_argv(tmp_path, runtime), "--cap-drop", "ALL")

    @pytest.mark.parametrize("shape", sorted(SHAPES))
    def test_on_reaches_every_shape(self, tmp_path, monkeypatch, shape):
        _harden(monkeypatch, drop_capabilities=True)
        assert _has(_argv(tmp_path, **SHAPES[shape]), "--cap-drop", "ALL")


# ===========================================================================
# ---- CH3: run as the user ships off ---------------------------------------------
# ===========================================================================

class TestRunAsUser:

    def test_it_ships_off(self, tmp_path):
        assert config.SANDBOX_RUN_AS_USER is False
        argv = _argv(tmp_path)
        assert "--user" not in argv
        assert "--userns=keep-id" not in argv

    def test_docker_gets_this_process_uid_and_gid(self, monkeypatch):
        monkeypatch.setattr(os, "getuid", lambda: 1234, raising=False)
        monkeypatch.setattr(os, "getgid", lambda: 5678, raising=False)
        assert sandbox._container_user() == "1234:5678"

    def test_a_host_with_no_uid_gets_1000(self, monkeypatch):
        """Windows has no os.getuid. The owner's answer: 1000:1000, which
        was measured under Docker Desktop to leave a file Windows made
        writable and to make a file Windows owns."""
        monkeypatch.delattr(os, "getuid", raising=False)
        monkeypatch.delattr(os, "getgid", raising=False)
        assert sandbox._container_user() == "1000:1000"
        assert sandbox.WINDOWS_CONTAINER_USER == "1000:1000"

    def test_a_uid_of_0_is_still_passed(self, monkeypatch):
        """Root launching the harness gets `--user 0:0`, which is what it
        asked for; the key is not a privilege check."""
        monkeypatch.setattr(os, "getuid", lambda: 0, raising=False)
        monkeypatch.setattr(os, "getgid", lambda: 0, raising=False)
        assert sandbox._container_user() == "0:0"

    def test_this_host_is_answered(self):
        expected = (f"{os.getuid()}:{os.getgid()}" if hasattr(os, "getuid")
                    else "1000:1000")
        assert sandbox._container_user() == expected

    def test_docker_gets_user(self, tmp_path, monkeypatch):
        _harden(monkeypatch, run_as_user=True)
        monkeypatch.setattr(sandbox, "_container_user", lambda: "42:43")
        argv = _argv(tmp_path)
        assert _has(argv, "--user", "42:43")
        assert "--userns=keep-id" not in argv

    def test_podman_gets_keep_id_and_no_user(self, tmp_path, monkeypatch):
        """Rootless Podman maps container root to the user who started it,
        so `--user` would put a command's files on a subordinate uid."""
        _harden(monkeypatch, run_as_user=True)
        argv = _argv(tmp_path, sandbox.PODMAN)
        assert "--userns=keep-id" in _options(argv)
        assert "--user" not in argv

    @pytest.mark.parametrize("shape", sorted(SHAPES))
    def test_on_reaches_every_shape(self, tmp_path, monkeypatch, shape):
        _harden(monkeypatch, run_as_user=True)
        monkeypatch.setattr(sandbox, "_container_user", lambda: "42:43")
        assert _has(_argv(tmp_path, **SHAPES[shape]), "--user", "42:43")


# ===========================================================================
# ---- CH4: a read-only root ships off ----------------------------------------------
# ===========================================================================

class TestReadOnlyRoot:

    def test_it_ships_off(self, tmp_path):
        assert config.SANDBOX_READ_ONLY_ROOT is False
        argv = _argv(tmp_path)
        assert "--read-only" not in argv
        assert "/tmp:exec" not in argv  # nosec B108 - a container mountpoint, asserted absent

    @pytest.mark.parametrize("runtime", [sandbox.DOCKER, sandbox.PODMAN])
    def test_on_is_read_only_with_a_tmp_that_runs_programs(
            self, tmp_path, monkeypatch, runtime):
        """`exec` because Docker's tmpfs default is noexec, which was
        measured to stop a venv in /tmp running its own pip."""
        _harden(monkeypatch, read_only_root=True)
        argv = _argv(tmp_path, runtime)
        assert "--read-only" in _options(argv)
        assert _has(argv, "--tmpfs", "/tmp:exec")  # nosec B108 - a container mountpoint

    @pytest.mark.parametrize("shape", sorted(SHAPES))
    def test_on_reaches_every_shape(self, tmp_path, monkeypatch, shape):
        _harden(monkeypatch, read_only_root=True)
        argv = _argv(tmp_path, **SHAPES[shape])
        assert "--read-only" in _options(argv)


# ===========================================================================
# ---- All four together ----------------------------------------------------------
# ===========================================================================

class TestAllFour:

    def test_all_on_is_every_flag_once_before_the_image(self, tmp_path,
                                                        monkeypatch):
        set_posture(monkeypatch, container_hardening=ALL_ON)
        monkeypatch.setattr(sandbox, "_container_user", lambda: "42:43")
        argv = _argv(tmp_path)
        options = _options(argv)
        for flag in ("--security-opt", "--cap-drop", "--user", "--read-only"):
            assert options.count(flag) == 1, flag
        assert sandbox._hardening_flags(sandbox.DOCKER) == [
            "--security-opt", "no-new-privileges",
            "--cap-drop", "ALL",
            "--user", "42:43",
            "--read-only", "--tmpfs", "/tmp:exec"]  # nosec B108 - a container mountpoint

    def test_all_off_adds_nothing(self, monkeypatch):
        set_posture(monkeypatch, container_hardening=ALL_OFF)
        assert sandbox._hardening_flags(sandbox.DOCKER) == []
        assert sandbox._hardening_flags(sandbox.PODMAN) == []

    def test_the_command_is_unchanged(self, tmp_path, monkeypatch):
        """The flags are the runtime's; what the container runs is not
        theirs to touch."""
        plain = _argv(tmp_path)
        set_posture(monkeypatch, container_hardening=ALL_ON)
        hardened = _argv(tmp_path)
        image = config.SANDBOX_DOCKER_IMAGE
        assert hardened[hardened.index(image):] == plain[plain.index(image):]

    def test_the_workspace_stays_a_writable_bind(self, tmp_path, monkeypatch):
        set_posture(monkeypatch, container_hardening=ALL_ON)
        argv = _argv(tmp_path)
        real = os.path.realpath(str(tmp_path))
        assert _has(argv, "-v", f"{real}:/workspace")


# ===========================================================================
# ---- CH5: authority keys, bound once ---------------------------------------------
# ===========================================================================

class TestTheyAreAuthority:

    @pytest.mark.parametrize("key", KEYS)
    def test_each_is_an_authority_key_with_its_sentence(self, key):
        assert key in config_schema.HARNESS_AUTHORITY_KEYS
        assert config_edit.authority_key(key) == key
        assert config_edit.AUTHORITY_EFFECT[key].strip()

    @pytest.mark.parametrize("key", KEYS)
    def test_no_environment_variable_sets_one(self, key):
        assert key.upper() not in config_schema.ENV_OVERRIDES

    @pytest.mark.parametrize("key", KEYS)
    def test_no_settings_file_sets_one(self, key):
        with pytest.raises(ValueError, match=key):
            config_loader._validate_settings({key: True}, "project")

    @pytest.mark.parametrize("key", KEYS)
    def test_the_schema_wants_a_real_boolean(self, key):
        """StrictBool: a quoted "false" is not false, and a value that
        coerced would turn a flag on or off that nobody chose."""
        data = dict(config_schema.read_document())
        data[key] = "false"
        with pytest.raises(ValueError, match=rf"{key}: .*boolean"):
            config_schema.validate(data)

    @pytest.mark.parametrize("key", KEYS)
    def test_a_missing_key_is_an_error_not_a_default(self, key):
        """Rule 3 of the schema: every key is in the file. A missing one
        does not quietly fall back to the shipped value."""
        data = dict(config_schema.read_document())
        del data[key]
        with pytest.raises(ValueError, match=key):
            config_schema.validate(data)

    @pytest.mark.parametrize("key,field", [
        ("SANDBOX_NO_NEW_PRIVILEGES", "no_new_privileges"),
        ("SANDBOX_DROP_CAPABILITIES", "drop_capabilities"),
        ("SANDBOX_RUN_AS_USER", "run_as_user"),
        ("SANDBOX_READ_ONLY_ROOT", "read_only_root")])
    def test_each_key_is_read_into_its_own_field(self, monkeypatch, key,
                                                 field):
        """One key flipped at a time, so a field read from the wrong key
        shows: flipping all four together cannot tell two of them apart
        (a surviving mutant found that)."""
        shipped = ContainerHardening()
        flipped = not getattr(shipped, field)
        monkeypatch.setattr(config, key, flipped)
        assert posture._from_config().container_hardening == \
            dataclasses.replace(shipped, **{field: flipped})

    def test_a_config_change_after_bind_moves_nothing(self, tmp_path,
                                                      monkeypatch):
        """UN1: the argv reads the frozen posture, not the config module,
        so `config.X = ...` later in the process changes no container."""
        before = _argv(tmp_path)
        monkeypatch.setattr(config, "SANDBOX_NO_NEW_PRIVILEGES", False)
        monkeypatch.setattr(config, "SANDBOX_DROP_CAPABILITIES", True)
        assert _argv(tmp_path) == before

    def test_both_are_frozen(self):
        current = posture.current()
        with pytest.raises(dataclasses.FrozenInstanceError):
            current.container_hardening = ALL_OFF
        with pytest.raises(dataclasses.FrozenInstanceError):
            current.container_hardening.no_new_privileges = False

    def test_cli_overrides_cannot_name_it_as_four_fields(self):
        """`apply_cli` takes posture FIELD names, and the four keys are not
        fields of their own: they travel as one ContainerHardening."""
        fields = {f.name for f in dataclasses.fields(posture.Posture)}
        assert "container_hardening" in fields
        assert not set(KEYS) & fields


# ===========================================================================
# ---- CH6: .venastine is hidden, not only read-only ---------------------------------
# ===========================================================================

class TestVenastineIsHidden:

    @pytest.fixture
    def project(self, tmp_path):
        (tmp_path / ".venastine").mkdir()
        (tmp_path / ".venastine" / "mcp.json").write_text("{}")
        return tmp_path

    @pytest.mark.parametrize("shape", sorted(SHAPES))
    def test_every_shape_covers_it_with_an_empty_tmpfs(self, project, shape):
        """The interactive shape is the one the finding was about: a line
        typed into it reached `.venastine/` past the token check through
        a glob or an interpreter, and the bind it reached was readable."""
        argv = _argv(project, **SHAPES[shape])
        assert _has(argv, "--tmpfs", "/workspace/.venastine:ro")

    @pytest.mark.parametrize("shape", sorted(SHAPES))
    def test_nothing_binds_the_real_directory(self, project, shape):
        argv = _argv(project, **SHAPES[shape])
        binds = [argv[i + 1] for i, a in enumerate(argv) if a == "-v"]
        assert not [b for b in binds if ".venastine" in b]

    @pytest.mark.parametrize("hardening", [ALL_ON, ALL_OFF])
    def test_it_is_hidden_whatever_the_flags_say(self, project, monkeypatch,
                                                 hardening):
        set_posture(monkeypatch, container_hardening=hardening)
        assert _has(_argv(project), "--tmpfs", "/workspace/.venastine:ro")

    def test_no_directory_no_mount_and_none_made(self, tmp_path):
        """The isdir guard: a mountpoint inside the workspace bind is made
        on the HOST, which would conjure the directory D17 then asks the
        user to trust."""
        argv = _argv(tmp_path)
        assert "/workspace/.venastine:ro" not in argv
        assert not (tmp_path / ".venastine").exists()

    def test_a_file_named_venastine_is_not_covered(self, tmp_path):
        """Not a directory, so not the project tier D17 reads."""
        (tmp_path / ".venastine").write_text("not a directory")
        assert sandbox._venastine_hidden_mount(str(tmp_path)) == []
