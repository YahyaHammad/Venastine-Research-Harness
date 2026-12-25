"""
core/reasoning/knockout.py

A study's knock-out arms (ROADMAP_v3 §115, ME3, with the owner's ME5-ME9):
the pipeline with one model pass removed, run on a case beside its full
pipeline run, so a blind grader can say whether the pass earns its place.

SEVEN ARMS, ONE PASS EACH (ME5). The plan, grounding, the critique,
completeness, the assumption audit, the 6a/6b revision loop and the final
synthesis. Pass 1 and Pass 2 are not arms: every later pass reads the draft
or the claims, so without either there is nothing to run. The code stages
(gate D0, gate D1, gate D2, Pass 5, Pass 6c, Merge) are not either. Without the
synthesis, the report is the annotated draft (§110).

A KNOCK-OUT RUN BRANCHES FROM ITS CASE'S PIPELINE RUN (ME6): it starts from
that run as it stood at the last boundary before the removed pass, read
back from a save point the pipeline cell kept, so the draft and the claims
a grader sees beside the full run are the same ones, and only what comes
after the boundary runs again. Where no point was kept -- the plan is the
first pass, and a pipeline run started before this kept none -- the arm is
a fresh run, and its trace says so.

THE PASSES AFTER THE REMOVED ONE ARE TOLD (ME7, the owner's choice over a
silent removal): each one's input ends with a line naming the pass that was
removed. So an arm changes the passes after it in two ways, by what they no
longer receive and by what they are told, and a model told may say so in
its report; the grading packet removes the sentence where it appears word
for word, and the blinding stays partial.

STUDIES ONLY (ME8): no flag starts one. The arm is recorded in the run's
settings and in every resume point, so a resume of a knock-out run goes on
without the same pass, `--compare-runs` refuses to set it beside a full
run, and the model table and the constants sweep's every-run default leave
it out and say how many they left.

No first-party import at module level: the study, the orchestrator, the
output writer and the annotated draft all read this, and it reads them
none.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class KnockOut:
    """One arm. `removed` are the pass ids it does not run, the first of
    them where it stands in the pipeline. `what` names the pass in a line
    a person reads; `note` is what each later pass is told (ME7)."""

    arm: str
    removed: tuple
    what: str
    note: str

    @property
    def first(self) -> str:
        return self.removed[0]

    def later(self, pass_id: str) -> bool:
        """Whether `pass_id` runs after the removed pass, and so is told."""
        from core.reasoning.resume import position
        return position(_stage(pass_id), 1) > position(_stage(self.first), 0)

    def branch_point(self, kept: dict):
        """(stage, point) of the newest kept save point before the removed
        pass, or None: a fresh run. `kept` maps a stage to its point."""
        return newest_point_before(self.first, kept)


def newest_point_before(pass_id: str, kept: dict):
    """(stage, point) of the newest kept save point before `pass_id`, or
    None when none was kept (ME6). The trial arms start by the same rule
    (trial_arms.py, ME12)."""
    from core.reasoning.resume import position
    limit = position(_stage(pass_id), 0)
    usable = [(position(stage, int(point.get("round") or 0)), stage, point)
              for stage, point in (kept or {}).items()
              if stage in BRANCH_STAGES and isinstance(point, dict)
              and position(stage, 0) < limit]
    if not usable:
        return None
    _where, stage, point = max(usable, key=lambda item: item[0])
    return stage, point


def _stage(pass_id: str) -> str:
    """The resume stage a pass id stands at: the pass's own name."""
    return pass_id


WITHOUT_PLAN = "without-plan"
WITHOUT_GROUNDING = "without-grounding"
WITHOUT_CRITIQUE = "without-critique"
WITHOUT_COMPLETENESS = "without-completeness"
WITHOUT_ASSUMPTIONS = "without-assumptions"
WITHOUT_REVISION = "without-revision"
WITHOUT_SYNTHESIS = "without-synthesis"

#: Every arm, in the order the pipeline would have run the pass it removes.
KNOCK_OUTS = (
    KnockOut(WITHOUT_PLAN, ("Pass 0",), "Pass 0, the plan",
             "This run was made without Pass 0, the preliminary plan: no plan "
             "was written."),
    KnockOut(WITHOUT_GROUNDING, ("Pass 3a",), "Pass 3a, grounding",
             "This run was made without Pass 3a, grounding: no factual claim "
             "was researched and checked against sources by that pass."),
    KnockOut(WITHOUT_CRITIQUE, ("Pass 3b",), "Pass 3b, the critique",
             "This run was made without Pass 3b, the critique: no factual claim "
             "was checked for contradictions and fallacies."),
    KnockOut(WITHOUT_COMPLETENESS, ("Pass 3c",), "Pass 3c, the completeness check",
             "This run was made without Pass 3c, the completeness check: nothing "
             "looked for what the answer leaves out."),
    KnockOut(WITHOUT_ASSUMPTIONS, ("Pass 4",), "Pass 4, the assumption audit",
             "This run was made without Pass 4, the assumption audit: no claim's "
             "assumptions or framing were audited."),
    KnockOut(WITHOUT_REVISION, ("Pass 6a", "Pass 6b"),
             "the revision loop, Passes 6a and 6b",
             "This run was made without the revision loop, Passes 6a and 6b: no "
             "flagged claim was revised or checked again."),
    KnockOut(WITHOUT_SYNTHESIS, ("Final synthesis",), "the final synthesis",
             "This run was made without the final synthesis: its report is the "
             "annotated draft."),
)
BY_ARM = {knock.arm: knock for knock in KNOCK_OUTS}
ARMS = tuple(BY_ARM)

#: The boundaries a pipeline cell keeps a save point at, for a study's arm
#: to branch from (ME6): the last one before each removable pass but the
#: plan, and Pass 0's, which no knock-out starts at and the trial arms that
#: change Pass 1 do (trial_arms.py, ME12), so they keep the run's plan, and
#: Pass 6b's, kept once the revision loop is over, which only the arm that adds a
#: round after it starts at (§111, DG14). Each is a stage the resume points
#: already name.
BRANCH_STAGES = ("Pass 0", "D0", "Pass 3a", "Pass 3b", "Pass 3c", "Pass 5",
                 "Pass 6b", "Merge")


def told(knock: KnockOut | None, pass_id: str, text: str) -> str:
    """`text`, a pass's input, with the line a later pass is told (ME7)."""
    if knock is None or not knock.later(pass_id):
        return text
    return f"{text}\n\n{block(knock)}"


def block(knock: KnockOut) -> str:
    """The line itself, as a pass's input ends with it: bracketed, so a
    pass reading a draft or claims does not take it for part of them."""
    return f"[About this run: {knock.note}]"


def removed_line(knock: KnockOut, pass_id: str) -> str:
    """The trace line a removed pass's stage ends on. It begins with the
    pass's id, so a reader of the trace by prefix finds it as that pass's
    result (`usage_view.pass_line` says why)."""
    return (f"{pass_id}: removed in this run (study arm {knock.arm}); the "
            "passes after it are told so.")


def loop_removed_line(knock: KnockOut, flagged: int) -> str:
    """Gate D1's line when the revision loop is removed: what it would have
    sent there keeps the tier Pass 5 gave it."""
    return (f"D1: {flagged} claim(s) flagged; the revision loop, Passes 6a and "
            f"6b, is removed in this run (study arm {knock.arm}), so they keep "
            "the tier Pass 5 gave them, and the passes after it are told so.")


def fresh_line(knock: KnockOut, why: str) -> str:
    return (f"Knock-out: this run is the study arm {knock.arm}, the pipeline "
            f"without {knock.what}. It is a fresh run: {why}.")


def branch_line(knock: KnockOut, parent: str, where: str) -> str:
    return (f"Knock-out: this run is the study arm {knock.arm}, the pipeline "
            f"without {knock.what}. It branches from run {parent[:8]} {where}: "
            "the stages before that are that run's, read back from its record "
            "and threads, and none of them runs again.")


def settings(knock: KnockOut) -> dict:
    """What run_settings records of the arm (ME8)."""
    return {"arm": knock.arm, "removed": list(knock.removed), "told": knock.note}


def strip_notes(text: str) -> str:
    """`text` without any sentence a later pass was told, where a model
    copied it word for word, and without the bracket it came in."""
    for knock in KNOCK_OUTS:
        text = text.replace(block(knock), "").replace(knock.note, "")
    return text.replace("[About this run: ]", "")


def recorded_arm(settings_history) -> str | None:
    """The knock-out arm a stored run's first attempt recorded, or None."""
    return first_attempt_arm(settings_history, "knock_out")


def first_attempt_arm(settings_history, key: str) -> str | None:
    """The arm named under `key` in the settings a stored run's first
    attempt recorded, or None."""
    for attempt in settings_history or ():
        found = ((attempt or {}).get("settings") or {}).get(key)
        if isinstance(found, dict) and isinstance(found.get("arm"), str):
            return found["arm"]
        return None
    return None


__all__ = [
    "ARMS", "BRANCH_STAGES", "BY_ARM", "KNOCK_OUTS", "KnockOut",
    "WITHOUT_ASSUMPTIONS", "WITHOUT_COMPLETENESS", "WITHOUT_CRITIQUE",
    "WITHOUT_GROUNDING", "WITHOUT_PLAN", "WITHOUT_REVISION",
    "WITHOUT_SYNTHESIS", "block", "branch_line", "first_attempt_arm",
    "fresh_line", "newest_point_before", "recorded_arm", "removed_line",
    "settings", "strip_notes", "told",
]
