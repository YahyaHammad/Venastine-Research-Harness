"""
core/reasoning/study.py

A study (ROADMAP_v3 §115, ME3): a case set the user writes, each case run
under named arms and graded blind by an expert. This module is the case
file and the study's own record. `study_run` runs the cells,
`study_grading` makes the grading packet, reads the grades back and
reports, and `study_judge` has a model the case file names grade the
answers too (ME18-ME21).

THE CASE FILE IS THE USER'S, kept outside the repository (the owner's
choice): the researcher's questions and a referee's criteria are theirs.
docs/STUDIES.md gives the format, and docs/study-example.yaml is an
invented example.

THE STUDY'S RECORD is a folder beside the case file, `<stem>.study/`:
state.json says which run or answer each cell is, which packets were made
and their keys, the grades, and every showing of the held-out half. A
grading packet is a folder inside it, and it is the only part to send a
grader, because the key from a code to its arm stays in state.json.

A CELL IS ONE CASE UNDER ONE ARM. `pipeline` is an ordinary research run,
stored like any other; `agent` is one agent loop with the same model,
effort and research tools, capped at the tokens that case's pipeline run
spent; `agent-pushed`, off unless a case file names it, is asked to check
and improve its answer until the next round would not fit in that budget.

THE KNOCK-OUT ARMS (ME5-ME9), each off unless a case file names it, are the
pipeline with one model pass removed: a stored research run too, branched
from the case's pipeline run where that run kept a save point before the
pass (core/reasoning/knockout.py). A pipeline cell keeps those points in
`<stem>.study/points/<case>.json`, whatever arms the file names, so an arm
added to the case file later can still branch.

THE TRIAL ARMS (ME10-ME14), off the same way, are the pipeline with one proposed
change added (core/reasoning/trial_arms.py), run and branched as a knock-out
is. Two of them can have nothing to change in a case: `with-lineage` where the
pipeline run has no citation lineage, and `with-rechecked-conclusions` where no
conclusion of the run rests on a weak claim (§111 DG14). The cell is then
`not_applicable` (ME14), which is an outcome and not a gap: the case is graded
without that arm rather than waiting for a cell that can never run.
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import re
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path

import yaml

from core.reasoning import knockout, trial_arms

PIPELINE = "pipeline"
AGENT = "agent"
AGENT_PUSHED = "agent-pushed"
#: Every arm, in the order a case's cells run: the pipeline first, because
#: the agent arms are matched to its spend and the knock-out and trial arms
#: branch from its run (ROADMAP_v3 §115, ME5, ME6, ME10).
ARMS = (PIPELINE, AGENT, AGENT_PUSHED) + knockout.ARMS + trial_arms.ARMS
#: The arms whose cell is a stored research run, read back for its report
#: and its spend; every other arm's cell holds its own answer.
RUN_ARMS = (PIPELINE,) + knockout.ARMS + trial_arms.ARMS
#: A cell's status when its arm has nothing to change in that case (ME14).
NOT_APPLICABLE = "not_applicable"
#: The arms a case file that names none runs (the owner: pushed-to-spend
#: is available and off by default).
DEFAULT_ARMS = (PIPELINE, AGENT)

#: state.json's format. A record of another number is refused, not guessed.
STATE_VERSION = 1

#: A case's or a rubric question's id: it names a folder in a packet and a
#: column in a grades file, so it is kept to characters both can hold.
_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")

#: The grades file's own columns, which a rubric question cannot be named.
RESERVED_COLUMNS = ("code", "case", "note")

_TOP_KEYS = ("name", "arms", "rubric", "judge", "cases")
_JUDGE_KEYS = ("provider", "model", "effort")
_CASE_KEYS = ("id", "question", "criteria", "held_out")
_RUBRIC_KEYS = ("id", "question", "scale")


class StudyError(Exception):
    """A case file or study record this module will not act on. The
    message says what to change."""


@dataclass(frozen=True)
class RubricItem:
    """One question the grader answers for every answer. `scale` is
    ((value, meaning), ...), each value a string as a grades file holds it;
    a meaning may be empty."""

    id: str
    question: str
    scale: tuple

    @property
    def values(self) -> tuple:
        return tuple(value for value, _meaning in self.scale)

    @property
    def numeric(self) -> bool:
        """Whether every value is a number, so a mean means something."""
        return all(_number(value) is not None for value in self.values)


#: The proposal's four questions (the owner: a case file may set its own).
DEFAULT_RUBRIC = (
    RubricItem("correct", "Is the answer correct?",
               (("0", "wrong"), ("1", "partly correct"), ("2", "correct"))),
    RubricItem("overreach", "Does it claim more than its evidence supports?",
               (("no", ""), ("yes", ""))),
    RubricItem("missed_literature",
               "Does it miss literature an expert would expect it to use?",
               (("no", ""), ("yes", ""))),
    RubricItem("would_cite", "Would you cite it, or rely on it in your own work?",
               (("no", ""), ("yes", ""))),
)


@dataclass(frozen=True)
class Case:
    id: str
    question: str
    criteria: str = ""
    held_out: bool = False


@dataclass(frozen=True)
class Judge:
    """The model a case file names to grade its answers (ME18). `effort`
    None sends none, and the model's own default applies."""

    provider: str
    model: str
    effort: str | None = None

    def __str__(self) -> str:
        return (f"{self.provider} {self.model}"
                + (f", effort {self.effort}" if self.effort else ""))


@dataclass(frozen=True)
class Study:
    path: Path
    name: str
    arms: tuple
    rubric: tuple
    cases: tuple
    judge: Judge | None = None

    @property
    def folder(self) -> Path:
        """The study's record, beside its case file."""
        return self.path.parent / f"{self.path.stem}.study"

    def case(self, case_id: str) -> Case | None:
        return next((c for c in self.cases if c.id == case_id), None)


# ---------------------------------------------------------------------------
# The case file
# ---------------------------------------------------------------------------

def load(path) -> Study:
    """The study a case file describes. Raises StudyError naming what to
    change: an unknown key, a missing question and a repeated id are all
    refused, because a study run on a case file read differently from how
    it was written would be graded for a question nobody asked."""
    path = Path(path).expanduser()
    try:
        text = path.read_text(encoding="utf-8-sig")
    except FileNotFoundError:
        raise StudyError(f"No case file at {path}.") from None
    except OSError as e:
        raise StudyError(
            f"Cannot read the case file {path}: {e.strerror or e}.") from None
    try:
        data = yaml.safe_load(text)
    except yaml.YAMLError as e:
        where = getattr(e, "problem_mark", None)
        line = f" (line {where.line + 1})" if where is not None else ""
        raise StudyError(
            f"The case file {path} is not valid YAML{line}.") from None
    if not isinstance(data, dict):
        raise StudyError(
            f"The case file {path} must be a mapping with a `cases` list; "
            "docs/STUDIES.md shows the format.")
    _known_keys(data, _TOP_KEYS, "the case file")
    name = data.get("name", path.stem)
    if not isinstance(name, str) or not name.strip():
        raise StudyError("`name` must be some text.")
    return Study(path=path.resolve(), name=name.strip(),
                 arms=_arms(data.get("arms")),
                 rubric=_rubric(data.get("rubric")),
                 cases=_cases(data.get("cases")),
                 judge=_judge(data.get("judge")))


def _known_keys(data: dict, allowed, where: str) -> None:
    unknown = sorted(str(key) for key in data if key not in allowed)
    if unknown:
        raise StudyError(
            f"Unknown key(s) in {where}: {', '.join(unknown)}. "
            f"It takes: {', '.join(allowed)}.")


def _arms(value) -> tuple:
    if value is None:
        return DEFAULT_ARMS
    if not isinstance(value, list) or not value:
        raise StudyError(f"`arms` must be a list of: {', '.join(ARMS)}.")
    for arm in value:
        if arm not in ARMS:
            raise StudyError(
                f"Unknown arm {arm!r}. The arms are: {', '.join(ARMS)}.")
    if len(set(value)) != len(value):
        raise StudyError("`arms` names an arm twice.")
    if PIPELINE not in value:
        raise StudyError(
            "Every other arm is matched to the case's pipeline run -- an agent "
            "arm to the tokens it spent, a knock-out or trial arm to the run "
            "it branches from -- so `arms` must include pipeline.")
    return tuple(arm for arm in ARMS if arm in value)


def _rubric(value) -> tuple:
    if value is None:
        return DEFAULT_RUBRIC
    if not isinstance(value, list) or not value:
        raise StudyError("`rubric` must be a list of questions.")
    items, seen = [], set()
    for n, entry in enumerate(value, 1):
        where = f"rubric question {n}"
        if not isinstance(entry, dict):
            raise StudyError(f"{where} must be a mapping with id, question and scale.")
        _known_keys(entry, _RUBRIC_KEYS, where)
        item_id = _an_id(entry.get("id"), where)
        if item_id.lower() in RESERVED_COLUMNS:
            raise StudyError(
                f"{where}: {item_id!r} is a column the grades file uses "
                f"itself ({', '.join(RESERVED_COLUMNS)}); choose another id.")
        if item_id.lower() in seen:
            raise StudyError(f"{where}: the id {item_id!r} is used twice.")
        seen.add(item_id.lower())
        question = entry.get("question")
        if not isinstance(question, str) or not question.strip():
            raise StudyError(f"{where} ({item_id}) needs a `question`.")
        items.append(RubricItem(item_id, question.strip(),
                                _scale(entry.get("scale"), f"{where} ({item_id})")))
    return tuple(items)


def _judge(value) -> Judge | None:
    if value is None:
        return None
    if not isinstance(value, dict):
        raise StudyError("`judge` must be a mapping with provider and model.")
    _known_keys(value, _JUDGE_KEYS, "`judge`")
    given = {}
    for key in _JUDGE_KEYS:
        text = value.get(key)
        if text is None and key == "effort":
            continue
        if not isinstance(text, str) or not text.strip():
            raise StudyError(f"`judge` needs a `{key}`, as some text.")
        given[key] = text.strip()
    if given.get("effort") == "auto":
        # What --effort calls it too: send none.
        del given["effort"]
    return Judge(**given)


def _scale(value, where: str) -> tuple:
    if isinstance(value, dict):
        pairs = list(value.items())
    elif isinstance(value, list):
        pairs = [(entry, "") for entry in value]
    else:
        raise StudyError(
            f"{where} needs a `scale`: a list of the answers a grader may "
            "give, or a mapping from each answer to what it means.")
    if len(pairs) < 2:
        raise StudyError(f"{where}: a scale needs at least two answers.")
    scale, seen = [], set()
    for raw, meaning in pairs:
        if isinstance(raw, bool):
            # YAML 1.1 reads yes, no, true and false unquoted as booleans,
            # and a grades file holds what the grader typed.
            raise StudyError(
                f"{where}: write the answer {str(raw).lower()!r} in quotes; "
                "unquoted, YAML reads yes, no, true and false as booleans.")
        if isinstance(raw, (int, float)):
            if not math.isfinite(raw):
                raise StudyError(f"{where}: {raw!r} is not an answer a grader can give.")
            text = str(raw)
        elif isinstance(raw, str) and raw.strip():
            text = raw.strip()
        else:
            raise StudyError(f"{where}: each answer must be a number or some text.")
        if text in seen:
            raise StudyError(f"{where}: the answer {text!r} is listed twice.")
        seen.add(text)
        if meaning is None:
            meaning = ""
        if not isinstance(meaning, (str, int, float)) or isinstance(meaning, bool):
            raise StudyError(f"{where}: what {text!r} means must be some text.")
        scale.append((text, str(meaning).strip()))
    return tuple(scale)


def _cases(value) -> tuple:
    if not isinstance(value, list) or not value:
        raise StudyError("The case file needs a `cases` list with at least one case.")
    cases, seen = [], set()
    for n, entry in enumerate(value, 1):
        where = f"case {n}"
        if not isinstance(entry, dict):
            raise StudyError(f"{where} must be a mapping with id and question.")
        _known_keys(entry, _CASE_KEYS, where)
        case_id = _an_id(entry.get("id"), where)
        # A case names a folder in each packet, and Windows and macOS
        # folders do not tell `A` from `a`.
        if case_id.lower() in seen:
            raise StudyError(f"{where}: the id {case_id!r} is used twice.")
        seen.add(case_id.lower())
        question = entry.get("question")
        if not isinstance(question, str) or not question.strip():
            raise StudyError(f"{where} ({case_id}) needs a `question`.")
        criteria = entry.get("criteria", "")
        if criteria is None:
            criteria = ""
        if not isinstance(criteria, str):
            raise StudyError(f"{where} ({case_id}): `criteria` must be text.")
        held_out = entry.get("held_out", False)
        if not isinstance(held_out, bool):
            raise StudyError(f"{where} ({case_id}): `held_out` is true or false.")
        cases.append(Case(case_id, question.strip(), criteria.strip(), held_out))
    return tuple(cases)


def _an_id(value, where: str) -> str:
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        value = str(value)
    if not isinstance(value, str) or not _ID.match(value):
        raise StudyError(
            f"{where} needs an `id`: letters, digits, '.', '_' and '-', "
            "starting with a letter or digit, at most 64 characters.")
    return value


def _number(text):
    try:
        number = float(text)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


# ---------------------------------------------------------------------------
# The study's record
# ---------------------------------------------------------------------------

def state_path(study: Study) -> Path:
    return study.folder / "state.json"


def empty_state() -> dict:
    return {"version": STATE_VERSION, "cells": {}, "packets": [],
            "judged": {}, "held_out_shown": []}


def cell_key(case_id: str, arm: str) -> str:
    return f"{case_id}/{arm}"


def question_digest(question: str) -> str:
    return hashlib.sha256(question.encode("utf-8")).hexdigest()


def now() -> float:
    """The clock a record is stamped on. Looked up at each read, so a test
    can move it."""
    return time.time()


def load_state(study: Study) -> dict:
    """The study's record, or an empty one before its first cell runs.

    Refused when a cell ran on a question the case file no longer asks: its
    answer would be graded against the new question."""
    path = state_path(study)
    if not path.exists():
        return empty_state()
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        raise StudyError(f"The study record {path} cannot be read ({e}).") from None
    if not isinstance(data, dict) or data.get("version") != STATE_VERSION:
        raise StudyError(
            f"The study record {path} was written by another version of the "
            "harness, and is left as it is.")
    # A record from before there was a judge has no grades by one (ME20). An
    # older harness keeps the key as it finds it, so the number stands.
    data.setdefault("judged", {})
    for key, empty in empty_state().items():
        if not isinstance(data.get(key), type(empty)):
            raise StudyError(f"The study record {path} has no readable {key!r}.")
    for key, cell in data["cells"].items():
        case_id, _sep, arm = key.rpartition("/")
        case = study.case(case_id)
        if case is None or not isinstance(cell, dict):
            continue
        if cell.get("question_sha256") != question_digest(case.question):
            raise StudyError(
                f"Case {case_id}'s question has changed since its {arm} cell "
                "ran. Give the new question a case id of its own to keep "
                f"both, or move {study.folder} aside to start the study "
                "again.")
    return data


def save_state(study: Study, state: dict) -> None:
    """Written whole, to a file beside it and then moved over it, so a
    crash mid-write leaves the last record rather than half of one."""
    folder = study.folder
    folder.mkdir(parents=True, exist_ok=True)
    handle = tempfile.NamedTemporaryFile(
        "w", dir=folder, prefix="state.", suffix=".tmp", delete=False,
        encoding="utf-8")
    try:
        with handle:
            json.dump(state, handle, indent=2, ensure_ascii=False)
        os.replace(handle.name, state_path(study))
    except BaseException:
        Path(handle.name).unlink(missing_ok=True)
        raise


def save_part(study: Study, state: dict, part: str) -> None:
    """Save `state`'s `part` over the record as it is now, for the actions
    that take hours: `run` changes the cells and `judge` its grades, and a
    packet made or grades read in the meantime are in the record and not in
    `state`. Saving all of it would drop them, and with a packet the only key
    from its codes to the arms. `state` takes the rest from the record, so it
    is as current as what was saved."""
    now = load_state(study)
    now[part] = state[part]
    save_state(study, now)
    state.update(now)


def points_path(study: Study, case_id: str) -> Path:
    """Where a case's pipeline cell keeps its save points (ME6). A case id
    is already a safe name for a file: `_ID` admits nothing else."""
    return study.folder / "points" / f"{case_id}.json"


def keep_point(study: Study, case_id: str, stage: str, point: dict) -> None:
    """Keep the save point a case's pipeline run reached `stage` with
    (ROADMAP_v3 §115, ME6), for a study's arm to branch from. The file
    holds one run's points: a point from another run -- the cell started
    again -- replaces them. Written whole, as the record is."""
    path = points_path(study, case_id)
    run_id = str(point.get("run_id") or "")
    kept = _read_points(path)
    if kept.get("run_id") != run_id:
        kept = {"run_id": run_id, "points": {}}
    kept["points"][stage] = point
    _write_whole(path, kept)


def kept_points(study: Study, case_id: str, run_id) -> dict:
    """{stage: point} the case's pipeline run `run_id` kept, or {} --
    none kept, or kept by another run."""
    kept = _read_points(points_path(study, case_id))
    if kept.get("run_id") != str(run_id):
        return {}
    return kept["points"]


def _read_points(path: Path) -> dict:
    """A points file, or an empty one when it is missing or unreadable:
    an arm without a point is a fresh run, which says so."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if (not isinstance(data, dict) or not isinstance(data.get("run_id"), str)
            or not isinstance(data.get("points"), dict)):
        return {}
    return data


def _write_whole(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    handle = tempfile.NamedTemporaryFile(
        "w", dir=path.parent, prefix=f"{path.stem}.", suffix=".tmp",
        delete=False, encoding="utf-8")
    try:
        with handle:
            json.dump(data, handle, ensure_ascii=False)
        os.replace(handle.name, path)
    except BaseException:
        Path(handle.name).unlink(missing_ok=True)
        raise


def cell(state: dict, case_id: str, arm: str) -> dict | None:
    found = state["cells"].get(cell_key(case_id, arm))
    return found if isinstance(found, dict) else None


def is_complete(state: dict, case_id: str, arm: str) -> bool:
    found = cell(state, case_id, arm)
    return found is not None and found.get("status") == "complete"


def not_applicable(state: dict, case_id: str, arm: str) -> bool:
    """Whether `arm` was found to have nothing to change in this case (ME14):
    a fact about the pipeline run it is matched to, so it is asked again
    when that case has another one."""
    found = cell(state, case_id, arm)
    parent = cell(state, case_id, PIPELINE) or {}
    return (found is not None and found.get("status") == NOT_APPLICABLE
            and found.get("pipeline_run") == parent.get("run_id"))


def is_settled(state: dict, case_id: str, arm: str) -> bool:
    """Whether a cell has nothing left to run: complete, or not applicable."""
    return (is_complete(state, case_id, arm)
            or not_applicable(state, case_id, arm))


def missing_cells(study: Study, state: dict) -> list:
    """[(case, arm)] with something left to run, case by case, each case's
    pipeline first."""
    return [(case, arm) for case in study.cases for arm in study.arms
            if not is_settled(state, case.id, arm)]


def spent(usage) -> tuple:
    """(tokens, calls, calls that reported both counts) from a run's stored
    totals (`usage_view`'s form): input plus output tokens, as the loop's
    own cap counts them. A pipeline run's is an agent cell's budget, and an
    agent cell's own is counted the same way, so the two compare."""
    from core import usage_view

    _calls, _seconds, blocks = usage_view.run_totals(usage)
    tokens = calls = reported = 0
    for _key, tally in blocks:
        tokens += (tally.totals.get("input_tokens", 0)
                   + tally.totals.get("output_tokens", 0))
        calls += tally.calls
        reported += min(tally.reported.get("input_tokens", 0),
                        tally.reported.get("output_tokens", 0))
    return tokens, calls, reported


# ---------------------------------------------------------------------------
# Status
# ---------------------------------------------------------------------------

def status(study: Study) -> str:
    """What has run, what has not, and the packets made. Reads the study's
    record only: nothing is run and nothing sent."""
    state = load_state(study)
    held = sum(1 for case in study.cases if case.held_out)
    total = len(study.cases) * len(study.arms)
    apart = sum(not_applicable(state, case.id, arm)
                for case in study.cases for arm in study.arms)
    done = total - len(missing_cells(study, state)) - apart
    lines = [
        f"Study {study.name} ({study.path}): {len(study.cases)} case(s), "
        f"{held} held out; arms: {', '.join(study.arms)}.",
        f"Cells complete: {done} of {total}"
        + (f"; {apart} not applicable." if apart else "."),
    ]
    for case in study.cases:
        parts = [_cell_status(cell(state, case.id, arm), arm)
                 for arm in study.arms]
        mark = " (held out)" if case.held_out else ""
        lines.append(f"  {case.id}{mark}: {'; '.join(parts)}")
    if study.judge is not None or state["judged"]:
        from core.reasoning import study_judge
        lines.append(study_judge.status_line(study, state))
    packets = state["packets"]
    if packets:
        graded = sum(1 for packet in packets if packet.get("grades"))
        lines.append(f"Packets: {len(packets)} made, {graded} with grades read.")
    elif done + apart == total:
        lines.append("Every cell has run: --study packet makes the grading packet.")
    return "\n".join(lines)


#: What `--study` and `/research --study` take, and the arguments each
#: action needs after it.
ACTIONS = {
    "run": ("<case-file>",),
    "status": ("<case-file>",),
    "judge": ("<case-file>",),
    "packet": ("<case-file>",),
    "grades": ("<case-file>", "<grades.csv>"),
    "results": ("<case-file>",),
}
#: The actions that make model calls (`study_run`, `study_judge`), which a
#: shell runs as it runs research; the others read and write the study's
#: record only, and `act` is theirs.
SENDS = ("run", "judge")


def wrong_options(action: str, held_out: bool = False,
                  sample: int | None = None) -> str | None:
    """What is wrong with the options given with `action`, or None. One copy
    of the rule and its words for both shells and `act`."""
    if held_out and action not in ("judge", "packet", "results"):
        return "--held-out goes with judge, packet or results."
    if sample is not None and action != "packet":
        return "--sample goes with packet."
    if sample is not None and sample < 1:
        return "--sample takes how many questions to choose, 1 or more."
    return None


def act(arguments, held_out: bool = False, load_run=None,
        sample: int | None = None) -> str:
    """One of the actions that send nothing, from `[action, case-file,
    ...]` as both shells hold them. `load_run` reads a stored run, for a
    test's stand-in. Raises StudyError."""
    from core.reasoning import study_grading

    action, rest = arguments[0], list(arguments[1:])
    if action not in ACTIONS or action in SENDS or len(rest) != len(ACTIONS[action]):
        raise StudyError("takes " + " | ".join(
            f"{name} {' '.join(args)}" for name, args in ACTIONS.items()
            if name not in SENDS))
    problem = wrong_options(action, held_out, sample)
    if problem:
        raise StudyError(problem)
    st = load(rest[0])
    if action == "status":
        return status(st)
    if action == "packet":
        return study_grading.make_packet(st, held_out=held_out, load=load_run,
                                         sample=sample)
    if action == "grades":
        return study_grading.read_grades(st, rest[1])
    return study_grading.results(st, held_out=held_out, load=load_run)


def _cell_status(found: dict | None, arm: str) -> str:
    if found is None:
        return f"{arm} not run"
    state = found.get("status")
    if state == NOT_APPLICABLE:
        return f"{arm} not applicable ({found.get('reason')})"
    if arm in RUN_ARMS:
        run = str(found.get("run_id") or "")[:8]
        how = ""
        if arm != PIPELINE:
            # ROADMAP_v3 §115 (ME6): branched or fresh, as the run began.
            parent = str(found.get("branched_from") or "")[:8]
            how = (f", branched from {parent} after {found.get('after_stage')}"
                   if parent else ", a fresh run")
        if state == "complete":
            return f"{arm} complete (run {run}{how})"
        return (f"{arm} started (run {run}{how}, not finished; --study run "
                "resumes it)")
    if state == "complete":
        return (f"{arm} complete ({found.get('spent', 0):,} of "
                f"{found.get('budget', 0):,} tokens, {found.get('stop')})")
    return f"{arm} not finished"


__all__ = [
    "ACTIONS", "AGENT", "AGENT_PUSHED", "ARMS", "Case", "DEFAULT_ARMS", "DEFAULT_RUBRIC",
    "Judge", "NOT_APPLICABLE", "PIPELINE", "RESERVED_COLUMNS", "RUN_ARMS", "RubricItem",
    "SENDS", "STATE_VERSION",
    "Study", "StudyError", "act", "cell", "cell_key", "empty_state", "is_complete",
    "is_settled", "keep_point", "kept_points", "load", "load_state",
    "missing_cells", "not_applicable", "now",
    "points_path", "question_digest", "save_part", "save_state", "spent", "state_path",
    "status", "wrong_options",
]
