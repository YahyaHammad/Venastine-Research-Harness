"""
core/reasoning/claim_batches.py

ROADMAP_v3 §104 (OC2, OC3, OC10-OC12). How a JSON pass that answers for
claims takes them a batch at a time instead of all in one call.

WHY. Passes 3a, 3b, 4, 6a and 6b each answered for every claim they were
given in ONE reply. A long run's reply then outgrew the provider's output
ceiling -- the researcher's Pass 3a grounded 63 claims in one answer and was
cut at character 36,142 -- and since OC1 a cut answer fails the pass at once.
A smaller question is the answer to a cut: `research_claims_per_call` claims
per call (shipped 20), and a batch the ceiling still cuts is asked again as
two halves, once (OC2).

GROUPED BY EACH CLAIM'S FIRST ENTITY (OC2), NOT BY EVERY ENTITY. Pass 2 is
asked for consistent entity names so that Pass 3a can research each entity
once and map the result back to every claim that names it. Keeping all of
an entity's claims in one batch would keep that saving whole -- and cannot
be done: measured on a stored 77-claim run, a few entities appear in most
claims, so claims linked by ANY shared entity form one group of 76. The
claims are grouped by the entity each names first, whole groups are packed
into batches of up to the limit in the order Pass 2 wrote them, and only a
group that alone is over the limit is split. A secondary entity that claims
in two batches share is researched in each; §106 serves a page a batch has
already fetched from the run's own copy.

PURE CODE. Nothing here calls a model or reads configuration: the
orchestrator passes the limit in, which is what lets every rule below be
tested on plain claims.
"""

from __future__ import annotations

import json


def _first_entity(claim) -> str:
    """The entity `claim` names first, folded so that two spellings Pass 2
    should have made consistent ("KDA", "kda ") group together. A claim
    that names none groups with the others that name none: they share no
    research target, so grouping them costs nothing."""
    for entity in getattr(claim, "entities", None) or ():
        if isinstance(entity, str) and entity.strip():
            return entity.strip().casefold()
    return ""


def batches(claims, per_call) -> list[list]:
    """`claims` split into the batches one pass asks about, in order.

    `per_call` is `research_claims_per_call`. Zero (or None) turns batching
    off: one batch holding every claim, which is the single call every pass
    made before OC2. So does a list no longer than the limit, which is why a
    run of 20 claims or fewer asks exactly what it asked before.

    Otherwise the claims are grouped by their first entity, in the order
    each group's first claim appears, and whole groups are packed into
    batches of at most `per_call`. A group larger than the limit is cut
    into pieces of `per_call`, its last piece left open for the groups
    after it. No claim is dropped or repeated: the batches, joined, are
    `claims` regrouped.
    """
    claims = list(claims)
    if not claims:
        return []
    if not per_call or per_call <= 0 or len(claims) <= per_call:
        return [claims]
    groups: dict[str, list] = {}
    for claim in claims:
        groups.setdefault(_first_entity(claim), []).append(claim)
    out: list[list] = []
    current: list = []
    for group in groups.values():
        if len(group) > per_call:
            if current:
                out.append(current)
            pieces = [group[i:i + per_call] for i in range(0, len(group), per_call)]
            out.extend(pieces[:-1])
            current = list(pieces[-1])
        elif len(current) + len(group) > per_call:
            out.append(current)
            current = list(group)
        else:
            current.extend(group)
    if current:
        out.append(current)
    return out


def halves(batch) -> tuple[list, list]:
    """A cut batch asked again as two (OC2): the first half takes the extra
    claim of an odd batch. Positional, so an entity's claims that sat
    together in the batch stay together in whichever half they fall."""
    batch = list(batch)
    middle = (len(batch) + 1) // 2
    return batch[:middle], batch[middle:]


def context_listing(claims) -> list[dict]:
    """The other claims 3b checks a batch against (OC3): each claim's
    id and text and nothing else. Their grounding is what 3a found about
    THEM, which 3b is not asked to judge here -- the claim's own words are
    what a contradiction is found in."""
    return [{"id": c.id, "text": c.text} for c in claims]


def _repeat_key(entry) -> str:
    """What makes two list entries the same entry: equal JSON. Exact, so a
    finding two batches worded differently is kept twice rather than this
    module guessing it is one finding."""
    try:
        return json.dumps(entry, sort_keys=True, default=str)
    except (TypeError, ValueError):
        return repr(entry)


def merge_answers(merged: dict, answer: dict) -> dict:
    """Pass 4's answer for one batch folded into the answers before it
    (OC10). Returns a new dict; neither argument is changed.

    A list -- `hidden_premises`, `framing_issues`, `domain_gaps` -- is
    concatenated in batch order, an entry equal to one already held kept
    once. A dict -- `per_claim_flags` -- gains the keys it did not have:
    each batch flags its own claims, so a key two batches both answer is a
    claim one of them was not asked about, and the batch that WAS asked
    answered first or will be dropped by the caller's scoping. Any other
    value keeps the first batch's.

    Only `per_claim_flags` reaches a score. The three lists are read by
    nothing but `04_assumptions.json`, which is why concatenating them
    cannot move a tier.
    """
    out = {}
    for key, value in merged.items():
        out[key] = (list(value) if isinstance(value, list)
                    else dict(value) if isinstance(value, dict) else value)
    for key, value in (answer or {}).items():
        held = out.get(key)
        if key not in out:
            out[key] = (list(value) if isinstance(value, list)
                        else dict(value) if isinstance(value, dict) else value)
        elif isinstance(held, list) and isinstance(value, list):
            seen = {_repeat_key(entry) for entry in held}
            for entry in value:
                repeat = _repeat_key(entry)
                if repeat not in seen:
                    held.append(entry)
                    seen.add(repeat)
        elif isinstance(held, dict) and isinstance(value, dict):
            for inner, flags in value.items():
                held.setdefault(inner, flags)
    return out
