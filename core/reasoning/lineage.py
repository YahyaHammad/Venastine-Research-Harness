"""
core/reasoning/lineage.py

ROADMAP_v3 §112 (LG1-LG3, LG5-LG10, batch 351; LG11-LG14, batch 355; LG15,
batch 356; LG16-LG20, batch 357; LG21-LG23, batch 368). The papers a research run read, with what
each one cites and what cites it, the works the field around them cites that
none of them do, whether those papers are one literature or several that
hardly meet, and the lines of work around them.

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
report section written here (LG7). NO PASS SEES IT unless
`completeness_lineage` is on, which gives `completeness_input` to Pass 3c and
asks what is missing from it (LG4's second half, LG21; off, because no graded
study has shown it helps), and nothing is ever scored from it: citation counts
choose what is read and never what is believed (LG3).

ONE ORDER FOR A LIST OF WORKS (LG8, the owner's choice). OpenAlex's own
field-and-age `citation_normalized_percentile` where a work has one; where
it has none -- a preprint, mostly: 17 of the 18 gaps among one preprint's
200 most-cited citers -- the work's citations per year, ranked among the
same list's works as a 0-1 figure. One 0-1 scale, so one sort, and each
row says which basis it used. A spent budget leaves no row at all rather
than a row without its percentile, because the percentile comes in the
same request.

ONE LITERATURE OR SEVERAL (LG11, the owner's choice). Two papers are linked
when their surroundings -- a paper, its references, its kept citers and what
those cite -- share enough works, and the groups are what the links connect.
Measured on 24 topics: each stayed in one group 22 times, and two topics put
together stayed apart in 129 of 132 pairs. Nothing is drawn at random, so one
answer from OpenAlex always gives one grouping, and it costs no request but,
at most, one to name the works between groups.

THE WORK A GROUP HANGS ON (LG15). A live run on fish oil and Raynaud's came
out as one literature through a single citing work, the paper that first
joined the two. So each kept citer and each of the run's papers is taken
away in turn, and one without which its group falls into two sides is
named, with the sides.

THE LINES OF WORK AROUND THEM (LG16-LG19). Every work above -- the papers,
their references and their kept citers -- is grouped by the references it
shares with the others, by `citation_groups`, which keeps only what holds
still and leaves over half the works in no group. The report lists every
group, says which hold none of the run's papers, names each by the OpenAlex
topic most of its works carry (LG17), and shows the works its own members
cite most: the one exception to LG8's order, because the most cited work of
a group is often not what the group is about (LG19). It costs no request,
only a longer answer to the ones the stage already makes.

WHAT IT DOES NOT DO. No ring flag: a review's references cite each other no
more than an article's, over 32 matched pairs, so it is refused rather than
waiting (LG12).

Pure functions take plain dicts; `build` is the only one that asks
OpenAlex, and only through the ScholarLookup it is handed.
"""

from __future__ import annotations

import json
import re
import unicodedata
from collections import Counter
from datetime import date

from core.reasoning import citation_groups
from core.reasoning.payload_validation import finite_number
from core.reasoning.scholar import _DOI_RE, _DOI_TRIM, doi_for, openalex_id
from safety.policy_enforcement import redact_output_text
from tools.builtin._net_common import ThirdPartyText

FILENAME = "lineage.json"
HEADING = "## What the field cites beyond these sources"
LITERATURE_HEADING = "## Whether these sources are one literature"
NEARBY_HEADING = "## Lines of work around these sources"
#: Every section heading this module can end a report with. A study's packet
#: cuts a report at the first of them, so a grader is not told which arm ran.
HEADINGS = (LITERATURE_HEADING, NEARBY_HEADING, HEADING)
#: 2 since batch 355: `literatures`, and the caps it is read with. 3 since
#: batch 357: `nearby`.
VERSION = 3

#: What a work is asked for: enough to rank it and to name it.
ROW_SELECT = ("id,doi,display_name,publication_year,cited_by_count,type,"
              "is_retracted,primary_location,citation_normalized_percentile")
#: What a seed is asked for: its topic and what it cites as well. A seed's
#: references are asked for the same while the works are grouped (LG16).
SEED_SELECT = ROW_SELECT + ",primary_topic,referenced_works"
#: What a kept citer is asked for a second time: its topic and what it cites.
#: Apart from ROW_SELECT because a reference list is 4.6 kB a row (measured),
#: and the 200 citers ranked per seed need none of them.
REFS_SELECT = "id,primary_topic,referenced_works"

#: Third-party text from OpenAlex, bounded where it is read (#131), as
#: `arxiv_search` bounds a title.
MAX_TITLE_CHARS = 300
MAX_VENUE_CHARS = 200
MAX_TOPIC_CHARS = 120

#: Which number a row's `standing` is (LG8).
BASIS_OPENALEX = "openalex_percentile"
BASIS_POOL = "pool_rank"

#: The fewest works around a paper before it can stand as a group of its own
#: (LG11). With its citers taken away, 5 of 144 papers came loose from their
#: own topic, 4 of them with 18 to 43 works around them: too little to say
#: anything, which is not the same as standing apart.
MIN_SURROUNDINGS = 50
#: The most works listed as lying between groups.
MAX_BETWEEN = 5
#: The fewest papers on each side of a work said to hold a group together
#: (LG15). Over 506 sets of 3 to 6 papers on one subject, taking one work
#: away cut a single paper loose in up to 36 and left two sides of two or
#: more in none.
MIN_SIDE = 2
#: The most such works the report names for one group; the record has all.
MAX_BRIDGES = 3

#: The works that stand for a line of work, in the record and the report.
MAX_EXAMPLES = 3
#: The topics kept for one, the most frequent first.
MAX_TOPICS = 3

#: Whether the papers were compared (`literatures`' and `nearby`'s status).
COMPARED = "compared"
ONE_PAPER = "one_paper"
NOT_COMPARED = "not_compared"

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
# ---- One literature or several (LG11) ---------------------------------------
# ---------------------------------------------------------------------------

def surroundings(seed: dict, citer_refs: dict, without: str | None = None) -> set:
    """The works around one seed: itself, its references, its kept citers
    and everything those citers cite. `without` leaves one work out, and
    what only it brings."""
    around = {seed["id"]} | set(seed.get("references") or ())
    for citer in seed.get("citers") or ():
        if citer != without:
            around.add(citer)
            around |= citer_refs.get(citer) or set()
    around.discard(without)
    return around


def _overlap(a: set, b: set, min_share: float, min_works: int) -> tuple:
    """(works shared, their share of the smaller set, whether that links)."""
    shared = len(a & b)
    share = shared / max(1, min(len(a), len(b)))
    return shared, share, shared >= min_works and share >= min_share


def _connected(ids, linked: dict) -> list:
    """What the links connect: lists of ids, each in the order of `ids`."""
    parts, seen = [], set()
    for start in ids:
        if start in seen:
            continue
        reached, waiting = {start}, [start]
        while waiting:
            for other in linked[waiting.pop()] - reached:
                reached.add(other)
                waiting.append(other)
        seen |= reached
        parts.append([key for key in ids if key in reached])
    return parts


def literatures(around: dict, min_share: float, min_works: int,
                unanswered=()) -> dict:
    """{"groups", "not_placed", "between", "pairs", "surroundings"} for
    {seed id: the works around it}, in the order the seeds came.

    Two seeds are linked when the works around them share at least
    `min_works`, and at least `min_share` of the smaller of the two; a group
    is what links connect, the largest first. A seed linked to nothing is a
    group of its own only when there is enough around it to say so: under
    MIN_SURROUNDINGS works, or with its citers never answered for
    (`unanswered`), it is `not_placed`.

    `between` is the works around papers of more than one group, those near
    the most groups first, then the most papers, then by id.
    """
    ids = list(around)
    pairs, linked = [], {key: set() for key in ids}
    for at, a in enumerate(ids):
        for b in ids[at + 1:]:
            shared, share, link_ = _overlap(around[a], around[b],
                                            min_share, min_works)
            if link_:
                linked[a].add(b)
                linked[b].add(a)
            pairs.append({"a": a, "b": b, "shared": shared,
                          "share": round(share, 4), "linked": link_})

    groups, not_placed = [], []
    for part in _connected(ids, linked):
        if len(part) == 1 and (part[0] in set(unanswered)
                               or len(around[part[0]]) < MIN_SURROUNDINGS):
            not_placed.append(part[0])
        else:
            groups.append(part)
    groups.sort(key=lambda group: (-len(group), ids.index(group[0])))

    near: dict = {}
    for number, group in enumerate(groups, 1):
        for key in group:
            for work in around[key]:
                spot = near.setdefault(work, [set(), 0])
                spot[0].add(number)
                spot[1] += 1
    between = [{"id": work, "groups": sorted(numbers), "papers": papers}
               for work, (numbers, papers) in near.items() if len(numbers) > 1]
    between.sort(key=lambda e: (-len(e["groups"]), -e["papers"], e["id"]))
    return {"groups": groups, "not_placed": not_placed,
            "between": between[:MAX_BETWEEN], "pairs": pairs,
            "surroundings": {key: len(works) for key, works in around.items()}}


def bridges(seeds, citer_refs: dict, groups, min_share: float,
            min_works: int) -> list:
    """The works a group hangs on (LG15): [{"id", "group", "sides",
    "alone"}], by group, the ones with the most papers on both sides first.

    A kept citer or one of the run's papers holds its group together when,
    without it and what only it brings, the group's other papers make two or
    more groups of at least MIN_SIDE. Those are `sides`, the largest first;
    `alone` is any paper then linked to nothing.
    """
    by_id = {seed["id"]: seed for seed in seeds}
    held = []
    for number, group in enumerate(groups, 1):
        if len(group) < 2 * MIN_SIDE:
            continue
        around = {key: surroundings(by_id[key], citer_refs) for key in group}
        whole = {(a, b): _overlap(around[a], around[b], min_share, min_works)[2]
                 for at, a in enumerate(group) for b in group[at + 1:]}
        tried = dict.fromkeys([*(citer for key in group
                                 for citer in by_id[key].get("citers") or ()),
                               *group])
        for work in tried:
            rest = [key for key in group if key != work]
            # Only the papers it is around can change; the others' links hold.
            less = {key: surroundings(by_id[key], citer_refs, without=work)
                    for key in rest if work in around[key]}
            linked: dict = {key: set() for key in rest}
            for at, a in enumerate(rest):
                for b in rest[at + 1:]:
                    if (_overlap(less.get(a, around[a]), less.get(b, around[b]),
                                 min_share, min_works)[2]
                            if a in less or b in less else whole[a, b]):
                        linked[a].add(b)
                        linked[b].add(a)
            parts = _connected(rest, linked)
            sides = sorted((p for p in parts if len(p) >= MIN_SIDE),
                           key=len, reverse=True)
            if len(sides) > 1:
                held.append({"id": work, "group": number, "sides": sides,
                             "alone": [p[0] for p in parts if len(p) < MIN_SIDE]})
    held.sort(key=lambda b: (b["group"], -len(b["sides"][1]), b["id"]))
    return held


def _compare(seeds, citer_refs: dict, min_share: float, min_works: int,
             stopped: str | None) -> dict:
    """The record's `literatures`. A lookup that ended early compares
    nothing: with only their references to go by, 13 of 24 topics came
    apart, so missing answers would read as separate literatures."""
    blank = {"status": NOT_COMPARED, "reason": stopped, "groups": [],
             "not_placed": [], "between": [], "bridges": [], "pairs": [],
             "surroundings": {}}
    if stopped:
        return blank
    if len(seeds) < 2:
        return {**blank, "status": ONE_PAPER}
    unanswered = {seed["id"] for seed in seeds if seed["citers_total"] is None
                  or (seed["citers"] and not any(c in citer_refs
                                                 for c in seed["citers"]))}
    found = literatures(
        {seed["id"]: surroundings(seed, citer_refs) for seed in seeds},
        min_share, min_works, unanswered)
    return {"status": COMPARED, "reason": None, **found,
            "bridges": bridges(seeds, citer_refs, found["groups"], min_share,
                               min_works)}


# ---------------------------------------------------------------------------
# ---- The lines of work around them (LG16) -----------------------------------
# ---------------------------------------------------------------------------

def _references(work: dict) -> list:
    """The short ids a work's record says it cites, each once."""
    refs = work.get("referenced_works")
    if not isinstance(refs, list):
        return []
    return list(dict.fromkeys(r for r in map(openalex_id, refs) if r))


def _topic(work: dict, third=None) -> str | None:
    """The name of the topic OpenAlex gives a work."""
    held = work.get("primary_topic")
    name, _ = _plain(held.get("display_name") if isinstance(held, dict) else None,
                     MAX_TOPIC_CHARS, third)
    return name or None


def nearby(refs: dict, topics: dict, papers=(), cited=None,
           stopped: str | None = None) -> dict:
    """The record's `nearby`: the works of `refs` ({id: the ids it cites})
    in the groups that hold still, the largest first.

    `topics` is {id: topic name or None}, `papers` the ids of the run's own
    papers, and `cited` {id: citation count}, which orders two works a group
    cites equally often. A lookup that ended early groups nothing: the works
    it never answered for would be missing from every group.
    """
    record = {"status": NOT_COMPARED if stopped else COMPARED,
              "reason": stopped, "works": len(refs), "groups": [],
              "ungrouped": len(refs)}
    if stopped:
        return record
    papers, cited = set(papers), cited or {}
    for members in citation_groups.groups(refs):
        within = set(members)
        inner = Counter(work for member in members
                        for work in set(refs[member]) & within)
        named = Counter(topics[member] for member in members if topics.get(member))
        record["groups"].append({
            "works": members,
            "papers": [member for member in members if member in papers],
            "topics": [{"name": name, "works": count} for name, count in
                       sorted(named.items(), key=lambda e: (-e[1], e[0]))
                       [:MAX_TOPICS]],
            "examples": [{"id": work, "cited_by": count} for work, count in
                         sorted(inner.items(), key=lambda e: (
                             -e[1], -(cited.get(e[0]) or 0), e[0]))
                         [:MAX_EXAMPLES]],
        })
        record["ungrouped"] -= len(members)
    return record


# ---------------------------------------------------------------------------
# ---- The stage --------------------------------------------------------------
# ---------------------------------------------------------------------------

def build(scholar, candidates, *, max_seeds: int, citers_per_seed: int,
          field_limit: int, field_min_citers: int,
          group_min_share: float, group_min_works: int, nearby_groups: int,
          year: int | None = None) -> dict:
    """The run's lineage record, asked of OpenAlex through `scholar`.

    Stops where OpenAlex stops (a spent budget, a refused key, an outage):
    what was had is kept, `status` is STOPPED and `stopped` says why.
    `nearby_groups` at 0 groups nothing and asks for nothing more (LG18);
    any other number is how many the report lists, not how many are kept.
    """
    year = year or date.today().year
    start = scholar.calls
    third = ThirdPartyText("lineage")
    candidates = list(candidates or ())
    record = {
        "version": VERSION, "status": COMPLETE, "stopped": None,
        "caps": {"max_seeds": max_seeds, "citers_per_seed": citers_per_seed,
                 "field_works": field_limit,
                 "field_min_citers": field_min_citers,
                 "group_min_share": group_min_share,
                 "group_min_works": group_min_works,
                 "group_min_surroundings": MIN_SURROUNDINGS,
                 "group_min_side": MIN_SIDE,
                 "nearby_groups": nearby_groups,
                 "nearby_runs": citation_groups.RUNS,
                 "nearby_left_out": round(citation_groups.LEFT_OUT / 256, 4),
                 "nearby_together": citation_groups.TOGETHER,
                 "nearby_min_works": citation_groups.MIN_GROUP},
        "candidates": len(candidates), "seeds": [], "works": {},
        "field": [], "citers_read": 0, "requests": 0,
        "literatures": None, "nearby": None,
    }
    works = record["works"]
    # The works to group: what each cites and its topic (LG16, LG17).
    around: dict = {}
    topics: dict = {}

    def note(key, work):
        around[key] = _references(work)
        topics[key] = _topic(work, third)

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
        note(key, work)
        refs = around[key]
        works[key] = row(work, third=third)
        record["seeds"].append({
            "id": key, "url": candidate.get("url"), "doi": candidate.get("doi"),
            "from": candidate.get("from"),
            "references": refs, "references_count": len(refs),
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
    found_refs = scholar.works(every_ref, SEED_SELECT if nearby_groups
                               else ROW_SELECT) if every_ref else {}
    for key, work in found_refs.items():
        if key not in around:
            note(key, work)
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
        citer_refs[key] = set(_references(work))
        if key not in around:
            note(key, work)
    record["citers_read"] = len(citer_refs)
    # Read here, before the naming request below can end the lookups: by
    # now everything the comparison rests on was either had or refused.
    ended = None if scholar.usable else scholar.failed_reason or "the lookup is off"
    record["literatures"] = _compare(
        record["seeds"], citer_refs, group_min_share, group_min_works, ended)
    if nearby_groups:
        record["nearby"] = nearby(
            around, topics, ids,
            {key: works[key].get("cited_by_count") for key in around if key in works},
            ended)
    exclude = set(seed_ids) | set(every_ref)
    picks = field_works(citer_refs, exclude, field_min_citers, field_limit)
    between = [entry["id"] for entry in record["literatures"]["between"]]
    asked = [work for work, _ in picks] + [w for w in between if w not in works]
    named = scholar.works(asked, ROW_SELECT) if asked else {}
    # The field list is ranked among itself (LG8), so a work named only
    # because it lies between groups moves no one's standing.
    scores = standings([named[w] for w, _ in picks if w in named], year)
    for work_id, citers in picks:
        if work_id in named:
            kept = row(named[work_id], *scores.get(work_id, (None, None)), third)
            works.setdefault(work_id, kept)
        record["field"].append({"id": work_id, "citers": citers})
    for work_id in between:
        if work_id in named:
            works.setdefault(work_id, row(named[work_id], third=third))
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
    held = record.get("literatures") or {}
    if held.get("status") == COMPARED and _placed(held) > 1:
        groups = len(held["groups"])
        one = " The seeds are one connected literature" + (
            ", held together by one work." if held.get("bridges") else ".")
        line += (one if groups == 1 else
                 f" The seeds fall into {groups} groups whose citations "
                 f"hardly overlap.")
    lines = record.get("nearby") or {}
    if lines.get("groups"):
        unread = sum(not group["papers"] for group in lines["groups"])
        line += (f" {_s(len(lines['groups']), 'line')} of work around them, "
                 f"{unread or 'none'} without any of the run's papers.")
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


def _placed(held: dict) -> int:
    return sum(len(group) for group in held.get("groups") or ())


def _bridge_lines(record, number: int) -> list:
    """The work group `number` hangs on and how its papers fall without it,
    or [] when it hangs on none."""
    held = [b for b in record["literatures"].get("bridges") or ()
            if b["group"] == number]
    if not held:
        return []
    works, seeds = record.get("works") or {}, record.get("seeds") or []
    papers = set(record["literatures"]["groups"][number - 1])

    def named(key):
        return f"- {cite(works.get(key) or {'id': key})}"

    def role(key):
        if any(seed["id"] == key for seed in seeds):
            return "It is one of this run's own papers."
        citing = sum(key in (seed.get("citers") or ()) for seed in seeds
                     if seed["id"] in papers)
        return f"It cites at least {citing} of them."

    first = held[0]
    lines = ["", f"{named(first['id'])} {role(first['id'])}", "",
             f"Without it they fall into {len(first['sides'])} sides whose "
             f"citations hardly overlap:"]
    for at, side in enumerate(first["sides"], 1):
        lines += ["", f"Side {at} ({_s(len(side), 'paper')}):", ""]
        lines += [named(key) for key in side]
    if first["alone"]:
        lines += ["", "Linked to no other paper then:", ""]
        lines += [named(key) for key in first["alone"]]
    lines += ["", "The sides may be literatures that rarely meet, which makes "
                  "that work worth reading closely."]
    others = held[1:]
    if others:
        lines += ["", "They also fall apart without any one of these:", ""]
        lines += [f"{named(b['id'])} {role(b['id'])}"
                  for b in others[:MAX_BRIDGES - 1]]
        if len(others) > MAX_BRIDGES - 1:
            lines.append(f"- And {len(others) - MAX_BRIDGES + 1} more, in "
                         f"`{FILENAME}`.")
    return lines


def literature_section(record) -> str:
    """Whether the run's papers are one literature (LG13: said whichever it
    is), or "" for a run with no seed and for a record an older build kept."""
    held = (record or {}).get("literatures")
    seeds = (record or {}).get("seeds") or []
    if not held or not seeds:
        return ""
    works = record.get("works") or {}

    def named(key):
        return cite(works.get(key) or {"id": key})

    lines = [LITERATURE_HEADING, ""]
    if held.get("status") == NOT_COMPARED:
        lines.append(f"Not compared: OpenAlex stopped answering part way: "
                     f"{_md(str(held.get('reason')))}")
        return "\n".join(lines) + "\n"
    if held.get("status") == ONE_PAPER:
        lines.append("OpenAlex has a record of only one paper this run read "
                     "or cited, so there is nothing to compare it with.")
        return "\n".join(lines) + "\n"

    total = max(record.get("candidates") or 0, len(seeds))
    which = (f"The {len(seeds)} papers" if total == len(seeds)
             else f"{len(seeds)} of the {total} papers")
    intro = (f"{which} this run read or cited were compared by the works "
             f"around each one on OpenAlex: what it cites, its best citing "
             f"works, and what those cite.")
    groups = held.get("groups") or []
    if _placed(held) < 2:
        lines.append(f"{intro} OpenAlex holds too little around them to say "
                     f"whether they belong together.")
    elif len(groups) == 1 and held.get("bridges"):
        lines.append(f"{intro} They are **one connected literature, held "
                     f"together by one work**:")
        lines += _bridge_lines(record, 1)
    elif len(groups) == 1:
        lines.append(
            f"{intro} They are **one connected literature**: the works around "
            f"each paper overlap those around another. A parallel line of "
            f"work that this literature does not cite would not show here, "
            f"so it is worth asking whether another field has studied the "
            f"same question.")
    else:
        lines.append(
            f"{intro} They fall into **{len(groups)} groups whose citations "
            f"hardly overlap**: separate literatures on the question, or a "
            f"paper that is not about it.")
        for number, group in enumerate(groups, 1):
            lines += ["", f"Group {number} ({_s(len(group), 'paper')}):", ""]
            lines += [f"- {named(key)}" for key in group]
            bridge = _bridge_lines(record, number)
            if bridge:
                lines += ["", f"One work holds group {number} together:", *bridge]
        if held.get("between"):
            lines += ["", "Works near papers in more than one group, where "
                          "they may meet:", ""]
            for entry in held["between"]:
                numbers = [str(n) for n in entry["groups"]]
                lines.append(f"- {named(entry['id'])} Near groups "
                             f"{', '.join(numbers[:-1])} and {numbers[-1]}.")
    if held.get("not_placed") and _placed(held) >= 2:
        lines += ["", "Not placed, because OpenAlex holds too few works "
                      "around it to compare:", ""]
        lines += [f"- {named(key)}" for key in held["not_placed"]]
    lines += ["", f"This is a rule of thumb about citations, not evidence for "
                  f"any claim above. Every pair's overlap is in `{FILENAME}`."]
    return "\n".join(lines) + "\n"


def _listed(numbers: list) -> str:
    words = [str(n) for n in numbers]
    return words[0] if len(words) == 1 else \
        f"{', '.join(words[:-1])} and {words[-1]}"


def _called(group: dict) -> str:
    """What a line of work is called (LG17): the topic at least half of its
    works carry, or else the two most of them do."""
    topics = group.get("topics") or []
    if not topics:
        return "no topic on OpenAlex"
    names = [f"*{_md(topic['name'])}*" for topic in topics]
    if len(names) == 1 or 2 * topics[0]["works"] >= len(group["works"]):
        return f"mostly {names[0]}"
    return f"{names[0]} and {names[1]}, among others"


def nearby_section(record) -> str:
    """The lines of work around the run's papers (LG18: every one, up to
    the cap), or "" when they were not looked for or there was no seed."""
    held = (record or {}).get("nearby")
    if not held or not (record or {}).get("seeds"):
        return ""
    lines = [NEARBY_HEADING, ""]
    if held.get("status") == NOT_COMPARED:
        lines.append(f"Not looked for: OpenAlex stopped answering part way: "
                     f"{_md(str(held.get('reason')))}")
        return "\n".join(lines) + "\n"
    works, groups = record.get("works") or {}, held.get("groups") or []
    caps = record.get("caps") or {}
    total = held.get("works") or 0
    intro = (f"The {_s(total, 'work')} around this run's papers -- the papers, "
             f"what they cite and their best citing works -- were grouped by "
             f"the references they share.")
    if not groups:
        lines.append(f"{intro} No {caps.get('nearby_min_works')} or more of them "
                     f"stayed together, so no line of work is named. That does "
                     f"not mean they share nothing: one close set with little "
                     f"around it can be missed.")
        return "\n".join(lines) + "\n"
    unread = [n for n, group in enumerate(groups, 1) if not group["papers"]]
    if len(groups) == 1:
        said = ("None of this run's papers are in it." if unread
                else "This run read or cited a paper in it.")
    elif not unread:
        said = "This run read or cited a paper in every one."
    elif len(unread) == len(groups):
        said = "**None of this run's papers are in any of them.**"
    else:
        said = (f"**None of this run's papers are in "
                f"{'line' if len(unread) == 1 else 'lines'} {_listed(unread)}.**")
    left = held.get("ungrouped") or 0
    lines.append(
        f"{intro} They hold **{_s(len(groups), 'line')} of work**: groups that "
        f"stayed together in at least "
        f"{round(100 * caps.get('nearby_together', 0))}% of "
        f"{caps.get('nearby_runs')} tries, each leaving out a fifth of the "
        f"works. {said} The other {_s(left, 'work')} "
        f"belong{'s' if left == 1 else ''} to no line.")
    shown = groups[:max(0, caps.get("nearby_groups") or 0)]
    for number, group in enumerate(shown, 1):
        mine = len(group["papers"])
        lines += ["", f"Line {number}: {_called(group)} "
                      f"({_s(len(group['works']), 'work')}, "
                      f"{mine or 'none'} of them this run's):", ""]
        for example in group["examples"]:
            work = works.get(example["id"]) or {"id": example["id"]}
            own = (" One of this run's papers."
                   if example["id"] in group["papers"] else "")
            lines.append(f"- {cite(work)} Cited by {example['cited_by']} of "
                         f"the line's works.{own}")
    if len(groups) > len(shown):
        more = len(groups) - len(shown)
        lines += ["", f"{more} more, smaller, {'is' if more == 1 else 'are'} "
                      f"in `{FILENAME}`."]
    lines += ["", f"A line is called by the topic OpenAlex gives its works, and "
                  f"the works under it are the ones its own works cite most. "
                  f"This is a map of what to read, not evidence for any claim "
                  f"above: work that none of these cite does not show here, "
                  f"and a run that read other papers would see other lines. "
                  f"Every work in each line is in `{FILENAME}`."]
    return "\n".join(lines) + "\n"


def section(record) -> str:
    """What the report says of the lineage: the sections that have
    something to say, or ""."""
    parts = [text.rstrip() for text in (literature_section(record),
                                        nearby_section(record),
                                        field_section(record)) if text]
    return "\n\n".join(parts) + "\n" if parts else ""


def field_section(record) -> str:
    """The works the field cites beyond the run's papers, or "" when there
    are none to list."""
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


def _brief(work: dict) -> dict:
    """A work as `summary` names it. No link: the DOI is what the citations
    tool takes, and a title is what a search takes."""
    told = {"title": work.get("title") or f"OpenAlex work {work.get('id')}"}
    for key in ("year", "venue", "doi"):
        if work.get(key):
            told[key] = work[key]
    if work.get("retracted"):
        told["retracted"] = True
    return told


def summary(record) -> dict:
    """The lineage as Pass 3c can be given it (ROADMAP_v3 §112, LG4 and LG21;
    `completeness_input` is what it reads), or {} when there is none to hand
    over: the lookup was off, or OpenAlex knew no paper the run read or cited.

    Data for a model rather than the report's prose, and the same facts: the
    run's papers, whether they are one literature, the lines of work around
    them and the works their field cites. Bounded by the caps the record was
    built under, so it lists as many lines as the report does, and like the
    report it says how many papers and lines it leaves out: a pass asked
    what is missing must not take a cut list for a whole one."""
    seeds = (record or {}).get("seeds") or []
    if not seeds:
        return {}
    works = record.get("works") or {}

    def brief(key):
        return _brief(works.get(key) or {"id": key})

    held = record.get("literatures") or {}
    groups = held.get("groups") or []
    if held.get("status") == ONE_PAPER:
        one = "only one paper, so there is nothing to compare"
    elif held.get("status") != COMPARED or _placed(held) < 2:
        one = "not known: too little of what is around them could be read"
    elif len(groups) > 1:
        one = f"{len(groups)} groups whose citations hardly overlap"
    elif held.get("bridges"):
        one = "one connected literature, held together by one work"
    else:
        one = "one connected literature"
    told = {"papers": [brief(seed["id"]) for seed in seeds],
            "are_they_one_literature": one}
    unlisted = (record.get("candidates") or 0) - len(seeds)
    if unlisted > 0:
        told["papers_read_or_cited_and_not_listed"] = unlisted
    if len(groups) > 1:
        told["groups"] = [[brief(key)["title"] for key in group]
                          for group in groups]
    if held.get("not_placed") and _placed(held) >= 2:
        told["papers_with_too_little_around_them_to_compare"] = [
            brief(key)["title"] for key in held["not_placed"]]
    nearby_held = record.get("nearby") or {}
    if nearby_held.get("status") == COMPARED:
        lines = nearby_held.get("groups") or []
        shown = lines[:max(0, (record.get("caps") or {}).get("nearby_groups") or 0)]
        told["lines_of_work"] = [{
            "topics": [topic["name"] for topic in group.get("topics") or ()],
            "works": len(group["works"]),
            "works_that_are_this_runs_papers": len(group["papers"]),
            "most_cited_within_it": [brief(example["id"])
                                     for example in group["examples"]],
        } for group in shown]
        if len(lines) > len(shown):
            told["smaller_lines_of_work_not_listed"] = len(lines) - len(shown)
    told["cited_by_their_field_and_not_by_them"] = [
        {**brief(entry.get("id")), "citing_works": entry.get("citers")}
        for entry in record.get("field") or ()]
    if record.get("status") == STOPPED:
        told["partial"] = "OpenAlex stopped answering part way"
    return told


def completeness_input(record) -> tuple[str, str]:
    """(the block Pass 3c's input ends with, what the trace says was given),
    or ("", why there is none).

    ONE place, for `completeness_lineage` (LG21) and a study's `with-lineage`
    arm (§115, ME10), so the arm measures exactly what the setting sends."""
    held = summary(record)
    if not held:
        return "", "was given no citation lineage, because this run has none"
    return ("Citation lineage of the papers this run read or cited, from "
            f"OpenAlex:\n{json.dumps(held, ensure_ascii=False)}",
            f"was given the citation lineage: {len(held['papers'])} paper(s), "
            f"{len(held.get('lines_of_work') or ())} line(s) of work and "
            f"{len(held['cited_by_their_field_and_not_by_them'])} work(s) the "
            "field cites beyond them")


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
