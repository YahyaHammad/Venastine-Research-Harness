"""
core/reasoning/source_corpus.py

Source text and captured workspace reads, kept for the length of one run.

Workspace reads stay separate from the exported corpus. They let the run
verify a quote as a project observation, with no independent grounding credit.

ROADMAP_v2 §45 (SQ2). Pass 3a's `sources` list has always been URLs and two
model-invented floats. The text those URLs served reached the model, was
stringified into the pass thread, and was then unreachable: nothing in
`03_grounding.json` could say what a page had said, so `similarity_score`
could not be checked against anything and a quote could not be checked at
all. `fetch_url.py`'s own comment already describes the artifact this
builds ("output_writer builds each run's sources/ directory from it") --
that directory has existed and been empty since §12.

WHY A SECOND SINK RATHER THAN A CHANGE TO _translate. The orchestrator
already sees every tool result and deliberately forwards only `ok` plus an
error string to the UI, because a successful result body is not
observability. That boundary is unchanged. This is a different consumer
with a different need, attached beside it -- the corpus is read by the
scoring stage and written to the run directory, and neither is a
transcript.

REDACTED ON ENTRY, THOUGH IT ARRIVES REDACTED. `registry.dispatch` runs
every result through `check_output_policy` before the loop emits it, so
what lands here has already been through `redact_output_text`. It is run
again anyway, and for `_translate`'s stated reason: one rule owned at one
boundary -- nothing is stored by this module unredacted -- beats depending
on a guarantee made two layers away that a later refactor could quietly
drop. The second pass is a no-op on already-clean text.

AND IT IS NOT WHERE §52's SPLIT-CREDENTIAL FIX WENT, deliberately (RB4).
§51 made this module the one place where two pages of a document become
adjacent, so a credential straddling a page boundary was rejoined HERE --
reproduced end to end in batch 106, into `artifact_entries()` and therefore
into `sources/<sha256>.txt` and the window sent to the embedding provider.
The register's proposed fix was to re-redact the whole merged text on every
append. It was declined: `fetch_url` redacts before it cuts now, so the
halves never exist, and re-scanning up to 20,000 characters per page would
buy nothing this module can see -- while leaving unfixed the model's own two
tool results, which the producer-side fix does close.

THIS MODULE OWNS URL IDENTITY for the pipeline. Two spellings of one arXiv
paper are one source, and a model that cites `/abs/2005.14165v3` after
fetching `/abs/2005.14165` must not be told its own citation has no text.
`scholar.py` resolves the same URLs and imports `arxiv_id_from_url` from
here rather than re-deriving it -- a second copy of "what counts as the
same paper" is how the corpus and the scholarly lookup come to disagree
about one source in one artifact.
"""

from __future__ import annotations

import hashlib
import logging
import re
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from urllib.parse import urlsplit, urlunsplit

from core.reasoning import workspace_evidence
from safety.policy_enforcement import redact_output_text

logger = logging.getLogger(__name__)

# Bounds, not tuning. A research pass calls fetch_url a bounded number of
# times (§31 budgets), so these are a backstop against a pathological run
# rather than a knob anyone is expected to turn: the corpus is held in
# memory for the length of a run and then written to disk.
#
# MAX_DOCUMENT_CHARS is deliberately well ABOVE fetch_url's own
# MAX_CONTENT_CHARS (5000). It bounds this module against a future tool
# that returns more; it is not a second truncation of the tools that exist,
# because a cap that bites in normal operation would silently shorten the
# text a similarity score is computed from.
MAX_DOCUMENTS = 200
MAX_DOCUMENT_CHARS = 20_000
MAX_WORKSPACE_CHARS = 200_000

# Below this, a "document" is a title and a fragment -- a web_search
# snippet for a result nobody fetched. Kept, because a 300-char snippet is
# still the only text some cited URLs ever have, and scoring a claim
# against it is better than reporting no evidence at all. The constant
# exists to reject the empty and near-empty case, not the short one.
MIN_DOCUMENT_CHARS = 16

_ARXIV_HOSTS = {"arxiv.org", "www.arxiv.org", "export.arxiv.org"}
# `2005.14165`, `2005.14165v3`, and the pre-2007 `math.GT/0309136` form --
# whose archive prefix contains a SLASH, which is why the id group cannot
# simply exclude one. A path with any further segment is not an arXiv id.
_ARXIV_PATH_RE = re.compile(
    r"^/(?:abs|pdf)/"
    r"(?P<id>(?:[a-z-]+(?:\.[A-Za-z]{2})?/)?[^/?#]+?)"
    r"(?:v\d+)?(?:\.pdf)?$",
    re.IGNORECASE,
)


@dataclass
class SourceDocument:
    """One URL's best available text, and where it came from.

    `tool` and `retrieved_at` are provenance rather than decoration: a
    similarity score computed from a 300-char search snippet and one
    computed from a fetched page are not the same measurement, and a
    reader of the artifact has to be able to tell which they are looking
    at.
    """

    url: str
    text: str
    title: str = ""
    tool: str = ""
    retrieved_at: str = ""

    #: ROADMAP_v3 §51 (PG7). How far into the SOURCE document the held text
    #: reaches, in the source's own character positions -- which is what
    #: `fetch_url` pages by, and not the same as `len(text)`. 0 for a
    #: document no paging tool produced.
    #:
    #: §52 (RB1) removed ONE of the two reasons those numbers differ.
    #: Redaction used to happen here, on each page, so a page's held length
    #: could be shorter than the span it covered; `fetch_url` now redacts
    #: before it cuts, so its pages arrive clean and that gap is gone. What
    #: still separates the two is `.strip()` and `MAX_DOCUMENT_CHARS`, both
    #: of which change how much is HELD and neither of which moves where a
    #: page sat in the document it came from.
    #:
    #: It is what stops a page being absorbed twice. Without it, a model
    #: that re-reads page 2 -- which it will, because re-reading is how a
    #: model checks itself -- would append it again and the corpus would
    #: hold the same paragraph twice, which a similarity score then counts
    #: twice.
    next_offset: int = 0

    @property
    def sha256(self) -> str:
        return hashlib.sha256(self.text.encode("utf-8")).hexdigest()

    def as_artifact(self) -> dict:
        return {
            "url": self.url,
            "title": self.title,
            "tool": self.tool,
            "retrieved_at": self.retrieved_at,
            "sha256": self.sha256,
            "chars": len(self.text),
            "text": self.text,
        }


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def arxiv_id_from_url(url: str) -> str | None:
    """The bare arXiv id in `url`, version stripped, or None.

    Version stripped because a version is not a different paper for any
    purpose this pipeline has: the corpus keys on it, and OpenAlex's DOI
    for `2005.14165v3` is `10.48550/arXiv.2005.14165`.
    """
    try:
        parts = urlsplit(url)
    except ValueError:
        return None
    if parts.hostname is None or parts.hostname.lower() not in _ARXIV_HOSTS:
        return None
    match = _ARXIV_PATH_RE.match(parts.path)
    return match.group("id") if match else None


def normalize_url(url: str) -> str:
    """The key two spellings of one source have to share.

    Case-folds the scheme and host, drops the fragment, drops a default
    port, drops a bare trailing slash, and collapses every arXiv `abs`/`pdf`
    spelling onto one canonical `abs` URL. The QUERY IS KEPT: `?id=7` is a
    different page on most sites, and dropping it would merge sources that
    say different things.

    An unparseable URL is returned stripped rather than raising. This runs
    on model-supplied strings; a malformed one should fail to match a
    document, not fail the run. Unparseable includes a port that is not a
    number from 0 to 65535 (ROADMAP_v3 §117, NF2): `urlsplit` accepts
    `example.com:abc` and `.port` is what raises.

    The result is its own normalization: an IPv6 host keeps the brackets
    `hostname` takes off, so a key normalized again is the same key.
    """
    raw = (url or "").strip()
    if not raw:
        return ""

    arxiv_id = arxiv_id_from_url(raw)
    if arxiv_id:
        return f"https://arxiv.org/abs/{arxiv_id}"

    try:
        parts = urlsplit(raw)
        # INSIDE the guard (§117, NF2). `.port` raised ValueError for
        # `:abc` and `:99999` below it, out of this function and out of
        # Pass 3a's scoring, and the run failed on one citation.
        port = parts.port
    except ValueError:
        return raw

    host = (parts.hostname or "").lower()
    if not host:
        return raw
    if ":" in host:
        # An IPv6 literal. `hostname` hands it back bare, and the key was
        # `http://2001:db8::1/a` -- which reads its last group as a port
        # when normalized again, and raised.
        host = f"[{host}]"
    if port and not (
        (parts.scheme == "http" and port == 80)
        or (parts.scheme == "https" and port == 443)
    ):
        host = f"{host}:{port}"

    path = parts.path
    if path == "/":
        path = ""

    return urlunsplit((parts.scheme.lower(), host, path, parts.query, ""))


#: The tools whose results `SourceCorpus.add` reads. Named once for the
#: resume's rebuild (ROADMAP_v3 §98, RS6), which skips every other tool's
#: stored row before parsing it, and pinned against `add` by a test.
READ_TOOLS = ("fetch_url", "arxiv_search", "web_search", "read")


@dataclass
class SourceCorpus:
    """Every source text one run retrieved, keyed by normalized URL.

    Run-scoped and passed by reference, the way `run.granted_calls` is
    (§25): one object means the corpus is already complete at the moment
    the scoring stage reads it, rather than being assembled at the end by a
    run that reached the end.

    THE LONGEST TEXT WINS. One URL can arrive three times -- as a 300-char
    web_search snippet, as a 600-char arXiv abstract, and as 5000 chars
    from fetch_url -- and the question every consumer asks is "what is the
    most this run knows about this page". Last-write-wins would make the
    answer depend on the order the model happened to call its tools in.
    """

    documents: dict = field(default_factory=dict)
    dropped: int = 0
    # ROADMAP_v3 §113 (WT1). Every fetch that failed, by normalized URL:
    # {"url", "error", "passes"}. The COMPLEMENT of `documents`, kept here
    # because this module owns URL identity: "the run never read this" has
    # to mean the same URL that "the run read this" means.
    failures: dict = field(default_factory=dict)
    # Normalized URLs a fetch was ASKED for and answered, which a redirect
    # stores under another key. A failure here is no longer wanted.
    resolved: set = field(default_factory=set)
    workspace_reads: dict = field(default_factory=dict)
    workspace_aliases: dict = field(default_factory=dict)

    # -- ingest ----------------------------------------------------------

    def add(self, tool_name: str, result, retrieved_at: str | None = None,
            *, params=None) -> int:
        """Absorb one tool result. Returns how many documents it added or
        improved.

        Anything unrecognised is ignored silently: this is attached to
        EVERY tool result a research pass produces, and a `todo_write`
        return value is not a defect worth a log line. A recognised tool
        whose result is the error shape is also ignored -- `arxiv.py` and
        `web_search.py` both return errors rather than raising, so an
        error dict is an ordinary occurrence here.

        `retrieved_at` is for a result replayed from its stored row, when
        a resumed run rebuilds its corpus (ROADMAP_v3 §98, RS6): the time
        the row was written, not the time of the replay. None, every live
        call, stamps now.
        """
        if not isinstance(result, dict) or "error" in result:
            return 0
        if tool_name == "fetch_url":
            return self._add_fetch_url(result, retrieved_at)
        if tool_name == "arxiv_search":
            return self._add_arxiv(result, retrieved_at)
        if tool_name == "web_search":
            return self._add_web_search(result, retrieved_at)
        if tool_name == "read":
            return self._add_workspace_read(result, params)
        return 0

    def _add_workspace_read(self, result, params) -> int:
        captured = workspace_evidence.capture(result, params)
        if captured is None:
            return 0
        path, requested, text, complete = captured
        key = workspace_evidence.path_key(path)
        if key not in self.workspace_reads:
            if len(self.workspace_reads) >= MAX_DOCUMENTS:
                return 0
            self.workspace_reads[key] = workspace_evidence.WorkspaceRead(path)
        document = self.workspace_reads[key]
        alias = workspace_evidence.path_key(requested)
        if self.workspace_aliases.setdefault(alias, key) != key:
            self.workspace_aliases[alias] = None
        before = len(document.pages)
        document.add(text, complete, MAX_WORKSPACE_CHARS)
        return int(len(document.pages) > before)

    def workspace_read(self, citation: str):
        key = workspace_evidence.path_key(citation)
        if not citation.startswith(workspace_evidence.PREFIX):
            key = self.workspace_aliases.get(key, key)
        return self.workspace_reads.get(key)

    def _add_fetch_url(self, result: dict, retrieved_at=None) -> int:
        # `url` is the URL that ANSWERED, after redirects -- which is what
        # fetch_url.py:89-95 says the grounding pass attributes the text
        # to, and therefore what the model will cite.
        #
        # `offset` is ROADMAP_v3 §51 (PG7). A result without one is a
        # pre-§51 shape or a hand-built fixture, and 0 is the right reading
        # of both: a whole document starting at the beginning.
        offset = result.get("offset")
        if not isinstance(offset, int) or offset < 0:
            offset = 0
        return self._store(
            url=result.get("url"),
            text=result.get("content"),
            title="",
            tool="fetch_url",
            offset=offset,
            retrieved_at=retrieved_at,
        )

    def _add_arxiv(self, result: dict, retrieved_at=None) -> int:
        added = 0
        for entry in result.get("results") or ():
            if not isinstance(entry, dict):
                continue
            arxiv_id = (entry.get("arxiv_id") or "").strip()
            if not arxiv_id:
                continue
            title = (entry.get("title") or "").strip()
            summary = (entry.get("summary") or "").strip()
            # Title AND abstract, joined. The title carries the paper's
            # subject in the compressed form a claim is usually phrased in,
            # and a 600-char abstract that opens on background prose can
            # otherwise match a claim about the paper's own topic poorly.
            text = "\n\n".join(p for p in (title, summary) if p)
            added += self._store(
                url=f"https://arxiv.org/abs/{arxiv_id}",
                text=text,
                title=title,
                tool="arxiv_search",
                retrieved_at=retrieved_at,
            )
        return added

    def _add_web_search(self, result: dict, retrieved_at=None) -> int:
        added = 0
        for entry in result.get("results") or ():
            if not isinstance(entry, dict):
                continue
            title = (entry.get("title") or "").strip()
            snippet = (entry.get("snippet") or "").strip()
            text = "\n\n".join(p for p in (title, snippet) if p)
            added += self._store(
                url=entry.get("url"),
                text=text,
                title=title,
                tool="web_search",
                retrieved_at=retrieved_at,
            )
        return added

    def _store(self, url, text, title: str, tool: str, offset=None,
               retrieved_at=None) -> int:
        """Absorb one document, or one PAGE of one (ROADMAP_v3 §51, PG7).

        `offset` is the source position this text starts at, or None from a
        tool that does not page. None and 0 are NOT the same thing here:
        None means "this is the whole of what that tool returns", 0 means
        "this is the first page of something that may have more".

        WHY THE PAGED CASE CANNOT USE LONGEST-WINS. Measured, batch 105,
        before any of this was written: a corpus given page 1 and then page
        2 of one URL returned 1 then **0** -- `len(existing.text) >=
        len(cleaned)` is 5000 >= 5000, so page 2 was DROPPED and the held
        text stayed page 1. Paging would then have made the model better
        informed and the grounding pass no better, and the divergence is
        invisible from both sides: the model reads four pages and the score
        is computed against the first. The near miss is worse than the
        miss -- a page 2 one character longer REPLACED page 1 outright,
        leaving the corpus holding the middle of a document and attributing
        it to the whole URL.
        """
        if not isinstance(url, str) or not isinstance(text, str):
            return 0
        key = normalize_url(url)
        if not key:
            return 0

        existing = self.documents.get(key)

        # A continuation extends what is held; anything else competes on
        # length exactly as it did before §51.
        continuing = (
            offset is not None
            and offset > 0
            and existing is not None
            and existing.tool == tool
        )

        if continuing:
            # How much of this page is already held. Covers all three
            # shapes with one subtraction: an exact continuation overlaps
            # by nothing, a re-read of the same page overlaps entirely and
            # contributes the empty string, and a page that starts inside
            # what is held contributes only its tail. A page starting
            # BEYOND the held text leaves a gap -- appended anyway, because
            # the text is real and the alternative is losing it, and an
            # incomplete document is what this corpus already holds for
            # every source the byte cap cut.
            #
            # There is deliberately NO `if overlap >= len(text): return 0`
            # above this. One was written, and a mutation pass showed it
            # could be deleted with no test failing anywhere -- because the
            # slice already yields "" in exactly the cases it guarded, and
            # the empty-addition check below catches them. Batch 103's
            # lesson applies to a guard that cannot fire as much as to one
            # that fires in the wrong place: it reads as the thing
            # protecting you.
            overlap = existing.next_offset - offset
            addition = redact_output_text(text[max(0, overlap):])
            if not addition.strip():
                return 0
            merged = (existing.text + addition)[:MAX_DOCUMENT_CHARS]
            if merged == existing.text:
                return 0
            self.documents[key] = SourceDocument(
                url=key, text=merged, title=existing.title,
                tool=tool, retrieved_at=retrieved_at or _now(),
                next_offset=max(existing.next_offset, offset + len(text)),
            )
            return 1

        cleaned = redact_output_text(text).strip()
        if len(cleaned) < MIN_DOCUMENT_CHARS:
            return 0
        cleaned = cleaned[:MAX_DOCUMENT_CHARS]

        if existing is not None and len(existing.text) >= len(cleaned):
            return 0
        if existing is None and len(self.documents) >= MAX_DOCUMENTS:
            # Counted rather than logged per drop: a run that hits this is
            # hitting it repeatedly, and the count is what the trace line
            # at the end of the stage reports.
            self.dropped += 1
            return 0

        self.documents[key] = SourceDocument(
            url=key, text=cleaned, title=title or (existing.title if existing else ""),
            tool=tool, retrieved_at=retrieved_at or _now(),
            # In the SOURCE's positions, so the next page's offset can be
            # compared against it. `len(text)` and not `len(cleaned)`:
            # redaction and stripping change how much is HELD, never where
            # the page sat in the document it came from.
            next_offset=(offset + len(text)) if offset is not None else 0,
        )
        return 1

    # -- §113 (WT1): what the run asked for and did not get ---------------

    def note_failure(self, tool_name: str, params, result,
                     where: str = "") -> bool:
        """Record one failed `fetch_url`. Returns whether it was recorded.

        Only fetch_url: a failed search is not a source anyone could supply,
        and `arxiv_search`'s and `web_search`'s errors name a query, not a
        document. `params` is the call's input, because an error result
        does not say which URL it was for."""
        if tool_name != "fetch_url" or not isinstance(params, dict):
            return False
        url = params.get("url")
        if workspace_evidence.looks_local(url):
            return False
        key = normalize_url(url) if isinstance(url, str) else ""
        if not key:
            return False
        error = result.get("error") if isinstance(result, dict) else None
        entry = self.failures.setdefault(
            key, {"url": url.strip(), "error": "", "passes": []})
        # The LATEST error: a 429 that became a 403 on the retry is a 403.
        entry["error"] = redact_output_text(str(error or ""))[:300]
        if where and where not in entry["passes"]:
            entry["passes"].append(where)
        return True

    def note_obtained(self, tool_name: str, params) -> None:
        """A fetch of `params["url"]` answered. Its text is stored under the
        URL that ANSWERED, so the one asked for is noted here too."""
        if tool_name != "fetch_url" or not isinstance(params, dict):
            return
        url = params.get("url")
        key = normalize_url(url) if isinstance(url, str) else ""
        if key:
            self.resolved.add(key)

    def add_supplied(self, name: str, text: str,
                     retrieved_at: str | None = None,
                     url: str | None = None) -> int:
        """A file the user supplied (§113, WT3), under `supplied/<name>`.
        Redacted and bounded like every other document.

        `url` is the address the file was matched to (WT8): the same text is
        held under it too, so a claim citing that address is checked against
        the user's copy, replacing a search snippet or an abstract but never
        a page a fetch read."""
        added = self._store(url=f"supplied/{name}", text=text, title=name,
                            tool="supplied", retrieved_at=retrieved_at)
        held = self.documents.get(normalize_url(f"supplied/{name}"))
        key = normalize_url(url) if isinstance(url, str) else ""
        if held is None or not key:
            return added
        current = self.documents.get(key)
        if current is not None and current.tool not in (
                "web_search", "arxiv_search"):
            return added
        if current is None and len(self.documents) >= MAX_DOCUMENTS:
            self.dropped += 1
            return added
        self.documents[key] = replace(held, url=key)
        return added + 1

    def reading(self, url: str) -> str:
        """How much of `url` this run read: "full", "snippet" (a search
        result's), "abstract" (arXiv's), or "none"."""
        key = normalize_url(url) if isinstance(url, str) else ""
        document = self.documents.get(key)
        if document is None:
            return "full" if key in self.resolved else "none"
        return {"web_search": "snippet",
                "arxiv_search": "abstract"}.get(document.tool, "full")

    # -- read ------------------------------------------------------------

    def get(self, url: str):
        """The document held for `url`, or None. Normalizes first, so a
        caller passing the model's spelling gets the fetched page."""
        return self.documents.get(normalize_url(url))

    def text_for(self, url: str) -> str:
        document = self.get(url)
        return document.text if document is not None else ""

    def __len__(self) -> int:
        return len(self.documents)

    def __bool__(self) -> bool:
        # Explicit, because __len__ alone would make an empty corpus
        # falsy and every `if corpus:` guard in the orchestrator would
        # then mean "if anything was fetched" rather than "if a corpus is
        # being collected at all". Those are different questions and the
        # first one is never the one being asked.
        return True

    def artifact_entries(self) -> list[dict]:
        """Every document, newest spelling of each URL, sorted for a
        stable diff between runs."""
        return [self.documents[key].as_artifact()
                for key in sorted(self.documents)]
