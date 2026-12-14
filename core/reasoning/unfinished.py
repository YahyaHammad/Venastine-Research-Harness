"""Whether a finished run's report shipped unfinished (ROADMAP_v4 §157).

A report counts as unfinished when it has a coverage gap open (Pass 3c's
gaps, stored as `coverage_gaps`), or when more than a tenth of its factual
claims were left UNVERIFIED and there are at least three of them. The owner
set the cutoff: a single unverified claim is normal in a large run, so the
share and the floor together keep a long report with a handful of them from
counting, while a short one with three of five still does.

A pure reading of a stored run, as `load_pipeline_run` gives it or as a
`PipelineRun`: nothing is stored, nothing is sent. Study results show the
count under the pipeline arm; the benchmark runner can call `assess` too.
"""
from __future__ import annotations

from dataclasses import dataclass

#: More than this share of factual claims unverified ...
SHARE = 0.10
#: ... and at least this many of them.
AT_LEAST = 3
FACTUAL = "factual"
UNVERIFIED = "UNVERIFIED"


def _field(item, name):
    if isinstance(item, dict):
        return item.get(name)
    return getattr(item, name, None)


@dataclass(frozen=True)
class Finish:
    """One run's reading. `share` is None when it has no factual claim."""
    factual: int
    unverified: int
    gaps: int

    @property
    def share(self) -> float | None:
        return self.unverified / self.factual if self.factual else None

    @property
    def over_cutoff(self) -> bool:
        share = self.share
        return share is not None and share > SHARE and self.unverified >= AT_LEAST

    @property
    def unfinished(self) -> bool:
        return self.gaps > 0 or self.over_cutoff


def assess(record) -> Finish:
    """Read one stored run: a dict from `load_pipeline_run`, or a run object.
    Claims and gaps of the wrong shape are not counted rather than raised on,
    since a stored record is read as it was written."""
    claims = _field(record, "claims") or ()
    gaps = _field(record, "coverage_gaps") or ()
    factual = unverified = 0
    for claim in claims if isinstance(claims, (list, tuple)) else ():
        if _field(claim, "type") != FACTUAL:
            continue
        factual += 1
        unverified += _field(claim, "confidence_tier") == UNVERIFIED
    gap_count = len(gaps) if isinstance(gaps, (list, tuple)) else 0
    return Finish(factual=factual, unverified=unverified, gaps=gap_count)


def summary(finishes) -> str | None:
    """One line for a set of finished runs, or None when there are none."""
    finishes = list(finishes)
    if not finishes:
        return None
    over = sum(f.over_cutoff for f in finishes)
    gapped = sum(f.gaps > 0 for f in finishes)
    both = sum(f.over_cutoff and f.gaps > 0 for f in finishes)
    count = sum(f.unfinished for f in finishes)
    shares = [f.share for f in finishes if f.share is not None]
    line = (f"unfinished reports: {count} of {len(finishes)} "
            f"(over {SHARE:.0%} of factual claims unverified and at least "
            f"{AT_LEAST}: {over}; a coverage gap open: {gapped}; both: {both})")
    if shares:
        line += (f"; factual claims left unverified: "
                 f"{100 * sum(shares) / len(shares):.0f}% a run on average")
    return line + "."


__all__ = ["AT_LEAST", "FACTUAL", "Finish", "SHARE", "UNVERIFIED", "assess", "summary"]
