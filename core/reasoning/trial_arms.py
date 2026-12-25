"""
core/reasoning/trial_arms.py

A study's trial arms (ROADMAP_v3 §115, the owner's ME10-ME14): the pipeline
with ONE PROPOSED CHANGE ADDED, run on a case beside its full pipeline run,
so a blind grader can say whether the change earns its place. The knock-out
arms (knockout.py) are the other half: the pipeline with one pass removed.

WHAT THEY ARE FOR. Five proposals change what a pass is told, and each waits
on a measurement no arm could make, because a knock-out can only take away.
A trial arm is that change built and switched on for one run of a study.
Nothing else switches one on, so every other run is what it was, but for the
settings the owner made of them, each off as shipped (SETTING_OF; §106, SO8;
§110, AD4; §111, DG11; §112, LG21; §116, QA3). A setting gives any run what its arm tries.
With it on the pipeline run beside that arm would be the same run, so
study_run.py refuses the pair.

SIX ARMS (ME10): §106's SO4, §116's QA3, §110's AD3 and §111's DG3 are one
each, and §112's LG4 is two, because its halves run at different points. The plan is
written before Pass 1 reads anything, and the lineage is built from what Pass
1 read, so no plan can see it: `with-wider-queries` has the plan write
searches outside the question's own literature and Pass 1 try them (LG22),
and `with-lineage` hands the lineage to the completeness pass.

HOW A CHANGE REACHES ITS PASS (ME11). As it would ship: its words, files of
their own under prompts/, go at the end of the system prompt of each pass it
names, and two arms also add a block to that pass's input. The words go
through the run's authorization bundle, which every attempt, corrective
retry, batch and resume of a pass already carries, so no route to a pass is
without it. NO OTHER PASS IS TOLD (the owner's choice, unlike ME7): nothing is
missing from the run, and a pass that was told would make the arm measure
something that would not ship.

A TRIAL RUN BRANCHES as a knock-out does (ME12, by ME6's rule): from its case's
pipeline run at the newest save point before the first pass it changes.
`with-rechecked-conclusions` changes the Pass 6a that follows the revision
loop and none within it, so it starts where the loop ended (§111, DG14).

STUDIES ONLY (ME8's rule). The arm is in the run's settings, with a digest of
its text, and in every resume point.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass

from core.reasoning import knockout
from prompts import system_prompts


@dataclass(frozen=True)
class Trial:
    """One arm. `what` says the change in a line a person reads, and
    `proposal` names the decision it tries."""

    arm: str
    what: str
    proposal: str
    #: The stage a run of this arm must branch before, for an arm whose first
    #: change comes later than the first run of the pass it changes.
    before: str | None = None

    @property
    def additions(self) -> dict:
        """{pass id: the text its system prompt gains}, in the order the
        pipeline runs them."""
        return dict(system_prompts.TRIAL_PROMPTS[self.arm])

    @property
    def passes(self) -> tuple:
        """The passes whose prompt gains the arm's words."""
        return tuple(self.additions)

    @property
    def first(self) -> str:
        return self.passes[0]

    def branch_point(self, kept: dict):
        """(stage, point) a run of this arm starts from, or None: a fresh
        run. ME6's rule, on the first pass the arm changes."""
        return knockout.newest_point_before(self.before or self.first, kept)


WITH_WIDER_QUERIES = "with-wider-queries"
WITH_WHOLE_SOURCES = "with-whole-sources"
WITH_PAGES_AT_ONCE = "with-pages-at-once"
WITH_LINEAGE = "with-lineage"
WITH_RECHECK = "with-rechecked-conclusions"
WITH_OUTLINE = "with-outline"

#: Every arm, in the order the pipeline runs the first pass each changes.
TRIALS = (
    Trial(WITH_WIDER_QUERIES,
          "the plan also writes searches outside the question's own "
          "literature, and Pass 1 is told to try them", "§112 LG4"),
    Trial(WITH_WHOLE_SOURCES,
          "Pass 1 is told to read whole sources, asking for a document's pages "
          "together, and to search for a citation rather than recall it, and is "
          "asked once, after its draft, for the pages it left unread", "§116 QA3, QA6"),
    Trial(WITH_PAGES_AT_ONCE,
          "Passes 1, 3a and 6b are told to request a long document's pages in "
          "one reply", "§106 SO4"),
    Trial(WITH_LINEAGE,
          "Pass 3c is given the run's citation lineage and asked what is "
          "missing from it", "§112 LG4"),
    Trial(WITH_RECHECK,
          "a conclusion that rests on a claim the revision loop left LOW or "
          "UNVERIFIED goes through Passes 6a and 6b once more, told which",
          "§111 DG3", before="Pass 6c"),
    Trial(WITH_OUTLINE,
          "the final synthesis is given the draft's outline", "§110 AD3"),
)
BY_ARM = {trial.arm: trial for trial in TRIALS}
ARMS = tuple(BY_ARM)

#: The config.yaml setting that gives any run what an arm tries. Every arm has
#: one since batch 372; one added without is left out of this.
SETTING_OF = {WITH_WIDER_QUERIES: "plan_wider_queries",
              WITH_WHOLE_SOURCES: "read_whole_sources",
              WITH_PAGES_AT_ONCE: "read_pages_together",
              WITH_LINEAGE: "completeness_lineage",
              WITH_RECHECK: "recheck_conclusions",
              WITH_OUTLINE: "synthesis_outline"}

#: The key the plan's searches are asked for under (`with-wider-queries`).
QUERIES_KEY = "out_of_network_queries"


def joined(first: dict, then: dict) -> dict:
    """Two {pass id: words} as one, a pass in both given `first`'s words and
    then `then`'s. A run can have a setting's words and an arm's for one
    pass, and the bundle holds one text for each."""
    return {pass_id: "\n\n".join(words[pass_id] for words in (first, then)
                                 if pass_id in words)
            for pass_id in {**first, **then}}


def digest(additions: dict, setting: str | None = None) -> str:
    """What a run's settings record of the words its passes were given, so
    two runs under two wordings are told apart. Words several passes share
    are read once. `setting` adds what the harness asks that setting's pass
    after it has answered (§116, QA6), which is no pass's prompt and is as
    much of what the run was told."""
    asks = [system_prompts.SETTING_ASKS[setting]] if setting in system_prompts.SETTING_ASKS else []
    words = "\n\n".join(dict.fromkeys([*additions.values(), *asks]))
    return hashlib.sha256(words.encode("utf-8")).hexdigest()[:16]


def added_input(trial: Trial | None, pass_id: str, run) -> tuple[str, str]:
    """(what `trial` adds to the end of `pass_id`'s input, the trace line
    saying so), or ("", "") for a pass whose input it leaves alone. A run
    that has nothing to add says that instead: an arm that changed nothing
    must not read as a change that made no difference."""
    if trial is None or pass_id not in trial.passes:
        return "", ""
    if trial.arm == WITH_LINEAGE:
        from core.reasoning import lineage
        block, said = lineage.completeness_input(run.lineage)
    elif trial.arm == WITH_OUTLINE:
        from core.reasoning import annotated_draft
        block, said = annotated_draft.outline_input(run)
    else:
        return "", ""
    return block, (f"Trial: {pass_id} {said}" + (
        "." if block else ", so this arm changed nothing in its input."))


def wider_queries(plan) -> list:
    """The searches a plan wrote outside the question's own literature."""
    queries = plan.get(QUERIES_KEY) if isinstance(plan, dict) else None
    return queries if isinstance(queries, list) else []


def plan_said(plan) -> str:
    """What the trace says of them, for a run that asked its plan for some."""
    wrote = len(wider_queries(plan))
    return (f"the plan wrote {wrote} search(es) outside the question's own "
            "literature, " + ("which Pass 1 is given with the plan and told to try"
                              if wrote else "so Pass 1 has none to try"))


def fresh_line(trial: Trial, why: str) -> str:
    return (f"Trial: this run is the study arm {trial.arm}, the pipeline with "
            f"one change: {trial.what}. It is a fresh run: {why}.")


def branch_line(trial: Trial, parent: str, where: str) -> str:
    return (f"Trial: this run is the study arm {trial.arm}, the pipeline with "
            f"one change: {trial.what}. It branches from run {parent[:8]} "
            f"{where}: the stages before that are that run's, read back from "
            "its record and threads, and none of them runs again.")


def settings(trial: Trial) -> dict:
    """What run_settings records of the arm. The digest is of the words the
    passes were given, so two runs of one arm under two wordings of it are
    told apart, by a reader and by `--compare-runs`."""
    return {"arm": trial.arm, "passes": list(trial.passes),
            "prompt_sha256": digest(trial.additions, SETTING_OF.get(trial.arm))}


def recorded_arm(settings_history) -> str | None:
    """The trial arm a stored run's first attempt recorded, or None."""
    return knockout.first_attempt_arm(settings_history, "trial")


def study_arm(settings_history) -> str | None:
    """The study arm a stored run was, a knock-out or a trial, or None for
    the pipeline as it ships. What reads every run asks this."""
    return knockout.recorded_arm(settings_history) or recorded_arm(settings_history)


__all__ = [
    "ARMS", "BY_ARM", "QUERIES_KEY", "SETTING_OF", "TRIALS", "Trial",
    "WITH_LINEAGE", "WITH_OUTLINE", "WITH_PAGES_AT_ONCE", "WITH_RECHECK",
    "WITH_WHOLE_SOURCES", "WITH_WIDER_QUERIES", "added_input", "branch_line", "digest", "fresh_line",
    "joined", "plan_said", "recorded_arm", "settings", "study_arm",
    "wider_queries",
]
