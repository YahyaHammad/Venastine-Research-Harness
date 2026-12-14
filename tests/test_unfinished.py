"""ROADMAP_v4 §157 (UR1-UR5): whether a finished run's report shipped
unfinished -- a coverage gap open, or more than 10% of its factual claims
left UNVERIFIED with at least three of them -- read from the stored run,
and the one line the study results show under the pipeline arm."""
from __future__ import annotations

import json

import pytest

from core.reasoning import study, study_grading, unfinished
from core.reasoning.base import Claim, PipelineRun
from core.reasoning.confidence_scoring import build_coverage_gap_entries
from tests.test_planted_sources import Store, store  # noqa: F401  (fixture)


def _claims(factual_unverified=0, factual_other=0, other_unverified=0):
    made = []
    for n in range(factual_unverified):
        made.append({"id": f"u{n}", "type": "factual", "confidence_tier": "UNVERIFIED"})
    for n in range(factual_other):
        made.append({"id": f"f{n}", "type": "factual", "confidence_tier": "HIGH"})
    for n in range(other_unverified):
        made.append({"id": f"s{n}", "type": "speculative", "confidence_tier": "UNVERIFIED"})
    return made


def _record(claims=(), gaps=()):
    return {"claims": list(claims), "coverage_gaps": list(gaps)}


# ---------------------------------------------------------------------------
# ---- The cutoff (UR1, UR2) ------------------------------------------------
# ---------------------------------------------------------------------------

class TestTheCutoff:

    @pytest.mark.parametrize("unverified, others, over", [
        (3, 26, True),    # 3 of 29: over 10%, and three
        (3, 27, False),   # 3 of 30: exactly 10% is not over it
        (2, 0, False),    # every factual claim, but only two
        (1, 0, False),    # one unverified claim never counts by itself
        (4, 30, True),    # 4 of 34
        (5, 100, False),  # a handful in a long report
        (0, 0, False),    # no factual claims at all
    ])
    def test_over_ten_percent_and_at_least_three(self, unverified, others, over):
        finish = unfinished.assess(_record(_claims(unverified, others)))
        assert finish.over_cutoff is over
        assert finish.unfinished is over

    def test_only_factual_claims_count(self):
        finish = unfinished.assess(_record(_claims(0, 10, other_unverified=9)))
        assert (finish.factual, finish.unverified) == (10, 0)
        assert not finish.unfinished

    @pytest.mark.parametrize("tier", ["LOW", "UNVERIFIED_COVERAGE", None, "unverified"])
    def test_only_the_unverified_tier_counts(self, tier):
        claims = [{"type": "factual", "confidence_tier": tier}] * 5
        assert unfinished.assess(_record(claims)).unverified == 0

    def test_a_coverage_gap_makes_it_unfinished_alone(self):
        gaps = build_coverage_gap_entries({"gaps": ["No source after 2019."]})
        finish = unfinished.assess(_record(_claims(0, 20), gaps))
        assert finish.gaps == 1 and not finish.over_cutoff and finish.unfinished

    def test_the_share(self):
        assert unfinished.assess(_record(_claims(1, 3))).share == 0.25
        assert unfinished.assess(_record()).share is None

    def test_the_constants_are_the_owners(self):
        assert (unfinished.SHARE, unfinished.AT_LEAST) == (0.10, 3)


# ---------------------------------------------------------------------------
# ---- Reading a stored run (UR3) -------------------------------------------
# ---------------------------------------------------------------------------

def _live_run(unverified=3, others=1, gaps=()):
    run = PipelineRun(user_query="Why?")
    run.claims = [Claim(id=f"u{n}", text="t", type="factual") for n in range(unverified)]
    for claim in run.claims:
        claim.confidence_tier = "UNVERIFIED"
    run.claims += [Claim(id=f"h{n}", text="t", type="factual") for n in range(others)]
    for claim in run.claims[unverified:]:
        claim.confidence_tier = "HIGH"
    run.coverage_gaps = build_coverage_gap_entries({"gaps": list(gaps)})
    return run


class TestReadingARun:

    def test_a_live_run_and_its_stored_form_read_the_same(self):
        run = _live_run(3, 1, ["a gap"])
        # As update_pipeline_run stores them and load_pipeline_run reads them.
        stored = {"claims": json.loads(json.dumps([vars(c) for c in run.claims])),
                  "coverage_gaps": json.loads(json.dumps(run.coverage_gaps))}
        assert unfinished.assess(run) == unfinished.assess(stored)
        assert unfinished.assess(stored) == unfinished.Finish(factual=4, unverified=3, gaps=1)

    @pytest.mark.parametrize("record", [
        {}, {"claims": None, "coverage_gaps": None},
        {"claims": "junk", "coverage_gaps": "a gap"},
        {"claims": ["junk", 7, None], "coverage_gaps": {}},
    ])
    def test_a_record_of_the_wrong_shape_counts_nothing(self, record):
        assert unfinished.assess(record) == unfinished.Finish(0, 0, 0)

    def test_reading_changes_nothing(self):
        record = _record(_claims(3, 1), [{"gap": "g", "tier": "UNVERIFIED_COVERAGE"}])
        before = json.dumps(record, sort_keys=True)
        unfinished.assess(record)
        assert json.dumps(record, sort_keys=True) == before


# ---------------------------------------------------------------------------
# ---- The summary line (UR4) -----------------------------------------------
# ---------------------------------------------------------------------------

class TestTheSummary:

    def test_nothing_to_sum(self):
        assert unfinished.summary([]) is None

    def test_the_counts_and_the_average_share(self):
        finishes = [unfinished.Finish(10, 5, 0),   # over: 50%
                    unfinished.Finish(10, 0, 2),   # a gap
                    unfinished.Finish(10, 4, 1),   # both: 40%
                    unfinished.Finish(10, 1, 0),   # finished: 10%
                    unfinished.Finish(0, 0, 0)]    # no share
        assert unfinished.summary(finishes) == (
            "unfinished reports: 3 of 5 (over 10% of factual claims unverified "
            "and at least 3: 2; a coverage gap open: 2; both: 1); factual claims "
            "left unverified: 25% a run on average.")

    def test_no_share_when_no_run_had_factual_claims(self):
        assert unfinished.summary([unfinished.Finish(0, 0, 0)]) == (
            "unfinished reports: 0 of 1 (over 10% of factual claims unverified "
            "and at least 3: 0; a coverage gap open: 0; both: 0).")


# ---------------------------------------------------------------------------
# ---- In the study results (UR4, UR5) --------------------------------------
# ---------------------------------------------------------------------------

CASES = ("name: trial\narms: [pipeline, agent]\ncases:\n"
         "  - id: a\n    question: Why?\n"
         "  - id: b\n    question: How?\n"
         "  - id: c\n    question: When?\n"
         "  - id: d\n    question: Where?\n    held_out: true\n")


def _study(tmp_path, store, records, skip=()):  # noqa: F811
    path = tmp_path / "cases.yaml"
    path.write_text(CASES, encoding="utf-8")
    st = study.load(path)
    state = study.load_state(st)
    for case in st.cases:
        for arm in st.arms:
            if (case.id, arm) in skip:
                continue
            entry = {"status": "complete",
                     "question_sha256": study.question_digest(case.question)}
            if arm == study.PIPELINE:
                entry["run_id"] = store.add(**records.get(case.id, {}))
            else:
                entry.update(answer="A.", spent=1, budget=2, stop="answered")
            state["cells"][study.cell_key(case.id, arm)] = entry
    study.save_state(st, state)
    return st


def _arm_block(report, arm):
    lines = report.splitlines()
    start = lines.index(f"  {arm}: " + next(
        line.split(f"  {arm}: ", 1)[1] for line in lines if line.startswith(f"  {arm}: ")))
    block = [lines[start]]
    for line in lines[start + 1:]:
        if not line.startswith("    "):
            break
        block.append(line)
    return block


class TestInTheResults:

    def test_one_line_under_the_pipeline_arm(self, tmp_path, store):  # noqa: F811
        st = _study(tmp_path, store, {
            "a": {"claims": _claims(3, 1)},
            "b": {"claims": _claims(0, 9), "coverage_gaps": [{"gap": "g"}]},
            "c": {"claims": _claims(1, 9)}})
        report = study_grading.results(st)
        pipeline = _arm_block(report, study.PIPELINE)
        assert ("    unfinished reports: 2 of 3 (over 10% of factual claims unverified "
                "and at least 3: 1; a coverage gap open: 1; both: 0); factual claims "
                "left unverified: 28% a run on average.") in pipeline
        assert not any("unfinished" in line for line in _arm_block(report, study.AGENT))

    def test_the_held_out_half_only_with_its_flag(self, tmp_path, store):  # noqa: F811
        st = _study(tmp_path, store, {"d": {"claims": _claims(3, 0)}})
        assert "unfinished reports: 0 of 3" in study_grading.results(st)
        shown = study_grading.results(st, held_out=True)
        assert "unfinished reports: 1 of 1" in shown

    def test_only_completed_cells_are_counted(self, tmp_path, store):  # noqa: F811
        st = _study(tmp_path, store, {"a": {"claims": _claims(3, 0)}},
                    skip={("b", study.PIPELINE), ("c", study.PIPELINE)})
        state = study.load_state(st)
        state["cells"][study.cell_key("b", study.PIPELINE)] = {
            "status": "running", "run_id": store.add(claims=_claims(5, 0)),
            "question_sha256": study.question_digest("How?")}
        study.save_state(st, state)
        assert "unfinished reports: 1 of 1" in study_grading.results(st)

    def test_a_run_gone_from_the_store_is_left_out(self, tmp_path, store):  # noqa: F811
        st = _study(tmp_path, store, {"a": {"claims": _claims(3, 0)}})
        state = study.load_state(st)
        gone = state["cells"][study.cell_key("b", study.PIPELINE)]["run_id"]
        del store.runs[next(k for k in store.runs if str(k) == gone)]
        assert "unfinished reports: 1 of 2" in study_grading.results(st)

    def test_the_results_store_nothing(self, tmp_path, store):  # noqa: F811
        st = _study(tmp_path, store, {"a": {"claims": _claims(3, 0)}})
        before = study.state_path(st).read_bytes()
        snapshot = json.dumps({str(k): v for k, v in store.runs.items()}, default=str, sort_keys=True)
        study_grading.results(st)
        assert study.state_path(st).read_bytes() == before
        assert json.dumps({str(k): v for k, v in store.runs.items()},
                          default=str, sort_keys=True) == snapshot


def test_the_module_says_what_it_exports():
    assert sorted(unfinished.__all__) == sorted(
        name for name in vars(unfinished)
        if not name.startswith("_") and name not in {"annotations", "dataclass"})
