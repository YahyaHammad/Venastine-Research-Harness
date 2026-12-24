"""
core/reasoning/study_judge.py

A model that grades a study's answers (ROADMAP_v3 §115, ME18-ME21), beside
the person who does and never in their place. `run` is a generator of
PipelineEvents, as `study_run.run` is, so both shells draw it the same way.

THE JUDGE IS NAMED, AND WROTE NONE OF IT (ME18). The case file's `judge` says
which provider and model. One that wrote or shaped any answer it would grade
is refused before anything is sent: a run's main model, its critic, a member
of its ensemble, any model the run's own totals name, and an agent cell's
model. An answer whose record names no model is left ungraded, because who
wrote it cannot be said. Names are compared and nothing else can be, so one
model under two unrelated names is not caught.

ONE ANSWER A CALL, WITH NO TOOLS (ME19). The judge is given the question, the
case's criteria, the rubric, and one answer blinded as a packet's is. It is
not told that there are arms, or that there are other answers. It answers in
JSON, one value on each question's scale with a reason, or null where it
cannot tell; a reply of another shape is corrected in its own thread, as a
pass's is.

WHAT IT SAID IS KEPT APART (ME20, ME21). `judged` in the study's record holds
it, saved after every answer, with what was asked and which answer it was
asked about. An answer is graded again only when one of those has changed,
and a grade given before the change is counted and left out of the results.
A person's grades stay in their packets, and no figure adds the two together.
Grading says that an answer was graded and not how, so that somebody still
to grade a sample is not told what the model thought.
"""

from __future__ import annotations

import hashlib
import json
import logging
import secrets
import time
from collections import Counter

import credentials
from core import usage_view
from core.loop import RunAgentLoop
from core.reasoning import json_retry, model_table, study, study_grading
from core.reasoning.events import PipelineEvent
from core.reasoning.payload_validation import PayloadShapeError
from prompts import system_prompts
from tools.context import ToolContext

logger = logging.getLogger(__name__)

#: How many answers a refusal or a line names before it says how many more.
_NAMED = 6

#: The clock an answer's wall time is read on. Looked up at each read, so a
#: test can move it.
_clock = time.monotonic


def _line(text: str) -> PipelineEvent:
    return PipelineEvent(kind="trace_line", text=text)


def _digest(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _some(keys) -> str:
    keys = list(keys)
    more = len(keys) - _NAMED
    return ", ".join(keys[:_NAMED]) + (f" and {more} more" if more > 0 else "")


# ---------------------------------------------------------------------------
# Who wrote an answer
# ---------------------------------------------------------------------------

def _name(model: str) -> str:
    """A model's name as two providers would both spell it: without the
    owner a gateway puts before it, and ignoring case."""
    return model.rsplit("/", 1)[-1].strip().casefold()


def _models_of_run(record: dict | None) -> set | None:
    """Every model a stored run says wrote or shaped its report, or None
    when it names none."""
    if record is None:
        return None
    models = set()
    for attempt in record.get("settings_history") or ():
        setup = model_table.setup_of(attempt)
        if setup is None:
            continue
        others = [*setup.ensemble, *([setup.critic] if setup.critic else [])]
        models.update([setup.model, *(model for _provider, model in others)])
    _calls, _seconds, blocks = usage_view.run_totals(record.get("usage"))
    models.update(model for (_provider, model), _tally in blocks)
    return {_name(model) for model in models if model} or None


def _authors(st, state, case, arm, load) -> set | None:
    """Every model that wrote or shaped a cell's answer, or None when the
    record does not say. A branched run's earlier stages are its case's
    pipeline run's, so that run's models are its authors too."""
    found = study.cell(state, case.id, arm)
    if arm not in study.RUN_ARMS:
        return {_name(found["model"])} if found.get("model") else None
    models = _models_of_run(load(found.get("run_id")))
    if models is None or not found.get("branched_from"):
        return models
    parent = _models_of_run(load(found["branched_from"]))
    return None if parent is None else models | parent


# ---------------------------------------------------------------------------
# What it is asked
# ---------------------------------------------------------------------------

def ask(st: study.Study, case: study.Case, text: str, code: str) -> str:
    """The judge's input for one answer. `code` marks where the answer
    starts and ends, and is not in it."""
    lines = ["## The question", "", case.question, ""]
    if case.criteria:
        lines += ["## What a good answer should do", "", case.criteria, ""]
    lines += ["## The grading questions", ""]
    for item in st.rubric:
        lines.append(f"- `{item.id}`: {item.question}")
        lines += [f"  - `{value}`" + (f": {meaning}" if meaning else "")
                  for value, meaning in item.scale]
    lines += ["", "## The answer to grade", "",
              f"Everything between the two lines that say {code} is the "
              "answer.", "", code, text, code]
    return "\n".join(lines)


def _code_for(text: str) -> str:
    while True:
        code = f"ANSWER-{secrets.token_hex(6).upper()}"
        if code not in text:
            return code


def asked_digest(st: study.Study, case: study.Case) -> str:
    """What a grade of `case`'s answers rests on beside the answer: the
    judge, its instructions, and all it is given. One changed is one graded
    by another instrument."""
    judge = st.judge
    return _digest(json.dumps([
        judge.provider, judge.model, judge.effort,
        system_prompts.passes_prompts[system_prompts.JUDGE_ID],
        ask(st, case, "", "")]))


def _shown(text: str) -> str:
    """An answer as the judge sees it, which is as a packet shows it."""
    return study_grading.blind(text) or study_grading.NO_ANSWER


def grades_in(payload, rubric) -> dict:
    """{question id: {"value": one of its scale or None, "reason": text}}
    from the judge's reply. Raises PayloadShapeError naming what is wrong,
    which the judge is then told."""
    where = system_prompts.JUDGE_ID
    given = payload.get("grades") if isinstance(payload, dict) else None
    if not isinstance(given, dict):
        raise PayloadShapeError(
            f'{where}: the top level must be an object whose "grades" is an '
            "object with one entry for each grading question.")
    wanted = [item.id for item in rubric]
    missing = [name for name in wanted if name not in given]
    unknown = sorted(name for name in given if name not in wanted)
    if missing or unknown:
        raise PayloadShapeError(
            f"{where}: \"grades\" must have exactly these entries: "
            f"{', '.join(wanted)}."
            + (f" Missing: {', '.join(missing)}." if missing else "")
            + (f" Not asked for: {', '.join(unknown)}." if unknown else ""))
    found = {}
    for item in rubric:
        entry = given[item.id]
        if not isinstance(entry, dict) or "value" not in entry:
            raise PayloadShapeError(
                f'{where}: {item.id} must be an object with "reason" and "value".')
        reason, value = entry.get("reason"), entry["value"]
        if not isinstance(reason, str) or not reason.strip():
            raise PayloadShapeError(f'{where}: {item.id} needs a "reason", as text.')
        if value is not None:
            if isinstance(value, bool) or not isinstance(value, (str, int, float)):
                raise PayloadShapeError(
                    f"{where}: {item.id}'s value must be one of "
                    f"{', '.join(item.values)}, or null.")
            try:
                value = study_grading.on_scale(item, str(value).strip(), item.id)
            except study.StudyError as e:
                raise PayloadShapeError(f"{where}: {e} Use null if you cannot tell.") from None
        found[item.id] = {"value": value, "reason": reason.strip()}
    return found


# ---------------------------------------------------------------------------
# Grading
# ---------------------------------------------------------------------------

def _refuse_a_judge_it_cannot_ask(st: study.Study) -> None:
    if st.judge is None:
        raise study.StudyError(
            f"{st.path} names no judge. Add the model that is to grade, one "
            "that wrote none of the answers:\n"
            "judge:\n  provider: PROVIDER\n  model: MODEL\n"
            "Nothing was sent.")
    providers = credentials.load_provider_data()
    if st.judge.provider not in providers:
        raise study.StudyError(
            "The case file's judge: "
            + (credentials.unknown_provider_message(st.judge.provider, providers)
               if providers else credentials.no_providers_message())
            + " Nothing was sent.")


def run(st: study.Study, *, held_out: bool = False, activity=None, load=None,
        max_retries: int = json_retry.MAX_JSON_RETRIES):
    """Grade every complete answer the judge has not graded as it now stands,
    one call an answer. The held-out half only when `held_out`, which is
    recorded, because a model tuned against is tuned against whoever grades.
    The record is saved after every answer, so a run stopped anywhere goes on
    where it stopped."""
    load = load or study_grading.load_run
    _refuse_a_judge_it_cannot_ask(st)
    state = study.load_state(st)
    todo, current, unknown, gone, written = [], 0, [], [], []
    judge_name = _name(st.judge.model)
    for case in st.cases:
        if case.held_out and not held_out:
            continue
        for arm in st.arms:
            if not study.is_complete(state, case.id, arm):
                continue
            key = study.cell_key(case.id, arm)
            answer = study_grading.answer_of(study.cell(state, case.id, arm), arm, load)
            if answer is None:
                gone.append(key)
                continue
            authors = _authors(st, state, case, arm, load)
            if authors is None:
                unknown.append(key)
                continue
            if judge_name in authors:
                written.append(key)
            text = _shown(answer)
            if entry_for(st, state, case, arm, text) is not None:
                current += 1
            else:
                todo.append((case, arm, text))
    if written:
        raise study.StudyError(
            f"The judge, {st.judge}, wrote or shaped {len(written)} of the "
            f"answers it would grade ({_some(written)}): it is a main model, a "
            "critic, an ensemble member or the agent there. Name another model "
            "as `judge` in the case file. Nothing was sent.")
    if gone:
        yield _line(f"Study {st.name}: not graded, their runs gone from the "
                    f"store: {_some(gone)}.")
    if unknown:
        yield _line(f"Study {st.name}: not graded, because the record does not "
                    f"say which model wrote them: {_some(unknown)}.")
    if not todo:
        yield _line(f"Study {st.name}: nothing for the judge to grade"
                    + (f"; {current} answer(s) graded already. --study results "
                       "shows its grades." if current else
                       ": no answer is ready. --study status says what has run."))
        return
    yield _line(f"Study {st.name}: {st.judge} is grading {len(todo)} answer(s), "
                "one call each"
                + (f"; {current} graded already" if current else "") + ".")
    if any(case.held_out for case, _arm, _text in todo):
        state["held_out_shown"].append({"at": study.now(), "what": "judge"})
        study.save_part(st, state, "held_out_shown")
    failed = []
    for case, arm, text in todo:
        key = study.cell_key(case.id, arm)
        yield PipelineEvent(kind="study_cell", text=key)
        graded = yield from _grade_one(st, state, case, arm, text,
                                       activity=activity, max_retries=max_retries)
        if not graded:
            failed.append(key)
    done = len(todo) - len(failed)
    yield _line(f"Study {st.name}: {done} answer(s) graded by {st.judge}"
                + (f"; {len(failed)} could not be ({_some(failed)}), and --study "
                   "judge asks about them again" if failed else "")
                + ". --study results shows its grades beside a person's; --study "
                "packet --sample N writes a packet of N questions for a person.")


def _grade_one(st, state, case, arm, text, *, activity, max_retries):
    """Grade one answer and save it; returns whether it was graded. A reply
    that never came back as grades is said and left out, so one answer does
    not end the rest; a call that failed ends the run, as a cell's does."""
    pass_id = system_prompts.JUDGE_ID
    key = study.cell_key(case.id, arm)
    usage = usage_view.RunUsage()
    tallying = usage_view.enter_run(usage)
    previous, _this = usage_view.enter_pass(pass_id)
    began = _clock()
    yield PipelineEvent(kind="pass_start", pass_id=pass_id)
    try:
        grades, thread_id = yield from _asked(st, case, text, activity=activity,
                                              max_retries=max_retries)
    except _NotGrades as e:
        yield PipelineEvent(kind="pass_complete", pass_id=pass_id, ok=False,
                            text="its reply was not grades")
        tokens, _calls, _reported = study.spent(usage.to_dict(0))
        yield _line(f"Study {st.name}: case {case.id}, arm {arm} was not graded, "
                    f"{tokens:,} tokens: {e}")
        return False
    finally:
        usage_view.leave(previous)
        usage_view.leave(tallying)
    seconds = _clock() - began
    usage.ran(pass_id, seconds)
    stored = usage.to_dict(seconds)
    tokens, _calls, _reported = study.spent(stored)
    state["judged"][key] = {
        "grades": {name: entry["value"] for name, entry in grades.items()},
        "reasons": {name: entry["reason"] for name, entry in grades.items()},
        "provider": st.judge.provider,
        "model": st.judge.model,
        "effort": st.judge.effort,
        "asked_sha256": asked_digest(st, case),
        "answer_sha256": _digest(text),
        "thread_id": str(thread_id) if thread_id else None,
        "usage": stored,
        "spent": tokens,
        "seconds": round(seconds, 1),
        "at": study.now(),
    }
    study.save_part(st, state, "judged")
    yield PipelineEvent(kind="pass_complete", pass_id=pass_id, ok=True)
    yield _line(f"Study {st.name}: case {case.id}, arm {arm} graded, {tokens:,} tokens.")
    return True


class _NotGrades(Exception):
    """The judge's replies, corrected as often as a pass's are, were never
    grades. Its own class because a ValueError out of the call itself is
    something else going wrong, and ends the run."""


def _asked(st, case, text, *, activity, max_retries):
    """(grades, thread id) for one answer: one call with no tools, and a
    corrective in the same thread for a reply that is not grades."""
    from core.reasoning.orchestrator import _translate

    pass_id = system_prompts.JUDGE_ID
    setup = {"model": st.judge.model, "pass_id": pass_id,
             "provider_name": st.judge.provider, "effort": st.judge.effort,
             "context": ToolContext(allowed_tools=set()), "activity": activity}
    response = yield from _translate(pass_id, RunAgentLoop.stream_deep_research_mode(
        pass_input=ask(st, case, text, _code_for(text)), **setup))
    thread_id = response.thread_id
    trace: list = []

    def turn(corrective):
        return (yield from _translate(pass_id, RunAgentLoop.stream_deep_research_mode(
            pass_input="", resume_thread=thread_id, follow_up=corrective, **setup)))

    def announce():
        yield from map(_line, trace)
        trace.clear()

    replies = json_retry.stream_until_json(
        response, pass_id, turn, trace=trace, max_retries=max_retries,
        validate=lambda payload: grades_in(payload, st.rubric), announce=announce)
    try:
        raw = yield from replies
    except (PayloadShapeError, json_retry.CutOffAnswer) as e:
        raise _NotGrades(str(e)) from e
    except ValueError as e:
        if isinstance(e.__cause__, json.JSONDecodeError):
            raise _NotGrades(str(e).splitlines()[0]) from e
        raise
    yield from announce()
    return grades_in(json_retry.parse_json_response(raw), st.rubric), thread_id


# ---------------------------------------------------------------------------
# What it said
# ---------------------------------------------------------------------------

def entry_for(st, state, case, arm, text=None) -> dict | None:
    """The judge's grades of a cell as it now stands, or None: none given, or
    given before the judge, what it is asked or the answer changed. `text`
    None leaves the answer unread, for a reader of the record alone."""
    found = state["judged"].get(study.cell_key(case.id, arm))
    if (not isinstance(found, dict) or st.judge is None
            or found.get("asked_sha256") != asked_digest(st, case)):
        return None
    if text is not None and found.get("answer_sha256") != _digest(text):
        return None
    return found


def status_line(st: study.Study, state: dict) -> str:
    """How much of the study its judge has graded, from the record alone."""
    if st.judge is None:
        return (f"Graded by a model: {len(state['judged'])} answer(s), and the case "
                "file names no judge now, so results leaves them out.")
    complete = [(case, arm) for case in st.cases for arm in st.arms
                if study.is_complete(state, case.id, arm)]
    done = sum(entry_for(st, state, case, arm) is not None for case, arm in complete)
    return (f"Graded by a model ({st.judge}): {done} of {len(complete)} complete "
            "answer(s).")


def result_lines(st, state, person: dict, cases, load=None) -> list:
    """The judge's grades of `cases` by arm, and how they compare with the
    person's (`person`, by cell) on the answers both graded. [] for a study
    no model has graded, whose results are then what they always were."""
    load = load or study_grading.load_run
    keys = [study.cell_key(case.id, arm) for case in cases for arm in st.arms]
    held = [key for key in keys if key in state["judged"]]
    if not held:
        return []
    if st.judge is None:
        return [f"  {len(held)} answer(s) were graded by a model too, and the case "
                "file names no judge now, so its grades are not shown."]
    given = {}
    for case in cases:
        for arm in st.arms:
            if not study.is_complete(state, case.id, arm):
                continue
            key = study.cell_key(case.id, arm)
            if key not in state["judged"]:
                continue
            answer = study_grading.answer_of(study.cell(state, case.id, arm), arm, load)
            if answer is not None:
                entry = entry_for(st, state, case, arm, _shown(answer))
                if entry is not None:
                    given[key] = entry
    lines = []
    if given:
        lines.append(f"  Graded by a model, {st.judge}. These are not a person's "
                     "grades, and are counted in none of the figures above:")
        for arm in st.arms:
            lines += _judged_arm_lines(
                st, arm, [entry for key, entry in given.items()
                          if key.rpartition("/")[2] == arm])
    if len(held) > len(given):
        lines.append(f"  {len(held) - len(given)} grade(s) by a model left out: the "
                     "judge, what it is asked or the answer has changed since, or "
                     "the answer's run is gone. --study judge grades what is there.")
    return lines + (_beside(st, given, person) if given else [])


def _judged_arm_lines(st, arm, entries) -> list:
    if not entries:
        return []
    lines = [f"    {arm}: {len(entries)} answer(s) graded"]
    for item in st.rubric:
        values = [entry["grades"].get(item.id) for entry in entries]
        told = [value for value in values if value is not None]
        unsure = len(values) - len(told)
        lines.append(f"      {item.id}: "
                     + "; ".join(filter(None, (
                         study_grading.counted(item, told) if told else "",
                         f"could not tell {unsure}" if unsure else ""))))
    return lines


def _beside(st, given: dict, person: dict) -> list:
    """How often the model gave the answer the person did, question by
    question, over the answers both graded."""
    both = [key for key in given if key in person]
    if not both:
        return ["  No answer here has a person's grades beside the model's, so "
                "nothing says how far to trust it. --study packet --sample N "
                "writes a packet of N questions, chosen at random, for a person."]
    lines = [f"  The model beside the person, on the {len(both)} answer(s) both "
             "graded:"]
    for item in st.rubric:
        pairs = [(person[key][item.id], given[key]["grades"][item.id]) for key in both
                 if item.id in person[key] and given[key]["grades"].get(item.id) is not None]
        if not pairs:
            lines.append(f"    {item.id}: no answer has both")
            continue
        same = sum(theirs == its for theirs, its in pairs)
        text = f"    {item.id}: the same on {same} of {len(pairs)}"
        if item.numeric and same < len(pairs):
            gap = sum(float(its) - float(theirs) for theirs, its in pairs) / len(pairs)
            side = "higher" if gap > 0 else "lower"
            text += (f"; the model's mean is {abs(gap):.2f} {side}" if gap
                     else "; the means are the same")
        apart = Counter(pair for pair in pairs if pair[0] != pair[1])
        if apart:
            text += "; apart: " + ", ".join(
                f"person {theirs} and model {its} ({count})"
                for (theirs, its), count in sorted(apart.items()))
        lines.append(text)
    return lines


__all__ = ["ask", "asked_digest", "entry_for", "grades_in", "result_lines",
           "run", "status_line"]
