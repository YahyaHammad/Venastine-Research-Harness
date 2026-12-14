"""
test_doc_references.py

ROADMAP_v4 §160 (DS1-DS8): every reference a living document makes has to
name something that exists.

WHY A SECOND FILE BESIDE test_docs_consistency.py. That file checks claims
somebody had to COUNT by hand -- a test total, a registry size, a bound --
one claim per gate. What it cannot see is the other way a document goes
stale: it names a file, a flag, a command or a function that was renamed or
removed. When this was written the living documents named
`retry_until_text` (the function is `stream_until_text`),
`tui/commands.dispatch` (there is no such function: it is the registry's
method), `04_confidence.json` (the pipeline writes `05_confidence.json`) and
two test fixtures, `provider_factory` and `client_for_provider`, that
tests/conftest.py does not define. Nobody counted those by hand, so no count
check could catch them; a reader who followed them found nothing and had to
guess what was meant.

WHAT A LIVING DOCUMENT IS (DS1, the owner's call). One that describes the
code as it is now: AGENTS.md, ARCHITECTURE.md, CONFIG_ARCHITECTURE.md, the
policy documents and the reader guides. The records -- DEVLOG.md, the
ROADMAPs, TECHNICAL_DEBT.md, BREAKING_CHANGES.md -- are append-only history
(CONTRIBUTING's table says so), and a past batch naming a file that has
since moved is a true statement about that batch, so they are not read
here. README.md and CONTRIBUTING.md are living documents that pull request
#328 is rewriting; they join `LIVING_DOCS` once it merges, rather than this
branch editing the same lines twice.

WHAT COUNTS AS A REFERENCE (DS2). A backquoted span outside a fenced block
that has the SHAPE of one of these, and nothing else:

  * a path -- it ends in a file extension, ends in `/`, or starts with a
    top-level entry of the tree (`core/...`). It resolves when a tracked
    file or folder has that path, the same path relative to the document,
    or that path as its tail (`reasoning/scholar.py`); a bare file name
    resolves when some tracked file carries it. `module/path.name` resolves
    when the module exists and defines the name.
  * a file the harness makes at run time (`settings.json`, `report.md`,
    `.venastine/mcp.json`). It is not tracked, so it resolves when the code
    spells its name: the reader can grep for it and find what writes it.
  * a slash command -- `/compact` -- against `core.commands`' catalog and
    its aliases, which is what both shells answer to.
  * a flag (`--forget`), a constant (`APP_DB_PATH`), a dotted or called
    name (`citation_check.check`, `attach_ref()`) or a snake_case name --
    the last component has to appear as a word in the code.

Everything else in backquotes -- a shell line, a phrase, a value -- is not
read. A check that guessed at prose would fail on English and be switched
off, which is the rot test_docs_consistency.py's header warns about.

THE LIST OF EXCEPTIONS IS PART OF THE CHECK (DS3). `NOT_A_REFERENCE` names
the spans that have a reference's shape and are meant as something else --
an example path, someone else's file, a package name -- each with the
reason. `test_every_exception_is_still_needed` fails on an entry no document
uses any more, or one that has started to resolve, so the list cannot
quietly grow into a place where stale references hide.

THE MODEL-FACING FILES ARE READ BUT NOT EDITED HERE (DS4, the owner's
call). prompts/, agents/builtin/ and skills/builtin/ are what a model sees,
and a change to them is a change to behaviour that the owner decides on its
own. So what the check finds there is listed in `MODEL_FACING_FINDINGS`
and the test holds that list exact: a new stale reference fails, and so
does a finding that has been fixed.
"""

from __future__ import annotations

import os
import re
import subprocess  # nosec B404 - git ls-files names the tracked tree
from collections import defaultdict

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
HERE = os.path.relpath(os.path.abspath(__file__), ROOT).replace(os.sep, "/")

#: DS1. The documents that describe the code as it is now. README.md and
#: docs/CONTRIBUTING.md join once #328 merges (see the module docstring).
LIVING_DOCS = (
    "AGENTS.md",
    "CLAUDE.md",
    "QWEN.md",
    "CONFIG_ARCHITECTURE.md",
    "llms.txt",
    "docs/ARCHITECTURE.md",
    "docs/ASKING.md",
    "docs/PRIVACY.md",
    "docs/SECURITY.md",
    "docs/STUDIES.md",
    "docs/THIRD_PARTY_NOTICES.md",
)

#: DS4. What a model reads. Checked, never edited by this gate's batch.
MODEL_FACING_ROOTS = ("prompts/", "agents/builtin/", "skills/builtin/")

_EXT = (r"(?:py|md|yaml|yml|json|jsonl|toml|txt|mjs|js|sh|ps1|cfg|ini|"
        r"example|csv|db|tcss|cff|lock|html|png|mermaid)")
_TICK = re.compile(r"(?<!`)`([^`\n]+)`(?!`)")
_FENCE = re.compile(r"^(```|~~~).*?^\1", re.S | re.M)
_LINE_SUFFIX = re.compile(r":\d+(?:-\d+)?$")
_WORD = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")

#: DS2. Folders the harness makes at run time, outside the tree. A path under
#: one of them names a file the code writes, so it resolves when the code
#: spells the file's name -- not when the folder happens to exist here.
RUNTIME_ROOTS = (
    ".venastine", "~/.config/venastine", "~", "<project>", "<install>",
    "output", "logs", "sources", "supplied", "review", "code", "vendor",
    "<stem>.study", "<folder>", "workspace", "./workspace", "./output",
    "/workspace", "notes", "config-state",
)

#: DS3. Spans with a reference's shape that are meant as something else.
#: Each says why. `test_every_exception_is_still_needed` keeps this honest.
NOT_A_REFERENCE = {
    # Places outside the tree: the operating system's, a container's, a
    # user's machine.
    "/workspace": "the container's mount point, not a tracked folder",
    "/etc": "the operating system's folder",
    "/proc": "the operating system's folder",
    "/tmp": "the operating system's folder",  # nosec B108 - a name, not a path used
    "*.db": "a glob over database files the harness makes",
    ".ven*/settings.json": "a glob over settings files in a user's project",
    "~/.config/venastine/runtime/<version>-<hash>/":
        "an install-time folder on the user's machine, with placeholders",
    "skill_usage.jsonl.1": "the rotated copy of a run-time ledger",
    "my-cases.study/packet-1/": "an example study folder a user would make",
    "/v1": "the path part of a provider's API address",
    "id_xmss": "an SSH key file name on the user's machine",
    # Other people's names: the platform, the standard library, a library.
    "CAP_DAC_OVERRIDE": "a Linux capability",
    "CAP_SETUID": "a Linux capability",
    "python3.13": "an interpreter's name",
    "py_compile": "a standard-library module",
    "o200k_base": "a tiktoken encoding",
    "App.ALLOW_SELECT": "a Textual class attribute",
    "Widget.ALLOW_SELECT": "a Textual class attribute",
    "RichLog.allow_select": "a Textual attribute",
    "/assets": "a route Gradio serves, listed in its notice",
    "/docs": "a route Gradio serves, listed in its notice",
    "/redoc": "a route Gradio serves, listed in its notice",
    "/static": "a route Gradio serves, listed in its notice",
    "/svelte": "a route Gradio serves, listed in its notice",
    # Names that are meant not to exist.
    "trigger_fraction": "named as a key the config schema refuses",
    "tools/builtin/github_lookup.py": "a hypothetical future tool, an example",
    # ARCHITECTURE section 11 is a list of lessons, each told with the names
    # it happened to; the fix renamed or removed the thing named.
    "PIPELINE_UNGRANTABLE": "section 11: the denylist the fix replaced",
    "manifest._MANIFEST_FILES": "section 11: one of four lists merged into one",
    "test_finish_reason_survives_the_usage_chunk":
        "section 11: the vacuous test, rewritten under another name",
}

#: DS4. Stale references in model-facing files, listed for the owner rather
#: than fixed here: (file, span) -> what it should probably say.
MODEL_FACING_FINDINGS = {
    # (document, span): why it does not resolve. When this was written all
    # three were illustrations rather than stale references, so the owner
    # had nothing to decide; a new entry here is a finding for the owner.
    ("agents/builtin/explore.md", "path/to/file.py:120"):
        "the shape a cited location takes, as an example",
    ("skills/builtin/software/test-design.md",
     "test_a_rejected_payment_leaves_the_cart_untouched"):
        "an example of a good test name",
    ("skills/builtin/software/test-design.md", "test_process_payment_2"):
        "an example of a bad test name",
}


# --------------------------------------------------------------------------
# The tree and the code, read once
# --------------------------------------------------------------------------

def _tracked() -> list[str]:
    out = subprocess.run(  # nosec B603 B607 - fixed argv, no shell
        ["git", "ls-files"], cwd=ROOT, capture_output=True, text=True,
        check=True).stdout
    return [p for p in out.splitlines() if p]


class _Tree:
    def __init__(self) -> None:
        self.files = _tracked()
        self.file_set = set(self.files)
        self.dirs = set()
        for path in self.files:
            parts = path.split("/")
            for i in range(1, len(parts)):
                self.dirs.add("/".join(parts[:i]))
        self.top = {p.split("/")[0] for p in self.files}
        self.basenames = {os.path.basename(p) for p in self.files}
        self.basenames |= {os.path.basename(d) for d in self.dirs}
        code = []
        for path in self.files:
            if path == HERE or path.endswith((".md", ".txt", ".cff", ".png")):
                continue
            with open(os.path.join(ROOT, path), encoding="utf-8",
                      errors="replace") as handle:
                code.append(handle.read())
        self.code = "\n".join(code)
        self.words = set(_WORD.findall(self.code))
        from core import commands
        self.commands = set(commands.CATALOG) | set(commands.ALIASES)

    def exists(self, path: str) -> bool:
        return path in self.file_set or path in self.dirs

    def has_tail(self, path: str) -> bool:
        tail = "/" + path
        return (any(p.endswith(tail) for p in self.files)
                or any(d.endswith(tail) for d in self.dirs))


_TREE = None


def _tree() -> _Tree:
    global _TREE
    if _TREE is None:
        _TREE = _Tree()
    return _TREE


# --------------------------------------------------------------------------
# What a span is, and whether it resolves
# --------------------------------------------------------------------------

def _kind(span: str, tree: _Tree) -> str | None:
    """The reference shape a span has, or None for prose and code."""
    if " " in span:
        head = span.split(" ", 1)[0]
        if re.fullmatch(r"/[a-z][a-z0-9_-]*", head):
            return "command"
        if re.fullmatch(r"--[a-z][a-z0-9-]*", head):
            return "flag"
        return None
    bare = _LINE_SUFFIX.sub("", span)
    if re.fullmatch(r"\.[A-Za-z0-9]+", bare) or bare in ("/", "./"):
        return None                      # an extension or a root, not a file
    if re.fullmatch(r"/[a-z][a-z0-9_-]*", bare):
        return "command"
    if re.fullmatch(r"--[a-z][a-z0-9-]*(?:=\S*)?", bare):
        return "flag"
    if re.fullmatch(r"[\w.\-/~<>*\\]+", bare) and (
            re.search(r"\." + _EXT + r"$", bare)
            or bare.endswith("/")
            or ("/" in bare and bare.split("/")[0] in tree.top)):
        return "path"
    if re.fullmatch(r"[A-Z][A-Z0-9]*_[A-Z0-9_]+", bare):
        return "name"
    if re.fullmatch(r"[A-Za-z_]\w*(?:\.\w+)+(?:\(\))?", bare):
        return "name"
    if re.fullmatch(r"[A-Za-z_]\w*\(\)", bare):
        return "name"
    if re.fullmatch(r"[a-z_][a-z0-9]*_[a-z0-9_]+", bare):
        return "name"
    return None


def _path_resolves(span: str, doc: str, tree: _Tree) -> bool:
    path = _LINE_SUFFIX.sub("", span).rstrip("/").replace("\\", "/")
    if path.startswith("./"):
        path = path[2:]
    beside = os.path.normpath(
        os.path.join(os.path.dirname(doc), path)).replace(os.sep, "/")
    if tree.exists(path) or tree.exists(beside):
        return True
    if "*" in path:
        import fnmatch
        return any(fnmatch.fnmatch(p, path) for p in tree.files)
    if "/" not in path:
        return path in tree.basenames or path in tree.code
    if tree.has_tail(path):
        return True
    module = re.fullmatch(r"([\w/]+)\.(\w+)", path)
    if module and module.group(1) + ".py" in tree.file_set:
        with open(os.path.join(ROOT, module.group(1) + ".py"),
                  encoding="utf-8") as handle:
            return re.search(r"\b" + module.group(2) + r"\b",
                             handle.read()) is not None
    first = path.split("/")[0]
    rooted = next((r for r in RUNTIME_ROOTS
                   if path == r or path.startswith(r + "/")), None)
    if rooted is not None or first.startswith("<"):
        # A run-time file: resolved by its own name in the code.
        name = os.path.basename(path)
        if re.fullmatch(r"<[^>]+>(\.\w+)?", name) or not name:
            return True                  # a placeholder names no file
        return name in tree.code
    return path in tree.code


def _resolves(kind: str, span: str, doc: str, tree: _Tree) -> bool:
    if kind == "path":
        return _path_resolves(span, doc, tree)
    if kind == "command":
        return span.split(" ", 1)[0][1:] in tree.commands
    if kind == "flag":
        flag = re.match(r"--[a-z0-9-]+", span).group(0)
        return flag in tree.code
    name = _LINE_SUFFIX.sub("", span).rstrip("()").split(".")[-1]
    return name in tree.words


def _spans(doc: str):
    """(line, span) for every backquoted span outside a fenced block."""
    with open(os.path.join(ROOT, doc), encoding="utf-8") as handle:
        text = handle.read()
    text = _FENCE.sub(lambda m: "\n" * m.group(0).count("\n"), text)
    for match in _TICK.finditer(text):
        yield text.count("\n", 0, match.start()) + 1, match.group(1).strip()


def _unresolved(docs) -> tuple[dict, int]:
    """{(doc, span): [lines]} that do not resolve, and how many were read."""
    tree = _tree()
    found = defaultdict(list)
    read = 0
    for doc in docs:
        for line, span in _spans(doc):
            kind = _kind(span, tree)
            if kind is None:
                continue
            read += 1
            if not _resolves(kind, span, doc, tree):
                found[(doc, span)].append(line)
    return found, read


def _model_facing_docs() -> list[str]:
    return sorted(p for p in _tree().files
                  if p.startswith(MODEL_FACING_ROOTS) and p.endswith(".md"))


# --------------------------------------------------------------------------
# The gates
# --------------------------------------------------------------------------

def test_every_reference_a_living_document_makes_resolves():
    found, read = _unresolved(LIVING_DOCS)
    assert read > 3000, (
        f"only {read} references were read from the living documents, and "
        f"about 4,000 were measured when this was written, so the pattern "
        f"or the document list has stopped matching what it was for")
    stale = sorted(f"{doc}:{','.join(map(str, lines))} `{span}`"
                   for (doc, span), lines in found.items()
                   if span not in NOT_A_REFERENCE)
    assert not stale, (
        "these references name nothing in the tree:\n  "
        + "\n  ".join(stale)
        + "\nName what exists now. If a span is meant as an example or names "
        "someone else's file, add it to NOT_A_REFERENCE with the reason.")


def test_every_exception_is_still_needed():
    """DS3. An exception no document uses, or one that now resolves, goes."""
    found, _ = _unresolved(LIVING_DOCS)
    used = {span for (_, span) in found}
    idle = sorted(set(NOT_A_REFERENCE) - used)
    assert not idle, (
        f"NOT_A_REFERENCE lists {idle}, which no living document uses as an "
        f"unresolved reference any more; take them out")


def test_the_model_facing_findings_are_exactly_these():
    """DS4. Listed for the owner, never edited here; the list stays exact."""
    found, read = _unresolved(_model_facing_docs())
    assert read > 30, f"only {read} references read from the model-facing files"
    new = sorted(set(found) - set(MODEL_FACING_FINDINGS))
    gone = sorted(set(MODEL_FACING_FINDINGS) - set(found))
    assert not new, (
        f"new unresolved references in model-facing files: {new}. These are "
        f"the owner's to change; list them in MODEL_FACING_FINDINGS and "
        f"report them")
    assert not gone, f"these findings no longer occur; take them out: {gone}"


#: DS5. Every stale reference this check was written to catch, and its
#: corrected form, so the check is shown to tell the two apart.
_STALE_AND_FIXED = [
    ("retry_until_text", "stream_until_text"),
    ("tui/commands.dispatch", "tui/commands.py"),
    ("04_confidence.json", "05_confidence.json"),
    ("provider_factory", "fake_storage"),
    ("core/no_such_module.py", "core/client.py"),
    ("/no-such-command", "/compact"),
    ("--no-such-flag-anywhere", "--forget"),
]


@pytest.mark.parametrize("stale,fixed", _STALE_AND_FIXED)
def test_the_check_tells_a_stale_reference_from_its_fix(stale, fixed,
                                                        tmp_path):
    doc = tmp_path / "doc.md"
    doc.write_text(f"Uses `{stale}` and `{fixed}`.\n", encoding="utf-8")
    found, read = _unresolved([str(doc)])
    assert read == 2, f"both spans should be read as references, {read} were"
    assert {span for (_, span) in found} == {stale}


def test_a_fenced_block_is_not_read(tmp_path):
    doc = tmp_path / "doc.md"
    doc.write_text("```\n`retry_until_text`\n```\n", encoding="utf-8")
    assert _unresolved([str(doc)]) == ({}, 0)


#: DS6. A ceiling per living document, set just above its size after the
#: one-time trim. A document that has to grow past it is a document whose
#: history should have gone to the DEVLOG: keep the rule, move the story,
#: and raise the ceiling only for a rule that needs the room.
CEILINGS = {
    "AGENTS.md": 235_000,
    "CLAUDE.md": 2_000,
    "QWEN.md": 2_000,
    "CONFIG_ARCHITECTURE.md": 144_000,
    "llms.txt": 6_000,
    "docs/ARCHITECTURE.md": 371_000,
    "docs/ASKING.md": 10_000,
    "docs/PRIVACY.md": 26_000,
    "docs/SECURITY.md": 46_000,
    "docs/STUDIES.md": 11_000,
    "docs/THIRD_PARTY_NOTICES.md": 18_000,
}


@pytest.mark.parametrize("doc", sorted(CEILINGS))
def test_no_living_document_outgrows_its_ceiling(doc):
    size = os.path.getsize(os.path.join(ROOT, doc))
    assert size <= CEILINGS[doc], (
        f"{doc} is {size} bytes, over its ceiling of {CEILINGS[doc]}. Move "
        f"the history to the DEVLOG and keep the rule here.")


def test_every_living_document_has_a_ceiling():
    assert set(CEILINGS) == set(LIVING_DOCS)


if __name__ == "__main__":  # pragma: no cover - a probe for whoever edits this
    found, read = _unresolved(LIVING_DOCS)
    print(read)
    for (doc, span), lines in sorted(found.items()):
        print(f"{doc}:{lines[0]}\t{span}")
    print("--- model-facing")
    found, read = _unresolved(_model_facing_docs())
    print(read)
    for (doc, span), lines in sorted(found.items()):
        print(f"{doc}:{lines[0]}\t{span}")
