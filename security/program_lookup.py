"""
security/program_lookup.py

ROADMAP_v3 §146 (BN1-BN5). Where Windows looks for a program named without
a folder.

Given a bare name such as `docker`, `git` or `pwsh`, Windows' CreateProcess
looks in the parent's current folder before it reads PATH, and on Windows
Python's `shutil.which` does too, with every PATHEXT extension. The harness
never changes its current folder, and since §123 that is the launch folder,
which is the workspace by default. Both lookups leave the current folder out
when the environment holds `NoDefaultCurrentDirectoryInExePath` (measured on
Windows with Python 3.13, and with Node 22 for the npm launcher).

So the harness sets it, once, before anything it imports can start a program.
Importing `tools/builtin/shell.py` already starts `pwsh` and `powershell` to
see which exists (measured with an audit hook), which is why `main.py` calls
this ahead of its other imports rather than at the top of `main()`. One
setting covers every bare-name start in this process -- the container
runtime, git, the shell probe, the inert route's programs and MCP servers --
and every child that inherits the environment. `bin/venastine.mjs` sets the
same variable for the same reason before it looks for Python.

Stdlib only, and nothing at import: this module is imported first.
"""

import os

#: The variable both lookups honour. Its presence is what counts: "0" works
#: as well as "1" (measured). An empty value does not, because setting one on
#: Windows deletes the variable, so the value written is never empty.
VARIABLE = "NoDefaultCurrentDirectoryInExePath"


def keep_current_folder_out() -> bool:
    """On Windows, set VARIABLE in this process's environment so that no
    program named without a folder is found in the current folder (BN1).

    Returns whether it set anything. Elsewhere it does nothing: a POSIX
    lookup reads PATH alone (§146's gap register names the PATH entry that
    would change that).
    """
    if os.name != "nt":
        return False
    os.environ[VARIABLE] = "1"
    return True
