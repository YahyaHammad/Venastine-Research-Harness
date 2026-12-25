"""
core/reasoning/workspace_evidence.py

ROADMAP_v3 §139. A research claim that cites a file in the workspace, and
what that citation is worth.

THE DEFECT. The corpus holds what `fetch_url`, `arxiv_search` and
`web_search` returned, and nothing else, so a claim citing
`src/app/settings.py` cited a key with no text behind it.
`normalize_url` hands a string with no host back as it is, and the record
of wanted sources called the file "never fetched" under "(no host)" and
asked the user to supply a file already in their own workspace. Pass 3a
was never denied the file -- a pass gets the chat's tools -- and in the
owner's run it read every file it cited with `shell` (`sed -n`,
`grep -n`, `cat`, several files to a command), never with `read`. So the
harness reads a cited file ITSELF, here, through `file_ops.workspace_text`:
whatever tool the model used, and with the read tool's rules.

THE RULE IS THE OWNER'S (2026-12-03, "project facts only"):

  * a file the run wrote or changed is never evidence. 63 of that run's 87
    workspace citations pointed at one report folder, which its own
    Pass 1 wrote: the draft cited as the proof of itself. "Changed during
    the run" is read off the file -- modified or created no earlier than
    WRITTEN_GRACE_S before the run began -- and off the `write` and `edit`
    calls the run made, so a shell redirect and a subagent's write count
    too, and so does an edit someone else made while the run was going,
    which cannot be told apart from the run's own;
  * a verified quote from a file that existed before the run grounds a
    claim ABOUT THE PROJECT -- its code, its configuration, its plan --
    because for what a file says the file is the primary source;
  * for a claim about the outside world (a law, a price, a study) a
    workspace file is context: it lends nothing, and the claim still needs
    an external source. Pass 3a says which it is, per citation, with
    `support`; the reviewer checks that it said so honestly. The harness
    cannot tell the two kinds of claim apart, and does not pretend to.

THE TEXT STAYS HERE. It is held for the length of a run to check quotes
against and is written nowhere: not to `sources/`, not to the embedder.
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass, replace
from urllib.parse import unquote, urlsplit

from core.reasoning.base import one_line
from safety.policy_enforcement import redact_output_text
from tools.builtin import file_ops

PREFIX = "workspace:"
PROVENANCE = "workspace"
# wanted_sources.SUPPLIED_PREFIX, which imports this module; a test pins
# the two together. A file the user supplied is that module's to resolve.
SUPPLIED_PREFIX = "supplied/"

#: What Pass 3a may say a source does for its claim. Only the first two
#: lend support; a source that says nothing is read as the first, as every
#: source was before `support` existed.
SUPPORTS = ("supports", "partial", "context", "contradicts")
LENDING = ("supports", "partial")

#: A project file that counts is the primary source for what it says:
#: confidence_scoring.AUTHORITY_FULL_CREDIT, which a test pins this to.
PROJECT_AUTHORITY = 0.85

#: How long before the run began a change still counts as the run's. Some
#: slack for a container whose clock trails the host's; the cost is a file
#: someone saved seconds before starting the run being read as the run's.
WRITTEN_GRACE_S = 5.0

#: The tools whose successful calls write the file their `path` names.
WRITING_TOOLS = ("write", "edit")

_SCHEME = re.compile(r"^[A-Za-z][A-Za-z0-9+.-]*:")
_DRIVE = re.compile(r"^[A-Za-z]:[\\/]")
# A line reference after a path: `#L175`, `#L175-L190`, `:175`, `:175-190`.
_LINE_REF = re.compile(r"(?:#L\d+(?:-L?\d+)?|:\d+(?:-\d+)?)$")
# A line as `grep -n`, `cat -n` and `nl` print it, which is how a model that
# read the file with `shell` sees, and often quotes, its lines.
_NUMBERED = re.compile(r"^\s*\d+(?::|\t| {2,}|\s*\|)\s?")
_SPACE = re.compile(r"\s+")


# ---------------------------------------------------------------------------
# ---- Which file a citation names --------------------------------------------
# ---------------------------------------------------------------------------

def candidate_paths(citation) -> list[str]:
    """The paths `citation` could name, most literal first; [] when it is
    not a path at all.

    NOT A GUESS FROM ITS SHAPE. A string with a scheme is a URL -- `https:`,
    `doi:`, `arxiv:` -- and is never a file. Anything else is only a
    candidate: it names a workspace file when `lookup` finds one there.
    The shape rule this replaces took `arxiv.org/abs/2005.14165`,
    `10.1038/nature12373` and `who.int` for files, because each has a slash
    or a dot and no scheme."""
    if not isinstance(citation, str):
        return []
    value = citation.strip()
    if value.startswith(PREFIX):
        value = value[len(PREFIX):].strip()
    elif value.lower().startswith("file:"):
        try:
            parts = urlsplit(value)
        except ValueError:
            return []
        if parts.netloc.lower() not in ("", "localhost"):
            return []
        value = unquote(parts.path)
        if re.match(r"^/[A-Za-z]:[\\/]", value):
            value = value[1:]
    elif _SCHEME.match(value) and not _DRIVE.match(value):
        return []
    if not value or value.startswith(SUPPLIED_PREFIX):
        return []
    found = [value]
    if "\\" in value:
        # A Windows spelling cited on a POSIX host, where a backslash is
        # part of a file name.
        found.append(value.replace("\\", "/"))
    for path in list(found):
        bare = _LINE_REF.sub("", path)
        if bare and bare not in found:
            found.append(bare)
    return found


@dataclass(frozen=True)
class WorkspaceFile:
    """One cited file as the harness found it."""

    path: str                 # workspace-relative, "/" between parts
    text: str = ""            # redacted, as the read tool's output is
    problem: str = ""         # why it was not read; "" when it was
    written: bool = False     # written or changed during this run


class WorkspaceFiles:
    """The workspace files a run's claims cite, read when they are looked up.

    RUN-SCOPED, on the corpus, because "written during this run" needs the
    run's start and the paths its own writing tools named. A file is read
    again when its size or modification time moved, so a Pass 6b grounding
    after a write in Pass 6a is checked against the file as it is then.
    """

    def __init__(self, started_at: float | None = None):
        # Seconds since the epoch. None, for a corpus no run made, turns the
        # file-time test off and leaves the record of writing calls.
        self.started_at = started_at
        self._written: set = set()
        self._read: dict = {}

    def note_written(self, tool_name: str, params) -> None:
        """Remember the file a successful `write` or `edit` named."""
        if tool_name not in WRITING_TOOLS or not isinstance(params, dict):
            return
        path = params.get("path")
        if not isinstance(path, str) or not path.strip():
            return
        try:
            self._written.add(file_ops.resolve_path(path.strip()))
        except (OSError, ValueError):
            return

    def lookup(self, citation) -> WorkspaceFile | None:
        """The workspace file `citation` names, or None when it names none."""
        for candidate in candidate_paths(citation):
            try:
                resolved = file_ops.resolve_path(candidate)
                info = os.stat(resolved)
            except (OSError, ValueError):
                continue
            key = (resolved, info.st_mtime_ns, info.st_size)
            if key not in self._read:
                self._read[key] = _read(candidate)
            found = self._read[key]
            if found is not None:
                return replace(found, written=self._was_written(resolved, info))
        return None

    def _was_written(self, resolved: str, info) -> bool:
        if resolved in self._written:
            return True
        if self.started_at is None:
            return False
        return _changed_at(info) >= self.started_at - WRITTEN_GRACE_S


def _read(candidate: str) -> WorkspaceFile | None:
    try:
        path, text = file_ops.workspace_text(candidate)
    except file_ops.NotInWorkspace:
        return None
    except file_ops.WorkspaceFileNotRead as refusal:
        return WorkspaceFile(path=refusal.path, problem=refusal.reason)
    return WorkspaceFile(path=path, text=redact_output_text(text))


def _changed_at(info) -> float:
    """The latest of a file's modification time and the time it last
    changed in any other way: its inode change time on POSIX, which a
    backdated `touch -d` moves, and its creation time on Windows, where
    `st_ctime` meant that and is deprecated."""
    stamps = [info.st_mtime]
    if os.name == "nt":
        birth = getattr(info, "st_birthtime", None)
        if birth is not None:
            stamps.append(birth)
    else:
        stamps.append(info.st_ctime)
    return max(stamps)


# ---------------------------------------------------------------------------
# ---- Whether a quote is in the file -----------------------------------------
# ---------------------------------------------------------------------------

def _comparable(text: str) -> str:
    return _SPACE.sub(" ", text or "").strip().casefold()


def _forms(quote: str):
    """The quote as sent, then without the line numbers `grep -n` or
    `cat -n` put in front of every line of it, then without an ellipsis or
    quotation mark at either end."""
    yield quote
    lines = [line for line in quote.splitlines() if line.strip()]
    if lines and all(_NUMBERED.match(line) for line in lines):
        quote = "\n".join(_NUMBERED.sub("", line, count=1) for line in lines)
        yield quote
    trimmed = quote.strip().strip("\"'\u201c\u201d\u2018\u2019").strip()
    trimmed = re.sub(r"^(?:\.\.\.|\u2026)\s*|\s*(?:\.\.\.|\u2026)$", "",
                     trimmed)
    if trimmed and trimmed != quote:
        yield trimmed


def _bounded(needle: str, haystack: str) -> bool:
    """`needle` in `haystack`, starting and ending where a word or number
    does. `timeout: 3` is not in `timeout: 30`: a prefix of a value is not
    the value, which is the false match a containment check makes on code
    and configuration."""
    start = haystack.find(needle)
    while start != -1:
        end = start + len(needle)
        opens = (not needle[0].isalnum() or start == 0
                 or not haystack[start - 1].isalnum())
        closes = (not needle[-1].isalnum() or end == len(haystack)
                  or not haystack[end].isalnum())
        if opens and closes:
            return True
        start = haystack.find(needle, start + 1)
    return False


def quote_in(quote, text: str):
    """True when the quote is in the file, False when it is not, and None
    when there is no quote to look for. Case and runs of whitespace are
    ignored, as source_scoring's check of a page ignores them."""
    if not isinstance(quote, str) or not quote.strip():
        return None
    body = _comparable(text)
    return any(_bounded(form, body)
               for form in map(_comparable, _forms(quote)) if form)


# ---------------------------------------------------------------------------
# ---- What a scored citation is worth ------------------------------------------
# ---------------------------------------------------------------------------

def is_workspace_source(source) -> bool:
    return isinstance(source, dict) and (
        source.get("provenance") == PROVENANCE
        or str(source.get("url") or "").startswith(PREFIX))


def has_workspace(sources) -> bool:
    return isinstance(sources, list) and any(map(is_workspace_source, sources))


def lends_support(source) -> bool:
    """Whether a scored source can carry its claim's grounding: a workspace
    citation only when the harness counted it as evidence, any other one
    unless Pass 3a said it was context or contradicted the claim."""
    if not isinstance(source, dict):
        return False
    if is_workspace_source(source):
        return source.get("evidence") is True
    return source.get("support", LENDING[0]) in LENDING


def rests_on_context(sources) -> bool:
    """A claim that cites workspace files and has nothing to stand on: no
    file the harness counted, and no external source that supports it."""
    return has_workspace(sources) and not any(map(lends_support, sources))


def display_path(url) -> str:
    """A workspace citation's path as a reader is shown it."""
    text = one_line(url)
    return text[len(PREFIX):] if text.startswith(PREFIX) else text


def node_label(source) -> str:
    """What the claim graph says under a workspace file, "" for any other
    source. Per FILE, because a node is one file however many claims cite
    it; whether a quote was found is per citation, and the claim's own
    list says that."""
    if not is_workspace_source(source):
        return ""
    if source.get("written_during_run"):
        return "workspace file written during this run"
    return "workspace file"


def citation_label(source: dict) -> str:
    """What a workspace citation is, in the words the report shows."""
    parts = ["workspace file"]
    if source.get("written_during_run"):
        parts.append("written during this run, so not evidence")
    elif source.get("unread"):
        parts.append(str(source["unread"]))
    else:
        parts.append({True: "quote found in the file",
                      False: "quote not found in the file"}.get(
                          source.get("quote_verified"), "no quote to check"))
        if source.get("evidence") is not True:
            parts.append("context, not evidence")
    return " \u00b7 ".join(parts)
