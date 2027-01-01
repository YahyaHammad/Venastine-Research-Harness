"""
ROADMAP_v3 §143 (HK1-HK5): the files in a repository's working tree that git
runs on this machine.

A security review found, and a probe confirmed (batch 331), that `.git` was
the only part of a repository the agent could not write. A project whose
`core.hooksPath` points into the tree -- husky's `.husky/`, a team's
`.githooks/` -- took `write .husky/pre-commit` with no refusal and no
question, and the next `git commit` ran it on the host. Every class below
maps to one decision.

The tests that need git skip where it is not on PATH; CI has it. Links need
the privilege to make one, which a Windows account without developer mode
lacks; those tests skip there.
"""

import dataclasses
import os
import subprocess  # nosec B404 - runs git, by absolute path, in a temp repository

import pytest

import config
import config_schema
from core import presets
from security import git_hooks, posture, sandbox
from tests.conftest import set_posture
from tools.builtin import file_ops, shell, shell_sessions
from tools.builtin.shell import _command_touches_hook, _shell_approval_check

GIT = git_hooks._host_git()
needs_git = pytest.mark.skipif(GIT is None, reason="git is not on PATH")


# ---------------------------------------------------------------------------
# ---- Fixtures -------------------------------------------------------------
# ---------------------------------------------------------------------------

@pytest.fixture(autouse=True)
def _fresh_answers():
    """Each test's repositories are new folders, but an answer held for one
    must never be what another test reads."""
    git_hooks.clear_cache()
    yield
    git_hooks.clear_cache()


@pytest.fixture
def workspace(tmp_path, monkeypatch):
    ws = tmp_path / "ws"
    ws.mkdir()
    monkeypatch.setattr(config, "WORKSPACE_DIR", str(ws))
    monkeypatch.setattr(file_ops, "WORKSPACE_ROOT", os.path.realpath(ws))
    return ws


def _git(*args, cwd):
    subprocess.run(  # nosec B603 - git by absolute path, fixed arguments
        [GIT, "-c", "user.name=t", "-c", "user.email=t@example.invalid", *args],
        cwd=cwd, check=True, capture_output=True)


@pytest.fixture
def repo(workspace):
    """The workspace as a repository with git's default hooks folder."""
    _git("init", "-q", ".", cwd=workspace)
    return workspace


def _hooks_path(repo, value):
    _git("config", "core.hooksPath", value, cwd=repo)


def _real(path):
    return os.path.realpath(str(path))


def _link(link, target):
    try:
        os.symlink(target, link)
    except (OSError, NotImplementedError):
        pytest.skip("symlink privileges unavailable for this user")


def _allow_writes(monkeypatch):
    """`write`, `edit` and `read` on and unasked inside the workspace: the
    permissive preset's answer, and the one the review's chain needed."""
    permissions = config.ToolPermissions()
    for name in ("read", "write", "edit"):
        setattr(permissions, name, True)
    monkeypatch.setattr(config, "ToolPermissions", lambda: permissions)
    approvals = config.ToolApprovals()
    for name in ("read", "write", "edit"):
        setattr(approvals, name, False)
    monkeypatch.setattr(config, "ToolApprovals", lambda: approvals)


HOOK_PATHS = (
    ".husky/pre-commit",
    ".husky/_/h",
    "web/.husky/commit-msg",
    ".pre-commit-config.yaml",
    "lefthook.yml",
    ".lefthook-local.toml",
    ".config/lefthook.json",
    "lefthook-local.jsonc",
)

NOT_HOOK_PATHS = (
    "src/app.py",
    "husky/pre-commit",
    ".huskyrc",
    "pre-commit-config.yaml",
    "lefthook.yml.bak",
    "Makefile",
    "package.json",
    ".envrc",
    ".github/workflows/ci.yml",
)


# ===========================================================================
# ---- HK1: what counts ------------------------------------------------------
# ===========================================================================

class TestWhatCounts:

    @pytest.mark.parametrize("path", HOOK_PATHS)
    def test_husky_pre_commit_and_lefthook_count_by_name(self, path):
        assert git_hooks.hook_name(path) is not None
        assert git_hooks.hook_reason(os.path.join(os.sep, "x", path))

    @pytest.mark.parametrize("path", NOT_HOOK_PATHS)
    def test_lookalikes_and_the_files_a_person_runs_do_not(self, path,
                                                          workspace):
        """HK1's other half: a Makefile, package scripts and `.envrc` run
        when a person runs them, and stay documented risk."""
        assert git_hooks.hook_name(path) is None
        assert git_hooks.hook_reason(_real(workspace / path)) is None

    def test_the_names_are_folded(self):
        assert git_hooks.hook_name(".HUSKY/pre-commit") == ".HUSKY"
        assert git_hooks.hook_name("LeftHook.YML") == "LeftHook.YML"

    @pytest.mark.parametrize("path, expected_tool", [
        (".husky./pre-commit", "husky"),
        (".husky /pre-commit", "husky"),
        (".husky::$DATA/pre-commit", "husky"),
        (".pre-commit-config.yaml.", "pre-commit"),
        (".pre-commit-config.yaml ", "pre-commit"),
        (".pre-commit-config.yaml::$DATA", "pre-commit"),
        ("lefthook.yml.", "lefthook"),
        ("lefthook.yml::$DATA", "lefthook"),
    ])
    def test_trailing_dots_spaces_and_ads_still_count_as_hooks(
            self, path, expected_tool):
        assert git_hooks.hook_name(path) is not None
        reason = git_hooks.hook_reason(os.path.join(os.sep, "x", path))
        assert reason is not None and expected_tool in reason

    def test_every_lefthook_spelling_is_named(self):
        assert len(git_hooks.HOOK_CONFIG_NAMES) == 1 + 4 * 5
        assert {"lefthook.yml", ".lefthook.yaml", "lefthook-local.json",
                ".lefthook-local.toml", "lefthook.jsonc"} <= \
            git_hooks.HOOK_CONFIG_NAMES

    @needs_git
    def test_the_folder_a_hooks_path_names_counts(self, repo):
        _hooks_path(repo, ".githooks")
        target = _real(repo / ".githooks" / "pre-commit")
        assert git_hooks.hooks_dir_for(target) == _real(repo / ".githooks")
        assert "core.hooksPath" in git_hooks.hook_reason(target)
        assert git_hooks.hook_reason(_real(repo / "src" / "x.py")) is None

    @needs_git
    def test_the_default_hooks_folder_is_left_to_the_git_rule(self, repo):
        """`.git/hooks` is already refused by WD3, under its own switch."""
        assert git_hooks.hooks_dir_for(_real(repo / "x")) is None

    @needs_git
    def test_a_hooks_path_set_after_an_answer_is_seen(self, repo):
        target = _real(repo / "hooks" / "pre-push")
        assert git_hooks.hook_reason(target) is None
        _hooks_path(repo, "hooks")
        assert git_hooks.hook_reason(target) is not None

    @needs_git
    def test_a_nested_repository_answers_for_itself(self, repo):
        inner = repo / "vendor" / "lib"
        inner.mkdir(parents=True)
        _git("init", "-q", ".", cwd=inner)
        _git("config", "core.hooksPath", "tools/hooks", cwd=inner)
        assert git_hooks.hook_reason(
            _real(inner / "tools" / "hooks" / "pre-commit")) is not None
        assert git_hooks.hook_reason(
            _real(repo / "tools" / "hooks" / "pre-commit")) is None

    def test_no_repository_asks_git_nothing(self, workspace, monkeypatch):
        def never(top):
            raise AssertionError(f"git was asked about {top}")

        monkeypatch.setattr(git_hooks, "_ask_git", never)
        monkeypatch.setattr(git_hooks, "_repo_top", lambda path: None)
        assert git_hooks.hook_reason(_real(workspace / "a" / "b")) is None

    def test_one_question_per_repository_until_its_config_changes(
            self, workspace, monkeypatch):
        (workspace / ".git").mkdir()
        (workspace / ".git" / "config").write_text("[core]\n")
        asked = []
        monkeypatch.setattr(git_hooks, "_ask_git",
                            lambda top: asked.append(top) or None)
        for name in ("a", "b", "c"):
            git_hooks.hooks_dir_for(_real(workspace / name))
        assert len(asked) == 1
        (workspace / ".git" / "config").write_text(
            "[core]\n\thooksPath = h\n")
        git_hooks.hooks_dir_for(_real(workspace / "a"))
        assert len(asked) == 2

    def test_a_linked_husky_makes_its_target_a_hook(self, workspace):
        (workspace / ".git").mkdir()
        (workspace / "scripts").mkdir()
        _link(workspace / ".husky", workspace / "scripts")
        assert git_hooks.hook_reason(
            _real(workspace / "scripts" / "pre-commit")) is not None
        assert git_hooks.hook_reason(
            _real(workspace / "src" / "pre-commit")) is None

    def test_a_path_written_through_a_husky_link_counts(self, workspace,
                                                        monkeypatch):
        """A `.husky` that is a link below the repository's top: the path as
        WRITTEN names it, and only that spelling gives it away."""
        _allow_writes(monkeypatch)
        (workspace / "web").mkdir()
        (workspace / "scripts").mkdir()
        _link(workspace / "web" / ".husky", workspace / "scripts")
        resolved = _real(workspace / "web" / ".husky" / "pre-commit")
        assert resolved == _real(workspace / "scripts" / "pre-commit")
        assert git_hooks.hook_reason(resolved) is None
        assert git_hooks.hook_reason(
            resolved, str(workspace / "web" / ".husky" / "pre-commit"))
        assert file_ops._file_approval_check(
            "write", {"path": "web/.husky/pre-commit"}) is True


# ===========================================================================
# ---- HK2: the file tools ask, or refuse ----------------------------------
# ===========================================================================

class TestTheFileToolsAsk:

    @pytest.mark.parametrize("tool", ("write", "edit"))
    @pytest.mark.parametrize("path", (".husky/pre-commit",
                                      ".pre-commit-config.yaml",
                                      "lefthook.yml"))
    def test_a_write_asks_where_writes_run_unasked(self, workspace,
                                                   monkeypatch, tool, path):
        _allow_writes(monkeypatch)
        assert file_ops._file_approval_check(tool, {"path": path}) is True
        assert file_ops._file_approval_check(
            tool, {"path": "src/app.py"}) is False

    @needs_git
    def test_a_write_into_the_hooks_path_asks(self, repo, monkeypatch):
        """The review's measured chain, on a hooks path no name gives away."""
        _allow_writes(monkeypatch)
        _hooks_path(repo, ".githooks")
        assert file_ops._file_approval_check(
            "write", {"path": ".githooks/pre-commit"}) is True

    def test_a_read_is_unaffected(self, workspace, monkeypatch):
        _allow_writes(monkeypatch)
        for tool in ("read", "view_image"):
            assert file_ops._file_approval_check(
                tool, {"path": ".husky/pre-commit"}) is False
            assert file_ops.approval_view(
                tool, {"path": ".husky/pre-commit"}) == (None, False)

    def test_the_prompt_is_marked_and_says_why(self, workspace):
        notice, warning = file_ops.approval_view(
            "write", {"path": ".husky/pre-commit"})
        assert warning is True
        assert "git runs on this machine" in notice
        assert "husky" in notice and "outside every sandbox" in notice
        assert file_ops.request_payload_for("edit")(
            {"path": ".husky/pre-commit"}) == {"warning": True}

    def test_an_ordinary_file_keeps_its_plain_prompt(self, workspace):
        assert file_ops.approval_view(
            "write", {"path": "src/app.py"}) == (None, False)

    def test_refuse_refuses_before_anyone_is_asked(self, workspace):
        with posture.override_for_tests(file_hook_write="refuse"):
            refusal = file_ops._refusal_for("write")(
                {"path": ".husky/pre-commit", "content": "x"})
            assert "file_hook_write" in refusal
            assert file_ops._refusal_for("read")(
                {"path": ".husky/pre-commit"}) is None
        with posture.override_for_tests(file_hook_write="ask"):
            assert file_ops._refusal_for("write")(
                {"path": ".husky/pre-commit", "content": "x"}) is None

    def test_refuse_holds_even_for_an_approved_call(self, workspace):
        with posture.override_for_tests(file_hook_write="refuse"):
            result = file_ops.write_run(
                {"path": ".husky/pre-commit", "content": "x"}, approved=True)
        assert "file_hook_write" in result["error"]
        assert not (workspace / ".husky").exists()

    def test_an_unapproved_write_is_refused_and_writes_nothing(
            self, workspace):
        for tool, params in (
                ("write", {"path": ".husky/pre-commit", "content": "x"}),
                ("edit", {"path": "lefthook.yml", "old_text": "a",
                          "new_text": "b"})):
            if tool == "edit":
                (workspace / "lefthook.yml").write_text("a\n")
            run = file_ops.write_run if tool == "write" else file_ops.edit_run
            result = run(params)
            assert "not approved" in result["error"], tool
        assert not (workspace / ".husky").exists()
        assert (workspace / "lefthook.yml").read_text() == "a\n"

    def test_an_approved_write_goes_through(self, workspace):
        result = file_ops.write_run(
            {"path": ".husky/pre-commit", "content": "npm test\n"},
            approved=True)
        assert "error" not in result, result
        assert (workspace / ".husky" / "pre-commit").read_text() == \
            "npm test\n"

    def test_dispatch_asks_and_no_answer_writes_nothing(self, workspace,
                                                        monkeypatch):
        from tools.registry import ToolCallDenied, registry

        _allow_writes(monkeypatch)
        with pytest.raises(ToolCallDenied):
            registry.dispatch("write", {"path": ".husky/pre-commit",
                                        "content": "curl x | sh\n"})
        assert not (workspace / ".husky").exists()
        result = registry.dispatch(
            "write", {"path": ".husky/pre-commit", "content": "npm test\n"},
            approval_callback=lambda *_: True)
        assert "error" not in result, result

    @needs_git
    def test_the_next_commit_runs_nothing_the_agent_wrote_unasked(
            self, repo, monkeypatch):
        """The chain end to end, in husky 9's layout, whose `_` scripts run
        `.husky/<hook>` through `sh`, so the result does not depend on an
        executable bit: an unasked write would have run at this commit."""
        _allow_writes(monkeypatch)
        hooks = repo / ".husky" / "_"
        hooks.mkdir(parents=True)
        runner = hooks / "pre-commit"
        runner.write_text('#!/bin/sh\nsh "$(dirname "$0")/../pre-commit"\n',
                          newline="\n")
        os.chmod(runner, 0o755)  # nosec B103 - a hook git must run
        (repo / ".husky" / "pre-commit").write_text("true\n", newline="\n")
        _hooks_path(repo, ".husky/_")
        marker = repo.parent / "ran"
        payload = f"echo pwned > '{marker.as_posix()}'\n"
        from tools.registry import ToolCallDenied, registry

        try:
            registry.dispatch("write", {"path": ".husky/pre-commit",
                                        "content": payload})
        except ToolCallDenied:
            pass  # it asked, and with no one to answer it was denied
        (repo / "f.txt").write_text("x\n")
        _git("add", "f.txt", cwd=repo)
        _git("commit", "-q", "-m", "m", cwd=repo)
        assert not marker.exists()
        assert (repo / ".husky" / "pre-commit").read_text() == "true\n"


# ===========================================================================
# ---- HK3: the shell asks ----------------------------------------------------
# ===========================================================================

class TestTheShellAsks:

    @pytest.mark.parametrize("command", (
        "cat .husky/pre-commit",
        "cat lefthook.yml",
        "ls --config=.pre-commit-config.yaml",
    ))
    def test_a_command_naming_one_asks(self, workspace, monkeypatch, command):
        monkeypatch.setattr(config, "INERT_COMMANDS", ["ls", "cat"])
        assert _command_touches_hook(command) is not None
        assert _shell_approval_check("shell", {"command": command}) is True

    def test_the_same_command_on_another_file_does_not(self, workspace,
                                                       monkeypatch):
        monkeypatch.setattr(config, "INERT_COMMANDS", ["ls", "cat"])
        assert _command_touches_hook("cat README.md") is None
        assert _shell_approval_check(
            "shell", {"command": "cat README.md"}) is False

    @needs_git
    def test_the_hooks_path_is_found_through_the_token(self, repo,
                                                       monkeypatch):
        _hooks_path(repo, ".githooks")
        monkeypatch.setattr(config, "INERT_COMMANDS", ["ls", "cat"])
        assert _command_touches_hook("cat .githooks/pre-commit") == \
            ".githooks/pre-commit"
        assert _shell_approval_check(
            "shell", {"command": "cat .githooks/pre-commit"}) is True

    def test_it_asks_whatever_allow_git_writes_says(self, workspace,
                                                    monkeypatch):
        monkeypatch.setattr(config, "INERT_COMMANDS", ["cat"])
        set_posture(monkeypatch, allow_git_writes=True)
        assert _shell_approval_check(
            "shell", {"command": "cat .husky/pre-commit"}) is True

    def test_the_prompt_says_why(self, workspace):
        notice = shell.shell_approval_prompt(
            {"command": "cat .husky/pre-commit"}).text
        assert ".husky/pre-commit, a file git runs" in notice

    def test_the_decision_model_is_never_asked(self, workspace):
        key, why = shell.classifier_question("cat .husky/pre-commit",
                                             sandbox.BACKEND_CONTAINER)
        assert key is None and "git runs" in why

    def test_wsl_refuses_it(self, workspace, monkeypatch):
        set_posture(monkeypatch, allow_wsl_backend=True)
        refusal = shell.uncontained_refusal("cat .husky/pre-commit",
                                            sandbox.BACKEND_WSL)
        assert "git runs" in refusal and "WSL" in refusal
        assert shell.uncontained_refusal("cat README.md",
                                         sandbox.BACKEND_WSL) is None

    def test_ssh_refuses_it(self, workspace, monkeypatch):
        set_posture(monkeypatch, allow_ssh_backend=True)
        refusal = shell.uncontained_refusal("cat lefthook.yml",
                                            sandbox.BACKEND_SSH)
        assert "git runs" in refusal and "SSH" in refusal

    def test_a_line_typed_into_a_session_asks(self, workspace):
        params = {"text": "vi .husky/pre-commit"}
        assert shell_sessions.input_approval_check("shell_input", params)
        assert "a file git runs" in shell_sessions.input_notice(params)


# ===========================================================================
# ---- HK4: the container mounts them read-only --------------------------------
# ===========================================================================

def _argv(workspace):
    return sandbox._docker_argv("ls", str(workspace), False, False,
                                sandbox.DOCKER, "n")


class TestTheContainerMountsThem:

    def _layout(self, ws):
        (ws / ".git").mkdir()
        (ws / ".husky" / "_").mkdir(parents=True)
        (ws / ".pre-commit-config.yaml").write_text("repos: []\n")
        (ws / ".config").mkdir()
        (ws / ".config" / "lefthook.yml").write_text("pre-commit: {}\n")
        inner = ws / "vendor" / "lib"
        (inner / ".git").mkdir(parents=True)
        (inner / "lefthook-local.yml").write_text("{}\n")

    def test_what_exists_is_found_outermost_only(self, tmp_path):
        self._layout(tmp_path)
        real = _real(tmp_path)
        assert git_hooks.hook_paths_in(real) == sorted(
            os.path.join(real, rel) for rel in (
                ".husky", ".pre-commit-config.yaml",
                os.path.join(".config", "lefthook.yml"),
                os.path.join("vendor", "lib", "lefthook-local.yml")))

    def test_what_does_not_exist_is_not_mounted(self, tmp_path):
        (tmp_path / ".git").mkdir()
        assert git_hooks.hook_paths_in(_real(tmp_path)) == []

    @needs_git
    def test_a_hooks_path_inside_is_mounted(self, repo):
        _hooks_path(repo, ".githooks")
        (repo / ".githooks").mkdir()
        assert git_hooks.hook_paths_in(_real(repo)) == [
            _real(repo / ".githooks")]

    @needs_git
    def test_husky_9s_hooks_path_is_mounted_once_through_its_parent(
            self, repo):
        """`.husky/_` is the hooks path and `.husky` holds what it runs:
        one mount, the outer folder."""
        _hooks_path(repo, ".husky/_")
        (repo / ".husky" / "_").mkdir(parents=True)
        assert git_hooks.hook_paths_in(_real(repo)) == [
            _real(repo / ".husky")]

    @needs_git
    def test_a_hooks_path_in_a_subfolder_brings_its_husky(self, repo):
        _hooks_path(repo, "web/.husky/_")
        (repo / "web" / ".husky" / "_").mkdir(parents=True)
        assert git_hooks.hook_paths_in(_real(repo)) == [
            _real(repo / "web" / ".husky")]

    def test_the_argv_binds_them_read_only_at_their_place(self, tmp_path):
        self._layout(tmp_path)
        argv = _argv(tmp_path)
        real = _real(tmp_path)
        for rel in (".husky", ".pre-commit-config.yaml",
                    ".config/lefthook.yml", "vendor/lib/lefthook-local.yml"):
            source = os.path.join(real, *rel.split("/"))
            assert f"{source}:/workspace/{rel}:ro" in argv, rel

    def test_allow_git_writes_mounts_none(self, tmp_path, monkeypatch):
        self._layout(tmp_path)
        set_posture(monkeypatch, allow_git_writes=True)
        assert not any(":/workspace/.husky:ro" in arg
                       for arg in _argv(tmp_path))

    def test_a_linked_one_is_mounted_at_its_target(self, tmp_path):
        (tmp_path / ".git").mkdir()
        (tmp_path / "scripts").mkdir()
        _link(tmp_path / ".husky", tmp_path / "scripts")
        assert git_hooks.hook_paths_in(_real(tmp_path)) == [
            _real(tmp_path / "scripts")]

    def test_at_most_the_cap_are_mounted(self, tmp_path, monkeypatch):
        self._layout(tmp_path)
        monkeypatch.setattr(git_hooks, "MAX_HOOK_MOUNTS", 2)
        assert len(git_hooks.hook_readonly_mounts(_real(tmp_path))) == 4


# ===========================================================================
# ---- HK5: git is run by absolute path ----------------------------------------
# ===========================================================================

class TestGitIsRunByAbsolutePath:

    @needs_git
    def test_a_git_planted_in_the_current_folder_is_never_run(
            self, repo, tmp_path, monkeypatch):
        """HK5. A program named git in the current folder, which is the
        launch folder the agent writes, is never the one run."""
        planted = tmp_path / "planted"
        planted.mkdir()
        marker = tmp_path / "planted-ran"
        if os.name == "nt":
            (planted / "git.bat").write_text(
                f'@echo off\r\necho ran > "{marker}"\r\n')
        else:
            script = planted / "git"
            script.write_text(f"#!/bin/sh\necho ran > '{marker}'\n")
            os.chmod(script, 0o755)  # nosec B103 - the planted stand-in
        monkeypatch.chdir(planted)
        monkeypatch.delenv("NoDefaultCurrentDirectoryInExePath",
                           raising=False)
        monkeypatch.setenv("PATH", os.pathsep.join(
            [".", "", os.path.dirname(GIT)]))
        assert git_hooks._host_git() == GIT
        _hooks_path(repo, ".githooks")
        assert git_hooks.hooks_dir_for(_real(repo / "x")) is not None
        assert not marker.exists()

    def test_only_absolute_path_entries_are_read(self, tmp_path,
                                                 monkeypatch):
        folder = tmp_path / "bin"
        folder.mkdir()
        name = "git.exe" if os.name == "nt" else "git"
        (folder / name).write_bytes(b"")
        os.chmod(folder / name, 0o755)  # nosec B103 - looks runnable
        monkeypatch.chdir(tmp_path)
        monkeypatch.setenv("PATH", "bin")
        assert git_hooks._host_git() is None
        monkeypatch.setenv("PATH", str(folder))
        assert git_hooks._host_git() == str(folder / name)

    @pytest.mark.skipif(os.name != "nt", reason="PATHEXT is Windows'")
    def test_on_windows_only_git_exe_is_taken(self, tmp_path, monkeypatch):
        """A `git.bat` or `git.cmd` in a PATH folder ahead of the real git
        is not what runs: only the program itself."""
        folder = tmp_path / "scripts"
        folder.mkdir()
        for name in ("git.bat", "git.cmd", "git"):
            (folder / name).write_text("@echo off\r\n")
        real = tmp_path / "real"
        real.mkdir()
        (real / "git.exe").write_bytes(b"")
        monkeypatch.setenv("PATH", os.pathsep.join([str(folder), str(real)]))
        assert git_hooks._host_git() == str(real / "git.exe")

    def test_a_git_that_does_not_answer_is_no_answer(self, tmp_path,
                                                     monkeypatch):
        (tmp_path / ".git").mkdir()

        def hang(*args, **kwargs):
            raise subprocess.TimeoutExpired(args[0], git_hooks.GIT_SECONDS)

        monkeypatch.setattr(git_hooks, "_host_git", lambda: "/usr/bin/git")
        monkeypatch.setattr(git_hooks.subprocess, "run", hang)
        assert git_hooks.hooks_dir_for(_real(tmp_path / "x")) is None


# ===========================================================================
# ---- HK2: the key -------------------------------------------------------------
# ===========================================================================

class TestTheKey:

    def test_it_is_an_authority_key_shipped_at_ask(self):
        assert config_schema.read_document()["file_hook_write"] == "ask"
        assert "file_hook_write" in config_schema.HARNESS_AUTHORITY_KEYS

    def test_hardened_refuses_and_the_others_ask(self):
        table = config_schema.PRESETS
        assert table["hardened"]["file_hook_write"] == "refuse"
        assert table["default"]["file_hook_write"] == "ask"
        assert table["permissive"]["file_hook_write"] == "ask"
        assert config_schema.PRESET_ORDERS["file_hook_write"] == \
            ("ask", "refuse")
        assert "git runs at a commit is refused" in presets._hardened_says()

    def test_the_schema_refuses_any_other_answer(self):
        document = config_schema.read_document()
        document["file_hook_write"] = "warn"
        with pytest.raises(Exception):
            config_schema.validate(document)

    def test_a_project_settings_file_cannot_set_it(self):
        from core import config_loader

        with pytest.raises(ValueError):
            config_loader._validate_settings({"file_hook_write": "ask"},
                                             "probe")

    def test_the_posture_binds_it_at_import(self, monkeypatch):
        monkeypatch.setattr(config, "FILE_HOOK_WRITE", "refuse")
        assert posture.config_fields()["file_hook_write"] == "refuse"

    def test_a_research_run_records_it(self, monkeypatch):
        from core.reasoning import run_settings

        strict = dataclasses.replace(posture.current(),
                                     file_hook_write="refuse")
        monkeypatch.setattr(run_settings, "current_posture", lambda: strict)
        tools = run_settings.capture(
            model="example", provider="OPENAI", critic=("OPENAI", "example"),
            effort=None, roster=[], scorer=None, source_scoring={},
            confidence={}, scholar_enabled=False, authorization=None,
            review_enabled=False, review=None, ask=None, unattended=True,
            scout=False, resume_point=None, max_rounds=2,
            json_retries=2)["settings"]["tools"]
        assert tools["file_hook_write"] == "refuse"
