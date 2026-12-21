"""
core/reasoning/lineage.py

ROADMAP_v3 §112 (LG1-LG3, LG5-LG10; batch 351). The papers a research run
read, with what each one cites and what cites it, and the works the field
around them cites that none of them do.

THE PROBLEM IT ANSWERS. A researcher found a run's prior-art survey
possibly circular -- the seed paper's own reference list re-sorted -- and
that it followed citations toward the high-level work and missed the
parallel lines that do not cite each other. No tool returned a work's
references or citers, and no stage read a graph, so the model built one
itself through `fetch_url` to OpenAlex when it could.

WHAT THIS DOES, AND WHERE. After Pass 1, in code, while `scholar_lookup` is
on (LG6): the papers Pass 1 read in full or cited, and any the question
names, are the seeds (LG5); each one's references and its best citers are
looked up through the run's own ScholarLookup, so the key, the pace, the
cache and the failure state are §107's; and the works those citers cite
most that no seed cites are listed. The record is `lineage.json` and a
report section written here (LG7). NO PASS SEES IT and nothing is scored
from it: citation counts choose what is read and never what is believed
(LG3), and handing the lineage to the plan and completeness passes is LG4,
which waits on §115.

ONE ORDER FOR A LIST OF WORKS (LG8, the owner's choice). OpenAlex's own
field-and-age `citation_normalized_percentile` where a work has one; where
it has none -- a preprint, mostly: 17 of the 18 gaps among one preprint's
200 most-cited citers -- the work's citations per year, ranked among the
same list's works as a 0-1 figure. One 0-1 scale, so one sort, and each
row says which basis it used. A spent budget leaves no row at all rather
than a row without its percentile, because the percentile comes in the
same request.

WHAT IT DOES NOT DO YET (the owner's choice). Clusters and the ring flag
LG2 asks for: measured on five seeds, the neighbourhood was one connected
component of 333 of 357 works, so grouping by connection finds nothing and
a ring needs a method and a threshold nothing has measured.

Pure functions take plain dicts; `build` is the only one that asks
OpenAlex, and only through the ScholarLookup it is handed.
"""

from __future__ import annotations

import re
import unicodedata
from collections import Counter
from datetime import date

from core.reasoning.payload_validation import finite_number
from core.reasoning.scholar import _DOI_RE, _DOI_TRIM, doi_for, openalex_id
from safety.policy_enforcement import redact_output_text
from tools.builtin._net_common import ThirdPartyText

FILENAME = "lineage.json"
HEADING = "## What the field cites beyond these sources"
VERSION = 1

#: What a seed is asked for: a row's fields and what it cites.
SEED_SELECT = ("id,doi,display_name,publication_year,cited_by_count,type,"
               "is_retracted,primary_location,citation_normalized_percentile,"
               "referenced_works")
#: What any other work is asked for: enough to rank it and to name it.
ROW_SELECT = ("id,doi,display_name,publication_year,cited_by_count,type,"
              "is_retracted,primary_location,citation_normalized_percentile")
#: What a kept citer is asked for a second time: what it cites. Apart from
#: ROW_SELECT because a reference list is 4.6 kB a row (measured), and the
#: 200 citers ranked per seed need none of them.
REFS_SELECT = "id,referenced_works"

#: Third-party text from OpenAlex, bounded where it is read (#131), as
#: `arxiv_search` bounds a title.
MAX_TITLE_CHARS = 300
MAX_VENUE_CHARS = 200

#: Which number a row's `standing` is (LG8).
BASIS_OPENALEX = "openalex_percentile"
BASIS_POOL = "pool_rank"

#: Where a seed came from.
FROM_READ = "read"
FROM_CITED = "cited"
FROM_QUESTION = "question"

#: The record's status.
COMPLETE = "complete"
STOPPED = "stopped"
NO_SEEDS = "no_seeds"

_URL_RE = re.compile(r"https?://[^\s<>()\[\]{}\"'`]+")
_ARXIV_TEXT_RE = re.compile(r"\barxiv:\s*(\d{4}\.\d{4,5})(?:v\d+)?\b",
                            re.IGNORECASE)


# ---------------------------------------------------------------------------
# ---- Seeds (LG5) -----------------------------------------------------------
# ---------------------------------------------------------------------------

def _dois_in(text: str) -> list[str]:
    """Every DOI and arXiv id written in `text`, as the DOI OpenAlex keys
    on, in order. URLs go through `doi_for`, the one reading of what paper
    an address names; a bare DOI and an `arXiv:` id are read here."""
    found = []
    text = text if isinstance(text, str) else ""
    for match in _URL_RE.finditer(text):
        doi = doi_for(match.group(0))
        if doi:
            found.append(doi)
    for match in _DOI_RE.finditer(text):
        found.append(match.group(0).rstrip(_DOI_TRIM).lower())
    for match in _ARXIV_TEXT_RE.finditer(text):
        found.append(f"10.48550/arxiv.{match.group(1)}".lower())
    return found


def seed_candidates(corpus, question: str = "", drafts=()) -> list[dict]:
    """[{"doi", "url", "from"}], each paper once, first seen first.

    The sources the run read IN FULL come first, in the order it read them;
    then every paper Pass 1's draft cites by address, DOI or arXiv id, and
    every one the question names. A search snippet or an arXiv abstract the
    draft does not cite is a search result, not a paper the run read.
    """
    seen: dict = {}

    def add(doi, url, origin):
        if doi and doi not in seen:
            seen[doi] = {"doi": doi, "url": url, "from": origin}

    documents = getattr(corpus, "documents", None) or {}
    for document in list(documents.values()):
        url = getattr(document, "url", "")
        if corpus.reading(url) == "full":
            add(doi_for(url), url, FROM_READ)
    for text in drafts or ():
        for doi in _dois_in(text):
            add(doi, None, FROM_CITED)
    for doi in _dois_in(question):
        add(doi, None, FROM_QUESTION)
    return list(seen.values())


# ---------------------------------------------------------------------------
# ---- Rows and their order (LG8) ---------------------------------------------
# ---------------------------------------------------------------------------

def _plain(value, limit: int, third=None) -> tuple[str, bool]:
    """Third-party text as one line: redacted, then control and format
    characters (bidi, zero-width) dropped, whitespace collapsed, and cut at
    `limit` -- redacted BEFORE the cut, RB1's order. `third` is the call's
    `ThirdPartyText`, which counts a redaction so the caller says once that
    something was altered (#49); without one the text is redacted alone.
    (text, cut)."""
    if not isinstance(value, str):
        return "", False
    if third is not None:
        value, _ = third.text(value, len(value))
    else:
        value = redact_output_text(value)
    text = "".join(ch for ch in value if ch.isspace()
                   or unicodedata.category(ch) not in ("Cc", "Cf"))
    text = " ".join(text.split())
    if len(text) <= limit:
        return text, False
    return text[:limit].rstrip() + "...", True


def _count(value) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def _percentile(work: dict) -> float | None:
    """OpenAlex's own field-and-age citation percentile, 0-1, or None."""
    held = work.get("citation_normalized_percentile")
    value = finite_number(held.get("value")) if isinstance(held, dict) else None
    return value if value is not None and 0.0 <= value <= 1.0 else None


def per_year(work: dict, year: int) -> float:
    """Citations per year since publication, the year itself counting as
    one; a work with no year is read as published this year."""
    published = _count(work.get("publication_year"))
    age = max(1, year - published + 1) if published is not None else 1
    return (_count(work.get("cited_by_count")) or 0) / age


def standings(works, year: int | None = None) -> dict:
    """{short id: (standing, basis)} for one list of OpenAlex works (LG8).

    OpenAlex's percentile where a work has one. Where it has none, the
    work's citations per year ranked among EVERY work in the list, as the
    share of them it is above, ties counting half; a list of one is 0.5,
    which says nothing either way."""
    year = year or date.today().year
    rows = {}
    for work in works or ():
        key = openalex_id(work.get("id")) if isinstance(work, dict) else None
        if key and key not in rows:
            rows[key] = work
    rates = {key: per_year(work, year) for key, work in rows.items()}
    others = max(1, len(rates) - 1)
    out = {}
    for key, work in rows.items():
        value = _percentile(work)
        if value is not None:
            out[key] = (value, BASIS_OPENALEX)
            continue
        if len(rates) == 1:
            out[key] = (0.5, BASIS_POOL)
            continue
        mine = rates[key]
        below = sum(1 for k, r in rates.items() if k != key and r < mine)
        ties = sum(1 for k, r in rates.items() if k != key and r == mine)
        out[key] = ((below + 0.5 * ties) / others, BASIS_POOL)
    return out


def ranked(works, year: int | None = None) -> list[tuple[dict, float, str]]:
    """[(work, standing, basis)], best first: standing, then the raw count,
    then the id, so the same answer orders the same way every time."""
    scores = standings(works, year)
    seen, out = set(), []
    for work in works or ():
        key = openalex_id(work.get("id")) if isinstance(work, dict) else None
        if key in scores and key not in seen:
            seen.add(key)
            out.append((work, *scores[key]))
    out.sort(key=lambda item: (-item[1],
                               -(_count(item[0].get("cited_by_count")) or 0),
                               openalex_id(item[0].get("id"))))
    return out


def _doi(work: dict) -> str | None:
    value = work.get("doi")
    if not isinstance(value, str) or not value.strip():
        return None
    value = value.strip()
    for prefix in ("https://doi.org/", "http://doi.org/", "doi:"):
        if value.lower().startswith(prefix):
            value = value[len(prefix):]
    return value[:300] or None


def link(row: dict) -> str:
    """Where a person reads the work: its DOI, else its OpenAlex page."""
    doi = row.get("doi")
    if doi:
        return f"https://doi.org/{doi}"
    return f"https://openalex.org/{row.get('id')}"


def row(work: dict, standing: float | None = None,
        basis: str | None = None, third=None) -> dict:
    """One work as this record keeps it, every third-party string bounded
    (`third`: see `_plain`)."""
    title, title_cut = _plain(work.get("display_name") or work.get("title"),
                              MAX_TITLE_CHARS, third)
    location = work.get("primary_location")
    source = location.get("source") if isinstance(location, dict) else None
    venue, _ = _plain(source.get("display_name") if isinstance(source, dict)
                      else None, MAX_VENUE_CHARS, third)
    kind = work.get("type")
    out = {
        "id": openalex_id(work.get("id")),
        "doi": _doi(work),
        "title": title or None,
        "year": _count(work.get("publication_year")),
        "venue": venue or None,
        "type": kind[:40] if isinstance(kind, str) else None,
        "cited_by_count": _count(work.get("cited_by_count")),
        "retracted": work.get("is_retracted") is True,
    }
    if title_cut:
        out["title_cut"] = True
    if standing is not None:
        out["standing"] = round(standing, 4)
        out["basis"] = basis
    return out


# ---------------------------------------------------------------------------
# ---- What the field cites beyond the seeds ----------------------------------
# ---------------------------------------------------------------------------

def field_works(citer_refs: dict, exclude, min_citers: int,
                limit: int) -> list[tuple[str, int]]:
    """[(work id, how many citers cite it)]: the works the citers read cite
    most, at least `min_citers` of them each, none in `exclude` (the seeds
    and everything any seed cites), the most cited first and then by id,
    at most `limit`."""
    exclude = set(exclude or ())
    counts = Counter(work for refs in (citer_refs or {}).values()
                     for work in set(refs) if work not in exclude)
    picked = [(work, n) for work, n in counts.items() if n >= min_citers]
    picked.sort(key=lambda item: (-item[1], item[0]))
    return picked[:max(0, limit)]


# ---------------------------------------------------------------------------
# ---- The stage --------------------------------------------------------------
# ---------------------------------------------------------------------------

def build(scholar, candidates, *, max_seeds: int, citers_per_seed: int,
          field_limit: int, field_min_citers: int,
          year: int | None = None) -> dict:
    """The run's lineage record, asked of OpenAlex through `scholar`.

    Stops where OpenAlex stops (a spent budget, a refused key, an outage):
    what was had is kept, `status` is STOPPED and `stopped` says why.
    """
    year = year or date.today().year
    start = scholar.calls
    third = ThirdPartyText("lineage")
    candidates = list(candidates or ())
    record = {
        "version": VERSION, "status": COMPLETE, "stopped": None,
        "caps": {"max_seeds": max_seeds, "citers_per_seed": citers_per_seed,
                 "field_works": field_limit,
                 "field_min_citers": field_min_citers},
        "candidates": len(candidates), "seeds": [], "works": {},
        "field": [], "citers_read": 0, "requests": 0,
    }
    works = record["works"]

    def finish():
        third.report()
        record["requests"] = scholar.calls - start
        if not scholar.usable:
            record["status"] = STOPPED
            record["stopped"] = scholar.failed_reason or "the lookup is off"
        elif not record["seeds"]:
            record["status"] = NO_SEEDS
        return record

    # Seeds: every candidate OpenAlex knows, once per work, the most cited
    # kept. A lookup by DOI costs no credit (measured).
    found, ids = [], set()
    for candidate in candidates:
        if not scholar.usable:
            break
        work = scholar.record(candidate.get("doi"), SEED_SELECT)
        key = openalex_id(work.get("id")) if work else None
        if key and key not in ids:
            ids.add(key)
            found.append((candidate, work))
    found.sort(key=lambda pair: (-(_count(pair[1].get("cited_by_count")) or 0),
                                 openalex_id(pair[1].get("id"))))
    chosen = found[:max(0, max_seeds)]
    if not chosen:
        return finish()

    seed_ids = [openalex_id(work.get("id")) for _, work in chosen]
    for (candidate, work), key in zip(chosen, seed_ids):
        refs = work.get("referenced_works")
        refs = [r for r in (openalex_id(x) for x in refs or ()) if r] \
            if isinstance(refs, list) else []
        works[key] = row(work, third=third)
        record["seeds"].append({
            "id": key, "url": candidate.get("url"), "doi": candidate.get("doi"),
            "from": candidate.get("from"),
            "references": list(dict.fromkeys(refs)), "references_count": len(set(refs)),
            "citers": [], "citers_total": None, "citers_ranked": 0,
        })

    # Each seed's citers: one request for its most cited, ranked, the best
    # kept (LG8, LG9).
    for seed in record["seeds"]:
        if not scholar.usable:
            break
        rows, total = scholar.citers(seed["id"], ROW_SELECT)
        order = ranked(rows, year)
        seed["citers_total"] = total
        seed["citers_ranked"] = len(order)
        for work, standing, basis in order[:max(0, citers_per_seed)]:
            kept = row(work, standing, basis, third)
            seed["citers"].append(kept["id"])
            works.setdefault(kept["id"], kept)

    # Each seed's references, named and ordered by the same rule.
    every_ref = [r for seed in record["seeds"] for r in seed["references"]]
    found_refs = scholar.works(every_ref, ROW_SELECT) if every_ref else {}
    for seed in record["seeds"]:
        rows = [found_refs[r] for r in seed["references"] if r in found_refs]
        order = ranked(rows, year)
        named = []
        for work, standing, basis in order:
            kept = row(work, standing, basis, third)
            named.append(kept["id"])
            works.setdefault(kept["id"], kept)
        # The ones OpenAlex did not return stay, unnamed, after the rest.
        have = set(named)
        seed["references"] = named + [r for r in seed["references"]
                                      if r not in have]

    # What the kept citers cite that no seed does.
    citer_ids = list(dict.fromkeys(c for seed in record["seeds"]
                                   for c in seed["citers"]))
    refs_rows = scholar.works(citer_ids, REFS_SELECT) if citer_ids else {}
    citer_refs = {}
    for key, work in refs_rows.items():
        refs = work.get("referenced_works")
        citer_refs[key] = {r for r in (openalex_id(x) for x in refs or ()) if r} \
            if isinstance(refs, list) else set()
    record["citers_read"] = len(citer_refs)
    exclude = set(seed_ids) | set(every_ref)
    picks = field_works(citer_refs, exclude, field_min_citers, field_limit)
    named = scholar.works([work for work, _ in picks], ROW_SELECT) if picks else {}
    scores = standings(list(named.values()), year)
    for work_id, citers in picks:
        if work_id in named:
            kept = row(named[work_id], *scores.get(work_id, (None, None)), third)
            works.setdefault(work_id, kept)
        record["field"].append({"id": work_id, "citers": citers})
    return finish()


# ---------------------------------------------------------------------------
# ---- What a person reads ----------------------------------------------------
# ---------------------------------------------------------------------------

def _s(n: int, word: str, plural: str | None = None) -> str:
    return f"{n} {word if n == 1 else (plural or word + 's')}"


def trace_line(record) -> str:
    """The stage's one line in the run's trace."""
    if not record:
        return ""
    seeds = record.get("seeds") or []
    candidates = record.get("candidates") or 0
    if record.get("status") == NO_SEEDS:
        if not candidates:
            return ("Lineage: skipped -- no paper the run read or cited, and "
                    "none the question names, has a DOI or an arXiv id.")
        return (f"Lineage: skipped -- OpenAlex has no record of the "
                f"{_s(candidates, 'paper')} the run read or cited.")
    references = len({r for seed in seeds for r in seed.get("references") or ()})
    citers = len({c for seed in seeds for c in seed.get("citers") or ()})
    line = (f"Lineage: {_s(len(seeds), 'seed')} of the "
            f"{_s(candidates, 'paper')} the run read or cited; "
            f"{_s(references, 'reference')} and {_s(citers, 'citing work')} "
            f"kept; {_s(len(record.get('field') or []), 'work')} the field "
            f"cites beyond them; {_s(record.get('requests') or 0, 'OpenAlex request')}.")
    if record.get("status") == STOPPED:
        line += f" OpenAlex stopped answering part way: {record.get('stopped')}"
    return line


_MD_SPECIAL = re.compile(r"([\\`*_\[\]<>#|~])")


def _md(text: str) -> str:
    """Text a report can carry as prose: nothing in it is Markdown."""
    return _MD_SPECIAL.sub(r"\\\1", text)


def _autolink(url: str) -> str:
    if re.fullmatch(r"https?://[^\s<>`]+", url):
        return f"<{url}>"
    return f"`{url.replace('`', '')}`"


def cite(entry: dict) -> str:
    """A work as one line of prose: title, year, venue, link."""
    title = entry.get("title")
    text = f"*{_md(title)}*" if title else f"OpenAlex work {entry.get('id')}"
    detail = ", ".join(str(part) for part in (
        entry.get("year"), _md(entry["venue"]) if entry.get("venue") else None)
        if part)
    if detail:
        text += f" ({detail})"
    if entry.get("retracted"):
        text += ", retracted"
    return f"{text}. {_autolink(link(entry))}"


def section(record) -> str:
    """The report's section, or "" when the field list is empty."""
    if not record or not record.get("field"):
        return ""
    works = record.get("works") or {}
    seeds = record.get("seeds") or []
    citers = record.get("citers_read") or 0
    lines = [HEADING, "",
             f"OpenAlex was asked what cites the {_s(len(seeds), 'paper')} "
             f"this run read or cited, and what the "
             f"{_s(citers, 'citing work')} with the most standing cite in "
             f"turn. These are the works those citing works cite most that "
             f"none of this run's papers cite: where the field reads that "
             f"this run did not. A citation count measures attention, not "
             f"correctness, so this is a list of what to read, and nothing "
             f"in it is evidence for any claim above.", ""]
    for entry in record["field"]:
        work = works.get(entry.get("id")) or {"id": entry.get("id")}
        lines.append(f"- {cite(work)} Cited by {entry.get('citers')} of the "
                     f"{citers}.")
    lines += ["", f"Each paper's references and the works that cite it are "
                  f"in `{FILENAME}`."]
    if record.get("status") == STOPPED:
        lines.append(f"OpenAlex stopped answering part way, so the list is "
                     f"partial: {_md(str(record.get('stopped')))}")
    return "\n".join(lines) + "\n"


def with_section(report: str, record) -> str:
    """`report` with the section after it, once: a resumed run reaches this
    again with the section already on a stored report."""
    text = section(record)
    if not text:
        return report
    body = (report or "").rstrip()
    if body.endswith(text.rstrip()):
        return report
    return f"{body}\n\n{text}" if body else text
