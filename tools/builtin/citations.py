"""
tools/builtin/citations.py

ROADMAP_v3 §112 (LG1, LG10; batch 351). What a paper cites, or what cites
it, from OpenAlex.

WHY A TOOL. Before it, a model that wanted a paper's citation network built
one itself, composing `api.openalex.org` addresses for `fetch_url` -- which
§148 now asks about, and refuses where nobody can answer. This answers the
same question as rows, keyed, paced and answered by status as §107 does for
the scholarly lookup, because it asks through the same `ScholarLookup`.

ALLOWED WITH NO APPROVAL BY DEFAULT, like `arxiv_search` (the owner's
choice), and whether or not `scholar_lookup` is on: that switch decides
whether a research run looks papers up by ITSELF, and this is the model
asking, as it asks arXiv. What it sends OpenAlex is the work it names.

ROWS ONLY (LG10). What it returns goes to the model and nowhere else: a
run's lineage.json holds what the Lineage stage found, so the harness's own
record never depends on what the model chose to look up.

ONE ORDER (LG8): OpenAlex's own field-and-age citation percentile where a
work has one, and otherwise its citations per year ranked among the works
returned -- `core/reasoning/lineage.py` holds the rule for both.
"""

from __future__ import annotations

import re
from datetime import date
from typing import Literal

from pydantic import BaseModel, Field

from core.reasoning import lineage
from core.reasoning.scholar import ScholarLookup, doi_for, openalex_id
from tools.builtin._net_common import ThirdPartyText

#: The most rows one call returns. Twenty is the default, the number the
#: Lineage stage keeps of each seed's citers.
MAX_RESULTS = 50
DEFAULT_RESULTS = 20
#: The longest name of a work accepted: a URL with a DOI in it fits.
MAX_WORK_CHARS = 300

REFERENCES = "references"
CITED_BY = "cited_by"

# `1706.03762`, or the form used before April 2007: `hep-th/9901001`, `math.GT/0309136`.
_ARXIV_RE = re.compile(
    r"^(?:arxiv:\s*)?(\d{4}\.\d{4,5}|[a-z-]+(?:\.[a-z]{2})?/\d{7})(?:v\d+)?$",
    re.IGNORECASE)

ORDER = ("Best first: OpenAlex's citation percentile within the work's own "
         "field and year where it has one, otherwise its citations per year "
         "ranked among the works listed here. `basis` says which. A citation "
         "count measures attention, not correctness.")

NAME_A_WORK = ("Name the work by its DOI, its arXiv id, its OpenAlex id (W "
               "followed by digits) or an address that contains one of them.")


class CitationsParams(BaseModel):
    work: str = Field(
        ..., min_length=1, max_length=MAX_WORK_CHARS,
        description="The paper: a DOI (10.1038/nature14539), an arXiv id "
                    "(1706.03762), an OpenAlex id (W2919115771), or an "
                    "address that contains one.")
    direction: Literal["references", "cited_by"] = Field(
        ..., description="`references`: the works this paper cites. "
                         "`cited_by`: the works that cite it.")
    max_results: int = Field(
        DEFAULT_RESULTS, ge=1, le=MAX_RESULTS,
        description=f"How many rows to return, best first (1-{MAX_RESULTS}).")


TOOL_SCHEMA = {
    "name": "citations",
    "description": (
        "Look a paper up in OpenAlex and list the works it cites, or the "
        "works that cite it: title, year, venue, citation count and a link "
        "for each, best first. Use it to follow a line of work backwards "
        "and forwards, and to find the work a paper's own references miss."
    ),
    "input_schema": CitationsParams.model_json_schema(),
}


def reference_for(text: str) -> str | None:
    """An OpenAlex id or a DOI for what the model named, or None."""
    text = (text or "").strip()
    key = openalex_id(text)
    if key:
        return key
    match = _ARXIV_RE.match(text)
    if match:
        return f"10.48550/arxiv.{match.group(1)}".lower()
    return doi_for(text)


def _listed(row: dict) -> dict:
    return {**row, "url": lineage.link(row)}


def run(params: dict) -> dict:
    parsed = CitationsParams(**params)
    ref = reference_for(parsed.work)
    if not ref:
        return {"error": NAME_A_WORK}
    lookup = ScholarLookup(enabled=True)
    third = ThirdPartyText("citations")
    try:
        work = lookup.record(ref, lineage.SEED_SELECT)
        if work is None:
            if lookup.failed_reason:
                return {"error": f"OpenAlex did not answer: {lookup.failed_reason}"}
            return {"error": f"OpenAlex has no record of {ref}."}

        if parsed.direction == REFERENCES:
            refs = work.get("referenced_works")
            refs = list(dict.fromkeys(
                r for r in (openalex_id(x) for x in refs or ()) if r)) \
                if isinstance(refs, list) else []
            total = len(refs)
            found = lookup.works(refs, lineage.ROW_SELECT)
            pool = [found[r] for r in refs if r in found]
        else:
            pool, total = lookup.citers(work.get("id"), lineage.ROW_SELECT)

        order = lineage.ranked(pool, date.today().year)
        results = [_listed(lineage.row(w, standing, basis, third))
                   for w, standing, basis in order[:parsed.max_results]]
        out = {
            "work": _listed(lineage.row(work, third=third)),
            "direction": parsed.direction,
            "total": total,
            "ranked": len(order),
            "returned": len(results),
            "order": ORDER,
            "results": results,
        }
    finally:
        third.report()
    if parsed.direction == CITED_BY and isinstance(total, int) and total > len(order):
        out["ranked_note"] = (f"The {len(order)} most cited of the {total} "
                              f"citing works were ranked.")
    if parsed.direction == REFERENCES and total > len(order):
        out["missing_note"] = (f"OpenAlex returned {len(order)} of the "
                               f"{total} works this paper cites.")
    if lookup.failed_reason:
        out["note"] = (f"OpenAlex stopped answering part way, so this list is "
                       f"partial: {lookup.failed_reason}")
    return out
