"""
tools/builtin/project_docs.py

ROADMAP_v2 §24: the two narrowly-scoped file tools `/init` runs on --
`read_project_doc` (I2) and `write_project_doc` (I1).

WHY NOT `read` AND `write`. Both are `False` in config.ToolPermissions, and
that is not a default anyone can change: is_tool_allowed() reads the
dataclass directly, settings.json has no `permissions` section (and
_KNOWN_SETTINGS *raises* on an unknown key), and D14 forbids a ToolContext
widening anything -- the global check runs first and unconditionally. So
registry.dispatch("write", ...) raises ToolCallDenied BEFORE the
approval_callback is ever consulted, for every user, out of the box.

The two ways out were flipping those globals or scoping new tools. Flipping
`write` hands the model unprompted write access anywhere inside
WORKSPACE_DIR permanently, and flipping `read` hands every agent and all ten
research passes file-read access by default -- a standing posture change to
serve one command. These tools instead do exactly what /init needs and
nothing else, so §24 adds no capability that outlives it.

BOTH TOOLS LIVE IN ONE MODULE because they resolve paths against the same
root. A second copy of that resolver is precisely how the two would drift
apart -- the project's "fix at the producer" rule, applied before the bug.

CONSEQUENCE, NAMED RATHER THAN DISCOVERED: a registered tool with permission
True is advertised to EVERY run, not only to /init's. The initializer agent's
`allowed_tools` narrows that agent; it does not stop plain chat or a research
pass from calling `read_project_doc`. That is why the readable set here is
DOCUMENTATION, not "text files": a doc/manifest allowlist plus a hard deny of
`.venastine/`, `.git/`, `.env*` and `providers.json` means the most a
prompt-injected research pass gains is the project's own README. Widening
this to source files would quietly turn it into `read` with no approval gate.

THE FIVE BUILD MANIFESTS, AND WHY THEY ARE ROOT-ONLY (#94). `setup.py`,
`setup.cfg`, `Gemfile`, `pom.xml` and `build.gradle` were on neither list
while `pyproject.toml`, `package.json`, `Cargo.toml`, `go.mod`, `Makefile`
and `Dockerfile` were on the first -- an incomplete enumeration rather than
a judgement, and `requirements.txt` got in by accident through `.txt`. The
manifest /init shows its agent advertised all of them as readable, so the
agent spent steps out of a budget of twelve discovering that six were not.

They are added BY EXACT NAME. That is what keeps the paragraph above true:
`.py` never enters `_DOC_EXTENSIONS`, so `main.py`, `config.py` and
`credentials.py` stay refused, and this is five filenames rather than a
class of file. Driven, not assumed, before the decision was taken.

They are also the first entries that match at the project ROOT only.
Everything in `_DOC_FILENAMES` matches on basename at any depth, which is
right for `packages/foo/package.json` in a monorepo and wrong for
`src/vendor/setup.py` -- a vendored tree is where unreviewed third-party
source lives, and it is the one place these five are not this project's own
statement about itself.

THE RESIDUAL THAT WAS STATED HERE IS CLOSED, and what is left of the
paragraph is the part that was always the point. `check_output_policy` scans
every value (#47), so `sk-ant-...`, `ghp_...`, `AKIA...` and a PEM header
are redacted out of a result. A plaintext `<password>` element, a Gradle
`password "..."` and a `user:token@host` URL were NOT, and those are the
credential shapes that occur in exactly these five files -- so they were
filed against the REDACTOR rather than fixed here, because a pattern added
there redacts content out of every tool result in the harness and one added
here would serve one tool.

That filing is #167, closed 2026-08-23: `safety/policy_enforcement.py` now
carries `_URL_USERINFO_RE`, `_XML_PASSWORD_RE` and `_ASSIGNMENT_RE`, whose
`[ \t]` alternative is there for Gradle's space form specifically. All
three shapes are redacted out of a `read_project_doc` result today, driven
on all four file types, with a credential-free document passing through
byte-identical as the control. This paragraph went on claiming the leak for
seven weeks after the leak was fixed, which is why it now names the issue
and the patterns: a security residual that reads as OPEN costs every later
reader what it cost the reader who re-measured it (batch 146).
"""

from __future__ import annotations

import logging
import os
from typing import Optional

import config
from core import config_loader, workspace_trust
from json_store import write_text_atomic
from security import protected_paths

logger = logging.getLogger(__name__)

# Documentation and manifests. Deliberately NOT a general text-file list --
# see the module docstring's consequence note.
_DOC_EXTENSIONS = frozenset({".md", ".markdown", ".rst", ".txt"})
_DOC_FILENAMES = frozenset({
    "pyproject.toml", "package.json", "cargo.toml", "go.mod",
    "makefile", "dockerfile", "license", "licence", "changelog", "notice",
})

# Build manifests, readable at the PROJECT ROOT ONLY -- see the docstring.
# A nested copy is somebody else's source; the root copy is this project's
# own statement about what it is.
_ROOT_ONLY_FILENAMES = frozenset({
    "setup.py", "setup.cfg", "gemfile", "pom.xml", "build.gradle",
})

# Denied whatever the extension says. `.venastine/` can hold mcp.json and
# settings.json; providers.json is where API keys live. check_output_policy
# would redact a leaked key from the result, but a backstop is not a reason
# to hand it the chance.
#
# `.venastine` is spelled ONCE, in security.protected_paths.PROTECTED_SEGMENTS
# -- the same segment the file tools hard-refuse and the shell's approval
# check always asks about -- and unioned in here rather than re-spelled, so
# the one fact cannot drift between its three consumers.
_DENIED_SEGMENTS = (protected_paths.PROTECTED_SEGMENTS
                    | {".git", "node_modules", ".venv", "venv",
                       "__pycache__", ".pytest_cache"})

#: And compared the way the FILESYSTEM will compare them (batch 146),
#: through the one spelling of the fold that `protected_segment` uses. This
#: set unioned the segment list in and then compared it case-sensitively,
#: so the two consumers of one fact disagreed about the only thing left to
#: disagree about. `.VENASTINE/agents/foo.md` was a readable `.md`.
_DENIED_FOLDED = protected_paths.folded_segments(_DENIED_SEGMENTS)
_DENIED_FILENAMES = frozenset({"providers.json"})

#: ROADMAP_v4 §153 (PN37). A folder with this suffix is a plugin, and a
#: plugin's files are its author's text: they reach a prompt only through
#: the plugin's own trust modal and its prefixed loader, never because a
#: project happens to hold a copy. So this tool reads none of them -- the
#: marketplace's in this repository included, which would otherwise grow
#: the bound AGENTS.md states with every plugin merged. Spelled here, not
#: imported from core/plugin_format, so this module keeps its imports.
PLUGIN_FOLDER_SUFFIX = ".plugin"

#: Re-exported so callers name one constant. The name lives in
#: core/workspace_trust because the load-bearing fact about it is that a
#: grant covers it (§44).
HUB_FILENAME = workspace_trust.PROJECT_CONTEXT_FILENAME


def _project_root() -> Optional[str]:
    """The resolved project path, or None when no session has been
    initialized. None is "there is no project", not "guess one" -- the same
    convention get_agents() and memories/manager.py follow."""
    return config_loader.get_project_path()


def doc_path(project_path: str, name: str) -> str:
    """Where a document in the set lives. DERIVED FROM ITS NAME, never taken
    from a path parameter (I1).

    ONE JOIN SINCE §44, where this used to branch. I9 put the hub inside
    `.venastine/` so that the one file every agent reads sat inside the
    trust boundary. §44 keeps the boundary and moves the file: AGENTS.md is
    an ordinary committed root document, and workspace_trust.content_files()
    covers it explicitly. What that buys is a project you can share without
    your configuration and still have it make sense to whoever cloned it --
    where a hub in `.venastine/` meant sharing the repo without that
    directory shipped a set of documents pointing at a file that was not
    there.

    The function survives the simplification because the confinement is
    what it is FOR: a name from a fixed allowlist, resolved under the
    project, with no path parameter anywhere in the tool that calls it.
    """
    return os.path.join(project_path, name)


def _resolve_in_project(root: str, user_path: str) -> Optional[str]:
    """Resolve *user_path* under *root* and return it only if it really
    lands inside.

    realpath BEFORE the containment test, so '..' segments and a symlink
    pointing outside the project are both caught -- file_ops' rule, and the
    reason it is a rule: a path that merely looks contained is not.
    """
    resolved = os.path.realpath(os.path.join(root, user_path))
    if resolved != root and not resolved.startswith(root + os.sep):
        return None
    return resolved


def _is_readable_doc(root: str, resolved: str) -> bool:
    rel = os.path.relpath(resolved, root)
    parts = rel.split(os.sep)
    if any(protected_paths.normalize_segment(segment) in _DENIED_FOLDED
           for segment in parts):
        return False
    if any(protected_paths.normalize_segment(segment).endswith(
            PLUGIN_FOLDER_SUFFIX) for segment in parts[:-1]):
        return False
    name = protected_paths.normalize_segment(os.path.basename(resolved))
    if name in _DENIED_FILENAMES or name.startswith(".env"):
        return False
    if name in _DOC_FILENAMES:
        return True
    if name in _ROOT_ONLY_FILENAMES:
        # `parts` is the path relative to the project root, so a length of
        # one IS "at the root". Checked against the split rather than the
        # string, because os.altsep exists.
        return len(parts) == 1
    return os.path.splitext(name)[1] in _DOC_EXTENSIONS


def is_readable_doc(project_path: str, user_path: str) -> bool:
    """This tool's own test, in public, for /init's manifest (#94).

    The manifest prints "Paths below are exactly what read_project_doc
    expects" over its listing, and used to decide what to list with a
    parallel test of its own. Nothing kept the two in step and they
    disagreed in both directions: six advertised paths the tool refused,
    and four it accepted that never appeared -- including every `.txt`
    document in a project, invisible because the manifest tested extensions
    and this module tests these.

    Exported rather than reimplemented, so the sentence is true by
    construction. The read path is unchanged: `read_run` still resolves and
    re-tests for itself, because a listing is not an authorization.
    """
    root = os.path.realpath(project_path)
    resolved = _resolve_in_project(root, user_path)
    return resolved is not None and _is_readable_doc(root, resolved)


# ===========================================================================
# ---- READ -----------------------------------------------------------------
# ===========================================================================

READ_TOOL_SCHEMA = {
    "name": "read_project_doc",
    "description": (
        "Read one of this project's documentation or manifest files, by the "
        "relative path given in the file listing you were shown. Markdown, "
        "text and manifest files only, and only within the project "
        f"directory. Returns at most {config.INIT_READ_CHARS} characters per "
        "call; use offset to continue through a longer file."
    ),
    "input_schema": {
        "type": "object",
        "properties": {
            "path": {
                "type": "string",
                "description": "Path relative to the project root, exactly "
                               "as it appears in the file listing.",
            },
            "offset": {
                "type": "integer",
                "description": "Characters to skip before reading. Use the "
                               "value suggested by a truncated response to "
                               "read the next part of a long file.",
            },
        },
        "required": ["path"],
    },
}


def _skip(handle, offset: int) -> None:
    """Advance `offset` characters without holding them.

    f.seek() on a text stream takes an opaque cookie, not a character
    count, so an offset cannot simply be jumped to. Reading forward in
    bounded pieces keeps the memory ceiling at one piece instead of the
    whole prefix, which is the property #55 is about -- the cost is
    proportional to the offset, but the MEMORY is not.
    """
    remaining = offset
    while remaining > 0:
        piece = handle.read(min(remaining, config.INIT_READ_CHARS))
        if not piece:
            return
        remaining -= len(piece)


def read_run(params: dict) -> dict:
    # params.get throughout, not params[]. tools/base.py carries the one
    # copy of why, under "WHAT A CALLABLE REGISTERED BELOW MAY RAISE": a
    # handler's exception IS contained, so the reason this is right is that
    # an error dict the model can read beats the generic wrapper it would
    # get -- not the turn-ending raise six comments in this directory used
    # to claim (batch 146).
    root = _project_root()
    if root is None:
        return {"error": "read_project_doc: no project directory has been "
                         "resolved, so there is nothing to read."}

    user_path = (params.get("path") or "").strip()
    if not user_path:
        return {"error": "read_project_doc requires 'path'."}

    resolved = _resolve_in_project(root, user_path)
    if resolved is None:
        return {"error": f"read_project_doc: {user_path!r} resolves outside "
                         f"the project directory."}
    if not _is_readable_doc(root, resolved):
        return {"error": f"read_project_doc: {user_path!r} is not a readable "
                         f"project document. Documentation and manifest "
                         f"files only."}
    if not os.path.isfile(resolved):
        return {"error": f"read_project_doc: no such file: {user_path}"}

    offset = params.get("offset") or 0
    if not isinstance(offset, int) or offset < 0:
        offset = 0

    # ROADMAP_v2 §31 (H7), #55. This used to be f.read() followed by
    # text[offset:offset + INIT_READ_CHARS], so returning 20,000
    # characters of a 30 MB document cost 60 MB of peak traced memory --
    # and cost it AGAIN on every page, because each call re-read the
    # whole file to slice a different part of it.
    #
    # A getsize guard like read_run's would be the obvious copy, and it
    # is the wrong one here: refusing a large document is not what this
    # tool is for -- I7 chose INIT_READ_CHARS deliberately so /init could
    # page through exactly such a document. Seeking to the offset bounds
    # the read AND removes the re-read, which a size check would not.
    #
    # One extra character is read to answer `truncated` without a second
    # pass. seek() counts characters in text mode only for utf-8-sig-free
    # streams, so the offset is walked rather than jumped: correctness
    # over cleverness, and it still holds one chunk rather than the file.
    try:
        with open(resolved, encoding="utf-8", errors="replace") as f:
            _skip(f, offset)
            chunk = f.read(config.INIT_READ_CHARS)
            more = f.read(1) != ""
    except OSError as e:
        # INFO, not WARNING (batch 266, the owner's choice): the error below
        # is the result, and both shells print a failed result as a line of
        # its own, so a WARNING here drew the one failure twice.
        logger.info("read_project_doc failed for %s: %s", user_path, e)
        return {"error": f"Could not read {user_path}: {e}"}

    result = {"path": user_path, "content": chunk, "truncated": more}
    if result["truncated"]:
        # The continuation offset is IN the message, not merely implied by
        # the numbers. A model that has to compute where to resume usually
        # re-reads from zero and spends the budget twice.
        #
        # §31 (H7) dropped the total. It used to read `of {len(text)}`,
        # and len(text) was the whole file -- the very read this section
        # removed. A total could be faked from os.path.getsize, but that
        # is BYTES and this count is CHARACTERS, so on any document with
        # a non-ASCII character it would be a number that looks exact and
        # is not. Saying less is the honest option; the part that was
        # load-bearing -- where to resume -- is untouched.
        end = offset + len(chunk)
        result["message"] = (
            f"Read characters {offset}-{end}. "
            f"Call again with offset={end} to continue.")
    return result


# ===========================================================================
# ---- WRITE ----------------------------------------------------------------
# ===========================================================================

WRITE_TOOL_SCHEMA = {
    "name": "write_project_doc",
    "description": (
        "Write one of this project's standard documentation files. Takes the "
        "document's NAME, not a path -- the location is derived, so this "
        "cannot write anywhere else. Overwrites the named file, so the caller "
        "is expected to have shown the user what changes."
    ),
    "input_schema": {
        "type": "object",
        "properties": {
            "name": {
                "type": "string",
                "description": "One of the project's standard document names, "
                               "e.g. AGENTS.md or ARCHITECTURE.md.",
            },
            "content": {
                "type": "string",
                "description": "Full markdown body of the document.",
            },
        },
        "required": ["name", "content"],
    },
}


def _known_doc_names() -> frozenset:
    """The allowlist IS the confinement (I1), so it is read from the one
    place that defines the sets rather than restated here. Imported lazily:
    tools/registry.py imports this module at import time, and project_init
    imports config, which would close a cycle."""
    from project_init.doc_sets import all_document_names
    return all_document_names()


def approval_notice(params: dict, context) -> str:
    """What the approval prompt shows.

    The gate is only worth having if the prompt says what it is gating
    (remember.py's rule). Here that is the destination and the size --
    the content itself has already been shown as a diff by the caller,
    and repeating several kilobytes of markdown inside a modal would bury
    the one line that says which file is about to change.
    """
    root = _project_root()
    name = params.get("name") or HUB_FILENAME
    size = len(params.get("content") or "")
    if not root:
        return f"Create {name} ({size} characters)."

    # RESOLVED, so the consent can never name a file the bytes will not
    # land on (batch 146). `_project_root()` is already a realpath, so for
    # an ordinary document this is the same string the join produced and
    # the prompt is unchanged; where it differs, the difference IS the
    # thing the person needs to see.
    resolved = _resolve_in_project(root, name)
    if resolved is None:
        return (f"REFUSE {doc_path(root, name)} ({size} characters): that "
                f"name resolves outside the project, so write_project_doc "
                f"will not write it.")
    verb = "Overwrite" if os.path.exists(resolved) else "Create"
    return f"{verb} {resolved} ({size} characters)."


def write_run(params: dict) -> dict:
    root = _project_root()
    if root is None:
        return {"error": "write_project_doc: no project directory has been "
                         "resolved, so there is nowhere to write."}

    name = (params.get("name") or "").strip()
    known = _known_doc_names()
    if name not in known:
        # Not coerced to the hub, and not accepted as a path. An
        # unrecognised name is the one case where this tool could become a
        # general writer, so it fails loudly and lists what it accepts.
        return {"error": f"write_project_doc: {name!r} is not one of this "
                         f"project's standard documents. Expected one of: "
                         f"{', '.join(sorted(known))}."}

    content = params.get("content")
    if not isinstance(content, str) or not content.strip():
        return {"error": "write_project_doc requires non-empty 'content'."}

    encoded = content.encode("utf-8")
    if len(encoded) > config.MAX_FILE_SIZE_BYTES:
        return {"error": f"Content size ({len(encoded)} bytes) exceeds the "
                         f"maximum writable size "
                         f"({config.MAX_FILE_SIZE_BYTES} bytes)."}

    # RESOLVED BEFORE WRITING, which the read path has always done and this
    # one did not (batch 146). The module's invariant is that the
    # destination is derived from a name "so it cannot be aimed elsewhere",
    # and a document name that is a LINK aims it elsewhere: a cloned project
    # carrying `ARCHITECTURE.md -> ~/.bashrc` took the bytes to the link
    # target, under a consent that named the in-project path. git stores
    # symlinks natively, so the layout needs no privilege to arrive.
    #
    # An error rather than a coercion, in the sense the unknown-name branch
    # above means: a name that leaves the project is not one of this
    # project's documents.
    destination = doc_path(root, name)
    resolved = _resolve_in_project(root, name)
    if resolved is None:
        # INFO (batch 266): the error below is the result, which both shells
        # print as a line of its own. The file keeps the path it resolved to.
        logger.info("write_project_doc refused %s: resolves outside the "
                    "project", destination)
        return {"error": f"write_project_doc: {name!r} resolves outside the "
                         f"project directory, so it is not one of this "
                         f"project's documents."}

    try:
        # REPLACES THE NAME RATHER THAN WRITING THROUGH IT, which closes the
        # half `realpath` cannot see: a hardlink is not a link to anything,
        # so the resolution above admits one. And `newline=""`, so the bytes
        # the model supplied are the bytes that land -- this tool is the one
        # write path in the harness reachable with no config edit, and its
        # whole purpose is to overwrite a document in place, under an
        # approval that was shown a diff of the lines that changed.
        write_text_atomic(resolved, content)
    except OSError as e:
        # INFO (batch 266), as `read_project_doc`'s failure: the result says it.
        logger.info("write_project_doc failed for %s: %s", resolved, e)
        return {"error": f"Could not write {resolved}: {e}"}

    return {"result": f"Wrote {len(content)} characters to {resolved}"}
