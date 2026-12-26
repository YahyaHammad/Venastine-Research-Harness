"""
test_confidence_scoring.py

Pass 5 -- deterministic, pure-Python scoring. Zero LLM calls, zero
mocking required at all; this file imports only confidence_scoring and
the Claim dataclass.

ROADMAP.md §4 acceptance criteria -- the three named regression cases are
present VERBATIM, not paraphrased:

  1. Well-grounded factual claim, zero critic severity -> HIGH.
  2. Ungrounded factual claim -> UNVERIFIED regardless of critic severity
     (specifically tested with severity=0.0, to prove grounding alone is
     disqualifying).
  3. Clean speculative claim (no assumption flags) vs. flagged speculative
     claim (one assumption flag) -> DIFFERENT tiers. This is the exact
     regression test for the cap-swallows-penalty bug found once and
     already fixed in confidence_scoring.py (see that file's comment at
     the cap-subtraction site). The bug: applying the NON_FACTUAL_SCORE_CAP
     to the FINAL score, instead of to the critic component BEFORE
     subtracting the penalty, let the cap silently absorb the assumption
     penalty and land both claims on the same tier.

Two general coverage cases follow.
"""

import pytest

from core.reasoning.base import Claim, PipelineRun
from core.reasoning.confidence_scoring import (
    AUTHORITY_FULL_CREDIT,
    CONTESTED_SHARE,
    CRITIC_WEIGHT_FACTOR,
    GROUNDING_WEIGHT_FACTOR,
    GROUNDING_WEIGHTS,
    NON_FACTUAL_SCORE_CAP,
    SOURCE_QUALITY_FLOOR,
    TIER_THRESHOLDS,
    default_weights,
    is_contested,
    run_confidence_tiering,
    score_claim,
)
from core.reasoning.orchestrator import FLAGGED_TIERS

# ---------------------------------------------------------------------------
# ---- Regression case 1: well-grounded factual, clean critic -> HIGH ----
# ---------------------------------------------------------------------------

def test_well_grounded_factual_clean_critic_is_high():
    """ROADMAP §4 regression case 1, verbatim."""
    claim = Claim(
        id="C1",
        text="The Earth orbits the Sun.",
        type="factual",
        entities=["Earth", "Sun"],
        grounding_status="grounded",
        critic_severity=0.0,
        assumption_flags=[],
    )
    tier, breakdown = score_claim(claim)
    assert tier == "HIGH", (
        f"Expected HIGH for grounded+factual+zero-critic, got {tier} "
        f"(breakdown: {breakdown})"
    )


# ---------------------------------------------------------------------------
# ---- Regression case 2: ungrounded factual -> UNVERIFIED no matter what --
# ---------------------------------------------------------------------------

def test_ungrounded_factual_is_unverified_regardless_of_critic():
    """ROADMAP §4 regression case 2, verbatim. Specifically tests with
    critic_severity=0.0 to prove grounding ALONE is disqualifying -- a
    perfect critic score does not rescue an ungrounded factual claim."""
    claim = Claim(
        id="C2",
        text="The capital of France is Lyon.",
        type="factual",
        entities=["France"],
        grounding_status="ungrounded",
        critic_severity=0.0,  # Perfect critic score -- still UNVERIFIED.
        assumption_flags=[],
    )
    tier, breakdown = score_claim(claim)
    assert tier == "UNVERIFIED", (
        f"Expected UNVERIFIED for ungrounded factual even with clean critic, "
        f"got {tier} (breakdown: {breakdown})"
    )


# ---------------------------------------------------------------------------
# ---- Regression case 3: cap-swallows-penalty bug -----------------------
# ---------------------------------------------------------------------------

def test_clean_speculative_vs_flagged_speculative_land_on_different_tiers():
    """ROADMAP §4 regression case 3, verbatim. The exact bug found once:
    at NON_FACTUAL_SCORE_CAP=0.65 with a clean speculative claim whose
    critic_component (1.0 - severity) raises the pre-penalty score above
    the cap, applying the cap to the FINAL score (instead of to the critic
    component BEFORE subtracting the assumption penalty) made the cap
    swallow the 0.15 penalty. A flagged claim and an unflagged claim then
    landed on the same final tier.

    Fixed version (current code): cap is applied to critic_component
    BEFORE subtracting the penalty. So the penalty must actually move
    the final score, and the two claims must land on different tiers.

    Concrete numbers used here:
      - Clean: critic_severity=0.0 -> critic_component=1.0, capped to 0.65,
        no penalty -> raw_score=0.65 -> MEDIUM (>=0.55).
      - Flagged: same critic, one assumption_flag -> capped critic 0.65
        minus penalty 0.15 -> raw_score=0.50 -> below MEDIUM threshold,
        lands LOW (>=0.3) or possibly below 0.3 -> UNVERIFIED.

    Either way: tiers MUST differ. This is the bug; the test asserts the
    bug does not return.
    """
    clean = Claim(
        id="C-clean",
        text="Life probably exists elsewhere in the universe.",
        type="speculative",
        critic_severity=0.0,
        assumption_flags=[],  # NO flags
    )
    flagged = Claim(
        id="C-flagged",
        text="Life probably exists elsewhere in the universe.",
        type="speculative",
        critic_severity=0.0,
        assumption_flags=["assumes uniformitarianism"],  # ONE flag
    )

    clean_tier, clean_bd = score_claim(clean)
    flagged_tier, flagged_bd = score_claim(flagged)

    assert clean_tier != flagged_tier, (
        "CAP-SWALLOWS-PENALTY REGRESSION: clean speculative and flagged "
        "speculative landed on the same tier. The NON_FACTUAL_SCORE_CAP "
        "must apply to the critic component BEFORE subtracting the "
        "assumption penalty, not after. Check confidence_scoring.py "
        f"score_claim() non-factual branch. clean={clean_tier} "
        f"(bd={clean_bd}), flagged={flagged_tier} (bd={flagged_bd})"
    )

    # Sanity: the flagged claim's score should be exactly 0.15 lower
    # than the clean claim's score (one flag, ASSUMPTION_FLAG_PENALTY=0.15).
    # This pins the cap-before-penalty behavior tight: capping AFTER
    # would produce equal scores, capping BEFORE produces this gap.
    assert round(clean_bd["raw_score"] - flagged_bd["raw_score"], 4) == 0.15, (
        f"Expected raw_score gap of exactly 0.15 (one assumption flag), "
        f"got clean={clean_bd['raw_score']} flagged={flagged_bd['raw_score']} "
        f"(gap={clean_bd['raw_score'] - flagged_bd['raw_score']}). This "
        f"suggests the cap is being applied at the wrong place."
    )


# ---------------------------------------------------------------------------
# ---- General coverage --------------------------------------------------
# ---------------------------------------------------------------------------

def test_partial_grounding_factual_lands_medium():
    """A factual claim with partial grounding and a reasonable critic
    should land at MEDIUM, not HIGH. General coverage of the in-between
    case the three regression tests above don't touch."""
    claim = Claim(
        id="C3",
        text="Smoking increases lung cancer risk.",
        type="factual",
        entities=["smoking", "lung cancer"],
        grounding_status="partial",       # 0.5 grounding_component
        critic_severity=0.1,               # 0.9 critic_component
        assumption_flags=[],
    )
    tier, breakdown = score_claim(claim)
    # Grounding 0.5 * 0.5 weight = 0.25; critic 0.9 * 0.35 weight = 0.315;
    # total = 0.565 -> just above 0.55 threshold -> MEDIUM.
    assert tier == "MEDIUM", (
        f"Expected MEDIUM for partial-grounded factual with mild critic, "
        f"got {tier} (breakdown: {breakdown})"
    )


def test_synthesis_above_cap_drops_tier_when_penalized():
    """A synthesis claim whose raw critic_component is well above
    NON_FACTUAL_SCORE_CAP gets capped BEFORE the penalty is subtracted.
    With enough assumption flags, it should drop a tier. General
    coverage of the cap-before-penalty invariant on synthesis claims
    specifically (vs. speculative in the regression case)."""
    # Critic severity 0 -> critic_component = 1.0, capped to 0.65.
    # Five assumption flags -> 5 * 0.15 = 0.75 penalty.
    # raw_score = 0.65 - 0.75 = -0.10 -> clamped to 0.0 -> UNVERIFIED.
    heavily_flagged = Claim(
        id="C4",
        text="AGI will emerge by 2030 and reshape civilization.",
        type="synthesis",
        critic_severity=0.0,
        assumption_flags=[
            "assumes continued compute scaling",
            "assumes no algorithmic plateau",
            "assumes no regulatory brake",
            "assumes current benchmarks generalize",
            "assumes no economic bottleneck",
        ],
    )
    tier, breakdown = score_claim(heavily_flagged)
    assert tier == "UNVERIFIED", (
        f"Expected UNVERIFIED for synthesis claim with 5 assumption flags "
        f"above the cap, got {tier} (breakdown: {breakdown})"
    )
    # raw_score should be clamped to 0.0 -- the cap-before-penalty puts
    # the calculation at 0.65 - 0.75 = -0.10 -> max(0.0, ..., min(1.0, ...)).
    assert breakdown["raw_score"] == 0.0


# ---------------------------------------------------------------------------
# ---- ROADMAP §10: ensemble formula -------------------------------------
# ---------------------------------------------------------------------------

def test_ensemble_consistency_score_computation():
    """With ensemble_n=3 and 2 candidates asserting a claim, the
    consistency_score must be 2/3 ≈ 0.667."""
    claim = Claim(
        id="C1", text="Test claim.", type="factual",
        entities=["test"], grounding_status="grounded",
        critic_severity=0.0, assumption_flags=[],
        asserted_by_candidates=[1, 2],
    )
    tier, breakdown = score_claim(claim, ensemble_n=3)
    assert breakdown["consistency_score"] == round(2 / 3, 4)


def test_unanimity_scores_what_ensemble_mode_off_scores():
    """A claim every candidate asserted scores exactly what it scores with
    ensemble mode off, and is not contested.

    This replaces two older shapes. §10 redistributed 0.5/0.35 to 0.4/0.3
    and added a consistency term, which reached the same 0.85 for this one
    input by arithmetic coincidence; E8's penalty made the equality a
    property, at 0.15 * (1 - 1.0) = 0. §90 retired the penalty, so the
    equality now holds for every share, which the test below sweeps."""
    claim = Claim(
        id="C1", text="Test claim.", type="factual",
        entities=["test"], grounding_status="grounded",
        critic_severity=0.0, assumption_flags=[],
        asserted_by_candidates=[1, 2, 3],
    )
    _, non_ensemble_bd = score_claim(claim, ensemble_n=0)
    _, ensemble_bd = score_claim(claim, ensemble_n=3)
    assert ensemble_bd["raw_score"] == non_ensemble_bd["raw_score"], (
        "unanimous agreement must cost nothing -- a claim is not penalised "
        "for having been generated by an ensemble"
    )
    assert ensemble_bd["contested"] is False
    assert "disagreement_penalty" not in ensemble_bd
    assert "consistency_score" in ensemble_bd
    assert "consistency_score" not in non_ensemble_bd


def test_dissent_subtracts_nothing_and_grounding_is_not_diluted():
    """§90 (A85), replacing E8's penalty. No share of the candidates changes
    a claim's score: dissent routes it to the 6a/6b loop instead. And the
    grounding/critic weights are the ones non-ensemble scoring uses, so
    enabling ensemble mode cannot make verification count for less."""
    def scored(status, k, n):
        claim = Claim(
            id="C", text="t", type="factual", grounding_status=status,
            critic_severity=0.0, assumption_flags=[],
            asserted_by_candidates=list(range(1, k + 1)),
        )
        return score_claim(claim, ensemble_n=n)

    for status in ("grounded", "partial"):
        alone_tier, alone = score_claim(Claim(
            id="C", text="t", type="factual", grounding_status=status,
            critic_severity=0.0, assumption_flags=[]))
        for n in (2, 3, 4):
            for k in range(1, n + 1):
                tier, breakdown = scored(status, k, n)
                assert (tier, breakdown["raw_score"]) == \
                    (alone_tier, alone["raw_score"]), (
                        f"a {status} claim asserted by {k} of {n} scored "
                        f"{breakdown['raw_score']} ({tier}) against "
                        f"{alone['raw_score']} ({alone_tier}) alone")

    # The weights themselves, not just their difference: a grounded claim's
    # grounding component must still be worth GROUNDING_WEIGHT_FACTOR.
    assert scored("grounded", 3, 3)[1]["raw_score"] == \
        round(GROUNDING_WEIGHT_FACTOR + CRITIC_WEIGHT_FACTOR, 4)


def test_the_denominator_is_recorded_beside_the_consistency_score():
    """E12. "consistency 0.5" is ambiguous between one of two candidates and
    two of four, and on a run where a candidate's provider failed the
    denominator is not the configured roster size. The stored claim has to
    say which."""
    claim = Claim(
        id="C", text="t", type="factual", grounding_status="grounded",
        critic_severity=0.0, assumption_flags=[], asserted_by_candidates=[1],
    )
    _, breakdown = score_claim(claim, ensemble_n=2)
    assert breakdown["consistency_score"] == 0.5
    assert breakdown["consistency_denominator"] == 2


def test_ensemble_non_factual_ignores_consistency():
    """For non-factual claims in ensemble mode, consistency doesn't
    rescue from the cap — the formula is the same as non-ensemble.

    E9 keeps a speculative claim out of the disagreement question entirely:
    whether candidates declining to speculate should count against it is a
    judgment §10 never made, so it was never penalised, and §90 does not
    route it either (TestDisagreementIsRoutedNotScored).

    A DISSENTING candidate list is what makes this test bite. The original
    used [1, 2, 3] against ensemble_n=3 -- unanimous, so E8's penalty was
    zero for that input and leaking it into the non-factual arm changed
    nothing. The mutation ran green until this case was added."""
    for asserted in ([1, 2, 3], [1], []):
        claim = Claim(
            id="C1", text="Speculative claim.", type="speculative",
            critic_severity=0.0, assumption_flags=[],
            asserted_by_candidates=list(asserted),
        )
        _, non_ensemble_bd = score_claim(claim, ensemble_n=0)
        _, ensemble_bd = score_claim(claim, ensemble_n=3)
        # Both should have the same raw_score (capped critic - penalty)
        assert non_ensemble_bd["raw_score"] == ensemble_bd["raw_score"], (
            f"a speculative claim asserted by {len(asserted)} of 3 candidates "
            f"scored differently from the same claim with ensemble mode off"
        )


def test_non_ensemble_regression_identical_output():
    """The non-ensemble formula (ensemble_n=0) must produce byte-for-byte
    identical results to the pre-§10 code. This is the regression guard
    from §10's acceptance criteria."""
    # Re-run the three §4 regression cases with ensemble_n=0 explicitly
    c1 = Claim(id="C1", text="Earth orbits Sun.", type="factual",
               entities=["Earth", "Sun"], grounding_status="grounded",
               critic_severity=0.0, assumption_flags=[])
    tier, _ = score_claim(c1, ensemble_n=0)
    assert tier == "HIGH"

    c2 = Claim(id="C2", text="Capital of France is Lyon.", type="factual",
               entities=["France"], grounding_status="ungrounded",
               critic_severity=0.0, assumption_flags=[])
    tier, _ = score_claim(c2, ensemble_n=0)
    assert tier == "UNVERIFIED"

    clean = Claim(id="C3", text="Life elsewhere.", type="speculative",
                  critic_severity=0.0, assumption_flags=[])
    flagged = Claim(id="C4", text="Life elsewhere.", type="speculative",
                    critic_severity=0.0, assumption_flags=["uniformitarianism"])
    clean_tier, clean_bd = score_claim(clean, ensemble_n=0)
    flagged_tier, flagged_bd = score_claim(flagged, ensemble_n=0)
    assert clean_tier != flagged_tier
    assert round(clean_bd["raw_score"] - flagged_bd["raw_score"], 4) == 0.15


# ---- §10 revisit (E10): the tier and the record must agree -----------------
# The tier used to compare the RAW float while the breakdown stored
# round(raw, 4), so a claim could be persisted with a raw_score that
# contradicted TIER_THRESHOLDS. Binary floating point reaches this from
# ordinary weights; both cases below are measured, not contrived.

def test_a_recorded_score_on_a_threshold_gets_that_threshold_s_tier():
    """0.5*1.0 + 0.35*0.45(capped) - 0.15 is 0.29999999999999993, which
    records as 0.3 -- and TIER_THRESHOLDS says >= 0.3 is LOW. Before the
    round-once fix this claim was recorded at 0.3 and tiered UNVERIFIED.

    This is the ONE input shape in the whole non-ensemble space whose tier
    the fix changes; the sweep that established that is described at the
    rounding site in confidence_scoring.py."""
    claim = Claim(id="C", text="Perhaps.", type="speculative",
                  critic_severity=0.55, assumption_flags=["one"])
    tier, breakdown = score_claim(claim, ensemble_n=0)
    assert breakdown["raw_score"] == 0.3
    assert tier == "LOW", (
        "a claim recorded at exactly a threshold must get that threshold's "
        "tier -- otherwise the persisted artifact contradicts the published "
        "table"
    )


def test_the_tier_reads_the_same_number_the_breakdown_stores():
    """The general invariant, independent of which formula produced the
    score: re-deriving the tier from the RECORDED raw_score must agree with
    the tier that was assigned. Swept over the reachable input space so it
    cannot be satisfied by one lucky case."""
    for grounding in ("grounded", "partial", "ungrounded", None):
        for severity in (i / 20 for i in range(21)):
            for flags in range(3):
                for claim_type in ("factual", "speculative"):
                    for ensemble_n in (0, 3):
                        claim = Claim(id="C", text="t", type=claim_type,
                                      grounding_status=grounding,
                                      critic_severity=severity,
                                      assumption_flags=["x"] * flags)
                        claim.asserted_by_candidates = [1, 2]
                        tier, breakdown = score_claim(claim, ensemble_n=ensemble_n)
                        # The one documented override: an ungrounded factual
                        # claim is UNVERIFIED whatever it scored.
                        if claim_type == "factual" and grounding == "ungrounded":
                            assert tier == "UNVERIFIED"
                            continue
                        expected = "UNVERIFIED"
                        for threshold, name in TIER_THRESHOLDS:
                            if breakdown["raw_score"] >= threshold:
                                expected = name
                                break
                        assert tier == expected, (
                            f"recorded {breakdown['raw_score']} tiered {tier}, "
                            f"but the thresholds say {expected} "
                            f"({claim_type}/{grounding}/sev={severity}/"
                            f"flags={flags}/n={ensemble_n})"
                        )



# ===========================================================================
# ---- ROADMAP_v2 §30 (B7-B10): the three model-supplied inputs -------------
# ===========================================================================
#
# Audit #75. score_claim reads three things a model wrote and used all
# three arithmetically with no check. Every fix below is a LAST RESORT --
# §30's payload boundary rejects each value at the pass that sent it and
# re-asks -- so these tests reach score_claim directly, which is where a
# value that survived the retries, or a claim built by some path that never
# went through Pass 2, actually lands.


def _scored(**kw):
    from core.reasoning.base import Claim

    base = dict(id="c1", text="t", type="factual", entities=[], source_span="")
    ensemble_n = kw.pop("ensemble_n", 0)
    base.update(kw)
    return score_claim(Claim(**base), ensemble_n=ensemble_n)


class TestTheConsistencyNumerator:
    """#75.1. `len(asserted_by_candidates) / ensemble_n` with no dedupe and
    no clamp, against a list claim_extraction.md never said was bounded."""

    @pytest.mark.parametrize("candidates", [[1, 2], [1, 2, 3], [1, 2, 3, 4]])
    @pytest.mark.parametrize("severity, warning", [
        (0.2, None), (1.4, 1.4), ("NaN", "not a number"),
    ])
    def test_critic_warning_uses_severity_not_agreement(self, candidates, severity, warning):
        _, details = _scored(grounding_status="grounded", critic_severity=severity,
                             asserted_by_candidates=candidates, ensemble_n=3)
        if warning is None:
            assert "out_of_range_critic_severity" not in details
        else:
            assert details["out_of_range_critic_severity"] == warning
        assert details["consistency_score"] == min(1.0, round(len(candidates) / 3, 4))
        if len(candidates) > 3:
            assert details["consistency_reported"] == round(4 / 3, 4)
        else:
            assert "consistency_reported" not in details

    def test_a_repeated_candidate_number_does_not_become_a_BONUS(self):
        """Driven before the fix: [1, 2, 3, 3] gave consistency 1.3333, so
        E8's penalty, 0.15 * (1.0 - 1.3333), was NEGATIVE and was
        SUBTRACTED -- raw 0.825 against 0.775 for the same claim asserted
        unanimously. A MEDIUM claim scored HIGH off a duplicate. There is no
        penalty since §90, and the consistency still reads 1.0."""
        _, unanimous = _scored(grounding_status="grounded", critic_severity=0.2143,
                               asserted_by_candidates=[1, 2, 3], ensemble_n=3)
        _, repeated = _scored(grounding_status="grounded", critic_severity=0.2143,
                              asserted_by_candidates=[1, 2, 3, 3], ensemble_n=3)

        assert repeated["consistency_score"] == 1.0
        assert repeated["contested"] is False
        assert repeated["raw_score"] == unanimous["raw_score"], (
            "a repeat is a repeat -- it cannot make a claim score better "
            "than the same claim asserted by every candidate once"
        )
        assert "consistency_reported" not in repeated, (
            "the DEDUPE resolved this one, so there was nothing left to "
            "clamp. Recording a clamp here would mean the numerator "
            "reached the clamp still holding a duplicate"
        )

    def test_a_repeat_BELOW_the_denominator_still_counts_once(self):
        """The dedupe on its own, with no help from the clamp.

        Found by mutation: `len(set(...))` -> `len(...)` survived, because
        the [1, 2, 3, 3] case above is 4/3 without dedupe and the clamp
        pulls that back to exactly the deduped answer. Two guards
        overlapping on one input, so the test could not tell which was
        working.

        [1, 1] out of 3 is 1/3 deduped and 2/3 raw -- a claim ONE candidate
        asserted twice, reading as two candidates agreeing. Under E8 that was
        half the penalty it earned; under §90 it is a contested claim that
        escapes routing, since 2/3 is above half."""
        _, repeated = _scored(grounding_status="grounded",
                              asserted_by_candidates=[1, 1], ensemble_n=3)
        _, once = _scored(grounding_status="grounded",
                          asserted_by_candidates=[1], ensemble_n=3)

        assert repeated["consistency_score"] == once["consistency_score"] == round(1 / 3, 4)
        assert repeated["contested"] is True
        assert "consistency_reported" not in repeated, (
            "1/3 is not above the denominator, so nothing was clamped -- "
            "the dedupe is what handled it"
        )

    def test_an_out_of_range_candidate_number_is_clamped(self):
        _, breakdown = _scored(grounding_status="grounded", critic_severity=0.2143,
                               asserted_by_candidates=[1, 2, 3, 4], ensemble_n=3)
        assert breakdown["consistency_score"] == 1.0
        assert breakdown["contested"] is False

    def test_the_clamp_keeps_the_number_it_clamped(self):
        """The share is restored by clamping; the EVIDENCE that Pass 2
        misread the candidate labelling would be destroyed by clamping
        silently. Both are wanted, so the unclamped value is recorded."""
        _, breakdown = _scored(grounding_status="grounded",
                               asserted_by_candidates=[1, 2, 3, 4], ensemble_n=3)
        assert breakdown["consistency_reported"] == round(4 / 3, 4)

    def test_a_well_formed_numerator_records_no_clamp(self):
        """THE CONTROL. A breakdown that always carried the key would make
        the trace line above fire on every ensemble run."""
        _, breakdown = _scored(grounding_status="grounded",
                               asserted_by_candidates=[1, 2], ensemble_n=3)
        assert "consistency_reported" not in breakdown

    def test_dissent_still_reads_as_dissent(self):
        """THE CONTROL for the clamp. A clamp that flattened every numerator
        to 1.0 would pass every test above and contest nothing."""
        _, two = _scored(grounding_status="grounded", critic_severity=0.2143,
                         asserted_by_candidates=[1, 2], ensemble_n=3)
        _, one = _scored(grounding_status="grounded", critic_severity=0.2143,
                         asserted_by_candidates=[1], ensemble_n=3)
        assert two["consistency_score"] == round(2 / 3, 4)
        assert one["contested"] is True


class TestAnUnreportedNumeratorIsNotAZeroOne:
    """#75.1b, and the likeliest of the two directions: claim_extraction.md
    scoped the field to claims appearing in more than one candidate, so a
    claim one candidate raised uncontested had it ABSENT -- and
    `len([]) / n` is 0.0, which was E8's MAXIMUM penalty and would be the
    most contested share there is, for a claim that exists because a
    candidate asserted it."""

    def test_an_empty_list_is_not_contested(self):
        _, breakdown = _scored(grounding_status="grounded",
                               asserted_by_candidates=[], ensemble_n=3)
        assert breakdown["contested"] is False
        assert breakdown["consistency_score"] is None, (
            "None means Pass 2 reported nothing; 0.0 would mean no "
            "candidate asserted it, and only one of those is a statement "
            "about the claim"
        )

    def test_it_scores_the_same_as_ensemble_mode_being_off(self):
        _, unreported = _scored(grounding_status="grounded",
                                asserted_by_candidates=[], ensemble_n=3)
        _, no_ensemble = _scored(grounding_status="grounded")
        assert unreported["raw_score"] == no_ensemble["raw_score"]

    def test_a_reported_one_of_three_is_contested(self):
        """THE CONTROL. Treating every numerator as unreported would pass
        both tests above and route nothing."""
        _, breakdown = _scored(grounding_status="grounded",
                               asserted_by_candidates=[1], ensemble_n=3)
        assert breakdown["consistency_score"] == round(1 / 3, 4)
        assert breakdown["contested"] is True

    def test_the_denominator_is_recorded_either_way(self):
        """E12: a stored claim is self-describing on a run where the roster
        shrank. That has to survive B7 -- an unreported numerator still
        happened on a three-candidate run."""
        _, breakdown = _scored(grounding_status="grounded",
                               asserted_by_candidates=[], ensemble_n=3)
        assert breakdown["consistency_denominator"] == 3


class TestTheTwoUnenforcedLiterals:
    """#75.2. base.py types these as Literals, which dataclasses do not
    enforce, and BOTH directions were wrong while neither said anything."""

    def test_the_weights_table_covers_exactly_the_vocabulary(self):
        """A status the vocabulary allows but the weights table omits would
        now KeyError instead of taking a silent 0.0 -- so the two must be
        checked against each other rather than trusted."""
        from core.reasoning.base import GROUNDING_STATUSES

        assert set(GROUNDING_WEIGHTS) - {None} == GROUNDING_STATUSES

    @pytest.mark.parametrize("status", ["Grounded", "GROUNDED", "verified"])
    def test_an_unrecognised_status_is_scored_as_ungrounded(self, status):
        """It used to take GROUNDING_WEIGHTS' 0.0 default, which is the
        same NUMBER -- but the forced-UNVERIFIED rule compares
        == "ungrounded", so the claim escaped it and landed LOW."""
        tier, breakdown = _scored(grounding_status=status)
        assert tier == "UNVERIFIED"
        assert breakdown["unrecognised_grounding_status"] == status

    def test_the_capital_spelling_no_longer_outscores_the_real_one(self):
        """The sharpest row: a claim the model said it could not source was
        published as merely low-confidence, because of one capital U."""
        capital, _ = _scored(grounding_status="Ungrounded")
        lower, _ = _scored(grounding_status="ungrounded")
        assert capital == lower == "UNVERIFIED"

    def test_a_recognised_status_records_no_coercion(self):
        """THE CONTROL. Coercing everything to ungrounded would pass every
        test above and force every claim in the project to UNVERIFIED."""
        tier, breakdown = _scored(grounding_status="grounded")
        assert tier == "HIGH"
        assert "unrecognised_grounding_status" not in breakdown

    def test_a_claim_that_has_not_been_grounded_yet_is_not_coerced(self):
        """None is in the vocabulary of the weights table on purpose -- it
        means 3a has not run for this claim, which is every non-factual
        claim and every claim before D0 routes."""
        _, breakdown = _scored(grounding_status=None, type="speculative")
        assert "unrecognised_grounding_status" not in breakdown

    def test_an_unrecognised_type_is_scored_on_the_factual_formula(self):
        """`"Factual"` skipped D0's routing to 3a/3b entirely, so the claim
        was never grounded or critiqued -- and was then capped at
        NON_FACTUAL_SCORE_CAP, which is a FLOOR of 0.65 for a claim with no
        evidence at all. It scored MEDIUM where `factual` was forced to
        UNVERIFIED."""
        tier, breakdown = _scored(type="Factual", grounding_status="ungrounded")
        assert tier == "UNVERIFIED"
        assert breakdown["formula"] == "factual"
        assert breakdown["unrecognised_type"] == "Factual"

    @pytest.mark.parametrize("claim_type", ["synthesis", "speculative"])
    def test_a_real_non_factual_type_still_takes_its_own_branch(self, claim_type):
        """THE CONTROL. Scoring everything as factual would pass the test
        above and delete E9 and the cap together."""
        _, breakdown = _scored(type=claim_type, critic_severity=0.0)
        assert breakdown["formula"] == "non_factual"
        assert "unrecognised_type" not in breakdown


class TestTheBreakdownRecordsWhatWasApplied:
    """#78. `if consistency_score is not None:` was true for EVERY claim on
    an ensemble run, so a non-factual claim stored a disagreement_penalty
    that E9 never subtracts -- and a reader recomputing raw_score from the
    stored fields got 0.25 against a stored 0.65."""

    def _recompute(self, breakdown):
        if breakdown["formula"] == "factual":
            value = (GROUNDING_WEIGHT_FACTOR * breakdown["grounding_component"]
                     + CRITIC_WEIGHT_FACTOR * breakdown["critic_component"]
                     - breakdown["assumption_penalty"])
        else:
            value = (breakdown["capped_critic_component"]
                     - breakdown["assumption_penalty"])
        return round(max(0.0, min(1.0, value)), 4)

    @pytest.mark.parametrize("claim_type", ["factual", "synthesis", "speculative"])
    @pytest.mark.parametrize("ensemble_n", [0, 3])
    def test_the_stored_fields_reconstruct_the_stored_raw_score(
            self, claim_type, ensemble_n):
        _, breakdown = _scored(type=claim_type, grounding_status="partial",
                               critic_severity=0.4,
                               assumption_flags=["one"],
                               asserted_by_candidates=[1],
                               ensemble_n=ensemble_n)
        assert self._recompute(breakdown) == breakdown["raw_score"]

    def test_a_non_factual_claim_records_no_contested_flag(self):
        """B10's rule, on §90's field: E9 never asks a speculative claim the
        question, so a `contested` key on it would record a decision that
        was never made -- as `disagreement_penalty: 0.1` once did here."""
        _, breakdown = _scored(type="speculative", critic_severity=0.0,
                               asserted_by_candidates=[1], ensemble_n=3)
        assert "contested" not in breakdown
        assert "disagreement_penalty" not in breakdown

    def test_it_keeps_the_consistency_signal_itself(self):
        """E12's self-describing property, and the field #12 says a future
        router would read. Dropping the pair would be the smaller fix and
        would take the signal with it."""
        _, breakdown = _scored(type="speculative", critic_severity=0.0,
                               asserted_by_candidates=[1], ensemble_n=3)
        assert breakdown["consistency_score"] == round(1 / 3, 4)
        assert breakdown["consistency_denominator"] == 3

    def test_grounding_is_not_recorded_for_a_claim_that_is_never_grounded(self):
        """The other recorded-but-unused field, which predates ensemble
        mode -- #78 asks for both in one change. D0 routes non-factual
        claims past 3a entirely, so `grounding_component: 0.0` described
        nothing; the capped critic term is what the formula used."""
        _, breakdown = _scored(type="speculative", critic_severity=0.0)
        assert "grounding_component" not in breakdown
        assert breakdown["capped_critic_component"] == NON_FACTUAL_SCORE_CAP

    def test_a_factual_claim_records_grounding_and_no_cap(self):
        """THE CONTROL for the swap above."""
        _, breakdown = _scored(grounding_status="grounded")
        assert breakdown["grounding_component"] == 1.0
        assert "capped_critic_component" not in breakdown

    def test_the_breakdown_names_the_branch(self):
        assert _scored(type="factual")[1]["formula"] == "factual"
        assert _scored(type="synthesis")[1]["formula"] == "non_factual"

    def test_no_consistency_fields_at_all_when_ensemble_mode_is_off(self):
        """§10's byte-for-byte regression guard: the non-ensemble formula
        is literally unchanged, and so is what it records."""
        _, breakdown = _scored(grounding_status="grounded")
        for key in ("consistency_score", "consistency_denominator",
                    "contested", "disagreement_penalty"):
            assert key not in breakdown


class TestDisagreementIsRoutedNotScored:
    """ROADMAP_v3 §90 (A85, issue #12). A factual claim asserted by at most
    half the candidates is `contested`, which D1 routes to the 6a/6b loop;
    no share of the candidates changes a score (that half is swept in
    test_dissent_subtracts_nothing_and_grounding_is_not_diluted)."""

    @pytest.mark.parametrize("k, n, contested", [
        (1, 2, True), (2, 2, False),
        (1, 3, True), (2, 3, False), (3, 3, False),
        (1, 4, True), (2, 4, True), (3, 4, False),
        (3, 6, True), (4, 6, False),
    ])
    def test_at_most_half_the_candidates_is_contested(self, k, n, contested):
        """Half exactly is contested: 1 of 2 and 2 of 4 are where E8's
        penalty took a grounded claim from HIGH to MEDIUM. 2 of 3 is not,
        which is the case that never changed a tier."""
        _, breakdown = _scored(grounding_status="grounded",
                               asserted_by_candidates=list(range(1, k + 1)),
                               ensemble_n=n)
        assert breakdown["contested"] is contested

    def test_the_share_is_the_module_s_own_constant(self):
        assert CONTESTED_SHARE == 0.5

    def test_the_claim_e8_sent_to_d2_stays_medium(self):
        """The measured defect. A partially grounded claim scores 0.60
        (MEDIUM); at 1 of 3 E8 took it to 0.50, LOW, into a loop whose
        re-scoring applied the same penalty -- who asserted a claim does
        not change when it is reworded. It keeps its MEDIUM now, and is
        routed for being contested instead."""
        tier, breakdown = _scored(grounding_status="partial",
                                  asserted_by_candidates=[1], ensemble_n=3)
        assert (tier, breakdown["raw_score"]) == ("MEDIUM", 0.6)
        assert tier not in FLAGGED_TIERS
        assert breakdown["contested"] is True

    @pytest.mark.parametrize("claim_type", ["synthesis", "speculative"])
    def test_a_non_factual_claim_is_never_contested(self, claim_type):
        """E9: whether candidates declining to speculate says anything
        about a speculative claim is a judgment never made."""
        claim = Claim(id="c1", text="t", type=claim_type,
                      critic_severity=0.0, asserted_by_candidates=[1])
        run = PipelineRun(user_query="q", claims=[claim])
        run_confidence_tiering(run, ensemble_n=3)
        assert not is_contested(claim)

    def test_an_unrecognised_type_is_asked_on_the_factual_branch(self):
        """B9 coerces it to factual, the conservative end, and being
        checked is the conservative answer here too."""
        _, breakdown = _scored(type="Factual", grounding_status="grounded",
                               asserted_by_candidates=[1], ensemble_n=3)
        assert breakdown["contested"] is True

    def test_ensemble_mode_off_contests_nothing(self):
        _, breakdown = _scored(grounding_status="grounded",
                               asserted_by_candidates=[1])
        assert "contested" not in breakdown

    def test_is_contested_reads_what_pass_5_recorded(self):
        """D1's reader. A claim Pass 5 has not scored is not contested, and
        a truthy value that is not True is not either -- the breakdown is
        persisted and reloaded, and only score_claim writes the key."""
        claim = Claim(id="c1", text="t", type="factual",
                      asserted_by_candidates=[1])
        assert not is_contested(claim)
        claim.score_breakdown = {"contested": "yes"}
        assert not is_contested(claim)
        run = PipelineRun(user_query="q", claims=[claim])
        run_confidence_tiering(run, ensemble_n=3)
        assert is_contested(claim)


class TestPassFourSaysWhatItHadToCorrect:
    """Pass 5 makes no model call, so a value it worked around has nowhere
    else to surface. run.trace is the artifact base.py calls as trustworthy
    as the report -- and silently scoring around a bad value is exactly
    what #75 measured."""

    def _run_with(self, **kw):
        from core.reasoning.base import Claim, PipelineRun

        base = dict(id="c1", text="t", type="factual", entities=[], source_span="")
        ensemble_n = kw.pop("ensemble_n", 0)
        base.update(kw)
        run = PipelineRun(user_query="q", claims=[Claim(**base)])
        run_confidence_tiering(run, ensemble_n=ensemble_n)
        return run

    def test_a_clamped_numerator_is_traced(self):
        run = self._run_with(asserted_by_candidates=[1, 2, 3, 4], ensemble_n=3)
        assert any("clamped to 1.0" in line for line in run.trace)
        assert any("Pass 2 misread the candidate labelling" in line
                   for line in run.trace)

    def test_an_unreported_numerator_is_traced(self):
        run = self._run_with(asserted_by_candidates=[], ensemble_n=3)
        assert any("carries no asserted_by_candidates" in line
                   for line in run.trace)

    def test_an_unrecognised_status_is_traced(self):
        run = self._run_with(grounding_status="Grounded")
        assert any("scored as ungrounded" in line for line in run.trace)

    def test_an_unrecognised_type_is_traced(self):
        run = self._run_with(type="Factual")
        assert any("scored on the factual formula" in line for line in run.trace)

    def test_an_ordinary_claim_traces_nothing(self):
        """THE CONTROL, and the one that matters most here: a Pass 5 that
        logged on every claim would make the four lines above worthless
        precisely when a run has hundreds of claims."""
        run = self._run_with(grounding_status="grounded",
                             asserted_by_candidates=[1, 2, 3], ensemble_n=3)
        assert run.trace == []


# ===========================================================================
# ---- §45 (SQ3): what a grounding is worth ---------------------------------
# ===========================================================================


def _scored_source(authority, similarity):
    return {"url": "https://example.com/p", "authority_score": authority,
            "similarity_score": similarity, "similarity_method": "llm"}


def _factual(sources=(), status="grounded", severity=0.0, flags=()):
    claim = Claim(id="c001", text="A factual claim.", type="factual")
    claim.grounding_status = status
    claim.grounding_sources = list(sources)
    claim.critic_severity = severity
    claim.assumption_flags = list(flags)
    return claim


class TestTheFormulaIsUnchangedWhenNothingScoredSources:
    """SQ3's load-bearing promise. `sources_scored=False` -- every caller
    that predates §45, every §20 correction, every hand-built claim -- must
    reproduce the pre-§45 arithmetic exactly, or the regression guard the
    rest of this file provides is measuring a different function."""

    def test_a_grounded_claim_scores_exactly_what_it_always_did(self):
        tier, breakdown = score_claim(_factual())
        assert breakdown["raw_score"] == round(
            GROUNDING_WEIGHT_FACTOR + CRITIC_WEIGHT_FACTOR, 4)
        assert tier == "HIGH"

    def test_sources_present_but_unscored_change_nothing(self):
        """An empty list is ambiguous and so is a populated one: only the
        caller knows whether a scoring stage ran."""
        tier, breakdown = score_claim(
            _factual(sources=[_scored_source(0.1, 0.1)]))
        assert breakdown["raw_score"] == round(
            GROUNDING_WEIGHT_FACTOR + CRITIC_WEIGHT_FACTOR, 4)
        assert tier == "HIGH"

    def test_no_source_quality_keys_appear_in_the_breakdown(self):
        """B10: a field that did nothing must not be present. A reader
        recomputing from the breakdown would otherwise subtract a
        multiplier that was never applied."""
        _, breakdown = score_claim(_factual())
        for key in ("source_quality", "source_quality_multiplier",
                    "grounding_weight", "source_count"):
            assert key not in breakdown


class TestSourceQualityScalesTheGrounding:

    def test_a_strong_source_reproduces_the_pre_45_score(self):
        """The promise stated the other way round: a claim grounded in a
        peer-reviewed publisher that plainly says it is worth exactly what
        every grounded claim used to be worth."""
        claim = _factual(sources=[_scored_source(AUTHORITY_FULL_CREDIT, 1.0)])
        tier, breakdown = score_claim(claim, sources_scored=True)
        assert breakdown["raw_score"] == round(
            GROUNDING_WEIGHT_FACTOR + CRITIC_WEIGHT_FACTOR, 4)
        assert tier == "HIGH"

    def test_authority_above_the_reference_does_not_buy_more(self):
        """Capped, not allowed to compensate for weak relevance: a
        government site that does not discuss the claim is still not
        evidence for it."""
        strong = score_claim(_factual(sources=[_scored_source(1.0, 1.0)]),
                             sources_scored=True)[1]["raw_score"]
        reference = score_claim(
            _factual(sources=[_scored_source(AUTHORITY_FULL_CREDIT, 1.0)]),
            sources_scored=True)[1]["raw_score"]
        assert strong == reference

    def test_a_weak_source_costs_the_claim_its_tier(self):
        """The measured case that started §45: a Pinterest pin carrying
        similarity 1.0 on a Nobel Prize claim."""
        pin = _factual(sources=[_scored_source(0.10, 1.0)])
        tier, breakdown = score_claim(pin, sources_scored=True)
        assert breakdown["source_quality_multiplier"] == SOURCE_QUALITY_FLOOR
        assert tier == "LOW"

    def test_a_perfectly_authoritative_but_irrelevant_source_scores_low(self):
        """A product, not an average. Multiplication is the only shape
        that says an authoritative source which does not discuss the claim
        is worth nothing."""
        tier, _ = score_claim(_factual(sources=[_scored_source(0.9, 0.05)]),
                              sources_scored=True)
        assert tier == "LOW"

    def test_the_best_source_carries_the_claim(self):
        """MAX across sources. A claim cited to one primary source and
        three blogs is grounded in the primary source."""
        claim = _factual(sources=[_scored_source(0.15, 0.9),
                                  _scored_source(0.9, 1.0),
                                  _scored_source(0.25, 0.4)])
        _, breakdown = score_claim(claim, sources_scored=True)
        assert breakdown["source_quality_multiplier"] == 1.0

    def test_a_preprint_alone_does_not_make_a_claim_high(self):
        """arXiv is not peer reviewed, and §45 says so in the one place it
        changes an outcome. This is the behaviour a reader of a report is
        entitled to rely on."""
        from core.reasoning.source_scoring import classify_domain

        _, authority = classify_domain("https://arxiv.org/abs/2005.14165")
        tier, _ = score_claim(_factual(sources=[_scored_source(authority, 1.0)]),
                              sources_scored=True)
        assert tier == "MEDIUM"

    def test_the_floor_stops_short_of_zero(self):
        """A weak-but-real grounding still outscores one nothing
        supports, and the forced-UNVERIFIED rule handles the latter."""
        weak = score_claim(_factual(sources=[_scored_source(0.0, 0.0)]),
                           sources_scored=True)[1]
        assert weak["grounding_component"] == SOURCE_QUALITY_FLOOR
        ungrounded = score_claim(_factual(status="ungrounded"),
                                 sources_scored=True)[1]
        assert ungrounded["grounding_component"] == 0.0

    def test_partial_status_and_source_quality_compose(self):
        """The weight and the multiplier are separate facts and both are
        recorded, so the breakdown can be recomputed."""
        claim = _factual(sources=[_scored_source(0.9, 1.0)], status="partial")
        _, breakdown = score_claim(claim, sources_scored=True)
        assert breakdown["grounding_weight"] == GROUNDING_WEIGHTS["partial"]
        assert breakdown["grounding_component"] == pytest.approx(
            GROUNDING_WEIGHTS["partial"]
            * breakdown["source_quality_multiplier"])


class TestTheFloorIsNotOnAThresholdBoundary:
    """The first draft used 0.4, and 0.5*0.4 + 0.35 is exactly 0.55 --
    the MEDIUM threshold -- so the floor guaranteed MEDIUM for every
    grounded claim however bad its sources were. A floor that makes the
    worst case indistinguishable from the ordinary one is not a floor."""

    def test_the_worst_possible_grounding_is_flagged(self):
        tier, _ = score_claim(_factual(sources=[_scored_source(0.0, 0.0)]),
                              sources_scored=True)
        assert tier in FLAGGED_TIERS

    def test_the_tier_still_discriminates_across_the_domain_table(self):
        """Swept, because the failure this catches is a table that has
        collapsed rather than any single wrong value."""
        import config

        tiers = set()
        for authority in config.DOMAIN_AUTHORITY_CLASSES.values():
            tier, _ = score_claim(
                _factual(sources=[_scored_source(authority, 1.0)]),
                sources_scored=True)
            tiers.add(tier)
        assert {"HIGH", "MEDIUM", "LOW"} <= tiers, (
            f"source quality no longer separates the domain table: {tiers}")


class TestMalformedSourcesCannotBreakTiering:
    """Pass 5 makes no model call, so a value it had to work around has
    nowhere else to surface -- and it must never raise."""

    @pytest.mark.parametrize("sources", [
        "not a list",
        ["not a dict"],
        [{"url": "u"}],
        [{"authority_score": "high", "similarity_score": 0.9}],
        [{"authority_score": True, "similarity_score": True}],
        [{"authority_score": None, "similarity_score": None}],
    ])
    def test_an_unusable_source_scores_as_no_source(self, sources):
        claim = _factual(sources=sources) if isinstance(sources, list) else _factual()
        if not isinstance(sources, list):
            claim.grounding_sources = sources
        tier, breakdown = score_claim(claim, sources_scored=True)
        assert breakdown["source_quality"] == 0.0
        assert tier in FLAGGED_TIERS

    def test_out_of_range_values_are_clamped_rather_than_trusted(self):
        claim = _factual(sources=[_scored_source(9.0, 9.0)])
        _, breakdown = score_claim(claim, sources_scored=True)
        assert breakdown["source_quality"] == 1.0


# ===========================================================================
# ---- §45 (SQ6): the scoring knobs -----------------------------------------
# ===========================================================================


class TestTheScoringSectionsResolve:
    """WHAT WOULD MAKE THESE VACUOUS: asserting a value round-trips
    through a dict. What can actually be wrong is the POLICY -- these two
    sections warn and fall back where compaction raises, and that
    difference is an amendment argued in §45, not an oversight."""

    def _settings(self, monkeypatch, payload):
        from core import config_loader

        monkeypatch.setattr(config_loader, "get_settings", lambda: payload)

    def test_the_defaults_are_the_modules_own_constants(self):
        from core.config_loader import effective_confidence
        from core.reasoning import confidence_scoring as cs

        values = effective_confidence()
        assert values["grounding_weight_factor"] == cs.GROUNDING_WEIGHT_FACTOR
        assert values["source_quality_floor"] == cs.SOURCE_QUALITY_FLOOR
        assert values["tier_thresholds"]["HIGH"] == 0.8

    def test_a_supplied_weight_wins(self, monkeypatch):
        from core.config_loader import effective_confidence

        self._settings(monkeypatch,
                       {"confidence": {"critic_weight_factor": 0.2}})
        assert effective_confidence()["critic_weight_factor"] == 0.2

    def test_an_out_of_range_weight_falls_back_and_warns(self, monkeypatch, caplog):
        """effective_compaction RAISES on an incoherent value because a bad
        trigger burns model calls on every turn. A bad scoring weight costs
        the shape of one number in one report, and refusing to start a
        ten-pass run over it is the worse failure."""
        from core.config_loader import effective_confidence
        from core.reasoning import confidence_scoring as cs

        self._settings(monkeypatch,
                       {"confidence": {"critic_weight_factor": 7.0}})
        with caplog.at_level("WARNING"):
            values = effective_confidence(warn=True)
        assert values["critic_weight_factor"] == cs.CRITIC_WEIGHT_FACTOR
        assert "critic_weight_factor" in caplog.text

    def test_full_credit_is_never_zero(self, monkeypatch, caplog):
        """Pass 5 divides by it. The sweep already refused to try a 0; a
        settings file could still set one, and the run failed in the one
        stage that has nothing to ask again."""
        from core.config_loader import effective_confidence
        from core.reasoning import confidence_scoring as cs

        self._settings(monkeypatch,
                       {"confidence": {"authority_full_credit": 0.0}})
        with caplog.at_level("WARNING"):
            values = effective_confidence(warn=True)
        assert values["authority_full_credit"] == cs.AUTHORITY_FULL_CREDIT
        assert "authority_full_credit" in caplog.text
        self._settings(monkeypatch,
                       {"confidence": {"authority_full_credit": 1.0}})
        assert effective_confidence()["authority_full_credit"] == 1.0

    def test_one_bad_key_does_not_discard_the_good_ones_beside_it(
            self, monkeypatch):
        """A user retuning six numbers and fat-fingering the seventh should
        get six retuned numbers and one sentence, not none of them."""
        from core.config_loader import effective_confidence

        self._settings(monkeypatch, {"confidence": {
            "critic_weight_factor": 0.2, "source_quality_floor": "oops"}})
        values = effective_confidence()
        assert values["critic_weight_factor"] == 0.2
        assert values["source_quality_floor"] == 0.25

    def test_a_boolean_is_not_a_weight(self, monkeypatch):
        from core.config_loader import effective_confidence

        self._settings(monkeypatch, {"confidence": {"critic_weight_factor": True}})
        assert effective_confidence()["critic_weight_factor"] == 0.35

    def test_grounding_weights_merge_by_status(self, monkeypatch):
        from core.config_loader import effective_confidence

        self._settings(monkeypatch,
                       {"confidence": {"grounding_weights": {"partial": 0.8}}})
        weights = effective_confidence()["grounding_weights"]
        assert weights["partial"] == 0.8
        assert weights["grounded"] == 1.0, "an unlisted status kept its default"

    def test_an_unknown_grounding_status_is_ignored_and_warned(
            self, monkeypatch, caplog):
        from core.config_loader import effective_confidence

        self._settings(monkeypatch, {
            "confidence": {"grounding_weights": {"Grounded": 0.9}}})
        with caplog.at_level("WARNING"):
            weights = effective_confidence(warn=True)["grounding_weights"]
        assert "Grounded" not in weights
        assert "unknown status" in caplog.text

    def test_tier_thresholds_must_stay_ordered(self, monkeypatch, caplog):
        """Out of order, a tier becomes unreachable and a published tier
        stops matching the table that defines it. The WHOLE table falls
        back, unlike the scalars -- these three are only meaningful
        together."""
        from core.config_loader import effective_confidence

        self._settings(monkeypatch, {
            "confidence": {"tier_thresholds": {"HIGH": 0.2, "LOW": 0.9}}})
        with caplog.at_level("WARNING"):
            thresholds = effective_confidence(warn=True)["tier_thresholds"]
        assert thresholds == {"HIGH": 0.8, "MEDIUM": 0.55, "LOW": 0.3}
        assert "descend" in caplog.text

    def test_an_ordered_threshold_change_is_accepted(self, monkeypatch):
        from core.config_loader import effective_confidence

        self._settings(monkeypatch, {
            "confidence": {"tier_thresholds": {"HIGH": 0.9}}})
        assert effective_confidence()["tier_thresholds"]["HIGH"] == 0.9

    def test_domain_overrides_are_normalised_and_filtered(self, monkeypatch):
        from core.config_loader import effective_source_scoring

        self._settings(monkeypatch, {"source_scoring": {"domain_overrides": {
            ".Example.GOV.AU": 0.9, "bad.com": "high", "worse.com": 3}}})
        overrides = effective_source_scoring()["domain_overrides"]
        assert overrides == {"example.gov.au": 0.9}

    def test_a_similarity_band_must_not_invert(self, monkeypatch, caplog):
        from core.config_loader import effective_source_scoring

        self._settings(monkeypatch, {"source_scoring": {
            "similarity_floor": 0.9, "similarity_ceiling": 0.1}})
        with caplog.at_level("WARNING"):
            values = effective_source_scoring(warn=True)
        assert values["similarity_floor"] is None
        assert values["similarity_ceiling"] is None

    def test_an_unset_band_means_use_the_per_model_table(self):
        from core.config_loader import effective_source_scoring

        values = effective_source_scoring()
        assert values["similarity_floor"] is None

    def test_an_unknown_key_in_either_section_still_raises(self, tmp_path):
        """A schema question, not a range one. §14's loud-rejection rule is
        what makes adding a setting a deliberate act, and §45 does not
        soften it."""

        from core import config_loader

        for section in ("confidence", "source_scoring"):
            with pytest.raises(ValueError, match=f"unknown {section} key"):
                config_loader._validate_settings(
                    {section: {"no_such_knob": 1}}, str(tmp_path / "s.json"))

    def test_the_retired_penalty_key_still_loads(self, tmp_path):
        """§90 retired the penalty and KEPT the key, as E4 kept
        `ensemble_n`: unknown keys raise, so dropping it would stop every
        settings.json that sets it from loading."""
        from core import config_loader

        config_loader._validate_settings(
            {"confidence": {"disagreement_penalty_factor": 0.15}},
            str(tmp_path / "s.json"))

    def test_the_retired_penalty_key_warns_and_does_nothing(
            self, monkeypatch, caplog):
        from core.config_loader import effective_confidence

        self._settings(monkeypatch, {"confidence": {
            "disagreement_penalty_factor": 0.4, "critic_weight_factor": 0.2}})
        with caplog.at_level("WARNING"):
            values = effective_confidence(warn=True)
        assert "Ignoring confidence.disagreement_penalty_factor" in caplog.text
        assert "disagreement_penalty_factor" not in values
        assert values["critic_weight_factor"] == 0.2, (
            "the retired key must not take the section down with it")

    def test_no_retirement_warning_when_the_key_is_absent(
            self, monkeypatch, caplog):
        """THE CONTROL: a warning on every run would teach users to ignore
        it."""
        from core.config_loader import effective_confidence

        self._settings(monkeypatch, {"confidence": {"critic_weight_factor": 0.2}})
        with caplog.at_level("WARNING"):
            effective_confidence(warn=True)
        assert "disagreement_penalty_factor" not in caplog.text


class TestTheResolvedWeightsReachTheFormula:
    """The half that can silently not exist: a resolver nobody reads is a
    settings section that does nothing."""

    def test_score_claim_uses_a_supplied_threshold_table(self):
        weights = default_weights()
        weights["tier_thresholds"] = {"HIGH": 0.5, "MEDIUM": 0.3, "LOW": 0.1}
        claim = _factual(severity=0.5)
        assert score_claim(claim)[0] == "MEDIUM"
        assert score_claim(claim, weights=weights)[0] == "HIGH"

    def test_score_claim_uses_a_supplied_weight_factor(self):
        weights = default_weights()
        weights["critic_weight_factor"] = 0.0
        _, breakdown = score_claim(_factual(), weights=weights)
        assert breakdown["raw_score"] == GROUNDING_WEIGHT_FACTOR

    def test_a_supplied_source_quality_floor_is_applied(self):
        weights = default_weights()
        weights["source_quality_floor"] = 0.9
        claim = _factual(sources=[_scored_source(0.1, 0.1)])
        _, breakdown = score_claim(claim, sources_scored=True, weights=weights)
        assert breakdown["source_quality_multiplier"] == 0.9

    def test_a_threshold_table_in_any_order_still_tiers_highest_first(self):
        """Sorted at use, so a caller passing one by hand cannot make a
        tier unreachable by writing its keys in the wrong order."""
        weights = default_weights()
        weights["tier_thresholds"] = {"LOW": 0.3, "HIGH": 0.8, "MEDIUM": 0.55}
        assert score_claim(_factual(), weights=weights)[0] == "HIGH"

    def test_omitting_the_weights_reproduces_the_defaults_exactly(self):
        claim = _factual(severity=0.3, flags=["a flag"])
        assert score_claim(claim) == score_claim(claim, weights=default_weights())


class TestASeverityOutsideItsRange:
    """The boundary asks again; a claim built another way is scored at the
    nearest end and its breakdown says what arrived."""

    @pytest.mark.parametrize("severity, as_if", [(-5.0, 0.0), (8, 1.0)])
    def test_it_scores_as_the_nearest_end(self, severity, as_if):
        from core.reasoning.base import Claim
        from core.reasoning.confidence_scoring import score_claim

        def _scored(value):
            claim = Claim(id="c1", text="t", type="factual")
            claim.grounding_status, claim.critic_severity = "partial", value
            return score_claim(claim)

        tier, breakdown = _scored(severity)
        assert breakdown.pop("out_of_range_critic_severity") == severity
        assert (tier, breakdown) == _scored(as_if)
