"""
tools/builtin/file_ops.py

Three file-operation tools — read, write, edit — confined to a
configurable workspace directory. Registered as three separate tools
to match config.ToolPermissions' three separate boolean fields (read /
write / edit), so review/audit agents can be given read access without
write or edit.

A fourth, view_image (ROADMAP_v3 §81), reads an image and attaches it
to its own result rather than returning text. It follows read's path
rules exactly, with its own permission row so it can be enabled apart
from read. See view_image_run for where the bytes go.

SECURITY MODEL (ROADMAP §6, deviated per user decision):
  Paths within WORKSPACE_DIR are auto-approved (unless the matching
  ToolApprovals boolean is True, which forces approval even inside the
  workspace). Paths outside WORKSPACE_DIR always require user approval
  — they are NOT hard-rejected, so an operator can grant one-off access
  to files outside the workspace. Symlinks and '..' segments are always
  resolved via os.path.realpath before any check, so a path that looks
  inside the workspace but resolves outside it is treated as outside.

  A LINK OUT OF THE WORKSPACE (ROADMAP_v3 §142, batch 330). A path that
  is inside the workspace AS WRITTEN and outside it once its links are
  followed -- `notes/todo.md` that is really a link to ~/.bashrc, from a
  cloned repository or made by a sandboxed command -- is the one shape the
  two rules above cannot show a person: the prompt named the path the
  model typed, and the path looked local. `file_link_escape` in config.yaml
  decides it: `ask` (shipped) asks with a computed warning naming the real
  file, which both shells mark; `refuse` refuses it before any prompt and
  again in the handler. `file_outside_warning` puts the same mark on every
  prompt about a path outside the workspace. `link_escape` is the one
  predicate, and `_written_and_resolved` the one computation under it and
  under `resolve_path`, so the two cannot disagree about a path.

  THE HANDLER DECIDES ON THE PATH IT USES (§142, LE6, LE7). The approval
  check resolved the path once and the handler resolves it again, so a link
  swapped in between turned a write approved as inside the workspace into
  one outside it (measured: 374 of 914 such writes landed outside under a
  racing swap). Each handler now refuses a target outside the workspace
  unless a PERSON approved this call -- `approved`, injected by dispatch()
  from its own gate, never from the params -- and on Linux and macOS
  reaches a file inside the workspace through directory handles opened
  without following a link (`json_store.write_text_beneath`, `open_beneath`),
  so a swap after that check fails the call rather than redirecting it.
  Windows has no such handles and keeps the path-based I/O after the check;
  a link a container makes is not one Windows follows (ROADMAP_v3 SS45).

  A FILE GIT RUNS (ROADMAP_v3 §143, batch 331). `.git` is refused to
  `write` and `edit`, and git also runs files the working tree holds: the
  folder `core.hooksPath` names, a `.husky` folder, and pre-commit's and
  lefthook's configuration (`security/git_hooks.py` says which). A write
  or an edit to one asks whatever `tool_approvals` says, with a warning
  naming why, or is refused under `file_hook_write: refuse` (hardened); a
  handler reached unapproved with one refuses. `read` is unaffected.

  `/workspace/x` IS INSIDE (ROADMAP_v3 §96, batch 263): it is the
  container's name for `<workspace>/x`, and resolve_path maps it there
  while a tool that starts shell commands is enabled. Every other path
  outside the workspace still asks, the owner's choice: a prompt is how
  this layer avoids saying whether a file exists before anyone said yes.

  PROTECTED SEGMENTS (security/protected_paths.py) are the one hard
  deny, and the exception to both rules above: any path -- inside or
  outside the workspace -- that resolves into `.venastine/` is refused
  by the refusal_check before approval and re-tested in all three
  handlers, whatever the ToolApprovals booleans say. Case-folded since
  batch 146, because `realpath` only canonicalises a spelling for a
  path that already EXISTS -- which is not the state a `write` is in.

  WHAT THE DENY RESTS ON, AND THE ONE SHAPE IT CANNOT SEE. It rests on
  `realpath`, so a symlink and a junction into `.venastine/` both arrive
  as the real thing. A HARDLINK does not: it is not a link to anything,
  it is the file, and `realpath` returns the path it was given. Batch 146
  measured a `write` through a hardlinked name putting an mcpServers
  object into a protected `settings.json` whose direct spelling is
  refused. The write half is closed -- `json_store.write_text_atomic`
  replaces the name rather than writing through it, so the link breaks
  and the other name keeps its bytes -- and the READ half is not. A
  `read` through a hardlink into `.venastine/` still serves the file,
  and nothing available here can tell: enumerating a file's other names
  is per-platform, and refusing every multiply-linked file would deny
  ordinary ones. Filed in docs/TECHNICAL_DEBT.md rather than left to be
  found, with the same answer the sandbox reached for a link it cannot
  resolve.

BYTES, NOT TEXT, ON THE WRITE PATHS (batch 146):
  All three used to open with mode "w" and no `newline=`, so Python
  translated every "\n" to os.linesep. On Windows `write` could not
  reproduce a file it had just read, and `edit` replacing one span of an
  LF file rewrote every line ending in it -- 2,910 of them in this
  repository's own AGENTS.md. `edit` now reads with `newline=""` as well,
  so the match runs against the file's real bytes, and retries an
  LF-spelled `old_text` translated when the file is CRLF: the model
  cannot see a file's endings through `read` (which joins with "\n"
  whatever it found), so a span it spells from what it was shown has to
  be able to match.

READ TOOL PAGINATION (deviated from ROADMAP §6):
  The read tool accepts offset (lines to skip) and count (lines to
  read). count is clamped to config.MAX_READ_LINES with a note in the
  response (not a hard error). Output is also truncated at
  config.MAX_READ_CHARS with a note. Files larger than
  config.MAX_FILE_SIZE_BYTES are rejected before opening to prevent
  memory exhaustion (especially on the markitdown path, which loads
  the whole file).

RICH FORMAT SUPPORT (deviated from ROADMAP §6):
  For binary/rich extensions (.pdf, .docx, .pptx, etc.) the read tool
  uses markitdown to convert to markdown before applying line/char
  truncation. Plain-text extensions use open() directly.
"""

from __future__ import annotations

import base64
import logging
import os
import re
import tempfile
from typing import Optional

from pydantic import BaseModel, Field

import config
import credentials
import json_store
from json_store import write_text_atomic
from security import git_hooks
from security.protected_paths import (
    hardlinked_segment,
    protected_segment,
    write_protected_segment,
)
from security.sandbox import CONTAINER_WORKSPACE
from tools.base import invalid_params

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# ---- Path helpers ---------------------------------------------------------
# ---------------------------------------------------------------------------

WORKSPACE_ROOT = os.path.realpath(config.WORKSPACE_DIR)

_RICH_EXTENSIONS = frozenset({
    ".pdf", ".docx", ".pptx", ".xlsx", ".xls",
    ".html", ".htm", ".epub", ".ipynb",
})


def resolve_path(user_path: str) -> str:
    """Resolve *user_path* relative to WORKSPACE_ROOT via realpath.

    Handles ``..`` segments and symlinks. Does NOT reject paths that
    land outside the workspace — that decision belongs to the approval
    layer (``_file_approval_check``), not to path resolution.

    PUBLIC since batch 41 (X4). The TUI has to read the file a `write`
    or an `edit` is about to change in order to show the diff, and it
    must land on the same file the tool will — a second
    ``os.path.join(WORKSPACE_ROOT, ...)`` at the call site is this
    project's canonical producer/consumer bug, and here it would mean a
    diff of one file beside an edit to another.

    THE CONTAINER'S SPELLING (ROADMAP_v3 §96, CW1-CW3). The shell runs
    in a container that mounts the workspace at `/workspace`, so the
    paths the model sees there -- `pwd`, a build's error lines -- name
    workspace files as `/workspace/x`. These tools run on the host, where
    that path is somewhere else or nowhere: until batch 263 such a call
    asked to leave the workspace and then failed on a file that was
    there all along. So `/workspace/x` resolves to `<workspace>/x`, here
    and nowhere else, which is what makes the approval check, the four
    handlers, the protected deny and the TUI's diff agree on it.

    Only while a tool that starts commands is enabled (CW1), because that
    is where the model learns the spelling. Only when the host's own
    reading of the path lands OUTSIDE the workspace, so a host whose
    workspace really lives under `/workspace` keeps its meaning, and only
    when the mapped path lands INSIDE it, so `..` or a link out of it
    keeps the prompt it had (CW2).
    """
    return _written_and_resolved(user_path)[1]


def _written_and_resolved(user_path: str) -> tuple[str, str]:
    """`(written, resolved)` for *user_path*: the path as WRITTEN -- the
    workspace join, normalised, which `..` moves and a link does not -- and
    the path `realpath` reaches by following every link (ROADMAP_v3 §142,
    LE1).

    ONE COMPUTATION FOR BOTH, and `resolve_path` is its second half, so the
    §96 mapping is chosen once and the two can only ever describe the same
    spelling: a `/workspace/x` the resolution mapped is written as
    `<workspace>/x`, and one it left alone is written as itself.
    """
    joined = os.path.join(WORKSPACE_ROOT, user_path)
    host = os.path.realpath(joined)
    rest = _container_remainder(user_path)
    if rest is None or _inside(host) or not _shell_starts_commands():
        return os.path.normpath(joined), host
    mapped_join = os.path.join(WORKSPACE_ROOT, rest)
    mapped = os.path.realpath(mapped_join)
    if _inside(mapped):
        return os.path.normpath(mapped_join), mapped
    return os.path.normpath(joined), host


def _container_remainder(user_path: str) -> Optional[str]:
    """What follows the container's mount point in *user_path*, or None
    when the path is not spelled from it.

    The mount point is a whole SEGMENT: `/workspace` and `/workspace/x`
    are the container's spelling and `/workspacefoo` is not. Leading
    slashes are dropped from the remainder because POSIX folds a run of
    them into one -- `/workspace//x` is `/workspace/x` in the container --
    while `os.path.join` would read the second as a new root.
    """
    if user_path == CONTAINER_WORKSPACE:
        return ""
    if user_path.startswith(CONTAINER_WORKSPACE + "/"):
        return user_path[len(CONTAINER_WORKSPACE):].lstrip("/")
    return None


def _shell_starts_commands() -> bool:
    """Whether any tool that runs a command in the container may be
    called (§96 CW1): the same four `shell_approval_mode` governs, asked
    through `is_tool_allowed`, so a hosted deployment that refuses them
    maps nothing either."""
    from security.permissions import APPROVAL_BY_SHELL_MODE, is_tool_allowed

    return any(is_tool_allowed(name) for name in APPROVAL_BY_SHELL_MODE)


def _inside(resolved: str) -> bool:
    return resolved == WORKSPACE_ROOT or resolved.startswith(WORKSPACE_ROOT + os.sep)


def _is_within_workspace(user_path: str) -> bool:
    return _inside(resolve_path(user_path))


def _written_inside(written: str) -> bool:
    """`_inside` for a path as WRITTEN, compared the way the filesystem
    compares names. A resolved path is canonical already; a written one is
    the model's spelling, and on Windows `C:\\USERS\\...` names the same
    folder as the workspace's own spelling of it."""
    root = os.path.normcase(WORKSPACE_ROOT)
    path = os.path.normcase(written)
    return path == root or path.startswith(root + os.sep)


def link_escape(user_path: str) -> Optional[tuple[str, str]]:
    """`(written, resolved)` when *user_path* leaves the workspace through a
    link, else None (ROADMAP_v3 §142, LE1).

    Inside as WRITTEN and outside once its links are followed. `link/../x`
    counts, since POSIX follows the link before the `..`. A path written
    outside the workspace (`/data/x`, `../x`) is not this case: a person can
    see where it goes, and it asks as §6 always had it ask.
    """
    if not isinstance(user_path, str):
        return None
    return _escape_of(_written_and_resolved(user_path))


def _escape_of(paths: tuple[str, str]) -> Optional[tuple[str, str]]:
    """`link_escape`'s answer for a `(written, resolved)` already computed,
    so a handler asks it of the one resolution it then uses."""
    written, resolved = paths
    if _written_inside(written) and not _inside(resolved):
        return written, resolved
    return None


def _file_approval_check(tool_name: str, params: dict) -> bool:
    """Path-dependent approval policy for read / write / edit.

    Outside workspace → always True (ask user).
    Within workspace  → defer to the matching ToolApprovals boolean
                        (False = auto-approved, True = still ask).

    TOTAL over any JSON object, which it was not until batch 146: a
    `{"path": null}` is well-formed, so `params.get("path", "")` returns
    None rather than the default -- the key IS present -- and
    `os.path.join(WORKSPACE_ROOT, None)` raised a TypeError out of a gate
    that runs ABOVE dispatch()'s containment. tools/base.py carries the one
    copy of what that costs; shell.py's gate has said "total, like
    everything else the gate calls" for a long time, and these two were the
    exception.

    True for a path it cannot read, because ASKING is the fail-closed
    direction for a predicate that can only tighten. In practice the
    refusal_check answers first and the call never arrives here.
    """
    if not isinstance(params, dict):
        return True
    path = params.get("path", "")
    if not isinstance(path, str):
        return True
    paths = _written_and_resolved(path)
    if not _inside(paths[1]):
        return True
    # ROADMAP_v3 §143 (HK2). A write or an edit to a file git runs on this
    # machine asks whatever `tool_approvals` says: inside the workspace is
    # not inside the sandbox for a file the next commit runs.
    if tool_name in _WRITING_TOOLS and _hook_of(paths) is not None:
        return True
    approvals = config.ToolApprovals()
    return getattr(approvals, tool_name, False)


#: The file tools that write, which the hook rule (§143) applies to.
_WRITING_TOOLS = frozenset({"write", "edit"})


# ===========================================================================
# ---- Protected segments (.venastine/) -------------------------------------
# ===========================================================================

def _protected_path_error(user_path: str, *, writing: bool = False,
                          paths: Optional[tuple[str, str]] = None,
                          ) -> Optional[str]:
    """Why *user_path* must be refused outright, or None.

    Shared by the refusal_check and all three handlers so the decision
    and its wording cannot drift between the pre-approval answer and the
    backstop. resolve_path BEFORE the segment test, so `..` travel and a
    symlink are caught the same way _is_within_workspace catches them.

    Unconditional on workspace membership, like project_docs'
    `_is_readable_doc`: the segment is denied wherever the path lands,
    because `.venastine/` holds mcp.json -- which names commands the
    harness spawns at startup -- and skills/ and agents/ content that is
    injected into system prompts. Workspace membership is the wrong
    question here: with AGENT_WORKSPACE pointed at the project the
    directory is INSIDE the workspace and _file_approval_check would
    auto-approve every call against it.

    A HARDLINK IS A SECOND NAME, NOT A PATH, so resolving cannot reach it
    (TECHNICAL_DEBT 90, batch 160): `hardlinked_segment` asks whether a
    multiply-linked file is the same file as one under the project's or the
    workspace's protected directory, and the answer is refused in the same
    words. Until then a `read` through one served the protected file.

    `paths` (ROADMAP_v3 §142, LE6): the `(written, resolved)` a handler
    computed ONCE and is about to use, so the deny is decided on the very
    path the I/O touches rather than on a second resolution a link swapped
    in between could make differ. The refusal_check passes nothing and the
    two are computed here.
    """
    paths = _written_and_resolved(user_path) if paths is None else paths
    resolved = paths[1]
    segment = protected_segment(resolved)
    via = "the path resolves into"
    if segment is None:
        segment = hardlinked_segment(resolved, _protected_roots())
        via = "the path is a hard link to a file in"
    if segment is None:
        refused = None
        if writing:
            refused = (_git_write_error(resolved)
                       or _hook_write_error(user_path, paths)
                       or _windows_ambiguous_path_error(user_path, paths))
        return refused or _link_escape_error(user_path, paths)
    return (
        f"Refused: {via} '{segment}/', which holds this "
        "harness's own configuration and trust-gated content (settings.json, "
        "mcp.json, skills, agents). It is denied however the file tools are "
        "called."
    )


def _windows_ambiguous_path_error(user_path: str,
                                  paths: tuple[str, str]) -> Optional[str]:
    """Refuse Windows write/edit paths whose components carry trailing dots,
    trailing spaces, or NTFS alternate data stream colons (`:`).

    Win32 silently strips trailing dots and spaces when creating files or
    directories and resolves `:stream` suffixes to alternate data streams,
    while `os.path.realpath` leaves non-existent components unchanged.
    Protected/hook checks already normalize these spellings across all
    platforms; refusing them outright on Windows closes the same ambiguity
    for every write/edit path.
    """
    if os.name != "nt":
        return None
    for candidate in (user_path, paths[0]):
        if not isinstance(candidate, str):
            continue
        _, tail = os.path.splitdrive(candidate)
        for part in re.split(r"[\\/]", tail):
            if not part or part in (".", ".."):
                continue
            if ":" in part or part.endswith(".") or part.endswith(" "):
                return (
                    f"Refused: {_quoted(user_path)} contains a trailing dot, "
                    f"trailing space, or NTFS stream separator (':') in "
                    f"path component {_quoted(part)}, which Windows silently "
                    f"rewrites on disk. Use the canonical filename instead."
                )
    return None


def _git_write_error(resolved: str) -> Optional[str]:
    """Why a WRITE to *resolved* is refused for being under `.git`, or
    None (ROADMAP_v3 §123, WD3).

    Writes only: `read` serves history, which is what `.git` is for.
    Lifted by `allow_git_writes`, read through the frozen posture.
    """
    from security import posture

    if posture.current().allow_git_writes:
        return None
    segment = write_protected_segment(resolved)
    if segment is None:
        return None
    return (
        f"Refused: the path is inside '{segment}/'. Git runs hooks from it "
        f"and reads the commands its configuration names, on this machine "
        f"and outside any sandbox, so a file written there can run at the "
        f"next git command. The file tools read it but do not write it; "
        f"allow_git_writes in config.yaml lifts this."
    )


def _hook_of(paths: tuple[str, str]) -> Optional[str]:
    """Why the file a `(written, resolved)` pair names is one git runs on
    this machine, or None (ROADMAP_v3 §143, HK1): asked of the resolved
    path and of the path as written, so a `.husky` that is a link still
    counts."""
    return git_hooks.hook_reason(paths[1], paths[0])


def _hook_write_error(user_path: str,
                      paths: tuple[str, str]) -> Optional[str]:
    """Why a WRITE to *user_path* is refused for being a file git runs, or
    None (ROADMAP_v3 §143, HK2). Only under `file_hook_write: refuse`,
    which hardened sets; under `ask` the same write asks, with the warning
    `approval_view` builds. In the funnel the refusal_check and both
    writing handlers share, `_link_escape_error`'s shape."""
    from security import posture

    if posture.current().file_hook_write != posture.HOOK_WRITE_REFUSE:
        return None
    reason = _hook_of(paths)
    if reason is None:
        return None
    return (
        f"Refused: {_quoted(user_path)} is a file git runs on this machine at "
        f"the next commit, outside every sandbox ({reason}), and "
        f"file_hook_write in config.yaml is set to refuse writing such a "
        f"file. Leave it as it is, or ask the user to make the change."
    )


def _link_escape_error(user_path: str,
                       paths: tuple[str, str]) -> Optional[str]:
    """Why *user_path* is refused for leaving the workspace through a link,
    or None (ROADMAP_v3 §142, LE2). Only under `file_link_escape: refuse`;
    under `ask` the same path asks, with the warning `approval_view` builds.

    In the funnel the refusal_check and all four handlers share, so the
    pre-approval answer and the backstop are one decision. The refusal names
    the real target, so the model can name it outright -- which asks, in
    plain sight, as any path outside the workspace does.
    """
    from security import posture

    if posture.current().file_link_escape != posture.LINK_ESCAPE_REFUSE:
        return None
    escape = _escape_of(paths)
    if escape is None:
        return None
    return (
        f"Refused: {_quoted(user_path)} is inside the workspace as written, "
        f"but a link in it leads to {_quoted(escape[1])}, outside the "
        f"workspace, and file_link_escape in config.yaml is set to refuse "
        f"such a path. To use that file, name it by its real path, which "
        f"asks the user."
    )


def _quoted(path: str) -> str:
    """*path* quoted for a sentence a person reads, every character that
    is not printable -- a control, a bidi override, a zero-width mark --
    shown as its escape. A link's NAME is the attacker's to choose, and the
    warning it sits in is the thing it would want to hide."""
    shown = "".join(
        ch if ch.isprintable() else ch.encode("unicode_escape").decode("ascii")
        for ch in str(path))
    return f"'{shown}'"


#: What each tool does to its file, for the notice's sentence.
_VERBS = {"read": "reads", "view_image": "attaches the image",
          "write": "writes", "edit": "edits"}


def approval_view(tool_name: str, params) -> tuple[Optional[str], bool]:
    """`(notice, warning)` for a prompt about one file-tool call
    (ROADMAP_v3 §142, LE3, LE4): what the harness computed about where the
    path goes, and whether the shells mark the prompt with a warning.

    ONE FUNCTION FOR BOTH HOOKS, `approval_notice_for` and
    `request_payload_for`, so a prompt cannot carry the warning's mark over
    a notice that does not explain it, or the reverse.

      * a link out of the workspace: the warning, naming the real file;
      * a path written outside it: the resolved file, in a plain line, or
        in the warning's form under `file_outside_warning`;
      * inside it (asked because `tool_approvals` says so): nothing.

    The notice is ASCII apart from the paths, and the paths are `_quoted`:
    the mark itself is each shell's to draw, because a CLI whose stdout
    cannot encode one would raise on it.
    """
    from security import posture

    if not isinstance(params, dict) or not isinstance(params.get("path"), str):
        return None, False
    path = params["path"]
    verb = _VERBS.get(tool_name, "uses")
    paths = _written_and_resolved(path)
    resolved = paths[1]
    notices: list[str] = []
    warning = False
    escape = _escape_of(paths)
    if escape is not None:
        notices.append(
            f"WARNING: {_quoted(path)} is a link out of the workspace. It is "
            f"inside the workspace as written, but this call {verb} "
            f"{_quoted(escape[1])}, which is OUTSIDE it. Allow it only if "
            f"that is the file you mean.")
        warning = True
    elif not _inside(resolved):
        if posture.current().file_outside_warning:
            notices.append(f"WARNING: this call {verb} {_quoted(resolved)}, "
                           f"which is OUTSIDE the workspace.")
            warning = True
        else:
            notices.append(f"This call {verb} {_quoted(resolved)}, outside "
                           f"the workspace.")
    # ROADMAP_v3 §143 (HK2): the warning says what makes this file different
    # from any other in the workspace.
    hook = _hook_of(paths) if tool_name in _WRITING_TOOLS else None
    if hook is not None:
        notices.append(
            f"WARNING: this call {verb} {_quoted(path)}, a file git runs on "
            f"this machine at your next commit, outside every sandbox: "
            f"{hook}. Allow it only if you mean to change what runs there.")
        warning = True
    return (" ".join(notices) or None), warning


def approval_notice_for(tool_name: str):
    """ToolSpec.approval_notice for one of the four file tools."""
    def notice(params, _context=None) -> Optional[str]:
        return approval_view(tool_name, params)[0]
    return notice


def request_payload_for(tool_name: str):
    """ToolSpec.request_payload for one of the four file tools: `warning`
    rides the approval request to both shells, which mark the prompt."""
    def payload(params, _context=None) -> dict:
        return {"warning": True} if approval_view(tool_name, params)[1] else {}
    return payload


def _handler_target(user_path: str, approved: bool, *,
                    writing: bool) -> tuple[Optional[str], Optional[str]]:
    """`(resolved, None)` -- the one path this handler may touch -- or
    `(None, why not)` (ROADMAP_v3 §142, LE6).

    RESOLVED ONCE, and every question asked of that one value: the
    protected deny and LE2's refusal, as the refusal_check answered them,
    then the question the approval check answered, and then the I/O itself.
    A handler that resolved to check and again to write left the gap a
    swapped link went through (measured: 149 of 857 auto-approved writes
    still landed outside when only the check moved here).

    A target outside the workspace is touched only when a PERSON approved
    this call. The approval check asks about every path outside the
    workspace, so a handler reached unapproved with one is a handler whose
    path changed after the check -- a link made or moved in between -- and
    the call stops rather than following it out. A target inside goes
    through `json_store`'s handles where the platform has them (LE7), so a
    link swapped in after THIS resolution fails the I/O instead.
    """
    paths = _written_and_resolved(user_path)
    refused = _protected_path_error(user_path, writing=writing, paths=paths)
    if refused is not None:
        return None, refused
    resolved = paths[1]
    # ROADMAP_v3 §143 (HK2). The approval check asks about every write to a
    # file git runs, so one that reached here unapproved is one whose path
    # became such a file after the check, or a caller that skipped the gate.
    if writing and not approved:
        hook = _hook_of(paths)
        if hook is not None:
            return None, (
                f"Refused: {_quoted(user_path)} is a file git runs on this "
                f"machine at the next commit, outside every sandbox ({hook}), "
                f"and this call was not approved by the user, so nothing was "
                f"written.")
    if _inside(resolved) or approved:
        return resolved, None
    action = "written" if writing else "read"
    return None, (
        f"Refused: {_quoted(user_path)} was inside the workspace when this "
        f"call was checked, so it ran without asking, and now it leads to "
        f"{_quoted(resolved)}, outside the workspace. A link in the path was "
        f"made or moved in between, so nothing was {action}."
    )


def _read_bytes_inside(resolved: str, limit: int) -> bytes:
    """At most `limit + 1` bytes of *resolved*, a file inside the workspace,
    through `json_store.open_beneath` where the platform has handles (LE7),
    and by path elsewhere. One byte past the limit, so a caller that sized
    the file first can see one that grew after it looked."""
    if json_store.beneath_supported():
        fd = json_store.open_beneath(WORKSPACE_ROOT, resolved)
        with os.fdopen(fd, "rb") as handle:
            return handle.read(limit + 1)
    with open(resolved, "rb") as handle:
        return handle.read(limit + 1)


def _read_file_bytes(resolved: str,
                     limit: Optional[int] = None) -> bytes:
    """`_read_bytes_inside` for a path inside the workspace; a person
    approved one outside it, which is read where it is. `limit` defaults to
    `max_file_size_bytes`, the ceiling every caller sized against."""
    limit = config.MAX_FILE_SIZE_BYTES if limit is None else limit
    if _inside(resolved):
        return _read_bytes_inside(resolved, limit)
    with open(resolved, "rb") as handle:
        return handle.read(limit + 1)


def _read_text(resolved: str, *, newline: Optional[str] = None,
               errors: str = "replace") -> str:
    """The text of *resolved*: the bytes `_read_file_bytes` reads, decoded as
    `open(..., encoding="utf-8", errors=errors, newline=newline)` would have
    decoded them -- universal newlines unless `newline=""`."""
    text = _read_file_bytes(resolved).decode("utf-8", errors=errors)
    if newline is None:
        text = text.replace("\r\n", "\n").replace("\r", "\n")
    return text


def _read_rich_resolved(resolved: str) -> str:
    """`_read_rich` on the bytes `_read_file_bytes` read, so a rich format
    is converted from what the descriptor saw rather than from a name a link
    could have moved since (LE7). markitdown takes a path, so the bytes go
    through a private temp file with the same extension, removed after."""
    data = _read_file_bytes(resolved)
    suffix = os.path.splitext(resolved)[1]
    fd, temp = tempfile.mkstemp(suffix=suffix, prefix="venastine-read-")
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
        return _read_rich(temp)
    finally:
        try:
            os.unlink(temp)
        except OSError:
            pass


def _write_text(resolved: str, content: str) -> None:
    """`write_text_atomic`, through handles for a file inside the workspace
    where the platform has them (LE7)."""
    if _inside(resolved) and json_store.beneath_supported():
        json_store.write_text_beneath(WORKSPACE_ROOT, resolved, content)
    else:
        write_text_atomic(resolved, content)


def _protected_roots() -> list[str]:
    """The directories whose `.venastine/` the file tools could otherwise
    reach under another name: the workspace, and the project when one has
    been initialised (they are the same directory when the workspace was
    named as the project)."""
    from core import config_loader

    roots = [WORKSPACE_ROOT]
    project = config_loader.get_project_path()
    if project and os.path.realpath(project) != WORKSPACE_ROOT:
        roots.append(project)
    return roots


def _refusal_for(tool_name: str):
    """ToolSpec.refusal_check for read / write / edit (§32 A7's shape).

    dispatch() consults this BEFORE the approval gate and returns the
    reason as the result, and core/loop.py suppresses the prompt for a
    refused call -- nobody is asked a question whose answer cannot
    change the outcome. NOT the enforcement (base.py's own words): the
    three handlers re-test below, so a caller that reaches them
    directly is refused too.

    ONE PER TOOL since batch 146, which is what makes it able to answer the
    arguments as well as the path. The module already declared the three
    pydantic models that say what each tool takes; they just ran inside the
    handlers, after this check had been handed the raw dict and had already
    raised. Validating here turns a mistyped parameter into a refusal the
    model can read, which is what the sibling four session tools have always
    done -- `shell_sessions._start_refusal` is this shape, one question over.

    THE ORDER IS THE DENY FIRST, and two existing tests are what settled
    it. Validating the whole model first made `write` with a protected path
    and no `content` answer "content: Field required" -- which is the same
    mistake §32 A7 exists to prevent, one layer over: supplying the content
    would only earn the refusal on the next turn, so a correction that
    cannot change the outcome is not the answer to give. The path's own type
    has to be settled before that, because `_protected_path_error` resolves
    it; everything else the model got wrong is answered after.
    """
    def refusal(params: dict, _context=None) -> Optional[str]:
        model = _PARAM_MODELS[tool_name]
        if isinstance(params, dict) and isinstance(params.get("path"), str):
            refused = _protected_path_error(
                params["path"], writing=tool_name in ("write", "edit"))
            if refused is not None:
                return refused
        return invalid_params(tool_name, model, params)
    return refusal


# ===========================================================================
# ---- READ -----------------------------------------------------------------
# ===========================================================================

class ReadFileParams(BaseModel):
    path: str = Field(..., description="Path relative to the agent's workspace directory, or an absolute path.")
    offset: int = Field(0, ge=0, description="Number of lines to skip before reading (0-based).")
    count: int = Field(
        config.MAX_READ_LINES,
        ge=1,
        description=f"Number of lines to read. Clamped to {config.MAX_READ_LINES} if higher.",
    )


READ_TOOL_SCHEMA = {
    "name": "read",
    "description": (
        "Read the contents of a file. For rich formats (PDF, DOCX, PPTX, "
        "XLSX, HTML, etc.) the content is converted to markdown first. "
        "Use offset and count to page through large files. Output is "
        f"limited to {config.MAX_READ_LINES} lines or {config.MAX_READ_CHARS} "
        "characters, whichever comes first."
    ),
    "input_schema": ReadFileParams.model_json_schema(),
}


def _read_rich(resolved_path: str) -> str:
    """Convert a rich-format file to markdown via markitdown.

    markitdown is an OPTIONAL extra since #144: this function is its only
    consumer, it sits behind `read`, and `read` is globally denied and
    cannot be re-enabled at runtime -- so a default install carries neither
    it nor its eleven transitive distributions. Anyone who reaches here has
    enabled `read` in config.yaml, and the bare ModuleNotFoundError would name
    a package they never asked for and cannot place.
    """
    try:
        from markitdown import MarkItDown
    except ImportError as e:
        raise RuntimeError(
            f"Reading {os.path.basename(resolved_path)} needs the optional "
            f"`markitdown` dependency, which a default install does not "
            f"carry (it serves only this path, behind the globally-denied "
            f"`read` tool). Install it with: pip install -e \".[documents]\""
        ) from e
    md = MarkItDown()
    result = md.convert(resolved_path)
    return result.text_content


def _truncate_lines(
    lines: list[str],
    offset: int,
    count: int,
) -> tuple[str, int, bool, Optional[str]]:
    """Apply offset, clamp count, then cut at a LINE BOUNDARY.

    Returns (content, lines_returned, truncated, message), where
    `lines_returned` counts the lines that are IN `content`.

    THE CUT NOW HAPPENS BEFORE THE COUNT (batch 146). It used to be the
    other way round: `lines_returned` was computed from the selection and
    the character cut threw most of it away afterwards, so on any file
    averaging over 100 characters a line the number the model resumes from
    named a line far past the last one delivered. Measured on 800 lines of
    160 characters: 500 reported, 313 delivered, and `offset=500` -- which
    the clamp branch's own message tells the model to use -- skipped 187
    lines and 29,920 characters that no call it could construct would ever
    return.

    Cutting at a line boundary rather than mid-line is what makes every
    byte reachable, since `offset` and `count` are in LINES and the ceiling
    is in characters. The sibling in this scope had already reached the
    other half of this: "the continuation offset is IN the message, not
    merely implied by the numbers. A model that has to compute where to
    resume usually re-reads from zero and spends the budget twice"
    (project_docs.read_run). One resume point, named once, for both
    branches -- the clamp message used to carry its own and they disagreed.
    """
    clamped = count > config.MAX_READ_LINES
    effective_count = min(count, config.MAX_READ_LINES)

    selected = lines[offset:offset + effective_count]

    kept: list[str] = []
    used = 0
    cut_inside_a_line = False
    for line in selected:
        extra = len(line) + (1 if kept else 0)   # the joining newline
        if used + extra > config.MAX_READ_CHARS:
            if not kept:
                # A SINGLE LINE LONGER THAN THE WHOLE CEILING -- minified
                # JavaScript, a one-line JSON document, a packed asset.
                # Keeping whole lines only would deliver NOTHING here and
                # the model would have nowhere to go, so this one line is
                # cut and the message says so: `offset + 1` resumes at the
                # next line, and the rest of this one is not reachable
                # through a tool whose paging unit is a line.
                kept.append(line[:config.MAX_READ_CHARS])
                cut_inside_a_line = True
            break
        kept.append(line)
        used += extra

    content = "\n".join(kept)
    lines_returned = len(kept)
    char_cut = cut_inside_a_line or len(kept) < len(selected)
    truncated = clamped or char_cut

    message_parts: list[str] = []
    if clamped:
        message_parts.append(
            f"Requested {count} lines, returned at most {effective_count} "
            f"(maximum)."
        )
    if char_cut:
        message_parts.append(
            f"Content truncated at {config.MAX_READ_CHARS} characters, on a "
            f"line boundary."
        )
    if cut_inside_a_line:
        message_parts.append(
            f"Line {offset} is itself longer than "
            f"{config.MAX_READ_CHARS} characters and was cut, so the rest of "
            f"it is not reachable by offset."
        )
    if truncated:
        message_parts.append(
            f"Use offset={offset + lines_returned} to read further."
        )

    message = " ".join(message_parts) if message_parts else None
    return content, lines_returned, truncated, message


def read_run(params: dict, approved: bool = False) -> dict:
    parsed = ReadFileParams(**params)
    resolved, refused = _handler_target(parsed.path, approved, writing=False)
    if refused is not None:
        return {"error": refused}

    if not os.path.exists(resolved):
        return {"error": f"No such file or directory: {parsed.path}"}
    if not os.path.isfile(resolved):
        return {"error": f"Not a regular file: {parsed.path}"}

    file_size = os.path.getsize(resolved)
    if file_size > config.MAX_FILE_SIZE_BYTES:
        return {
            "error": (
                f"File size ({file_size} bytes) exceeds the maximum "
                f"readable size ({config.MAX_FILE_SIZE_BYTES} bytes)."
            ),
        }

    ext = os.path.splitext(resolved)[1].lower()

    try:
        if ext in _RICH_EXTENSIONS:
            raw_text = _read_rich_resolved(resolved)
            all_lines = raw_text.splitlines()
        else:
            all_lines = _read_text(resolved).splitlines()
    except Exception as e:
        # INFO (batch 266): the result below says this; the file keeps the trace.
        logger.info("read tool failed on %s", parsed.path, exc_info=True)
        return {"error": f"Could not read file: {e}"}

    content, lines_returned, truncated, message = _truncate_lines(
        all_lines, parsed.offset, parsed.count,
    )

    result: dict = {
        "content": content,
        "lines_returned": lines_returned,
        "offset": parsed.offset,
        "truncated": truncated,
    }
    if message:
        result["message"] = message
    return result


class NotInWorkspace(LookupError):
    """The path names no file or folder inside the workspace."""


class WorkspaceFileNotRead(ValueError):
    """The path names something inside the workspace that is not read:
    `path` is where it is, relative to the workspace, and `reason` why."""

    def __init__(self, path: str, reason: str):
        super().__init__(f"{path}: {reason}")
        self.path = path
        self.reason = reason


def workspace_text(user_path: str) -> tuple[str, str]:
    """(workspace-relative path, whole text) of the file *user_path* names,
    for the research pipeline's own check of a quote (ROADMAP_v3 §139).

    THE READ TOOL'S RULES, NOT ITS PERMISSION. A research claim that cites a
    workspace file is checked against the file whatever tool the model read
    it with -- in one of the owner's runs Pass 3a read every file it cited
    with `shell`, and `read` is denied by default -- and the text goes
    nowhere: it is compared with a quote on this machine and dropped. What
    it may reach is what `read` may reach, and less: the same resolution
    (`..`, links, the container's `/workspace/x`), the same protected deny,
    the same size ceiling, and only INSIDE the workspace, where `read` would
    ask about a path outside it and this has nobody to ask.

    Raises NotInWorkspace when the path names nothing inside the workspace,
    and WorkspaceFileNotRead, with the reason in a few words, for something
    inside it that is not read: a folder, a protected file, one over the
    ceiling, or a file the reader cannot open.
    """
    resolved = resolve_path(user_path)
    if (resolved == WORKSPACE_ROOT or not _inside(resolved)
            or not os.path.exists(resolved)):
        raise NotInWorkspace(user_path)
    relative = os.path.relpath(resolved, WORKSPACE_ROOT).replace(os.sep, "/")
    if _protected_path_error(user_path) is not None:
        raise WorkspaceFileNotRead(
            relative, "a protected file the harness does not read")
    if os.path.isdir(resolved):
        raise WorkspaceFileNotRead(relative, "a folder, not a file")
    if not os.path.isfile(resolved):
        raise WorkspaceFileNotRead(relative, "not a regular file")
    if os.path.getsize(resolved) > config.MAX_FILE_SIZE_BYTES:
        raise WorkspaceFileNotRead(
            relative, f"larger than the {config.MAX_FILE_SIZE_BYTES}-byte "
                      f"limit `read` keeps")
    try:
        if os.path.splitext(resolved)[1].lower() in _RICH_EXTENSIONS:
            return relative, _read_rich_resolved(resolved)
        return relative, _read_text(resolved)
    except Exception as error:  # noqa: BLE001 -- a converter raises what it likes
        # read_run's own breadth, for its reason: the optional reader's
        # absence is a RuntimeError and a document it cannot parse raises
        # whatever its converter raises. The citation stays, unchecked.
        logger.info("workspace_text could not read %s", relative,
                    exc_info=True)
        raise WorkspaceFileNotRead(
            relative, "a file the harness could not read") from error


# ===========================================================================
# ---- WRITE ----------------------------------------------------------------
# ===========================================================================

class WriteFileParams(BaseModel):
    path: str = Field(..., description="Path relative to the agent's workspace directory, or an absolute path.")
    content: str = Field(..., description="Full content to write — overwrites any existing file.")


WRITE_TOOL_SCHEMA = {
    "name": "write",
    "description": (
        "Create or overwrite a file. Parent directories are created "
        "automatically. Content size is limited to "
        f"{config.MAX_FILE_SIZE_BYTES} bytes."
    ),
    "input_schema": WriteFileParams.model_json_schema(),
}


def write_run(params: dict, approved: bool = False) -> dict:
    parsed = WriteFileParams(**params)

    # BEFORE anything creates a directory: a refused write must not
    # conjure the protected directory into existence on its way to being
    # refused. The makedirs moved into `write_text_atomic` in batch 146 and
    # the ordering it needs did not move with it, which is why this says
    # what it protects rather than naming a line below.
    resolved, refused = _handler_target(parsed.path, approved, writing=True)
    if refused is not None:
        return {"error": refused}

    content_bytes = parsed.content.encode("utf-8")
    if len(content_bytes) > config.MAX_FILE_SIZE_BYTES:
        return {
            "error": (
                f"Content size ({len(content_bytes)} bytes) exceeds the "
                f"maximum writable size ({config.MAX_FILE_SIZE_BYTES} bytes)."
            ),
        }

    try:
        # newline="" and a replace rather than a truncating write -- the
        # module docstring's BYTES section says what each buys, and
        # `write_text_atomic` says why it owns both.
        created = not os.path.exists(resolved)
        _write_text(resolved, parsed.content)
    except Exception as e:
        # INFO (batch 266): the result below says this; the file keeps the trace.
        logger.info("write tool failed on %s", parsed.path, exc_info=True)
        return {"error": f"Could not write file: {e}"}

    if created:
        from core.file_mentions import note_file_created

        note_file_created(resolved)
    return {"result": f"Wrote {len(parsed.content)} characters to {parsed.path}"}


# ===========================================================================
# ---- EDIT -----------------------------------------------------------------
# ===========================================================================

class EditFileParams(BaseModel):
    path: str = Field(..., description="Path relative to the agent's workspace directory, or an absolute path.")
    old_text: str = Field(..., description="Exact text to replace — must appear EXACTLY ONCE in the file.")
    new_text: str = Field(..., description="Replacement text.")


EDIT_TOOL_SCHEMA = {
    "name": "edit",
    "description": (
        "Replace an exact, uniquely-matching span of text within an "
        "existing file. old_text must appear exactly once; if it appears "
        "zero or more than one time the edit is rejected with an error."
    ),
    "input_schema": EditFileParams.model_json_schema(),
}


def edit_run(params: dict, approved: bool = False) -> dict:
    parsed = EditFileParams(**params)
    resolved, refused = _handler_target(parsed.path, approved, writing=True)
    if refused is not None:
        return {"error": refused}

    if not os.path.isfile(resolved):
        return {"error": f"No such file: {parsed.path}"}

    # ROADMAP_v2 §31 (H7), #55. read_run has had this check since the
    # beginning and this module's own docstring gives the reason --
    # "rejected before opening to prevent memory exhaustion" -- while
    # the sibling twenty lines down read whatever it was pointed at.
    # Measured on a 30 MB file: 60 MB of peak traced memory to answer
    # "old_text not found in file."
    #
    # Copied rather than reinvented, down to the wording, so the two
    # paths refuse identically. A caller that learns what `read` rejects
    # now knows what `edit` rejects.
    file_size = os.path.getsize(resolved)
    if file_size > config.MAX_FILE_SIZE_BYTES:
        return {
            "error": (
                f"File size ({file_size} bytes) exceeds the maximum "
                f"editable size ({config.MAX_FILE_SIZE_BYTES} bytes)."
            ),
        }

    try:
        # newline="" so `content` holds the file's REAL line endings and the
        # uniqueness contract is checked against the bytes on disk. With
        # universal newlines a CRLF file arrived as LF, and writing that
        # back converted the whole file -- which is the defect this fixes,
        # pointing the other way.
        content = _read_text(resolved, newline="", errors="strict")
    except Exception as e:
        # INFO (batch 266): the result below says this; the file keeps the trace.
        logger.info("edit tool read failed on %s", parsed.path,
                    exc_info=True)
        return {"error": f"Could not read file: {e}"}

    old_text, new_text = parsed.old_text, parsed.new_text
    match_count = content.count(old_text)
    if match_count == 0 and "\n" in old_text:
        # TRANSLATED AND RETRIED, because the model cannot see what it
        # would have to spell. `read` joins the lines it delivers with
        # "\n" whatever the file held, so a span copied from what the
        # model was shown is LF-spelled even for a CRLF file -- and a
        # strict matcher would refuse every multi-line edit of one, with a
        # message naming text the model has no way to produce. Both sides
        # move together so the replacement carries the file's endings too.
        crlf_old = old_text.replace("\n", "\r\n")
        crlf_count = content.count(crlf_old)
        if crlf_count:
            old_text = crlf_old
            new_text = new_text.replace("\n", "\r\n")
            match_count = crlf_count

    if match_count == 0:
        return {"error": "old_text not found in file."}
    if match_count > 1:
        return {
            "error": (
                f"old_text appears {match_count} times — must be unique. "
                "Include more surrounding context to narrow the match."
            ),
        }

    content = content.replace(old_text, new_text)

    try:
        _write_text(resolved, content)
    except Exception as e:
        # INFO (batch 266): the result below says this; the file keeps the trace.
        logger.info("edit tool write failed on %s", parsed.path,
                    exc_info=True)
        return {"error": f"Could not write file: {e}"}

    return {"result": f"Replaced 1 occurrence in {parsed.path}"}


# ===========================================================================
# ---- VIEW_IMAGE (ROADMAP_v3 §81) ------------------------------------------
# ===========================================================================

#: What both wires §81 delivers to accept as a base64 image: Anthropic's
#: image block and the OpenAI-compatible `image_url` part (IM7). Google, a wire
#: since batch 173, is sent three of them and gets a note for GIF (IM10). Judged from
#: the file's own leading bytes, never its extension -- a PNG renamed `.jpg`
#: is a PNG, and declaring the wrong media type is a request the provider
#: rejects.
_IMAGE_SIGNATURES = (
    (b"\x89PNG\r\n\x1a\n", "image/png"),
    (b"\xff\xd8\xff", "image/jpeg"),
    (b"GIF87a", "image/gif"),
    (b"GIF89a", "image/gif"),
)


def _image_media_type(head: bytes) -> Optional[str]:
    """The media type *head* (a file's first bytes) declares, or None."""
    for signature, media_type in _IMAGE_SIGNATURES:
        if head.startswith(signature):
            return media_type
    # WEBP is a RIFF container: "RIFF", a four-byte length, then "WEBP".
    if head[:4] == b"RIFF" and head[8:12] == b"WEBP":
        return "image/webp"
    return None


class ViewImageParams(BaseModel):
    path: str = Field(..., description="Path to a PNG, JPEG, GIF or WEBP file, relative to the agent's workspace directory, or an absolute path.")


VIEW_IMAGE_TOOL_SCHEMA = {
    "name": "view_image",
    "description": (
        "Look at an image file. The image itself is attached to the result, "
        "so you see the picture rather than a description of it. PNG, JPEG, "
        f"GIF and WEBP, up to {config.MAX_IMAGE_BYTES} bytes. For text and "
        "documents use read."
    ),
    "input_schema": ViewImageParams.model_json_schema(),
}


def view_image_run(params: dict, memory=None, call_id=None,
                   parent_run=None, approved: bool = False) -> dict:
    """Read an image off disk and attach it to this call's result (IM1).

    The RESULT is text -- it names what was attached -- and the bytes go to
    `memory.attach_image`, which writes them into the same row as that
    result (IM3). They never ride in the returned dict, so the output
    redactor, the tool_result event and both shells' transcripts see only
    the sentence.

    The path rules are `read`'s exactly: the same `_refusal_for` and
    `_file_approval_check`, and the protected segment re-tested here as all
    three file tools re-test it.
    """
    parsed = ViewImageParams(**params)
    resolved, refused = _handler_target(parsed.path, approved,
                                        writing=False)
    if refused is not None:
        return {"error": refused}
    # THE RUN'S OWN ANSWER (IM6), computed once by the loop and read by the
    # schema list too, so the two cannot disagree. The schema list already
    # left this tool out when it is False; this is the backstop for a call
    # made anyway, by a model naming a tool it was not offered.
    if parent_run is None or not getattr(parent_run, "images", False):
        return {"error": (
            "view_image is not available in this run: either the provider "
            f"is not marked `accepts_images` in {credentials.location()}, or "
            "this is a research pass, which does not take images."
        )}
    if memory is None or call_id is None:
        return {"error": "view_image has no conversation to attach the image to."}

    if not os.path.exists(resolved):
        return {"error": f"No such file or directory: {parsed.path}"}
    if not os.path.isfile(resolved):
        return {"error": f"Not a regular file: {parsed.path}"}
    file_size = os.path.getsize(resolved)
    if file_size > config.MAX_IMAGE_BYTES:
        return {"error": (
            f"Image size ({file_size} bytes) exceeds the maximum attachable "
            f"size ({config.MAX_IMAGE_BYTES} bytes)."
        )}
    try:
        # One byte past the cap, so a file that grew after the size check
        # is refused rather than read without a bound.
        raw = _read_file_bytes(resolved, config.MAX_IMAGE_BYTES)
    except OSError as e:
        # INFO (batch 266): the result below says this; the file keeps the trace.
        logger.info("view_image failed on %s", parsed.path, exc_info=True)
        return {"error": f"Could not read file: {e}"}
    if len(raw) > config.MAX_IMAGE_BYTES:
        return {"error": (
            f"Image exceeds the maximum attachable size "
            f"({config.MAX_IMAGE_BYTES} bytes)."
        )}

    media_type = _image_media_type(raw[:12])
    if media_type is None:
        return {"error": (
            f"{parsed.path} is not a PNG, JPEG, GIF or WEBP image (judged by "
            f"its contents, not its name)."
        )}
    memory.attach_image(call_id, media_type,
                        base64.b64encode(raw).decode("ascii"))
    return {"content": f"Attached {parsed.path} ({media_type}, {len(raw)} bytes)."}


# ===========================================================================
# ---- What each tool takes -------------------------------------------------
# ===========================================================================

#: Read by `_refusal_for`, so the pre-approval check validates against the
#: same model the handler does. At the BOTTOM because all three classes have
#: to exist first, and looked up inside the closure rather than captured, so
#: there is no import-order question to get wrong.
_PARAM_MODELS = {
    "read": ReadFileParams,
    "write": WriteFileParams,
    "edit": EditFileParams,
    "view_image": ViewImageParams,
}
