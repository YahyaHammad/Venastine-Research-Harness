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
"""

from __future__ import annotations

import hashlib
import logging
import time
from uuid import UUID

from core import usage_view
from core.loop import RunAgentLoop
from core.reasoning import model_table, study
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
}
ANSWERED = _STOPS["complete"]

#: The clock a cell's wall time is read on. Looked up at each read, so a
#: test can move it.
_clock = time.monotonic


def _line(text: str) -> PipelineEvent:
    return PipelineEvent(kind="trace_line", text=text)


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
    total = study.cell_count(st)
    if not todo:
        yield _line(f"Study {st.name}: all {total} cell(s) have run; "
                    "--study packet makes the grading packet.")
        return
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
        else:
            ran = yield from _agent_cell(st, state, case, arm, activity=activity)
            skipped += not ran
    left = len(study.missing_cells(st, state))
    if left:
        yield _line(f"Study {st.name}: {left} cell(s) could not run "
                    f"({skipped} skipped above); --study status lists them.")
    else:
        yield _line(f"Study {st.name}: all {total} cell(s) have run; "
                    "--study packet makes the grading packet.")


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
                resume=resume, ask=None, unattended=True, **_planting(case)))
    except ResumeRefused as refused:
        # Refused before anything changed, and the run stays in the store
        # as it was; the cell starts again rather than ending the study.
        yield _line(f"Study {st.name}: case {case.id}'s pipeline run "
                    f"{str(resume)[:8]} cannot be resumed ({refused}); "
                    "starting the cell again. The old run is kept.")
        replaced = list(found.get("replaced", [])) + [found["run_id"]]
        state["cells"][key] = {"status": "started", "replaced": replaced,
                               **_digests(case)}
        study.save_state(st, state)
        run = yield from _pipeline_events(
            st, state, key, case, pipeline(
                user_query=case.question, model=model,
                provider_name=provider_name, ensemble_mode=ensemble_mode,
                ensemble_n=ensemble_n, authorization=None, review=None,
                subagent_review=False, effort=effort, activity=activity,
                resume=None, ask=None, unattended=True, **_planting(case)))
    try:
        write_artifacts(run)
    except Exception:  # noqa: BLE001 -- a disk failure must not lose the cell
        logger.exception("Could not write a study cell's run files")
        yield _line(f"Study {st.name}: could not write the files of run "
                    f"{str(run.run_id)[:8]}; the run itself is stored.")
    _complete_pipeline(st, state, key, case, str(run.run_id))


def _pipeline_events(st, state, key, case, events):
    """Pass a pipeline run's events on, recording its id the moment it is
    known, and return the finished run."""
    run = None
    for event in events:
        if event.kind == "run_started":
            entry = dict(state["cells"].get(key) or {})
            entry.update(status="started", run_id=str(event.text),
                         **_digests(case))
            state["cells"][key] = entry
            study.save_state(st, state)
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
    entry = dict(state["cells"].get(key) or {})
    entry.update(status="complete", run_id=run_id, finished_at=study.now(),
                 **_digests(case))
    state["cells"][key] = entry
    study.save_state(st, state)


def _digests(case) -> dict:
    """What a pipeline cell records it ran with: the question, and for a
    planted case the plant (ROADMAP_v4 §158), so a changed one is refused
    rather than graded as the same case."""
    found = {"question_sha256": study.question_digest(case.question)}
    if case.planted:
        found["planted_sha256"] = study.planted_digest(case)
    return found


def _planting(case) -> dict:
    """The pipeline's `planted` argument, given only for a planted case, so
    every other cell calls the pipeline exactly as before."""
    return {"planted": case.planted.planting()} if case.planted else {}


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


def _agent_cell(st, state, case, arm, *, activity):
    """Run one agent cell; returns whether it ran (False when it could not
    be matched to its case's pipeline run, which is said why)."""
    from core.reasoning.orchestrator import _translate
    from core.reasoning.pipeline_storage import load_pipeline_run

    pipeline_cell = study.cell(state, case.id, study.PIPELINE)
    if not study.is_complete(state, case.id, study.PIPELINE):
        yield _line(f"Study {st.name}: case {case.id}, arm {arm} skipped: its "
                    "pipeline run has not finished, and its budget is what "
                    "that run spent.")
        return False
    record = _stored_run(load_pipeline_run, pipeline_cell["run_id"])
    if record is None:
        yield _line(f"Study {st.name}: case {case.id}, arm {arm} skipped: "
                    f"pipeline run {pipeline_cell['run_id'][:8]} is no longer "
                    "in the run store.")
        return False
    budget, calls, reported = study.spent(record.get("usage"))
    if budget <= 0:
        yield _line(f"Study {st.name}: case {case.id}, arm {arm} skipped: "
                    f"pipeline run {pipeline_cell['run_id'][:8]} recorded no "
                    "token counts, so there is no budget to match.")
        return False
    setup = matched_setup(record)
    if setup is None:
        yield _line(f"Study {st.name}: case {case.id}, arm {arm} skipped: "
                    f"pipeline run {pipeline_cell['run_id'][:8]} recorded no "
                    "single main model and effort to match.")
        return False
    provider_name, model, effort = setup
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
        "pipeline_run": pipeline_cell["run_id"],
        "provider": provider_name,
        "model": model,
        "effort": effort,
        "prompt_sha256": _digest(system_prompts.passes_prompts[system_prompts.BASELINE_ID]),
        "push_sha256": (_digest(system_prompts.BASELINE_PUSH)
                        if arm == study.AGENT_PUSHED else None),
        "finished_at": study.now(),
    }
    study.save_state(st, state)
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
            if _stop(reply, text) != ANSWERED:
                push_stop = (f"round {rounds} {_stop(reply, text)}; the answer "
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
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


__all__ = ["ANSWERED", "MAX_PUSH_ROUNDS", "matched_setup", "run"]
