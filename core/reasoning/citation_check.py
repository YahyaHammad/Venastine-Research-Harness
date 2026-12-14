"""
core/reasoning/citation_check.py

ROADMAP_v4 §159 (CC1-CC8). Whether a claim's cited papers are the papers it
names, and whether a paper link nobody opened has a record at all.

A citation here is a grounding source: a link and a quote. The quote is
already checked against the page wherever the run held the whole of it
(`source_scoring._verify_quote`), which is what catches an invented quote.
Two things stay open after that, and these are what this checks:

  * A paper link the run never opened. Its quote could not be checked, so
    nothing says the paper exists. A DOI or arXiv id is looked up; an id
    OpenAlex has no record of is "unresolved" (CC5), never "made up": many
    real DOIs are not indexed and new arXiv papers arrive late.
  * A claim that names a paper in the citation form a reader trusts --
    "Smith et al. (2021)", "(Smith and Lee, 2021)" -- while its cited
    papers are by other people, or from another year. An author's name must
    be on one of the cited papers, and the year within YEAR_SLACK of that
    paper's (a preprint and its journal version are often a year apart).

FLAG, NEVER DEDUCT (CC2). Nothing here touches a score, a tier, a status or
a prompt. The result is written on each paper source under KEY, which is
what claims.json and the grounding file show, and read back by the
annotated draft, the trace and a study's results. It is written AFTER
final synthesis and the review, the last passes a model reads claims in,
and `for_a_model` takes it off a claim besides, so no model is shown it.

ONLY WHILE `scholar_lookup` IS ON (CC3), and through `ScholarLookup.record`,
which is `work` and its cache: authority scoring has already asked for
every cited paper, so the check makes no request of its own. What is sent
is what was always sent: the paper's identifier, never the question.

WHAT IT CANNOT SEE (CC6). A name is read only in a citation's own forms:
"Name et al. (2021)", "Name et al., 2021", "Name and Name (2021)", and a
parenthetical "(Name, 2021)" with "; " between several. "Name (2021)" alone
is not read, because "the Transformer (2017)" and "COVID (2020)" have that
form too, and neither is an all-capitals name like "(WHO, 2020)", which is
an organisation an author list does not hold. A title is not compared: a
source carries no title of its own to compare OpenAlex's with.

Pure code over a lookup the caller passes, so the suite drives it offline.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field

from core.reasoning import workspace_evidence
from core.reasoning.scholar import doi_for

#: The key each checked paper source carries the result under.
KEY = "citation_check"

FOUND, NONE, UNCHECKED = "found", "none", "unchecked"
MATCHES, YEAR_DIFFERS, NOT_AN_AUTHOR = "matches", "year_differs", "not_an_author"

#: How far a named year may be from the cited paper's and still match: a
#: preprint and its journal version are often a year apart (CC6).
YEAR_SLACK = 1

#: What is kept of the record a source is checked against: enough for a
#: reader to see which paper it is, and no more.
TITLE_CHARS = 300
AUTHORS_KEPT = 3

_PARTICLES = ("van", "von", "de", "der", "den", "del", "della", "di", "da",
              "du", "la", "le", "dos", "das", "ten", "ter")
_PARTICLE = r"(?:(?:" + "|".join(_PARTICLES) + r")\s+)*"
_WORD = r"[^\W\d_]+(?:[-'’][^\W\d_]+)*"
_NAME = _PARTICLE + _WORD
_YEAR = r"(?:19|20)\d{2}"
_OTHER = rf"(?:\s+et\s+al\.?|\s+(?:and|&)\s+{_NAME})"

# "Smith et al. (2021)", "Smith and Lee (2021)", "Smith et al., 2021".
_NARRATIVE = re.compile(
    rf"(?<![^\W\d_])(?P<name>{_NAME}){_OTHER}\s*,?\s*"
    rf"(?:\(\s*(?P<year>{_YEAR})[a-z]?\s*\)|(?P<bare>{_YEAR})[a-z]?\b)")
_PAREN = re.compile(r"\(([^()]{1,400})\)")
_ONE_CITATION = re.compile(
    rf"(?:(?:e\.g\.|see|cf\.)\s*,?\s*)?(?P<name>{_NAME}){_OTHER}?\s*,?\s+"
    rf"(?P<year>{_YEAR})[a-z]?", re.IGNORECASE)


# ---------------------------------------------------------------------------
# ---- Reading a claim -------------------------------------------------------
# ---------------------------------------------------------------------------

def _field(item, name, default=None):
    """`name` from a live Claim or from its stored form (a dict)."""
    if isinstance(item, dict):
        return item.get(name, default)
    return getattr(item, name, default)


def _text_of(claim) -> str:
    """The text the claim carries into the report (thin_evidence's
    published_text), for a live claim or a stored one."""
    for name in ("final_text", "revision_text", "text"):
        value = _field(claim, name)
        if isinstance(value, str) and value:
            return value
    return ""


def _is_a_name(name: str) -> bool:
    """A surname as a citation writes it: capitalised, not all capitals."""
    last = name.split()[-1]
    if not last[:1].isupper():
        return False
    letters = [ch for ch in last if ch.isalpha()]
    return not (len(letters) > 1 and all(ch.isupper() for ch in letters))


def attributions(text: str) -> list[tuple[str, int]]:
    """The (name, year) pairs `text` cites a paper by, in order, each once."""
    found: list[tuple[int, str, int]] = []
    text = text if isinstance(text, str) else ""
    for match in _NARRATIVE.finditer(text):
        year = match.group("year") or match.group("bare")
        found.append((match.start(), match.group("name"), int(year)))
    for group in _PAREN.finditer(text):
        for part in group.group(1).split(";"):
            match = _ONE_CITATION.fullmatch(part.strip())
            if match:
                found.append((group.start(1), match.group("name"),
                              int(match.group("year"))))
    seen, ordered = set(), []
    for _, name, year in sorted(found, key=lambda item: item[0]):
        name = " ".join(name.split())
        if not _is_a_name(name) or (name.casefold(), year) in seen:
            continue
        seen.add((name.casefold(), year))
        ordered.append((name, year))
    return ordered


# Letters NFKD leaves whole ("Łukasz", "Søren", "Đorđević"), written the
# way an English text usually spells them.
_PLAIN_LETTERS = str.maketrans({
    "ł": "l", "Ł": "L", "ø": "o", "Ø": "O", "đ": "d", "Đ": "D",
    "ß": "ss", "æ": "ae", "Æ": "AE", "œ": "oe", "Œ": "OE", "ı": "i",
    "þ": "th", "Þ": "Th", "ð": "d", "Ð": "D",
})


def _fold(text) -> tuple[str, ...]:
    """Words for comparing names: accents, case and punctuation set aside."""
    decomposed = unicodedata.normalize(
        "NFKD", str(text or "").translate(_PLAIN_LETTERS))
    plain = "".join(ch for ch in decomposed if not unicodedata.combining(ch))
    return tuple(re.sub(r"[^\w]+|[\d_]+", " ", plain.casefold()).split())


def _is_author(name: str, authors) -> bool:
    """Whether `name` is one of `authors`: its words, in order, in one of
    their names ("van der Maaten" in "Laurens van der Maaten")."""
    wanted = _fold(name)
    if not wanted:
        return False
    for author in authors:
        words = _fold(author)
        if any(words[i:i + len(wanted)] == wanted
               for i in range(len(words) - len(wanted) + 1)):
            return True
    return False


# ---------------------------------------------------------------------------
# ---- Reading a record ------------------------------------------------------
# ---------------------------------------------------------------------------

def _year(work: dict):
    year = work.get("publication_year")
    if isinstance(year, int) and not isinstance(year, bool):
        return year
    date = work.get("publication_date")
    if isinstance(date, str) and re.match(r"\d{4}", date):
        return int(date[:4])
    return None


def _authors(work: dict) -> list[str]:
    names = []
    authorships = work.get("authorships")
    for entry in authorships if isinstance(authorships, list) else ():
        author = entry.get("author") if isinstance(entry, dict) else None
        name = author.get("display_name") if isinstance(author, dict) else None
        if isinstance(name, str) and name.strip():
            names.append(" ".join(name.split()))
    return names


def compare(name: str, year: int, authors, record_year,
            whole: bool = True):
    """One named citation against one record: MATCHES, YEAR_DIFFERS,
    NOT_AN_AUTHOR, or None when the record cannot say (an author list cut
    short that does not hold the name)."""
    if not _is_author(name, authors):
        return NOT_AN_AUTHOR if whole else None
    if record_year is not None and abs(year - record_year) > YEAR_SLACK:
        return YEAR_DIFFERS
    return MATCHES


# ---------------------------------------------------------------------------
# ---- The check -------------------------------------------------------------
# ---------------------------------------------------------------------------

def _papers(claim) -> list[dict]:
    """The claim's sources that are papers by id: a DOI or an arXiv id."""
    sources = _field(claim, "grounding_sources") or []
    return [s for s in sources if isinstance(s, dict)
            and not workspace_evidence.is_workspace_source(s)
            and doi_for(str(s.get("url") or ""))]


def _seen(corpus, url: str) -> bool:
    """Whether the run read anything at `url`: a page, an abstract or a
    search result's title. A paper it saw is known to exist."""
    if corpus is None:
        return False
    document = corpus.get(url)
    return document is not None and any(t for t in document.texts())


def clear(claims) -> None:
    """Take every earlier result off `claims`, so a run resumed after a
    check carries only its own."""
    for claim in claims:
        for source in _field(claim, "grounding_sources") or []:
            if isinstance(source, dict):
                source.pop(KEY, None)


def check(claims, lookup, corpus=None) -> None:
    """Check every paper source of `claims`, writing each result under KEY.

    `lookup` is the run's ScholarLookup. Off, nothing is written: a run
    without the lookup carries no result, rather than a result saying
    "unchecked" on every paper.
    """
    clear(claims)
    if lookup is None or not lookup.enabled:
        return
    for claim in claims:
        papers = _papers(claim)
        if not papers:
            continue
        named = attributions(_text_of(claim))
        for source in papers:
            url = str(source.get("url"))
            state, work = lookup.record(url)
            entry = {"record": state, "seen": _seen(corpus, url)}
            if state == FOUND:
                authors = _authors(work)
                whole = not work.get("is_authors_truncated")
                year = _year(work)
                title = " ".join(str(work.get("title") or "").split())
                if len(title) > TITLE_CHARS:
                    title = title[:TITLE_CHARS - 1].rstrip() + "…"
                entry.update({
                    "title": title, "year": year,
                    "authors": authors[:AUTHORS_KEPT],
                    "more_authors": max(0, len(authors) - AUTHORS_KEPT),
                })
                results = [{"name": n, "year": y,
                            "result": compare(n, y, authors, year, whole)}
                           for n, y in named]
                results = [r for r in results if r["result"] is not None]
                if results:
                    entry["named"] = results
            source[KEY] = entry


def for_a_model(claim: dict) -> dict:
    """`claim` (vars of one) without the check's results, for a pass that
    shows claims to a model (CC2). The same dict when there is nothing to
    take off, so a run without the check is shown what it always was."""
    sources = claim.get("grounding_sources")
    if not isinstance(sources, list) or not any(
            isinstance(s, dict) and KEY in s for s in sources):
        return claim
    return {**claim, "grounding_sources": [
        {k: v for k, v in s.items() if k != KEY} if isinstance(s, dict) else s
        for s in sources]}


# ---------------------------------------------------------------------------
# ---- What it found ---------------------------------------------------------
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class Problem:
    """One thing a reader should look at on one claim."""
    kind: str            # "not_an_author", "year_differs" or "unresolved"
    name: str = ""       # the name the claim cites, for the first two
    year: int | None = None
    paper_years: tuple = ()
    url: str = ""        # the link, for "unresolved"


def problems(claim) -> list[Problem]:
    """What the check found wrong on `claim`, live or stored.

    A named citation is a problem only when NO cited paper matches it, so
    a claim citing the paper and a review of it is not flagged for the
    review (CC6). One with no paper to compare against is not a problem
    either: nothing could be checked.
    """
    out: list[Problem] = []
    entries = [s.get(KEY) for s in _field(claim, "grounding_sources") or []
               if isinstance(s, dict) and isinstance(s.get(KEY), dict)]
    named: dict = {}
    for entry in entries:
        for item in entry.get("named") or ():
            if isinstance(item, dict):
                key = (item.get("name"), item.get("year"))
                named.setdefault(key, []).append((item.get("result"),
                                                  entry.get("year")))
    for (name, year), results in named.items():
        if any(result == MATCHES for result, _ in results):
            continue
        years = tuple(sorted({y for result, y in results
                              if result == YEAR_DIFFERS and y is not None}))
        kind = YEAR_DIFFERS if years else NOT_AN_AUTHOR
        out.append(Problem(kind, str(name), year, years))
    for source in _field(claim, "grounding_sources") or []:
        entry = source.get(KEY) if isinstance(source, dict) else None
        if isinstance(entry, dict) and entry.get("record") == NONE \
                and not entry.get("seen"):
            out.append(Problem("unresolved", url=str(source.get("url"))))
    return out


def describe(problem: Problem) -> str:
    """One problem in a sentence, for the annotated draft."""
    if problem.kind == "unresolved":
        return (f"{problem.url} has no OpenAlex record, and the run never "
                f"opened it")
    cited = f"{problem.name} ({problem.year})"
    if problem.kind == YEAR_DIFFERS:
        years = " or ".join(str(y) for y in problem.paper_years)
        return f"names {cited}, and the cited paper by {problem.name} is from {years}"
    return f"names {cited}, and no cited paper has an author named {problem.name}"


@dataclass
class Tally:
    """One run's results, counted."""
    papers: int = 0
    unchecked: int = 0
    mismatched: list = field(default_factory=list)   # claim ids
    unresolved: int = 0

    @property
    def checked(self) -> bool:
        return self.papers > self.unchecked


def tally(claims) -> Tally:
    """Count a run's results, from live claims or a stored run's."""
    counted = Tally()
    for claim in claims or ():
        if not isinstance(claim, dict) and not hasattr(claim, "grounding_sources"):
            continue
        entries = [s.get(KEY) for s in _field(claim, "grounding_sources") or []
                   if isinstance(s, dict) and isinstance(s.get(KEY), dict)]
        counted.papers += len(entries)
        counted.unchecked += sum(1 for e in entries
                                 if e.get("record") == UNCHECKED)
        found = problems(claim)
        if any(p.kind != "unresolved" for p in found):
            counted.mismatched.append(str(_field(claim, "id", "")))
        counted.unresolved += sum(1 for p in found if p.kind == "unresolved")
    return counted


def trace_line(counted: Tally, lookup=None) -> str | None:
    """The run's trace line, or None when no claim cited a paper by id."""
    if not counted.papers:
        return None
    line = (f"Citation check: {counted.papers} paper source(s); "
            f"{len(counted.mismatched)} claim(s) name a paper their cited "
            f"papers do not match")
    if counted.mismatched:
        line += f" ({', '.join(counted.mismatched)})"
    line += (f"; {counted.unresolved} link(s) the run never opened have no "
             f"OpenAlex record.")
    if counted.unchecked:
        why = getattr(lookup, "failed_reason", None)
        line += (f" {counted.unchecked} not checked"
                 f"{f': the lookup ended ({why})' if why else ''}.")
    return line


def summary(tallies) -> str | None:
    """The study results' line for one arm's completed pipeline runs, or
    None when none of them had a paper checked."""
    runs = [t for t in tallies if t.checked]
    if not runs:
        return None
    flagged = sum(1 for t in runs if t.mismatched)
    claims = sum(len(t.mismatched) for t in runs)
    unresolved = sum(t.unresolved for t in runs)
    return (f"citation check: {flagged} of {len(runs)} run(s) with a claim "
            f"naming a paper its cited papers do not match ({claims} claim(s) "
            f"in all); never-opened links with no record: {unresolved}.")


__all__ = [
    "AUTHORS_KEPT", "FOUND", "KEY", "MATCHES", "NONE", "NOT_AN_AUTHOR",
    "Problem", "TITLE_CHARS", "Tally", "UNCHECKED", "YEAR_DIFFERS",
    "YEAR_SLACK", "attributions", "check", "clear", "compare", "describe",
    "for_a_model", "problems", "summary", "tally", "trace_line",
]
