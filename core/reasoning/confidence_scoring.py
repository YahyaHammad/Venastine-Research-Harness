"""
core/reasoning/confidence_scoring.py

Pass 5 -- confidence tiering. ZERO LLM calls, by design: this is a
deterministic, documented weighted formula over already-computed data
(grounding status, critic severity, assumption flags). Kept as its own
module, separate from orchestrator.py, so the weights can be tuned later
without touching any prompt or any sequencing logic.

Interpretation worth flagging: Pass 3c's "gaps" (things the response
never addressed at all) are NOT claims that exist and failed
verification -- they're an absence. Rather than forcing them into the
Claim model, they're represented separately as coverage_gaps, each
tagged UNVERIFIED_COVERAGE. This is my reading of what that tier is for;
flag it if you intended something different.
"""

from __future__ import annotations

from core.reasoning import workspace_evidence
from core.reasoning.base import (
    CLAIM_TYPES,
    GROUNDING_STATUSES,
    Claim,
    ConfidenceTier,
    PipelineRun,
)
from core.reasoning.payload_validation import finite_number

# --- Tunable weights -- change these, not the logic below, to retune scoring ---
GROUNDING_WEIGHTS = {"grounded": 1.0, "partial": 0.5, "ungrounded": 0.0, None: 0.0}
GROUNDING_WEIGHT_FACTOR = 0.5
CRITIC_WEIGHT_FACTOR = 0.35
ASSUMPTION_FLAG_PENALTY = 0.15  # per flag
NON_FACTUAL_SCORE_CAP = 0.65    # claims never grounded can't reach HIGH

# ROADMAP_v3 §90 (A85, issue #12). Cross-candidate disagreement is ROUTED,
# NOT SCORED. A factual claim asserted by at most this share of the
# candidates is `contested`, and D1 sends it to the 6a/6b loop to be
# checked; nothing is subtracted for it.
#
# It was a penalty before (§10's revisit, E8): 0.15 * (1 - consistency),
# itself the repair of §10's first shape, a fourth weighted term that made
# grounding count for less whenever ensemble mode was on. Two things were
# wrong with the penalty, and the second was measured:
#
#   1. It answered the wrong question. Disagreement is the one signal in
#      the pipeline that points at a specific claim and says "the models do
#      not concur here", which is what a verification pass wants as input,
#      and a deduction spends it on a number instead.
#   2. It could send a claim into the loop that no revision could get out
#      of. A partially grounded claim scores 0.60 (MEDIUM); at 1 of 3 the
#      penalty took it to 0.50 (LOW), so D1 flagged it, 6a was never told
#      why, and 6b re-scored it under the same penalty -- who asserted a
#      claim does not change when it is reworded -- until D2 published it
#      UNVERIFIED.
#
# AT MOST HALF, so 1 of 2, 1 of 3 and 2 of 4 are contested and 2 of 3 is
# not: exactly the shapes where the penalty used to change a tier. The
# non-ensemble formula is untouched, and the ensemble one is now the same
# formula, so §10's byte-for-byte regression guard holds for both.
CONTESTED_SHARE = 0.5

# ROADMAP_v2 §45 (SQ3). What a grounding is WORTH.
#
# MULTIPLICATIVE, NOT A FOURTH TERM, and that is the whole design. §10
# shipped a fourth weighted term for consistency and reversed it (see
# E8 above): redistributing 0.5/0.35 to make room meant grounding counted
# for less whenever the feature was on, and the new term could only ever
# subtract. Scaling the grounding component instead says what is actually
# meant -- how much is this grounding worth -- and leaves the non-scored
# formula LITERALLY unchanged rather than coincidentally equal, so the
# byte-for-byte regression guard holds by construction here too.
#
# BOTH CONSTANTS BELOW WERE SET BY MEASUREMENT, not by taste, and the
# first draft of each was wrong in a way only a sweep showed.
#
# AUTHORITY_FULL_CREDIT exists because the domain table is a RANKING and
# this formula needs an EVIDENTIAL scale. Feeding `authority` in raw
# multiplied two rank-scales together and landed everything in the middle:
# swept across the whole table, only a `.gov` at similarity 1.0 still
# reached HIGH, and Nature, arXiv, Reddit and a Pinterest pin were
# indistinguishable at MEDIUM -- a tier that no longer discriminates,
# which is the opposite of the point. At or above a peer-reviewed
# publisher, authority is not what limits a claim's confidence, so that is
# where full credit starts.
#
# SOURCE_QUALITY_FLOOR was 0.4 in the first draft, and 0.4 is exactly the
# worst available value: 0.5*0.4 + 0.35 == 0.55, which IS the MEDIUM
# threshold, so the floor guaranteed MEDIUM for every grounded claim
# however bad its sources were. At 0.25 a claim grounded only in a content
# farm lands LOW -- flagged, and sent to the 6a/6b loop to find something
# better, which is the measured Pinterest case getting the treatment it
# always should have.
#
# NOT ZERO, though: a weak-but-real grounding is still better evidenced
# than one nothing supports, and the forced-UNVERIFIED rule below already
# handles the latter.
AUTHORITY_FULL_CREDIT = 0.85
SOURCE_QUALITY_FLOOR = 0.25


TIER_THRESHOLDS = [
    (0.8, "HIGH"),
    (0.55, "MEDIUM"),
    (0.3, "LOW"),
]  # anything below the lowest threshold, or an ungrounded factual claim, is UNVERIFIED


# ROADMAP_v2 §45 (SQ6). The constants above are the DEFAULTS; a run may
# carry its own, resolved once at pipeline start from settings.json by
# core.config_loader.effective_confidence.
#
# THE PARAMETER DEFAULTS TO THESE, which is what keeps every existing
# caller -- and the byte-for-byte regression tests this file is built
# around -- scoring exactly what they always did. A retuned run is an
# explicit act at one call site, never a silent re-reading of global
# state inside a pure function.
#
# Built by a FUNCTION rather than bound at import, so a test or a tool
# that patches one of the constants above still sees its own value here.
def default_weights() -> dict:
    return {
        "grounding_weight_factor": GROUNDING_WEIGHT_FACTOR,
        "critic_weight_factor": CRITIC_WEIGHT_FACTOR,
        "assumption_flag_penalty": ASSUMPTION_FLAG_PENALTY,
        "non_factual_score_cap": NON_FACTUAL_SCORE_CAP,
        "source_quality_floor": SOURCE_QUALITY_FLOOR,
        "authority_full_credit": AUTHORITY_FULL_CREDIT,
        "grounding_weights": dict(GROUNDING_WEIGHTS),
        "tier_thresholds": {name: value for value, name in TIER_THRESHOLDS},
    }


def _tier_for(raw_score: float, thresholds: dict) -> str:
    """The tier `raw_score` earns, highest first.

    SORTED HERE rather than trusting the mapping's order: the resolver
    already refuses a table that does not descend, and sorting again means
    a caller passing one by hand cannot make a tier unreachable by
    writing its keys in the wrong order.
    """
    for name, threshold in sorted(thresholds.items(), key=lambda kv: -kv[1]):
        if raw_score >= threshold:
            return name
    return "UNVERIFIED"


def source_quality(claim: Claim, scored: bool,
                   full_credit: float = None):
    """The best source this claim has, as authority x similarity, or None.

    A PRODUCT, not an average (§45, SQ3). An authoritative source that
    does not discuss the claim and a perfect match on a content farm are
    both worth nothing, and only multiplication says so. MAX across
    sources, because grounding asks whether ANY credible source supports
    the claim -- a noisy-OR that rewarded corroboration would let five
    mediocre blogs outscore one primary source.

    `scored` IS THE WHOLE SAFETY PROPERTY, and it is passed rather than
    inferred. An empty source list is ambiguous on its own: it means "the
    model claimed this was grounded and cited nothing" on a run that went
    through §45's scoring stage, and it means "this claim was built
    without one" everywhere else -- a test, a §20 correction, a resume.
    Reading 0.0 from the second would re-tier claims nothing has measured,
    which is exactly the silent rescoring this module's own history is
    about. So None (leave the formula alone) is the answer whenever the
    caller has not said scoring ran.
    """
    if not scored:
        return None
    if full_credit is None:
        full_credit = AUTHORITY_FULL_CREDIT
    sources = claim.grounding_sources
    if not isinstance(sources, list):
        return 0.0
    values = []
    for source in sources:
        if not isinstance(source, dict):
            continue
        # ROADMAP_v3 §139. A source that lends the claim nothing is not
        # weighed: a workspace file that is context or the run's own, and
        # a page Pass 3a said only gives context or contradicts the claim.
        if not workspace_evidence.lends_support(source):
            continue
        # ROADMAP_v3 §117 (NF1): the boundary's definition of a number,
        # so a value that reached a source by some other path is skipped
        # like a string. An integer too long for a float raised
        # OverflowError in `float()` here; a NaN happened to come out 0.0,
        # because `max(0.0, nan)` keeps its first argument -- an answer
        # that depends on argument order, and `source_scoring._clamp`'s
        # order made the same NaN 1.0.
        authority = finite_number(source.get("authority_score"))
        relevance = finite_number(source.get("similarity_score"))
        if authority is None or relevance is None:
            continue
        # Authority is normalised against AUTHORITY_FULL_CREDIT before the
        # product: the table ranks source types, and a rank multiplied by
        # a rank is not evidence. Above the reference it is capped rather
        # than allowed to compensate for weak relevance -- a government
        # site that does not discuss the claim is still not evidence for
        # it, which is the property the product exists to express.
        credit = min(1.0, max(0.0, authority) / full_credit)
        values.append(credit * min(1.0, max(0.0, relevance)))
    # 0.0 rather than None for a claim with no scorable source at all:
    # scoring DID run, and it found nothing behind a claim the model
    # asserted. source_scoring already says so in the trace; this is the
    # same finding reaching the score.
    return max(values) if values else 0.0


def score_claim(claim: Claim, ensemble_n: int = 0,
                sources_scored: bool = False,
                weights: dict | None = None) -> tuple[ConfidenceTier, dict]:
    """Returns (tier, score_breakdown). Pure function -- no side effects,
    easy to unit test claim-by-claim without running any pass.

    When ensemble_n > 0 (ROADMAP §10), the share of candidates that
    asserted this claim is recorded, and a factual claim asserted by at
    most CONTESTED_SHARE of them is marked `contested` for D1 to route
    (ROADMAP_v3 §90). It changes no score. ensemble_n is the number of
    candidates that actually produced text, which on a run where a
    candidate's provider failed is fewer than the configured roster.

    ROADMAP_v2 §30 (B8, B9, B10) hardened all three of this function's
    model-supplied inputs. Every coercion below is a LAST RESORT: the
    payload boundary rejects each of these values at the pass that sent
    them, and re-asks. What reaches here is a value that survived §3's
    corrective retries, or a claim built by some path that never went
    through Pass 2 -- and silently scoring it wrong is the outcome #75
    measured.
    """
    # §45 (SQ6). Resolved weights or this module's own defaults -- and
    # None is the default, so every caller that predates §45 scores
    # exactly what it always did.
    w = default_weights() if weights is None else weights

    # B9. base.py's Literals are ANNOTATIONS. An unrecognised status used
    # to take GROUNDING_WEIGHTS' 0.0 default AND slip past the
    # forced-UNVERIFIED rule below, which compares == "ungrounded" -- so a
    # claim the model said it could not source was published as merely
    # LOW. Coerced to the CONSERVATIVE end, which is the one that cannot
    # overstate confidence.
    status = claim.grounding_status
    unrecognised_status = None
    if status is not None and status not in GROUNDING_STATUSES:
        unrecognised_status, status = status, "ungrounded"

    # Same, for the type. Factual is the conservative branch: it has no
    # NON_FACTUAL_SCORE_CAP floor to sit on, and it is the only branch the
    # forced-UNVERIFIED rule can reach. A capitalised `type` used to skip
    # gate D0's routing entirely and then score MEDIUM off the cap.
    claim_type = claim.type
    unrecognised_type = None
    if claim_type not in CLAIM_TYPES:
        unrecognised_type, claim_type = claim_type, "factual"
    # ROADMAP_v3 §139. Read off the sources, so a claim built by some path
    # that did not run source_scoring's hold is scored by the same rule.
    workspace_only = (claim_type == "factual"
                      and workspace_evidence.rests_on_context(
                          claim.grounding_sources))
    if workspace_only:
        status = "ungrounded"

    # §45 (SQ3). What the grounding is WORTH, not a fourth axis beside it.
    # None -- no scoring stage ran for this claim -- gives a multiplier of
    # 1.0, which is the pre-§45 arithmetic exactly.
    # ROUNDED ONCE, HERE, then used for both the formula and the
    # breakdown -- E10's rule applied to a second derived value. The
    # unrounded product of two fractions records as
    # `grounding_component: 0.7264705882352941` in an artifact whose other
    # fields are all 4 decimal places, and rounding it on the way OUT
    # instead is exactly how E10's two values came to disagree: the score
    # would be computed from one number and published as another.
    quality = source_quality(claim, sources_scored, w["authority_full_credit"])
    quality_multiplier = (1.0 if quality is None
                          else round(max(w["source_quality_floor"], quality), 4))
    grounding_weight = w["grounding_weights"].get(status, 0.0)
    grounding_component = grounding_weight * quality_multiplier
    # The boundary refuses a severity outside 0 to 1 and asks again, so this
    # is B9's last resort for one that got here by another path: the nearest
    # end, or the harshest for a value that is no number at all, and the
    # breakdown says what arrived.
    reported = finite_number(claim.critic_severity)
    severity = 1.0 if reported is None else min(1.0, max(0.0, reported))
    critic_component = 1.0 - severity
    assumption_penalty = w["assumption_flag_penalty"] * len(claim.assumption_flags)

    # None when ensemble mode is off -- and (B7) also when ensemble mode is
    # ON and Pass 2 reported nothing for this claim, which is a different
    # fact from "no candidate asserted it". An unreported claim is never
    # contested.
    consistency_score = None
    consistency_reported = None
    if ensemble_n > 0 and claim.asserted_by_candidates:
        # B8. Deduplicated and clamped. `[1, 2, 3, 3]` made consistency
        # 1.3333, which under E8 made the penalty NEGATIVE and scored a
        # MEDIUM claim HIGH; here a duplicate would make one candidate's
        # claim read as two agreeing, and `[1, 1]` of 3 would escape
        # routing. `consistency_reported` keeps the unclamped value when
        # it fired, because a numerator above the denominator is itself
        # evidence that Pass 2 misread the candidate labelling, and
        # clamping silently would hide the evidence along with the bug.
        reported = len(set(claim.asserted_by_candidates)) / ensemble_n
        consistency_score = min(1.0, reported)
        if reported > 1.0:
            consistency_reported = round(reported, 4)

    if claim_type != "factual":
        # Cap applies to the critic component BEFORE subtracting the
        # assumption penalty -- capping the final score instead would let
        # the cap swallow the penalty whenever the pre-penalty score
        # already exceeded it, making assumption flags invisible on any
        # claim that was already clean under critique. Found this via a
        # direct test case (two speculative claims, one flagged one not,
        # both landing at the same tier) before it shipped.
        capped_critic = min(critic_component, w["non_factual_score_cap"])
        raw_score = capped_critic - assumption_penalty
        formula = "non_factual"
    else:
        capped_critic = None
        formula = "factual"
        raw_score = (
            (w["grounding_weight_factor"] * grounding_component)
            + (w["critic_weight_factor"] * critic_component)
            - assumption_penalty
        )

    # ROUND ONCE, then use that one value for BOTH the tier comparison and
    # the breakdown. These used to be two values: the tier compared the raw
    # float while the breakdown stored round(raw, 4), so a claim scoring
    # 0.7999999999999999 was recorded as `raw_score: 0.8` and tiered MEDIUM
    # -- against a TIER_THRESHOLDS table that says >= 0.8 is HIGH. Anyone
    # auditing a run artifact read a number that contradicted the published
    # thresholds, and the tier was the one that mattered.
    #
    # Binary floating point made this reachable from ordinary weights, not
    # from an exotic input: 0.5 + 0.35 - 0.15 * (1/3), E8's 2-of-3 penalty,
    # was exactly that value.
    # Sweeping the whole non-ensemble input space, exactly ONE shape changes
    # tier under this fix -- a speculative claim at severity 0.55 with one
    # assumption flag, which records 0.3 and now tiers LOW instead of
    # UNVERIFIED. That is what the threshold table always specified.
    raw_score = round(max(0.0, min(1.0, raw_score)), 4)

    if claim_type == "factual" and status == "ungrounded":
        tier: ConfidenceTier = "UNVERIFIED"
    else:
        tier = _tier_for(raw_score, w["tier_thresholds"])

    # ROADMAP_v2 §30 (B10). THE BREAKDOWN RECORDS WHAT WAS APPLIED, AND
    # NAMES THE BRANCH THAT APPLIED IT, so a reader can recompute raw_score
    # from these fields alone. It could not before: a speculative claim
    # asserted by 1 of 3 candidates stored
    # `grounding_component: 0.0, disagreement_penalty: 0.1, raw_score: 0.65`
    # -- and recomputing from those gives 0.25, because E9 subtracts the
    # penalty only in the factual branch and grounding is not in the
    # non-factual formula at all. Both fields were inert and neither said
    # so.
    #
    # Same class as E10 on the same object, which is why it is worth the
    # extra key: "anyone auditing a run artifact read a number that
    # contradicted the published thresholds."
    #
    #   factual      0.5*grounding + 0.35*critic - assumption
    #   non_factual  capped_critic - assumption
    breakdown = {
        "formula": formula,
        "critic_component": critic_component,
        "assumption_penalty": assumption_penalty,
        # Already rounded above -- rounding again here is what let the two
        # values drift apart in the first place.
        "raw_score": raw_score,
    }
    if formula == "factual":
        breakdown["grounding_component"] = grounding_component
        # B10's property, extended: the breakdown alone must let a reader
        # recompute grounding_component. Written ONLY on the factual
        # branch and only when scoring ran, so a field that did nothing is
        # never present -- which is the exact defect B10 records for
        # `grounding_component` and `disagreement_penalty` on a
        # speculative claim.
        if quality is not None:
            breakdown["grounding_weight"] = grounding_weight
            breakdown["source_quality"] = round(quality, 4)
            breakdown["source_quality_multiplier"] = quality_multiplier
            breakdown["source_count"] = len(claim.grounding_sources) \
                if isinstance(claim.grounding_sources, list) else 0
            if workspace_evidence.has_workspace(claim.grounding_sources):
                breakdown["lending_source_count"] = sum(map(
                    workspace_evidence.lends_support, claim.grounding_sources))
    else:
        breakdown["capped_critic_component"] = capped_critic
    if ensemble_n > 0:
        # E12: the DENOMINATOR, so a stored claim is self-describing on a run
        # where the roster shrank. Without it, "consistency 0.5" is
        # ambiguous between one of two candidates and two of four, and the
        # roster that produced it lives only in the trace.
        breakdown["consistency_denominator"] = ensemble_n
        # B7. None means PASS 2 REPORTED NOTHING, which is not 0.0 -- and
        # the two were indistinguishable, so a claim one candidate raised
        # uncontested took the maximum 0.15 penalty rather than the 0.05 it
        # earned under E8. `contested` needs them apart for the same reason.
        breakdown["consistency_score"] = (
            None if consistency_score is None else round(consistency_score, 4))
        # §90: what D1 routes on, and the record of why a claim that scored
        # HIGH went through 6a/6b anyway. E9 LIVES HERE, and only here:
        # whether candidates declining to speculate says anything about a
        # speculative claim is a judgment §10 never made, so the non-factual
        # branch is never asked and carries no key (B10: a field that did
        # nothing is never present).
        if formula == "factual":
            breakdown["contested"] = (consistency_score is not None
                                      and consistency_score <= CONTESTED_SHARE)
        if consistency_reported is not None:
            breakdown["consistency_reported"] = consistency_reported
    if unrecognised_status is not None:
        breakdown["unrecognised_grounding_status"] = unrecognised_status
    if severity != reported:
        breakdown["out_of_range_critic_severity"] = (
            "not a number" if reported is None else reported)
    if unrecognised_type is not None:
        breakdown["unrecognised_type"] = unrecognised_type
    if workspace_only:
        breakdown["workspace_context_only"] = True
    return tier, breakdown


def is_contested(claim: Claim) -> bool:
    """Whether Pass 5 marked this claim contested (ROADMAP_v3 §90).

    Read off the breakdown rather than recomputed, so D1 routes on exactly
    what the stored claim says and the type coercion above happens once."""
    return claim.score_breakdown.get("contested") is True


# ROADMAP_v3 §105 (XR2). What a flagged claim's score lost, and to what.
#
# The tiers D1 sends to revision, and the tiers the report's "where the
# evidence is thin" section lists. Here rather than in orchestrator.py,
# which imports it, so that thin_evidence.py can read it without
# importing the pipeline.
FLAGGED_TIERS = frozenset({"LOW", "UNVERIFIED"})

# What held a claim's score down, as keys. thin_evidence.py puts each one
# into words, for the annotation and the report section.
LIMIT_NO_SOURCE = "no_source"
LIMIT_PARTIAL = "partial_grounding"
LIMIT_SOURCE_QUALITY = "source_quality"
LIMIT_CRITIC = "critic"
LIMIT_ASSUMPTION = "assumption"
LIMIT_REVIEW = "review"
LIMIT_SCORE = "score"

# Ties go to the earlier key, and the report lists its groups in this
# order: what the sources said first, then the reasoning, then what the
# claim assumes. The last two are not deductions: a tier the review set,
# and a score that lost nothing to any one part and still fell below a
# threshold (which only a retuned threshold table can produce).
LIMIT_ORDER = (LIMIT_NO_SOURCE, LIMIT_PARTIAL, LIMIT_SOURCE_QUALITY,
               LIMIT_CRITIC, LIMIT_ASSUMPTION, LIMIT_REVIEW, LIMIT_SCORE)


def _scored_status(claim: Claim):
    """The grounding status score_claim scored: one it coerced (B9) was
    scored as "ungrounded", and the breakdown says so."""
    breakdown = claim.score_breakdown or {}
    if "unrecognised_grounding_status" in breakdown or breakdown.get("workspace_context_only"):
        return "ungrounded"
    return claim.grounding_status


def deductions(claim: Claim, weights: dict | None = None) -> dict:
    """What each part of the formula took off `claim`'s score, keyed by
    LIMIT_*. Only parts that took something are present.

    READ OFF THE BREAKDOWN the claim already carries, with the same
    weights that scored it, so the reason a claim gives is the score's
    own arithmetic and not a second opinion about it. Each figure is
    measured from the best that part could give:

      factual      grounding  0.5 x (1 - grounding weight)
                   quality    0.5 x grounding weight x (1 - multiplier)
                   critic     0.35 x critic severity
      non_factual  critic     what severity took below the 0.65 cap
      both         assumption the assumption penalty
    """
    w = default_weights() if weights is None else weights
    breakdown = claim.score_breakdown or {}
    lost = {}
    if breakdown.get("formula") == "factual":
        factor = w["grounding_weight_factor"]
        status = _scored_status(claim)
        weight = breakdown.get("grounding_weight",
                               w["grounding_weights"].get(status, 0.0))
        multiplier = breakdown.get("source_quality_multiplier", 1.0)
        if status != "grounded":
            key = LIMIT_PARTIAL if status == "partial" else LIMIT_NO_SOURCE
            lost[key] = factor * (1.0 - weight)
        lost[LIMIT_SOURCE_QUALITY] = factor * weight * (1.0 - multiplier)
        lost[LIMIT_CRITIC] = (w["critic_weight_factor"]
                              * (1.0 - breakdown.get("critic_component", 1.0)))
    elif breakdown.get("formula") == "non_factual":
        cap = w["non_factual_score_cap"]
        lost[LIMIT_CRITIC] = cap - breakdown.get("capped_critic_component", cap)
    lost[LIMIT_ASSUMPTION] = breakdown.get("assumption_penalty", 0.0)
    rounded = {key: round(value, 4) for key, value in lost.items()}
    return {key: value for key, value in rounded.items() if value > 0}


def limiting_factor(claim: Claim, weights: dict | None = None) -> tuple:
    """(key, detail): what held `claim`'s score down most.

    A tier the review set is the review's. A factual claim nothing
    grounds is forced to UNVERIFIED whatever it scored, so that is its
    reason. Otherwise the largest deduction, ties going to the earlier
    entry of LIMIT_ORDER. `detail` is the critic's first finding or the
    first assumption flag, when one of those is the reason; else None."""
    breakdown = claim.score_breakdown or {}
    if "review_override" in breakdown:
        return LIMIT_REVIEW, None
    if (breakdown.get("formula") == "factual"
            and _scored_status(claim) == "ungrounded"):
        return LIMIT_NO_SOURCE, None
    lost = deductions(claim, weights)
    if not lost:
        return LIMIT_SCORE, None
    key = max(lost, key=lambda k: (lost[k], -LIMIT_ORDER.index(k)))
    detail = None
    if key == LIMIT_CRITIC:
        found = [*(claim.fallacies or ()), *(claim.contradictions or ())]
        detail = str(found[0]) if found else None
    elif key == LIMIT_ASSUMPTION and claim.assumption_flags:
        detail = str(claim.assumption_flags[0])
    return key, detail


def build_coverage_gap_entries(completeness: dict) -> list[dict]:
    """Gaps from Pass 3c become separate coverage-gap entries, not Claim
    objects -- they were never asserted, so there's nothing to re-tier."""
    return [{"gap": gap, "tier": "UNVERIFIED_COVERAGE"} for gap in completeness.get("gaps", [])]


def run_confidence_tiering(
    run: PipelineRun, ensemble_n: int = 0,
    claims: list[Claim] | None = None,
    sources_scored: bool = False,
    weights: dict | None = None,
) -> None:
    """The actual Pass 5 entry point the orchestrator calls. Mutates
    the claims in place; zero LLM calls. Pass ensemble_n > 0 to record
    each claim's consistency and mark the contested ones (ROADMAP §10,
    ROADMAP_v3 §90); the formula is the same either way.

    `claims` narrows WHICH claims are re-tiered, and defaults to all of
    them -- which is Pass 5 itself, where every claim is in play. The
    6a/6c loop passes its current batch instead: it calls this once per
    round, and re-tiering the whole run there recomputes claims that are
    already finished. A claim D2 had exhausted got its tier restored from
    unchanged score data while the fallback annotation _apply_fallback
    wrote stayed put, so it shipped as (say) LOW beside a note saying it
    could not be verified -- and a claim D1 never flagged could be
    re-tiered by any round that touched its grounding.

    `run.coverage_gaps` is rebuilt either way: it is a pure function of
    run.completeness, which does not change across the loop, so the
    narrowed call leaves it exactly as the full one would.
    """
    for claim in (run.claims if claims is None else claims):
        tier, breakdown = score_claim(claim, ensemble_n=ensemble_n,
                                      sources_scored=sources_scored,
                                      weights=weights)
        claim.confidence_tier = tier
        claim.score_breakdown = breakdown
        _report_coercions(run, claim, breakdown, ensemble_n)

    run.coverage_gaps = build_coverage_gap_entries(run.completeness)


def _report_coercions(run: PipelineRun, claim: Claim, breakdown: dict,
                      ensemble_n: int) -> None:
    """ROADMAP_v2 §30. Pass 5 makes no model call, so a value it had to
    correct has nowhere else to surface.

    Every line here describes something that should have been impossible:
    the payload boundary rejects each of these at the pass that sent it and
    re-asks. Reaching Pass 5 means the value survived §3's retries, or the
    claim did not come through Pass 2 at all. `run.trace` is the artifact
    base.py calls as trustworthy as the report -- silently scoring around a
    bad value is precisely what #75 measured, so the correction is stated
    even though it is also the safe one.
    """
    if "consistency_reported" in breakdown:
        run.log(
            f"Pass 5: claim {claim.id} was asserted by candidates "
            f"{claim.asserted_by_candidates} against a denominator of "
            f"{ensemble_n} -- consistency clamped to 1.0. A numerator above "
            f"the denominator means Pass 2 misread the candidate labelling."
        )
    if ensemble_n > 0 and breakdown.get("consistency_score") is None:
        run.log(
            f"Pass 5: claim {claim.id} carries no asserted_by_candidates on "
            f"an ensemble run -- not treated as contested, since an "
            f"unreported numerator is not a numerator of zero."
        )
    if "unrecognised_grounding_status" in breakdown:
        run.log(
            f"Pass 5: claim {claim.id} has grounding_status="
            f"{breakdown['unrecognised_grounding_status']!r}, which is not "
            f"one of {', '.join(sorted(GROUNDING_STATUSES))} -- scored as "
            f"ungrounded."
        )
    if "unrecognised_type" in breakdown:
        run.log(
            f"Pass 5: claim {claim.id} has type="
            f"{breakdown['unrecognised_type']!r}, which is not one of "
            f"{', '.join(sorted(CLAIM_TYPES))} -- scored on the factual "
            f"formula."
        )
