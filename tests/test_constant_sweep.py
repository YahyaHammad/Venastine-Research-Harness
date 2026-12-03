"""ROADMAP_v3 §115 (ME2): the confidence constants, each moved alone over
stored runs, and the published tiers that change.

Every stored claim here is scored by Pass 5's own `score_claim` before it is
stored, as the pipeline stores it, so a test's expected numbers are the
formula's and not a second copy of it.
"""

from types import SimpleNamespace
from unittest.mock import Mock
from uuid import UUID

import pytest

from core.reasoning import confidence_scoring, constant_sweep, pipeline_storage
from core.reasoning.base import Claim
from core.reasoning.run_variance import ComparisonError

ONE_RUN = "1 run, "


def _claim(identifier="c001", *, type="factual", status="grounded",
           severity=0.0, flags=0, sources=None, scored=False, weights=None):
    """A claim scored as Pass 5 scores it, stored as `vars(claim)`."""
    claim = Claim(id=identifier, text=f"claim {identifier}", type=type,
                  grounding_status=status, critic_severity=severity,
                  assumption_flags=[f"flag {n}" for n in range(flags)],
                  grounding_sources=sources or [])
    tier, breakdown = confidence_scoring.score_claim(
        claim, sources_scored=scored, weights=weights)
    claim.confidence_tier = tier
    claim.score_breakdown = breakdown
    return dict(vars(claim))


def _attempt(**confidence):
    return {"kind": "start", "settings": {"confidence": confidence}}


def _run(number, claims, *, settings=None, status="complete"):
    return {"id": UUID(int=number), "user_query": "A question",
            "status": status, "claims": claims,
            "settings_history": [] if settings is None else settings}


def _stored(monkeypatch, *runs):
    """The runs as the store would give them: by the number a test names
    them with, and by the id `completed_run_ids` lists."""
    by_id = {}
    for index, run in enumerate(runs):
        by_id[str(index + 1)] = by_id[str(run["id"])] = run
    monkeypatch.setattr(constant_sweep, "stored_run", by_id.__getitem__)
    monkeypatch.setattr(pipeline_storage, "completed_run_ids",
                        lambda: [run["id"] for run in runs])


def _lines(report, name):
    """The six step lines under one constant's heading."""
    lines = report.splitlines()
    start = next(i for i, line in enumerate(lines) if line.startswith(f"{name}  ("))
    return lines[start], [line.strip() for line in lines[start + 1:start + 7]]


# A grounded factual claim with no source scoring: 0.5 + 0.35 * 0.2 = 0.57,
# MEDIUM by 0.02 under the shipped thresholds.
def _just_medium(identifier="c001", **kwargs):
    return _claim(identifier, severity=0.8, **kwargs)


class TestTheFormulaIsPassFivesOwn:

    def test_a_threshold_step_that_passes_a_claim_lowers_it(self, monkeypatch):
        stored = _just_medium()
        assert stored["confidence_tier"] == "MEDIUM"
        _stored(monkeypatch, _run(1, [stored], settings=[_attempt()]))
        report = constant_sweep.sweep(["1"])
        heading, steps = _lines(report, "tier_thresholds.MEDIUM")
        assert heading == "tier_thresholds.MEDIUM  (recorded 0.55)"
        assert steps[2] == "-0.05  0 of 1 (0.0%)  0 up, 0 down, 0 across the flag line"
        assert steps[3] == "+0.05  1 of 1 (100.0%)  0 up, 1 down, 1 across the flag line"

    def test_a_weight_moves_the_score_the_formula_says(self, monkeypatch):
        """0.5 + w * 0.2 stays at or above 0.55 down to w = 0.25, and falls
        below it at w = 0.20."""
        _stored(monkeypatch, _run(1, [_just_medium()], settings=[_attempt()]))
        _heading, steps = _lines(constant_sweep.sweep(["1"]), "critic_weight_factor")
        changed = [line.split()[1] for line in steps]
        assert changed == ["1", "0", "0", "0", "0", "0"]

    def test_the_non_factual_cap_raises_a_capped_claim(self, monkeypatch):
        """min(1.0, 0.65) - 0.15 = 0.50 is LOW; a cap of 0.70 makes it 0.55."""
        stored = _claim(type="speculative", severity=0.0, flags=1)
        assert stored["confidence_tier"] == "LOW"
        _stored(monkeypatch, _run(1, [stored], settings=[_attempt()]))
        _heading, steps = _lines(constant_sweep.sweep(["1"]), "non_factual_score_cap")
        assert steps[3] == "+0.05  1 of 1 (100.0%)  1 up, 0 down, 1 across the flag line"

    def test_the_floor_moves_only_a_claim_whose_sources_were_scored(
            self, monkeypatch):
        """One grounded claim with a weak scored source (quality 0.2, floored
        to 0.25: 0.125 + 0.35 = 0.475, LOW) and one never scored (multiplier
        1.0: 0.85, HIGH). At a floor of 0.40 the first is 0.55, MEDIUM."""
        weak = [{"url": "https://example.org/a", "authority_score": 0.85,
                 "similarity_score": 0.2}]
        scored = _claim("c001", sources=weak, scored=True)
        unscored = _claim("c002")
        assert (scored["confidence_tier"], unscored["confidence_tier"]) == ("LOW", "HIGH")
        _stored(monkeypatch, _run(1, [scored, unscored], settings=[_attempt()]))
        _heading, steps = _lines(constant_sweep.sweep(["1"]), "source_quality_floor")
        assert steps[4].startswith("+0.10  0 of 2")
        assert steps[5] == "+0.15  1 of 2 (50.0%)  1 up, 0 down, 1 across the flag line"

    def test_an_ungrounded_factual_claim_never_moves(self, monkeypatch):
        _stored(monkeypatch, _run(1, [_claim(status="ungrounded")],
                                  settings=[_attempt()]))
        report = constant_sweep.sweep(["1"])
        assert "\n  1. " in report
        for name, _path in constant_sweep.CONSTANTS:
            _heading, steps = _lines(report, name)
            assert all(" 0 of 1 " in f" {line} " for line in steps), name


class TestWhatIsLeftOut:

    def test_a_tier_the_review_set_is_not_swept(self, monkeypatch):
        overridden = _just_medium("c002")
        overridden["confidence_tier"] = "HIGH"
        overridden["score_breakdown"]["review_override"] = "HIGH"
        _stored(monkeypatch, _run(1, [_just_medium(), overridden],
                                  settings=[_attempt()]))
        report = constant_sweep.sweep(["1"])
        assert f"{ONE_RUN}1 claim re-scored" in report
        assert "Left out: 1 tier the review set, 0 the stored fields no longer reproduce." in report

    def test_a_tier_the_fields_do_not_give_back_is_not_swept(self, monkeypatch):
        stale = _just_medium("c002")
        stale["confidence_tier"] = "HIGH"
        _stored(monkeypatch, _run(1, [_just_medium(), stale], settings=[_attempt()]))
        assert ("Left out: 0 tiers the review set, 1 the stored fields no "
                "longer reproduce.") in constant_sweep.sweep(["1"])

    def test_nothing_left_to_sweep_is_said(self, monkeypatch):
        stale = _just_medium()
        stale["confidence_tier"] = "HIGH"
        _stored(monkeypatch, _run(1, [stale], settings=[_attempt()]))
        with pytest.raises(ComparisonError, match="nothing to sweep"):
            constant_sweep.sweep(["1"])


class TestTheBaselineIsWhatTheRunRecorded:

    def test_a_run_scored_under_its_own_thresholds_is_read_under_them(
            self, monkeypatch):
        """At MEDIUM 0.6 the 0.57 claim was published LOW. Read at the shipped
        0.55 it would not reproduce, and would be left out."""
        recorded = {"tier_thresholds": {"HIGH": 0.8, "MEDIUM": 0.6, "LOW": 0.3}}
        weights = constant_sweep.recorded_weights(recorded)
        stored = _just_medium(weights=weights)
        assert stored["confidence_tier"] == "LOW"
        _stored(monkeypatch, _run(1, [stored], settings=[_attempt(**recorded)]))
        report = constant_sweep.sweep(["1"])
        assert "Left out" not in report
        heading, steps = _lines(report, "tier_thresholds.MEDIUM")
        assert heading == "tier_thresholds.MEDIUM  (recorded 0.6)"
        assert steps[2] == "-0.05  1 of 1 (100.0%)  1 up, 0 down, 1 across the flag line"

    def test_the_last_attempt_that_recorded_settings_is_the_one(self):
        run = _run(1, [], settings=[
            _attempt(grounding_weight_factor=0.4),
            {"kind": "resume", "settings": {"confidence": {"grounding_weight_factor": 0.45}}},
            {"kind": "resume", "settings": {}},
        ])
        weights, recorded = constant_sweep._baseline(run)
        assert recorded and weights["grounding_weight_factor"] == 0.45

    def test_a_run_with_no_settings_is_read_at_the_shipped_values(
            self, monkeypatch):
        _stored(monkeypatch, _run(1, [_just_medium()]))
        report = constant_sweep.sweep(["1"])
        assert ("1 run recorded no confidence settings and is read at the "
                "shipped values.") in report

    def test_a_snapshot_is_laid_over_the_shipped_values(self):
        weights = constant_sweep.recorded_weights({
            "critic_weight_factor": 0.3, "source_quality_floor": "high",
            "grounding_weights": {"partial": 0.6, "null": 0.25, "unknown": 1.0},
        })
        assert weights["critic_weight_factor"] == 0.3
        assert weights["source_quality_floor"] == confidence_scoring.SOURCE_QUALITY_FLOOR
        assert weights["grounding_weights"] == {
            "grounded": 1.0, "partial": 0.6, "ungrounded": 0.0, None: 0.25}

    def test_runs_that_recorded_different_values_say_so(self, monkeypatch):
        weights = constant_sweep.recorded_weights({"critic_weight_factor": 0.3})
        _stored(monkeypatch,
                _run(1, [_just_medium()], settings=[_attempt()]),
                _run(2, [_just_medium(weights=weights)],
                     settings=[_attempt(critic_weight_factor=0.3)]))
        heading, _steps = _lines(constant_sweep.sweep(["1", "2"]),
                                 "critic_weight_factor")
        assert heading == "critic_weight_factor  (recorded 0.3 (1 run), 0.35 (1 run))"


class TestAStepAUserCouldNotSet:

    @pytest.mark.parametrize("path, step", [
        (("grounding_weight_factor",), 0.55),
        (("assumption_flag_penalty",), -0.2),
        (("authority_full_credit",), -0.85),
        (("tier_thresholds", "MEDIUM"), 0.25),
        (("tier_thresholds", "LOW"), 0.25),
    ])
    def test_is_not_taken(self, path, step):
        assert constant_sweep.moved(confidence_scoring.default_weights(),
                                    path, step) is None

    def test_a_step_is_rounded_and_moves_one_value(self):
        before = confidence_scoring.default_weights()
        after = constant_sweep.moved(before, ("tier_thresholds", "MEDIUM"), 0.05)
        assert after["tier_thresholds"]["MEDIUM"] == 0.6
        assert before["tier_thresholds"]["MEDIUM"] == 0.55
        after["tier_thresholds"].pop("MEDIUM")
        assert after == {**before, "tier_thresholds": {"HIGH": 0.8, "LOW": 0.3}}

    def test_a_step_out_of_range_for_every_run_is_skipped(self, monkeypatch):
        recorded = {"tier_thresholds": {"HIGH": 0.8, "MEDIUM": 0.7, "LOW": 0.3}}
        weights = constant_sweep.recorded_weights(recorded)
        _stored(monkeypatch, _run(1, [_just_medium(weights=weights)],
                                  settings=[_attempt(**recorded)]))
        _heading, steps = _lines(constant_sweep.sweep(["1"]), "tier_thresholds.MEDIUM")
        assert steps[4] == ("+0.10  skipped: the value would leave 0-1 or put "
                            "the tier thresholds out of order")

    def test_a_step_out_of_range_for_one_run_says_how_many(self, monkeypatch):
        recorded = {"tier_thresholds": {"HIGH": 0.8, "MEDIUM": 0.7, "LOW": 0.3}}
        weights = constant_sweep.recorded_weights(recorded)
        _stored(monkeypatch,
                _run(1, [_just_medium()], settings=[_attempt()]),
                _run(2, [_just_medium(weights=weights)],
                     settings=[_attempt(**recorded)]))
        _heading, steps = _lines(constant_sweep.sweep(["1", "2"]),
                                 "tier_thresholds.MEDIUM")
        assert steps[4].startswith("+0.10  1 of 1 (100.0%)")
        assert steps[4].endswith("(1 of 2 runs skipped: out of range)")


class TestWhichRuns:

    def test_no_run_named_reads_every_completed_run(self, monkeypatch):
        _stored(monkeypatch, _run(1, [_just_medium()], settings=[_attempt()]),
                _run(2, [_just_medium()], settings=[_attempt()]))
        assert "2 runs, 2 claims re-scored" in constant_sweep.sweep()

    def test_no_completed_run_is_said(self, monkeypatch):
        monkeypatch.setattr(pipeline_storage, "completed_run_ids", lambda: [])
        with pytest.raises(ComparisonError, match="No completed research runs"):
            constant_sweep.sweep([])

    def test_a_run_named_twice_is_refused(self, monkeypatch):
        _stored(monkeypatch, _run(1, [_just_medium()]))
        monkeypatch.setattr(constant_sweep, "stored_run",
                            lambda _run_id: _run(1, [_just_medium()]))
        with pytest.raises(ComparisonError, match="only once"):
            constant_sweep.sweep(["1", "one"])

    def test_a_run_that_did_not_complete_is_refused(self, monkeypatch):
        _stored(monkeypatch, _run(1, [_just_medium()], status="failed"))
        with pytest.raises(ComparisonError, match="is failed. Select completed"):
            constant_sweep.sweep(["1"])


def test_the_ranking_puts_the_constant_that_moved_most_first(monkeypatch):
    """The 0.57 factual claim moves at -0.05 of the grounding weight and at
    +0.05 of the MEDIUM threshold; the 0.58 speculative claim, which has no
    grounding term, moves only at the threshold. So the threshold has 2 and
    the weight 1, and the weight would win a tie by coming first."""
    speculative = _claim("c002", type="speculative", severity=0.42)
    assert speculative["score_breakdown"]["raw_score"] == 0.58
    _stored(monkeypatch, _run(1, [_just_medium(), speculative],
                              settings=[_attempt()]))
    report = constant_sweep.sweep(["1"])
    ranked = report.split("Ranked by tiers changed at -0.05 and +0.05\n", 1)[1]
    assert [line.split() for line in ranked.splitlines()[:2]] == [
        ["1.", "tier_thresholds.MEDIUM", "2"],
        ["2.", "grounding_weight_factor", "1"]]


def test_every_constant_the_formula_reads_is_swept():
    """A constant added to Pass 5's weights is swept or named here as one
    that is not."""
    weights = confidence_scoring.default_weights()
    swept = {path[0] for _name, path in constant_sweep.CONSTANTS}
    assert set(weights) == swept


@pytest.fixture
def launch(monkeypatch, tmp_path, tmp_path_factory):
    """main() in an empty launch folder with a home of its own beside it, and
    nothing that would touch a database: tests/test_cli.py's `startup`,
    reduced to what the inspection path reaches."""
    import main

    home = tmp_path_factory.mktemp("home")
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(main.config, "WORKSPACE_DIR_EXPLICIT", False)
    monkeypatch.setattr(main, "configure_logging", lambda *a, **k: None)
    monkeypatch.setattr(main, "create_db_and_tables", lambda *a, **k: None)
    monkeypatch.setattr(main, "load_project_config", lambda *a, **k: {})
    return main


class TestBothShells:

    def test_the_cli_prints_the_report(self, launch, monkeypatch, capsys):
        monkeypatch.setattr(constant_sweep, "sweep",
                            lambda run_ids: f"swept {run_ids!r}")
        assert launch.main(["--sweep-constants"]) == 0
        assert launch.main(["--sweep-constants", "a", "b"]) == 0
        assert capsys.readouterr().out.splitlines() == [
            "swept []", "swept ['a', 'b']"]

    def test_the_cli_reports_a_refusal_on_stderr(self, launch, monkeypatch,
                                                 capsys):
        main = launch

        def refuse(_run_ids):
            raise ComparisonError("No completed research runs are stored.")

        monkeypatch.setattr(constant_sweep, "sweep", refuse)
        assert main.main(["--sweep-constants"]) == 1
        assert "No completed research runs" in capsys.readouterr().err

    def test_it_is_research_run_inspection(self):
        import main

        parser = main.build_parser()
        with pytest.raises(SystemExit):
            main.main(["--sweep-constants", "--compare-runs", "a", "b"])
        with pytest.raises(SystemExit):
            main.main(["--sweep-constants", "a", "--mode", "research"])
        assert parser.parse_args([]).sweep_constants is None

    def test_the_tui_writes_the_report(self, monkeypatch):
        from tui.app import _cmd_research

        app = SimpleNamespace(
            _transcript=Mock(), refuse_if_occupied=Mock(return_value=False),
            call_from_thread=lambda fn, *args: fn(*args),
            run_worker=lambda worker, **_kwargs: worker())
        seen = []
        monkeypatch.setattr(constant_sweep, "sweep",
                            lambda run_ids: seen.append(run_ids) or "the report")
        _cmd_research(app, "--sweep")
        _cmd_research(app, "--sweep one two")
        assert seen == [None, ["one", "two"]]
        assert app._transcript.write_system.call_count == 2
        app.refuse_if_occupied.assert_not_called()
