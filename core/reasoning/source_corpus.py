"""
core/reasoning/source_corpus.py

What a claim was actually grounded IN, kept for the length of one run.

ROADMAP_v3 §139: and the workspace files a run's claims cite, which the
corpus does not hold as documents. `workspace` reads a cited file when it
is looked up, and its text is never written to `sources/` or embedded:
see workspace_evidence.py.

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
One source is not one text, though: `arxiv_page` keeps a paper's abstract
page, PDF and HTML apart for READING, so a run that asks for the PDF is not
handed the abstract page it read before (ROADMAP_v3 §106, SO9).
`scholar.py` resolves the same URLs and imports `arxiv_id_from_url` from
here rather than re-deriving it -- a second copy of "what counts as the
same paper" is how the corpus and the scholarly lookup come to disagree
about one source in one artifact.
"""

from __future__ import annotations

import hashlib
import logging
import re
import threading
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from urllib.parse import urlsplit, urlunsplit

from core.reasoning.workspace_evidence import WorkspaceFiles
from safety.policy_enforcement import redact_output_text

logger = logging.getLogger(__name__)

# Bounds, not tuning. A research pass calls fetch_url a bounded number of
# times (§31 budgets), so these are a backstop against a pathological run
# rather than a knob anyone is expected to turn: the corpus is held in
# memory for the length of a run and then written to disk.
#
# MAX_DOCUMENT_CHARS is what one VERSION of a document may hold, and it is
# fetch_url's HELD_CHARS, pinned equal by a test (ROADMAP_v3 §106, SO1). It
# was 20,000, "deliberately well above" a page (5,000 characters then), against "a
# future tool that returns more". §51's paging and §92's whole PDFs were
# that tool, and the cap bit in normal operation: measured in batch 324, a
# paper read page by page to its end was held to its first 20,000 of 80,000
# characters, so a verbatim quote from character 40,000 read
# `quote_verified: false`, the fabricated-citation signal, on a genuine
# quote. One fetch's whole text is now held, the moment it is fetched.
#
# MAX_VERSIONS (SO3, the owner's choice): a research pass reads a page this
# run already fetched from the run's copy, and `fresh: true` fetches it
# again. A page that changed in between is kept BESIDE the version read
# before it, so a quote from either is found, at most this many: the first
# version and the newest ones.
#
# MAX_CORPUS_CHARS bounds the whole: 200 documents of 200,000 characters is
# the 40 million §106 measured as the worst case, and versions do not
# multiply it.
MAX_DOCUMENTS = 200
MAX_DOCUMENT_CHARS = 200_000
MAX_VERSIONS = 3
MAX_CORPUS_CHARS = 40_000_000

# Between two held parts of one version that do not meet: a page read at
# 40,000 after page 1 is not the text after page 1, and a window or a quote
# must not read it as if it were. Before batch 324 the two were simply
# joined.
GAP = "\n\n[...]\n\n"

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
    r"^/(?P<page>abs|pdf|html)/"
    r"(?P<id>(?:[a-z-]+(?:\.[A-Za-z]{2})?/)?[^/?#]+?)"
    r"(?P<version>v\d+)?(?:\.pdf|(?<!\.pdf)/)?$",
    re.IGNORECASE,
)

#: The page of an arXiv paper that holds its abstract and not the paper.
_ABSTRACT_PAGE = "abs"


@dataclass
class _Version:
    """One version of one document: the parts of it this run holds, BY
    POSITION in the document (ROADMAP_v3 §106).

    `spans` is `[[start, text], ...]`, sorted, disjoint and never touching:
    two parts that meet are one part. Positions are the source's own, which
    is what `fetch_url` pages by (§51, PG7) -- in its REDACTED text, the only
    position space it speaks (§52, RB3).

    WHY POSITIONS AND NOT AN APPENDED STRING. Before batch 324 a page was
    appended to what was held, and `next_offset` said how far that reached.
    Measured: a model that read page 1, then the page at 40,000, then page 2
    had page 2 DROPPED -- it started 40,000 characters before the end of
    what was held, so all of it counted as already held -- and the page at
    40,000 was spliced on directly after page 1. A genuine quote from page 2
    then read `quote_verified: false`. A model that goes back to a page it
    skipped is reading a paper, not misbehaving.

    `url` is the address this text ANSWERED at, and `pages` the pages of an
    arXiv paper it is the text of (`arxiv_page`), empty for every other
    source: one paper is one document, and its abstract page, its PDF and
    its HTML are different texts of it (SO9).

    `whole` is for text that is not paged (a search snippet, an abstract, a
    supplied file): whether it is all of the source. None for a paged
    version, whose spans and `total` answer that.
    """

    spans: list = field(default_factory=list)
    total: int = 0                 # the document's length; 0 when unknown
    more: bool = False             # a byte bound stopped the read early
    digest: str = ""               # of the whole document, from fetch_url
    retrieved_at: str = ""
    whole: bool | None = None
    # What fetch_url needs to serve a page of this version again: the URL
    # that answered, the kind, the link list, a PDF's page count. Owned by
    # fetch_url and only carried here.
    meta: dict = field(default_factory=dict)
    url: str = ""
    pages: set = field(default_factory=set)

    @property
    def abstract(self) -> bool:
        """Whether this is an arXiv paper's abstract page, which is not the
        paper. By the address that answered, not the one asked for."""
        return arxiv_page(self.url).startswith(_ABSTRACT_PAGE)

    @property
    def held(self) -> int:
        return sum(len(text) for _, text in self.spans)

    @property
    def end(self) -> int:
        return max((start + len(text) for start, text in self.spans),
                   default=0)

    def text(self) -> str:
        return GAP.join(text for _, text in self.spans)

    def complete(self) -> bool:
        """Whether this is ALL of the document. A bound that stopped the
        read, a part never fetched, or an unknown length is not."""
        if self.whole is not None:
            return self.whole
        if self.more or self.total <= 0 or len(self.spans) != 1:
            return False
        start, text = self.spans[0]
        return start == 0 and len(text) >= self.total

    def agrees(self, start: int, text: str, digest: str = "") -> bool:
        """Whether `text` at `start` is THIS version of the document.

        By digest when both sides have one, which covers parts neither
        holds. Otherwise by the text both hold: a page rebuilt from a stored
        result has no digest, and a page that differs from what is held
        where they overlap is another version. No overlap and no digests is
        taken as the same version -- there is nothing to say otherwise."""
        if self.digest and digest:
            return self.digest == digest
        end = start + len(text)
        for held_start, held in self.spans:
            lo, hi = max(start, held_start), min(end, held_start + len(held))
            if lo < hi and (held[lo - held_start:hi - held_start]
                            != text[lo - start:hi - start]):
                return False
        return True

    def add(self, start: int, text: str, room: int) -> int:
        """Hold the parts of `text` (at `start`) not held yet, at most
        `room` characters. Returns how many were added.

        Where it overlaps what is held, what is held stays: one version is
        one text, so the two agree there, and a re-read adds nothing."""
        end = start + len(text)
        pieces = []
        cursor = start
        for held_start, held in self.spans:
            held_end = held_start + len(held)
            if held_end <= cursor:
                continue
            if held_start >= end:
                break
            if held_start > cursor:
                pieces.append((cursor, text[cursor - start:held_start - start]))
            cursor = max(cursor, held_end)
        if cursor < end:
            pieces.append((cursor, text[cursor - start:]))

        added = 0
        for piece_start, piece in pieces:
            piece = piece[:max(0, room - added)]
            if not piece:
                break
            self.spans.append([piece_start, piece])
            added += len(piece)
        if added:
            self.spans.sort(key=lambda span: span[0])
            merged: list = []
            for piece_start, piece in self.spans:
                if merged and merged[-1][0] + len(merged[-1][1]) == piece_start:
                    merged[-1][1] += piece
                else:
                    merged.append([piece_start, piece])
            self.spans = merged
        return added

    def covering(self, offset: int):
        """The held part that `offset` falls in, as (start, text), or None."""
        for start, text in self.spans:
            if start <= offset < start + len(text):
                return start, text
        return None


def _held_within(version, start: int, end: int) -> list:
    """The parts of [start, end) that `version` already holds."""
    parts = []
    for held_start, held in version.spans:
        lo, hi = max(start, held_start), min(end, held_start + len(held))
        if lo < hi:
            parts.append(held[lo - held_start:hi - held_start])
    return parts


@dataclass
class HeldCopy:
    """A part of this run's copy of a page, for fetch_url to serve again
    (ROADMAP_v3 §106, SO3). `start`/`text` are one held part in the
    document's positions; `total` is the document's length."""

    url: str
    start: int
    text: str
    total: int
    more: bool
    digest: str
    title: str
    retrieved_at: str
    meta: dict


@dataclass
class SourceDocument:
    """One URL's best available text, and where it came from.

    `tool` and `retrieved_at` are provenance rather than decoration: a
    similarity score computed from a 300-char search snippet and one
    computed from a fetched page are not the same measurement, and a
    reader of the artifact has to be able to tell which they are looking
    at.

    ROADMAP_v3 §106. `text`, `next_offset`, `total` and `complete` describe
    the version `main` names, and are refreshed from `versions` by the corpus
    after every change. `versions` holds every version this run read and
    still holds, oldest first; `lost` says one was read and is no longer
    held (more than MAX_VERSIONS, or a corpus bound), so the run does not
    hold everything it read of this URL.
    """

    url: str
    text: str
    title: str = ""
    tool: str = ""
    retrieved_at: str = ""

    #: ROADMAP_v3 §51 (PG7). How far into the SOURCE document the newest
    #: version's held text reaches, in the source's own positions. 0 for a
    #: document no paging tool produced. Since §106 the held parts know
    #: their own positions (`_Version.spans`), which is what stops a page
    #: being absorbed twice; this is kept as the figure it always was.
    next_offset: int = 0
    total: int = 0
    complete: bool = False
    versions: list = field(default_factory=list, repr=False)
    lost: bool = False

    @property
    def sha256(self) -> str:
        return hashlib.sha256(self.text.encode("utf-8")).hexdigest()

    def texts(self) -> list:
        """Every held version's text, oldest first: what a quote is looked
        for in and what similarity windows are drawn from."""
        if not self.versions:
            return [self.text]
        return [version.text() for version in self.versions]

    def main(self) -> _Version:
        """The version this document's own figures describe: the newest, but
        never an arXiv abstract page while the paper itself is held (SO9)."""
        papers = [v for v in self.versions if not v.abstract]
        return (papers or self.versions)[-1]

    def abstract_only(self) -> bool:
        """Whether all this run fetched of an arXiv paper is its abstract
        page (SO9)."""
        return bool(self.versions) and all(v.abstract for v in self.versions)

    def whole(self) -> bool:
        """Whether this run holds ALL of every version of this source it
        read -- the condition for a quote not found in it to mean
        anything (§106, the owner's choice). A search snippet, an
        abstract, an arXiv paper's abstract page alone, a page cut by a
        bound, a part never fetched, or a version no longer held is not."""
        if self.lost or not self.versions or self.abstract_only():
            return False
        return all(version.complete() for version in self.versions)

    def as_artifact(self) -> dict:
        entry = {
            "url": self.url,
            "title": self.title,
            "tool": self.tool,
            "retrieved_at": self.retrieved_at,
            "sha256": self.sha256,
            "chars": len(self.text),
            "complete": self.whole(),
            "text": self.text,
        }
        if self.total:
            entry["total_chars"] = self.total
        if len(self.versions) > 1:
            # §106 (SO3): a page that changed during the run, or another
            # page of one arXiv paper (SO9). Each other version is evidence
            # a claim may have been grounded in, so it is written like the
            # one above.
            main = self.main()
            entry["earlier_versions"] = [
                {"sha256": hashlib.sha256(
                    version.text().encode("utf-8")).hexdigest(),
                 "chars": len(version.text()),
                 "retrieved_at": version.retrieved_at,
                 "text": version.text()}
                for version in self.versions if version is not main]
        if self.lost:
            entry["versions_not_held"] = True
        return entry


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def arxiv_id_from_url(url: str) -> str | None:
    """The bare arXiv id in `url`, version stripped, or None.

    Version stripped because a version is not a different paper for any
    purpose this pipeline has: the corpus keys on it, and OpenAlex's DOI
    for `2005.14165v3` is `10.48550/arXiv.2005.14165`.
    """
    if not isinstance(url, str):
        return None
    try:
        parts = urlsplit(url.strip())
    except ValueError:
        return None
    if parts.hostname is None or parts.hostname.lower() not in _ARXIV_HOSTS:
        return None
    match = _ARXIV_PATH_RE.match(parts.path)
    return match.group("id") if match else None


def arxiv_page(url: str) -> str:
    """Which page of an arXiv paper `url` names, with the version it asks
    for (`abs`, `pdfv3`, `html`), or "" when it is not an arXiv paper.

    `normalize_url` says which PAPER an address names, and that is what a
    citation needs. This says which TEXT, and that is what a reader needs:
    the abstract page is not the PDF, and v1 is not v3 (ROADMAP_v3 §106,
    SO9). An address with no version is the newest one's, which nothing
    here knows the number of, so it is a page of its own."""
    if not isinstance(url, str) or not arxiv_id_from_url(url):
        return ""
    match = _ARXIV_PATH_RE.match(urlsplit(url.strip()).path)
    return (match.group("page") + (match.group("version") or "")).lower()


def paper_url(url: str) -> str:
    """The address of the paper itself, for an arXiv abstract page: its PDF,
    in the same version. Any other address as it is."""
    page = arxiv_page(url)
    if not page.startswith(_ABSTRACT_PAGE):
        return url
    version = page[len(_ABSTRACT_PAGE):]
    return f"https://arxiv.org/pdf/{arxiv_id_from_url(url)}{version}"


def normalize_url(url: str) -> str:
    """The key two spellings of one source have to share.

    Case-folds the scheme and host, drops the fragment, drops a default
    port, drops a bare trailing slash, and collapses every arXiv `abs`, `pdf`
    and `html` spelling onto one canonical `abs` URL. Which of those pages a
    text came from is `arxiv_page`'s to say. The QUERY IS KEPT: `?id=7` is a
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
READ_TOOLS = ("fetch_url", "arxiv_search", "web_search")


@dataclass
class SourceCorpus:
    """Every source text one run retrieved, keyed by normalized URL.

    Run-scoped and passed by reference, the way `run.granted_calls` is
    (§25): one object means the corpus is already complete at the moment
    the scoring stage reads it, rather than being assembled at the end by a
    run that reached the end.

    THE LONGEST TEXT WINS between tools. One URL can arrive three times --
    as a 300-char web_search snippet, as a 600-char arXiv abstract, and as
    a page from fetch_url -- and the question every consumer asks is "what
    is the most this run knows about this page". Last-write-wins would make
    the answer depend on the order the model happened to call its tools in.
    Within fetch_url, parts are held by position (ROADMAP_v3 §106).

    SHARED BETWEEN THREADS since §106: fetch_url hands each fetch's whole
    text to the run's corpus from inside the tool, and the §113 retries
    fetch in threads. Every change is made under one lock.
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
    # ROADMAP_v3 §139. The workspace files claims cite, read by the harness
    # when scoring looks one up, and the writing calls that make a file the
    # run's own. The orchestrator sets its `started_at`.
    workspace: WorkspaceFiles = field(default_factory=WorkspaceFiles)
    # ROADMAP_v3 §106 (SO3). The URL a fetch was asked for -> the URL that
    # answered, when a redirect made their keys differ, so the run's copy is
    # found by either spelling, as fetch_url's own cache is.
    aliases: dict = field(default_factory=dict)
    _lock: threading.RLock = field(default_factory=threading.RLock,
                                   repr=False, compare=False)

    # -- ingest ----------------------------------------------------------

    def add(self, tool_name: str, result, retrieved_at: str | None = None) -> int:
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
        return 0

    def _add_fetch_url(self, result: dict, retrieved_at=None) -> int:
        """One PAGE fetch_url returned (§51, PG7).

        `url` is the URL that ANSWERED, after redirects -- which is what
        fetch_url.py says the grounding pass attributes the text to, and
        therefore what the model will cite.

        A live research pass reaches here after `hold` has taken the
        fetch's whole text, so its page is already held and adds nothing.
        What this still builds is a resumed run's corpus, from the pages
        its stored results show (§98, RS6), and the corpus of a fetch made
        with no run to hand it to.

        `offset` missing is a pre-§51 shape or a hand-built fixture, and 0
        is the right reading of both: a whole document starting at the
        beginning. `truncated` missing reads the same way. A page that says
        it is truncated at the end of the document's characters was cut by
        the byte bound: the rest was never retrieved."""
        offset = result.get("offset")
        if not isinstance(offset, int) or offset < 0:
            offset = 0
        text = result.get("content")
        if not isinstance(text, str):
            return 0
        total = result.get("chars_available")
        end = offset + len(text)
        truncated = result.get("truncated") is True
        if not isinstance(total, int) or total < 0:
            total = 0 if truncated else end
        more = truncated and end >= total
        added, _state = self._absorb(
            url=result.get("url"), start=offset, text=text, total=total,
            more=more, retrieved_at=retrieved_at)
        return added

    def hold(self, url, text, start: int = 0, total: int = 0,
             more: bool = False, digest: str = "", title: str = "",
             meta: dict | None = None, requested: str | None = None) -> str:
        """ROADMAP_v3 §106 (SO1, the owner's choice). The whole text one
        fetch_url fetch held, taken the moment it was fetched, whether or
        not the model pages through it.

        Returns what the fetch was to this run: "first" (nothing of this
        URL was held), "same" (the version already held), "changed" (a new
        version, kept beside the earlier one), or "" (nothing held: no text,
        or a bound). fetch_url says the third in the page it returns."""
        _added, state = self._absorb(
            url=url, start=start, text=text, total=total, more=more,
            digest=digest, title=title, meta=meta, requested=requested)
        key = normalize_url(url) if isinstance(url, str) else ""
        asked = normalize_url(requested) if isinstance(requested, str) else ""
        if state and asked and key and asked != key:
            with self._lock:
                self.aliases[asked] = url
        return state

    def _absorb(self, url, start: int, text, total: int = 0,
                more: bool = False, digest: str = "", title: str = "",
                meta: dict | None = None, retrieved_at=None,
                requested: str | None = None) -> tuple:
        """Hold `text` at `start` of `url`'s document: (added, state).

        Redacted on entry, as everything this module stores is, though
        fetch_url redacts before it cuts (§52, RB1) and this is a no-op on
        its text. Whitespace alone is not text: a page of it adds nothing."""
        if not isinstance(url, str) or not isinstance(text, str):
            return 0, ""
        key = normalize_url(url)
        if not key or not text.strip():
            return 0, ""
        # SO9: the pages of the paper this text is, by the address that
        # answered and by the one asked for. Empty when it is not one.
        pages = {arxiv_page(url)}
        if requested and normalize_url(requested) == key:
            pages.add(arxiv_page(requested))
        pages.discard("")
        clean = redact_output_text(text)
        stamp = retrieved_at or _now()
        with self._lock:
            existing = self.documents.get(key)
            if existing is not None and existing.tool != "fetch_url":
                # Another tool's text: longest wins, as it always has.
                if len(existing.text) >= len(clean.strip()):
                    return 0, ""
                existing = None
                del self.documents[key]
            if existing is None:
                if len(clean.strip()) < MIN_DOCUMENT_CHARS:
                    return 0, ""
                if len(self.documents) >= MAX_DOCUMENTS:
                    # Counted rather than logged per drop: a run that hits
                    # this is hitting it repeatedly, and the count is what
                    # the trace line at the end of the stage reports.
                    self.dropped += 1
                    return 0, ""
                version = _Version(total=total, more=more, digest=digest,
                                   retrieved_at=stamp, meta=dict(meta or {}),
                                   url=url, pages=pages)
                added = version.add(start, clean, self._room(version))
                if not added:
                    self.dropped += 1
                    return 0, ""
                document = SourceDocument(url=key, text="", title=title,
                                          tool="fetch_url",
                                          retrieved_at=stamp,
                                          versions=[version],
                                          lost=added < len(clean))
                self.documents[key] = document
                self._refresh(document)
                return 1, "first"

            document = existing
            # SO9: the versions of the page this text is, not of the paper's
            # other pages. A PDF read after the abstract page is the first
            # of its page, and says nothing about whether either changed.
            before = [held for held in document.versions
                      if not pages or held.pages & pages]
            version = self._version_for(document.versions, before, start,
                                        clean, digest)
            state = "same"
            if version is None:
                version = _Version(retrieved_at=stamp, url=url)
                document.versions.append(version)
                state = "changed" if before else "first"
                if len(before) >= MAX_VERSIONS:
                    # The first version stays, because it is what the
                    # earliest passes grounded on; the one after it goes.
                    document.versions = [held for held in document.versions
                                         if held is not before[1]]
                    document.lost = True
            version.pages |= pages
            wanted = len(clean) - sum(
                len(text) for text in _held_within(version, start,
                                                   start + len(clean)))
            added = version.add(start, clean, self._room(version))
            if added < wanted:
                # A bound stopped part of what this run read from being
                # held, so the run no longer holds all it read.
                document.lost = True
            version.total = max(version.total, total)
            version.more = version.more or more
            if digest and not version.digest:
                version.digest = digest
            if meta and not version.meta:
                version.meta = dict(meta)
            if title and not document.title:
                document.title = title
            if added:
                document.retrieved_at = stamp
            self._refresh(document)
            return (1 if added else 0), state

    @staticmethod
    def _version_for(held: list, before: list, start: int, text: str,
                     digest: str):
        """The held version `text` at `start` belongs to, or None for a new
        one. Of `before`, the versions of the same page: the newest that
        agrees, then any earlier one that holds part of it and agrees (a page
        of the first version read by one pass after another fetched the
        second). Then any version of `held` with the same whole-document
        digest: `/pdf/X` and `/pdf/Xv2` are one text while v2 is the newest."""
        if before and before[-1].agrees(start, text, digest):
            return before[-1]
        end = start + len(text)
        for version in reversed(before[:-1]):
            if _held_within(version, start, end) and version.agrees(
                    start, text, digest):
                return version
        for version in reversed(held):
            if digest and version.digest == digest:
                return version
        return None

    def _room(self, version) -> int:
        """How many more characters `version` may hold."""
        used = sum(v.held for document in self.documents.values()
                   for v in document.versions)
        return max(0, min(MAX_DOCUMENT_CHARS - version.held,
                          MAX_CORPUS_CHARS - used))

    @staticmethod
    def _refresh(document) -> None:
        """The figures of the version `main` names, onto the document."""
        main = document.main()
        document.text = main.text()
        document.next_offset = main.end
        document.total = main.total
        document.complete = main.complete()

    def copy_at(self, url: str, offset: int):
        """ROADMAP_v3 §106 (SO3). The part of this run's copy of `url` that a
        page at `offset` starts in, as a HeldCopy, or None when the run holds
        no fetched copy of it there -- and fetch_url then fetches.

        The NEWEST version: a page that changed was fetched again on
        purpose, and the copy a later pass reads is what it found. Of an
        arXiv paper, the newest of the page `url` names (SO9): asking for
        the PDF after the abstract page is not asking for it again. Past the
        end of a document whose length is known, the answer is known too,
        and the copy says so with no text."""
        key = normalize_url(url) if isinstance(url, str) else ""
        with self._lock:
            document = self.documents.get(key)
            if document is None and key in self.aliases:
                url = self.aliases[key]
                document = self.documents.get(normalize_url(url))
            if document is None or document.tool != "fetch_url":
                return None
            page = arxiv_page(url)
            version = next((held for held in reversed(document.versions)
                            if not page or page in held.pages), None)
            if version is None:
                return None
            part = version.covering(offset)
            if part is None:
                if not (version.total and offset >= version.total
                        and not version.more):
                    return None
                part = (offset, "")
            return HeldCopy(
                url=version.meta.get("url") or version.url or document.url,
                start=part[0], text=part[1],
                total=version.total or version.end, more=version.more,
                digest=version.digest, title=document.title,
                retrieved_at=version.retrieved_at, meta=dict(version.meta))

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

    def _store(self, url, text, title: str, tool: str, retrieved_at=None,
               whole: bool = False) -> int:
        """Absorb one text a tool returns whole -- a search snippet, an
        abstract, a supplied file -- competing with what is held on length.

        `whole` says the text is all of its source: true for a supplied
        file the harness held entire, never for a snippet or an abstract,
        which are a few hundred characters of a page or a paper (§106: a
        quote not found in one is not evidence of anything)."""
        if not isinstance(url, str) or not isinstance(text, str):
            return 0
        key = normalize_url(url)
        if not key:
            return 0
        cleaned = redact_output_text(text).strip()
        if len(cleaned) < MIN_DOCUMENT_CHARS:
            return 0
        cleaned = cleaned[:MAX_DOCUMENT_CHARS]
        stamp = retrieved_at or _now()
        with self._lock:
            existing = self.documents.get(key)
            if existing is not None and len(existing.text) >= len(cleaned):
                return 0
            if existing is None and len(self.documents) >= MAX_DOCUMENTS:
                self.dropped += 1
                return 0
            version = _Version(spans=[[0, cleaned]], retrieved_at=stamp,
                               whole=whole)
            document = SourceDocument(
                url=key, text="",
                title=title or (existing.title if existing else ""),
                tool=tool, retrieved_at=stamp, versions=[version])
            self._refresh(document)
            self.documents[key] = document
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
        # SO9: an arXiv abstract page that answered is not the paper.
        if key and not arxiv_page(url).startswith(_ABSTRACT_PAGE):
            self.resolved.add(key)

    def add_supplied(self, name: str, text: str,
                     retrieved_at: str | None = None,
                     url: str | None = None, whole: bool = False) -> int:
        """A file the user supplied (§113, WT3), under `supplied/<name>`.
        Redacted and bounded like every other document.

        `url` is the address the file was matched to (WT8): the same text is
        held under it too, so a claim citing that address is checked against
        the user's copy, replacing a search snippet, an abstract or an arXiv
        paper's abstract page but never a source a fetch read.

        `whole` (§106): the harness held all of the file, so a quote not
        found in it means what it means for a whole fetched page."""
        added = self._store(url=f"supplied/{name}", text=text, title=name,
                            tool="supplied", retrieved_at=retrieved_at,
                            whole=whole)
        held = self.documents.get(normalize_url(f"supplied/{name}"))
        key = normalize_url(url) if isinstance(url, str) else ""
        if held is None or not key:
            return added
        with self._lock:
            current = self.documents.get(key)
            if (current is not None
                    and current.tool not in ("web_search", "arxiv_search")
                    and not current.abstract_only()):
                return added
            if current is None and len(self.documents) >= MAX_DOCUMENTS:
                self.dropped += 1
                return added
            # A copy of the versions, not the same objects: the two entries
            # are two documents from here on.
            self.documents[key] = replace(
                held, url=key,
                versions=[replace(version,
                                  spans=[list(span) for span in version.spans])
                          for version in held.versions])
        return added + 1

    def reading(self, url: str) -> str:
        """How much of `url` this run read: "full", "snippet" (a search
        result's), "abstract" (arXiv's, from its search or from a paper's
        abstract page), or "none"."""
        key = normalize_url(url) if isinstance(url, str) else ""
        document = self.documents.get(key)
        if document is None:
            # Asked for here and answered at another address.
            document = self.documents.get(
                normalize_url(self.aliases.get(key, "")))
        if document is None:
            return "full" if key in self.resolved else "none"
        if document.abstract_only():
            return "abstract"
        return {"web_search": "snippet",
                "arxiv_search": "abstract"}.get(document.tool, "full")

    def retry_url(self, url: str) -> str:
        """The address to fetch on a retry of `url` (SO9): its PDF when
        `url` is an arXiv abstract page, or when an earlier fetch of `url`
        (e.g. a DOI or `/html/` link) answered with an arXiv abstract page."""
        target = paper_url(url)
        if target != url:
            return target
        key = normalize_url(url) if isinstance(url, str) else ""
        with self._lock:
            alias = self.aliases.get(key)
            if alias:
                resolved = paper_url(alias)
                if resolved != alias:
                    return resolved
            document = self.documents.get(key)
            if document is not None and document.abstract_only():
                answered = document.main().url
                resolved = paper_url(answered)
                if resolved != answered:
                    return resolved
        return url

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
