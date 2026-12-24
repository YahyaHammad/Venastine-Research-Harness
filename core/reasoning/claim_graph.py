"""
core/reasoning/claim_graph.py

ROADMAP_v3 §111 (DG1, DG2, DG4-DG7, DG11-DG13). The premises Pass 2 records on each
claim (`depends_on`: the claims it uses as premises), and what follows from
them: each claim's premise floor, the lowest tier anywhere beneath it, and
whether the claim itself is tiered above that floor.

Pure code, zero model calls, like Pass 5 and Pass 6c.

A FLOOR IS DISPLAY ONLY (DG2). It changes no score, tier, route or prompt.

ONE THING ROUTES (DG11), and only while `recheck_conclusions` is on or in a
study's `with-rechecked-conclusions` arm: `to_recheck` picks the conclusions
that go through the 6a/6b loop once more because a claim they name as a
premise came out of it LOW or UNVERIFIED. It reads DIRECT premises and
CONCLUSIONS only, and not the floor, because of what the links were measured
to be: on a conclusion about four in five name something it draws on, and a
chain multiplies the fifth that do not; on a factual claim half were no
premise at all, and two readings of one draft rarely agreed on them. That is
good enough to have a claim looked at again and not to lower its tier, so
nothing is subtracted here either (§90: route, never deduct).

DERIVED WHEN SHOWN (DG6). No floor is stored on a claim. 6b's rounds, gate
D2 and the §20 review all change tiers after Pass 5, so a floor stored there
would have to be recomputed after each, and a stored run read back later
would carry whichever one was last written. `derive` is called by each view
as it is drawn, on the tiers the run ended with.

THE WHOLE CHAIN (DG7). A rests on B (HIGH), which rests on C (LOW): A's
floor is LOW, at C, through B. A reader who drops C drops every claim whose
path reaches it, which is the reading the section was asked for.

A CYCLE IS REPORTED, NOT RESOLVED. Claims that rest on each other form one
strongly connected component, and no floor is taken along an edge inside
it: a cycle has no bottom to take one from, and choosing where to cut it
would be a rule nobody decided. Edges leaving the cycle still count.

Plain dicts or Claim objects: the claims view reads the dicts a stored run
returns, and the annotated draft and the output writer read Claims. A
stored value that is not what Pass 2's boundary admits is ignored rather
than raised on, for the reason `claims_view.as_display_list` gives.
"""

from __future__ import annotations

from dataclasses import dataclass

from core.reasoning.confidence_scoring import FLAGGED_TIERS

#: The claim types a recheck can pick (DG13). They are never grounded, so what
#: they rest on is all that holds them up; a factual claim has its own sources.
CONCLUSIONS = frozenset({"synthesis", "speculative"})

#: The tiers a floor can take, worst first, as ranks. A tier outside them
#: (UNVERIFIED_COVERAGE is a coverage gap's, never a claim's, or a stored
#: value no pass wrote) is treated as no tier: it neither sets a floor nor
#: stands above one.
RANK = {"UNVERIFIED": 0, "LOW": 1, "MEDIUM": 2, "HIGH": 3}
_BY_RANK = {rank: tier for tier, rank in RANK.items()}

#: How many dropped links a trace line names before it only counts them,
#: the bound `_note_entries_outside_the_batch` keeps for the same reason.
_NAMED = 3


@dataclass(frozen=True)
class Premise:
    """One claim another claim rests on, as a view shows it."""

    id: str
    tier: str | None
    #: True when both claims carry ensemble candidates and no candidate
    #: asserted both. Such an edge is allowed (Pass 2 extracts the union of
    #: the candidates) and marked, because it joins two drafts' reasoning.
    other_candidates: bool


@dataclass(frozen=True)
class Floor:
    """The lowest tier beneath a claim, and the way down to it."""

    tier: str
    #: The ids from the claim's own premise to the weakest one, which is
    #: last. The shortest such path when two reach the same tier.
    path: tuple
    #: The proposal's `rests_on_weaker`: the claim is tiered above it.
    above: bool


@dataclass(frozen=True)
class Node:
    """What the graph says about one claim."""

    tier: str | None
    premises: tuple
    floor: Floor | None
    #: The claims of the cycle this one is in, in claim order; () when none.
    cycle: tuple
    #: The claims that list this one as a premise, in claim order.
    dependents: tuple
    #: 1 for a claim that rests on no other, else one more than the deepest
    #: claim it rests on outside its own cycle: the page's column (DG8).
    depth: int = 1


def _get(claim, name):
    if isinstance(claim, dict):
        return claim.get(name)
    return getattr(claim, name, None)


def _tier(claim) -> str | None:
    tier = _get(claim, "confidence_tier")
    return tier if isinstance(tier, str) and tier in RANK else None


def _premise_ids(claim) -> list:
    value = _get(claim, "depends_on")
    if not isinstance(value, (list, tuple)):
        return []
    return [member for member in value if isinstance(member, str)]


def _candidates(claim) -> frozenset:
    value = _get(claim, "asserted_by_candidates")
    if not isinstance(value, (list, tuple)):
        return frozenset()
    return frozenset(member for member in value
                     if isinstance(member, int)
                     and not isinstance(member, bool))


def clean_edges(claims) -> list[str]:
    """DG4: keep each claim's links to other claims of this run, and return
    what was dropped, one description per link, for the trace.

    A link naming no claim Pass 2 extracted, or the claim itself, is
    dropped and said; the claims stand. B5's rule is why the payload is not
    refused instead: a model that gets most links right must not cost a run
    another Pass 2, and the links change nothing but what a view shows. A
    repeated link is dropped without a word, since it says nothing twice.
    The TYPE was checked at the payload boundary, which refuses a
    `depends_on` that is not a list of strings, as it does `entities`.

    Run on Pass 2's claims before they are checkpointed, so the resume
    point and every later pass see only links that resolve."""
    known = {claim.id for claim in claims}
    dropped = []
    for claim in claims:
        kept = []
        for premise in _premise_ids(claim):
            if premise == claim.id:
                dropped.append(f"{claim.id!r} -> itself")
            elif premise not in known:
                dropped.append(f"{claim.id!r} -> {premise!r}, no such claim")
            elif premise not in kept:
                kept.append(premise)
        claim.depends_on = kept
    return dropped


def dropped_line(dropped: list[str]) -> str | None:
    """Pass 2's trace line for the links `clean_edges` dropped, or None."""
    if not dropped:
        return None
    named = "; ".join(dropped[:_NAMED])
    more = len(dropped) - _NAMED
    if more > 0:
        named += f"; and {more} more"
    return (f"Pass 2: {len(dropped)} premise link(s) name no other claim "
            f"of this run ({named}) -- dropped; the claims stand.")


def cycle_lines(claims) -> list[str]:
    """Pass 2's trace lines for the cycles among its links, one per cycle."""
    return [f"Pass 2: claims {', '.join(repr(i) for i in cycle)} rest on "
            f"each other in a cycle; it is reported, not resolved, and no "
            f"premise floor is taken through it."
            for cycle in cycles(claims)]


def _index(claims):
    """Claim ids in claim order, first one wins (base.resolve_by_id's
    rule), and each claim's links to other known claims, repeats removed."""
    order, by_id = [], {}
    for claim in claims or ():
        claim_id = _get(claim, "id")
        if isinstance(claim_id, str) and claim_id not in by_id:
            by_id[claim_id] = claim
            order.append(claim_id)
    edges = {}
    for claim_id in order:
        kept = []
        for premise in _premise_ids(by_id[claim_id]):
            if premise != claim_id and premise in by_id and premise not in kept:
                kept.append(premise)
        edges[claim_id] = kept
    return order, by_id, edges


def _components(order, edges) -> list[list]:
    """The strongly connected components, by Tarjan's algorithm, iterative
    so a long chain cannot reach the recursion limit. A component is
    emitted after every component it reaches, so premises come before the
    claims that rest on them."""
    index, low, on_stack = {}, {}, set()
    stack, components, counter = [], [], 0
    for root in order:
        if root in index:
            continue
        index[root] = low[root] = counter
        counter += 1
        stack.append(root)
        on_stack.add(root)
        work = [(root, 0)]
        while work:
            node, at = work[-1]
            successors = edges[node]
            if at < len(successors):
                work[-1] = (node, at + 1)
                successor = successors[at]
                if successor not in index:
                    index[successor] = low[successor] = counter
                    counter += 1
                    stack.append(successor)
                    on_stack.add(successor)
                    work.append((successor, 0))
                elif successor in on_stack:
                    low[node] = min(low[node], index[successor])
                continue
            work.pop()
            if work:
                parent = work[-1][0]
                low[parent] = min(low[parent], low[node])
            if low[node] == index[node]:
                component = []
                while True:
                    member = stack.pop()
                    on_stack.discard(member)
                    component.append(member)
                    if member == node:
                        break
                components.append(component)
    return components


def cycles(claims) -> list[tuple]:
    """Every cycle among the claims' links, as its members in claim order,
    the cycles in the order of their first member."""
    order, _, edges = _index(claims)
    position = {claim_id: at for at, claim_id in enumerate(order)}
    found = [tuple(sorted(component, key=position.__getitem__))
             for component in _components(order, edges)
             if len(component) > 1]
    return sorted(found, key=lambda cycle: position[cycle[0]])


def derive(claims) -> dict:
    """Each claim's Node, by id (DG2, DG6, DG7)."""
    order, by_id, edges = _index(claims)
    position = {claim_id: at for at, claim_id in enumerate(order)}
    components = _components(order, edges)
    member = {}
    cycle_of = {}
    for number, component in enumerate(components):
        ordered = tuple(sorted(component, key=position.__getitem__))
        for claim_id in component:
            member[claim_id] = number
            cycle_of[claim_id] = ordered if len(component) > 1 else ()

    floors = {}
    depths = {}
    for component in components:
        for claim_id in component:
            depths[claim_id] = 1 + max(
                (depths[p] for p in edges[claim_id]
                 if member[p] != member[claim_id]), default=0)
            best = None
            for premise in edges[claim_id]:
                if member[premise] == member[claim_id]:
                    continue
                options = []
                tier = _tier(by_id[premise])
                if tier is not None:
                    options.append((RANK[tier], (premise,)))
                beneath = floors.get(premise)
                if beneath is not None:
                    options.append((RANK[beneath.tier],
                                    (premise, *beneath.path)))
                for rank, path in options:
                    if best is None or (rank, len(path)) < (best[0],
                                                            len(best[1])):
                        best = (rank, path)
            if best is not None:
                own = _tier(by_id[claim_id])
                floors[claim_id] = Floor(
                    tier=_BY_RANK[best[0]], path=best[1],
                    above=own is not None and RANK[own] > best[0])

    dependents = {claim_id: [] for claim_id in order}
    for claim_id in order:
        for premise in edges[claim_id]:
            dependents[premise].append(claim_id)

    nodes = {}
    for claim_id in order:
        claim = by_id[claim_id]
        mine = _candidates(claim)
        premises = []
        for premise in edges[claim_id]:
            theirs = _candidates(by_id[premise])
            premises.append(Premise(
                id=premise, tier=_tier(by_id[premise]),
                other_candidates=bool(mine and theirs and not mine & theirs)))
        nodes[claim_id] = Node(
            tier=_tier(claim), premises=tuple(premises),
            floor=floors.get(claim_id), cycle=cycle_of[claim_id],
            dependents=tuple(dependents[claim_id]), depth=depths[claim_id])
    return nodes


def to_recheck(claims) -> dict:
    """DG11-DG13: {conclusion id: the ids of its weak premises}, in claim
    order: every synthesis or speculative claim the loop left above LOW that
    names, itself, a claim the loop left LOW or UNVERIFIED.

    A conclusion that is LOW itself is not picked: the loop has had it. A
    link inside a cycle is not read, by DG7's rule."""
    _, by_id, _ = _index(claims)
    picked = {}
    for claim_id, node in derive(claims).items():
        if (node.tier is None or node.tier in FLAGGED_TIERS
                or _get(by_id[claim_id], "type") not in CONCLUSIONS):
            continue
        weak = [premise.id for premise in node.premises
                if premise.tier in FLAGGED_TIERS and premise.id not in node.cycle]
        if weak:
            picked[claim_id] = weak
    return picked


def recheck_line(picked: dict) -> str:
    """The trace line saying what goes back and why, or that nothing does:
    a run that was to recheck and had nothing to must not read as one that
    was never asked to."""
    if not picked:
        return ("Recheck: no conclusion rests on a claim the revision loop "
                "left LOW or UNVERIFIED, so none is revised again.")
    named = "; ".join(f"{claim_id} on {', '.join(weak)}"
                      for claim_id, weak in list(picked.items())[:_NAMED])
    more = len(picked) - _NAMED
    if more > 0:
        named += f"; and {more} more"
    return (f"Recheck: {len(picked)} conclusion(s) rest on a claim the "
            f"revision loop left LOW or UNVERIFIED ({named}), so each is "
            f"revised and validated once more, told which.")


def _one_line(text) -> str:
    return " ".join(str(text).split())


def describe(node: Node | None) -> list[tuple[str, str]]:
    """The lines a text view shows for one claim's place in the graph, as
    (label, value): the claims view and the annotated draft both draw these,
    so the two cannot say different things about one claim."""
    if node is None:
        return []
    out = []
    if node.premises:
        out.append(("premises", ", ".join(
            f"{_one_line(p.id)} {p.tier or 'untiered'}"
            + (" (asserted by other candidates)" if p.other_candidates
               else "")
            for p in node.premises)))
    if node.floor is not None:
        floor = node.floor
        value = f"{floor.tier} at {_one_line(floor.path[-1])}"
        if len(floor.path) > 1:
            value += ", through " + " -> ".join(_one_line(i)
                                                for i in floor.path[:-1])
        if floor.above:
            value += f"; this claim is {node.tier}, above it"
        out.append(("premise floor", value))
    if node.cycle:
        out.append(("in a cycle of premises",
                    ", ".join(_one_line(i) for i in node.cycle)
                    + "; no floor is taken through it"))
    return out
