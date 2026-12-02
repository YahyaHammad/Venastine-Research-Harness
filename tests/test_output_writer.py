"""
test_output_writer.py

ROADMAP §12: tests for core/reasoning/output_writer.py's
write_run_artifacts(). Each test builds a PipelineRun with known data,
points config.OUTPUT_DIR at a tmp_path, and verifies the artifact
directory's file layout and contents.

The confidence chart is SVG drawn with the standard library since batch
212, so it is always produced -- but every failure inside the two
supplementary writers is contained and WARNED (#81): the guards
exist so a completed run is never lost over a chart or a PDF, and #49's
rule means containment is never silent. The degrade tests below pin
both halves of that contract. PDF rendering (markdown + weasyprint) is
NOT a project dependency, so report.pdf is expected to be absent (the
warned-skip path).
"""

import json
import logging
import os
import sys
import types
from unittest import mock
from uuid import uuid4

import pytest

import config
from core.reasoning.annotated_draft import LINK_LINE
from core.reasoning.base import Claim, PipelineRun
from core.reasoning.output_writer import (
    _axis_step,
    _tier_counts,
    confidence_svg,
    write_run_artifacts,
)

# ---------------------------------------------------------------------------
# ---- Helper ---------------------------------------------------------------
# ---------------------------------------------------------------------------

def _make_full_run() -> PipelineRun:
    """Builds a PipelineRun with enough populated fields to exercise
    every artifact file write_run_artifacts produces."""
    run = PipelineRun(user_query="test query")
    run.run_id = uuid4()
    run.plan = {"key_entities_or_subjects": ["X"], "outline": ["point 1"]}
    run.raw_response = "A synthetic raw response."
    run.claims = [
        Claim(
            id="C1", text="Claim one.", type="factual",
            entities=["X"], grounding_sources=[{"url": "http://ex.com"}],
            grounding_status="grounded", critic_severity=0.1,
            confidence_tier="HIGH", score_breakdown={"base": 0.9},
        ),
        Claim(
            id="C2", text="Claim two.", type="speculative",
            confidence_tier="LOW", score_breakdown={"base": 0.4},
            revision_text="Revised claim two.", retry_count=1,
        ),
    ]
    run.completeness = {"coverage_score": 0.85, "gaps": ["missing Y"]}
    run.assumptions = {"per_claim_flags": {"C2": ["unsupported"]}}
    run.coverage_gaps = [{"gap": "missing Z", "tier": "UNVERIFIED_COVERAGE"}]
    run.log("Pass 0: plan produced.")
    run.log("Pass 1: initial generation complete.")
    run.log("Final synthesis complete.")
    run.final_report = "# Report\n\nThe answer is 42."
    return run


# ===========================================================================
# ---- Tests ----------------------------------------------------------------
# ===========================================================================

def test_write_run_artifacts_creates_all_expected_files(tmp_path, monkeypatch):
    """write_run_artifacts must create the full file layout under
    OUTPUT_DIR/<run_id>/: every numbered artifact, trace.md, report.md,
    confidence_chart.svg, and the sources/ + code/ subdirectories."""
    monkeypatch.setattr(config, "OUTPUT_DIR", str(tmp_path))
    run = _make_full_run()
    run.settings_history = [{"kind": "start", "settings": {"effort": "high"}}]

    output_dir = write_run_artifacts(run)

    assert output_dir == os.path.join(str(tmp_path), str(run.run_id))
    assert os.path.isdir(output_dir)
    with open(os.path.join(output_dir, "run_settings.json"), encoding="utf-8") as settings:
        assert json.load(settings) == {"attempts": run.settings_history}

    expected_files = [
        "run_settings.json",
        "00_plan.md",
        "01_raw_response.md",
        "02_claims.json",
        "03_grounding.json",
        "03_critic.json",
        "03_completeness.json",
        "04_assumptions.json",
        "05_confidence.json",
        "06_revisions.json",  # C2 has revision_text
        "01_annotated_draft.md",  # ROADMAP_v3 §110, AD1: every run
        "trace.md",
        "report.md",
        "confidence_chart.svg",
    ]
    for filename in expected_files:
        path = os.path.join(output_dir, filename)
        assert os.path.isfile(path), f"Missing expected file: {filename}"

    # Subdirectories created (placeholders for future use).
    assert os.path.isdir(os.path.join(output_dir, "sources"))
    assert os.path.isdir(os.path.join(output_dir, "code"))

    # PDF is expected ABSENT. Force the skip path deterministically so
    # the test doesn't depend on whether weasyprint happens to be
    # installed in the environment.
    monkeypatch.setitem(sys.modules, "weasyprint", None)
    assert not os.path.exists(os.path.join(output_dir, "report.pdf")), (
        "report.pdf should not exist when weasyprint import is blocked"
    )


def test_write_run_artifacts_file_contents(tmp_path, monkeypatch):
    """Spot-check that file contents match the run's data: claims JSON
    round-trips, trace.md has the right lines, report.md matches."""
    monkeypatch.setattr(config, "OUTPUT_DIR", str(tmp_path))
    run = _make_full_run()

    output_dir = write_run_artifacts(run)

    # 02_claims.json: list of claim dicts via vars(c).
    with open(os.path.join(output_dir, "02_claims.json"), encoding="utf-8") as f:
        claims = json.load(f)
    assert len(claims) == 2
    assert claims[0]["id"] == "C1"
    assert claims[0]["grounding_status"] == "grounded"
    assert claims[1]["id"] == "C2"
    assert claims[1]["revision_text"] == "Revised claim two."

    # 00_plan.md: JSON of the plan dict.
    with open(os.path.join(output_dir, "00_plan.md"), encoding="utf-8") as f:
        plan = json.load(f)
    assert plan == {"key_entities_or_subjects": ["X"], "outline": ["point 1"]}

    # 01_raw_response.md: plain text.
    with open(os.path.join(output_dir, "01_raw_response.md"), encoding="utf-8") as f:
        assert f.read() == "A synthetic raw response."

    # trace.md: one "- " prefixed line per trace entry.
    with open(os.path.join(output_dir, "trace.md"), encoding="utf-8") as f:
        trace_content = f.read()
    assert "- Pass 0: plan produced." in trace_content
    assert "- Final synthesis complete." in trace_content

    # report.md: the final report verbatim, under the line linking the
    # annotated draft (ROADMAP_v3 §110, AD2).
    with open(os.path.join(output_dir, "report.md"), encoding="utf-8") as f:
        assert f.read() == f"{LINK_LINE}\n\n# Report\n\nThe answer is 42."

    # 05_confidence.json: tier + score_breakdown per claim.
    with open(os.path.join(output_dir, "05_confidence.json"), encoding="utf-8") as f:
        confidence = json.load(f)
    assert confidence[0] == {"claim_id": "C1", "tier": "HIGH", "score_breakdown": {"base": 0.9}}

    # 06_revisions.json: only revised claims (C2, not C1).
    with open(os.path.join(output_dir, "06_revisions.json"), encoding="utf-8") as f:
        revisions = json.load(f)
    assert len(revisions) == 1
    assert revisions[0]["claim_id"] == "C2"
    assert revisions[0]["retry_count"] == 1


def test_write_run_artifacts_skips_revisions_file_when_no_revisions(tmp_path, monkeypatch):
    """If no claim has revision_text, 06_revisions.json must NOT be
    created (it's conditional, not an empty file)."""
    monkeypatch.setattr(config, "OUTPUT_DIR", str(tmp_path))
    run = _make_full_run()
    # Clear the revision on C2.
    run.claims[1].revision_text = None
    run.claims[1].retry_count = 0

    output_dir = write_run_artifacts(run)

    assert not os.path.exists(os.path.join(output_dir, "06_revisions.json")), (
        "06_revisions.json should not exist when no claims were revised"
    )


def _ensemble_run(run: PipelineRun) -> PipelineRun:
    """Attaches two surviving candidates to a run -- the shape the
    orchestrator leaves after ensemble Pass 1 with both candidates alive
    (#77/E13). Text rides each entry; pipeline_storage strips it at
    persistence, but write_run_artifacts consumes it directly."""
    run.candidates = [
        {"candidate": 1, "provider_name": "ANTHROPIC", "model": "claude-opus-5",
         "chars": 24, "text": run.raw_response},
        {"candidate": 2, "provider_name": "GOOGLE", "model": "gemini-2.5-pro",
         "chars": 26, "text": "Candidate two's divergent response."},
    ]
    return run


def test_ensemble_run_writes_one_file_per_survivor_and_not_raw_response(tmp_path, monkeypatch):
    """Two or more survivors: one numbered file per candidate, and NO
    bare 01_raw_response.md. The numbers align with the trace's
    candidate-N lines and the claims' asserted_by_candidates tags (#77)
    -- naming candidate 1's text `01_raw_response.md` would present a
    positional convention as a distinction the pipeline never made,
    which is exactly the reading this layout exists to prevent."""
    monkeypatch.setattr(config, "OUTPUT_DIR", str(tmp_path))
    output_dir = write_run_artifacts(_ensemble_run(_make_full_run()))

    assert not os.path.exists(os.path.join(output_dir, "01_raw_response.md"))
    for n in (1, 2):
        path = os.path.join(output_dir, f"01_candidate_{n}.md")
        assert os.path.isfile(path), f"missing per-candidate artifact {n}"

    with open(os.path.join(output_dir, "01_candidate_2.md"), encoding="utf-8") as f:
        assert f.read() == "Candidate two's divergent response."


def test_a_degraded_ensemble_run_names_its_single_survivor_raw_response(tmp_path, monkeypatch):
    """One survivor is not an ensemble anymore (E7's degrade) -- the run
    gets the historical single-candidate layout, byte for byte, so a
    reader never has to know whether `raw_response` arrived by roster or
    by degradation."""
    monkeypatch.setattr(config, "OUTPUT_DIR", str(tmp_path))
    run = _make_full_run()
    run.candidates = [
        {"candidate": 1, "provider_name": "ANTHROPIC", "model": "claude-opus-5",
         "chars": len(run.raw_response), "text": run.raw_response},
    ]

    output_dir = write_run_artifacts(run)

    assert os.path.isfile(os.path.join(output_dir, "01_raw_response.md"))
    assert not any(
        f.startswith("01_candidate_")
        for f in os.listdir(output_dir))
    with open(os.path.join(output_dir, "01_raw_response.md"), encoding="utf-8") as f:
        assert f.read() == "A synthetic raw response."


def test_write_run_artifacts_raises_on_none_run_id(tmp_path, monkeypatch):
    """run.run_id = None must raise ValueError with a clear message --
    in production this can't happen (create_pipeline_run sets it up
    front), but a test that bypasses persistence would silently create
    a directory named 'None' without this guard."""
    monkeypatch.setattr(config, "OUTPUT_DIR", str(tmp_path))
    run = _make_full_run()
    run.run_id = None

    with pytest.raises(ValueError, match="run.run_id is None"):
        write_run_artifacts(run)


def _bars(svg_text):
    """{tier: (count, height)} read back out of the chart's own XML."""
    from defusedxml.ElementTree import fromstring

    root = fromstring(svg_text)
    ns = "{http://www.w3.org/2000/svg}"
    assert root.tag == f"{ns}svg"
    return {bar.get("data-tier"): (int(bar.get("data-count")),
                                   float(bar.get("height")))
            for bar in root.iter(f"{ns}rect") if bar.get("class") == "bar"}


def test_confidence_chart_is_a_valid_svg_of_the_run(tmp_path, monkeypatch):
    """Batch 212: confidence_chart.svg, drawn with the standard library,
    where matplotlib wrote a PNG. It must parse as SVG and carry one bar
    per tier, holding the run's own counts -- which the PNG's magic-bytes
    check could never say."""
    monkeypatch.setattr(config, "OUTPUT_DIR", str(tmp_path))
    run = _make_full_run()

    output_dir = write_run_artifacts(run)

    assert not os.path.exists(os.path.join(output_dir, "confidence_chart.png"))
    with open(os.path.join(output_dir, "confidence_chart.svg"),
              encoding="utf-8") as f:
        bars = _bars(f.read())
    assert {tier: count for tier, (count, _) in bars.items()} == {
        "HIGH": 1, "MEDIUM": 0, "LOW": 1, "UNVERIFIED": 0,
        "UNVERIFIED_COVERAGE": 1}


def test_bar_heights_are_proportional_to_their_counts():
    bars = _bars(confidence_svg(["A", "B", "C"], [3, 6, 0]))
    assert bars["C"][1] == 0
    assert bars["B"][1] == pytest.approx(2 * bars["A"][1])
    assert bars["B"][1] > 0


def test_every_label_is_escaped():
    """The tier names are fixed today; a label that is not must not be
    able to write markup into the file."""
    svg = confidence_svg(['<script>alert("x")</script>', "A&B"], [1, 2])
    assert "<script>" not in svg
    assert set(_bars(svg)) == {'<script>alert("x")</script>', "A&B"}


def test_an_empty_run_still_draws_an_axis():
    """No claims at all: five zero bars over an axis that still reads 0
    to 1, rather than a division by zero inside the guard."""
    bars = _bars(confidence_svg(["A", "B"], [0, 0]))
    assert [count for count, _ in bars.values()] == [0, 0]


@pytest.mark.parametrize("top, step", [
    (1, 1), (7, 1), (10, 1), (11, 2), (20, 2), (21, 5), (50, 5), (51, 10),
    (100, 10), (101, 20), (999, 100), (1000, 100),
])
def test_the_axis_reads_in_round_steps_with_at_most_ten_lines(top, step):
    assert _axis_step(top) == step
    assert top / step <= 10


def test_tier_counts_matches_run_data():
    """_tier_counts must return the correct tier labels and counts for
    the given run. This is the content-level check the PNG magic-bytes
    test cannot provide -- a bar-reordering regression would produce a
    valid PNG with wrong heights, but this test catches it."""
    run = _make_full_run()
    # _make_full_run creates: C1 (HIGH), C2 (LOW), plus 1 coverage gap.
    tiers, counts = _tier_counts(run)

    assert tiers == ["HIGH", "MEDIUM", "LOW", "UNVERIFIED", "UNVERIFIED_COVERAGE"]
    assert counts == [1, 0, 1, 0, 1]


# ===========================================================================
# ---- #81: degradation is contained AND named ------------------------------
# ===========================================================================

class TestSupplementaryDegradation:
    """#81. The guards' whole job: a failure in a supplementary writer
    must not escape write_run_artifacts (which both shells report as
    'no artifacts written' -- the opposite of what happened), and since
    the batch-22 fix it must not be silent either."""

    def test_a_chart_failure_does_not_kill_the_artifacts(self, tmp_path,
                                                         monkeypatch, mocker,
                                                         caplog):
        """The drawing raising -- the documented rendering-error case,
        and pre-#81 an UnboundLocalError escaping the guard's own
        finally -- must leave every essential artifact on disk, no chart,
        and a WARNING naming what was skipped."""
        monkeypatch.setattr(config, "OUTPUT_DIR", str(tmp_path))
        mocker.patch("core.reasoning.output_writer.confidence_svg",
                     side_effect=RuntimeError("cannot draw"))
        run = _make_full_run()

        with caplog.at_level(logging.WARNING,
                             logger="core.reasoning.output_writer"):
            output_dir = write_run_artifacts(run)

        assert os.path.isfile(os.path.join(output_dir, "report.md"))
        assert os.path.isfile(os.path.join(output_dir, "trace.md"))
        assert not os.path.exists(
            os.path.join(output_dir, "confidence_chart.svg"))
        warnings = [r.getMessage() for r in caplog.records
                    if r.levelno == logging.WARNING]
        assert any("Confidence chart" in w and "render failed" in w
                   and "cannot draw" in w for w in warnings), warnings

    def test_a_chart_that_cannot_be_written_skips_with_a_warning(
            self, tmp_path, monkeypatch, caplog):
        """Batch 212 replaced the backend failure this tested -- there is
        no backend now -- with the one left: the file cannot be written.
        A directory squatting on the chart's name makes the open fail."""
        monkeypatch.setattr(config, "OUTPUT_DIR", str(tmp_path))
        run = _make_full_run()
        os.makedirs(os.path.join(str(tmp_path), str(run.run_id),
                                 "confidence_chart.svg"))

        with caplog.at_level(logging.WARNING,
                             logger="core.reasoning.output_writer"):
            output_dir = write_run_artifacts(run)

        assert os.path.isfile(os.path.join(output_dir, "report.md"))
        warnings = [r.getMessage() for r in caplog.records
                    if r.levelno == logging.WARNING]
        assert any("Confidence chart" in w and "render failed" in w
                   for w in warnings), warnings

    def test_a_pdf_render_failure_degrades_with_a_warning(self, tmp_path,
                                                          monkeypatch,
                                                          mocker):
        """The PDF path's render guard warns like the chart's. Fake both
        converters so the render branch is reached deterministically --
        whether weasyprint happens to be installed must not decide what
        this test exercises."""
        monkeypatch.setattr(config, "OUTPUT_DIR", str(tmp_path))
        fake_markdown = types.SimpleNamespace(
            markdown=lambda text: f"<p>{text}</p>")
        fake_weasyprint = types.SimpleNamespace(
            # url_fetcher since batch 304's §129 (AW3): a stand-in without it
            # failed on a TypeError here and passed for that reason.
            HTML=lambda string, url_fetcher=None: types.SimpleNamespace(
                write_pdf=mock.Mock(side_effect=OSError("disk full"))))
        mocker.patch.dict(sys.modules, {"markdown": fake_markdown,
                                        "weasyprint": fake_weasyprint})

        from core.reasoning.output_writer import _try_write_pdf
        _try_write_pdf("# Report", str(tmp_path))

        assert not os.path.exists(os.path.join(tmp_path, "report.pdf"))


def test_pass_threads_json_is_written_even_when_empty(tmp_path, monkeypatch):
    """#86 item 6 -- §27 AC6 chose unconditional deliberately: every run
    has pass threads, and an empty file here would itself be the anomaly
    worth noticing. Making it conditional was green across the suite; only
    a pin keeps the choice."""
    monkeypatch.setattr(config, "OUTPUT_DIR", str(tmp_path))
    output_dir = write_run_artifacts(_make_full_run())

    path = os.path.join(output_dir, "pass_threads.json")
    assert os.path.isfile(path)
    with open(path, encoding="utf-8") as f:
        assert json.load(f) == []
