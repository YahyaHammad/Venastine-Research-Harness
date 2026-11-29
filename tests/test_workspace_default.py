"""
ROADMAP_v3 §123: the launch folder is the workspace (WD1-WD5).

WD1 the shipped `workspace_dir` is `.`, and an update moves an install that
    never changed it;
WD2 a home folder, a folder containing it and a filesystem root are refused
    as a workspace, however named;
WD3 the workspace's `.git` is read but never written: the file tools refuse
    write/edit under it, the shell asks for a command naming it, and the
    container mounts it read-only;
WD4 the first launch on the launch-folder default says so once, and says a
    subfolder made for the agent is the narrower choice;
WD5 `allow_git_writes` lifts WD3 on purpose, and is posture.

The .git design is a MEASUREMENT (batch 297, under bind mounts shaped like
the sandbox's, on a real repository): read-only `hooks` and `config` alone
let a command rename `.git` away, or write a `.git/commondir` that sent git
to a directory of its own whose pre-commit hook ran.
"""

import json
import logging
import os
from unittest.mock import patch

import pytest
import yaml

import config
import config_update
from core import launch_notices
from security import posture, protected_paths, sandbox
from tests.conftest import set_posture
from tools.builtin import file_ops
from tools.builtin.shell import _command_touches_protected, _shell_approval_check

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


@pytest.fixture
def elsewhere(monkeypatch):
    """The harness and the user config dir somewhere no test path is, so
    only the rule under test can answer."""
    monkeypatch.setattr(protected_paths, "harness_root",
                        lambda: os.path.realpath("/nowhere/harness"))
    monkeypatch.setattr(protected_paths, "user_config_dir",
                        lambda: os.path.realpath("/nowhere/config"))


@pytest.fixture
def home(tmp_path, monkeypatch):
    """A home folder of the test's own, by both names Windows and POSIX
    read it under."""
    path = tmp_path / "users" / "someone"
    path.mkdir(parents=True)
    monkeypatch.setenv("HOME", str(path))
    monkeypatch.setenv("USERPROFILE", str(path))
    return os.path.realpath(str(path))


@pytest.fixture
def project(tmp_path, monkeypatch):
    """A project with a `.git`, as the workspace -- the §123 layout."""
    ws = tmp_path / "project"
    (ws / ".git" / "hooks").mkdir(parents=True)
    (ws / ".git" / "config").write_text("[core]\n", encoding="utf-8")
    (ws / ".git" / "HEAD").write_text("ref: refs/heads/main\n",
                                      encoding="utf-8")
    monkeypatch.setattr(config, "WORKSPACE_DIR", str(ws))
    monkeypatch.setattr(file_ops, "WORKSPACE_ROOT", os.path.realpath(str(ws)))
    return os.path.realpath(str(ws))


# ===========================================================================
# ---- WD1: the default -----------------------------------------------------
# ===========================================================================

class TestTheDefaultIsTheLaunchFolder:

    def test_the_shipped_workspace_is_the_launch_folder(self):
        with open(os.path.join(ROOT, "config.yaml"), encoding="utf-8") as f:
            shipped = yaml.safe_load(f)
        assert shipped["workspace_dir"] == "."
        assert shipped["allow_git_writes"] is False

    def test_an_install_that_never_changed_it_moves_with_the_default(self):
        """The update merge re-applies DEVIATIONS from what was shipped,
        so the old shipped `./workspace` is not one and the new `.` lands
        (the owner's choice, batch 297)."""
        old = {"workspace_dir": "./workspace"}
        assert config_update.deviations(old, old) == {}

    def test_one_the_user_chose_is_kept(self):
        assert config_update.deviations(
            {"workspace_dir": "./mine"}, {"workspace_dir": "./workspace"}
        ) == {"workspace_dir": "./mine"}

    def test_launched_from_the_harness_itself_it_says_how_to_work_on_it(self):
        reason = protected_paths.check_workspace(ROOT)
        assert reason is not None
        assert "the folder you launch from" in reason
        assert "AGENT_WORKSPACE=./workspace" in reason


# ===========================================================================
# ---- WD2: too wide to be a workspace --------------------------------------
# ===========================================================================

class TestAWorkspaceTooWideIsRefused:

    def test_the_home_folder_is_refused(self, home, elsewhere):
        reason = protected_paths.check_workspace(home)
        assert reason is not None and "your home folder" in reason
        assert "Launch from the folder you want to work in" in reason

    def test_a_folder_that_contains_it_is_refused(self, home, elsewhere):
        users = os.path.dirname(home)
        reason = protected_paths.check_workspace(users)
        assert reason is not None
        assert "contains your home folder" in reason and home in reason

    def test_a_filesystem_root_is_refused(self, elsewhere):
        root = os.path.abspath(os.sep)
        reason = protected_paths.check_workspace(root)
        assert reason is not None and "a filesystem root" in reason

    def test_a_project_inside_the_home_folder_is_fine(self, home, elsewhere):
        inside = os.path.join(home, "projects", "thesis")
        os.makedirs(inside)
        assert protected_paths.check_workspace(inside) is None

    def test_a_home_that_is_itself_a_root_refuses_nothing_more(
            self, tmp_path, monkeypatch, elsewhere):
        """`HOME=/`, as some containers run: every workspace contains it,
        so the home rule says nothing and the root rule alone answers."""
        monkeypatch.setattr(protected_paths.os.path, "expanduser",
                            lambda path: os.path.abspath(os.sep))
        assert protected_paths.too_broad(os.path.realpath(str(tmp_path))) \
            is None

    def test_it_is_refused_whichever_way_it_is_named(self, home, elsewhere,
                                                    monkeypatch):
        """The guard reads the resolved path, so AGENT_WORKSPACE, the key
        and the default meet the same refusal."""
        monkeypatch.setenv("AGENT_WORKSPACE", home)
        assert protected_paths.check_workspace(home) is not None
        monkeypatch.chdir(home)
        assert protected_paths.check_workspace(".") is not None

    def test_the_launch_refuses_it_before_anything_starts(
            self, home, elsewhere, monkeypatch, capsys):
        import main

        monkeypatch.chdir(home)
        monkeypatch.delenv("AGENT_WORKSPACE", raising=False)
        monkeypatch.setattr(config, "WORKSPACE_DIR", ".")
        monkeypatch.setattr(main, "create_db_and_tables",
                            lambda: pytest.fail("the database was created"))
        assert main.main(["--memories"]) == 2
        assert "your home folder" in capsys.readouterr().err


# ===========================================================================
# ---- WD3: .git, read but never written ------------------------------------
# ===========================================================================

class TestTheFileToolsReadGitButDoNotWriteIt:

    @pytest.mark.parametrize("rel_path", [
        ".git/hooks/pre-commit",
        ".git/config",
        ".git/commondir",
        ".git",
        "vendor/lib/.git/hooks/post-checkout",
        "sub/../.git/info/attributes",
    ])
    @pytest.mark.parametrize("tool,call", [
        ("write", lambda path: {"path": path, "content": "#!/bin/sh\n"}),
        ("edit", lambda path: {"path": path, "old_text": "a",
                               "new_text": "b"}),
    ])
    def test_a_write_under_it_is_refused(self, project, tool, call, rel_path):
        result = getattr(file_ops, f"{tool}_run")(call(rel_path))
        assert "error" in result, result
        assert ".git/" in result["error"]
        assert "allow_git_writes" in result["error"]

    def test_the_refusal_comes_before_approval_too(self, project):
        refusal = file_ops._refusal_for("write")(
            {"path": ".git/hooks/pre-commit", "content": "x"})
        assert refusal is not None and ".git/" in refusal

    def test_a_refused_write_creates_nothing(self, project):
        file_ops.write_run({"path": ".git/hooks/pre-push", "content": "x"})
        assert not os.path.exists(os.path.join(project, ".git", "hooks",
                                               "pre-push"))

    @pytest.mark.parametrize("spelling", [".GIT", ".Git"])
    def test_a_case_spelling_is_refused(self, project, spelling):
        result = file_ops.write_run(
            {"path": f"{spelling}/hooks/pre-commit", "content": "x"})
        assert "error" in result

    def test_a_case_spelling_with_no_git_yet_is_refused(self, tmp_path,
                                                        monkeypatch):
        """The spelling that discriminates. With a `.git` on disk, Windows'
        realpath hands back the on-disk name and a case-sensitive compare
        would pass; with none yet, `.GIT/config` resolves to itself -- and
        on a case-insensitive filesystem the directory it would create IS
        the `.git` a later `git init` finds (batch 146's `.venastine`
        story, one segment over)."""
        ws = tmp_path / "no-repo-yet"
        ws.mkdir()
        monkeypatch.setattr(config, "WORKSPACE_DIR", str(ws))
        monkeypatch.setattr(file_ops, "WORKSPACE_ROOT",
                            os.path.realpath(str(ws)))
        result = file_ops.write_run({"path": ".GIT/config", "content": "x"})
        assert "error" in result, result
        assert not (ws / ".GIT").exists()

    def test_reading_it_is_allowed(self, project):
        result = file_ops.read_run({"path": ".git/HEAD"})
        assert "error" not in result, result
        assert file_ops._refusal_for("read")({"path": ".git/config"}) is None

    @pytest.mark.parametrize("rel_path", [
        ".gitignore", ".gitattributes", ".github/workflows/ci.yml",
        "notes/.git-tips.md"])
    def test_a_name_that_only_starts_with_git_is_not_git(self, project,
                                                         rel_path):
        result = file_ops.write_run({"path": rel_path, "content": "x"})
        assert "error" not in result, result

    def test_allow_git_writes_lifts_it(self, project, monkeypatch):
        set_posture(monkeypatch, allow_git_writes=True)
        result = file_ops.write_run(
            {"path": ".git/hooks/pre-commit", "content": "x"})
        assert "error" not in result, result

    def test_allow_git_writes_does_not_lift_venastine(self, project,
                                                      monkeypatch):
        set_posture(monkeypatch, allow_git_writes=True)
        result = file_ops.write_run(
            {"path": ".venastine/settings.json", "content": "{}"})
        assert "error" in result and ".venastine" in result["error"]


class TestTheShellAsksForGit:

    @pytest.fixture
    def tiered(self, monkeypatch, project):
        set_posture(monkeypatch, shell_approval_mode="tiered")
        return project

    def _asks(self, command):
        with patch("tools.builtin.shell.is_docker_available",
                   return_value=True):
            return _shell_approval_check("shell", {"command": command})

    def test_an_inert_command_naming_it_asks(self, tiered):
        assert self._asks("cat .git/config") is True
        assert self._asks("ls .git/hooks") is True

    @pytest.mark.parametrize("spelling", [".GIT/config", "x/../.git/HEAD",
                                          "--git-dir=.git"])
    def test_every_spelling_the_token_check_reads_asks(self, tiered, spelling):
        assert _command_touches_protected(f"cat {spelling}") is not None

    def test_git_itself_and_its_neighbours_do_not(self, tiered):
        assert _command_touches_protected("git status") is None
        assert _command_touches_protected("cat .gitignore") is None
        assert self._asks("cat notes.txt") is False

    def test_it_asks_even_with_git_writes_allowed(self, tiered, monkeypatch):
        """On the host fallback `rm -rf .git` is the whole history, and the
        shell cannot tell a read from a write in a command's text."""
        set_posture(monkeypatch, allow_git_writes=True)
        assert self._asks("cat .git/config") is True


class TestTheContainerMountsGitReadOnly:

    def test_a_git_directory_is_mounted_read_only(self, project):
        assert protected_paths.git_readonly_mounts(project) == [
            "-v", f"{os.path.join(project, '.git')}:/workspace/.git:ro"]

    def test_a_git_file_is_mounted_read_only_too(self, tmp_path):
        """A worktree's or a submodule's `.git` names the real git
        directory, and rewriting that line sends git anywhere."""
        ws = tmp_path / "worktree"
        ws.mkdir()
        (ws / ".git").write_text("gitdir: /elsewhere/.git/worktrees/x\n",
                                 encoding="utf-8")
        real = os.path.realpath(str(ws))
        assert protected_paths.git_readonly_mounts(real) == [
            "-v", f"{os.path.join(real, '.git')}:/workspace/.git:ro"]

    def test_nothing_is_mounted_without_one(self, tmp_path):
        """Docker would conjure a missing bind source as a root-owned
        directory, and git would then find a repository nobody made."""
        assert protected_paths.git_readonly_mounts(
            os.path.realpath(str(tmp_path))) == []

    def test_a_symlinked_git_is_not_followed(self, tmp_path):
        ws = tmp_path / "ws"
        ws.mkdir()
        target = tmp_path / "real-git"
        target.mkdir()
        try:
            os.symlink(str(target), str(ws / ".git"),
                       target_is_directory=True)
        except (OSError, NotImplementedError):
            pytest.skip("this platform will not make a symlink here")
        assert protected_paths.git_readonly_mounts(
            os.path.realpath(str(ws))) == []

    def _argv(self, workspace):
        return sandbox._docker_argv("ls", workspace, network=False, argv=True,
                                    runtime=sandbox.DOCKER, name="n")

    def test_the_container_command_carries_it(self, project):
        argv = self._argv(project)
        mount = f"{os.path.join(project, '.git')}:/workspace/.git:ro"
        assert mount in argv
        assert argv[argv.index(mount) - 1] == "-v"

    def test_allow_git_writes_leaves_it_out(self, project, monkeypatch):
        set_posture(monkeypatch, allow_git_writes=True)
        assert not any(":/workspace/.git" in part
                       for part in self._argv(project))



def _link(target, link):
    """A directory link the platform will make without a privilege: a
    symlink on POSIX, a junction on Windows (whose symlinks need one)."""
    if os.name == "nt":
        import _winapi
        try:
            _winapi.CreateJunction(str(target), str(link))
        except OSError as exc:
            pytest.skip(f"no junction here: {exc}")
        return
    os.symlink(str(target), str(link), target_is_directory=True)


class TestALinkedGit:
    """The two lines of the mount and the token check that only a link
    reaches. A junction on Windows: `os.path.islink` is False for one, so
    there it is the real-path check that answers, and on POSIX the symlink
    check before it."""

    def test_a_git_whose_real_path_leaves_the_workspace_is_not_mounted(
            self, tmp_path):
        ws = tmp_path / "ws"
        ws.mkdir()
        outside = tmp_path / "elsewhere-git"
        outside.mkdir()
        _link(outside, ws / ".git")
        assert protected_paths.git_readonly_mounts(
            os.path.realpath(str(ws))) == []

    def test_only_the_resolved_branch_can_answer_a_link_into_git(
            self, project, monkeypatch):
        """No token part says `.git`, so only the realpath finds it."""
        set_posture(monkeypatch, shell_approval_mode="tiered")
        _link(os.path.join(project, ".git"), os.path.join(project, "alias"))
        assert _command_touches_protected("cat alias/config") == ".git"

    def test_only_the_raw_branch_can_answer_a_cancelled_traversal(
            self, project):
        """The traversal cancels the segment, so the resolved path carries
        nothing to find and only the token's own text can answer -- the
        shape test_shell.py pins for `.venastine`."""
        token = ".git/../notes.txt"
        resolved = os.path.realpath(os.path.join(project, token))
        assert protected_paths.write_protected_segment(resolved) is None
        assert _command_touches_protected("cat " + token) == ".git"


# ===========================================================================
# ---- WD5: the switch is posture -------------------------------------------
# ===========================================================================

class TestAllowGitWritesIsPosture:

    def test_it_is_on_the_badge_when_on(self, monkeypatch):
        set_posture(monkeypatch, allow_git_writes=True)
        reasons = dict(posture.current().unsafe_reasons())
        assert "git writable" in reasons
        assert "outside the sandbox" in reasons["git writable"]

    def test_it_says_nothing_when_off(self, monkeypatch):
        set_posture(monkeypatch, allow_git_writes=False)
        assert "git writable" not in dict(posture.current().unsafe_reasons())

    def test_it_is_read_from_config_at_bind(self, monkeypatch):
        monkeypatch.setattr(config, "ALLOW_GIT_WRITES", True)
        assert posture._from_config().allow_git_writes is True


# ===========================================================================
# ---- WD4: the notice, once ------------------------------------------------
# ===========================================================================

@pytest.fixture
def fresh_notices(tmp_path, monkeypatch):
    """A user who has never launched: an empty notice store, the shipped
    default workspace, and no AGENT_WORKSPACE."""
    path = tmp_path / "notices.json"
    monkeypatch.setattr(launch_notices, "store_path", lambda: str(path))
    monkeypatch.delenv("AGENT_WORKSPACE", raising=False)
    monkeypatch.setattr(config, "WORKSPACE_DIR", ".")
    return path


class TestTheWorkspaceNoticeIsShownOnce:

    def test_the_first_launch_says_it(self, fresh_notices):
        notice = launch_notices.workspace_notice()
        assert notice is not None
        assert "the folder you launched from" in notice
        assert "./workspace" in notice and "recommended" in notice
        assert "mistaken or hijacked agent can do less harm" in notice

    def test_the_second_launch_does_not(self, fresh_notices):
        assert launch_notices.workspace_notice() is not None
        assert launch_notices.workspace_notice() is None
        stored = json.loads(fresh_notices.read_text(encoding="utf-8"))
        assert launch_notices.WORKSPACE_IS_LAUNCH_FOLDER in stored["shown"]

    @pytest.mark.parametrize("spelling", ["./", "./.", "."])
    def test_any_spelling_of_the_launch_folder_counts(self, fresh_notices,
                                                      monkeypatch, spelling):
        monkeypatch.setattr(config, "WORKSPACE_DIR", spelling)
        assert launch_notices.workspace_notice() is not None

    def test_a_subfolder_says_nothing(self, fresh_notices, monkeypatch):
        monkeypatch.setattr(config, "WORKSPACE_DIR", "./workspace")
        assert launch_notices.workspace_notice() is None
        assert not fresh_notices.exists(), "it recorded a notice it never showed"

    def test_a_named_workspace_says_nothing(self, fresh_notices, monkeypatch):
        monkeypatch.setenv("AGENT_WORKSPACE", ".")
        assert launch_notices.workspace_notice() is None

    def test_a_store_that_cannot_be_written_still_shows_it(
            self, fresh_notices, monkeypatch, caplog):
        def refuse(*a, **k):
            raise OSError("read-only")
        monkeypatch.setattr(launch_notices, "write_json_atomic", refuse)
        with caplog.at_level(logging.WARNING, logger="core.launch_notices"):
            assert launch_notices.workspace_notice() is not None
        assert "shown again" in caplog.text
        assert launch_notices.workspace_notice() is not None

    def test_an_unreadable_store_shows_it_rather_than_failing(
            self, fresh_notices):
        fresh_notices.write_text("{not json", encoding="utf-8")
        assert launch_notices.workspace_notice() is not None
