"""
security/git_hooks.py

ROADMAP_v3 §143 (batch 331). The files in a repository's WORKING TREE
that git runs on this machine, outside every sandbox, and the one answer
the file tools, the shell and the container read about them.

WHY. `.git` is read-only to the agent (§123, WD3): the file tools refuse a
write under it, the shell asks about a command naming it, and the
container mounts it read-only. That protected the folder git runs hooks
from by DEFAULT, and nothing else. Many projects move it: husky, and
teams' own `.githooks/` folders, set `core.hooksPath` to a folder in the
tree, and pre-commit and lefthook install a hook in `.git/hooks` that runs
the commands a file in the tree names. Measured (batch 331, as the review
before it found): with `core.hooksPath=.husky`, `write .husky/pre-commit`
was neither refused nor asked about, and the next `git commit` ran it on
the host.

WHAT COUNTS AS A HOOK FILE (§143 HK1, the owner's scope):

  * anything under the folder git runs hooks from, when `core.hooksPath`
    moves it out of `.git`. Git itself is asked (`hooks_dir_for`), so its
    own reading of the system, global and repository configuration, and
    of their includes, is the answer -- never a second parser of git's
    configuration syntax that could disagree with it;
  * anything under a `.husky` folder: husky 9 points the hooks path at
    `.husky/_`, whose scripts run `.husky/<hook>`, and earlier versions
    point it at `.husky` itself;
  * pre-commit's `.pre-commit-config.yaml` and lefthook's configuration
    files (`lefthook.yml`, `.lefthook-local.toml` and the rest), whose
    commands the hook those tools put in `.git/hooks` runs.

NOT a Makefile, package scripts or `.envrc`: those run when a person runs
them, and docs/SECURITY.md names them as documented risk (HK1).

BY NAME, CASE-FOLDED, ANYWHERE IN THE PATH, for `protected_segment`'s
reason (batch 146): `realpath` canonicalises only what already exists,
and a `write` creates. The fold costs a prompt for a `.HUSKY` folder on a
case-sensitive disk, which is the fail-closed direction.

THE THREE CONSUMERS (HK2-HK4). `file_ops` asks before a `write` or `edit`
to a hook file, or refuses it under `file_hook_write: refuse` (hardened);
the shell asks about a command that names one, as it does for `.git`; and
the container mounts the ones that exist read-only beside `.git`, under
the same `allow_git_writes` switch.

GIT IS RUN BY ABSOLUTE PATH (HK5), found in an absolute PATH entry and
only as `git.exe` on Windows, never in the current folder: that is the
launch folder, which the agent writes.
"""

from __future__ import annotations

import logging
import os
import re
import subprocess  # nosec B404 - runs one fixed git argv by absolute path
import threading
from collections import OrderedDict
from typing import Optional

from security.protected_paths import (
    folded_segments,
    nested_git_dirs,
    normalize_segment,
    write_protected_segment,
)

logger = logging.getLogger(__name__)

#: Folders whose every file a hook runs (husky's).
HOOK_FOLDER_NAMES = frozenset({".husky"})

#: lefthook reads any of these names, at the repository's top or in its
#: `.config/` folder: four stems, five formats.
_LEFTHOOK_STEMS = ("lefthook", ".lefthook", "lefthook-local", ".lefthook-local")
_LEFTHOOK_EXTENSIONS = ("yml", "yaml", "json", "jsonc", "toml")

#: Files whose commands a hook in `.git/hooks` runs.
HOOK_CONFIG_NAMES = frozenset(
    {".pre-commit-config.yaml"}
    | {f"{stem}.{ext}" for stem in _LEFTHOOK_STEMS
       for ext in _LEFTHOOK_EXTENSIONS})

_FOLDERS_FOLDED = folded_segments(HOOK_FOLDER_NAMES)
_CONFIGS_FOLDED = folded_segments(HOOK_CONFIG_NAMES)

#: How long the one git call may take. It reads a few small files; a git
#: that takes longer is not answering, and the name rules still apply.
GIT_SECONDS = 5

#: How many repositories' answers are held.
MAX_CACHED_REPOS = 256

#: The most hook mounts one container gets, in path order.
MAX_HOOK_MOUNTS = 32

#: Variables that would point git at another repository than the one its
#: current folder is in. The harness's own environment is not the agent's,
#: but a harness started from inside a git hook inherits them.
_GIT_LOCATION_VARS = ("GIT_DIR", "GIT_WORK_TREE", "GIT_COMMON_DIR",
                      "GIT_INDEX_FILE")

_cache: OrderedDict[str, tuple[tuple, Optional[str]]] = OrderedDict()
_cache_lock = threading.Lock()


def _parts(path: str) -> list[str]:
    return [part for part in re.split(r"[\\/]", path) if part]


def hook_name(path: str) -> Optional[str]:
    """The hook folder or configuration file *path* names, by name alone,
    or None: a `.husky` segment anywhere, or a last segment that is one of
    HOOK_CONFIG_NAMES. Case-folded. Asks nothing of the disk, so the
    shell's raw-token branch can ask it of text that resolves nowhere."""
    if not isinstance(path, str):
        return None
    parts = _parts(path)
    for part in parts:
        if normalize_segment(part) in _FOLDERS_FOLDED:
            return part
    if parts and normalize_segment(parts[-1]) in _CONFIGS_FOLDED:
        return parts[-1]
    return None


def _within(path: str, folder: str) -> bool:
    """*path* is *folder* or inside it, compared case-folded (the module
    docstring says why)."""
    path, folder = path.casefold(), folder.casefold()
    return path == folder or path.startswith(folder.rstrip("\\/") + os.sep)


def _repo_top(path: str) -> Optional[str]:
    """The nearest folder at or above *path* that holds a `.git` entry --
    a folder, or a worktree's or submodule's file -- or None."""
    current = path
    while True:
        if os.path.lexists(os.path.join(current, ".git")):
            return current
        parent = os.path.dirname(current)
        if parent == current:
            return None
        current = parent


def _stat_key(path: str) -> tuple:
    try:
        info = os.stat(path)
    except OSError:
        return (path, None, None)
    return (path, info.st_mtime_ns, info.st_size)


def _gitdir_named(git_file: str) -> Optional[str]:
    """The folder a worktree's or submodule's `.git` FILE names."""
    try:
        with open(git_file, encoding="utf-8", errors="replace") as handle:
            lines = handle.read(4096).splitlines()
    except OSError:
        return None
    if not lines or not lines[0].startswith("gitdir:"):
        return None
    named = lines[0][len("gitdir:"):].strip()
    return os.path.normpath(os.path.join(os.path.dirname(git_file), named))


def _signature(top: str) -> tuple:
    """What git's answer for the repository at *top* depends on that this
    process can see change: the repository's own configuration files and
    the user's global ones, by modification time and size. An include
    that names another file is not followed, which docs/SECURITY.md
    records."""
    git = os.path.join(top, ".git")
    files = [git]
    if os.path.isdir(git):
        files += [os.path.join(git, "config"),
                  os.path.join(git, "config.worktree")]
    else:
        gitdir = _gitdir_named(git)
        if gitdir:
            files += [os.path.join(gitdir, "config"),
                      os.path.join(gitdir, "config.worktree"),
                      os.path.join(gitdir, "commondir")]
            common = os.path.join(gitdir, "commondir")
            try:
                with open(common, encoding="utf-8", errors="replace") as handle:
                    named = handle.read(4096).strip()
                files.append(os.path.join(
                    os.path.normpath(os.path.join(gitdir, named)), "config"))
            except OSError:
                pass  # no commondir: not a linked worktree, no shared config
    configured = os.environ.get("GIT_CONFIG_GLOBAL")
    if configured:
        files.append(configured)
    else:
        files.append(os.path.join(os.path.expanduser("~"), ".gitconfig"))
        xdg = os.environ.get("XDG_CONFIG_HOME") or os.path.join(
            os.path.expanduser("~"), ".config")
        files.append(os.path.join(xdg, "git", "config"))
    return tuple(_stat_key(path) for path in files) + (
        os.environ.get("GIT_CONFIG_SYSTEM"),
        os.environ.get("GIT_CONFIG_NOSYSTEM"),
    )


def _host_git() -> Optional[str]:
    """git's absolute path, found in an ABSOLUTE `PATH` entry, or None.

    Never the current folder, which is the launch folder the agent
    writes, and on Windows only `git.exe` (HK5).
    """
    names = ("git.exe",) if os.name == "nt" else ("git",)
    for entry in os.environ.get("PATH", "").split(os.pathsep):
        entry = entry.strip().strip('"')
        if not entry or not os.path.isabs(entry):
            continue
        for name in names:
            candidate = os.path.join(entry, name)
            if os.path.isfile(candidate) and os.access(candidate, os.X_OK):
                return candidate
    return None


def _ask_git(top: str) -> Optional[str]:
    """The real path of the folder git runs hooks from for the repository
    at *top*, or None when that is under `.git` (the `.git` rule covers
    it), when git is not on PATH, or when it does not answer.

    `git rev-parse --git-path hooks` is git's own answer, `core.hooksPath`
    included: measured, it prints `.husky/_` when the hooks path is set to
    that and `.git/hooks` when it is not. `core.fsmonitor=false` for
    `file_mentions`' reason: no command a repository names runs here.
    """
    git = _host_git()
    if git is None:
        return None
    env = {name: value for name, value in os.environ.items()
           if name not in _GIT_LOCATION_VARS}
    try:
        # B603: an absolute executable and a fixed argv; nothing from the
        # model or the repository reaches it.
        done = subprocess.run(  # nosec B603
            [git, "-c", "core.fsmonitor=false", "rev-parse", "--git-path",
             "hooks"],
            cwd=top, env=env, stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            timeout=GIT_SECONDS, check=False)
    except (OSError, subprocess.SubprocessError) as exc:
        logger.warning("Could not ask git where %s runs hooks from: %s",
                       top, exc)
        return None
    if done.returncode != 0:
        return None
    answer = os.fsdecode(done.stdout[:4096]).strip()
    if not answer or "\n" in answer:
        return None
    hooks = os.path.realpath(os.path.join(top, answer))
    if write_protected_segment(hooks) is not None:
        return None
    return hooks


def hooks_dir_for(path: str) -> Optional[str]:
    """The real path of the folder git runs hooks from for the repository
    *path* belongs to, when `core.hooksPath` moves it out of `.git`; else
    None. *path* is a real path, and need not exist yet.

    One git call per repository, held until its configuration files
    change (`_signature`), because the shell asks this of every token of
    every command and the container of every repository it mounts.
    """
    if not isinstance(path, str) or not path:
        return None
    top = _repo_top(path)
    if top is None:
        return None
    signature = _signature(top)
    with _cache_lock:
        held = _cache.get(top)
        if held is not None and held[0] == signature:
            _cache.move_to_end(top)
            return held[1]
    hooks = _ask_git(top)
    with _cache_lock:
        _cache[top] = (signature, hooks)
        _cache.move_to_end(top)
        while len(_cache) > MAX_CACHED_REPOS:
            _cache.popitem(last=False)
    return hooks


def clear_cache() -> None:
    """Forget every repository's answer. Tests only."""
    with _cache_lock:
        _cache.clear()


def _named_reason(name: str) -> str:
    folded = normalize_segment(name)
    if folded in _FOLDERS_FOLDED:
        return f"husky runs the files in a {name} folder as git hooks"
    tool = ("pre-commit" if folded == ".pre-commit-config.yaml"
            else "lefthook")
    return f"{tool} runs the commands {name} names from a git hook"


def _hook_names_at(top: str) -> list[str]:
    """Every place at the top of the repository at *top* where a hook
    folder or configuration file would sit."""
    places = [os.path.join(top, name) for name in HOOK_FOLDER_NAMES]
    for name in HOOK_CONFIG_NAMES:
        places.append(os.path.join(top, name))
        places.append(os.path.join(top, ".config", name))
    return places


def _linked_hook(resolved: str, top: str) -> Optional[str]:
    """The hook name at *top* that is a LINK leading to *resolved* or a
    folder holding it, or None. A `.husky` that is a link to `scripts/`
    makes `scripts/pre-commit` the hook git runs, and the name rule alone
    sees only the link's own name."""
    for place in _hook_names_at(top):
        if not os.path.lexists(place):
            continue
        real = os.path.realpath(place)
        if os.path.normcase(real) == os.path.normcase(place):
            continue
        if _within(resolved, real):
            return os.path.basename(place)
    return None


def hook_reason(resolved: str, written: Optional[str] = None
                ) -> Optional[str]:
    """Why *resolved* is a file git runs on this machine, as a clause a
    person reads ("husky runs the files in a .husky folder as git hooks"),
    or None (HK1). *resolved* is a real path; *written* is the same path as
    the caller spelled it, before links were followed, when it has one --
    a `.husky/pre-commit` whose `.husky` is a link is still the file husky
    runs."""
    if not isinstance(resolved, str) or not resolved:
        return None
    for path in (resolved, written):
        name = hook_name(path) if isinstance(path, str) else None
        if name is not None:
            return _named_reason(name)
    hooks = hooks_dir_for(resolved)
    if hooks is not None and _within(resolved, hooks):
        return "git runs hooks from this folder (core.hooksPath)"
    top = _repo_top(resolved)
    if top is not None:
        linked = _linked_hook(resolved, top)
        if linked is not None:
            return _named_reason(linked)
    return None


def _husky_folder(path: str) -> Optional[str]:
    """The `.husky` folder *path* is in, or None: husky 9's hooks path is
    `.husky/_`, and the hooks it runs are one folder up."""
    current = path
    while True:
        if normalize_segment(os.path.basename(current)) in _FOLDERS_FOLDED:
            return current
        parent = os.path.dirname(current)
        if parent == current:
            return None
        current = parent


def hook_paths_in(workspace_real: str,
                  nested: Optional[list[str]] = None) -> list[str]:
    """The hook files and folders that EXIST inside *workspace_real*, as
    real paths, the outermost of any nested pair only, sorted (HK4).

    Looked for at the top of each repository the container could reach:
    the workspace's own (whose top may be above the workspace) and every
    nested one `nested_git_dirs` finds within its bounds -- pass that list
    as *nested* when the caller already has it. A hook name that is a link
    is mounted at its TARGET, when that is inside the workspace; nothing
    outside the workspace is mounted, and nothing that does not exist:
    Docker would make a missing bind source a root-owned folder, so a hook
    file a command creates where none was is not covered (docs/SECURITY.md
    says so).
    """
    if nested is None:
        nested = nested_git_dirs(workspace_real)
    tops = []
    if os.path.lexists(os.path.join(workspace_real, ".git")):
        tops.append(workspace_real)
    tops += [os.path.dirname(git) for git in nested]
    candidates: list[str] = []
    own = hooks_dir_for(workspace_real)
    if own is not None:
        candidates.append(own)
    for top in tops:
        hooks = hooks_dir_for(top)
        if hooks is not None:
            candidates.append(hooks)
        candidates += _hook_names_at(top)
    for hooks in list(candidates):
        husky = _husky_folder(hooks)
        if husky is not None:
            candidates.append(husky)
    found: set[str] = set()
    for candidate in candidates:
        if not os.path.exists(candidate):
            continue
        # A link's TARGET, when it is inside the workspace: that is the
        # file git runs, and a bind over the link itself would be
        # Docker's guess at which side was meant.
        real = os.path.realpath(candidate)
        if real == workspace_real or not _within(real, workspace_real):
            continue
        found.add(real)
    ordered = sorted(found, key=lambda path: (len(path), path))
    outermost: list[str] = []
    for path in ordered:
        if not any(_within(path, kept) for kept in outermost):
            outermost.append(path)
    return sorted(outermost)


def hook_readonly_mounts(workspace_real: str,
                         nested: Optional[list[str]] = None) -> list[str]:
    """Docker `-v` arguments binding each hook file and folder that exists
    read-only at its place under /workspace, at most MAX_HOOK_MOUNTS of
    them (HK4). A path with a `:` in it is left out and logged, for
    `nested_git_readonly_mounts`' reason."""
    args: list[str] = []
    for real in hook_paths_in(workspace_real, nested):
        if len(args) // 2 >= MAX_HOOK_MOUNTS:
            logger.warning("More than %d git hook files and folders; the "
                           "rest are not mounted read-only", MAX_HOOK_MOUNTS)
            break
        relative = os.path.relpath(real, workspace_real).replace(os.sep, "/")
        if ":" in relative or ":" in os.path.splitdrive(real)[1]:
            logger.warning("Not mounting %s read-only: its path has a colon",
                           relative)
            continue
        args += ["-v", f"{real}:/workspace/{relative}:ro"]
    return args
