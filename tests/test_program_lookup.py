"""ROADMAP_v3 §146 (BN1-BN5), batch 334: on Windows, a program named without
a folder is never found in the current folder.

Windows' CreateProcess and Python's `shutil.which` both look in the current
folder before PATH unless `NoDefaultCurrentDirectoryInExePath` is in the
environment, and the harness's current folder is the launch folder, which is
the workspace by default. These tests plant a program in a scratch launch
folder (a copy of `hostname.exe` named `whoami.exe`, so which one ran is in
its output), and check that the harness and the npm launcher set the
variable before the first program either of them starts.
"""

import json
import os
import shutil
import site
import socket
import subprocess  # nosec B404 - the tests start the programs under test
import sys
from pathlib import Path

import pytest

from security import program_lookup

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
    later test. Setting it first through monkeypatch records the original."""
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
    assert program_lookup.keep_current_folder_out() is False
    assert VARIABLE not in os.environ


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
import json, os, sys
VARIABLE = {variable!r}
starts = []
def hook(event, args):
    if event == "subprocess.Popen":
        starts.append([str(args[1])[:80], os.environ.get(VARIABLE)])
sys.addaudithook(hook)
sys.path.insert(0, {repo!r})
import main
print("RECORD" + json.dumps({{"starts": starts, "after": os.environ.get(VARIABLE)}}))
"""


class TestTheHarnessSetsItFirst:

    def test_before_importing_main_starts_any_program(self, tmp_path):
        """BN1. Importing main.py starts programs (the shell probe), so the
        variable must be there before its imports, not set in main()."""
        launch = tmp_path / "launch"
        launch.mkdir()
        script = _IMPORT_MAIN.format(variable=VARIABLE, repo=str(REPO))
        result = subprocess.run(  # nosec B603 - this interpreter, a fixed script
            [sys.executable, "-c", script], cwd=launch,
            env=_scratch_env(tmp_path), capture_output=True, text=True,
            timeout=300)
        lines = [line for line in result.stdout.splitlines()
                 if line.startswith("RECORD")]
        assert lines, result.stdout + result.stderr
        record = json.loads(lines[-1][len("RECORD"):])
        if os.name == "nt":
            assert record["starts"], "nothing was started at import to check"
            assert [value for _, value in record["starts"]] == \
                ["1"] * len(record["starts"]), record["starts"]
            assert record["after"] == "1"
        else:
            assert record["after"] is None


_SPAWN_RECORDER = """
import cp from 'node:child_process';
import fs from 'node:fs';
import { syncBuiltinESMExports } from 'node:module';
cp.spawnSync = (cmd) => {
  fs.writeFileSync(process.env.LOOKUP_RECORD, JSON.stringify({
    cmd, value: process.env.NoDefaultCurrentDirectoryInExePath ?? null }));
  process.exit(0);
};
syncBuiltinESMExports();
"""


def test_the_npm_launcher_sets_it_before_it_looks_for_python(tmp_path):
    """BN2. The launcher's first start is a bare `py` or `python3` from the
    launch folder; a preloaded module records the variable at that moment."""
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
    result = subprocess.run(  # nosec B603 - node and the repo's launcher
        [node, "--import", recorder.as_uri(),
         str(REPO / "bin" / "venastine.mjs"), "--venastine-doctor"],
        cwd=launch, env=env, capture_output=True, text=True, timeout=120)
    assert record.exists(), result.stdout + result.stderr
    seen = json.loads(record.read_text(encoding="utf-8"))
    assert not os.path.isabs(seen["cmd"]), seen
    assert seen["value"] == ("1" if os.name == "nt" else None)
