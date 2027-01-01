#!/usr/bin/env python3
"""Shared, stdlib-only GitHub installer used by install.sh and install.ps1.

Download this file completely before executing it. Dependencies are installed
into a fresh venv at its permanent path (venvs cannot safely be relocated),
by uv when it is on PATH and pip otherwise, or after uv fails. Only after the
install succeeds does the source replace the active app. Old app and
runtime directories remain available for recovery; no user directory is purged.
Then the command's directory goes on PATH for new terminals, unless the user
opts out: the user PATH on Windows, the user's own shell's startup file elsewhere.

The optional benchmark runner (bench/, ROADMAP_v4) is a step of its own after
the harness is in place, and it never fails the install: it needs Python
3.12+, so where none is found it is skipped with a warning.
"""

import argparse
import contextlib
import hashlib
import json
import os
import re
import shlex
import shutil
import stat
import subprocess  # nosec B404 - explicit interpreter and argument arrays only
import sys
import tempfile
import urllib.parse
import urllib.request
import uuid
import zipfile
from pathlib import Path, PurePosixPath

REPOSITORY = "YahyaHammad/Venastine-Research-Harness"
OWNER = "Venastine GitHub installer v1"
MARKER = ".venastine-install.json"
RUNTIME = ".venastine-runtime.json"
NO_MODIFY_PATH = "VENASTINE_NO_MODIFY_PATH"
NO_UV = "VENASTINE_NO_UV"
NO_BENCH = "VENASTINE_NO_BENCH"
BENCH_RUNTIME = ".venastine-bench.json"
# Harbor, which runs the benchmarks, needs Python 3.12+.
BENCH_PYTHON = (3, 12)
# The newest first, so a machine with several gets its best one.
BENCH_PYTHON_NAMES = ("python3.14", "python3.13", "python3.12")
# Prints the interpreter's own path when it can build the bench venv:
# new enough, with venv and ensurepip (Debian ships them separately).
BENCH_PROBE = ("import sys, venv, ensurepip; "
               f"print(sys.executable) if sys.version_info >= {BENCH_PYTHON} else sys.exit(1)")
# ROADMAP_v3 §93. The same pinned set pip installs, 3-8x sooner where measured.
# COPY, NEVER uv's DEFAULT LINK: on Linux and Windows that hardlinks each file
# out of uv's cache, so the runtime's code would be one inode with a file
# under ~/.cache/uv, writable where the protected runtime directory is not.
# Bytecode is compiled as pip compiles it, so a first launch compiles nothing.
UV_INSTALL = ("pip", "install", "--link-mode", "copy", "--compile-bytecode")
BLOCK_START = "# >>> venastine GitHub installer >>>"
BLOCK_END = "# <<< venastine GitHub installer <<<"
# HKCU\Environment, where Windows keeps the user's own PATH.
ENVIRONMENT_KEY = "Environment"


def request(url):
    """Only this project's fixed HTTPS API/archive hosts are used below."""
    if not url.startswith(("https://api.github.com/", "https://codeload.github.com/")):
        raise ValueError("Unexpected download address")
    return urllib.request.urlopen(  # nosec B310 - fixed HTTPS hosts, ref encoded as one URL component
        urllib.request.Request(url, headers={"User-Agent": "venastine-installer"}), timeout=60)


def resolve_ref(ref):
    if re.fullmatch(r"[0-9a-fA-F]{40}", ref):
        return ref.lower()
    with request(f"https://api.github.com/repos/{REPOSITORY}/commits/{urllib.parse.quote(ref, safe='')}") as response:
        commit = json.load(response)["sha"]
    if not re.fullmatch(r"[0-9a-f]{40}", commit):
        raise ValueError("GitHub did not return a full commit ID")
    return commit


def unpack(archive, destination):
    """Extract ordinary files only, stripping GitHub's one enclosing folder."""
    with zipfile.ZipFile(archive) as bundle:
        roots = set()
        seen = set()
        for member in bundle.infolist():
            # ZipInfo normalizes backslashes on Windows and truncates NULs;
            # inspect the original spelling, not the already-normalized one.
            name = member.orig_filename
            parts = PurePosixPath(name).parts
            if (not parts or name.startswith("/") or "\\" in name or ":" in name or "\0" in name
                    or any(part in ("..", ".") for part in name.split("/"))):
                raise ValueError(f"Unsafe archive path: {name!r}")
            roots.add(parts[0])
            if len(roots) != 1:
                raise ValueError("Archive has more than one root directory")
            if member.is_dir():
                continue
            mode = member.external_attr >> 16
            if stat.S_IFMT(mode) not in (0, stat.S_IFREG):
                raise ValueError(f"Archive contains a link or special file: {name!r}")
            if len(parts) < 2:
                raise ValueError("Archive has a file outside its root directory")
            target = destination.joinpath(*parts[1:])
            key = str(target).casefold() if os.name == "nt" else str(target)
            if key in seen or not target.resolve().is_relative_to(destination.resolve()):
                raise ValueError(f"Ambiguous archive path: {name!r}")
            seen.add(key)
            target.parent.mkdir(parents=True, exist_ok=True)
            with bundle.open(member) as source, target.open("xb") as output:
                shutil.copyfileobj(source, output)
            if mode & 0o111:
                target.chmod(target.stat().st_mode | 0o111)
    for required in ("main.py", "requirements.txt", "config_update.py", "config.yaml",
                     "package.json", "bin/venastine.py"):
        if not (destination / required).is_file():
            raise ValueError(f"This ref does not support the GitHub installer: missing {required}")


def write_json(path, value):
    path.write_text(json.dumps(value, indent=2) + "\n", encoding="utf-8")


def _is_windows():
    return os.name == "nt"


def _windows_safe_env(env=None):
    if not _is_windows():
        return env
    merged = dict(env) if env is not None else os.environ.copy()
    merged["NoDefaultCurrentDirectoryInExePath"] = "1"
    return merged


def run(argv, **kwargs):
    env = _windows_safe_env(kwargs.get("env"))
    if env is not None:
        kwargs = {**kwargs, "env": env}
    subprocess.run(argv, check=True, **kwargs)  # nosec B603 - explicit interpreter and argument list, no shell


def full_paths(path):
    """PATH without the entries read against the current directory: empty ones,
    `.`, and any other that is not a full path (ROADMAP_v3 §146, BN10)."""
    if not _is_windows():
        return ":".join(entry for entry in path.split(":") if entry.startswith("/"))
    entries = re.findall(r'(?:[^;"]|"[^"]*"?)+', path)
    return ";".join(entry for entry in entries
                    if re.match(r"[A-Za-z]:[\\/]|[\\/]{2}", entry.replace('"', "")))


def find_program(name, path=None):
    """shutil.which, never answering from the current directory on Windows.

    Python 3.11's looks there first whatever NoDefaultCurrentDirectoryInExePath
    says, unless the path it is given already names it. Naming it last puts
    PATH first; an answer from it is then dropped (ROADMAP_v3 §146, BN8). The
    harness's own copy of both rules is security/program_lookup.py, which this
    file, run before anything is installed, cannot import.
    """
    if not _is_windows():
        return shutil.which(name, path=path)
    path = os.environ.get("PATH", "") if path is None else path
    if not path:  # with the separator added it would name the current directory
        return None
    found = shutil.which(name, path=f"{path}{os.pathsep}{os.curdir}")
    return None if found and os.path.dirname(found) == os.curdir else found


def runtime_python(runtime):
    return runtime / ("Scripts/python.exe" if os.name == "nt" else "bin/python")


def install_requirements(runtime, requirements, uv=None, cwd=None, base=None):
    """Build the venv at `runtime` with `requirements` in it; return "uv" or "pip".

    `python -m venv` either way, so the runtime holds pip as it always has.
    A uv that fails -- too old, or blind to a mirror only pip.conf names --
    costs a fresh venv and a pip install, never the installation. `cwd`
    keeps uv from reading a project's settings in the caller's directory.
    `base` is the interpreter the venv is made from: this one by default.
    """
    python = runtime_python(runtime)
    base = str(base or sys.executable)
    run([base, "-m", "venv", str(runtime)])
    if uv:
        try:
            run([uv, *UV_INSTALL, "--python", str(python), "-r", str(requirements)], cwd=cwd)
            return "uv"
        except (OSError, subprocess.CalledProcessError) as error:
            print(f"uv could not install them ({error}); starting again with pip.", flush=True)
            shutil.rmtree(runtime)
            run([base, "-m", "venv", str(runtime)])
    run([str(python), "-m", "pip", "install", "--disable-pip-version-check", "-r", str(requirements)])
    return "pip"


def sync_config(python, app, *args):
    # config_update owns the merge and its non-fatal failure policy.
    try:
        run([str(python), str(app / "config_update.py"), *args], cwd=app)
    except (OSError, subprocess.CalledProcessError) as error:
        print(f"Config history could not be updated: {error}", file=sys.stderr)


def launcher_text(python, app, windows=None, script="bin/venastine.py"):
    windows = os.name == "nt" if windows is None else windows
    script = app / script
    if any(c in str(python) + str(script) for c in '\r\n"'):
        raise ValueError("Install paths must not contain newlines or double quotes")
    if windows:
        # Percent signs in a literal batch-file path must be doubled.
        return (f"@rem {OWNER}\n@echo off\n"
                f'"{str(python).replace("%", "%%")}" "{str(script).replace("%", "%%")}" %*\n')
    return f"#!/bin/sh\n# {OWNER}\nexec {shlex.quote(str(python))} {shlex.quote(str(script))} \"$@\"\n"


# Batch 206: npm's global bin is on PATH already, so `venastine` runs from
# anywhere; ~/.local/bin is not on Windows or macOS, and on Linux often only
# from the next login. A running shell keeps its own copy of PATH, so this
# reaches terminals opened afterwards (install.ps1 also updates its window).
def same_dir(entry, directory):
    if not entry.strip():
        return False
    def spelled(path):
        return os.path.normcase(os.path.realpath(os.path.expanduser(path)))
    return spelled(entry) == spelled(str(directory))


def on_path(directory, path):
    return any(same_dir(entry, directory) for entry in path.split(os.pathsep))


def shell_files(shell, home, platform, environ):
    """The startup files of the user's own shell, named by $SHELL."""
    name = Path(shell or "").name
    if name == "zsh":
        return [Path(environ.get("ZDOTDIR") or home) / ".zshrc"]
    if name == "fish":
        config = Path(environ.get("XDG_CONFIG_HOME") or home / ".config")
        return [config / "fish" / "conf.d" / "venastine.fish"]
    if name == "bash":
        files = [home / ".bashrc"]
        if platform == "darwin":
            # A macOS terminal starts a LOGIN shell, which reads the first of
            # these that exists and never .bashrc. Creating .bash_profile
            # would hide a user's .profile, so a missing one never is.
            files.append(next((home / name for name in (".bash_profile", ".bash_login")
                               if (home / name).exists()), home / ".profile"))
        return files
    return [home / ".profile"]


def path_block(directory, fish=False):
    text = str(directory)
    if "\n" in text or "\r" in text:
        raise ValueError("The command directory must not contain a newline")
    if fish:
        quoted = "'" + text.replace("\\", "\\\\").replace("'", "\\'") + "'"
        body = (f"if not contains -- {quoted} $PATH\n"
                f"    set -gx PATH {quoted} $PATH\n"
                "end\n")
    else:
        quoted = shlex.quote(text)
        body = ('case ":${PATH}:" in\n'
                f"    *:{quoted}:*) ;;\n"
                f'    *) export PATH={quoted}"${{PATH:+:$PATH}}" ;;\n'
                "esac\n")
    return f"{BLOCK_START}\n{body}{BLOCK_END}\n"


def add_to_shell_path(directory, files):
    """Write the block into each file, replacing an earlier one in place, so
    a second install adds nothing and a moved --bin-dir leaves no stale
    entry. Returns the files it changed."""
    changed = []
    for file in files:
        block = path_block(directory, fish=file.suffix == ".fish")
        text = ""
        if file.exists():
            with file.open(encoding="utf-8", newline="") as handle:
                text = handle.read()
        start, end = text.find(BLOCK_START), text.find(BLOCK_END)
        if start != -1 and end > start:
            rest = text[end + len(BLOCK_END):]
            updated = text[:start] + block + (rest[1:] if rest.startswith("\n") else rest)
        else:
            lead = "" if not text else ("\n" if text.endswith("\n") else "\n\n")
            updated = text + lead + block
        if updated != text:
            file.parent.mkdir(parents=True, exist_ok=True)
            file.write_text(updated, encoding="utf-8", newline="")
            changed.append(file)
    return changed


def announce_environment_change():
    """Tell running programs the user environment changed, as setx and the
    Settings app do, so a terminal Explorer starts next sees the new PATH."""
    import ctypes
    from ctypes import wintypes
    send = ctypes.windll.user32.SendMessageTimeoutW
    send.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPCWSTR,
                     wintypes.UINT, wintypes.UINT, ctypes.POINTER(ctypes.c_size_t)]
    send.restype = wintypes.LPARAM
    # HWND_BROADCAST, WM_SETTINGCHANGE, SMTO_ABORTIFHUNG, at most 5 s a window.
    send(0xFFFF, 0x001A, 0, "Environment", 0x0002, 5000, ctypes.byref(ctypes.c_size_t()))


def add_to_windows_path(directory, registry=None, announce=None):
    """Append to the user PATH, keeping the value's type, so an unexpanded
    %VARIABLE% entry stays one. False when an entry already names it."""
    if registry is None:
        import winreg as registry
    with registry.CreateKeyEx(registry.HKEY_CURRENT_USER, ENVIRONMENT_KEY, 0,
                              registry.KEY_QUERY_VALUE | registry.KEY_SET_VALUE) as key:
        try:
            value, kind = registry.QueryValueEx(key, "Path")
        except FileNotFoundError:
            value, kind = "", registry.REG_EXPAND_SZ
        if kind not in (registry.REG_SZ, registry.REG_EXPAND_SZ):
            raise ValueError("The user PATH is not a text value")
        if any(same_dir(os.path.expandvars(entry), directory) for entry in value.split(";")):
            return False
        value = value.rstrip(";")
        registry.SetValueEx(key, "Path", 0, kind, f"{value};{directory}" if value else str(directory))
    (announce or announce_environment_change)()
    return True


def put_on_path(bin_dir, command, modify):
    """Put bin_dir on PATH for new terminals unless told not to. Returns
    whether `venastine` by name will run this command, and what to say."""
    windows = os.name == "nt"
    path = os.environ.get("PATH", "")
    notes = []
    if not on_path(bin_dir, path):
        if not modify:
            return False, [f"Add {bin_dir} to your user PATH to run 'venastine' by name."]
        try:
            if windows:
                changed = add_to_windows_path(bin_dir)
                where = "your user PATH"
            else:
                files = shell_files(os.environ.get("SHELL", ""), Path.home(), sys.platform, os.environ)
                changed = add_to_shell_path(bin_dir, files)
                where = "PATH in " + ", ".join(map(str, files))
        except (OSError, ValueError, UnicodeError) as error:
            return False, [f"Could not add {bin_dir} to PATH ({error}); add it yourself "
                           "to run 'venastine' by name."]
        notes.append(f"{'Added' if changed else 'Already added'} {bin_dir} to {where}; "
                     "terminals opened from now on find 'venastine'.")
        if not windows:
            notes.append(f"To use it in this terminal: export PATH={shlex.quote(str(bin_dir))}:\"$PATH\"")
        # Windows reads the user PATH after the system's; a shell block prepends.
        path = f"{path}{os.pathsep}{bin_dir}" if windows else f"{bin_dir}{os.pathsep}{path}"
    found = find_program("venastine", path=path)
    if found and not same_dir(found, command):
        notes.append(f"Another 'venastine' comes first on PATH: {found}. Remove it, or run "
                     f"{command} by its full path.")
        return False, notes
    return True, notes


def probe_python(argv):
    """The path of the interpreter `argv` starts, if it can build the bench
    venv (BENCH_PROBE); None otherwise, including when it cannot start."""
    try:
        result = subprocess.run([*argv, "-c", BENCH_PROBE], check=False, capture_output=True,  # nosec B603 - fixed probe, argument list
                                text=True, timeout=30, env=_windows_safe_env())
    except (OSError, subprocess.SubprocessError):
        return None
    lines = result.stdout.strip().splitlines()
    return lines[-1].strip() if result.returncode == 0 and lines else None


def bench_python(uv=None):
    """A Python 3.12+ for the bench venv: this interpreter, then versioned
    names on PATH (the `py` launcher's on Windows), then one uv already has.
    Nothing is ever downloaded."""
    candidates = [[sys.executable]]
    if _is_windows():
        py = find_program("py")
        if py:
            candidates += [[py, f"-{name.removeprefix('python')}"] for name in BENCH_PYTHON_NAMES]
    candidates += [[found] for found in map(find_program, BENCH_PYTHON_NAMES) if found]
    for argv in candidates:
        found = probe_python(argv)
        if found:
            return found
    if uv:
        try:
            result = subprocess.run([uv, "python", "find", "--system", "--no-python-downloads",  # nosec B603 - fixed arguments
                                     ">={}.{}".format(*BENCH_PYTHON)],
                                    check=False, capture_output=True, text=True, timeout=60,
                                    env=_windows_safe_env())
        except (OSError, subprocess.SubprocessError):
            return None
        lines = result.stdout.strip().splitlines()
        if result.returncode == 0 and lines:
            return probe_python([lines[-1].strip()])
    return None


def bench_command(bin_dir):
    return bin_dir / ("venastine-bench.cmd" if os.name == "nt" else "venastine-bench")


def owns_bench_command(command, app):
    """Whether `command` is a bench launcher this installer wrote for `app`."""
    if command.is_symlink() or not command.is_file():
        return False
    text = command.read_bytes()
    script = str(app / "bench" / "cli.py")
    token = f'"{script.replace("%", "%%")}"' if os.name == "nt" else shlex.quote(script)
    marks = [f"# {OWNER}".encode(), f"@rem {OWNER}".encode()]
    return any(line in marks for line in text.splitlines()[:2]) and token.encode() in text


def install_bench(app, bin_dir, uv=None, previous=None, cwd=None):
    """Install the benchmark runner beside the harness. Never raises: the
    harness is already installed, and this step only adds to it. Returns
    the lines to print, each with whether it is a warning.

    `previous` is the record of the bench environment the last install
    made. When its requirements are the same and it still runs, it is used
    again: Harbor's environment is several hundred megabytes, too much to
    build afresh for every update of the harness."""
    command = bench_command(bin_dir)
    requirements = app / "bench" / "requirements.txt"
    notes = []

    def drop_stale(reason):
        # A launcher of ours would run this version's code with an older
        # environment; one we did not write is never touched.
        if owns_bench_command(command, app):
            command.unlink()
            notes.append((True, f"{reason} Removed the earlier venastine-bench command."))
        else:
            notes.append((True, reason))
        return notes

    if not requirements.is_file() or not (app / "bench" / "cli.py").is_file():
        return drop_stale("This version has no benchmark runner.") if owns_bench_command(command, app) else notes
    if command.exists() or command.is_symlink():
        if not owns_bench_command(command, app):
            return [(True, f"Skipped the benchmark runner: another command already exists at {command}.")]
    try:
        digest = hashlib.sha256(requirements.read_bytes()).hexdigest()
        record = None
        if (isinstance(previous, dict)
                and previous.get("requirements_sha256") == digest
                and isinstance(previous.get("python"), str)
                and previous["python"]
                and Path(previous["python"]).is_file()
                and probe_python([previous["python"]])):
            record = {**previous, "reused": True}
        else:
            base = bench_python(uv)
            if base is None:
                return drop_stale("Skipped the benchmark runner (venastine-bench): it needs Python "
                                  f"{'.'.join(map(str, BENCH_PYTHON))}+ and none was found. Install one "
                                  "and run the installer again to add it.")
            runtime = Path.home() / ".config/venastine/runtime" / ("bench-" + uuid.uuid4().hex)
            print(f"Installing the benchmark runner with {base}\n  environment: {runtime}", flush=True)
            try:
                installer = install_requirements(runtime, requirements, uv, cwd=cwd, base=base)
            except BaseException:
                shutil.rmtree(runtime, ignore_errors=True)
                raise
            record = {"python": str(runtime_python(runtime)), "base": base,
                      "requirements_sha256": digest, "installer": installer}
        write_json(app / BENCH_RUNTIME, {k: v for k, v in record.items() if k != "reused"})
        bin_dir.mkdir(parents=True, exist_ok=True)
        command.write_text(launcher_text(Path(record["python"]), app, script="bench/cli.py"),
                           encoding="utf-8", newline="\n")
        command.chmod(command.stat().st_mode | 0o111)
    except (OSError, ValueError, KeyError, subprocess.SubprocessError) as error:
        return drop_stale(f"Skipped the benchmark runner: it could not be installed ({error}). "
                          "The harness is installed; run the installer again to retry.")
    reused = " (its environment is unchanged)" if record.get("reused") else ""
    notes.append((False, f"Installed the benchmark runner: {command}{reused}."))
    return notes


def install(ref, root, bin_dir, modify_path=False, uv=None, bench=True):
    root, bin_dir = root.expanduser().resolve(), bin_dir.expanduser().resolve()
    app = root / "app"
    command = bin_dir / ("venastine.cmd" if os.name == "nt" else "venastine")
    new_launcher = launcher_text(Path(sys.executable), app)
    if bin_dir.is_relative_to(root) or root.is_relative_to(bin_dir):
        raise ValueError("Install and command directories must be separate, without nesting")
    marker = root / MARKER
    managed = False
    if root.exists() and any(root.iterdir()):
        managed = marker.is_file() and json.loads(marker.read_text(encoding="utf-8")).get("owner") == OWNER
        if not managed:
            raise ValueError(f"Refusing to replace an unmanaged directory: {root}")
    old_launcher = command.read_bytes() if command.exists() else None
    if old_launcher is not None:
        allowed = [f"# {OWNER}".encode(), f"@rem {OWNER}".encode()]
        script = str(app / "bin" / "venastine.py")
        script_token = f'"{script.replace("%", "%%")}"' if os.name == "nt" else shlex.quote(script)
        if (not managed or not any(line in allowed for line in old_launcher.splitlines()[:2])
                or script_token.encode() not in old_launcher):
            raise ValueError(f"Another command already exists at {command}; choose --bin-dir")
    if command.is_symlink() or app.is_symlink():
        raise ValueError("Refusing to replace an installation or command symlink")
    root.mkdir(parents=True, exist_ok=True)
    # Exclusive creation serializes installers; a crashed one leaves an explicit lock.
    lock = root / ".install.lock"
    with lock.open("x", encoding="utf-8") as handle:
        handle.write(str(os.getpid()))
    try:
        if not marker.exists():
            write_json(marker, {"owner": OWNER})
        commit = resolve_ref(ref)
        print(f"Installing {REPOSITORY} at {commit}\n  source: {app}\n  command: {command}", flush=True)
        with tempfile.TemporaryDirectory(prefix="download-", dir=root) as temporary:
            temporary = Path(temporary)
            archive = temporary / "source.zip"
            with request(f"https://codeload.github.com/{REPOSITORY}/zip/{commit}") as response, archive.open("wb") as output:
                shutil.copyfileobj(response, output)
            staged = temporary / "app"
            staged.mkdir()
            unpack(archive, staged)
            version = json.loads((staged / "package.json").read_text(encoding="utf-8"))["version"]
            # This whole user tier is already protected by the harness. A
            # sibling of app/ would leave the imported runtime writable when
            # a user's workspace contains the installation's parent directory.
            runtime = Path.home() / ".config/venastine/runtime" / ("github-" + uuid.uuid4().hex)
            python = runtime_python(runtime)
            print(f"  version: {version}\n  environment: {runtime}\nInstalling requirements.txt in an isolated environment"
                  f"{' with uv' if uv else ''}...", flush=True)
            installer = install_requirements(runtime, staged / "requirements.txt", uv, cwd=temporary)
            write_json(staged / RUNTIME, {"python": str(python), "commit": commit, "ref": ref, "installer": installer})
            bin_dir.mkdir(parents=True, exist_ok=True)
            first_run = not app.exists()
            backup = root / ("previous-" + uuid.uuid4().hex)
            previous_bench = None
            if not first_run:
                previous = json.loads((app / RUNTIME).read_text(encoding="utf-8"))
                with contextlib.suppress(OSError, ValueError):
                    previous_bench = json.loads((app / BENCH_RUNTIME).read_text(encoding="utf-8"))
                sync_config(previous["python"], app, "--mirror")
                app.rename(backup)
            try:
                staged.rename(app)
                command.write_text(new_launcher, encoding="utf-8", newline="\n")
                command.chmod(command.stat().st_mode | 0o111)
            except BaseException:
                if app.exists():
                    app.rename(temporary / "failed-app")
                if not first_run:
                    backup.rename(app)
                if old_launcher is not None:
                    command.write_bytes(old_launcher)
                elif command.exists():
                    command.unlink()
                raise
            sync_config(python, app, *(["--first-run"] if first_run else []))
        print(f"Installed {version} ({commit[:12]}).", flush=True)
        # After the harness is in place, and never fatal (install_bench).
        if bench:
            with tempfile.TemporaryDirectory(prefix="download-", dir=root) as temporary:
                bench_notes = install_bench(app, bin_dir, uv, previous_bench, cwd=temporary)
        else:
            bench_notes = []
            if owns_bench_command(bench_command(bin_dir), app):
                bench_command(bin_dir).unlink()
                bench_notes.append((False, "Removed the venastine-bench command an earlier install made "
                                           f"({NO_BENCH} or --no-bench)."))
        for warning, note in bench_notes:
            print(("Warning: " if warning else "") + note, file=sys.stderr if warning else sys.stdout, flush=True)
        # After the swap, and never fatal: the install is complete either way.
        by_name, notes = put_on_path(bin_dir, command, modify_path)
        for note in notes:
            print(note)
        if (app / "core" / "setup.py").is_file():
            print("With no model connected yet, the first launch opens a short setup.")
        print(f"Run from your project directory:\n  {'venastine' if by_name else command} --tui")
        return commit
    finally:
        lock.unlink()


def main(argv=None):
    # Read by every lookup below and inherited by every child.
    searched = full_paths(os.environ.get("PATH", "")) or full_paths(os.defpath)
    if searched:  # an empty PATH would itself name the current directory
        os.environ["PATH"] = searched
    if _is_windows():
        # Prevent child processes from resolving bare executables out of an
        # untrusted current directory. find_program is the same for `uv`.
        os.environ["NoDefaultCurrentDirectoryInExePath"] = "1"
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ref", default=os.environ.get("VENASTINE_REF", "main"), help="GitHub branch, tag, or full commit ID (default: main)")
    parser.add_argument("--install-dir", type=Path, default=Path(os.environ.get("VENASTINE_INSTALL_DIR", Path.home() / ".local/share/venastine")))
    parser.add_argument("--bin-dir", type=Path, default=Path(os.environ.get("VENASTINE_BIN_DIR", Path.home() / ".local/bin")))
    parser.add_argument("--no-modify-path", action="store_true",
                        default=os.environ.get(NO_MODIFY_PATH, "") not in ("", "0"),
                        help=f"leave PATH and shell startup files alone (or set {NO_MODIFY_PATH}=1)")
    parser.add_argument("--no-uv", action="store_true",
                        default=os.environ.get(NO_UV, "") not in ("", "0"),
                        help=f"install with pip even when uv is on PATH (or set {NO_UV}=1)")
    parser.add_argument("--no-bench", action="store_true",
                        default=os.environ.get(NO_BENCH, "") not in ("", "0"),
                        help=f"leave out the optional benchmark runner, venastine-bench (or set {NO_BENCH}=1)")
    args = parser.parse_args(argv)
    if sys.version_info < (3, 11):  # noqa: UP036 - standalone bootstrap must diagnose an older host
        parser.error("Python 3.11+ is required")
    try:
        install(args.ref, args.install_dir, args.bin_dir, modify_path=not args.no_modify_path,
                uv=None if args.no_uv else find_program("uv"), bench=not args.no_bench)
    except (OSError, ValueError, KeyError, zipfile.BadZipFile, subprocess.CalledProcessError) as error:
        print(f"Installation failed: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
