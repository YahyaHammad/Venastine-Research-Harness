"""How many published tiers each confidence constant decides (ROADMAP_v3
§115, ME2).

Pass 5's constants were set by a little testing and judgement, which the
researcher named the garden-of-forking-paths problem. This is the first
honest answer to it that costs nothing: each constant is moved alone, by
fixed steps, over the claims stored runs published, and the tiers that
change are counted. No model call, no embedder, nothing written.

THE FORMULA IS PASS 5'S OWN. Every tier here comes from
`confidence_scoring.score_claim`, so the sweep cannot disagree with the
pipeline about the arithmetic. A claim enters only if that function, given
the weights its run recorded, gives back the tier the run published; a tier
the review set, or one the stored fields no longer reproduce, is counted
and left out rather than swept.

WHAT IT CANNOT SAY. The claims are re-scored as they were published. A
changed constant that would have sent a claim to revision (LOW and
UNVERIFIED are the tiers gate D1 routes), or kept one out, would have changed
what the 6a/6b loop did to it, and that is not replayed. So each cell also
counts the changes that cross that line.

THE AUTHORITY CAP (ROADMAP_v4 §158, MS5). `authority_adjustment_cap` is
Pass 3a's, not Pass 5's: it bounds how far the model may move a source's
authority from its domain's base. Its row replays lowered values only,
which are exact, since each source stores the adjustment after the cap it
ran with cut it; a raised cap would need what the model asked for beyond
that, which is not stored, so those steps say so and are skipped.
"""

from __future__ import annotations

import copy
import dataclasses
from dataclasses import dataclass, field, fields

import config
from core.reasoning import confidence_scoring, pipeline_storage
from core.reasoning.base import Claim
from core.reasoning.run_variance import ComparisonError, stored_run

#: How far each constant moves, on the 0-1 scale the constants and the tier
#: thresholds share, so a step reads the same for every row (owner's choice).
STEPS = (-0.15, -0.10, -0.05, 0.05, 0.10, 0.15)

#: Every constant the sweep moves, as (name, path into the weights), in the
#: formula's order. `grounding_weights` contributes `partial` alone: a
#: grounded claim's 1.0 is the scale itself, and an ungrounded factual claim
#: is UNVERIFIED whatever its weight.
CONSTANTS = (
    ("grounding_weight_factor", ("grounding_weight_factor",)),
    ("critic_weight_factor", ("critic_weight_factor",)),
    ("assumption_flag_penalty", ("assumption_flag_penalty",)),
    ("non_factual_score_cap", ("non_factual_score_cap",)),
    ("source_quality_floor", ("source_quality_floor",)),
    ("authority_full_credit", ("authority_full_credit",)),
    ("grounding_weights.partial", ("grounding_weights", "partial")),
    ("tier_thresholds.HIGH", ("tier_thresholds", "HIGH")),
    ("tier_thresholds.MEDIUM", ("tier_thresholds", "MEDIUM")),
    ("tier_thresholds.LOW", ("tier_thresholds", "LOW")),
)

#: Pass 3a's bound on the model's authority adjustment (§158, MS5): swept
#: by re-scoring each source's authority, lowered steps only.
CAP = "authority_adjustment_cap"

#: Why a raised cap is not replayed.
_RAISED_CAP = ("skipped: a raised cap is not replayed; each source kept its "
               "adjustment after the cap it ran with, not what the model "
               "asked for beyond it")

#: Lowest first, so a change can be read as raised or lowered.
_ORDER = ("UNVERIFIED", "LOW", "MEDIUM", "HIGH")
_CLAIM_FIELDS = frozenset(f.name for f in fields(Claim))
_SCALARS = ("grounding_weight_factor", "critic_weight_factor",
            "assumption_flag_penalty", "non_factual_score_cap",
            "source_quality_floor", "authority_full_credit")


@dataclass
class _Run:
    id: str
    weights: dict
    recorded: bool
    cap: float = 0.0
    claims: list = field(default_factory=list)   # (Claim, sources_scored)
    review: int = 0
    unreproduced: int = 0


@dataclass
class _Cell:
    eligible: int = 0
    raised: int = 0
    lowered: int = 0
    crossed: int = 0
    skipped_runs: int = 0

    @property
    def changed(self) -> int:
        return self.raised + self.lowered


def _number(value) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def recorded_weights(recorded) -> dict:
    """A settings snapshot's `confidence` section as score_claim's weights.

    Laid over the shipped defaults key by key, so a snapshot that lacks a
    key, or holds one that is not a number, is read at the shipped value
    rather than refused. JSON wrote the `None` status key as "null"."""
    weights = confidence_scoring.default_weights()
    if not isinstance(recorded, dict):
        return weights
    for key in _SCALARS:
        if _number(recorded.get(key)):
            weights[key] = recorded[key]
    for key in ("grounding_weights", "tier_thresholds"):
        table = recorded.get(key)
        if isinstance(table, dict):
            for name, value in table.items():
                name = None if name == "null" else name
                if name in weights[key] and _number(value):
                    weights[key][name] = value
    return weights


def _baseline(run: dict) -> tuple[dict, bool]:
    """The weights the run's last attempt recorded, which scored the tiers it
    published; or the shipped ones, for a run from before ME1 kept them."""
    for attempt in reversed(run.get("settings_history") or []):
        recorded = (attempt.get("settings") or {}).get("confidence")
        if isinstance(recorded, dict):
            return recorded_weights(recorded), True
    return confidence_scoring.default_weights(), False


def _cap(run: dict) -> float:
    """The authority cap the run's last attempt recorded, or the configured
    one for a run that recorded none."""
    for attempt in reversed(run.get("settings_history") or []):
        recorded = (attempt.get("settings") or {}).get("source_scoring")
        if isinstance(recorded, dict) and _number(recorded.get(CAP)):
            return float(recorded[CAP])
    return float(config.AUTHORITY_ADJUSTMENT_CAP)


def capped(claim: Claim, cap: float) -> Claim:
    """`claim` with each scored source's authority as Pass 3a would have
    scored it under `cap`, the stored adjustment cut to it. A source with no
    stored base or adjustment (a workspace file's fixed authority) is kept
    as it is."""
    sources = []
    for source in claim.grounding_sources or ():
        base = source.get("authority_base") if isinstance(source, dict) else None
        adjustment = source.get("authority_adjustment") if isinstance(source, dict) else None
        if _number(base) and _number(adjustment) and abs(adjustment) > cap:
            adjustment = max(-cap, min(cap, adjustment))
            source = dict(source, authority_adjustment=round(adjustment, 4),
                          authority_score=round(max(0.0, min(1.0, base + adjustment)), 4))
        sources.append(source)
    return dataclasses.replace(claim, grounding_sources=sources)


def _scored(claim: Claim) -> bool:
    """Whether source scoring ran for this claim. score_claim writes
    `source_quality` exactly when it did, on the formula that reads it."""
    return "source_quality" in (claim.score_breakdown or {})


def _tier(claim: Claim, scored: bool, weights: dict) -> str:
    return confidence_scoring.score_claim(
        claim, sources_scored=scored, weights=weights)[0]


def _load(run: dict) -> _Run:
    weights, recorded = _baseline(run)
    loaded = _Run(id=str(run["id"]), weights=weights, recorded=recorded,
                  cap=_cap(run))
    for raw in run.get("claims") or ():
        if not isinstance(raw, dict):
            continue
        try:
            claim = Claim(**{k: v for k, v in raw.items() if k in _CLAIM_FIELDS})
        except TypeError:
            loaded.unreproduced += 1
            continue
        if "review_override" in (claim.score_breakdown or {}):
            loaded.review += 1
            continue
        scored = _scored(claim)
        try:
            reproduced = _tier(claim, scored, weights) == claim.confidence_tier
        except (TypeError, ValueError, AttributeError, ZeroDivisionError):
            reproduced = False
        if not reproduced:
            loaded.unreproduced += 1
            continue
        loaded.claims.append((claim, scored))
    return loaded


def _get(weights: dict, path: tuple):
    value = weights
    for key in path:
        value = value[key]
    return value


def moved(weights: dict, path: tuple, step: float):
    """`weights` with the constant at `path` moved by `step`, or None when the
    result is not a value a user could set: outside 0-1, an
    authority_full_credit of 0 (it divides), or thresholds out of order."""
    value = round(_get(weights, path) + step, 4)
    if not 0.0 <= value <= 1.0:
        return None
    if path == ("authority_full_credit",) and value == 0.0:
        return None
    result = copy.deepcopy(weights)
    target = result
    for key in path[:-1]:
        target = target[key]
    target[path[-1]] = value
    thresholds = result["tier_thresholds"]
    if not thresholds["HIGH"] > thresholds["MEDIUM"] > thresholds["LOW"]:
        return None
    return result


def _flagged(tier: str) -> bool:
    return tier in confidence_scoring.FLAGGED_TIERS


def _cell(runs: list[_Run], path: tuple, step: float) -> _Cell:
    cell = _Cell()
    for run in runs:
        weights = moved(run.weights, path, step)
        if weights is None:
            cell.skipped_runs += 1
            continue
        for claim, scored in run.claims:
            cell.eligible += 1
            before = claim.confidence_tier
            after = _tier(claim, scored, weights)
            if after == before:
                continue
            if _ORDER.index(after) > _ORDER.index(before):
                cell.raised += 1
            else:
                cell.lowered += 1
            cell.crossed += _flagged(after) != _flagged(before)
    return cell


def _cap_cell(runs: list[_Run], step: float) -> _Cell | None:
    """The cap row's cell, or None for a raised step, which is not replayed."""
    if step > 0:
        return None
    cell = _Cell()
    for run in runs:
        cap = round(run.cap + step, 4)
        if cap < 0.0:
            cell.skipped_runs += 1
            continue
        for claim, scored in run.claims:
            cell.eligible += 1
            before = claim.confidence_tier
            after = _tier(capped(claim, cap), scored, run.weights)
            if after == before:
                continue
            if _ORDER.index(after) > _ORDER.index(before):
                cell.raised += 1
            else:
                cell.lowered += 1
            cell.crossed += _flagged(after) != _flagged(before)
    return cell


def _select(run_ids) -> list[dict]:
    if run_ids:
        runs = [stored_run(run_id) for run_id in run_ids]
        if len({run["id"] for run in runs}) != len(runs):
            raise ComparisonError("Select each research run only once.")
        for run in runs:
            if run["status"] != "complete":
                raise ComparisonError(
                    f"Research run {run['id']} is {run['status']}. "
                    f"Select completed runs.")
        return runs
    ids = pipeline_storage.completed_run_ids()
    if not ids:
        raise ComparisonError("No completed research runs are stored.")
    return [stored_run(str(run_id)) for run_id in ids]


def _value(number) -> str:
    return f"{number:g}"


def _recorded(runs: list[_Run], path: tuple | None) -> str:
    counts = {}
    for run in runs:
        value = run.cap if path is None else _get(run.weights, path)
        counts[value] = counts.get(value, 0) + 1
    if len(counts) == 1:
        return f"recorded {_value(next(iter(counts)))}"
    return "recorded " + ", ".join(
        f"{_value(value)} ({count} run{'s' if count != 1 else ''})"
        for value, count in sorted(counts.items()))


def _describe(cell: _Cell | None, runs: int) -> str:
    if cell is None:
        return _RAISED_CAP
    if not cell.eligible:
        return ("skipped: the value would leave 0-1 or put the tier "
                "thresholds out of order")
    text = (f"{cell.changed} of {cell.eligible} "
            f"({cell.changed / cell.eligible:.1%})  "
            f"{cell.raised} up, {cell.lowered} down, "
            f"{cell.crossed} across the flag line")
    if cell.skipped_runs:
        text += f"  ({cell.skipped_runs} of {runs} runs skipped: out of range)"
    return text


def sweep(run_ids=None) -> str:
    """The sensitivity report for the named completed runs, or for every
    completed run when none is named. Raises ComparisonError, run_variance's,
    so both shells report it the way they report a comparison."""
    runs = [_load(run) for run in _select(run_ids)]
    total = sum(len(run.claims) for run in runs)
    if not total:
        raise ComparisonError(
            "None of the selected runs has a claim whose tier the confidence "
            "formula decided, so there is nothing to sweep.")
    review = sum(run.review for run in runs)
    unreproduced = sum(run.unreproduced for run in runs)
    defaults = sum(not run.recorded for run in runs)

    cells = {name: {step: _cell(runs, path, step) for step in STEPS}
             for name, path in CONSTANTS}
    cells[CAP] = {step: _cap_cell(runs, step) for step in STEPS}
    rows = (*CONSTANTS, (CAP, None))

    lines = [
        "Confidence constant sensitivity",
        f"{len(runs)} run{'s' if len(runs) != 1 else ''}, "
        f"{total} claim{'s' if total != 1 else ''} re-scored by Pass 5's formula.",
    ]
    if review or unreproduced:
        lines.append(f"Left out: {review} tier{'s' if review != 1 else ''} the "
                     f"review set, {unreproduced} the stored fields no longer "
                     f"reproduce.")
    if unreproduced:
        lines.append("A tier is not reproduced when something other than the "
                     "formula set it, such as the revision loop before batch "
                     "280, which published a claim that ran out of rounds "
                     "UNVERIFIED, or when the scoring has changed since the "
                     "run.")
    if defaults:
        lines.append(f"{defaults} run{'s' if defaults != 1 else ''} recorded no "
                     f"confidence settings and {'are' if defaults != 1 else 'is'} "
                     f"read at the shipped values.")
    lines.extend((
        "Each constant moves alone from the value its run recorded; the others "
        "are held.",
        "Across the flag line: into or out of LOW and UNVERIFIED, the tiers sent "
        "to revision. The revision those changes would have caused is not "
        "replayed.",
        "",
        f"{CAP} is Pass 3a's and moves down only: its raised steps are not "
        "replayed, so its rank counts -0.05 alone.",
        "",
        "Ranked by tiers changed at -0.05 and +0.05",
    ))
    near = {name: sum(cells[name][step].changed for step in (-0.05, 0.05)
                      if cells[name][step] is not None)
            for name, _path in rows}
    order = sorted(rows, key=lambda row: -near[row[0]])
    width = max(len(name) for name, _path in rows)
    for rank, (name, _path) in enumerate(order, start=1):
        lines.append(f"{rank:>3}. {name:<{width}}  {near[name]}")
    for name, path in rows:
        lines.extend(("", f"{name}  ({_recorded(runs, path)})"))
        for step in STEPS:
            lines.append(f"  {step:+.2f}  {_describe(cells[name][step], len(runs))}")
    return "\n".join(lines)
