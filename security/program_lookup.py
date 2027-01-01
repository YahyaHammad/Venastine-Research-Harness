"""
security/program_lookup.py

ROADMAP_v3 §146 (BN1-BN10). Where a program named without a folder is looked
for: on PATH, and never in the current folder.

Given a bare name such as `docker`, `git` or `pwsh`, Windows' CreateProcess
looks in the parent's current folder before it reads PATH, and on Windows
Python's `shutil.which` does too, with every PATHEXT extension. The harness
never changes its current folder, and since §123 that is the launch folder,
which is the workspace by default. CreateProcess, and `shutil.which` since
Python 3.12, leave the current folder out when the environment holds
`NoDefaultCurrentDirectoryInExePath` (measured on Windows with Python 3.13,
and with Node 22 for the npm launcher).

So the harness sets it, once, before anything it imports can start a program.
Importing `tools/builtin/shell.py` already starts `pwsh` and `powershell` to
see which exists (measured with an audit hook), which is why `main.py` calls
this ahead of its other imports rather than at the top of `main()`. One
setting covers every bare-name start in this process -- the container
runtime, git, the shell probe, the inert route's programs and MCP servers --
and every child that inherits the environment. `bin/venastine.mjs` sets the
same variable for the same reason before it looks for Python.

TWO PLACES THE VARIABLE ALONE DOES NOT REACH, both found in batch 358:

  * PYTHON 3.11's `shutil.which` never reads it and always looks in the
    current folder first. The file index asks it for `git`, so opening the
    TUI ran a `git.exe` from the launch folder; the MCP SDK asks it for each
    server's command. On 3.11 this module puts a `which` that follows the
    variable in its place (BN6). Delete that half when 3.11 is dropped.
  * AN MCP SERVER does not inherit this environment. The SDK hands it twelve
    variables and this is not one, so a server's launch script that names
    `node` ran the launch folder's copy, on every Python. `server_env` adds
    it to what the SDK is given (BN7).

AND PATH ITSELF CAN NAME THE CURRENT FOLDER, on any system (BN10, batch 359):
an empty entry, a `;;` or a `;` at the end, means it, as `.` does, and
`./node_modules/.bin` names a folder inside it. So this process's PATH keeps
its full paths and drops the rest, before anything is looked up. The user's
own settings are not touched. `bin/venastine.mjs` and `scripts/install.py`
run without this module and each hold the same rule.

Stdlib only, and nothing at import: this module is imported first.
"""

import functools
import os
import re
import shutil
import sys

#: The variable both lookups honour. Its presence is what counts: "0" works
#: as well as "1" (measured). An empty value does not, because setting one on
#: Windows deletes the variable, so the value written is never empty.
VARIABLE = "NoDefaultCurrentDirectoryInExePath"

#: Python 3.12 is the first whose `shutil.which` reads VARIABLE (BN6).
WHICH_IGNORES_IT = sys.version_info < (3, 12)


#: Windows' PATH, entry by entry. A quoted one may hold a `;`.
_WINDOWS_ENTRY = re.compile(r'(?:[^;"]|"[^"]*"?)+')

#: A path from its drive or its server. `\tools` is neither: it is on
#: whichever drive the current folder is on.
_WINDOWS_FULL = re.compile(r"[A-Za-z]:[\\/]|[\\/]{2}")


def full_paths(path: str, windows: bool) -> str:
    """PATH with the entries that are not full paths left out (BN10).

    Everything else is read against the current folder: an empty entry and
    `.` are that folder, and `bin`, `C:` or an unexpanded `~/bin` name one
    inside it or beside it. Quotes are looked through on Windows, where
    `cmd.exe` and Node read a quoted entry (measured); the entry is kept as
    it was written.
    """
    if windows:
        return ";".join(entry for entry in _WINDOWS_ENTRY.findall(path)
                        if _WINDOWS_FULL.match(entry.replace('"', "")))
    return ":".join(entry for entry in path.split(":")
                    if entry.startswith("/"))


def _keep_full_paths() -> None:
    """Hold this process's PATH to `full_paths` (BN10).

    A PATH that is unset, or that has nothing left, falls back to Python's
    own default, held to the same rule: on Windows that default begins with
    the current folder. PATH is written only when that changes it.
    """
    windows = os.name == "nt"
    before = os.environ.get("PATH") or os.defpath
    after = full_paths(before, windows) or full_paths(os.defpath, windows)
    if after != os.environ.get("PATH", before):
        os.environ["PATH"] = after


def keep_current_folder_out() -> bool:
    """Keep the current folder out of every lookup of a program named
    without a folder: on every system by what PATH holds (BN10), on Windows
    by VARIABLE too (BN1), and there on Python 3.11 by a `shutil.which` that
    follows it (BN6).

    Returns whether it set VARIABLE, which means nothing off Windows, where
    a lookup reads PATH alone.
    """
    _keep_full_paths()
    if os.name != "nt":
        return False
    os.environ[VARIABLE] = "1"
    if WHICH_IGNORES_IT and not hasattr(shutil.which, "follows_variable"):
        shutil.which = following_the_variable(shutil.which)
    return True


def following_the_variable(original):
    """Python 3.11's `shutil.which`, *original*, made to leave the current
    folder out while VARIABLE is set, as 3.12's does (BN6).

    3.11 puts the current folder at the front of the search unless the path
    it was given already names it. So it is given one that names it LAST:
    everything on PATH is tried first, and an answer from the current folder
    then means nothing on PATH had the program. That answer is dropped.

    The search stays the standard library's own -- PATHEXT, the access check
    and the order are not copied here. What 3.12 leaves alone is left alone:
    a command that names a folder, a mode that does not ask for a program,
    and a path handed to it that names the current folder itself. This
    process's own PATH names it nowhere (BN10).
    """
    @functools.wraps(original)
    def which(cmd, mode=os.F_OK | os.X_OK, path=None):
        if (os.path.dirname(cmd) or not mode & os.X_OK
                or not os.environ.get(VARIABLE)):
            return original(cmd, mode, path)
        searched = os.environ.get("PATH", os.defpath) if path is None else path
        searched = os.fsdecode(searched)
        if not searched or os.curdir in searched.split(os.pathsep):
            return original(cmd, mode, path)
        found = original(cmd, mode, searched + os.pathsep + os.curdir)
        if found and os.fsdecode(os.path.dirname(found)) == os.curdir:
            return None
        return found

    which.follows_variable = True
    return which


def server_env(env: dict) -> dict:
    """The environment to hand the MCP SDK for a server whose `mcp.json`
    entry has *env*: the same, with VARIABLE set on Windows (BN7).

    The entry has the last word (the owner's choice). One that names the
    variable, in any case, is passed as it is, and an EMPTY value takes the
    variable out: in a child's environment an empty one still counts as set
    (measured), so passing it on would be a switch that does nothing.

    A value that is not an object is passed on too. The SDK refuses it, and
    its refusal is what names the server's mistake.
    """
    if os.name != "nt" or not isinstance(env, dict):
        return env
    named = [key for key in env if key.upper() == VARIABLE.upper()]
    if not named:
        return {**env, VARIABLE: "1"}
    if all(env[key] == "" for key in named):
        return {key: value for key, value in env.items() if key not in named}
    return env
