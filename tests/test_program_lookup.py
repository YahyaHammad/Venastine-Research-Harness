"""ROADMAP_v3 §146 (BN1-BN10), batches 334, 358 and 359: a program named without
a folder is never found in the current folder.

Windows' CreateProcess and Python's `shutil.which` both look in the current
folder before PATH unless `NoDefaultCurrentDirectoryInExePath` is in the
environment, and the harness's current folder is the launch folder, which is
the workspace by default. These tests plant a program in a scratch launch
folder (a copy of `hostname.exe` named `whoami.exe`, so which one ran is in
its output), and check that the harness and the npm launcher set the
variable before the first program either of them starts.

Batch 358 added the two places the variable alone did not reach: Python
3.11's `shutil.which`, which never reads it (`_which_311` is its rule, so the
answer is checked on every Python and system), and an MCP server, which the
SDK starts without it. compat.yml runs this file on Windows with Python 3.11,
where batch 334's own test had been failing unseen.

Batch 359 (BN10) closed the way back in through PATH, which can name the
current folder on any system: `TestPathKeepsOnlyFullPaths` runs everywhere.
"""

import asyncio
import importlib
import io
import json
import os
import shutil
import site
import socket
import subprocess  # nosec B404 - the tests start the programs under test
import sys
import time
import types
from pathlib import Path

import pytest

from core import file_mentions
from mcp_client import client as mcp_client_module
from mcp_client.config import ServerConfig
from scripts import install
from security import program_lookup
from tools import isolation

REPO = Path(__file__).resolve().parent.parent
VARIABLE = program_lookup.VARIABLE

windows_only = pytest.mark.skipif(os.name != "nt",
                                  reason="the current-folder lookup is Windows'")


def _hostname_exe() -> str:
    found = os.path.join(os.environ.get("SYSTEMROOT", r"C:\Windows"),
                         "System32", "HOSTNAME.EXE")
    if not os.path.isfile(found):
        pytest.skip("no hostname.exe to plant")
    return found


@pytest.fixture
def planted(tmp_path, monkeypatch):
    """A launch folder holding `whoami.exe` that is really `hostname.exe`, as
    the current folder, with the variable unset as in an ordinary session."""
    folder = tmp_path / "launch"
    folder.mkdir()
    shutil.copyfile(_hostname_exe(), folder / "whoami.exe")
    monkeypatch.chdir(folder)
    _unset(monkeypatch)
    return folder


def _unset(monkeypatch):
    """The variable unset for this test and put back as it was after.

    `delenv` of an absent name records nothing to undo, so a test that then
    sets it through `keep_current_folder_out` would leave it set for every
    later test. Setting it first through monkeypatch records the original.
    `shutil.which` is recorded for the same reason: on Python 3.11 the call
    puts another in its place (BN6)."""
    monkeypatch.setattr(shutil, "which", shutil.which)
    monkeypatch.setenv(VARIABLE, "1")
    monkeypatch.delenv(VARIABLE)


def _the_planted_copy_ran() -> bool:
    out = subprocess.run(["whoami"], capture_output=True, text=True,  # nosec B603 B607 - the bare name IS the test
                         timeout=60).stdout.strip()
    assert out, "neither whoami answered"
    return out.casefold() == socket.gethostname().casefold()


@windows_only
class TestABareNameOnWindows:

    def test_without_it_the_planted_copy_runs(self, planted):
        """The control: what this batch exists for still happens on this
        machine when nothing sets the variable."""
        assert _the_planted_copy_ran()
        assert Path(shutil.which("whoami")).resolve().parent == planted.resolve()

    def test_with_it_the_real_program_runs(self, planted):
        assert program_lookup.keep_current_folder_out() is True
        assert not _the_planted_copy_ran()
        found = shutil.which("whoami")
        assert found and Path(found).resolve().parent != planted.resolve()

    def test_it_overrides_a_value_that_would_not_hold(self, planted,
                                                      monkeypatch):
        """An empty value deletes the variable on Windows, so a value that
        was there is replaced rather than kept."""
        monkeypatch.setenv(VARIABLE, "")
        program_lookup.keep_current_folder_out()
        assert os.environ[VARIABLE] == "1"
        assert not _the_planted_copy_ran()


@pytest.mark.skipif(os.name == "nt", reason="the POSIX half")
def test_elsewhere_nothing_is_set(monkeypatch):
    _unset(monkeypatch)
    before = shutil.which
    assert program_lookup.keep_current_folder_out() is False
    assert VARIABLE not in os.environ
    assert shutil.which is before


def _which_311(cmd, mode=os.F_OK | os.X_OK, path=None):
    """Python 3.11's order on Windows, and nothing else of it: the current
    folder first, whatever the environment says, unless the path names it."""
    if os.path.dirname(cmd):
        return cmd if os.path.isfile(cmd) else None
    path = os.environ.get("PATH") if path is None else os.fsdecode(path)
    if not path:
        return None
    folders = path.split(os.pathsep)
    if os.curdir not in folders:
        folders.insert(0, os.curdir)
    for folder in folders:
        name = os.path.join(folder, cmd)
        if os.path.isfile(name):
            return name
    return None


@pytest.fixture
def two_folders(tmp_path, monkeypatch):
    """The current folder holds `both` and `here`; PATH's one folder holds
    `both` and `there`. The variable is set."""
    launch, programs = tmp_path / "launch", tmp_path / "programs"
    for folder, names in ((launch, ("both", "here")),
                          (programs, ("both", "there"))):
        folder.mkdir()
        for name in names:
            (folder / name).write_text("", encoding="utf-8")
    monkeypatch.chdir(launch)
    monkeypatch.setenv("PATH", str(programs))
    monkeypatch.setenv(VARIABLE, "1")
    return programs


class TestWhichFollowsTheVariable:
    """BN6, on every Python: 3.11's rule is `_which_311`."""

    which = staticmethod(program_lookup.following_the_variable(_which_311))

    def test_the_rule_it_corrects_answers_from_the_current_folder(
            self, two_folders):
        """The control: without it, the planted copy is the answer."""
        assert _which_311("both") == os.path.join(os.curdir, "both")
        assert _which_311("here") == os.path.join(os.curdir, "here")

    def test_a_program_on_path_wins_over_one_in_the_current_folder(
            self, two_folders):
        assert self.which("both") == str(two_folders / "both")
        assert self.which("there") == str(two_folders / "there")

    def test_one_only_in_the_current_folder_is_not_found(self, two_folders):
        assert self.which("here") is None

    def test_a_path_given_to_it_is_searched_the_same_way(
            self, two_folders, monkeypatch):
        monkeypatch.setenv("PATH", "")
        for path in (str(two_folders), os.fsencode(two_folders)):
            assert self.which("both", path=path) == str(two_folders / "both")
            assert self.which("here", path=path) is None

    def test_an_answer_in_bytes_is_dropped_too(self, two_folders):
        in_bytes = program_lookup.following_the_variable(
            lambda cmd, mode, path: os.path.join(os.fsencode(os.curdir), cmd))
        assert in_bytes(b"here") is None

    def test_without_the_variable_it_changes_nothing(self, two_folders,
                                                     monkeypatch):
        monkeypatch.delenv(VARIABLE)
        assert self.which("both") == _which_311("both")

    def test_a_path_handed_to_it_may_name_the_current_folder(
            self, two_folders):
        """As 3.12 answers it, and in the place it was given. This process's
        own PATH never does (BN10)."""
        first = os.pathsep.join([os.curdir, str(two_folders)])
        assert self.which("both", path=first) == os.path.join(os.curdir, "both")
        last = os.pathsep.join([str(two_folders), os.curdir])
        assert self.which("both", path=last) == str(two_folders / "both")
        assert self.which("here", path=last) == os.path.join(os.curdir, "here")

    def test_what_is_not_a_bare_program_name_is_left_alone(self, two_folders):
        named = os.path.join(os.curdir, "both")
        assert self.which(named) == named
        assert self.which("both", mode=os.F_OK) == named

    def test_an_empty_path_finds_nothing(self, two_folders, monkeypatch):
        monkeypatch.setenv("PATH", "")
        assert self.which("here") is None
        assert self.which("here", path="") is None


#: PATH as someone might have it, and what BN10 leaves of it.
_WINDOWS_PATHS = {
    r"C:\a;D:/b;\\server\share\c;\\?\C:\d": r"C:\a;D:/b;\\server\share\c;\\?\C:\d",
    r"C:\a;": r"C:\a",
    r";C:\a;;D:\b;;": r"C:\a;D:\b",
    r".;C:\a;.\;./;..\x;bin;node_modules\.bin": r"C:\a",
    r"C:;C:bin;\tools;%USERPROFILE%\bin;~\bin; ": "",
    r'"";".";"bin";"C:\a;b";C:\c': r'"C:\a;b";C:\c',
    "": "",
}
_POSIX_PATHS = {
    "/usr/bin:/bin": "/usr/bin:/bin",
    "/usr/bin:": "/usr/bin",
    ":/usr/bin::/bin": "/usr/bin:/bin",
    ".:/usr/bin:./:../x:bin:./node_modules/.bin:~/bin: ": "/usr/bin",
    "": "",
}


class TestPathKeepsOnlyFullPaths:
    """BN10, on every system."""

    def test_the_rule(self):
        for path, kept in _WINDOWS_PATHS.items():
            assert program_lookup.full_paths(path, True) == kept, path
        for path, kept in _POSIX_PATHS.items():
            assert program_lookup.full_paths(path, False) == kept, path

    @pytest.fixture
    def program(self, tmp_path, monkeypatch):
        """`demo-program` in the current folder and in `tools` inside it, and
        not on PATH. Returns whether a lookup and a start find one."""
        launch, elsewhere = tmp_path / "launch", tmp_path / "elsewhere"
        (launch / "tools").mkdir(parents=True)
        elsewhere.mkdir()
        for folder in (launch, launch / "tools"):
            if os.name == "nt":
                shutil.copyfile(_hostname_exe(), folder / "demo-program.exe")
            else:
                script = folder / "demo-program"
                script.write_text("#!/bin/sh\n", encoding="utf-8")
                script.chmod(0o755)
        monkeypatch.chdir(launch)
        _unset(monkeypatch)

        def found(*entries):
            monkeypatch.setenv(
                "PATH", os.pathsep.join([*entries, str(elsewhere)]))
            program_lookup.keep_current_folder_out()
            try:
                subprocess.run(["demo-program"], capture_output=True, timeout=60)  # nosec B603 B607 - the bare name IS the test
                started = True
            except FileNotFoundError:
                started = False
            return shutil.which("demo-program") is not None, started
        return found

    @pytest.mark.parametrize(
        "entry", ["", os.curdir, os.curdir + os.sep, "./", "tools",
                  os.path.join(os.curdir, "tools")])
    def test_a_program_beside_the_harness_is_not_found_through_path(
            self, program, entry, monkeypatch):
        assert program(entry) == (False, False)
        with monkeypatch.context() as without:
            without.setattr(program_lookup, "_keep_full_paths", lambda: None)
            # The start alone: on Python 3.11 BN6's `which` already refuses an
            # answer from the current folder, however PATH spells it.
            assert program(entry)[1], "the control started nothing"

    def test_one_on_a_full_path_is(self, program):
        assert program("", str(Path.cwd() / "tools")) == (True, True)

    def _path_after(self, monkeypatch, path):
        _unset(monkeypatch)
        monkeypatch.setenv("PATH", "recorded")
        if path is None:
            monkeypatch.delenv("PATH")
        else:
            monkeypatch.setenv("PATH", path)
        program_lookup.keep_current_folder_out()
        return os.environ.get("PATH")

    def test_nothing_left_falls_back_to_pythons_own_default(self, monkeypatch):
        """An empty PATH would itself be an empty entry."""
        default = program_lookup.full_paths(os.defpath, os.name == "nt")
        assert default
        for path in (os.curdir, os.pathsep, "bin"):
            assert self._path_after(monkeypatch, path) == default, path

    def test_a_path_that_is_not_set(self, monkeypatch):
        """Python's default is safe on POSIX, and stays unwritten; on Windows
        it begins with the current folder."""
        after = self._path_after(monkeypatch, None)
        assert after == (
            program_lookup.full_paths(os.defpath, True)
            if os.name == "nt" else None)

    def test_the_installer_holds_the_same_rule(self, monkeypatch):
        for windows, paths in ((True, _WINDOWS_PATHS), (False, _POSIX_PATHS)):
            monkeypatch.setattr(install, "_is_windows", lambda w=windows: w)
            for path, kept in paths.items():
                assert install.full_paths(path) == kept, path

    def test_the_installer_never_writes_an_empty_path(self, two_folders,
                                                      monkeypatch):
        monkeypatch.setattr(install, "install", lambda *args, **kwargs: None)
        monkeypatch.setattr(install, "full_paths", lambda path: "")
        assert install.main([]) == 0
        assert os.environ["PATH"] == str(two_folders)

    def test_the_installer_looks_nothing_up_before_it(self, two_folders,
                                                      monkeypatch):
        """`main` cleans PATH for every lookup and child after it."""
        chosen = []
        monkeypatch.setattr(
            install, "install",
            lambda *args, uv, **kwargs: chosen.append((uv, os.environ["PATH"])))
        name = "uv.exe" if os.name == "nt" else "uv"
        (Path.cwd() / name).write_text("", encoding="utf-8")
        (Path.cwd() / name).chmod(0o755)
        monkeypatch.setenv("PATH", os.pathsep.join(
            ["", os.curdir, str(two_folders), ""]))
        assert install.main([]) == 0
        assert chosen == [(None, str(two_folders))]


@windows_only
class TestWhereItIsPutInPlace:

    def test_only_where_python_needs_it_and_once(self, planted, monkeypatch):
        for needed in (False, True):
            monkeypatch.setattr(program_lookup, "WHICH_IGNORES_IT", needed)
            monkeypatch.setattr(shutil, "which", _which_311)
            program_lookup.keep_current_folder_out()
            first = shutil.which
            assert (first is not _which_311) is needed
            program_lookup.keep_current_folder_out()
            assert shutil.which is first

    def test_it_is_needed_exactly_where_python_ignores_the_variable(
            self, planted, monkeypatch):
        """What `WHICH_IGNORES_IT` says of this Python, asked of its own
        `shutil.which`, under whatever an earlier import put over it."""
        monkeypatch.setenv(VARIABLE, "1")
        own = getattr(shutil.which, "__wrapped__", shutil.which)
        from_here = Path(own("whoami")).resolve().parent == planted.resolve()
        assert from_here is program_lookup.WHICH_IGNORES_IT


def _says_it_ran(program: Path) -> Path:
    """Write a batch file at *program* that leaves `ran.txt` beside itself, and
    return that file's path. The path is written out in full: `%~dp0` is the
    CURRENT folder in a batch file started by a quoted name with no folder,
    which is how npm's script starts `node` (measured)."""
    ran = program.with_name("ran.txt")
    program.write_bytes(f'@echo off\r\necho ran> "{ran}"\r\n'.encode())
    return ran


@windows_only
class TestTheFileIndexAsksForGit:
    """The start behind the first report: opening the TUI lists the launch
    folder with `git`, on any preset."""

    @pytest.fixture
    def ran(self, planted):
        return _says_it_ran(planted / "git.cmd")

    def test_without_it_the_launch_folders_git_runs(self, planted, ran):
        file_mentions.scan(str(planted))
        assert ran.exists()

    def test_with_it_the_launch_folders_git_does_not(self, planted, ran):
        program_lookup.keep_current_folder_out()
        file_mentions.scan(str(planted))
        assert not ran.exists()


#: The launch script npm writes for a package's command, cut to what matters:
#: it names `node` without a folder when none is beside it.
_NPM_SCRIPT = """@ECHO off
SETLOCAL
IF EXIST "%~dp0\\node.exe" (
  SET "_prog=%~dp0\\node.exe"
) ELSE (
  SET "_prog=node"
)
"%_prog%" "%~dp0\\server.js" %*
"""


@windows_only
class TestAnMcpServersOwnPrograms:
    """BN7, through the real SDK: a server started by npm's script, with a
    `node` on PATH and another in the launch folder. Each says it ran."""

    @pytest.fixture
    def start(self, planted, tmp_path, monkeypatch):
        scripts, nodejs = tmp_path / "npm", tmp_path / "nodejs"
        scripts.mkdir()
        nodejs.mkdir()
        (scripts / "demo-server.cmd").write_bytes(
            _NPM_SCRIPT.replace("\n", "\r\n").encode())
        said = {"the launch folder's": _says_it_ran(planted / "node.cmd"),
                "PATH's": _says_it_ran(nodejs / "node.cmd")}
        monkeypatch.setenv("PATH", os.pathsep.join(
            [str(scripts), str(nodejs), os.environ["PATH"]]))
        program_lookup.keep_current_folder_out()

        def run(env):
            async def connect():
                cfg = ServerConfig(name="demo", tier="user", path="mcp.json",
                                   transport="stdio", command="demo-server",
                                   env=env)
                client = mcp_client_module.MCPClient({})
                async with client._transport_for(cfg):
                    deadline = time.monotonic() + 30
                    while (time.monotonic() < deadline
                           and not any(p.exists() for p in said.values())):
                        await asyncio.sleep(0.05)
            asyncio.run(connect())
            return [who for who, path in said.items() if path.exists()]
        return run

    def test_the_server_finds_the_one_on_path(self, start):
        assert start({"PORT": "1"}) == ["PATH's"]

    def test_its_entry_can_turn_that_off(self, start):
        """The owner's choice, and the control: the same start, with the
        variable taken out, runs the launch folder's copy."""
        assert start({VARIABLE: ""}) == ["the launch folder's"]

    def test_the_servers_own_command_is_not_the_launch_folders(
            self, start, planted):
        """The SDK asks `shutil.which` for it: BN6's half on Python 3.11."""
        _says_it_ran(planted / "demo-server.cmd")
        assert start({}) == ["PATH's"]


def _as_windows(monkeypatch, call):
    """*call*'s answer with `os.name` saying Windows for that call alone."""
    with monkeypatch.context() as patched:
        patched.setattr(os, "name", "nt")
        return call()


class TestTheEnvironmentAServerIsGiven:

    def _given(self, monkeypatch, env):
        return _as_windows(monkeypatch, lambda: program_lookup.server_env(env))

    def test_the_variable_is_added_beside_what_the_entry_says(
            self, monkeypatch):
        entry = {"TOKEN": "t"}
        assert self._given(monkeypatch, entry) == {"TOKEN": "t", VARIABLE: "1"}
        assert self._given(monkeypatch, {}) == {VARIABLE: "1"}
        assert entry == {"TOKEN": "t"}, "the entry itself was changed"

    @pytest.mark.parametrize("name", [VARIABLE, VARIABLE.lower()])
    def test_an_entry_that_names_it_has_the_last_word(self, monkeypatch, name):
        assert self._given(monkeypatch, {name: "0"}) == {name: "0"}
        assert self._given(monkeypatch, {name: "", "A": "b"}) == {"A": "b"}

    def test_two_spellings_take_it_out_only_when_both_are_empty(
            self, monkeypatch):
        """Windows reads them as one name, so one that is set keeps it set."""
        both = {VARIABLE: "1", VARIABLE.lower(): ""}
        assert self._given(monkeypatch, both) == both
        assert self._given(monkeypatch, dict.fromkeys(both, "")) == {}

    def test_an_entry_that_is_not_an_object_is_the_sdks_to_refuse(
            self, monkeypatch):
        assert self._given(monkeypatch, ["A=b"]) == ["A=b"]

    @pytest.mark.skipif(os.name == "nt", reason="the POSIX half")
    def test_elsewhere_it_is_the_entry_as_written(self):
        assert program_lookup.server_env({"A": "b"}) == {"A": "b"}
        assert program_lookup.server_env({VARIABLE: ""}) == {VARIABLE: ""}

    def test_the_client_starts_a_server_with_it(self, monkeypatch):
        """Every system: the wiring, without starting anything."""
        started = []
        monkeypatch.setattr(mcp_client_module, "stdio_client", started.append)
        cfg = ServerConfig(name="demo", tier="user", path="mcp.json",
                           transport="stdio", command="demo-server")
        client = mcp_client_module.MCPClient({})
        _as_windows(monkeypatch, lambda: client._transport_for(cfg))
        assert started[0].env == {VARIABLE: "1"}


def test_the_isolated_child_sets_it_before_the_tools_module(monkeypatch):
    """BN6. The child is a process of its own, and pypdf asks for a program
    as it is imported."""
    order = []
    monkeypatch.setattr(program_lookup, "keep_current_folder_out",
                        lambda: order.append("lookup"))
    monkeypatch.setattr(
        importlib, "import_module",
        lambda name: order.append(name) or types.SimpleNamespace(
            run=lambda params: {}))
    monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps(
        {"module": "the tool", "function": "run", "params": {}})))
    assert isolation._child_main() == 0
    assert order == ["lookup", "the tool"]


class TestTheInstallersLookup:
    """BN8. `scripts/install.py` runs on its own, from any folder, so it
    holds its own copy of BN6's rule."""

    @pytest.fixture(autouse=True)
    def on_windows_with_311(self, two_folders, monkeypatch):
        monkeypatch.setattr(install, "_is_windows", lambda: True)
        monkeypatch.setattr(shutil, "which", _which_311)

    def test_the_current_folder_is_never_the_answer(self, two_folders):
        assert install.find_program("both") == str(two_folders / "both")
        assert install.find_program("here") is None

    def test_nor_on_a_path_it_is_given(self, two_folders, monkeypatch):
        monkeypatch.setenv("PATH", "")
        path = str(two_folders)
        assert install.find_program("both", path) == str(two_folders / "both")
        assert install.find_program("here", path) is None
        assert install.find_program("here") is None

    def test_its_own_command_is_looked_up_through_it(self, two_folders):
        """A `venastine` in the folder the installer is run from is not one
        that comes first on PATH, and the notes said it was."""
        for folder in (Path.cwd(), two_folders):
            (folder / "venastine").write_text("", encoding="utf-8")
        assert install.put_on_path(
            two_folders, two_folders / "venastine", modify=False) == (True, [])

    def test_elsewhere_the_lookup_is_the_standard_one(self, monkeypatch):
        monkeypatch.setattr(install, "_is_windows", lambda: False)
        assert install.find_program("both") == _which_311("both")

    def test_uv_is_looked_up_through_it(self, two_folders, monkeypatch):
        chosen = []
        monkeypatch.setattr(install, "install",
                            lambda *args, uv, **kwargs: chosen.append(uv))
        for folder in (Path.cwd(), two_folders):
            (folder / "uv").write_text("", encoding="utf-8")
        assert install.main([]) == 0
        assert chosen == [str(two_folders / "uv")]


def _scratch_env(tmp_path) -> dict:
    """An environment for a child that imports the harness: HOME and the
    provider file in the scratch folder, and the variable unset.

    Compared upper-cased, because on Windows `os.environ` holds its keys
    that way: once anything in this process has imported main.py, the key
    here is NODEFAULTCURRENTDIRECTORYINEXEPATH, and the child would inherit
    the very value the test is about."""
    home = tmp_path / "home"
    home.mkdir()
    providers = tmp_path / "throwaway-providers.json"
    providers.write_text("{}", encoding="utf-8")
    env = {k: v for k, v in os.environ.items()
           if k.upper() != VARIABLE.upper()
           and not k.upper().startswith("VENASTINE_")}
    # A redirected HOME moves the user site, where some machines keep the
    # harness's dependencies; the child keeps reading this one.
    env.setdefault("PYTHONUSERBASE", site.getuserbase())
    env.update(HOME=str(home), USERPROFILE=str(home),
               AGENT_PROVIDERS_FILE=str(providers),
               APP_DB_PATH=str(home / "app.db"),
               AGENT_LOG_FILE=str(home / "app.log"))
    return env


_IMPORT_MAIN = """
import json, os, shutil, sys
VARIABLE = {variable!r}
starts = []
def hook(event, args):
    if event == "subprocess.Popen":
        starts.append([str(args[1])[:80], os.environ.get(VARIABLE)])
sys.addaudithook(hook)
sys.path.insert(0, {repo!r})
import main
print("RECORD" + json.dumps({{"starts": starts, "after": os.environ.get(VARIABLE),
                             "found": shutil.which("whoami"),
                             "path": os.environ["PATH"]}}))
"""


class TestTheHarnessSetsItFirst:

    def test_before_importing_main_starts_any_program(self, tmp_path):
        """BN1. Importing main.py starts programs (the shell probe), so the
        variable must be there before its imports, not set in main()."""
        launch = tmp_path / "launch"
        launch.mkdir()
        if os.name == "nt":
            shutil.copyfile(_hostname_exe(), launch / "whoami.exe")
        script = _IMPORT_MAIN.format(variable=VARIABLE, repo=str(REPO))
        env = _scratch_env(tmp_path)
        full = program_lookup.full_paths(env["PATH"], os.name == "nt")
        env["PATH"] = os.pathsep.join(["", os.curdir, "bin", full])
        result = subprocess.run(  # nosec B603 - this interpreter, a fixed script
            [sys.executable, "-c", script], cwd=launch,
            env=env, capture_output=True, text=True,
            timeout=300)
        lines = [line for line in result.stdout.splitlines()
                 if line.startswith("RECORD")]
        assert lines, result.stdout + result.stderr
        record = json.loads(lines[-1][len("RECORD"):])
        assert record["path"] == full  # BN10
        if os.name == "nt":
            assert record["starts"], "nothing was started at import to check"
            assert [value for _, value in record["starts"]] == \
                ["1"] * len(record["starts"]), record["starts"]
            assert record["after"] == "1"
            # BN6: on Python 3.11 as well, a lookup answers from PATH.
            assert os.path.isabs(record["found"]), record["found"]
        else:
            assert record["after"] is None


_SPAWN_RECORDER = """
import cp from 'node:child_process';
import fs from 'node:fs';
import { syncBuiltinESMExports } from 'node:module';
cp.spawnSync = (cmd) => {
  fs.writeFileSync(process.env.LOOKUP_RECORD, JSON.stringify({
    cmd, value: process.env.NoDefaultCurrentDirectoryInExePath ?? null,
    path: process.env.PATH ?? null }));
  process.exit(0);
};
syncBuiltinESMExports();
"""


def _launchers_first_start(tmp_path, path=None) -> dict:
    """What the npm launcher's first start is and the environment it has,
    started with PATH as *path*."""
    node = shutil.which("node")
    if node is None:
        pytest.skip("node is not on PATH")
    recorder = tmp_path / "recorder.mjs"
    recorder.write_text(_SPAWN_RECORDER, encoding="utf-8")
    record = tmp_path / "record.json"
    launch = tmp_path / "launch"
    launch.mkdir()
    env = _scratch_env(tmp_path)
    env["LOOKUP_RECORD"] = str(record)
    if path is not None:
        env["PATH"] = path
    result = subprocess.run(  # nosec B603 - node and the repo's launcher
        [node, "--import", recorder.as_uri(),
         str(REPO / "bin" / "venastine.mjs"), "--venastine-doctor"],
        cwd=launch, env=env, capture_output=True, text=True, timeout=120)
    assert record.exists(), result.stdout + result.stderr
    return json.loads(record.read_text(encoding="utf-8"))


@pytest.mark.parametrize("path", [
    os.pathsep.join(_WINDOWS_PATHS if os.name == "nt" else _POSIX_PATHS),
    os.pathsep.join(["", os.curdir, "bin"])], ids=["mixed", "nothing left"])
def test_the_npm_launcher_holds_path_to_the_same_rule(tmp_path, path):
    """BN10, in JavaScript: the first program it looks up is Python."""
    kept = program_lookup.full_paths(path, os.name == "nt")
    assert _launchers_first_start(tmp_path, path)["path"] == (kept or None)


def test_the_npm_launcher_sets_it_before_it_looks_for_python(tmp_path):
    """BN2. The launcher's first start is a bare `py` or `python3` from the
    launch folder; a preloaded module records the variable at that moment."""
    seen = _launchers_first_start(tmp_path)
    assert not os.path.isabs(seen["cmd"]), seen
    assert seen["value"] == ("1" if os.name == "nt" else None)
