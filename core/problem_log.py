"""
core/problem_log.py

ROADMAP_v4 §164 (PB1-PB5). What the model in a research pass reported was
in its way: a tool that kept failing, a source it was not allowed to read,
an input it could not use, two instructions that disagree. An unattended
run has no one to tell in the moment, so the harness keeps what it is told
and hands it to whoever reads the report.

THE TRACE IS THE RECORD (PB3). Each report becomes one line of the run's
trace, which a checkpoint saves and a resume restores, so a resumed run
still has its earlier reports without a new column in the database. The
list a `ProblemLog` holds is the same reports, kept in memory for the cap
and for the page; `from_trace` rebuilds it from the lines.

A LEAF: no project imports, so the tool, the loop and the output writer can
all use it without an import cycle.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

#: The page output/<run>/ gets when any pass reported a problem (PB5).
FILENAME = "problems.md"
#: How a trace line holding a report starts. Written only here.
TRACE_PREFIX = "Problem reported by "
#: Reports kept per run (PB4). One more is refused with a note saying so.
MAX_PROBLEMS = 20
#: Characters of one report kept (PB4); the rest is cut with a mark.
MAX_CHARS = 600

_LINE = re.compile(
    r"^" + re.escape(TRACE_PREFIX)
    + r"(?P<pass_id>[^:\n]{1,80}?)(?P<blocking> \(blocking\))?: (?P<text>.+)$")
_SPACE = re.compile(r"\s+")


@dataclass(frozen=True)
class Problem:
    pass_id: str
    text: str
    blocking: bool = False


def clean(text: str) -> str:
    """One line, so a report can neither start a heading nor end its own
    trace line, and at most MAX_CHARS long."""
    text = _SPACE.sub(" ", text or "").strip()
    if len(text) > MAX_CHARS:
        text = text[:MAX_CHARS - 1].rstrip() + "…"
    return text


def trace_line(problem: Problem) -> str:
    blocking = " (blocking)" if problem.blocking else ""
    return f"{TRACE_PREFIX}{problem.pass_id}{blocking}: {problem.text}"


def parse_line(line: str) -> Problem | None:
    hit = _LINE.match(line or "")
    if hit is None:
        return None
    return Problem(pass_id=hit.group("pass_id"), text=hit.group("text"),
                   blocking=hit.group("blocking") is not None)


class ProblemLog:
    """The run's reports, shared by every pass of one run (PB1).

    `trace` is the run's own trace list, appended to IN PLACE: the run and
    this log refer to the same object, as the run and the authorization
    bundle share `granted_calls`.
    """

    def __init__(self, trace: list | None = None):
        self.trace = trace if trace is not None else []
        self.problems: list[Problem] = [
            p for p in (parse_line(line) for line in self.trace) if p]

    def report(self, pass_id: str, text: str, blocking: bool = False) -> str:
        """Keep one report. Returns 'kept', 'repeat' or 'full'."""
        problem = Problem(pass_id=clean(pass_id)[:80] or "a pass",
                          text=clean(text), blocking=bool(blocking))
        if any(p.text == problem.text and p.pass_id == problem.pass_id
               for p in self.problems):
            return "repeat"
        if len(self.problems) >= MAX_PROBLEMS:
            return "full"
        self.problems.append(problem)
        self.trace.append(trace_line(problem))
        return "kept"

    def for_pass(self, pass_id: str) -> PassProblems:
        return PassProblems(self, pass_id)


@dataclass(frozen=True)
class PassProblems:
    """The log as one pass sees it: its reports carry the pass's id, which
    the tool is never asked for and so cannot get wrong."""

    log: ProblemLog
    pass_id: str

    def report(self, text: str, blocking: bool = False) -> str:
        return self.log.report(self.pass_id, text, blocking)


def problems_from_trace(trace) -> list[Problem]:
    return [p for p in (parse_line(line) for line in trace or ()) if p]


def problems_page(problems: list[Problem]) -> str:
    """problems.md (PB5): what the passes reported, in the order they did."""
    blocking = sum(p.blocking for p in problems)
    lines = [
        "# Problems the run reported",
        "",
        f"The research passes reported {len(problems)} problem(s) with what "
        f"they were given or could reach, {blocking} of them as stopping the "
        "pass from doing its job. These are the model's own words, as it "
        "wrote them during the run; check them against `trace.md` before "
        "acting on one.",
        "",
    ]
    for problem in problems:
        mark = " (blocking)" if problem.blocking else ""
        lines.append(f"- **{problem.pass_id}**{mark}: {problem.text}")
    return "\n".join(lines) + "\n"


def report_link(problems: list[Problem]) -> str:
    """The line report.md opens with when there are any (PB5)."""
    blocking = sum(p.blocking for p in problems)
    also = f", {blocking} of them blocking" if blocking else ""
    return (f"> The run reported {len(problems)} problem(s) with what it "
            f"was given or could reach{also}: see "
            "[problems.md](problems.md).")
