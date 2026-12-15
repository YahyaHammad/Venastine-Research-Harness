"""
core/reasoning/output_writer.py

Writes every pass's output to OUTPUT_DIR/<run_id>/, matching the
original pipeline spec's file layout (ROADMAP §12). NOT called
automatically from the pipeline -- it stays
a pure computation returning a PipelineRun; writing files (or not) is
the CALLER's decision (see main.py's research mode, §1). This keeps the
pipeline function's side effects minimal and makes it trivially testable
without touching a filesystem.

Relationship to §5's pipeline_storage.py: that module is for
programmatic resume/inspection (a database row, checked by run_id).
This module is for a human-browsable directory on disk -- a different
artifact, for a different audience, both keyed by the same run.run_id
so they correlate.

Claims are serialized with vars(c), matching every other
claim-serialization call site in this codebase (orchestrator.py passes
3a/3b/4/6a/6b/final synthesis, pipeline_storage.update_pipeline_run,
and this module's write_run_artifacts). If a nested-dataclass field is
ever added to Claim, ALL of those sites migrate to asdict(c) together
-- see the note on Claim in core/reasoning/base.py.
"""

from __future__ import annotations

import json
import logging
import os
from typing import TYPE_CHECKING
from uuid import UUID

from sqlalchemy.exc import SQLAlchemyError

import config
import json_store
from core import problem_log
from core.reasoning import (
    annotated_draft,
    claim_graph,
    claim_graph_page,
    run_settings,
    wanted_sources,
)
from security import protected_paths

if TYPE_CHECKING:
    from core.reasoning.base import PipelineRun

logger = logging.getLogger(__name__)


def _tier_counts(run: PipelineRun) -> tuple[list[str], list[int]]:
    """Returns (tier_labels, counts) for the confidence chart. Extracted
    as a pure function so the counting logic can be unit-tested without
    rendering the chart."""
    tiers = ["HIGH", "MEDIUM", "LOW", "UNVERIFIED"]
    counts = [sum(1 for c in run.claims if c.confidence_tier == t) for t in tiers]
    tiers.append("UNVERIFIED_COVERAGE")
    counts.append(len(run.coverage_gaps))
    return tiers, counts


def write_run_artifacts(run: PipelineRun) -> str:
    """Writes the full artifact directory for one pipeline run and
    returns the output directory path.

    Layout under OUTPUT_DIR/<run_id>/:
      run_settings.json       Settings recorded at start and each resume, when recorded
      00_plan.md              Pass 0 plan (JSON)
      01_raw_response.md      Pass 1 raw generation (single-candidate runs)
      01_candidate_N.md       E13/#77: per-candidate generation, one file
                               per SURVIVOR, written instead of
                              01_raw_response.md whenever two or more
                               survived -- the N matches the trace's
                               candidate-N lines and the claims'
                               asserted_by_candidates tags, so the record
                               can substantiate its own consistency scores.
                               A run degraded to one survivor names its
                               file 01_raw_response.md like any other
                               single-candidate run.
      01_annotated_draft.md   ROADMAP_v3 §110 (AD1): the draft(s) above
                              with each claim's id and tier marked where
                              it was made, then one entry per claim;
                              pure code (core/reasoning/annotated_draft.py)
      02_claims.json          Pass 2 extracted claims (full vars(c)), each
                              with four keys derived as the file is written
                              (ROADMAP_v3 §111, DG6): premise_floor,
                              premise_path, rests_on_weaker, premise_cycle
      claim_graph.html        §111 (DG8): what each claim rests on, drawn
                              with the sources beneath it, unread ones
                              labelled; pure code (claim_graph_page.py)
      03_grounding.json       Pass 3a grounding per claim
      03_critic.json          Pass 3b critic per claim
      03_completeness.json    Pass 3c completeness findings
      04_assumptions.json     Pass 4 assumption audit
      05_confidence.json      Pass 5 tier + score breakdown per claim
      05b_falsification.json  §168 Pass 5b per tested claim: its verdict,
                              falsifiers, quotes and whether each was
                              verified, and whether the claim was routed
                              (only if the pass ran)
      06_revisions.json       6a/6b revisions (only if any claim was revised)
      07_review.json          §20 review findings + decisions (only if reviewed)
      wanted_sources.json     §113 sources the run could not read in full,
                              the questions it asked about them and the
                              files it read from supplied/ (only if any)
      supplied/               §113 files you put here in answer to the
                              run's question; made as a run that can ask
                              starts, and read only by the harness

    A scout (§113, WT2) stopped after Pass 1, so it writes what it has:
    00_plan.md, the draft(s), wanted_sources.json, pass_threads.json,
    trace.md and report.md, which is the list of what the draft could not
    read. Resumed and finished, the run writes the whole layout over it.
      granted_calls.json      §25 audit trail (only if a grant was spent)
      pass_threads.json       §27 one entry per pass, {"pass", "thread_id"}
      confidence_chart.svg    Tier distribution bar chart (batch 212)
      trace.md                Full trace log
      problems.md             §164 what the passes reported was in their
                              way (only if any); report.md then opens with
                              a line linking to it
      report.md               Final synthesis report, opening with a link to
                              01_annotated_draft.md; under report_style:
                              draft-first, the annotated draft itself (AD2)
      report_synthesis.md     The synthesis, under draft-first only
      report.pdf              PDF rendering of report.md (only if
                              markdown+weasyprint installed)
      sources/index.json      §45 one entry per URL this run retrieved text
                              from: url, title, tool, retrieved_at, sha256,
                              chars. Always written when anything was
                              retrieved -- provenance, not content.
      sources/<sha256>.txt    §45 the text itself, redacted, one file per
                              document. Only when config.PERSIST_SOURCE_TEXT
                              is on (it is by default); index.json's
                              `persisted_text` says which.
      code/                   (placeholder for future code artifacts)
    """
    if run.run_id is None:
        raise ValueError(
            "Cannot write artifacts: run.run_id is None. "
            "Persistence must be enabled (the pipeline "
            "sets run_id via create_pipeline_run)."
        )

    output_dir = run_folder(run.run_id)

    def write(filename, content):
        _write_text(os.path.join(output_dir, filename), content)

    write("00_plan.md", json.dumps(run.plan, indent=2))
    # E13/#77. Two or more survivors: every candidate is an equal -- none
    # is "the" response, Pass 2 extracted claims from their union and the
    # report is synthesised from those claims -- so naming candidate 1's
    # text `01_raw_response.md` would dress a positional convention up as
    # a distinction the pipeline never made. One numbered file per
    # survivor, matching the numbering everywhere else. One survivor (or
    # none -- ensemble mode never ran): the historical single-candidate
    # shape, unchanged byte for byte.
    if len(getattr(run, "candidates", []) or []) >= 2:
        for entry in run.candidates:
            write(f"01_candidate_{entry['candidate']}.md",
                  entry.get("text", ""))
    else:
        write("01_raw_response.md", run.raw_response)
    if getattr(run, "scouted", False):
        _write_scout(run, write)
        return output_dir
    # ROADMAP_v3 §111 (DG6): the floor is derived here, from the tiers the
    # run ended with, and is not a field of the claim.
    graph = claim_graph.derive(run.claims)
    write("02_claims.json", json.dumps(
        [_with_floor(vars(c), graph.get(c.id)) for c in run.claims], indent=2))
    write("03_grounding.json", json.dumps(
        [{"claim_id": c.id, "sources": c.grounding_sources, "status": c.grounding_status}
         for c in run.claims],
        indent=2,
    ))
    write("03_critic.json", json.dumps(
        [{"claim_id": c.id, "fallacies": c.fallacies, "contradictions": c.contradictions,
          "severity": c.critic_severity}
         for c in run.claims],
        indent=2,
    ))
    write("03_completeness.json", json.dumps(run.completeness, indent=2))
    write("04_assumptions.json", json.dumps(run.assumptions, indent=2))
    write("05_confidence.json", json.dumps(
        [{"claim_id": c.id, "tier": c.confidence_tier, "score_breakdown": c.score_breakdown}
         for c in run.claims],
        indent=2,
    ))

    # ROADMAP_v4 §168: only when Pass 5b ran and answered, §25's rule --
    # its presence says the run argued against its own claims.
    if run.falsification:
        write("05b_falsification.json", json.dumps(
            [{"claim_id": claim_id, **record}
             for claim_id, record in run.falsification.items()],
            indent=2,
        ))

    revised = [c for c in run.claims if c.revision_text is not None]
    if revised:
        write("06_revisions.json", json.dumps(
            # loop_exhausted (ROADMAP_v3 §105, XR1): whether the rounds ran
            # out before the claim cleared. The tier no longer says so.
            [{"claim_id": c.id, "revised_text": c.revision_text, "retry_count": c.retry_count,
              "loop_exhausted": c.loop_exhausted}
             for c in revised],
            indent=2,
        ))

    # §25: written ONLY when the run actually spent a grant, so its
    # presence in an output directory is itself the signal that this run
    # ran with pre-flight authorization. An always-empty file next to
    # twelve populated ones reads as "nothing happened here" and would be
    # skimmed past, which is the opposite of an audit trail's job.
    if run.granted_calls:
        write("granted_calls.json", json.dumps(run.granted_calls, indent=2))

    # §20: same rule, same reason. Its presence in an output directory is
    # itself the signal that this run was reviewed -- and on a run with no
    # consent route it is the ONLY durable record of what the reviewer
    # found, since nothing was applied for the claims file to show.
    if run.subagent_reviews:
        write("07_review.json", json.dumps(run.subagent_reviews, indent=2))

    _write_sources(run, output_dir)

    # ROADMAP_v3 §113 (WT1). Written only when the run wanted something
    # or asked about it, §25's rule: its presence says the run could not
    # read some of what it went for.
    wanted = run.wanted_sources or {}
    if wanted.get("sources") or wanted.get("asks") or wanted.get("supplied"):
        write(wanted_sources.FILENAME, json.dumps(wanted, indent=2))

    # §27 AC6: which thread each pass ran in. Written unconditionally
    # (unlike the two above), because it is not a signal about how the run
    # was configured -- every run has pass threads, and an empty file here
    # would itself be the anomaly worth noticing.
    write("pass_threads.json",
          json.dumps(getattr(run, "pass_threads", []) or [], indent=2))

    # Essential human-readable artifacts first -- a supplementary-file
    # failure (chart, PDF) must not prevent these from being written.
    write("trace.md", "\n".join(f"- {line}" for line in run.trace))
    # Before the reports, which link to it (§111, DG8).
    _write_claim_graph(run, write)
    linked = _linking_problems(run, write)
    report = _write_reports(run, linked)
    # The PDF renders what report.md holds, the problems line included.
    report = getattr(linked, "opened_with", "") + report

    # Supplementary artifacts -- failure here is non-fatal.
    _write_confidence_chart(run, output_dir)
    _try_write_pdf(report, output_dir)

    return output_dir


def _write_text(path: str, content: str) -> None:
    """One artifact, written by REPLACING its name (ROADMAP_v3 §129, AW1).

    `open(path, "w")` writes through whatever the name is: a symbolic link
    planted at `output/<run>/report.md` had the harness -- outside every
    sandbox -- write the report into the file it points at, and a hard link
    is the file itself, which `realpath` cannot see. `output/` sits inside
    the workspace, which the agent writes once its file or shell tools are
    on. `json_store.write_text_atomic` writes a temp file and `os.replace`s
    it onto the name, so a link there is replaced and its target keeps its
    bytes -- the measured fix `write` and `edit` have had since batch 146.

    `newline=None`: what `open(path, "w")` wrote, CRLF on Windows, so every
    artifact keeps the bytes it had.
    """
    json_store.write_text_atomic(path, content, newline=None)


def write_settings_artifact(run_id: UUID) -> None:
    """Export the database copy after an attempt, including a failed resume."""
    from core.reasoning.pipeline_storage import settings_snapshot

    try:
        with settings_snapshot(run_id) as history:
            if history:
                folder = _checked_folder(os.path.join(config.OUTPUT_DIR, str(run_id)))
                _write_text(os.path.join(folder, run_settings.FILENAME),
                            run_settings.render(history))
    except (OSError, SQLAlchemyError, ValueError):
        logger.warning("Could not write the settings artifact for research run %s.", run_id,
                       exc_info=True)


def _checked_folder(folder: str) -> str:
    os.makedirs(folder, exist_ok=True)
    if not protected_paths.named_in_place(folder):
        raise OSError(
            f"{folder} is a link to somewhere else, so no artifact was "
            f"written there. Remove it; the run is kept, and resuming it "
            f"writes them.")
    return folder


def run_folder(run_id) -> str:
    """`OUTPUT_DIR/<run_id>/` and its two folders, made and CHECKED
    (ROADMAP_v3 §129, AW2).

    Replacing each file's name is not enough if a FOLDER is a link: a run
    folder, or its `sources/`, pointed somewhere else would have every
    artifact written there, under names this module chooses. A run that is
    resumed writes into a folder the agent may have had the whole first run
    to replace. So each must be the folder its name says
    (`protected_paths.named_in_place`); one that is not raises OSError
    naming it, which both shells already report as "could not write
    artifacts" while keeping the run. `OUTPUT_DIR` itself may be a link --
    it is the user's to set.
    """
    output_dir = os.path.join(config.OUTPUT_DIR, str(run_id))
    for folder in (output_dir, os.path.join(output_dir, "sources"),
                   os.path.join(output_dir, "code")):
        _checked_folder(folder)
    return output_dir


def _with_floor(claim: dict, node) -> dict:
    """One claim of 02_claims.json: vars(c) and what the graph derives for
    it (ROADMAP_v3 §111, DG6). The four keys are on every claim, so a
    reader can tell "no floor" from "written before there were floors"."""
    floor = node.floor if node is not None else None
    return {**claim,
            "premise_floor": floor.tier if floor else None,
            "premise_path": list(floor.path) if floor else [],
            "rests_on_weaker": bool(floor and floor.above),
            "premise_cycle": list(node.cycle) if node is not None else []}


def _write_claim_graph(run: PipelineRun, write) -> None:
    """claim_graph.html (ROADMAP_v3 §111, DG8). A page that cannot be drawn
    is replaced by one that says so, with a warning (#81): report.md and the
    annotated draft link to it, and a finished run must not lose its other
    artifacts over this one."""
    try:
        page = claim_graph_page.render(run)
    except Exception as e:
        logger.warning("Claim graph not drawn (render failed): %s", e)
        page = claim_graph_page.failure_page(type(e).__name__)
    write(claim_graph_page.FILENAME, page)


def _write_scout(run: PipelineRun, write) -> None:
    """The rest of a scout's files (ROADMAP_v3 §113, WT2). No claim files:
    it extracted none, and empty ones would read as a run that found
    nothing. Its report is the list, whatever `report_style` says. No
    sources/ index either: that lists the pages claims cite, and a scout's
    claims are not extracted yet."""
    wanted = run.wanted_sources or {}
    if wanted.get("sources") or wanted.get("asks") or wanted.get("supplied"):
        write(wanted_sources.FILENAME, json.dumps(wanted, indent=2))
    write("pass_threads.json",
          json.dumps(getattr(run, "pass_threads", []) or [], indent=2))
    write("trace.md", "\n".join(f"- {line}" for line in run.trace))
    _linking_problems(run, write)("report.md", run.final_report)


def _linking_problems(run: PipelineRun, write):
    """Writes problems.md when the run's passes reported any, and returns
    a `write` that opens report.md with a line linking to it (ROADMAP_v4
    §164, PB5). The reports are read from the trace, which is their record
    (PB3), so a resumed run lists the ones made before it stopped too.
    With none, nothing is written and `write` comes back unchanged."""
    problems = problem_log.problems_from_trace(run.trace)
    if not problems:
        return write
    write(problem_log.FILENAME, problem_log.problems_page(problems))
    link = problem_log.report_link(problems)

    def linked(name, text):
        if name == "report.md":
            text = f"{link}\n\n{text}"
        return write(name, text)
    linked.opened_with = f"{link}\n\n"
    return linked


def _write_reports(run: PipelineRun, write) -> str:
    """The annotated draft and the report, and returns what report.md
    holds (ROADMAP_v3 §110, AD1/AD2).

    Every run writes `01_annotated_draft.md`, beside `01_raw_response.md`,
    which is unchanged. Under `report_style: synthesis` report.md is the
    synthesis, opening with a link to the draft; under `draft-first` it is
    the annotated draft, and the synthesis is `report_synthesis.md`.

    The draft degrades loudly, never fatally (#81): one that cannot be
    rendered is skipped with a warning, and report.md is then the synthesis
    whatever the style says, with no link to a file that was not written."""
    style = getattr(config, "REPORT_STYLE", "synthesis")
    try:
        draft = annotated_draft.render(run, style)
    except Exception as e:
        logger.warning("Annotated draft skipped (render failed): %s", e)
        draft = None
    if draft is None:
        write("report.md", run.final_report)
        return run.final_report
    write(annotated_draft.FILENAME, draft)
    if style == annotated_draft.DRAFT_FIRST:
        write(annotated_draft.SYNTHESIS_FILENAME, run.final_report)
        write("report.md", draft)
        return draft
    report = f"{annotated_draft.LINK_LINE}\n\n{run.final_report}"
    write("report.md", report)
    return report


def _write_sources(run: PipelineRun, output_dir: str) -> None:
    """Populate sources/ with what each cited page actually served.

    ROADMAP_v2 §45 (SQ8). This directory has been created and left empty
    since §12, while `fetch_url.py`'s own comment described the artifact
    that would fill it. Without it, `03_grounding.json` is URLs and
    numbers: a reader cannot check a `similarity_score` against anything,
    and neither can anyone re-running the scoring later.

    ONE FILE PER DOCUMENT, named by the sha256 of its text. The hash is
    also carried in the index, so a source's entry and its file are
    linked, and two runs that fetched the same page produce the same
    filename -- which makes them diffable.

    `index.json` is written whatever `PERSIST_SOURCE_TEXT` says. Which
    URLs a run retrieved, when, through which tool, and how much text they
    gave is provenance rather than content: it is the part that says
    whether a score COULD have been computed, and withholding it would
    make an opted-out run indistinguishable from one that fetched nothing.

    Degrades loudly, never fatally (#81): a run that produced a report
    must not fail over an artifact directory.
    """
    documents = getattr(run, "source_documents", None) or []
    if not documents:
        return

    sources_dir = os.path.join(output_dir, "sources")
    keep_text = getattr(config, "PERSIST_SOURCE_TEXT", True)
    try:
        index = []
        for document in documents:
            entry = {k: v for k, v in document.items() if k != "text"}
            # ROADMAP_v3 §106 (SO3): a page that changed during the run is
            # held in every version read, and each is written like the
            # newest, under its own hash, the index naming them.
            earlier = document.get("earlier_versions") or []
            if earlier:
                entry["earlier_versions"] = [
                    {k: v for k, v in version.items() if k != "text"}
                    for version in earlier]
            index.append(entry)
            if keep_text:
                _write_text(os.path.join(sources_dir,
                                         f"{document['sha256']}.txt"),
                            document.get("text", ""))
                for version in earlier:
                    _write_text(os.path.join(sources_dir,
                                             f"{version['sha256']}.txt"),
                                version.get("text", ""))
        index_payload = {"persisted_text": bool(keep_text), "sources": index}
        _write_text(os.path.join(sources_dir, "index.json"),
                    json.dumps(index_payload, indent=2))
    except Exception as e:
        logger.warning("Source texts skipped (write failed): %s", e)


def _axis_step(top: int) -> int:
    """A 1, 2 or 5 times a power of ten that puts at most ten gridlines
    under `top`, so the axis reads in round numbers whatever the count."""
    step = 1
    while True:
        for factor in (1, 2, 5):
            if top <= 10 * step * factor:
                return step * factor
        step *= 10


def confidence_svg(tiers: list, counts: list) -> str:
    """The tier distribution as one standalone SVG document.

    BATCH 212, THE OWNER'S CHOICE. This was matplotlib, which with numpy,
    fonttools, pillow and seven smaller packages was 126 MB of a 367 MB
    install, measured, for these five bars; it also rebuilt a font cache
    for minutes in a fresh environment. Drawn by hand now: fixed geometry,
    integer gridlines, the count over each bar, and a white background so
    the chart reads in a dark-themed viewer too. Every label is escaped,
    though today they are the fixed tier names.
    """
    # html.escape, not xml.sax.saxutils.escape (batch 217): it escapes
    # both quotes by default, which an attribute needs, and importing
    # xml.sax is bandit's B406 whatever is used from it.
    from html import escape

    width, height = 640, 400
    left, right, top_pad, bottom = 64, 40, 56, 52
    plot_w = width - left - right
    plot_h = height - top_pad - bottom
    peak = max(counts, default=0)
    step = _axis_step(max(peak, 1))
    axis_top = max(step, -(-peak // step) * step)
    base = top_pad + plot_h

    def y_of(value: int) -> float:
        return base - plot_h * value / axis_top

    out = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" '
        f'height="{height}" viewBox="0 0 {width} {height}" '
        f'font-family="DejaVu Sans, Arial, Helvetica, sans-serif">',
        '<title>Confidence tier distribution</title>',
        f'<rect width="{width}" height="{height}" fill="#ffffff"/>',
        f'<text x="{width / 2:g}" y="32" font-size="18" '
        f'text-anchor="middle" fill="#222222">Confidence tier distribution'
        f'</text>',
        f'<text x="18" y="{top_pad + plot_h / 2:g}" font-size="13" '
        f'text-anchor="middle" fill="#222222" transform="rotate(-90 18 '
        f'{top_pad + plot_h / 2:g})">Number of claims</text>',
    ]
    for value in range(0, axis_top + 1, step):
        y = y_of(value)
        out.append(f'<line x1="{left}" y1="{y:g}" x2="{width - right}" '
                   f'y2="{y:g}" stroke="#dddddd" stroke-width="1"/>')
        out.append(f'<text x="{left - 8}" y="{y + 4:g}" font-size="12" '
                   f'text-anchor="end" fill="#444444">{value}</text>')
    slot = plot_w / max(len(tiers), 1)
    bar_w = slot * 0.6
    for index, (tier, count) in enumerate(zip(tiers, counts)):
        x = left + slot * index + (slot - bar_w) / 2
        y = y_of(count)
        centre = x + bar_w / 2
        label = escape(str(tier))
        out.append(f'<rect class="bar" data-tier="{label}" '
                   f'data-count="{int(count)}" x="{x:g}" y="{y:g}" '
                   f'width="{bar_w:g}" height="{base - y:g}" '
                   f'fill="#1f77b4"/>')
        out.append(f'<text x="{centre:g}" y="{y - 6:g}" font-size="12" '
                   f'text-anchor="middle" fill="#222222">{int(count)}</text>')
        out.append(f'<text x="{centre:g}" y="{base + 20:g}" font-size="11" '
                   f'text-anchor="middle" fill="#222222">'
                   f'{escape(str(tier).replace("_", " "))}</text>')
    out.append(f'<line x1="{left}" y1="{base:g}" x2="{width - right}" '
               f'y2="{base:g}" stroke="#444444" stroke-width="1"/>')
    out.append("</svg>")
    return "\n".join(out) + "\n"


def _write_confidence_chart(run: PipelineRun, output_dir: str) -> None:
    """Bar chart of confidence tier distribution. Degrades loudly, never
    fatally: a failure here must not crash a completed pipeline run over a
    chart (#81), and every degrade path warns naming the helper and the
    cause, because a chart failing on every run is exactly the signal
    worth shouting, not hiding."""
    try:
        tiers, counts = _tier_counts(run)
        svg = confidence_svg(tiers, counts)
        _write_text(os.path.join(output_dir, "confidence_chart.svg"), svg)
    except Exception as e:
        logger.warning("Confidence chart skipped (render failed): %s", e)


def _try_write_pdf(report_markdown: str, output_dir: str) -> None:
    """Also degrades loudly, never fatally (#81). No markdown-to-PDF
    library is currently a project dependency -- install markdown +
    weasyprint if you want this to actually produce output; until then
    this warns and skips rather than failing the run."""
    try:
        import markdown
        import weasyprint
    except Exception as e:
        logger.warning("PDF report skipped (converters unavailable): %s", e)
        return
    try:
        html = markdown.markdown(report_markdown)
        # ROADMAP_v3 §129 (AW3). The report is the model's text, and
        # Markdown passes raw HTML through, so `<img src="file:///...">`,
        # `<link rel="attachment" href="file:///...">` -- which EMBEDS that
        # file in the PDF -- or `http://169.254.169.254/` would have the
        # harness read or fetch them while it renders, outside every tool
        # gate. The report links nothing it needs, so nothing is fetched.
        pdf = weasyprint.HTML(string=html,
                              url_fetcher=_fetch_nothing).write_pdf()
        json_store.write_bytes_atomic(
            os.path.join(output_dir, "report.pdf"), pdf)
    except Exception as e:
        logger.warning("PDF report skipped (render failed): %s", e)


def _fetch_nothing(url, *args, **kwargs):
    """WeasyPrint's `url_fetcher`, refusing every resource (§129, AW3).
    A refusal is a resource WeasyPrint skips with a warning; the page still
    renders."""
    raise ValueError(f"report.pdf fetches nothing; not loaded: {url[:80]}")
