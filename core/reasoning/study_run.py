"""
core/reasoning/study_run.py

Running a study's cells (ROADMAP_v3 §115, ME3). `run` is a generator of
PipelineEvents, so the CLI prints a study as it prints a research run and
the TUI draws it in the same panel; a cell starting is a `study_cell`
event, which a shell reads as a new run beginning.

A PIPELINE CELL IS AN ORDINARY RESEARCH RUN: stored like any other, its
files written, resumable, and comparable with `--compare-runs`. It runs
unattended, with nothing granted and no §20 review, so every case is run
the same way whoever is watching and the run's spend is the pipeline's
ten passes. A cell whose run failed or was stopped is RESUMED by the next
`--study run`, not started again.

AN AGENT CELL is one agent loop on the case's question, through the pass
entry point with the baseline's own prompt (`system_prompts.BASELINE_ID`):
the same research tools a pass has, the same headless rules, and the main
provider, model and effort the case's pipeline run recorded. Its budget is
what that run spent, input and output tokens as the provider reported
them, and its own spend is counted the same way (`usage_view`), so the two
figures compare. The loop's cap is checked after each call, so a cell can
end one call past it. `agent` stops when the model has answered (owner:
the cap alone is the default). `agent-pushed` sends `BASELINE_PUSH` after
each answer, while the next round would fit in what is left, and keeps the
last complete answer. An agent cell stopped part way runs again from the
start: nothing of an unfinished cell is kept.

A KNOCK-OUT CELL (ROADMAP_v3 §115, ME5-ME9) is a research run without one
pass, run as the pipeline cell is -- unattended, nothing granted, no
review -- on the main model and effort its case's pipeline run recorded
(ME9). It branches from that run at the newest save point before the
removed pass, which the pipeline cell kept in the study's folder (ME6), so
only the stages from there on run; with no such point it is a fresh run,
and both its line and the record say which. Stopped part way, it is
resumed as a pipeline cell is, still without its pass.

A TRIAL CELL (ME10-ME14) is a research run with one proposed change added, and
runs by every rule a knock-out cell does. Two of them can have nothing to
change, and their cell is then `not_applicable` instead of a run that would be
the pipeline over again: `with-lineage` where the case's pipeline run has no
citation lineage, and `with-rechecked-conclusions` where no conclusion of that
run rests on a weak claim (§111 DG14). A study that names `with-lineage` is
also refused before anything is spent while `scholar_lookup` is off and a
pipeline run is still to come.
"""

from __future__ import annotations

import logging
import time
from uuid import UUID

import config
from core import second_model, usage_view
from core.loop import RunAgentLoop
from core.reasoning import claim_graph, knockout, model_table, study, trial_arms
from core.reasoning.events import PipelineEvent
from prompts import system_prompts

logger = logging.getLogger(__name__)

#: How many rounds an `agent-pushed` cell runs at most. The budget is what
#: ends a round normally; this bounds a model that answers every round in a
#: few tokens, which a budget of millions would let go on for hundreds.
MAX_PUSH_ROUNDS = 10

#: What an agent cell's stop is called, by the loop's stop reason.
_STOPS = {
    "complete": "answered",
    "token_budget_exceeded": "stopped at the budget",
    "max_steps_reached": "stopped at the step limit",
    "max_tokens": "cut off at the output ceiling",
    "cancelled": "cancelled",
    "refused": "stopped by the provider for its content",
}
ANSWERED = _STOPS["complete"]

#: The clock a cell's wall time is read on. Looked up at each read, so a
#: test can move it.
_clock = time.monotonic


def _line(text: str) -> PipelineEvent:
    return PipelineEvent(kind="trace_line", text=text)


@second_model.never_used
def run(st: study.Study, *, provider_name: str, model: str, effort=None,
        ensemble_mode=None, ensemble_n=None, activity=None, pipeline=None,
        write_artifacts=None):
    """Every cell the study has not finished, case by case and each case's
    pipeline first. `pipeline` and `write_artifacts` are the orchestrator's
    and the output writer's, and a test's stand-ins.

    The record is saved after every cell, and as a pipeline cell's run
    starts, so a study stopped anywhere goes on where it stopped."""
    if pipeline is None:
        from core.reasoning.orchestrator import stream_deep_research_pipeline
        pipeline = stream_deep_research_pipeline
    if write_artifacts is None:
        from core.reasoning.output_writer import write_run_artifacts
        write_artifacts = write_run_artifacts
    state = study.load_state(st)
    todo = study.missing_cells(st, state)
    total = len(st.cases) * len(st.arms)
    if not todo:
        yield _line(_all_run(st, state))
        return
    _refuse_a_lineage_that_cannot_be(st, state)
    _refuse_a_change_every_run_has(st, state)
    yield _line(f"Study {st.name}: {len(todo)} of {total} cell(s) to run.")
    skipped = 0
    for case, arm in todo:
        yield PipelineEvent(kind="study_cell", text=study.cell_key(case.id, arm))
        yield _line(f"Study {st.name}: case {case.id}, arm {arm}.")
        if arm == study.PIPELINE:
            yield from _pipeline_cell(
                st, state, case, pipeline=pipeline,
                write_artifacts=write_artifacts, provider_name=provider_name,
                model=model, effort=effort, ensemble_mode=ensemble_mode,
                ensemble_n=ensemble_n, activity=activity)
        elif arm in study.RUN_ARMS:
            ran = yield from _arm_cell(
                st, state, case, arm, pipeline=pipeline,
                write_artifacts=write_artifacts, ensemble_mode=ensemble_mode,
                ensemble_n=ensemble_n, activity=activity)
            skipped += not ran
        else:
            ran = yield from _agent_cell(st, state, case, arm, activity=activity)
            skipped += not ran
    left = len(study.missing_cells(st, state))
    if left:
        yield _line(f"Study {st.name}: {left} cell(s) could not run "
                    f"({skipped} skipped above); --study status lists them.")
    else:
        yield _line(_all_run(st, state))


def _all_run(st, state) -> str:
    apart = sum(study.not_applicable(state, case.id, arm)
                for case in st.cases for arm in st.arms)
    total = len(st.cases) * len(st.arms)
    return (f"Study {st.name}: all {total} cell(s) have run"
            + (f", {apart} of them not applicable" if apart else "")
            + "; --study packet makes the grading packet.")


def _refuse_a_lineage_that_cannot_be(st, state) -> None:
    """Refuse a study that names `with-lineage` with `scholar_lookup` off and
    a pipeline cell not yet started (ME14). Those runs would have no
    citation lineage, so the arm would have nothing to change in any of
    them, and the study would say so only after paying for them."""
    if trial_arms.WITH_LINEAGE not in st.arms or config.SCHOLAR_LOOKUP:
        return
    if any(study.cell(state, case.id, study.PIPELINE) is None for case in st.cases):
        raise study.StudyError(
            f"The {trial_arms.WITH_LINEAGE} arm needs the citation lineage, "
            "which a run builds only while scholar_lookup is on, and it is "
            "off. Set scholar_lookup: true in config.yaml before the pipeline "
            f"runs, or take {trial_arms.WITH_LINEAGE} out of the case file's "
            "arms. Nothing was run.")


def _refuse_a_change_every_run_has(st, state) -> None:
    """Refuse a study that names a trial arm whose setting is on, with a
    pipeline cell not yet started (§110, AD4; §112, LG21). Those pipeline runs
    would be given the change as well, so the arm would be compared with
    itself."""
    if all(study.cell(state, case.id, study.PIPELINE) is not None for case in st.cases):
        return
    for arm in st.arms:
        key = trial_arms.SETTING_OF.get(arm)
        if key is None or not getattr(config, key.upper()):
            continue
        raise study.StudyError(
            f"The {arm} arm is the pipeline with one change: "
            f"{trial_arms.BY_ARM[arm].what}. {key} is on, which makes that "
            "change in every run, so the pipeline run beside it would be the "
            f"same. Set {key}: false in config.yaml before the pipeline runs, "
            f"or take {arm} out of the case file's arms. Nothing was run.")


# ---------------------------------------------------------------------------
# The pipeline arm
# ---------------------------------------------------------------------------

def _pipeline_cell(st, state, case, *, pipeline, write_artifacts,
                   provider_name, model, effort, ensemble_mode, ensemble_n,
                   activity):
    from core.reasoning.pipeline_storage import load_pipeline_run
    from core.reasoning.resume import ResumeRefused

    key = study.cell_key(case.id, study.PIPELINE)
    found = study.cell(state, case.id, study.PIPELINE)
    resume = None

    def keep(stage, point):
        # ROADMAP_v3 §115 (ME6): for a study's arm to branch from.
        study.keep_point(st, case.id, stage, point)
    if found and found.get("run_id"):
        stored = _stored_run(load_pipeline_run, found["run_id"])
        if stored is not None and stored.get("status") == "complete":
            # Finished after the record was last saved: the study stopped
            # between the run's end and its own save.
            _complete_pipeline(st, state, key, case, found["run_id"])
            yield _line(f"Study {st.name}: case {case.id}'s pipeline run "
                        f"{found['run_id'][:8]} had already finished.")
            return
        if stored is not None:
            resume = UUID(found["run_id"])
            yield _line(f"Study {st.name}: resuming case {case.id}'s "
                        f"pipeline run {found['run_id'][:8]} where it stopped.")
        else:
            yield _line(f"Study {st.name}: case {case.id}'s pipeline run "
                        f"{found['run_id'][:8]} is no longer in the run "
                        "store; starting the cell again.")
    try:
        run = yield from _pipeline_events(
            st, state, key, case, pipeline(
                user_query=case.question, model=model,
                provider_name=provider_name, ensemble_mode=ensemble_mode,
                ensemble_n=ensemble_n, authorization=None, review=None,
                subagent_review=False, effort=effort, activity=activity,
                resume=resume, ask=None, unattended=True, keep_points=keep))
    except ResumeRefused as refused:
        # Refused before anything changed, and the run stays in the store
        # as it was; the cell starts again rather than ending the study.
        yield _line(f"Study {st.name}: case {case.id}'s pipeline run "
                    f"{str(resume)[:8]} cannot be resumed ({refused}); "
                    "starting the cell again. The old run is kept.")
        replaced = list(found.get("replaced", [])) + [found["run_id"]]
        state["cells"][key] = {"status": "started", "replaced": replaced,
                               "question_sha256": study.question_digest(case.question)}
        study.save_part(st, state, "cells")
        run = yield from _pipeline_events(
            st, state, key, case, pipeline(
                user_query=case.question, model=model,
                provider_name=provider_name, ensemble_mode=ensemble_mode,
                ensemble_n=ensemble_n, authorization=None, review=None,
                subagent_review=False, effort=effort, activity=activity,
                resume=None, ask=None, unattended=True, keep_points=keep))
    yield from _write_files(st, run, write_artifacts)
    _complete_pipeline(st, state, key, case, str(run.run_id))


def _write_files(st, run, write_artifacts):
    try:
        write_artifacts(run)
    except Exception:  # noqa: BLE001 -- a disk failure must not lose the cell
        logger.exception("Could not write a study cell's run files")
        yield _line(f"Study {st.name}: could not write the files of run "
                    f"{str(run.run_id)[:8]}; the run itself is stored.")


def _pipeline_events(st, state, key, case, events):
    """Pass a pipeline run's events on, recording its id the moment it is
    known, and return the finished run."""
    run = None
    for event in events:
        if event.kind == "run_started":
            entry = dict(state["cells"].get(key) or {})
            entry.update(status="started", run_id=str(event.text),
                         question_sha256=study.question_digest(case.question))
            state["cells"][key] = entry
            study.save_part(st, state, "cells")
        elif event.kind == "run_complete":
            run = event.run
        yield event
    if run is None:
        # The drainer's contract: a pipeline that ends without its terminal
        # event has a bug, and recording the cell would hide it.
        raise RuntimeError("the pipeline ended without a run_complete event")
    return run


def _stored_run(load, run_id: str):
    try:
        return load(UUID(run_id))
    except ValueError:
        return None


def _complete_pipeline(st, state, key, case, run_id: str) -> None:
    """Record a run cell -- the pipeline's, or an arm's -- as complete,
    keeping what its entry already says."""
    entry = dict(state["cells"].get(key) or {})
    entry.update(status="complete", run_id=run_id, finished_at=study.now(),
                 question_sha256=study.question_digest(case.question))
    state["cells"][key] = entry
    study.save_part(st, state, "cells")


# ---------------------------------------------------------------------------
# The knock-out and trial arms (ROADMAP_v3 §115, ME5-ME14)
# ---------------------------------------------------------------------------

#: The passes an arm with a setting changes that a run does in parts, a batch
#: or a round at a time, with a resume keeping the parts done (§104, OC11). For
#: each: the last stage done before its first part, and the first stage whose
#: end says there are no more parts to come.
_IN_PARTS = {"Pass 3a": ("D0", "Pass 3a"), "Pass 6a": ("D1", "Pass 6c"),
             "Pass 6b": ("Pass 6a", "Pass 6c")}


def _settings_for(history, pass_id: str) -> list:
    """The settings of every attempt whose words `pass_id` may have been given.

    For a pass done in one call, the last attempt to start before it was done:
    a later attempt went on from after it, and what its settings say of the
    pass was never used. A pass done in parts can have had one from each of
    several attempts, so it is every attempt that started before the last part
    and got as far as the first. An attempt records the stage it started
    after and not the round, so one that started after a round of Pass 6b
    counts whether or not another round followed."""
    from core.reasoning import resume

    ready, over = map(resume.position, _IN_PARTS.get(pass_id, (pass_id, pass_id)))
    attempts = list(history or ())
    starts = [resume.position(attempt.get("after_stage")) for attempt in attempts]
    return [attempt.get("settings") or {}
            for attempt, start, then in zip(attempts, starts, [*starts[1:], None])
            if start < over and (then is None or then >= ready)]


def _nothing_to_change(arm: str, record: dict) -> str | None:
    """Why `arm` would change nothing in a case whose pipeline run is
    `record`, or None: that run was given the change already, by the arm's
    setting (§106, SO8; §110, AD4; §111, DG11; §112, LG21; §116, QA3), or it
    has no lineage to hand over (ME14), or no conclusion to send back (§111,
    DG14).
    A run's last save point holds the lineage it built."""
    key = trial_arms.SETTING_OF.get(arm)
    if key and any(key in given for pass_id in trial_arms.BY_ARM[arm].passes
                   for given in _settings_for(record.get("settings_history"), pass_id)):
        return f"its pipeline run was given that change already: {key} was on"
    if arm == trial_arms.WITH_RECHECK and not claim_graph.to_recheck(record.get("claims")):
        return ("no conclusion of its pipeline run names as a premise a claim "
                "that run left LOW or UNVERIFIED")
    if arm != trial_arms.WITH_LINEAGE:
        return None
    lineage = (record.get("resume") or {}).get("lineage")
    if isinstance(lineage, dict) and lineage.get("seeds"):
        return None
    return ("its pipeline run has no citation lineage: scholar_lookup was off, "
            "or OpenAlex has no record of a paper that run read or cited")


def _arm_cell(st, state, case, arm, *, pipeline, write_artifacts,
              ensemble_mode, ensemble_n, activity):
    """Run one knock-out or trial cell; returns whether it ran (False when
    its case's pipeline run is not there to match, which is said why)."""
    from core.reasoning.pipeline_storage import load_pipeline_run
    from core.reasoning.resume import ResumeRefused, describe_stage

    if arm in knockout.BY_ARM:
        how, named = knockout.BY_ARM[arm], {"knock_out": arm}
        before = how.what
    else:
        how, named = trial_arms.BY_ARM[arm], {"trial": arm}
        before = f"{how.first}, the first pass it changes"
    key = study.cell_key(case.id, arm)
    matched = yield from _matched_pipeline_run(
        st, state, case, arm, load_pipeline_run,
        why_incomplete="this arm is matched to it")
    if matched is None:
        return False
    parent, record, (provider_name, model, effort), _budget = matched
    why = _nothing_to_change(arm, record)
    if why is not None:
        state["cells"][key] = {
            "status": study.NOT_APPLICABLE, "reason": why,
            "pipeline_run": parent, "finished_at": study.now(),
            "question_sha256": study.question_digest(case.question)}
        study.save_part(st, state, "cells")
        yield _line(f"Study {st.name}: case {case.id}, arm {arm} does not apply: "
                    f"{why}. The case is graded without it.")
        return True

    found = study.cell(state, case.id, arm)
    resume = None
    if found and found.get("run_id"):
        stored = _stored_run(load_pipeline_run, found["run_id"])
        if stored is not None and stored.get("status") == "complete":
            _complete_pipeline(st, state, key, case, found["run_id"])
            yield _line(f"Study {st.name}: case {case.id}'s {arm} run "
                        f"{found['run_id'][:8]} had already finished.")
            return True
        if stored is not None:
            resume = UUID(found["run_id"])
            yield _line(f"Study {st.name}: resuming case {case.id}'s {arm} run "
                        f"{found['run_id'][:8]} where it stopped.")
        else:
            yield _line(f"Study {st.name}: case {case.id}'s {arm} run "
                        f"{found['run_id'][:8]} is no longer in the run "
                        "store; starting the cell again.")

    def started(branch):
        """The cell's entry before its run starts, saying how it begins."""
        stage = branch[1]["stage"] if branch else None
        state["cells"][key] = {
            "status": "started",
            "question_sha256": study.question_digest(case.question),
            "branched_from": parent if branch else None,
            "after_stage": stage,
            "replaced": list((found or {}).get("replaced", []))
                        + ([found["run_id"]] if found and found.get("run_id")
                           and resume is None else []),
        }
        study.save_part(st, state, "cells")

    def call(resume_id, branch):
        return pipeline(
            user_query=case.question, model=model, provider_name=provider_name,
            ensemble_mode=ensemble_mode, ensemble_n=ensemble_n,
            authorization=None, review=None, subagent_review=False,
            effort=effort, activity=activity, resume=resume_id, ask=None,
            unattended=True, branch=branch, **named)

    branch = None
    if resume is None:
        chosen = how.branch_point(study.kept_points(st, case.id, parent))
        if chosen is not None:
            stage, point = chosen
            branch = (parent, point)
            yield _line(f"Study {st.name}: case {case.id}, arm {arm} branches "
                        f"from pipeline run {parent[:8]} "
                        f"{describe_stage(stage, int(point.get('round') or 0))}.")
        else:
            yield _line(f"Study {st.name}: case {case.id}, arm {arm} is a fresh "
                        "run: " + ("the plan is the first pass"
                                   if how.first == "Pass 0" else
                                   f"pipeline run {parent[:8]} kept no save "
                                   f"point before {before}") + ".")
        started(branch)
    try:
        run = yield from _pipeline_events(st, state, key, case,
                                          call(resume, branch))
    except ResumeRefused as refused:
        # Refused before anything changed: a run that cannot be resumed, or
        # a pipeline run that cannot be read back to branch from. The cell
        # starts again as a fresh run rather than ending the study.
        what = (f"its run {str(resume)[:8]} cannot be resumed" if resume
                else f"pipeline run {parent[:8]} cannot be branched from")
        yield _line(f"Study {st.name}: case {case.id}, arm {arm}: {what} "
                    f"({refused}); starting it again as a fresh run.")
        resume = None
        started(None)
        run = yield from _pipeline_events(st, state, key, case, call(None, None))
    yield from _write_files(st, run, write_artifacts)
    _complete_pipeline(st, state, key, case, str(run.run_id))
    yield _line(f"Study {st.name}: case {case.id}, arm {arm}: run "
                f"{str(run.run_id)[:8]} complete.")
    return True


# ---------------------------------------------------------------------------
# The agent arms
# ---------------------------------------------------------------------------

def matched_setup(record: dict):
    """(provider, model, effort) the run's every attempt started with, or
    None when they differ or none is recorded: an agent matched to a run
    whose model changed on resume would be matched to neither model."""
    setups = {model_table.setup_of(attempt)
              for attempt in record.get("settings_history") or ()}
    if len(setups) != 1 or None in setups:
        return None
    setup = next(iter(setups))
    return setup.provider, setup.model, setup.effort


def _matched_pipeline_run(st, state, case, arm, load_pipeline_run, *,
                          why_incomplete: str, need_budget: bool = False):
    """Load the completed pipeline run, its matched setup (and token budget
    when `need_budget`) for `case`, yielding the skip reason and returning
    None if any prerequisite is missing."""
    pipeline_cell = study.cell(state, case.id, study.PIPELINE)
    if not study.is_complete(state, case.id, study.PIPELINE):
        yield _line(f"Study {st.name}: case {case.id}, arm {arm} skipped: its "
                    f"pipeline run has not finished, and {why_incomplete}.")
        return None
    parent = pipeline_cell["run_id"]
    record = _stored_run(load_pipeline_run, parent)
    if record is None:
        yield _line(f"Study {st.name}: case {case.id}, arm {arm} skipped: "
                    f"pipeline run {parent[:8]} is no longer in the run store.")
        return None
    budget_info = None
    if need_budget:
        budget_info = study.spent(record.get("usage"))
        if budget_info[0] <= 0:
            yield _line(f"Study {st.name}: case {case.id}, arm {arm} skipped: "
                        f"pipeline run {parent[:8]} recorded no "
                        "token counts, so there is no budget to match.")
            return None
    # ME9: the setup the pipeline run recorded, which a branch's earlier
    # stages ran on, never whatever the shell has now.
    setup = matched_setup(record)
    if setup is None:
        yield _line(f"Study {st.name}: case {case.id}, arm {arm} skipped: "
                    f"pipeline run {parent[:8]} recorded no "
                    "single main model and effort to match.")
        return None
    return parent, record, setup, budget_info


def _agent_cell(st, state, case, arm, *, activity):
    """Run one agent cell; returns whether it ran (False when it could not
    be matched to its case's pipeline run, which is said why)."""
    from core.reasoning.orchestrator import _translate
    from core.reasoning.pipeline_storage import load_pipeline_run

    matched = yield from _matched_pipeline_run(
        st, state, case, arm, load_pipeline_run,
        why_incomplete="its budget is what that run spent", need_budget=True)
    if matched is None:
        return False
    parent, _record, (provider_name, model, effort), (budget, calls, reported) = matched
    budget_note = ("" if reported == calls else
                   f"from {reported} of {calls} calls; the rest reported no counts")

    usage = usage_view.RunUsage()
    tallying = usage_view.enter_run(usage)
    previous, _this = usage_view.enter_pass(system_prompts.BASELINE_ID)
    began = _clock()
    try:
        outcome = yield from _agent_rounds(
            _translate, case.question, arm, budget, usage,
            provider_name=provider_name, model=model, effort=effort,
            activity=activity)
    finally:
        usage_view.leave(previous)
        usage_view.leave(tallying)
    seconds = _clock() - began
    usage.ran(system_prompts.BASELINE_ID, seconds)
    stored = usage.to_dict(seconds)
    tokens, _calls, _reported = study.spent(stored)
    answer, thread_id, stop, rounds, push_stop = outcome
    state["cells"][study.cell_key(case.id, arm)] = {
        "status": "complete",
        "question_sha256": study.question_digest(case.question),
        "answer": answer,
        "thread_id": str(thread_id) if thread_id else None,
        "stop": stop,
        "rounds": rounds,
        "push_stop": push_stop,
        "budget": budget,
        "budget_note": budget_note,
        "spent": tokens,
        "usage": stored,
        "seconds": round(seconds, 1),
        "pipeline_run": parent,
        "provider": provider_name,
        "model": model,
        "effort": effort,
        "prompt_sha256": _digest(system_prompts.passes_prompts[system_prompts.BASELINE_ID]),
        "push_sha256": (_digest(system_prompts.BASELINE_PUSH)
                        if arm == study.AGENT_PUSHED else None),
        "finished_at": study.now(),
    }
    study.save_part(st, state, "cells")
    yield _line(f"Study {st.name}: case {case.id}, arm {arm}: {stop}, "
                f"{tokens:,} of {budget:,} tokens"
                + (f", {rounds} round(s) ({push_stop})" if push_stop else "")
                + ".")
    return True


def _agent_rounds(translate, question, arm, budget, usage, *, provider_name,
                  model, effort, activity):
    """(answer, thread id, stop, rounds, why the pushing stopped)."""
    pass_id = system_prompts.BASELINE_ID
    yield PipelineEvent(kind="pass_start", pass_id=pass_id)
    response = yield from translate(pass_id, RunAgentLoop.stream_deep_research_mode(
        pass_input=question, model=model, pass_id=pass_id,
        provider_name=provider_name, effort=effort, activity=activity,
        max_total_tokens=budget))
    answer = (response.text or "").strip()
    stop = _stop(response, answer)
    thread_id = response.thread_id
    rounds, push_stop = 1, None
    if arm == study.AGENT_PUSHED:
        push_stop = "the first answer did not finish" if stop != ANSWERED else None
        before = 0
        while push_stop is None:
            used, _calls, _reported = study.spent(usage.to_dict(0))
            last = used - before
            if rounds >= MAX_PUSH_ROUNDS:
                push_stop = f"the round limit, {MAX_PUSH_ROUNDS}"
            elif used + last > budget:
                push_stop = "the next round would pass the budget"
            if push_stop is not None:
                break
            before = used
            reply = yield from translate(pass_id, RunAgentLoop.stream_deep_research_mode(
                pass_input="", model=model, pass_id=pass_id,
                provider_name=provider_name, effort=effort, activity=activity,
                max_total_tokens=budget - used, resume_thread=thread_id,
                follow_up=system_prompts.BASELINE_PUSH))
            rounds += 1
            text = (reply.text or "").strip()
            round_stop = _stop(reply, text)
            if round_stop != ANSWERED:
                push_stop = (f"round {rounds} {round_stop}; the answer "
                             "before it is kept")
            elif text == answer:
                push_stop = f"round {rounds} returned the answer unchanged"
            else:
                answer = text
    yield PipelineEvent(kind="pass_complete", pass_id=pass_id, ok=True)
    return answer, thread_id, stop, rounds, push_stop


def _stop(response, text: str) -> str:
    reason = getattr(response, "stop_reason", "complete")
    if reason == "complete" and not text:
        return "answered with no text"
    return _STOPS.get(reason, str(reason))


def _digest(text: str) -> str:
    return study.question_digest(text)[:16]


__all__ = ["ANSWERED", "MAX_PUSH_ROUNDS", "matched_setup", "run"]
