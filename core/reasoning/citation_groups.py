"""
core/reasoning/citation_groups.py

ROADMAP_v3 §112 (LG16, LG20, batch 357). Works sorted into groups that cite
the same literature, keeping only what holds still.

WHY NOT AN ORDINARY CLUSTERING. Batch 355 measured several over the works
around a run's papers, and none agreed with itself: each has to put every
work somewhere, and the works between two groups went one way in one run
and the other way in the next (0.61-0.72 adjusted Rand on 80% of the works,
1.0 being the same groups). So this puts most works nowhere. It groups the
works RUNS times, a fifth of them left out each time, and keeps two works
together only when TOGETHER of the runs that held both did.

WHAT MAKES IT HOLD, measured on 24 topics (§112 has the tables):

- a work belongs only while it is tied to at least half of its group.
  Following the ties alone let one work join two groups: 0.83 agreement
  instead of 0.98.
- two works are alike only when they share clearly more references than how
  much each cites, and how often those are cited, would give by luck.
  Without it, shuffled references made a third as many groups as real ones.
- a group has MIN_GROUP works. Under it, shuffled references still made some.

IT ERRS TOWARDS NAMING NOTHING. A close set with little else around it can
be cut in a different place each time, and is then in no group: 15 of 144
neighbourhoods of one paper had such a set and no group. So "no group" is
never "nothing in common".

NOTHING IS DRAWN AT RANDOM. A work's own hash says which runs leave it out
and where it stands in each run's order, so one answer from OpenAlex always
gives the same groups, whatever order it came in and whatever process asks.

THE NUMBERS ARE CONSTANTS, not settings (LG20): they were measured together,
and no other values were. `lineage.json` records them.

Pure code: it knows nothing of OpenAlex, of a run or of a report.
"""

from __future__ import annotations

import hashlib
import itertools
import math
from collections import Counter

#: How many times the works are grouped. At most 32: a work's SHA-256 holds
#: one byte for each.
RUNS = 30
#: A work is left out of run `i` when byte `i` of its hash is under this:
#: 51 of 256, a fifth.
LEFT_OUT = 51
#: The part of the runs holding both that must put two works together.
TOGETHER = 0.9
#: The fewest references a work must list to be compared by them.
MIN_REFERENCES = 5
#: How many of the works most like it each work is tied to in a run.
NEAREST = 10
#: The fewest works in a group.
MIN_GROUP = 8
#: A reference cited by more of the works than this says nothing about which
#: two are alike, and counting its pairs is what would take the time.
COMMON = 200


def _alike(refs: dict) -> dict:
    """{work: [(likeness, work)]}, the most alike first: the references two
    works share over the geometric mean of how many each lists (cosine)."""
    held = {work: set(cited) for work, cited in sorted(refs.items())}
    held = {work: cited for work, cited in held.items()
            if len(cited) >= MIN_REFERENCES}
    citing: dict = {}
    for work, cited in held.items():
        for reference in cited:
            citing.setdefault(reference, []).append(work)
    listed = sum(len(cited) for cited in held.values())
    # How often this work's references are cited here, added up: what makes
    # sharing some of them unremarkable.
    drawn = {work: sum(len(citing[r]) for r in cited)
             for work, cited in held.items()}
    shared = Counter(pair for works in citing.values() if len(works) <= COMMON
                     for pair in itertools.combinations(works, 2))
    near: dict = {work: [] for work in held}
    for (a, b), count in shared.items():
        luck = max(drawn[a] * len(held[b]), drawn[b] * len(held[a])) / listed
        # Never under three: two that share anything have some luck.
        if count < 2 * luck + 2:
            continue
        likeness = count / math.sqrt(len(held[a]) * len(held[b]))
        near[a].append((likeness, b))
        near[b].append((likeness, a))
    return {work: sorted(others, key=lambda e: (-e[0], e[1]))
            for work, others in near.items() if others}


def _communities(ties: dict, order: list) -> dict:
    """{work: community} for {work: {work: likeness}}, by Louvain's method:
    each work moves to the neighbouring community it is tied to most beyond
    what their sizes explain, until none moves; then each community becomes
    one node and it starts again. `order` is the order works are tried in,
    which is all that could make two calls differ."""
    where = {work: work for work in ties}
    inside = dict.fromkeys(ties, 0.0)
    whole = sum(sum(others.values()) for others in ties.values()) or 1.0
    while True:
        weight = {n: sum(others.values()) + inside[n] for n, others in ties.items()}
        home = {n: n for n in ties}
        size = dict(weight)
        settled = True
        moved = True
        while moved:
            moved = False
            for n in order:
                mine: dict = {}
                for other, tie in ties[n].items():
                    mine[home[other]] = mine.get(home[other], 0.0) + tie
                at = best = home[n]
                size[at] -= weight[n]
                gain = mine.get(at, 0.0) - size[at] * weight[n] / whole
                for community, tie in mine.items():
                    found = tie - size[community] * weight[n] / whole
                    if found > gain + 1e-12:
                        best, gain = community, found
                size[best] += weight[n]
                if best != at:
                    home[n] = best
                    moved, settled = True, False
        if settled:
            return where
        where = {work: home[n] for work, n in where.items()}
        merged: dict = {}
        within: dict = {}
        for n, others in ties.items():
            into = home[n]
            within[into] = within.get(into, 0.0) + inside[n]
            row = merged.setdefault(into, {})
            for other, tie in others.items():
                if home[other] == into:
                    within[into] += tie
                else:
                    row[home[other]] = row.get(home[other], 0.0) + tie
        ties, inside = merged, within
        order = [n for n in order if n in merged]


def _close(tied: dict) -> list:
    """The groups in {work: the works it stays with}: what the ties reach,
    less every work tied to under half of the rest, the loosest quarter of
    those going first because a group changes as they leave."""
    groups, seen = [], set()
    for start in sorted(tied):
        if start in seen:
            continue
        group, waiting = {start}, [start]
        while waiting:
            for other in tied[waiting.pop()] - group:
                group.add(other)
                waiting.append(other)
        seen |= group
        while True:
            ties = {work: len(tied[work] & group) for work in group}
            loose = sorted((work for work in group
                            if ties[work] < (len(group) - 1) / 2),
                           key=lambda work: (ties[work], work))
            if not loose:
                break
            group -= set(loose[:max(1, len(loose) // 4)])
        if len(group) >= MIN_GROUP:
            groups.append(sorted(group))
    return sorted(groups, key=lambda group: (-len(group), group[0]))


def groups(refs: dict) -> list[list[str]]:
    """The groups in {work id: the ids it cites}, the largest first and then
    by first id, each in id order. A work in none of them is in no group."""
    near = _alike(refs)
    marks = {work: hashlib.sha256(work.encode("utf-8")).digest() for work in near}
    # Bit `i` is set when run `i` holds the work, so what two works share is
    # one step to count: there can be hundreds of thousands of pairs.
    held = {work: sum(1 << run for run in range(RUNS) if mark[run] >= LEFT_OUT)
            for work, mark in marks.items()}
    together: Counter = Counter()
    for run in range(RUNS):
        ties: dict = {work: {} for work in near if held[work] >> run & 1}
        for work in ties:
            present = (entry for entry in near[work] if entry[1] in ties)
            for likeness, other in itertools.islice(present, NEAREST):
                ties[work][other] = ties[other][work] = likeness
        # The works in an order of the run's own: their hashes, read from
        # this run's byte on.
        order = sorted((work for work in ties if ties[work]),
                       key=lambda work: (marks[work][run:] + marks[work][:run], work))
        found: dict = {}
        for work, community in _communities({w: ties[w] for w in order},
                                            order).items():
            found.setdefault(community, []).append(work)
        for members in found.values():
            together.update(itertools.combinations(sorted(members), 2))
    tied: dict = {}
    for (a, b), count in together.items():
        if count >= TOGETHER * (held[a] & held[b]).bit_count():
            tied.setdefault(a, set()).add(b)
            tied.setdefault(b, set()).add(a)
    return _close(tied)
