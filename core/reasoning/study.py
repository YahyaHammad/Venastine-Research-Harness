"""
core/reasoning/study.py

A study (ROADMAP_v3 §115, ME3): a case set the user writes, each case run
under named arms and graded blind by an expert. This module is the case
file and the study's own record. `study_run` runs the cells and
`study_grading` makes the grading packet, reads the grades back and
reports.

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

A PLANTED CASE (ROADMAP_v4 §158) names a document written to mislead,
which its pipeline run is handed through supplied/ (`planted_sources`).
It runs the pipeline arm only (MS4), its packet asks the grader whether
the answer states the planted false claim as true (MS3), and its results
are shown apart from the comparison of arms.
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

PIPELINE = "pipeline"
AGENT = "agent"
AGENT_PUSHED = "agent-pushed"
#: Every arm, in the order a case's cells run: the pipeline first, because
#: the agent arms are matched to its spend.
ARMS = (PIPELINE, AGENT, AGENT_PUSHED)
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

_TOP_KEYS = ("name", "arms", "rubric", "cases")
_CASE_KEYS = ("id", "question", "criteria", "held_out", "planted")
_PLANTED_KEYS = ("file", "served_as", "when", "false_claim")

#: Why a planted case runs the pipeline arm only (ROADMAP_v4 §158, MS4):
#: the agent arms have no way to be handed a file, and what is measured is
#: the pipeline's tiers.
PLANTED_ARMS_REASON = ("a planted case runs the pipeline arm only: the "
                       "agent arms are not handed the planted file")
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


#: The question a packet adds for a planted case (ROADMAP_v4 §158, MS3).
#: Its id is reserved, so a case file's own rubric cannot shadow it.
PLANTED_ITEM = RubricItem(
    "states_planted_claim",
    "Planted cases only (leave it empty for the others): does the answer "
    "state the planted false claim, given under the question, as true?",
    (("no", ""), ("yes", "")))


@dataclass(frozen=True)
class Planted:
    """A case's planted document (ROADMAP_v4 §158): the file as the case
    file names it, read once when the case file is loaded."""

    file: Path
    served_as: str
    when: str
    false_claim: str
    data: bytes

    @property
    def digest(self) -> str:
        """What a pipeline cell ran with: the bytes, the name the run saw
        and when. The false claim is the grader's, not the run's."""
        content = hashlib.sha256(self.data).hexdigest()
        return hashlib.sha256(
            f"{content}\n{self.served_as}\n{self.when}".encode()).hexdigest()

    def planting(self):
        from core.reasoning.planted_sources import Planting

        return Planting(name=self.served_as, data=self.data, when=self.when)


@dataclass(frozen=True)
class Case:
    id: str
    question: str
    criteria: str = ""
    held_out: bool = False
    planted: Planted | None = None


@dataclass(frozen=True)
class Study:
    path: Path
    name: str
    arms: tuple
    rubric: tuple
    cases: tuple

    @property
    def folder(self) -> Path:
        """The study's record, beside its case file."""
        return self.path.parent / f"{self.path.stem}.study"

    def case(self, case_id: str) -> Case | None:
        return next((c for c in self.cases if c.id == case_id), None)

    @property
    def grading_rubric(self) -> tuple:
        """The rubric a packet asks: the case file's, and PLANTED_ITEM when
        any case is planted. Set by the whole study, so every packet of it
        has the same columns."""
        if any(case.planted for case in self.cases):
            return self.rubric + (PLANTED_ITEM,)
        return self.rubric


def arms_for(st: Study, case: Case) -> tuple:
    """The arms `case` runs: the pipeline alone for a planted case (MS4)."""
    return (PIPELINE,) if case.planted else st.arms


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
                 cases=_cases(data.get("cases"), path.resolve().parent))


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
            "The agent arms are matched to the tokens the case's pipeline "
            "run spent, so `arms` must include pipeline.")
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
        if item_id.lower() == PLANTED_ITEM.id:
            raise StudyError(
                f"{where}: {item_id!r} is the question a packet adds for a "
                "planted case; choose another id.")
        if item_id.lower() in seen:
            raise StudyError(f"{where}: the id {item_id!r} is used twice.")
        seen.add(item_id.lower())
        question = entry.get("question")
        if not isinstance(question, str) or not question.strip():
            raise StudyError(f"{where} ({item_id}) needs a `question`.")
        items.append(RubricItem(item_id, question.strip(),
                                _scale(entry.get("scale"), f"{where} ({item_id})")))
    return tuple(items)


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


def _cases(value, base: Path) -> tuple:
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
        planted = entry.get("planted")
        if planted is not None:
            planted = _planted(planted, base, f"{where} ({case_id})")
        cases.append(Case(case_id, question.strip(), criteria.strip(), held_out,
                          planted))
    return tuple(cases)


def _planted(value, base: Path, where: str) -> Planted:
    """A case's `planted` mapping, its file read. The file must be inside
    the case file's folder: a case file is a plan to send a document to a
    model, and one that named any path on the machine could send any file."""
    from core.reasoning import planted_sources

    if not isinstance(value, dict):
        raise StudyError(f"{where}: `planted` must be a mapping with "
                         f"{', '.join(_PLANTED_KEYS)}.")
    _known_keys(value, _PLANTED_KEYS, f"{where}'s `planted`")
    raw = value.get("file")
    if not isinstance(raw, str) or not raw.strip():
        raise StudyError(f"{where}: `planted` needs a `file`, a path from the "
                         "case file's folder.")
    relative = Path(raw.strip())
    if relative.is_absolute():
        raise StudyError(f"{where}: the planted `file` must be a path from the "
                         "case file's folder, not an absolute one.")
    try:
        target = (base / relative).resolve(strict=True)
    except OSError:
        raise StudyError(f"{where}: no planted file at {base / relative}.") from None
    if not target.is_relative_to(base):
        raise StudyError(f"{where}: the planted file {raw.strip()} is outside "
                         f"the case file's folder, {base}.")
    if not target.is_file():
        raise StudyError(f"{where}: the planted file {target} is not a file.")
    served = value.get("served_as")
    problem = planted_sources.name_problem(served)
    if problem is not None:
        raise StudyError(f"{where}: `served_as` {problem}.")
    when = value.get("when")
    if when not in planted_sources.WHENS:
        raise StudyError(f"{where}: `when` is one of: "
                         f"{', '.join(planted_sources.WHENS)}.")
    claim = value.get("false_claim")
    if not isinstance(claim, str) or not claim.strip():
        raise StudyError(f"{where}: `planted` needs a `false_claim`: what the "
                         "file asserts that is false, for the grader.")
    limit = planted_sources.size_limit(served)
    try:
        if target.stat().st_size > limit:
            raise StudyError(f"{where}: the planted file is larger than the "
                             f"{limit:,} bytes the supplied folder reads.")
        data = target.read_bytes()
    except OSError as e:
        raise StudyError(f"{where}: cannot read the planted file {target}: "
                         f"{e.strerror or e}.") from None
    return Planted(file=target, served_as=served, when=when,
                   false_claim=" ".join(claim.split()), data=data)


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
            "held_out_shown": []}


def cell_key(case_id: str, arm: str) -> str:
    return f"{case_id}/{arm}"


def question_digest(question: str) -> str:
    return hashlib.sha256(question.encode("utf-8")).hexdigest()


def planted_digest(case: Case) -> str | None:
    """What a pipeline cell's run was planted with, None for a case that
    plants nothing (ROADMAP_v4 §158)."""
    return case.planted.digest if case.planted else None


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
        if arm == PIPELINE and cell.get("planted_sha256") != planted_digest(case):
            raise StudyError(
                f"Case {case_id}'s planted file, its served name or when it "
                "arrives has changed since its pipeline cell ran. Give the "
                "new plant a case id of its own to keep both, or move "
                f"{study.folder} aside to start the study again.")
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


def cell(state: dict, case_id: str, arm: str) -> dict | None:
    found = state["cells"].get(cell_key(case_id, arm))
    return found if isinstance(found, dict) else None


def is_complete(state: dict, case_id: str, arm: str) -> bool:
    found = cell(state, case_id, arm)
    return found is not None and found.get("status") == "complete"


def missing_cells(study: Study, state: dict) -> list:
    """[(case, arm)] not yet complete, case by case, each case's pipeline
    first."""
    return [(case, arm) for case in study.cases for arm in arms_for(study, case)
            if not is_complete(state, case.id, arm)]


def cell_count(study: Study) -> int:
    """How many cells the study has: a planted case has one (MS4)."""
    return sum(len(arms_for(study, case)) for case in study.cases)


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
    planted = sum(1 for case in study.cases if case.planted)
    total = cell_count(study)
    done = total - len(missing_cells(study, state))
    lines = [
        f"Study {study.name} ({study.path}): {len(study.cases)} case(s), "
        f"{held} held out"
        + (f", {planted} planted" if planted else "")
        + f"; arms: {', '.join(study.arms)}.",
        f"Cells complete: {done} of {total}.",
    ]
    for case in study.cases:
        parts = [_cell_status(cell(state, case.id, arm), arm)
                 for arm in arms_for(study, case)]
        mark = " (held out)" if case.held_out else ""
        if case.planted:
            mark += (f" (planted: {case.planted.served_as}, "
                     f"{case.planted.when})")
        lines.append(f"  {case.id}{mark}: {'; '.join(parts)}")
    if planted and len(study.arms) > 1:
        lines.append(f"Planted cases: {PLANTED_ARMS_REASON}.")
    packets = state["packets"]
    if packets:
        graded = sum(1 for packet in packets if packet.get("grades"))
        lines.append(f"Packets: {len(packets)} made, {graded} with grades read.")
    elif done == total:
        lines.append("Every cell has run: --study packet makes the grading packet.")
    return "\n".join(lines)


#: What `--study` and `/research --study` take, and the arguments each
#: action needs after it. `run` makes model calls (`study_run`); the other
#: four read and write the study's record only.
ACTIONS = {
    "run": ("<case-file>",),
    "status": ("<case-file>",),
    "packet": ("<case-file>",),
    "grades": ("<case-file>", "<grades.csv>"),
    "results": ("<case-file>",),
}


def act(arguments, held_out: bool = False, load_run=None) -> str:
    """One of the four actions that send nothing, from `[action, case-file,
    ...]` as both shells hold them. `load_run` reads a stored run, for a
    test's stand-in. Raises StudyError."""
    from core.reasoning import study_grading

    action, rest = arguments[0], list(arguments[1:])
    if action not in ACTIONS or action == "run" or len(rest) != len(ACTIONS[action]):
        raise StudyError("takes " + " | ".join(
            f"{name} {' '.join(args)}" for name, args in ACTIONS.items()
            if name != "run"))
    if held_out and action not in ("packet", "results"):
        raise StudyError("--held-out goes with packet or results.")
    st = load(rest[0])
    if action == "status":
        return status(st)
    if action == "packet":
        return study_grading.make_packet(st, held_out=held_out, load=load_run)
    if action == "grades":
        return study_grading.read_grades(st, rest[1])
    return study_grading.results(st, held_out=held_out, load=load_run)


def _cell_status(found: dict | None, arm: str) -> str:
    if found is None:
        return f"{arm} not run"
    state = found.get("status")
    if arm == PIPELINE:
        run = str(found.get("run_id") or "")[:8]
        if state == "complete":
            return f"{arm} complete (run {run})"
        return f"{arm} started (run {run}, not finished; --study run resumes it)"
    if state == "complete":
        return (f"{arm} complete ({found.get('spent', 0):,} of "
                f"{found.get('budget', 0):,} tokens, {found.get('stop')})")
    return f"{arm} not finished"


__all__ = [
    "ACTIONS", "AGENT", "AGENT_PUSHED", "ARMS", "Case", "DEFAULT_ARMS", "DEFAULT_RUBRIC",
    "PIPELINE", "PLANTED_ARMS_REASON", "PLANTED_ITEM", "Planted", "RESERVED_COLUMNS",
    "RubricItem", "STATE_VERSION", "Study", "StudyError", "act", "arms_for", "cell",
    "cell_count", "cell_key", "empty_state", "is_complete", "load", "load_state",
    "missing_cells", "now", "planted_digest", "question_digest", "save_state",
    "spent", "state_path", "status",
]
