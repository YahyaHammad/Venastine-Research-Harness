"""
tests/test_posture.py -- ROADMAP_v2 §40.

The posture is the process's security settings, read once and frozen. This
file is mostly about what CANNOT change it, which makes most of it negative
space: the assertions are that a thing did NOT happen, and a negative
assertion is only worth anything if the positive one is pinned beside it.
So every "X cannot move the posture" here sits next to a case proving the
posture moves at all.

The guarantee being pinned, stated the way SECURITY.md states it: the
posture cannot be changed by a tool call, a settings file, an environment
variable, model output, or a TUI command. It CAN be changed by arbitrary
in-process Python, which can also rebind `current` itself -- so these tests
draw the line where the line actually is, and do not pretend to more.
"""

import ast
import dataclasses
import os
import re

import pytest

import config
from security import posture
from security.posture import Posture


@pytest.fixture(autouse=True)
def _restore_posture():
    """Every test here mutates the singleton; none may leak."""
    before, before_read = posture._posture, posture._read
    yield
    posture._posture, posture._read = before, before_read


ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


@pytest.fixture
def workspace_elsewhere(monkeypatch, tmp_path):
    """A workspace that is not the harness, as every running harness has.

    "Outside the workspace" used to be true of the harness's own files in
    this process by default: the workspace was `./workspace`. Since
    ROADMAP_v3 §123 it is the launch folder, which under pytest is the
    harness tree -- a workspace the launch refuses (asserted here, so the
    premise is checked rather than assumed). So the tests that use this
    name a project of their own, which is what a real launch would have.
    """
    from security import protected_paths
    from tools.builtin import file_ops

    assert protected_paths.check_workspace(ROOT) is not None
    project = tmp_path / "project"
    project.mkdir()
    monkeypatch.setattr(file_ops, "WORKSPACE_ROOT",
                        os.path.realpath(str(project)))
    return project

# Every directory whose code runs in a live session. `tests/` is excluded
# on purpose -- the test seams are FOR tests -- and so is `scripts/`, which
# is node.
PRODUCTION_DIRS = ("core", "safety", "security", "tools", "tui", "mcp_client",
                   "project_init", "prompts")
PRODUCTION_FILES = ("main.py", "config.py", "logging_setup.py", "database.py",
                    "storage.py", "credentials.py")


#: The repository root, for the two tests that read a source file.
_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _production_sources():
    """(relative path, source text) for everything that runs in a session."""
    for name in PRODUCTION_FILES:
        path = os.path.join(ROOT, name)
        if os.path.isfile(path):
            yield name, open(path, encoding="utf-8").read()
    for directory in PRODUCTION_DIRS:
        base = os.path.join(ROOT, directory)
        for dirpath, _dirs, files in os.walk(base):
            if "__pycache__" in dirpath or ".ipynb_checkpoints" in dirpath:
                continue
            for name in sorted(files):
                if not name.endswith(".py"):
                    continue
                path = os.path.join(dirpath, name)
                yield (os.path.relpath(path, ROOT).replace(os.sep, "/"),
                       open(path, encoding="utf-8").read())


def _import_time_nodes(node):
    """Every node that EXECUTES when the module is imported.

    `ast.walk` is wrong here, and wrong in the direction that matters: it
    descends into function bodies, which run at CALL time, so it reports a
    perfectly correct `posture.current()` inside a handler as an
    import-time read. The first draft of this test did exactly that and
    named seven false offenders. Class bodies DO run at import, so those
    are followed.
    """
    for child in ast.iter_child_nodes(node):
        if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef,
                              ast.Lambda)):
            continue
        yield child
        yield from _import_time_nodes(child)


# ===========================================================================
# ---- The posture is frozen ------------------------------------------------
# ===========================================================================


class TestThePostureIsFrozen:

    def test_the_object_refuses_assignment(self):
        """`config.SHELL_APPROVAL_MODE = "never"` was a legal statement
        anywhere in the process and the gate followed it. The equivalent
        against the posture must raise."""
        active = posture.current()
        with pytest.raises(dataclasses.FrozenInstanceError):
            active.shell_approval_mode = "never"
        with pytest.raises(dataclasses.FrozenInstanceError):
            active.allow_insecure_fallback = True
        with pytest.raises(dataclasses.FrozenInstanceError):
            active.host_inherit_environment = True

    def test_mutating_config_after_binding_does_not_move_it(self, monkeypatch):
        """UN1, and the pin that would have failed before §40 for every
        one of these fields.

        The shape is `AGENT_WORKSPACE`'s from batch 37: the value is a
        PERMISSION BOUNDARY, so "resolve it at call time so tests can
        redirect it" is the fix that must not be made."""
        before = posture.current()
        monkeypatch.setattr(config, "SHELL_APPROVAL_MODE", "never")
        monkeypatch.setattr(config, "ALLOW_INSECURE_SANDBOX_FALLBACK", True)
        monkeypatch.setattr(config, "AUTO_APPROVE_HOST_COMMANDS", True)
        monkeypatch.setattr(config, "HOST_INHERIT_ENVIRONMENT", True)
        monkeypatch.setattr(config, "HOST_NO_LIMITS", True)
        monkeypatch.setattr(config, "REDACT_TOOL_OUTPUTS", False)
        assert posture.current() == before

    def test_and_neither_does_the_environment(self, monkeypatch):
        """VENASTINE_REDACT_OFF was the one security setting with an
        environment input, and it was read at CALL time -- so
        `os.environ[...] = "1"` was a live in-process switch for
        redaction. Batch 37 pinned the same asymmetry for AGENT_WORKSPACE
        from the config side; this is the other side of it."""
        before = posture.current()
        monkeypatch.setenv("VENASTINE_REDACT_OFF", "1")
        assert posture.current() == before
        assert posture.current().redact_off_env is False

    def test_but_it_is_readable_and_real(self):
        """The positive case. Without it every assertion above could pass
        on a posture that was empty or constant."""
        active = posture.current()
        assert isinstance(active, Posture)
        assert active.shell_approval_mode == config.SHELL_APPROVAL_MODE

    def test_and_a_rebind_from_config_does_move_it(self, monkeypatch):
        """Proves the config read works at all, so
        `test_mutating_config_after_binding_does_not_move_it` is measuring
        the BINDING and not a broken reader."""
        monkeypatch.setattr(config, "SHELL_APPROVAL_MODE", "never")
        rebound = posture._from_config()
        assert rebound.shell_approval_mode == "never"


# ===========================================================================
# ---- Ordering is self-enforcing -------------------------------------------
# ===========================================================================


class TestApplyCliOrdering:
    """UN2. `main.py` folds the command line in above the first reader.
    The guard makes a wrong order a loud startup failure instead of a run
    that acted on the config-only value."""

    def test_a_change_after_a_read_raises(self):
        posture.current()                     # something read it
        with pytest.raises(RuntimeError, match="already been read"):
            posture.apply_cli(shell_approval_mode="never")

    def test_a_no_op_after_a_read_does_not(self):
        """The guard fires on a CHANGE, not on a read. Raising on the read
        alone would make `main()` un-callable twice in one interpreter,
        which the suite does constantly -- and a guard the tests have to
        work around stops being read as a guard."""
        before = posture.current()
        assert posture.apply_cli() == before
        assert posture.apply_cli(
            shell_approval_mode=before.shell_approval_mode) == before

    def test_a_change_before_any_read_is_fine(self):
        posture._read = False
        assert posture.apply_cli(shell_approval_mode="never"
                                 ).shell_approval_mode == "never"

    def test_none_means_the_flag_was_not_passed(self):
        """argparse hands absent flags None. If None overrode, a missing
        --unsafe would silently turn OFF something config.py turned on."""
        posture._read = False
        posture.apply_cli(shell_approval_mode="never")
        posture._read = False
        assert posture.apply_cli(
            shell_approval_mode=None).shell_approval_mode == "never"

    def test_an_unknown_field_raises_rather_than_being_ignored(self):
        posture._read = False
        with pytest.raises(TypeError, match="unknown posture field"):
            posture.apply_cli(no_approval=True)

    def test_no_module_reads_the_posture_at_import(self):
        """The rule the ordering guard depends on, checked at the source.

        `apply_cli` runs inside `main()`, which is after every import has
        happened. So a module-level `posture.current()` anywhere would
        mark the posture bound before the command line existed, and every
        launch that passed a posture flag would die in the guard.
        `tools/builtin/shell.py` did exactly this in the first draft of
        §40 -- it validates the approval mode at import -- and reads
        `config` directly for that reason.
        """
        offenders = []
        for rel, src in _production_sources():
            if "posture" not in src:
                continue
            tree = ast.parse(src, filename=rel)
            for sub in _import_time_nodes(tree):
                if not isinstance(sub, ast.Call):
                    continue
                func = sub.func
                if (isinstance(func, ast.Attribute)
                        and func.attr == "current"
                        and isinstance(func.value, ast.Name)
                        and func.value.id == "posture"):
                    offenders.append(f"{rel}:{sub.lineno}")
        assert offenders == [], (
            "these read the posture at IMPORT time, which binds it before "
            "main() can fold in the command line: " + ", ".join(offenders))


# ===========================================================================
# ---- Nothing a session can reach may change it ----------------------------
# ===========================================================================


class TestTheOrderingGuardIsLiveOnAPresetLaunch:
    """S02-09 (batch 142), and what ROADMAP_v3 §141 changed about it.

    `apply_cli()` raises when folding in the command line would CHANGE the
    posture after a read. From batch 142 until batch 327 `main.py` called it
    with no arguments, so the guard could not fire, and three documents had
    described it as a live protection. `--preset` (CP9) is the first flag
    that feeds it: the one production call now passes the preset's fields,
    so on a preset launch that changes anything a premature reader raises.
    Without the flag the call passes nothing and the guard is still
    dormant, which these tests also hold, because a reviewer reading only
    one half would be wrong about the other.
    """

    def test_the_one_production_call_folds_in_the_preset(self):
        """THE GATE, turned round. Batch 142's said the day a posture flag
        exists this goes red; it did, and the three places it named --
        `security/posture.py`'s module docstring, the comment above the
        call in `main.py`, and AGENTS.md's UN2 bullet -- moved with it. A
        call that stopped passing the preset's fields would silently put the
        guard back to sleep, so the shape is pinned."""
        tree = ast.parse(
            open(os.path.join(_ROOT, "main.py"),
                    encoding="utf-8").read())
        calls = []
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            func = node.func
            if (isinstance(func, ast.Attribute)
                    and func.attr == "apply_cli"):
                calls.append(node)
        assert len(calls) == 1, (
            "main.py should call `apply_cli` exactly once -- UN2's ordering "
            "has one place to be kept, and a second call is a second place")
        (call,) = calls
        assert not call.args
        assert [(kw.arg, getattr(kw.value, "id", None))
                for kw in call.keywords] == [(None, "preset_fields")], (
            "main.py's apply_cli call no longer folds in `**preset_fields`, "
            "so --preset would write config.yaml and run this launch on the "
            "values from before it")

    def test_without_the_flag_the_call_shape_does_not_raise_after_a_read(
            self):
        """The dormant half, kept as a measurement: exactly what `main.py`
        does with no --preset, in the order a late reader would make it
        happen."""
        posture.current()
        assert posture.apply_cli(**{}) == posture.current()

    def test_a_preset_that_moves_the_posture_after_a_read_raises(self):
        """The live half. What `--preset hardened` folds in on a shipped
        install, after something has already read the posture."""
        import config_schema

        posture.current()
        hardened = config_schema.PRESETS["hardened"]
        with pytest.raises(RuntimeError, match="already been read"):
            posture.apply_cli(
                shell_approval_mode=hardened["shell_approval_mode"])

    def test_the_flag_the_docs_once_wrote_about_does_not_exist(self):
        """`--unsafe` was named in `posture.py` and in this file as though
        it existed; it never did. The flag that exists is `--preset`, and
        none of its presets is a weakening the badge does not report."""
        argv_text = open(
            os.path.join(_ROOT, "main.py"), encoding="utf-8").read()
        assert "--unsafe" not in argv_text

class TestNothingReachableChangesIt:
    """The security claim, taken one surface at a time. Each of these is a
    route a rogue agent or a hostile repository actually has."""

    def test_settings_json_has_no_posture_key(self):
        """G7's argument, generalised. A project's settings.json beats the
        user's and arrives with a directory you cloned, so a key here
        would let a repository set its own approval posture."""
        from core.config_loader import _KNOWN_SETTINGS, _KNOWN_TUI
        posture_fields = {f.name for f in dataclasses.fields(Posture)}
        forbidden = posture_fields | {
            "shell_approval_mode", "host_fallback", "host_commands",
            "wsl_commands", "ssh_commands", "tools",
            "host_inherit_environment", "host_no_limits",
            "redact_tool_outputs",
            "unsafe_no_approval", "unsafe_no_sandbox",
        }
        assert not (set(_KNOWN_SETTINGS) & forbidden)
        assert not (set(_KNOWN_TUI) & forbidden)

    def test_shell_approval_mode_is_still_rejected_by_name(self, tmp_path):
        """The existing G7 rejection, re-asserted here because §40 is the
        batch that would tempt someone to 'unify' these into one loader
        key."""
        from core.config_loader import _validate_settings
        with pytest.raises(ValueError, match="deliberately not supported"):
            _validate_settings({"shell_approval_mode": "never"}, "test")

    @pytest.mark.parametrize("name", [
        "host_inherit_environment", "host_no_limits",
        "allow_unisolated_host_commands"])
    def test_unisolated_fallback_is_rejected_in_settings_json(self, name):
        from core.config_loader import _validate_settings
        with pytest.raises(ValueError, match="unknown key"):
            _validate_settings({name: True}, "test")

    def test_unisolated_fallback_rejects_non_bool_in_schema(self):
        import config_schema

        base = config_schema.read_document()
        for bad in ("true", "false", 1, 0, None):
            candidate = dict(base, host_inherit_environment=bad, host_no_limits=bad)
            with pytest.raises(ValueError, match="host_no_limits"):
                config_schema.validate(candidate, source="test.yaml")

    def test_no_slash_command_touches_the_posture(self):
        """A slash command is the one surface reachable AFTER untrusted
        content is already in the context window. There is deliberately no
        command that moves the posture in a RUNNING session; adding one
        turns this red on purpose.

        Batch 84 narrowed what this claims, and the narrowing is worth
        stating rather than leaving to be inferred from the name list.
        `/config` can now WRITE a posture key into config.yaml -- behind a
        confirmation that says what the key permits, and taking effect only
        at the relaunch that follows, so nothing moves under a session that
        has already read it. What stays forbidden is a command that flips
        the posture where it stands, which is what every name below would
        be. `test_the_config_command_gates_every_posture_key` is the other
        half: it holds the gate itself."""
        from tui.app import register_builtin_commands
        from tui.commands import registry as command_registry
        register_builtin_commands()
        names = set(command_registry.names())
        # Batch 57. ALIASES too: they reach `dispatch` exactly as names do
        # and are deliberately absent from names(), so a guard reading
        # names() alone would wave `/unsafe` through as an alias of
        # something harmless-looking.
        names |= set(command_registry._aliases)
        # Positive half first: without it, an empty registry would satisfy
        # the negative assertion below and this would test nothing.
        assert "help" in names and "theme" in names
        assert "exit" in names, (
            "no alias reached this set, so the alias half of the guard is "
            "asserting against nothing")
        assert not (names & {"unsafe", "posture", "approval", "sandbox",
                             "yolo", "insecure"})

    def test_the_config_command_gates_every_posture_key(self):
        """Batch 84's compensating control, held where the posture is.

        Letting `/config` write these is defensible only because the person
        is told what they are turning on. A posture field with no sentence
        is a posture field whose modal says nothing, so this asserts the
        two things that make the gate real: every authority key resolves
        through the gate, and every one of them has an effect sentence.

        Over all of them rather than over `Posture`'s own fields, because the
        two do not share a spelling: the dataclass says
        `allow_insecure_fallback` where `config.yaml` says
        `host_fallback`, and `redact_off_env` is a fact
        about the environment with no key at all. Which config keys make up
        the posture is `test_the_authority_keys_name_every_unreachable_
        value` a few lines down; this is the half that says each of them
        arrives at a modal with something to read.
        """
        import config_edit
        import config_schema

        keys = config_schema.HARNESS_AUTHORITY_KEYS
        # 21 since batch 248: ROADMAP_v3 §56's ten `shell_classifier_*`
        # keys (JV8), which the posture holds as one ClassifierSettings.
        # 22 since batch 297: `allow_git_writes` (ROADMAP_v3 §123, WD5).
        # 26 since batch 307: the four `sandbox_*` container flags
        # (ROADMAP_v3 §132, CH5), which the posture holds as one
        # ContainerHardening.
        # 30 since batch 322: `sandbox_drop_mknod_setfcap` and the three
        # disk bounds (ROADMAP_v3 §140, CD6), held as ContainerHardening
        # and DiskBounds.
        # 31 since batch 327: `preset` (ROADMAP_v3 §141, CP3), whose one
        # write sets every posture key it covers.
        # 33 since batch 330: `file_link_escape` and `file_outside_warning`
        # (ROADMAP_v3 §142, LE2, LE4). 34 since batch 331:
        # `file_hook_write` (ROADMAP_v3 §143, HK2). 35:
        # `allow_unisolated_host_commands`. 38 with `sandbox_pass_proxy`.
        # 41 with ROADMAP_v4 §166's `plugins_enabled`, `plugin_marketplace`
        # and `plugin_tool_isolation` (PN10, PN11, PN25).
        # 41 still since ROADMAP_v4 §177: three words for five switches and the
        # tool tables in one (CV4, CV5), one switch split (CV6), and the two
        # command lists, which /config could not write before (CV21).
        # 42 with ROADMAP_v4 §180's `fallback_model` (FB2).
        assert len(keys) == 42
        for key in keys:
            assert config_edit.authority_key(key) == key, (
                f"{key} does not resolve through the gate, so /config "
                f"would write it with no confirmation at all")
            assert config_edit.AUTHORITY_EFFECT.get(key, "").strip(), (
                f"{key}'s confirmation would say nothing about what it "
                f"permits, which is the only reason it may be written")
        # And a LEAF of a gated table resolves to the table, so every
        # tool's word is covered by the one sentence above it.
        assert config_edit.authority_key("tools.shell") == "tools"
        assert config_edit.authority_key("max_output_tokens") is None

    def test_writing_config_py_still_needs_a_human(self, workspace_elsewhere):
        """config.py is where a human writes the posture, so the route a
        rogue agent would take is to write it. It is outside the
        workspace, and `_file_approval_check` hard-returns True there."""
        from tools.builtin.file_ops import _file_approval_check
        target = os.path.join(ROOT, "config.py")
        assert _file_approval_check("write", {"path": target}) is True
        assert _file_approval_check("edit", {"path": target}) is True

    def test_writing_config_yaml_still_needs_a_human(self, workspace_elsewhere):
        """The sibling of the test above, and the reason it exists.

        The posture VALUES live in config.yaml now; config.py reads them.
        So the route a rogue agent would take is to write the YAML, and the
        guarantee has to be the same one -- which it is, for the same
        reason: the file is outside the workspace, so
        `_file_approval_check` hard-returns True, and `write`/`edit` are
        globally denied on top of that.

        This test is the whole answer to "is moving the posture into a data
        file a weakening?". If it ever goes red, it is."""
        from tools.builtin.file_ops import _file_approval_check
        target = os.path.join(ROOT, "config.yaml")
        assert os.path.isfile(target), (
            "config.yaml is gone, so the values this file is about have "
            "moved again and this guard is pointed at nothing")
        assert _file_approval_check("write", {"path": target}) is True
        assert _file_approval_check("edit", {"path": target}) is True

    def test_config_yaml_resolves_to_exactly_one_place(self):
        """No tier, no override variable -- which is what keeps the by-name
        settings.json rejections honest.

        Those rejections (R12, E2, G7, SQ7) all argue from the same fact: a
        project's settings.json beats the user's and arrives with a
        directory you cloned. A config file with one location inside the
        harness carries none of that. An `AGENT_CONFIG_FILE` would hand it
        straight back, and it would read as the obvious sibling of
        AGENT_ENV_FILE and APP_DB_PATH -- so the absence is pinned here
        rather than left as a thing everyone remembers."""
        import config_schema

        assert config_schema.CONFIG_PATH == os.path.join(
            ROOT, "config.yaml")
        # The path must not move with the environment. Every variable the
        # config layer knows about is set to a decoy at once; the resolved
        # path may not change.
        source = open(os.path.join(ROOT, "config_schema.py"),
                      encoding="utf-8").read()
        tree = ast.parse(source)
        reads = set()

        def _is_environ(node):
            return (
                isinstance(node, ast.Attribute)
                and node.attr == "environ"
                and isinstance(node.value, ast.Name)
                and node.value.id == "os"
            )

        for node in ast.walk(tree):
            if isinstance(node, ast.Call):
                func = node.func
                name = getattr(func, "attr", None)
                if name in ("get", "getenv") and node.args:
                    first = node.args[0]
                    if isinstance(first, ast.Constant) and isinstance(
                            first.value, str):
                        reads.add(first.value)
                continue
            if isinstance(node, ast.Compare):
                if not any(isinstance(op, (ast.In, ast.NotIn))
                           for op in node.ops):
                    continue
                parts = [node.left] + list(node.comparators)
                if not any(_is_environ(part) for part in parts):
                    continue
                for part in parts:
                    if isinstance(part, ast.Constant) and isinstance(
                            part.value, str):
                        reads.add(part.value)
                continue
            if isinstance(node, ast.Subscript):
                if not _is_environ(node.value):
                    continue
                sl = node.slice
                if isinstance(sl, ast.Constant) and isinstance(sl.value, str):
                    reads.add(sl.value)
        unexpected = reads - set(config_schema.HARNESS_ENV_VARS)
        assert not unexpected, (
            "config_schema reads environment variables that are not in "
            f"HARNESS_ENV_VARS: {sorted(unexpected)}. If one of them "
            "redirects CONFIG_PATH, the posture just became settable by "
            "the environment.")

    def test_the_authority_keys_name_every_unreachable_value(self):
        """`HARNESS_AUTHORITY_KEYS` is the list a future config editor will
        refuse to write, so it has to cover both families it claims to:
        every field of the frozen posture, and every key settings.json
        rejects by name.

        The positive half is below it -- without one, an over-broad set
        would satisfy this and mean nothing."""
        import config_schema

        keys = config_schema.HARNESS_AUTHORITY_KEYS
        posture_fields = {"shell_approval_mode",
                          "host_commands", "wsl_commands", "ssh_commands",
                          "host_fallback",
                          "host_inherit_environment", "host_no_limits",
                          "redact_tool_outputs"}
        by_name = {"ensemble_models", "critic_model", "embedder_model",
                   "fallback_model"}
        assert posture_fields <= keys
        assert by_name <= keys
        assert {"tools", "read_only_commands",
                "network_allowed_commands"} <= keys
        # Every name in the set is a real config.yaml key, so the list
        # cannot protect something that does not exist.
        fields = set(config_schema.HarnessConfig.model_fields)
        assert keys <= fields, sorted(keys - fields)
        # And it is not simply everything: ensemble_mode is a MODE, is
        # persistable in settings.json today, and the worst it can do is
        # spend more of a provider the user already chose.
        assert "ensemble_mode" not in keys
        assert "max_output_tokens" not in keys

    def test_no_authority_key_has_an_environment_override(self):
        """The two sets are disjoint, and that is the whole meaning of the
        word: an authority key is one NO UNATTENDED SURFACE reaches, and an
        environment variable is an unattended surface.

        WRITTEN DOWN IN BATCH 111 BECAUSE A DECISION RESTED ON IT.
        `workspace_is_project` (TECHNICAL_DEBT 28) decides the project
        path, which moves workspace trust, the `.venastine/` tier, /init's
        destination and project-scoped memories -- authority-shaped at a
        glance, and deliberately NOT in the set. The reason is here: the
        identical effect is already reachable through `AGENT_WORKSPACE`, an
        ordinary override, so gating the file key would have put the
        confirmation on the louder of two routes and left the quieter one
        open. An authority key that gained a variable would be the same
        mistake in reverse, and this fails when either happens.
        """
        import config_schema

        overridden = {name.lower() for name in config_schema.ENV_OVERRIDES}
        collision = overridden & set(config_schema.HARNESS_AUTHORITY_KEYS)
        assert not collision, (
            f"these keys are gated behind a confirmation AND settable by an "
            f"environment variable, which means they are not gated: "
            f"{sorted(collision)}")
        assert "workspace_is_project" not in config_schema.HARNESS_AUTHORITY_KEYS

    def test_config_yaml_marks_every_authority_key_and_no_others(self):
        """The comment a human reads and the set the code reads are two
        copies of one list, so they are held against each other.

        `config.yaml` marks these keys `AUTHORITY --` in the comment above
        them, and that marker is the only warning anyone editing the file
        by hand actually sees. `HARNESS_AUTHORITY_KEYS` is what a config
        editor would refuse to write. Drift between them is silent in both
        directions: an unmarked key reads as ordinary to a person, and an
        unlisted one reads as ordinary to code."""
        import config_schema

        text = open(config_schema.CONFIG_PATH, encoding="utf-8").read()
        lines = text.split("\n")
        marked = set()
        for index, line in enumerate(lines):
            if not line.startswith("# AUTHORITY --"):
                continue
            # The key is the first top-level mapping key under the block.
            for candidate in lines[index:]:
                match = re.match(r"^([a-z_]+):", candidate)
                if match:
                    marked.add(match.group(1))
                    break

        assert marked, (
            "no `AUTHORITY --` markers found in config.yaml, so this check "
            "is asserting against nothing -- if the wording moved, point it "
            "at the new one rather than deleting it")
        assert marked == set(config_schema.HARNESS_AUTHORITY_KEYS), (
            f"marked in config.yaml but not in HARNESS_AUTHORITY_KEYS: "
            f"{sorted(marked - config_schema.HARNESS_AUTHORITY_KEYS)}; "
            f"in the set but unmarked in the file: "
            f"{sorted(config_schema.HARNESS_AUTHORITY_KEYS - marked)}")

    def test_the_publish_guard_is_wired_into_the_prepublish_check(self):
        """UN5. `scripts/prepublish-check.mjs` refuses to publish an
        unsafe-mode build, and it lives on `main` so it travels into the
        branch by merge rather than being something the branch has to
        remember -- and so it also catches the reverse accident, unsafe
        code merged INTO main and published from there.

        Checked by reading the source because there is no JS test harness
        here, which is the same reason `test_docs_consistency.py` reads
        sources. A guard that is defined and never called is the failure
        this catches: the mutation that comments out the call cannot be
        caught by pytest any other way.
        """
        path = os.path.join(ROOT, "scripts", "prepublish-check.mjs")
        src = open(path, encoding="utf-8").read()
        assert "function unsafeBranchProblems()" in src, \
            "the unsafe-mode publish guard is gone"
        # LIVE lines only. A substring check passes on
        # `// problems.push(...unsafeBranchProblems());`, which is exactly
        # how the mutation disables it -- the first version of this
        # assertion survived that mutation, which is the whole reason the
        # comment stripping is here.
        live = [line for line in src.splitlines()
                if not line.lstrip().startswith(("//", "*", "/*"))]
        assert any("problems.push(...unsafeBranchProblems());" in line
                   for line in live), \
            "the guard is defined but never called, so it refuses nothing"
        # Every detector, because any one alone is a rename from silence.
        assert "UNSAFE_BRANCH" in src
        assert "UNSAFE_NO_" in src
        # The posture values live in config.yaml now, so an unsafe-mode
        # build declares them there. The config.py detector above cannot
        # see that file and stayed green through the whole migration.
        assert "unsafe_no_" in src, \
            "the guard does not look at config.yaml, where the posture is"
        assert "config.yaml" in src

    def test_the_test_seams_are_not_called_by_production_code(self):
        """`override_for_tests` is a mutation seam inside a module whose
        subject is not having one. It is defensible only while nothing
        shipping calls it."""
        offenders = []
        for rel, src in _production_sources():
            for seam in ("override_for_tests",):
                if seam in src and not rel.endswith("security/posture.py"):
                    offenders.append(f"{rel} ({seam})")
        assert offenders == [], (
            "production code calls a posture test seam: "
            + ", ".join(offenders))


# ===========================================================================
# ---- unsafe_reasons is the one description --------------------------------
# ===========================================================================


def _shipped(**overrides) -> Posture:
    """The shipped posture, with named weakenings applied.

    Every test below used to build a `Posture` from five positional
    booleans, so adding `allow_wsl_backend` broke fourteen of them at once
    and none of the breaks was about what the test asserted. One
    constructor, and a new field costs this function and nothing else.
    """
    return Posture(**{"shell_approval_mode": "tiered",
                      "allow_insecure_fallback": False,
                      "auto_approve_host_commands": False,
                      "allow_wsl_backend": False,
                      "allow_ssh_backend": False,
                      "allow_git_writes": False,
                      "redact_tool_outputs": True,
                      "redact_off_env": False,
                      **overrides})


class TestUnsafeReasons:
    """UN3. The banner, the launch WARNING and the TUI badge all read this
    one method, so they cannot describe the same state differently."""

    def test_the_shipped_posture_says_nothing(self):
        assert _shipped().unsafe_reasons() == []

    @pytest.mark.parametrize("field,value", [
        ("shell_approval_mode", "never"),
        ("shell_approval_mode", "contained"),
        ("allow_insecure_fallback", True),
        ("redact_tool_outputs", False),
        ("redact_off_env", True),
        ("allow_wsl_backend", True),
        ("allow_ssh_backend", True),
        ("sandbox_pass_proxy", True),
    ])
    def test_each_weakening_is_reported(self, field, value):
        weakened = dataclasses.replace(_shipped(), **{field: value})
        assert weakened.unsafe_reasons(), f"{field}={value!r} reported nothing"

    def test_the_fallback_pair_reads_as_worse_than_either(self):
        """SECURITY.md singles this pair out: together they are unprompted
        arbitrary code on the host. The wording has to say so, because a
        user who reads only the badge should still learn the right thing."""
        one = _shipped(allow_host_backend=True, allow_insecure_fallback=True).unsafe_reasons()
        both = _shipped(allow_host_backend=True, allow_insecure_fallback=True,
                        auto_approve_host_commands=True).unsafe_reasons()
        assert len(one) == len(both) == 1
        assert "With no runtime" in one[0][1]
        assert "without asking" in both[0][1]

    def test_every_label_fits_the_sidebar(self):
        """UN3's pair exists so the badge does not wrap mid-identifier in a
        twenty-column sidebar. `ALLOW_INSECURE_SANDBOX_FALLBACK` is 31
        characters, which is what forced the split -- so the width is part
        of the contract, not a coincidence to be rediscovered."""
        weakened = _shipped(shell_approval_mode="never",
                            allow_host_backend=True, allow_insecure_fallback=True,
                            auto_approve_host_commands=True,
                            host_inherit_environment=True, host_no_limits=True,
                            allow_wsl_backend=True,
                            redact_tool_outputs=False, redact_off_env=True)
        for label, detail in weakened.unsafe_reasons():
            assert len(label) + 2 <= 20, (label, len(label))
            assert len(detail) > len(label), \
                "the detail must say more than the label"

    def test_auto_approve_alone_says_nothing(self):
        """AUTO_APPROVE_HOST_COMMANDS without the fallback enabled
        cannot do anything -- `containment_for` never returns UNCONTAINED
        for a non-inert tier unless the fallback is on. Reporting it would
        be a warning a user cannot act on."""
        assert _shipped(auto_approve_host_commands=True).unsafe_reasons() == []

    def test_unisolated_fallback_alone_says_nothing(self):
        """Neither host_inherit_environment nor host_no_limits has no effect without
        host commands, so alone it reports nothing."""
        alone = _shipped(host_inherit_environment=True, host_no_limits=True)
        assert not (alone.host_environment_active
                    or alone.host_no_limits_active)
        assert alone.unsafe_reasons() == []

    def test_unisolated_fallback_with_insecure_fallback_is_reported(self):
        both = _shipped(allow_host_backend=True, allow_insecure_fallback=True,
                        host_inherit_environment=True, host_no_limits=True)
        assert both.host_environment_active and both.host_no_limits_active
        reasons = both.unsafe_reasons()
        assert [label for label, _ in reasons] == [
            "host backend", "host: your env", "host: no limits"]
        assert "host_inherit_environment" in reasons[1][1]
        assert "credentials" in reasons[1][1]
        assert "host_no_limits" in reasons[2][1]

    @pytest.mark.parametrize("field,label", [
        ("host_inherit_environment", "host: your env"),
        ("host_no_limits", "host: no limits")])
    def test_each_half_is_reported_on_its_own(self, field, label):
        """ROADMAP_v4 §177 (CV6). One switch was both, and is two."""
        half = _shipped(allow_host_backend=True, **{field: True})
        assert [name for name, _ in half.unsafe_reasons()] == [
            "host backend", label]

    def test_unisolated_fallback_with_auto_approve_reports_both(self):
        all_three = _shipped(allow_host_backend=True, allow_insecure_fallback=True,
                             auto_approve_host_commands=True,
                             host_inherit_environment=True, host_no_limits=True)
        labels = [label for label, _ in all_three.unsafe_reasons()]
        assert labels == ["host shell, no ask", "host: your env",
                          "host: no limits"]

    def test_contained_is_reported_and_says_what_still_asks(self):
        """§48 (CE4). `contained` runs code in the container unasked, so it
        is a weakening of the shipped posture -- but not of the network or
        the host, and a badge that let a reader believe otherwise would be
        the wrong-surface failure UN3 exists for."""
        reasons = _shipped(shell_approval_mode="contained").unsafe_reasons()
        assert [label for label, _ in reasons] == ["shell: contained"]
        label, detail = reasons[0]
        assert len(label) + 2 <= 20, (label, len(label))
        assert "without asking" in detail
        assert "code the agent wrote" in detail
        assert "network commands in the container still ask" in detail

    @pytest.mark.parametrize("mode", ["always", "tiered", "contained", "classified", "never"])
    def test_the_badge_discloses_the_host_override_in_every_mode(self, mode):
        reasons = _shipped(shell_approval_mode=mode, allow_host_backend=True,
                           auto_approve_host_commands=True).unsafe_reasons()
        assert any(label == "host shell, no ask" and "even under always" in detail
                   for label, detail in reasons)

    def test_the_wsl_backend_is_on_the_badge(self):
        """SS41. Reported when it is ENABLED rather than when it is used:
        a user who reads the badge after a WSL command has already run has
        read it too late. Its own pair, not folded into the fallback's --
        the fallback is the host when there is no container, and this is a
        Linux userland the agent can ask for while one is running."""
        reasons = _shipped(allow_wsl_backend=True).unsafe_reasons()
        assert [label for label, _ in reasons] == ["wsl backend"]
        label, detail = reasons[0]
        assert len(label) + 2 <= 20, (label, len(label))
        assert "without isolation" in detail
        assert "read-only command inside the workspace" in detail

    def test_the_wsl_pair_is_independent_of_the_fallback(self):
        """Both on reports BOTH, because they are different weakenings and
        a user who turned one on has not been told about the other."""
        labels = [label for label, _ in
                  _shipped(allow_wsl_backend=True,
                           allow_host_backend=True, allow_insecure_fallback=True).unsafe_reasons()]
        assert labels == ["host backend", "wsl backend"]


# ===========================================================================
# ---- The consumers actually read it ---------------------------------------
# ===========================================================================


class TestTheConsumersRead:
    """Without these, everything above could pass while the gate still read
    `config` -- the vacuity class this record keeps finding."""

    def test_the_shell_gate_reads_the_posture(self):
        from tools.builtin.shell import _shell_approval_check
        with posture.override_for_tests(shell_approval_mode="never"):
            assert _shell_approval_check("shell", {"command": "rm -rf /"}) is False
        with posture.override_for_tests(shell_approval_mode="always"):
            assert _shell_approval_check("shell", {"command": "ls"}) is True

    def test_containment_reads_the_posture(self):
        from security.capability import UNAVAILABLE, UNCONTAINED
        from security.sandbox import classify_command, containment_for
        profile = classify_command("python x.py", os.getcwd())
        with posture.override_for_tests(allow_insecure_fallback=False):
            assert containment_for(profile, False) == UNAVAILABLE
        with posture.override_for_tests(allow_host_backend=True, allow_insecure_fallback=True):
            assert containment_for(profile, False) == UNCONTAINED

    def test_redaction_reads_the_posture(self):
        from safety.policy_enforcement import redaction_enabled
        with posture.override_for_tests(redact_tool_outputs=True,
                                        redact_off_env=False):
            assert redaction_enabled() is True
        with posture.override_for_tests(redact_tool_outputs=False,
                                        redact_off_env=False):
            assert redaction_enabled() is False
        with posture.override_for_tests(redact_tool_outputs=True,
                                        redact_off_env=True):
            assert redaction_enabled() is False

    def test_the_environment_can_only_turn_redaction_off(self):
        """Unchanged contract, now expressed as two posture fields: the
        constant is the permanent answer, the environment weakens it for
        one run and can never re-enable past it."""
        with posture.override_for_tests(redact_tool_outputs=False,
                                        redact_off_env=False):
            from safety.policy_enforcement import redaction_enabled
            assert redaction_enabled() is False


class TestWhatKeepsAToolCallOutOfConfigYaml:
    """Batch 87. `config_edit.py` and CONFIG_ARCHITECTURE.md both claimed
    "the file tools refuse the harness install tree" as half the argument
    for letting `/config` write the nine AUTHORITY keys. They do not, and
    the claim stood for three batches.

    These pin what actually holds, so the corrected wording cannot rot the
    next time the path rules move.
    """

    def test_the_file_tools_deny_only_the_venastine_segment(self):
        """The measurement that found it. Both directions, because the
        useful fact is the BOUNDARY, not that something is denied."""
        import config_schema
        from tools.builtin.file_ops import _protected_path_error

        assert _protected_path_error(config_schema.CONFIG_PATH) is None
        assert _protected_path_error(
            os.path.join(config_schema.HARNESS_ROOT, "config.py")) is None
        assert _protected_path_error(
            os.path.join(os.getcwd(), ".venastine", "settings.json"))

    def test_the_write_tools_ship_denied_and_cannot_be_widened(self):
        """The first control that does hold. D14: `tools` is the
        global floor, so nothing at runtime can turn these on."""
        import config_schema

        tools = config_schema.current().tools
        for tool in ("write", "edit"):
            assert getattr(tools, tool) == "disabled", (
                f"{tool} ships enabled -- the argument for /config writing "
                f"an AUTHORITY key rests on it not being reachable "
                f"unattended")

    def test_a_workspace_overlapping_the_harness_is_refused(self):
        """The second. It is what makes the install tree always OUTSIDE the
        workspace, so a write there is approval-gated rather than
        auto-approved by workspace membership."""
        from security.protected_paths import check_workspace, harness_root

        assert check_workspace(harness_root()) is not None
        assert check_workspace(
            os.path.join(harness_root(), "tools")) is not None
