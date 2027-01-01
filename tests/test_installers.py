"""GitHub installation without network/pip; real filesystem swaps and launcher.

See tests/BREAKING_CHANGES.md. Failure tests keep the old executable app alive;
the launcher test uses a real child to observe argv, cwd, and environment.
"""

import contextlib
import hashlib
import importlib.util
import io
import json
import os
import re
import shutil
import stat
import subprocess  # nosec B404 - real local launcher fixture, no network or shell
import sys
import time
import zipfile
from pathlib import Path

import pytest

from scripts import install

REPO = Path(__file__).resolve().parent.parent


def source_zip(version="1.2.3", extra=()):
    data = io.BytesIO()
    with zipfile.ZipFile(data, "w") as archive:
        for name, content in {
            "main.py": "", "requirements.txt": "", "config_update.py": "",
            "config.yaml": "original: true\n", "package.json": json.dumps({"version": version}),
            "bin/venastine.py": (REPO / "bin/venastine.py").read_text(encoding="utf-8"),
        }.items():
            archive.writestr("source/" + name, content)
        for name, content in extra:
            entry = zipfile.ZipInfo(name)
            entry.filename = name  # keep hostile raw spelling on Windows too
            archive.writestr(entry, content)
    return data.getvalue()


@pytest.fixture
def offline(monkeypatch, tmp_path):
    calls = []
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path / "home"))
    monkeypatch.setattr(install, "resolve_ref", lambda ref: "a" * 40)
    monkeypatch.setattr(install, "request", lambda url: io.BytesIO(source_zip()))
    def run(argv, **kwargs):
        calls.append(argv)
        if argv[1:3] == ["-m", "venv"]:
            runtime = Path(argv[3])
            executable = runtime / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
            executable.parent.mkdir(parents=True)
            executable.write_text("fake interpreter", encoding="utf-8")
    monkeypatch.setattr(install, "run", run)
    return calls


def test_install_and_update_keep_the_old_tree_and_mirror_before_replacing(tmp_path, offline):
    root, commands = tmp_path / "install with spaces", tmp_path / "commands"
    install.install("main", root, commands)
    live = root / "app"
    (live / "config.yaml").write_text("my edit\n", encoding="utf-8")
    first_python = json.loads((live / install.RUNTIME).read_text())["python"]
    assert Path(first_python).is_relative_to(Path.home() / ".config/venastine/runtime")
    offline.clear()
    install.install("feature/stack", root, commands)
    backups = list(root.glob("previous-*"))
    assert len(backups) == 1
    assert (backups[0] / "config.yaml").read_text() == "my edit\n"
    assert Path(first_python).exists()
    history = [call for call in offline if "config_update.py" in str(call)]
    assert history == [[first_python, str(live / "config_update.py"), "--mirror"],
                       [json.loads((live / install.RUNTIME).read_text())["python"], str(live / "config_update.py")]]
    assert not (root / ".install.lock").exists()


def test_pip_failure_leaves_active_source_and_command_unchanged(tmp_path, offline, monkeypatch):
    root, commands = tmp_path / "install", tmp_path / "commands"
    install.install("main", root, commands)
    command = next(commands.iterdir())
    before = command.read_bytes()
    (root / "app" / "config.yaml").write_text("my settings", encoding="utf-8")
    previous_run = install.run
    def fail_pip(argv, **kwargs):
        if argv[1:3] == ["-m", "pip"]:
            raise subprocess.CalledProcessError(23, argv)
        previous_run(argv, **kwargs)
    monkeypatch.setattr(install, "run", fail_pip)
    with pytest.raises(subprocess.CalledProcessError):
        install.install("main", root, commands)
    assert (root / "app" / "config.yaml").read_text() == "my settings"
    assert command.read_bytes() == before
    assert not list(root.glob("previous-*"))
    assert not (root / ".install.lock").exists()


def test_command_write_failure_rolls_back_source_and_command(tmp_path, offline, monkeypatch):
    root, commands = tmp_path / "install", tmp_path / "commands"
    install.install("main", root, commands)
    command = next(commands.iterdir())
    before = command.read_bytes()
    (root / "app" / "config.yaml").write_text("saved", encoding="utf-8")
    original = Path.write_text
    def fail_command(path, *args, **kwargs):
        if path == command:
            raise PermissionError("command busy")
        return original(path, *args, **kwargs)
    monkeypatch.setattr(Path, "write_text", fail_command)
    with pytest.raises(PermissionError):
        install.install("main", root, commands)
    assert (root / "app" / "config.yaml").read_text() == "saved"
    assert command.read_bytes() == before


@pytest.mark.parametrize("conflict", ["directory", "command", "other-install", "lock"])
def test_existing_user_content_and_install_locks_are_respected(tmp_path, offline, conflict):
    root, commands = tmp_path / "install", tmp_path / "commands"
    if conflict == "directory":
        root.mkdir()
        (root / "important.txt").write_text("keep", encoding="utf-8")
    else:
        commands.mkdir()
        if conflict == "lock":
            root.mkdir()
            install.write_json(root / install.MARKER, {"owner": install.OWNER})
            (root / ".install.lock").write_text("another installer", encoding="utf-8")
        else:
            command = commands / ("venastine.cmd" if os.name == "nt" else "venastine")
            command.write_text("another tool" if conflict == "command" else install.launcher_text(Path(sys.executable), tmp_path / "other"), encoding="utf-8")
    with pytest.raises((ValueError, FileExistsError)):
        install.install("main", root, commands)
    assert offline == []
    if conflict == "directory":
        assert (root / "important.txt").read_text() == "keep"
    if conflict == "lock":
        assert (root / ".install.lock").read_text() == "another installer"


@pytest.mark.parametrize("name", ["source/../../escape", "/absolute", "source/x\\evil", "source/x:stream", "second/file", "source/main.py"])
def test_archive_cannot_escape_or_overwrite_a_file(tmp_path, name):
    with pytest.raises(ValueError):
        install.unpack(io.BytesIO(source_zip(extra=[(name, "bad") ])), tmp_path / "app")
    assert not (tmp_path.parent / "escape").exists()


def test_archive_rejects_symlinks(tmp_path):
    data = io.BytesIO(source_zip())
    with zipfile.ZipFile(data, "a") as archive:
        link = zipfile.ZipInfo("source/link")
        link.create_system = 3
        link.external_attr = (stat.S_IFLNK | 0o777) << 16
        archive.writestr(link, "../../outside")
    with pytest.raises(ValueError, match="link"):
        install.unpack(io.BytesIO(data.getvalue()), tmp_path)


def test_ref_is_encoded_and_archive_uses_returned_commit(monkeypatch):
    urls = []
    def response(url):
        urls.append(url)
        return io.BytesIO(json.dumps({"sha": "b" * 40}).encode())
    monkeypatch.setattr(install, "request", response)
    assert install.resolve_ref("feature/a?b#c") == "b" * 40
    assert urls == [f"https://api.github.com/repos/{install.REPOSITORY}/commits/feature%2Fa%3Fb%23c"]
    assert install.resolve_ref("A" * 40) == "a" * 40
    assert len(urls) == 1


def test_launcher_forwards_arguments_cwd_environment_and_exit_status(tmp_path):
    root, project = tmp_path / "app with spaces", tmp_path / "my project"
    (root / "bin").mkdir(parents=True)
    project.mkdir()
    shutil.copyfile(REPO / "bin/venastine.py", root / "bin/venastine.py")
    install.write_json(root / install.RUNTIME, {"python": sys.executable, "commit": "a" * 40})
    (root / "main.py").write_text(
        "import os, sys, json\nfrom pathlib import Path\n"
        "Path('observed.json').write_text(json.dumps({'cwd': os.getcwd(), 'args': sys.argv[1:], 'env': dict(os.environ)}))\n"
        "sys.exit(7)\n", encoding="utf-8")
    (root / "config_update.py").write_text(
        "import sys\nfrom pathlib import Path\n"
        "with Path('config-calls').open('a') as f: f.write(repr(sys.argv[1:]) + '\\n')\n", encoding="utf-8")
    env = dict(os.environ, AGENT_WORKSPACE=str(project), PYTHONPATH="kept", APP_DB_PATH="explicit.db", AGENT_LOG_FILE="explicit.log")
    args = ["--tui", "a b", "literal;$()"]
    result = subprocess.run(  # nosec B603 - local launcher and fixture child, no shell or network
        [sys.executable, str(root / "bin/venastine.py"), *args], cwd=project, env=env, capture_output=True, text=True, timeout=30)
    assert result.returncode == 7, result.stderr
    observed = json.loads((project / "observed.json").read_text())
    assert observed["cwd"] == str(project)
    assert observed["args"] == args
    for name in ("AGENT_WORKSPACE", "PYTHONPATH", "APP_DB_PATH", "AGENT_LOG_FILE"):
        assert observed["env"][name] == env[name]
    assert (root / "config-calls").read_text().splitlines() == ["[]", "['--mirror']"]


def test_launcher_defaults_match_npm_and_local_files_win(tmp_path):
    spec = importlib.util.spec_from_file_location("github_launcher", REPO / "bin/venastine.py")
    launcher = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(launcher)
    home, project = tmp_path / "home", tmp_path / "project"
    shared = home / ".config/venastine"
    shared.mkdir(parents=True)
    project.mkdir()
    (shared / "providers.json").write_text("{}", encoding="utf-8")
    env = launcher.child_env(project, home, {})
    # ROADMAP_v3 §124 (KS3): a shared providers.json is IMPORTED by the
    # harness now, never named -- naming it would keep the keys in plaintext.
    assert env == {"APP_DB_PATH": str(shared / "app.db"), "AGENT_LOG_FILE": str(shared / "logs/app.log")}
    (project / "providers.json").touch()
    (project / "app.db").touch()
    assert launcher.child_env(project, home, {}) == {}


def test_windows_shim_quotes_spaces_and_escapes_percent_paths():
    result = install.launcher_text(Path("C:/my python/python.exe"), Path("C:/100%/app"), windows=True)
    assert '"C:/my python/python.exe"' in result.replace("\\", "/")
    assert "100%%" in result
    assert result.endswith('" %*\n')


# Batch 206: the command's directory goes on PATH, as npm's global bin already
# is. Nothing below touches the real registry or a real startup file.

class FakeRegistry:
    """winreg's surface that add_to_windows_path uses, held in a dict."""
    HKEY_CURRENT_USER, KEY_QUERY_VALUE, KEY_SET_VALUE = "HKCU", 1, 2
    REG_SZ, REG_EXPAND_SZ = 1, 2

    def __init__(self, value=None, kind=2):
        self.values = {} if value is None else {"Path": (value, kind)}
        self.opened = []

    def CreateKeyEx(self, root, sub_key, reserved, access):
        self.opened.append((root, sub_key))
        return contextlib.nullcontext(self)

    def QueryValueEx(self, key, name):
        if name not in self.values:
            raise FileNotFoundError(name)
        return self.values[name]

    def SetValueEx(self, key, name, reserved, kind, value):
        self.values[name] = (value, kind)


def test_each_shell_gets_its_own_startup_file(tmp_path):
    home = tmp_path / "home"
    def files(shell, platform="linux", environ=None):
        return install.shell_files(shell, home, platform, environ or {})
    assert files("/bin/zsh") == [home / ".zshrc"]
    assert files("/bin/zsh", environ={"ZDOTDIR": str(tmp_path / "z")}) == [tmp_path / "z" / ".zshrc"]
    assert files("/usr/bin/fish") == [home / ".config" / "fish" / "conf.d" / "venastine.fish"]
    assert files("/bin/bash") == [home / ".bashrc"]
    # macOS starts login shells; a missing .bash_profile is never created,
    # because its existence would make bash skip the user's .profile.
    assert files("/bin/bash", "darwin") == [home / ".bashrc", home / ".profile"]
    home.mkdir()
    (home / ".bash_profile").touch()
    assert files("/bin/bash", "darwin") == [home / ".bashrc", home / ".bash_profile"]
    assert files("/bin/ksh") == files("") == [home / ".profile"]


def test_the_block_is_written_once_and_moves_with_the_directory(tmp_path):
    rc = tmp_path / ".zshrc"
    rc.write_text("alias ll='ls -l'", encoding="utf-8")
    assert install.add_to_shell_path(tmp_path / "bin one", [rc]) == [rc]
    assert install.add_to_shell_path(tmp_path / "bin one", [rc]) == []
    assert install.add_to_shell_path(tmp_path / "bin two", [rc]) == [rc]
    text = rc.read_text(encoding="utf-8")
    assert text.startswith("alias ll='ls -l'\n\n" + install.BLOCK_START)
    assert text.count(install.BLOCK_START) == 1 and text.endswith(install.BLOCK_END + "\n")
    assert "bin two" in text and "bin one" not in text


def test_a_fish_block_quotes_the_directory_the_fish_way(tmp_path):
    block = install.path_block("/a b/it's", fish=True)
    assert "if not contains -- '/a b/it\\'s' $PATH" in block
    assert "set -gx PATH '/a b/it\\'s' $PATH" in block
    with pytest.raises(ValueError):
        install.path_block("/a\nb")


@pytest.mark.skipif(os.name == "nt" or not shutil.which("sh"), reason="needs a POSIX sh")
def test_a_real_sh_puts_the_directory_first_and_only_once(tmp_path):
    directory = tmp_path / "my bin's dir"
    rc = tmp_path / "profile"
    install.add_to_shell_path(directory, [rc])
    result = subprocess.run(  # nosec B603 - a local sh reading the block twice, no network
        [shutil.which("sh"), "-c", '. "$1"; . "$1"; printf %s "$PATH"', "sh", str(rc)],
        env={"PATH": "/usr/bin:/bin"}, capture_output=True, text=True, timeout=30)
    assert result.stdout == f"{directory}:/usr/bin:/bin", result.stderr


def test_the_windows_user_path_gains_the_directory_once_keeping_its_type(tmp_path):
    announced = []
    registry = FakeRegistry("%USERPROFILE%\\tools;C:\\bin;", FakeRegistry.REG_EXPAND_SZ)
    directory = tmp_path / "commands"
    assert install.add_to_windows_path(directory, registry, lambda: announced.append(1))
    assert registry.values["Path"] == (f"%USERPROFILE%\\tools;C:\\bin;{directory}",
                                       FakeRegistry.REG_EXPAND_SZ)
    assert registry.opened == [("HKCU", "Environment")]
    assert not install.add_to_windows_path(directory, registry, lambda: announced.append(1))
    assert announced == [1]


def test_a_missing_user_path_is_created_and_a_non_text_one_is_left_alone(tmp_path):
    registry = FakeRegistry()
    assert install.add_to_windows_path(tmp_path, registry, lambda: None)
    assert registry.values["Path"] == (str(tmp_path), FakeRegistry.REG_EXPAND_SZ)
    odd = FakeRegistry(b"binary", kind=3)
    with pytest.raises(ValueError):
        install.add_to_windows_path(tmp_path, odd, lambda: None)
    assert odd.values["Path"] == (b"binary", 3)


@pytest.mark.skipif(os.name != "nt", reason="Windows spells one directory several ways")
def test_a_windows_entry_matches_however_it_is_spelled(tmp_path, monkeypatch):
    monkeypatch.setenv("VENASTINE_TEST_ROOT", str(tmp_path))
    registry = FakeRegistry("C:\\bin;%VENASTINE_TEST_ROOT%\\COMMANDS\\")
    assert not install.add_to_windows_path(tmp_path / "commands", registry, pytest.fail)


@pytest.fixture
def path_writes(monkeypatch):
    """Record what install() would add to PATH instead of adding it."""
    added = []
    monkeypatch.setattr(install, "add_to_windows_path", lambda directory: added.append(directory) or True)
    monkeypatch.setattr(install, "add_to_shell_path", lambda directory, files: added.append(directory) or files)
    monkeypatch.setenv("SHELL", "/bin/zsh")
    return added


def test_install_puts_the_command_on_path_only_where_it_is_missing(tmp_path, offline, path_writes, monkeypatch, capsys):
    root, commands = tmp_path / "install", tmp_path / "commands"
    monkeypatch.setenv("PATH", str(tmp_path / "elsewhere"))
    install.install("main", root, commands)  # the function's default leaves PATH alone
    assert path_writes == []
    assert f"Add {commands.resolve()} to your user PATH" in capsys.readouterr().out
    install.install("main", root, commands, modify_path=True)
    assert path_writes == [commands.resolve()]
    out = capsys.readouterr().out
    where = "your user PATH" if os.name == "nt" else "PATH in "
    assert f"Added {commands.resolve()} to {where}" in out and out.endswith("\n  venastine --tui\n")
    monkeypatch.setenv("PATH", str(commands))
    install.install("main", root, commands, modify_path=True)
    assert path_writes == [commands.resolve()]
    assert capsys.readouterr().out.endswith("\n  venastine --tui\n")


def test_a_version_with_the_setup_says_that_the_first_launch_opens_it(tmp_path, offline, monkeypatch, capsys):
    """ROADMAP_v4 §178. An older ref has none, and its closing lines say nothing of one."""
    says = "the first launch opens a short setup"
    install.install("main", tmp_path / "old", tmp_path / "commands")
    assert says not in capsys.readouterr().out
    archive = io.BytesIO(source_zip())
    with zipfile.ZipFile(archive, "a") as opened:
        opened.writestr(opened.namelist()[0].split("/")[0] + "/core/setup.py", "")
    monkeypatch.setattr(install, "request", lambda url: io.BytesIO(archive.getvalue()))
    install.install("main", tmp_path / "new", tmp_path / "other commands")
    assert says in capsys.readouterr().out


def test_another_venastine_earlier_on_path_is_named_and_not_assumed(tmp_path, offline, path_writes, monkeypatch, capsys):
    root, commands, other = tmp_path / "install", tmp_path / "commands", tmp_path / "npm"
    other.mkdir()
    name = "venastine.cmd" if os.name == "nt" else "venastine"
    (other / name).write_text("another tool", encoding="utf-8")
    (other / name).chmod(0o755)
    monkeypatch.setenv("PATH", os.pathsep.join([str(other), str(commands)]))
    install.install("main", root, commands, modify_path=True)
    out = capsys.readouterr().out
    assert path_writes == []
    assert f"Another 'venastine' comes first on PATH: {other}" in out
    assert out.endswith(f"\n  {commands.resolve() / name} --tui\n")


def test_the_opt_out_comes_from_the_flag_or_the_environment(monkeypatch):
    seen = []
    monkeypatch.setattr(install, "install", lambda ref, root, bin_dir, modify_path, uv, bench: seen.append(modify_path))
    monkeypatch.delenv(install.NO_MODIFY_PATH, raising=False)
    install.main([])
    install.main(["--no-modify-path"])
    monkeypatch.setenv(install.NO_MODIFY_PATH, "1")
    install.main([])
    monkeypatch.setenv(install.NO_MODIFY_PATH, "0")
    install.main([])
    assert seen == [True, False, False, True]


# ROADMAP_v3 §93 (batch 241): uv builds the runtime when it is on PATH. Like
# PATH, install() takes uv from main() and never looks for it, so nothing
# above can reach a real uv.

def tiny_wheel(directory, name="tinypkg", version="1.0"):
    """A real pure-Python wheel, so pip and uv can both install offline."""
    import base64
    import hashlib
    directory.mkdir(parents=True, exist_ok=True)
    dist = f"{name}-{version}.dist-info"
    files = {
        f"{name}/__init__.py": "VALUE = 41\n",
        f"{dist}/METADATA": f"Metadata-Version: 2.1\nName: {name}\nVersion: {version}\n",
        f"{dist}/WHEEL": "Wheel-Version: 1.0\nGenerator: venastine-tests\nRoot-Is-Purelib: true\nTag: py3-none-any\n",
    }
    record = []
    for path, text in files.items():
        digest = base64.urlsafe_b64encode(hashlib.sha256(text.encode()).digest()).rstrip(b"=").decode()
        record.append(f"{path},sha256={digest},{len(text.encode())}")
    files[f"{dist}/RECORD"] = "\n".join([*record, f"{dist}/RECORD,,"]) + "\n"
    wheel = directory / f"{name}-{version}-py3-none-any.whl"
    with zipfile.ZipFile(wheel, "w") as archive:
        for path, text in files.items():
            archive.writestr(path, text)
    return wheel


def offline_requirements(directory):
    """A requirements.txt naming only the tiny wheel, found without an index."""
    tiny_wheel(directory / "wheels")
    requirements = directory / "requirements.txt"
    requirements.write_text(f"--no-index\n--find-links {(directory / 'wheels').as_uri()}\ntinypkg==1.0\n",
                            encoding="utf-8")
    return requirements


def installed_module(runtime):
    """tinypkg's installed __init__.py, found without importing it."""
    return next(runtime.glob("**/site-packages/tinypkg/__init__.py"))


class TestUvBuildsTheRuntime:
    """UV3-UV5. Against the fake `run`: what install() asks uv and pip to do."""

    @pytest.fixture
    def recorded(self, offline, monkeypatch):
        calls = []
        fake = install.run
        def run(argv, **kwargs):
            calls.append((argv, kwargs))
            fake(argv, **kwargs)
        monkeypatch.setattr(install, "run", run)
        return calls

    def test_uv_copies_and_compiles_from_the_download_directory(self, tmp_path, recorded, capsys):
        root = tmp_path / "install"
        install.install("main", root, tmp_path / "commands", uv="/opt/uv/bin/uv")
        record = json.loads((root / "app" / install.RUNTIME).read_text())
        [(argv, kwargs)] = [(argv, kwargs) for argv, kwargs in recorded if argv[0] == "/opt/uv/bin/uv"]
        assert argv[:-1] == ["/opt/uv/bin/uv", "pip", "install", "--link-mode", "copy", "--compile-bytecode",
                             "--python", record["python"], "-r"]
        download = Path(kwargs["cwd"])
        assert download.parent == root.resolve() and download.name.startswith("download-")
        assert Path(argv[-1]) == download / "app" / "requirements.txt"
        assert not [argv for argv, _ in recorded if argv[1:3] == ["-m", "pip"]]
        assert record["installer"] == "uv"
        assert "in an isolated environment with uv..." in capsys.readouterr().out

    @pytest.mark.parametrize("failure", [subprocess.CalledProcessError(2, ["uv"]), FileNotFoundError("uv")],
                             ids=["uv exits non-zero", "uv cannot start"])
    def test_a_failing_uv_costs_a_fresh_venv_and_a_pip_install(self, tmp_path, recorded, monkeypatch, capsys, failure):
        root = tmp_path / "install"
        previous = install.run
        def run(argv, **kwargs):
            if argv[0] == "uv":
                runtime = Path(argv[argv.index("--python") + 1]).parent.parent
                (runtime / "half-built").write_text("left by uv", encoding="utf-8")
                raise failure
            previous(argv, **kwargs)
        monkeypatch.setattr(install, "run", run)
        install.install("main", root, tmp_path / "commands", uv="uv")
        record = json.loads((root / "app" / install.RUNTIME).read_text())
        runtime = Path(record["python"]).parent.parent
        assert not (runtime / "half-built").exists()
        venvs = [argv for argv, _ in recorded if argv[1:3] == ["-m", "venv"]]
        assert venvs == [[sys.executable, "-m", "venv", str(runtime)]] * 2
        [pip] = [argv for argv, _ in recorded if argv[1:3] == ["-m", "pip"]]
        assert pip[0] == record["python"]
        assert record["installer"] == "pip"
        assert "uv could not install them" in capsys.readouterr().out

    def test_without_uv_pip_installs_as_it_always_has(self, tmp_path, recorded, capsys):
        root = tmp_path / "install"
        install.install("main", root, tmp_path / "commands")
        assert [argv[1:4] for argv, _ in recorded if argv[1:3] == ["-m", "pip"]] == [["-m", "pip", "install"]]
        assert json.loads((root / "app" / install.RUNTIME).read_text())["installer"] == "pip"
        assert "in an isolated environment..." in capsys.readouterr().out

    def test_when_pip_fails_too_the_active_install_is_untouched(self, tmp_path, offline, monkeypatch):
        root, commands = tmp_path / "install", tmp_path / "commands"
        install.install("main", root, commands)
        (root / "app" / "config.yaml").write_text("my settings", encoding="utf-8")
        before = next(commands.iterdir()).read_bytes()
        previous = install.run
        def run(argv, **kwargs):
            if argv[0] == "uv" or argv[1:3] == ["-m", "pip"]:
                raise subprocess.CalledProcessError(1, argv)
            previous(argv, **kwargs)
        monkeypatch.setattr(install, "run", run)
        with pytest.raises(subprocess.CalledProcessError):
            install.install("main", root, commands, uv="uv")
        assert (root / "app" / "config.yaml").read_text() == "my settings"
        assert next(commands.iterdir()).read_bytes() == before
        assert not (root / ".install.lock").exists()

    def test_main_hands_over_the_uv_on_path_unless_told_not_to(self, monkeypatch):
        seen = []
        monkeypatch.setattr(install, "install", lambda ref, root, bin_dir, modify_path, uv, bench: seen.append(uv))
        monkeypatch.setattr(install.shutil, "which", lambda name, path=None: f"/found/{name}")
        monkeypatch.delenv(install.NO_UV, raising=False)
        install.main([])
        install.main(["--no-uv"])
        monkeypatch.setenv(install.NO_UV, "1")
        install.main([])
        monkeypatch.setenv(install.NO_UV, "0")
        install.main([])
        assert seen == ["/found/uv", None, None, "/found/uv"]


# ROADMAP_v4 (the benchmark runner): the installer adds `venastine-bench`
# where it finds Python 3.12+, and warns and skips where it does not. The
# step comes after the harness is installed and never fails the install.
BENCH_REQUIREMENTS = "harbor==0.28.0\n"


def bench_zip(requirements=BENCH_REQUIREMENTS):
    return source_zip(extra=[("source/bench/requirements.txt", requirements),
                             ("source/bench/cli.py", "")])


class TestTheBenchmarkRunner:
    """BI1-BI7. Against the fake `run`, with the Python search stubbed."""

    BASE = "/opt/python3.12/bin/python3.12"

    @pytest.fixture
    def bench(self, offline, monkeypatch):
        """The source holds bench/; a Python 3.12 is found at BASE."""
        state = {"zip": bench_zip(), "base": self.BASE, "probed": []}
        monkeypatch.setattr(install, "request", lambda url: io.BytesIO(state["zip"]))
        monkeypatch.setattr(install, "bench_python", lambda uv=None: state["base"])
        def probe(argv):
            state["probed"].append(argv)
            return argv[0] if Path(argv[0]).exists() else None
        monkeypatch.setattr(install, "probe_python", probe)
        return state

    @staticmethod
    def _venvs(calls):
        return [argv for argv in calls if argv[1:3] == ["-m", "venv"]]

    def test_bi1_a_python_312_gets_the_runner_in_an_environment_of_its_own(
            self, tmp_path, offline, bench, capsys):
        root, commands = tmp_path / "install", tmp_path / "commands"
        install.install("main", root, commands)
        app = root / "app"
        record = json.loads((app / install.BENCH_RUNTIME).read_text())
        runtime = Path(record["python"]).parent.parent
        assert runtime.parent == Path.home() / ".config/venastine/runtime"
        assert runtime.name.startswith("bench-")
        assert record["base"] == self.BASE
        assert record["requirements_sha256"] == hashlib.sha256(BENCH_REQUIREMENTS.encode()).hexdigest()
        harness = json.loads((app / install.RUNTIME).read_text())["python"]
        assert record["python"] != harness
        assert [self.BASE, "-m", "venv", str(runtime)] in self._venvs(offline)
        [pip] = [argv for argv in offline if argv[1:3] == ["-m", "pip"] and argv[0] == record["python"]]
        assert Path(pip[-1]) == app / "bench" / "requirements.txt"
        command = install.bench_command(commands)
        assert command.read_text() == install.launcher_text(Path(record["python"]), app, script="bench/cli.py")
        assert install.owns_bench_command(command, app)
        assert "Installed the benchmark runner" in capsys.readouterr().out

    def test_bi2_no_python_312_warns_and_skips_and_the_harness_is_installed(
            self, tmp_path, offline, bench, capsys):
        bench["base"] = None
        root, commands = tmp_path / "install", tmp_path / "commands"
        install.install("main", root, commands)
        out, err = capsys.readouterr()
        assert "Installed 1.2.3" in out
        assert "Warning: Skipped the benchmark runner" in err and "Python 3.12+" in err
        assert not install.bench_command(commands).exists()
        assert not (root / "app" / install.BENCH_RUNTIME).exists()
        assert not list((Path.home() / ".config/venastine/runtime").glob("bench-*"))
        assert (commands / ("venastine.cmd" if os.name == "nt" else "venastine")).exists()

    def test_bi3_a_failed_runner_install_leaves_nothing_half_built(
            self, tmp_path, offline, bench, monkeypatch, capsys):
        previous_run = install.run
        def fail_bench_pip(argv, **kwargs):
            previous_run(argv, **kwargs)
            if argv[1:3] == ["-m", "pip"] and "bench-" in argv[0]:
                raise subprocess.CalledProcessError(1, argv)
        monkeypatch.setattr(install, "run", fail_bench_pip)
        root, commands = tmp_path / "install", tmp_path / "commands"
        assert install.install("main", root, commands) == "a" * 40
        err = capsys.readouterr().err
        assert "could not be installed" in err and "run the installer again" in err
        assert not list((Path.home() / ".config/venastine/runtime").glob("bench-*"))
        assert not install.bench_command(commands).exists()
        assert not (root / ".install.lock").exists()

    def test_bi4_an_update_reuses_an_unchanged_environment_and_rebuilds_a_changed_one(
            self, tmp_path, offline, bench):
        root, commands = tmp_path / "install", tmp_path / "commands"
        install.install("main", root, commands)
        first = json.loads((root / "app" / install.BENCH_RUNTIME).read_text())
        offline.clear()
        install.install("main", root, commands)
        again = json.loads((root / "app" / install.BENCH_RUNTIME).read_text())
        assert again == first
        assert not [argv for argv in self._venvs(offline) if argv[0] == self.BASE]
        bench["zip"] = bench_zip("harbor==0.29.0\n")
        install.install("main", root, commands)
        changed = json.loads((root / "app" / install.BENCH_RUNTIME).read_text())
        assert changed["python"] != first["python"] and Path(first["python"]).exists()

    def test_bi5_the_opt_out_skips_the_step_and_removes_only_our_own_command(
            self, tmp_path, offline, bench, monkeypatch):
        root, commands = tmp_path / "install", tmp_path / "commands"
        install.install("main", root, commands)
        offline.clear()
        install.install("main", root, commands, bench=False)
        assert not install.bench_command(commands).exists()
        assert not [argv for argv in self._venvs(offline) if argv[0] == self.BASE]
        seen = []
        monkeypatch.setattr(install, "install", lambda ref, root, bin_dir, modify_path, uv, bench: seen.append(bench))
        monkeypatch.delenv(install.NO_BENCH, raising=False)
        install.main([])
        install.main(["--no-bench"])
        monkeypatch.setenv(install.NO_BENCH, "1")
        install.main([])
        monkeypatch.setenv(install.NO_BENCH, "0")
        install.main([])
        assert seen == [True, False, False, True]

    def test_bi6_another_venastine_bench_is_left_alone(self, tmp_path, offline, bench, capsys):
        root, commands = tmp_path / "install", tmp_path / "commands"
        commands.mkdir()
        theirs = install.bench_command(commands)
        theirs.write_text("#!/bin/sh\necho mine\n", encoding="utf-8")
        install.install("main", root, commands)
        assert theirs.read_text() == "#!/bin/sh\necho mine\n"
        assert "another command already exists" in capsys.readouterr().err
        assert not list((Path.home() / ".config/venastine/runtime").glob("bench-*"))

    def test_bi7_a_version_without_the_runner_probes_nothing(self, tmp_path, offline, bench, monkeypatch, capsys):
        root, commands = tmp_path / "install", tmp_path / "commands"
        install.install("main", root, commands)
        bench["zip"] = source_zip()
        bench["probed"].clear()
        monkeypatch.setattr(install, "bench_python", lambda uv=None: pytest.fail("looked for a Python"))
        install.install("main", root, commands)
        assert bench["probed"] == []
        assert not install.bench_command(commands).exists()
        assert "has no benchmark runner" in capsys.readouterr().err


class TestTheBenchPythonSearch:
    """BI8. Which interpreters are asked, in what order, and that uv is
    asked for one it already has, never to download one."""

    def test_this_interpreter_comes_first(self, monkeypatch):
        asked = []
        monkeypatch.setattr(install, "probe_python", lambda argv: asked.append(argv) or "/me")
        assert install.bench_python() == "/me"
        assert asked == [[sys.executable]]

    def test_then_versioned_names_newest_first_then_uv(self, monkeypatch):
        asked, ran = [], []
        monkeypatch.setattr(install.os, "name", "posix")
        monkeypatch.setattr(install.shutil, "which", lambda name, path=None: f"/usr/bin/{name}")
        monkeypatch.setattr(install, "probe_python",
                            lambda argv: asked.append(argv) or ("/uv/py" if argv == ["/uv/py"] else None))
        def fake_run(argv, **kwargs):
            ran.append(argv)
            return subprocess.CompletedProcess(argv, 0, stdout="/uv/py\n", stderr="")
        monkeypatch.setattr(install.subprocess, "run", fake_run)
        assert install.bench_python(uv="/bin/uv") == "/uv/py"
        assert asked == [[sys.executable], ["/usr/bin/python3.14"], ["/usr/bin/python3.13"],
                         ["/usr/bin/python3.12"], ["/uv/py"]]
        assert ran == [["/bin/uv", "python", "find", "--system", "--no-python-downloads", ">=3.12"]]

    def test_none_found_is_none(self, monkeypatch):
        monkeypatch.setattr(install, "probe_python", lambda argv: None)
        monkeypatch.setattr(install.shutil, "which", lambda name, path=None: None)
        assert install.bench_python(uv=None) is None

    def test_the_real_probe_answers_for_this_interpreter(self, tmp_path):
        found = install.probe_python([sys.executable])
        if sys.version_info >= (3, 12):
            assert found and Path(found).exists()
        else:
            assert found is None
        assert install.probe_python([str(tmp_path / "no-such-python")]) is None


@pytest.mark.parametrize("recorded, shown", [({"installer": "uv"}, "uv"), ({}, "pip")],
                         ids=["recorded", "an install from before"])
def test_the_doctor_names_what_built_the_runtime(tmp_path, recorded, shown):
    root = tmp_path / "app"
    (root / "bin").mkdir(parents=True)
    shutil.copyfile(REPO / "bin/venastine.py", root / "bin/venastine.py")
    (root / "package.json").write_text(json.dumps({"version": "1.2.3"}), encoding="utf-8")
    install.write_json(root / install.RUNTIME, {"python": sys.executable, "commit": "a" * 40, **recorded})
    result = subprocess.run(  # nosec B603 - local launcher, no shell or network
        [sys.executable, str(root / "bin/venastine.py"), "--venastine-doctor"],
        cwd=tmp_path, capture_output=True, text=True, timeout=30)
    assert result.returncode == 0, result.stderr
    assert f"\n  installed by: {shown}\n" in result.stdout


# The shims and the npm launcher, against a fake uv. A fake must be a script,
# which Windows' spawn without a shell cannot run, so the launcher's Windows
# path is covered by the real uv in TestTheRealUv instead.

_HELPER = 'import sys; print("HELPER", sys.executable)'
_FAKE_UV = """#!/bin/sh
printf '%s|%s\\n' "$PWD" "$*" >> "$FAKE_UV_CALLS"
case "$1 $2" in
  "python find") [ -n "$FAKE_UV_PYTHON" ] || exit 2; printf '%s\\n' "$FAKE_UV_PYTHON" ;;
  "--version ") echo "uv 0.0.0 (fake)" ;;
  "pip install") echo "left by uv" > half-built; exit "${FAKE_UV_EXIT:-0}" ;;
esac
"""


def _fake_bin(tmp_path, *tools):
    """A PATH holding a fake uv and the named real tools, and no Python."""
    bin_dir = tmp_path / "fake-bin"
    bin_dir.mkdir()
    (bin_dir / "uv").write_text(_FAKE_UV, encoding="ascii", newline="\n")
    (bin_dir / "uv").chmod(0o755)
    for tool in tools:
        (bin_dir / tool).symlink_to(shutil.which(tool))
    return bin_dir


def _uv_calls(tmp_path):
    calls = tmp_path / "uv-calls"
    return calls.read_text().splitlines() if calls.exists() else []


@pytest.mark.skipif(os.name == "nt", reason="install.sh is the Linux and macOS installer")
class TestTheShellInstallerAsksUvForAPython:
    """UV6. install.sh with no Python on PATH asks uv last, never to download."""

    def _run(self, tmp_path, python_on_path=False, **env):
        bash = shutil.which("bash")
        bin_dir = _fake_bin(tmp_path, "mktemp", "rm")
        if python_on_path:
            (bin_dir / "python3").symlink_to(sys.executable)
        # A curl that writes the helper instead of downloading it.
        (bin_dir / "curl").write_text(
            '#!/bin/sh\nwhile [ $# -gt 0 ]; do [ "$1" = --output ] && out=$2; shift; done\n'
            'printf \'%s\\n\' "$FAKE_HELPER" > "$out"\n', encoding="ascii", newline="\n")
        (bin_dir / "curl").chmod(0o755)
        environment = {"PATH": str(bin_dir), "HOME": str(tmp_path), "TMPDIR": str(tmp_path),
                       "FAKE_HELPER": _HELPER, "FAKE_UV_CALLS": str(tmp_path / "uv-calls"),
                       "FAKE_UV_PYTHON": sys.executable, **env}
        return subprocess.run(  # nosec B603 - the repo's installer against local fakes, no network
            [bash, str(REPO / "install.sh")], env=environment, capture_output=True, text=True, timeout=60)

    def test_a_python_only_uv_knows_runs_the_helper(self, tmp_path):
        result = self._run(tmp_path)
        assert result.returncode == 0, result.stderr
        assert f"HELPER {sys.executable}" in result.stdout
        assert [call.split("|")[1] for call in _uv_calls(tmp_path)] == [
            "python find --system --no-python-downloads >=3.11"]

    def test_a_python_on_path_comes_first(self, tmp_path):
        result = self._run(tmp_path, python_on_path=True)
        assert result.returncode == 0, result.stderr
        assert "HELPER" in result.stdout
        assert _uv_calls(tmp_path) == []

    # /bin/false is on Linux and macOS alike: uv's answer is probed like any
    # candidate, and one that fails the probe is no answer.
    @pytest.mark.parametrize("env", [{"VENASTINE_NO_UV": "1"}, {"FAKE_UV_PYTHON": ""},
                                     {"FAKE_UV_PYTHON": "/bin/false"}],
                             ids=["opted out", "uv knows none", "uv names one too old"])
    def test_otherwise_it_still_asks_for_a_python(self, tmp_path, env):
        result = self._run(tmp_path, **env)
        assert result.returncode == 1
        assert "Install Python 3.11+" in result.stderr
        assert "HELPER" not in result.stdout
        if "VENASTINE_NO_UV" in env:
            assert _uv_calls(tmp_path) == []


# A script PowerShell finds on PATH by name, as it would find uv.exe. Windows
# PowerShell runs it under -ExecutionPolicy Bypass; `exit` sets $LASTEXITCODE.
_FAKE_UV_PS1 = """Add-Content -LiteralPath $env:FAKE_UV_CALLS -Value ((Get-Location).Path + '|' + ($args -join ' '))
if ($args[0] -eq 'python' -and $args[1] -eq 'find') {
    if (-not $env:FAKE_UV_PYTHON) { exit 2 }
    $env:FAKE_UV_PYTHON
}
exit 0
"""


class TestThePowerShellInstallerAsksUvForAPython:
    """UV6, install.ps1's half: pwsh on Linux CI, Windows PowerShell here.
    Invoke-WebRequest is shadowed by a function that writes the helper.

    HOME IS tmp_path's (batch 243). PowerShell 7 writes its start-up cache
    under the home (`~/.cache/powershell`, with a telemetry id) and makes
    `~/.local/share/powershell/Modules`, so on CI's first run of PR #281 both
    tests failed `nothing_written_to_home` -- no machine here has pwsh, so
    only CI runs them. The home goes to `tmp_path`, as `_run_launcher`
    sends it."""

    def _run(self, tmp_path, **env):
        shell = shutil.which("pwsh") or (shutil.which("powershell") if os.name == "nt" else None)
        if shell is None:
            if os.environ.get("GITHUB_ACTIONS"):
                pytest.fail("no PowerShell on PATH in CI, so install.ps1's uv fallback is untested")
            pytest.skip("no PowerShell on PATH")
        if os.name == "nt":
            bin_dir = tmp_path / "fake-bin"
            bin_dir.mkdir()
            (bin_dir / "uv.ps1").write_text(_FAKE_UV_PS1, encoding="ascii")
            path = os.pathsep.join([str(bin_dir), os.path.join(os.environ["SystemRoot"], "System32")])
        else:
            path = str(_fake_bin(tmp_path))
        home = tmp_path / "home"
        home.mkdir()
        environment = {k: v for k, v in os.environ.items() if not k.startswith("VENASTINE_")}
        environment.update(PATH=path, HOME=str(home), USERPROFILE=str(home), FAKE_HELPER=_HELPER,
                           FAKE_UV_CALLS=str(tmp_path / "uv-calls"), FAKE_UV_PYTHON=sys.executable, **env)
        command = ("function Invoke-WebRequest { param([switch]$UseBasicParsing, [string]$Uri, [string]$OutFile) "
                   "Set-Content -LiteralPath $OutFile -Value $env:FAKE_HELPER -Encoding ascii }; "
                   f"& '{REPO / 'install.ps1'}'")
        return subprocess.run(  # nosec B603 - the repo's installer against local fakes, no network
            [shell, "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-Command", command],
            cwd=tmp_path, env=environment, capture_output=True, text=True, timeout=120)

    def test_a_python_only_uv_knows_runs_the_helper(self, tmp_path):
        result = self._run(tmp_path)
        assert result.returncode == 0, result.stdout + result.stderr
        assert "HELPER" in result.stdout
        assert [call.split("|")[1] for call in _uv_calls(tmp_path)] == [
            "python find --system --no-python-downloads >=3.11"]

    def test_opted_out_it_still_asks_for_a_python(self, tmp_path):
        result = self._run(tmp_path, VENASTINE_NO_UV="1")
        assert result.returncode != 0
        assert "Install Python 3.11+" in result.stdout + result.stderr
        assert _uv_calls(tmp_path) == []


def _node():
    node = shutil.which("node")
    if node is None:
        if os.environ.get("GITHUB_ACTIONS"):
            pytest.fail("node is not on PATH in CI, so the npm launcher's uv path is untested")
        pytest.skip("node is not on PATH")
    return node


def _launcher_tree(tmp_path, requirements):
    """bin/venastine.mjs beside a main.py that only says it ran."""
    package = tmp_path / "package"
    (package / "bin").mkdir(parents=True)
    shutil.copyfile(REPO / "bin/venastine.mjs", package / "bin/venastine.mjs")
    (package / "package.json").write_text(json.dumps({"version": "9.9.9"}), encoding="utf-8")
    shutil.copyfile(requirements, package / "requirements.txt")
    (package / "main.py").write_text("print('HARNESS RAN')\n", encoding="utf-8")
    (package / "config_update.py").write_text("", encoding="utf-8")
    return package


def _run_launcher(tmp_path, package, path, *args, **env):
    """Run the launcher with HOME in tmp_path; return it and its venv stamps."""
    home = tmp_path / "home"
    environment = {k: v for k, v in os.environ.items() if not k.startswith("VENASTINE_")}
    environment.update(PATH=path, HOME=str(home), USERPROFILE=str(home), VENASTINE_PYTHON=sys.executable, **env)
    result = subprocess.run(  # nosec B603 - the repo's launcher in a scratch tree, no network
        [_node(), str(package / "bin/venastine.mjs"), *args], cwd=tmp_path, env=environment,
        capture_output=True, text=True, timeout=300)
    return result, list((home / ".config/venastine/runtime").glob("*/venastine-runtime.json"))


@pytest.mark.skipif(os.name == "nt", reason="a fake uv is a script, which Windows spawns only through a "
                                            "shell; TestTheRealUv runs the real one there")
class TestTheNpmLauncherBuildsItsVenvWithUv:
    """UV3-UV5 in bin/venastine.mjs: the same rule in the npm channel."""

    def test_uv_on_path_builds_it_by_copy_with_bytecode(self, tmp_path):
        package = _launcher_tree(tmp_path, offline_requirements(tmp_path))
        result, [stamp] = _run_launcher(tmp_path, package, str(_fake_bin(tmp_path)), "--venastine-yes",
                                        FAKE_UV_CALLS=str(tmp_path / "uv-calls"))
        assert result.returncode == 0, result.stdout + result.stderr
        assert "requirements.txt, with uv" in result.stdout and "HARNESS RAN" in result.stdout
        runtime = Path(os.path.realpath(stamp.parent))
        calls = [call.split("|", 1) for call in _uv_calls(tmp_path)]
        assert [args for _, args in calls] == [
            "--version",
            f"pip install --link-mode copy --compile-bytecode --python {stamp.parent / 'bin' / 'python'} "
            f"-r {Path(os.path.realpath(package)) / 'requirements.txt'}"]
        assert Path(os.path.realpath(calls[1][0])) == runtime
        assert json.loads(stamp.read_text())["installer"] == "uv"

    def test_a_failing_uv_costs_a_fresh_venv_and_pip_installs_it(self, tmp_path):
        package = _launcher_tree(tmp_path, offline_requirements(tmp_path))
        result, [stamp] = _run_launcher(tmp_path, package, str(_fake_bin(tmp_path)), "--venastine-yes",
                                        FAKE_UV_CALLS=str(tmp_path / "uv-calls"), FAKE_UV_EXIT="1")
        assert result.returncode == 0, result.stdout + result.stderr
        assert "uv could not install them" in result.stdout and "HARNESS RAN" in result.stdout
        assert not (stamp.parent / "half-built").exists()
        assert installed_module(stamp.parent).exists()
        assert json.loads(stamp.read_text())["installer"] == "pip"

    def test_opted_out_it_never_asks_uv(self, tmp_path):
        package = _launcher_tree(tmp_path, offline_requirements(tmp_path))
        result, [stamp] = _run_launcher(tmp_path, package, str(_fake_bin(tmp_path)), "--venastine-yes",
                                        FAKE_UV_CALLS=str(tmp_path / "uv-calls"), VENASTINE_NO_UV="1")
        assert result.returncode == 0, result.stdout + result.stderr
        assert "with uv" not in result.stdout
        assert _uv_calls(tmp_path) == []
        assert installed_module(stamp.parent).exists()
        assert json.loads(stamp.read_text())["installer"] == "pip"

    def test_the_doctor_says_which_will_build_it(self, tmp_path):
        package = _launcher_tree(tmp_path, offline_requirements(tmp_path))
        path = str(_fake_bin(tmp_path))
        calls = str(tmp_path / "uv-calls")
        result, _ = _run_launcher(tmp_path, package, path, "--venastine-doctor", FAKE_UV_CALLS=calls)
        assert "  installed by  : uv (on the first run)\n" in result.stdout
        result, _ = _run_launcher(tmp_path, package, path, "--venastine-doctor", FAKE_UV_CALLS=calls,
                                  VENASTINE_NO_UV="1")
        assert "  installed by  : pip (on the first run)\n" in result.stdout

    def test_an_unknown_launcher_flag_is_refused_before_anything_is_built(self, tmp_path):
        package = _launcher_tree(tmp_path, offline_requirements(tmp_path))
        result, stamps = _run_launcher(tmp_path, package, str(_fake_bin(tmp_path)), "--venastine-doctr",
                                       FAKE_UV_CALLS=str(tmp_path / "uv-calls"))
        output = result.stdout + result.stderr
        assert "unknown option --venastine-doctr" in output, output
        assert "--venastine-doctor" in output and "--venastine-yes" in output, output
        assert result.returncode == 1, output
        assert "HARNESS RAN" not in output and stamps == []

    def test_an_unknown_launcher_flag_after_double_dash_passes_through(self, tmp_path):
        package = _launcher_tree(tmp_path, offline_requirements(tmp_path))
        (package / "main.py").write_text(
            "import sys\nprint('ARGS:', sys.argv[1:])\n", encoding="utf-8")
        result, [stamp] = _run_launcher(
            tmp_path, package, str(_fake_bin(tmp_path)),
            "--venastine-yes", "--", "--venastine-doctr",
            FAKE_UV_CALLS=str(tmp_path / "uv-calls"))
        output = result.stdout + result.stderr
        assert result.returncode == 0, output
        assert "ARGS: ['--', '--venastine-doctr']" in result.stdout, output
        assert stamp.exists()



# ROADMAP_v3 §122 (FL1): one launch at a time builds or removes a runtime.
# These run on Windows too: pip builds the runtime (VENASTINE_NO_UV=1) from
# the offline wheel, so no script has to be spawned as a program.

def _launch(tmp_path, package, *args, stdin=subprocess.DEVNULL, **env):
    """The launcher started in the background, as `_run_launcher` runs it."""
    home = tmp_path / "home"
    environment = {k: v for k, v in os.environ.items() if not k.startswith("VENASTINE_")}
    environment.update(HOME=str(home), USERPROFILE=str(home), VENASTINE_PYTHON=sys.executable,
                       VENASTINE_NO_UV="1", **env)
    return subprocess.Popen(  # nosec B603 - the repo's launcher in a scratch tree, no network
        [_node(), str(package / "bin/venastine.mjs"), *args], cwd=tmp_path, env=environment,
        stdin=stdin, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)


def _finish(launch, timeout=300):
    output, _ = launch.communicate(timeout=timeout)
    return launch.returncode, output


def _runtime_dir(tmp_path, package):
    """Where the launcher keys this package's runtime: version and requirements hash."""
    digest = hashlib.sha256((package / "requirements.txt").read_bytes()).hexdigest()[:12]
    return tmp_path / "home" / ".config" / "venastine" / "runtime" / f"9.9.9-{digest}"


def _lock(tmp_path, package):
    runtime = _runtime_dir(tmp_path, package)
    return runtime.parent / (runtime.name + ".lock")


def _node_hostname():
    """The host name as the launcher reads it, from node itself."""
    return subprocess.run(  # nosec B603 - node, a fixed expression, no shell
        [_node(), "-e", "process.stdout.write(require('os').hostname())"],
        capture_output=True, text=True, check=True, timeout=60).stdout


def _gone_pid():
    """The pid of a process that has already exited."""
    return int(subprocess.run(  # nosec B603 - this interpreter, a fixed expression
        [sys.executable, "-c", "import os; print(os.getpid())"],
        capture_output=True, text=True, check=True, timeout=60).stdout)


def _write_lock(lock, holder, age_s=0.0):
    lock.parent.mkdir(parents=True, exist_ok=True)
    lock.write_text("" if holder is None else json.dumps(holder), encoding="utf-8")
    if age_s:
        then = time.time() - age_s
        os.utime(lock, (then, then))


def _until(condition, timeout=120.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if condition():
            return True
        time.sleep(0.05)
    return False


def _python_in(runtime):
    return any((runtime / name).exists() for name in ("Scripts/python.exe", "bin/python"))


# Waits for HARNESS_WAITS_FOR to exist, then imports the one installed package.
_WAITING_HARNESS = (
    "import os, time\n"
    "flag = os.environ.get('HARNESS_WAITS_FOR')\n"
    "deadline = time.monotonic() + 120\n"
    "while flag and not os.path.exists(flag) and time.monotonic() < deadline:\n"
    "    time.sleep(0.05)\n"
    "try:\n"
    "    import tinypkg\n"
    "    print('HARNESS imported tinypkg', tinypkg.VALUE)\n"
    "except ImportError as error:\n"
    "    print('HARNESS could not import tinypkg:', type(error).__name__)\n")


def _impossible(tmp_path):
    """A pip constraint the offline wheel cannot meet, so an install fails."""
    constraint = tmp_path / "impossible.txt"
    constraint.write_text("tinypkg==2.0\n", encoding="utf-8")
    return str(constraint)


class TestASecondFirstLaunchWaitsForTheFirst:
    """FL1, the finding. A first launch builds the runtime; a second one
    starts once the first's venv has a python, with an install that would
    fail. Before §122 the second built in the same folder, failed, and its
    cleanup removed the folder under the first, whose harness could then
    not import its package (3 of 3, measured), and the folder was left
    stamped as ready. Now the second waits for the first's lock, finds the
    runtime built, and uses it without installing anything."""

    def test_it_uses_the_runtime_the_first_one_built(self, tmp_path):
        package = _launcher_tree(tmp_path, offline_requirements(tmp_path))
        (package / "main.py").write_text(_WAITING_HARNESS, encoding="utf-8")
        runtime = _runtime_dir(tmp_path, package)
        flag = tmp_path / "second-launch-done"
        first = _launch(tmp_path, package, "--venastine-yes", HARNESS_WAITS_FOR=str(flag))
        try:
            assert _until(lambda: _python_in(runtime) or first.poll() is not None)
            second = _launch(tmp_path, package, "--venastine-yes", PIP_CONSTRAINT=_impossible(tmp_path))
            second_status, second_output = _finish(second)
        finally:
            flag.write_text("", encoding="utf-8")
            first_status, first_output = _finish(first)

        assert (first_status, second_status) == (0, 0), first_output + second_output
        assert "HARNESS imported tinypkg 41" in first_output
        assert "HARNESS imported tinypkg 41" in second_output
        assert "Waiting for it." in second_output
        assert "needs a Python environment" not in second_output
        assert installed_module(runtime).exists()
        assert (runtime / "venastine-runtime.json").exists()
        assert not _lock(tmp_path, package).exists()


# Proved by the refusal a launch with no terminal and no --venastine-yes
# makes: it is made holding the lock, so a launch that refuses got past it,
# and it builds nothing, so these cost no venv.
_REFUSED = "Refusing to install unattended"


class TestALockHeldElsewhereIsWaitedFor:
    """FL1. A lock this launch cannot show to be abandoned is waited for,
    with a line that says so and names the file, and the launch goes on
    once it is gone. Before §122 nothing waited."""

    @pytest.mark.parametrize("holder", ["a running launch", "another machine", "unreadable, just written"])
    def test_a_first_launch_waits(self, tmp_path, holder):
        package = _launcher_tree(tmp_path, offline_requirements(tmp_path))
        lock = _lock(tmp_path, package)
        _write_lock(lock, {"a running launch": {"pid": os.getpid(), "host": _node_hostname()},
                           "another machine": {"pid": _gone_pid(), "host": "another-machine.invalid"},
                           "unreadable, just written": None}[holder])
        status, output = self._released_after_the_wait(tmp_path, package, lock)
        assert status == 1 and _REFUSED in output, output

    def test_a_reinstall_waits_before_it_removes_anything(self, tmp_path):
        package = _launcher_tree(tmp_path, offline_requirements(tmp_path))
        runtime, lock = _runtime_dir(tmp_path, package), _lock(tmp_path, package)
        runtime.mkdir(parents=True)
        (runtime / "being-built").write_text("another launch's", encoding="utf-8")
        _write_lock(lock, {"pid": os.getpid(), "host": _node_hostname()})
        status, output = self._released_after_the_wait(
            tmp_path, package, lock, "--venastine-reinstall",
            while_waiting=lambda: (runtime / "being-built").exists())
        assert status == 1 and _REFUSED in output, output
        assert output.index("Waiting for it.") < output.index("Removed ")
        assert not runtime.exists()

    @staticmethod
    def _released_after_the_wait(tmp_path, package, lock, *args, while_waiting=lambda: True):
        launch = _launch(tmp_path, package, *args)
        seen = []
        try:
            for line in launch.stdout:
                seen.append(line)
                if "Waiting for it." in line:
                    break
            assert seen and "Waiting for it." in seen[-1], "".join(seen)
            seen.append(launch.stdout.readline())
            assert str(lock) in seen[-1], "".join(seen)
            time.sleep(0.5)
            assert launch.poll() is None, "it stopped waiting while the lock was still there"
            assert while_waiting(), "it acted before the lock was let go"
        finally:
            lock.unlink(missing_ok=True)
            status, rest = _finish(launch)
        assert not lock.exists()
        return status, "".join(seen) + rest


class TestALockWhoseLaunchIsGoneIsTakenOver:
    """FL1. A lock naming a process on this machine that has exited, or one
    nobody could read for ten seconds, is taken over without a wait."""

    @pytest.mark.parametrize("holder", ["a process that has exited", "unreadable for a minute"])
    def test_the_launch_goes_on(self, tmp_path, holder):
        package = _launcher_tree(tmp_path, offline_requirements(tmp_path))
        lock = _lock(tmp_path, package)
        if holder == "a process that has exited":
            _write_lock(lock, {"pid": _gone_pid(), "host": _node_hostname()})
        else:
            _write_lock(lock, None, age_s=60)
        status, output = _finish(_launch(tmp_path, package), timeout=120)
        assert status == 1 and _REFUSED in output, output
        assert "Waiting for it." not in output
        assert not lock.exists()


class TestTheNpmLauncherNamesNoProvidersFile:
    """ROADMAP_v3 §124 (KS7). The npm launcher no longer points
    AGENT_PROVIDERS_FILE at a shared providers.json -- that would keep the
    keys in plaintext -- and its doctor says where they are instead. Runs on
    Windows too: the doctor builds nothing."""

    def _doctor(self, tmp_path, **env):
        package = _launcher_tree(tmp_path, offline_requirements(tmp_path))
        shared = tmp_path / "home" / ".config" / "venastine"
        shared.mkdir(parents=True, exist_ok=True)
        (shared / "providers.json").write_text("{}", encoding="utf-8")
        status, output = _finish(_launch(tmp_path, package,
                                         "--venastine-doctor", **env))
        assert status == 0, output
        (line,) = [row for row in output.splitlines()
                   if row.startswith("  providers     : ")]
        return line, shared

    def test_unnamed_it_names_the_store(self, tmp_path):
        if "AGENT_PROVIDERS_FILE" in os.environ:
            pytest.skip("AGENT_PROVIDERS_FILE is set in this environment")
        line, shared = self._doctor(tmp_path)
        assert line == (f"  providers     : "
                        f"{shared / 'providers.db'} (encrypted)")

    def test_a_local_file_is_said_not_to_be_imported(self, tmp_path):
        """ROADMAP_v3 §147 (LI1): only the shared folder's file is imported,
        and the doctor says where to move the launch folder's."""
        if "AGENT_PROVIDERS_FILE" in os.environ:
            pytest.skip("AGENT_PROVIDERS_FILE is set in this environment")
        (tmp_path / "providers.json").write_text("{}", encoding="utf-8")
        line, shared = self._doctor(tmp_path)
        assert line.endswith(
            f"; {tmp_path / 'providers.json'} is not imported, because the "
            f"agent works in the launch folder; move it to {shared} to "
            f"import it")

    def test_a_named_file_is_said_to_be_plaintext(self, tmp_path):
        named = str(tmp_path / "keys.json")
        line, _ = self._doctor(tmp_path, AGENT_PROVIDERS_FILE=named)
        assert line == (f"  providers     : {named} (plaintext, named by "
                        f"AGENT_PROVIDERS_FILE)")


class TestEveryWayOutLetsGoOfTheLock:
    """FL1. The lock goes with the launch however the build ends: fail()
    ends the process, which runs no finally block, so the release also
    rides on the process's exit."""

    @pytest.mark.parametrize("ending", ["refused for want of a terminal", "the install failed"])
    def test_a_launch_that_stops_leaves_no_lock(self, tmp_path, ending):
        package = _launcher_tree(tmp_path, offline_requirements(tmp_path))
        if ending == "refused for want of a terminal":
            status, output = _finish(_launch(tmp_path, package))
            assert "Refusing to install unattended" in output
        else:
            status, output = _finish(_launch(tmp_path, package, "--venastine-yes",
                                             PIP_CONSTRAINT=_impossible(tmp_path)))
            assert "Environment setup failed" in output
            assert not _runtime_dir(tmp_path, package).exists()
        assert status == 1, output
        assert not _lock(tmp_path, package).exists()

    def test_a_lock_that_is_no_longer_its_own_is_left_alone(self, tmp_path):
        package = _launcher_tree(tmp_path, offline_requirements(tmp_path))
        runtime, lock = _runtime_dir(tmp_path, package), _lock(tmp_path, package)
        launch = _launch(tmp_path, package, "--venastine-yes")
        try:
            assert _until(lambda: _python_in(runtime) or launch.poll() is not None)
            someone_else = {"pid": os.getpid(), "host": _node_hostname()}
            _write_lock(lock, someone_else)
        finally:
            status, output = _finish(launch)
        assert status == 0, output
        assert json.loads(lock.read_text(encoding="utf-8")) == someone_else


def _real_uv():
    uv = shutil.which("uv")
    if uv is None:
        if os.environ.get("GITHUB_ACTIONS"):
            pytest.fail("uv is not on PATH in CI, where every suite job's install step puts it")
        pytest.skip("uv is not on PATH")
    return uv


@pytest.mark.integration
class TestTheRealUv:
    """UV3-UV5 against a real uv -- in CI the one every suite job pins, on
    Linux and Windows. st_nlink is the point of the first: a hardlink out of
    uv's cache, its default on both, would make it 2."""

    def test_it_copies_compiles_and_leaves_pip_in_the_venv(self, tmp_path, monkeypatch):
        uv = _real_uv()
        monkeypatch.setenv("UV_CACHE_DIR", str(tmp_path / "uv-cache"))
        runtime = tmp_path / "runtime"
        assert install.install_requirements(runtime, offline_requirements(tmp_path), uv, cwd=tmp_path) == "uv"
        module = installed_module(runtime)
        assert module.stat().st_nlink == 1
        # Looked for before anything imports it, which would compile it.
        assert list((module.parent / "__pycache__").glob("__init__.*.pyc"))
        python = str(install.runtime_python(runtime))
        value = subprocess.run(  # nosec B603 - the venv just built, no shell
            [python, "-c", "import tinypkg; print(tinypkg.VALUE)"], capture_output=True, text=True, check=True)
        assert value.stdout.strip() == "41"
        subprocess.run([python, "-m", "pip", "--version"], capture_output=True, check=True)  # nosec B603

    def test_a_uv_that_refuses_to_start_hands_over_to_pip(self, tmp_path, monkeypatch, capfd):
        uv = _real_uv()
        # uv exits 2 parsing it, before anything else; pip reads no UV_* variable.
        monkeypatch.setenv("UV_CONCURRENT_DOWNLOADS", "bogus")
        runtime = tmp_path / "runtime"
        assert install.install_requirements(runtime, offline_requirements(tmp_path), uv, cwd=tmp_path) == "pip"
        assert installed_module(runtime).exists()
        assert "starting again with pip" in capfd.readouterr().out

    def test_the_npm_launcher_builds_its_venv_with_it(self, tmp_path):
        uv = _real_uv()
        package = _launcher_tree(tmp_path, offline_requirements(tmp_path))
        path = os.pathsep.join([os.path.dirname(uv), os.environ.get("PATH", "")])
        result, [stamp] = _run_launcher(tmp_path, package, path, "--venastine-yes",
                                        UV_CACHE_DIR=str(tmp_path / "uv-cache"))
        assert result.returncode == 0, result.stdout + result.stderr
        assert "HARNESS RAN" in result.stdout
        assert json.loads(stamp.read_text())["installer"] == "uv"
        assert installed_module(stamp.parent).stat().st_nlink == 1


class TestInstallerHardening:
    """M-11 & M-12: BSD-portable mktemp template and Windows CWD lookup guard."""

    def test_install_sh_mktemp_template_ends_with_x_run(self):
        script = (REPO / "install.sh").read_text(encoding="utf-8")
        templates = re.findall(r'mktemp\s+"([^"]+)"', script)
        assert templates, "install.sh should invoke mktemp with a quoted template"
        for template in templates:
            assert re.search(r"X{6,}$", template), (
                f"BSD/macOS mktemp requires trailing X's with no suffix: {template!r}"
            )

    def test_windows_installer_disables_cwd_executable_search(self, monkeypatch):
        observed_before_which = []
        monkeypatch.setattr(install, "_is_windows", lambda: True)
        monkeypatch.delenv("NoDefaultCurrentDirectoryInExePath", raising=False)

        def fake_which(name, path=None):
            observed_before_which.append(
                os.environ.get("NoDefaultCurrentDirectoryInExePath")
            )
            return None

        monkeypatch.setattr(install.shutil, "which", fake_which)
        monkeypatch.setattr(install, "install", lambda *a, **kw: None)
        assert install.main([]) == 0
        assert observed_before_which == ["1"]

        captured = {}

        def fake_subprocess_run(argv, **kwargs):
            captured["env"] = kwargs.get("env")

        monkeypatch.delenv("NoDefaultCurrentDirectoryInExePath", raising=False)
        monkeypatch.setattr(install.subprocess, "run", fake_subprocess_run)
        install.run(["python", "--version"])
        assert captured["env"].get("NoDefaultCurrentDirectoryInExePath") == "1"


class TestBenchInstallerHardening:

    def test_windows_bench_helpers_disable_cwd_executable_search(self, monkeypatch):
        monkeypatch.setattr(install, "_is_windows", lambda: True)
        monkeypatch.delenv("NoDefaultCurrentDirectoryInExePath", raising=False)

        observed_before_which = []

        def fake_which(name, path=None):
            observed_before_which.append(
                (name, os.environ.get("NoDefaultCurrentDirectoryInExePath")))
            return None

        monkeypatch.setattr(install.shutil, "which", fake_which)
        monkeypatch.setattr(install, "install", lambda *a, **kw: None)
        assert install.main([]) == 0
        assert observed_before_which == [("uv", "1")]

        monkeypatch.delenv("NoDefaultCurrentDirectoryInExePath", raising=False)
        calls = []

        def fake_subprocess_run(argv, **kwargs):
            calls.append((argv, kwargs.get("env")))
            return subprocess.CompletedProcess(argv, 1, stdout="", stderr="")

        monkeypatch.setattr(install.subprocess, "run", fake_subprocess_run)
        monkeypatch.setattr(
            install.shutil, "which",
            lambda name, path=None: "C:/Windows/py.exe" if name == "py" else None)
        install.bench_python(uv="C:/tools/uv.exe")
        assert calls
        assert all(env and env.get("NoDefaultCurrentDirectoryInExePath") == "1"
                   for _, env in calls)
        py_calls = [argv for argv, _ in calls
                    if len(argv) >= 2 and argv[1].startswith("-3.")]
        assert py_calls and all(argv[0] == "C:/Windows/py.exe" for argv in py_calls)

    def test_install_bench_ignores_non_string_previous_python(self, tmp_path, monkeypatch):
        app = tmp_path / "app"
        (app / "bench").mkdir(parents=True)
        req = app / "bench" / "requirements.txt"
        req.write_text("harbor==0.28.0\n", encoding="utf-8")
        (app / "bench" / "cli.py").write_text("", encoding="utf-8")
        digest = hashlib.sha256(req.read_bytes()).hexdigest()
        monkeypatch.setattr(install, "bench_python", lambda uv=None: None)
        notes = install.install_bench(
            app, tmp_path / "bin", previous={"requirements_sha256": digest, "python": 123})
        assert notes and notes[0][0] is True
        assert "none was found" in notes[0][1]


def test_the_npm_launcher_looks_for_every_python_the_installer_does():
    """Two lists of the same versions, one in shell and one in JavaScript:
    a version one of them learns is a machine the other says has no Python."""
    root = Path(install.__file__).resolve().parent.parent
    shell = (root / "install.sh").read_text(encoding="utf-8")
    launcher = (root / "bin" / "venastine.mjs").read_text(encoding="utf-8")
    wanted = set(re.findall(r"python(3\.\d+)", shell))
    assert "3.14" in wanted
    assert set(re.findall(r"cmd: 'python(3\.\d+)'", launcher)) == wanted
    assert set(re.findall(r"args: \['-(3\.\d+)'\]", launcher)) == wanted
