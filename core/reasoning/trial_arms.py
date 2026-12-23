"""
core/reasoning/trial_arms.py

A study's trial arms (ROADMAP_v3 §115, the owner's ME10-ME14): the pipeline
with ONE PROPOSED CHANGE ADDED, run on a case beside its full pipeline run,
so a blind grader can say whether the change earns its place. The knock-out
arms (knockout.py) are the other half: the pipeline with one pass removed.

WHAT THEY ARE FOR. Four proposals change what a pass is told, and each waits
on a measurement no arm could make, because a knock-out can only take away.
A trial arm is that change built and switched on for one run of a study.
Nothing else switches one on, so every other run is what it was.

FIVE ARMS (ME10): §106's SO4, §116's QA3 and §110's AD3 are one each, and
§112's LG4 is two, because its halves run at different points. The plan is
written before Pass 1 reads anything, and the lineage is built from what Pass
1 read, so no plan can see it: `with-wider-queries` has the plan write
searches outside the question's own literature, and `with-lineage` hands the
lineage to the completeness pass.

HOW A CHANGE REACHES ITS PASS (ME11). As it would ship: its text, a file in
prompts/trials/, is added to the end of the system prompt of each pass it
names, and two arms also add a block to that pass's input. The text goes
through the run's authorization bundle, which every attempt, corrective
retry, batch and resume of a pass already carries, so no route to a pass is
without it. NO OTHER PASS IS TOLD (the owner's choice, unlike ME7): nothing is
missing from the run, and a pass that was told would make the arm measure
something that would not ship.

A TRIAL RUN BRANCHES as a knock-out does (ME12, by ME6's rule): from its case's
pipeline run at the newest save point before the first pass it changes.

STUDIES ONLY (ME8's rule). The arm is in the run's settings, with a digest of
its text, and in every resume point.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass

from core.reasoning import knockout
from prompts import system_prompts


@dataclass(frozen=True)
class Trial:
    """One arm. `passes` are the passes whose prompt gains the arm's text, the
    first of them where it stands in the pipeline. `what` says the change in
    a line a person reads, and `proposal` names the decision it tries."""

    arm: str
    passes: tuple
    what: str
    proposal: str

    @property
    def first(self) -> str:
        return self.passes[0]

    @property
    def text(self) -> str:
        """What the arm adds to each of its passes' prompts."""
        return system_prompts.TRIAL_PROMPTS[self.arm]

    @property
    def additions(self) -> dict:
        """{pass id: the text its system prompt gains}."""
        return {pass_id: self.text for pass_id in self.passes}

    def branch_point(self, kept: dict):
        """(stage, point) a run of this arm starts from, or None: a fresh
        run. ME6's rule, on the first pass the arm changes."""
        return knockout.newest_point_before(self.first, kept)


WITH_WIDER_QUERIES = "with-wider-queries"
WITH_WHOLE_SOURCES = "with-whole-sources"
WITH_PAGES_AT_ONCE = "with-pages-at-once"
WITH_LINEAGE = "with-lineage"
WITH_OUTLINE = "with-outline"

#: Every arm, in the order the pipeline runs the first pass each changes.
TRIALS = (
    Trial(WITH_WIDER_QUERIES, ("Pass 0",),
          "the plan also writes searches outside the question's own literature",
          "§112 LG4"),
    Trial(WITH_WHOLE_SOURCES, ("Pass 1",),
          "Pass 1 is told to read whole sources, and to search for a citation "
          "rather than recall it", "§116 QA3"),
    Trial(WITH_PAGES_AT_ONCE, ("Pass 1", "Pass 3a", "Pass 6b"),
          "Passes 1, 3a and 6b are told to request a long document's pages in "
          "one reply", "§106 SO4"),
    Trial(WITH_LINEAGE, ("Pass 3c",),
          "Pass 3c is given the run's citation lineage and asked what is "
          "missing from it", "§112 LG4"),
    Trial(WITH_OUTLINE, ("Final synthesis",),
          "the final synthesis is given the draft's outline", "§110 AD3"),
)
BY_ARM = {trial.arm: trial for trial in TRIALS}
ARMS = tuple(BY_ARM)

#: The key the plan's searches are asked for under (`with-wider-queries`).
QUERIES_KEY = "out_of_network_queries"


def added_input(trial: Trial | None, pass_id: str, run) -> tuple[str, str]:
    """(what `trial` adds to the end of `pass_id`'s input, the trace line
    saying so), or ("", "") for a pass whose input it leaves alone. A run
    that has nothing to add says that instead: an arm that changed nothing
    must not read as a change that made no difference."""
    if trial is None or pass_id not in trial.passes:
        return "", ""
    if trial.arm == WITH_LINEAGE:
        from core.reasoning import lineage
        held = lineage.summary(run.lineage)
        if not held:
            return "", (f"Trial: {pass_id} was given no citation lineage, "
                        "because this run has none, so this arm changed "
                        "nothing in its input.")
        return ("Citation lineage of the papers this run read or cited, from "
                f"OpenAlex:\n{json.dumps(held, ensure_ascii=False)}",
                f"Trial: {pass_id} was given the citation lineage: "
                f"{len(held['papers'])} paper(s), "
                f"{len(held.get('lines_of_work') or ())} line(s) of work and "
                f"{len(held['cited_by_their_field_and_not_by_them'])} work(s) "
                "the field cites beyond them.")
    if trial.arm == WITH_OUTLINE:
        from core.reasoning import annotated_draft
        text, headings, placed = annotated_draft.outline(run)
        if not headings and not placed:
            return "", (f"Trial: {pass_id} was given no outline, because the "
                        "draft has no heading and no claim could be placed in "
                        "it, so this arm changed nothing in its input.")
        return (f"Outline of the draft these claims were taken from:\n{text}",
                f"Trial: {pass_id} was given the draft's outline: {headings} "
                f"heading(s), {placed} of {len(run.claims)} claim(s) placed.")
    return "", ""


def plan_line(trial: Trial | None, plan) -> str:
    """The trace line saying how many searches the plan wrote under
    `with-wider-queries`, or "" for any other run."""
    if trial is None or trial.arm != WITH_WIDER_QUERIES:
        return ""
    queries = plan.get(QUERIES_KEY) if isinstance(plan, dict) else None
    wrote = len(queries) if isinstance(queries, list) else 0
    return (f"Trial: the plan wrote {wrote} search(es) outside the question's "
            f"own literature"
            + (", which Pass 1 is given with the plan." if wrote else
               ", so this arm changed nothing after it."))


def fresh_line(trial: Trial, why: str) -> str:
    return (f"Trial: this run is the study arm {trial.arm}, the pipeline with "
            f"one change: {trial.what}. It is a fresh run: {why}.")


def branch_line(trial: Trial, parent: str, where: str) -> str:
    return (f"Trial: this run is the study arm {trial.arm}, the pipeline with "
            f"one change: {trial.what}. It branches from run {parent[:8]} "
            f"{where}: the stages before that are that run's, read back from "
            "its record and threads, and none of them runs again.")


def settings(trial: Trial) -> dict:
    """What run_settings records of the arm. The digest is of the text the
    passes were given, so two runs of one arm under two wordings of it are
    told apart, by a reader and by `--compare-runs`."""
    return {"arm": trial.arm, "passes": list(trial.passes),
            "prompt_sha256": hashlib.sha256(
                trial.text.encode("utf-8")).hexdigest()[:16]}


def recorded_arm(settings_history) -> str | None:
    """The trial arm a stored run's first attempt recorded, or None."""
    return knockout.first_attempt_arm(settings_history, "trial")


def study_arm(settings_history) -> str | None:
    """The study arm a stored run was, a knock-out or a trial, or None for
    the pipeline as it ships. What reads every run asks this."""
    return knockout.recorded_arm(settings_history) or recorded_arm(settings_history)


__all__ = [
    "ARMS", "BY_ARM", "QUERIES_KEY", "TRIALS", "Trial", "WITH_LINEAGE",
    "WITH_OUTLINE", "WITH_PAGES_AT_ONCE", "WITH_WHOLE_SOURCES",
    "WITH_WIDER_QUERIES", "added_input", "branch_line", "fresh_line",
    "plan_line", "recorded_arm", "settings", "study_arm",
]
