"""ROADMAP_v4 §168: a pass that argues against the answer.

The owner's design is ROADMAP_v3 §114, picked on 2026-12-05 (FP1-FP4).
For each claim it tests, the pass names the observations that would make
the claim false, looks for them, and says what it found. This module is
the part of that which is code: which claims are tested, what the pass is
shown, how its answer is read, and the rule that decides whether a claim
goes back to Pass 6a.

THE RULE IS CODE AND IT IS FIXED BEFORE ANY RUN (the report's P4). The
model's verdict is recorded, and it is not what routes a claim. A claim
is routed when at least one falsifier the pass says it FOUND carries a
quote that `verify_quote` finds verbatim in a source this run read. A
quote that cannot be checked (a search snippet, a page never opened) or
that is not in the page routes nothing; it is recorded beside the
falsifier for a person to read. An adversary model manufactures
objections as readily as a generator manufactures claims (§114's
drawbacks), so an objection with no verified quote behind it costs the
claim nothing.

ROUTED, NEVER DEDUCTED (FP2). Nothing here touches a score or a tier. A
routed claim joins D1's batch, as §90 routes a contested one, and leaves
the loop on its tier like every other claim -- `still_flagged` reads the
tier alone.

NOT ON THE CLAIM. The records live on the run (`PipelineRun.falsification`)
and not as a Claim field, because every pass is shown `vars(claim)`: a
field there would change what Pass 3a, 3b, 4, 6b and synthesis are shown
on every run, the ones with the pass off included. Pass 6a is the one pass
shown a record, through `revision_feedback`.

`not testable as stated` is recorded and shown, never scored (§114).
"""

from __future__ import annotations

import json

from core.reasoning import citation_check
from core.reasoning.base import FALSIFICATION_VERDICTS, Claim, resolve_by_id
from core.reasoning.source_scoring import verify_quote

PASS_ID = "Pass 5b"

#: The pass's three verdicts, as §114 names them (base.py holds the set).
DISCONFIRMING = "disconfirming evidence found"
NONE_FOUND = "searched, none found"
NOT_TESTABLE = "not testable as stated"
VERDICTS = FALSIFICATION_VERDICTS

#: What the pass says it found for one falsifier.
FOUND = "found"
NOT_FOUND = "not found"
OUTCOMES = frozenset({FOUND, NOT_FOUND})

#: FP3's three failure classes, and the plain case of an observation that
#: contradicts the claim. A falsifier naming anything else is recorded as
#: "other" rather than dropped: the class is for a reader, not the rule.
CLASSES = frozenset({"contrary_observation", "inference_from_absence",
                     "near_equivalent_terms", "overreach"})
OTHER_CLASS = "other"

#: Which claims are tested. FP1 says factual and synthesis claims; which
#: tiers is the owner's open question (MEDIUM and HIGH are the ones D1
#: would otherwise let through unchecked).
TESTED_TYPES = frozenset({"factual", "synthesis"})
TESTED_TIERS = frozenset({"HIGH", "MEDIUM"})

#: Bounds on what one answer can put in a record, so a runaway answer
#: cannot grow the run's artifacts and Pass 6a's input without limit.
MAX_FALSIFIERS = 5
MAX_EVIDENCE = 3
MAX_TEXT = 600


#: How the pass looks (the owner's pick, 2026-12-15): the run's own
#: sources first and the web only where they settle nothing (A, the
#: default), or the web for every observation (B). The key is
#: `falsification_search`; the schema holds the same two names.
SOURCES_FIRST = "sources_first"
EVERY_CLAIM = "every_claim"
SEARCH_MODES = frozenset({SOURCES_FIRST, EVERY_CLAIM})

#: What the pass is told about looking, by mode. In the pass's input, not
#: its system prompt, so the prompt stays one text whichever mode is set.
HOW_TO_LOOK = {
    SOURCES_FIRST: (
        "Look in the sources this run already read first. They are listed "
        "below, and fetch_url reads a listed page from this run's own copy "
        "without downloading it again. Search the web for an observation "
        "only when those sources do not settle it."),
    EVERY_CLAIM: (
        "Search the web for each observation, whether or not the sources "
        "this run already read settle it. They are listed below, and "
        "fetch_url reads a listed page from this run's own copy."),
}

#: At most this many of the run's sources are listed, newest URL spelling
#: of each, in the corpus's sorted order; a title is cut like any text.
MAX_SOURCES = 100
MAX_TITLE = 200


def select(claims: list[Claim]) -> list[Claim]:
    """The claims the pass tests, in the run's order."""
    return [c for c in claims
            if c.type in TESTED_TYPES and c.confidence_tier in TESTED_TIERS]


def pass_input(user_query: str, claims: list[Claim], corpus=None,
               search: str = SOURCES_FIRST) -> str:
    """What the pass reads: the question, how to look, the sources this run
    read, and the claims it tests, shown as every other pass is shown
    claims (without §159's check results)."""
    sources = []
    if corpus is not None:
        for key in sorted(corpus.documents)[:MAX_SOURCES]:
            document = corpus.documents[key]
            sources.append({"url": document.url,
                            "title": (document.title or "")[:MAX_TITLE]})
    how = HOW_TO_LOOK.get(search, HOW_TO_LOOK[SOURCES_FIRST])
    return (f"Original query:\n{user_query}\n\n"
            f"How to look:\n{how}\n\n"
            f"Sources this run read:\n{json.dumps(sources)}\n\n"
            f"Claims to test:\n"
            f"{json.dumps([citation_check.for_a_model(vars(c)) for c in claims])}")


def _text(value) -> str:
    return value.strip()[:MAX_TEXT] if isinstance(value, str) else ""


def _evidence(raw, corpus) -> dict | None:
    if not isinstance(raw, dict):
        return None
    url, quote = _text(raw.get("url")), _text(raw.get("quote"))
    if not url or not quote:
        return None
    # True, False or None, as for a grounding source (§106): None is
    # "nothing to check it against", False is "the page is held and the
    # quote is not in it".
    return {"url": url, "quote": quote,
            "quote_verified": verify_quote(quote, url, corpus)}


def _falsifier(raw, corpus) -> dict | None:
    if not isinstance(raw, dict):
        return None
    observation = _text(raw.get("observation"))
    if not observation:
        return None
    kind = raw.get("class")
    outcome = raw.get("outcome")
    given = raw.get("evidence")
    items = given[:MAX_EVIDENCE] if isinstance(given, list) else []
    evidence = [e for e in (_evidence(item, corpus) for item in items)
                if e is not None]
    return {
        "observation": observation,
        "class": kind if kind in CLASSES else OTHER_CLASS,
        # Anything but an explicit "found" is not a finding.
        "outcome": FOUND if outcome == FOUND else NOT_FOUND,
        "evidence": evidence,
    }


def routes(record: dict | None) -> bool:
    """The pre-registered rule: a found falsifier with a verified quote."""
    if not isinstance(record, dict):
        return False
    return any(f["outcome"] == FOUND
               and any(e["quote_verified"] is True for e in f["evidence"])
               for f in record.get("falsifiers", ()))


def _record(entry: dict, corpus) -> dict:
    raw = entry.get("falsifiers")
    falsifiers = [f for f in (_falsifier(item, corpus)
                              for item in (raw if isinstance(raw, list) else [])[:MAX_FALSIFIERS])
                  if f is not None]
    record = {"verdict": entry["verdict"], "falsifiers": falsifiers,
              "reason": _text(entry.get("reason"))}
    record["routed"] = routes(record)
    return record


def apply(claims: list[Claim], payload: list, corpus) -> dict:
    """One record per tested claim the pass answered about, by claim id.

    Resolved within the batch, first wins, as every batched pass is
    (§66 A26): an entry naming a claim the pass was not asked about lands
    on nothing, and the orchestrator's note says so in the trace."""
    by_id = resolve_by_id(claims)
    records: dict[str, dict] = {}
    for entry in payload:
        claim = by_id.get(entry["claim_id"])
        if claim is not None and claim.id not in records:
            records[claim.id] = _record(entry, corpus)
    return records


def routed(records: dict, claim: Claim) -> bool:
    return routes((records or {}).get(claim.id))


def revision_feedback(records: dict, claim: Claim) -> dict | None:
    """What Pass 6a is told about a routed claim: the falsifiers it found,
    each with only the quotes that were verified. None for any other claim,
    so 6a's input is unchanged for a claim the pass did not route."""
    record = (records or {}).get(claim.id)
    if not routes(record):
        return None
    found = []
    for f in record["falsifiers"]:
        verified = [{"url": e["url"], "quote": e["quote"]}
                    for e in f["evidence"] if e["quote_verified"] is True]
        if f["outcome"] == FOUND and verified:
            found.append({"observation": f["observation"], "class": f["class"],
                          "evidence": verified})
    return {"disconfirming": found}


def summary(records: dict, tested: int) -> str:
    """Pass 5b's checkpoint line."""
    counts = {v: 0 for v in (DISCONFIRMING, NONE_FOUND, NOT_TESTABLE)}
    for record in records.values():
        counts[record["verdict"]] += 1
    routed_n = sum(1 for r in records.values() if r["routed"])
    return (f"Pass 5b: tested {len(records)} of {tested} claim(s): "
            f"{counts[DISCONFIRMING]} {DISCONFIRMING}, "
            f"{counts[NONE_FOUND]} {NONE_FOUND}, "
            f"{counts[NOT_TESTABLE]} {NOT_TESTABLE}; "
            f"{routed_n} routed to revision with a verified quote.")
