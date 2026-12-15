"""
tools/builtin/report_problem.py

ROADMAP_v4 §164 (PB1-PB5). Tell the person who will read the report about
something that got in the way of this research pass: a tool that kept
failing, a source the run may not read, an input it could not use,
instructions that disagree.

OFFERED ONLY IN A RESEARCH PASS, and only when `tool_permissions` turns it
on (PB1, PB2). The run's problem log reaches the tool through the run
(`parent_run.problems`, a `core.problem_log.PassProblems`); a thread with
none is never offered the tool, so no call can find it missing.

IT CHANGES NOTHING ELSE. The pass goes on; the report becomes one line of
the trace (PB3) and an entry on problems.md (PB5).
"""

from pydantic import BaseModel, Field

import config
from core.problem_log import MAX_CHARS, MAX_PROBLEMS, clean


class ReportProblemParams(BaseModel):
    problem: str = Field(..., min_length=1, max_length=4000, description=(
        "What got in the way, specifically enough for someone to fix it: "
        "which tool, source or instruction, and what happened."))
    blocking: bool = Field(False, description=(
        "True if it stops this pass from doing its job at all, false if "
        "you can still do the job less well."))


TOOL_SCHEMA = {
    "name": "report_problem",
    "description": (
        "Report a problem with what this research run gave you or let you "
        "reach: a tool that keeps failing, a source you may not read, input "
        "you cannot use, instructions that contradict each other. Nobody "
        "can answer during the run; the report is kept for the person who "
        "reads its results. Report each problem once, then carry on with "
        "what you can. Not for doubts about the research question itself, "
        "which belong in your answer."),
    "input_schema": ReportProblemParams.model_json_schema(),
}


def run(params: dict, parent_run=None) -> dict:
    parsed = ReportProblemParams(**params)
    problems = getattr(parent_run, "problems", None)
    if problems is None:
        return {"error": "This run keeps no problem reports; say it in your "
                         "answer instead."}
    outcome = problems.report(parsed.problem, parsed.blocking)
    if outcome == "repeat":
        return {"recorded": False,
                "note": "This problem is already reported for this pass."}
    if outcome == "full":
        return {"recorded": False,
                "note": f"This run already holds {MAX_PROBLEMS} reports, the "
                        "most it keeps. Say anything further in your answer."}
    result = {"recorded": True,
              "note": "Kept for the person who reads the report. Carry on "
                      "with what you can."}
    if clean(parsed.problem).endswith("…") and len(
            " ".join(parsed.problem.split())) > MAX_CHARS:
        result["note"] += f" Only the first {MAX_CHARS} characters were kept."
    return result


def available() -> bool:
    """ToolSpec.available_check: offered only when `report_problems` is on
    (ROADMAP_v4 §164, PB2)."""
    return bool(config.REPORT_PROBLEMS)
