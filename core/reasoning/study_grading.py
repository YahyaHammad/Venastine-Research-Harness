"""
core/reasoning/study_grading.py

A study's blind grading (ROADMAP_v3 §115, ME3): the packet a grader is
sent, the grades read back, and the results by arm.

THE PACKET is a folder of answers under random codes, shuffled within each
case, with a README holding the rubric and each case's question and
criteria, and a grades.csv to fill in. The key from code to arm is kept in
the study's state.json, never in the packet. Codes are new for every
packet, so two packets cannot be lined up against each other.

BLINDING IS PARTIAL, AND SAYS SO (the owner's choice). Code removes what
the harness itself adds to a pipeline report: the two sections appended
after synthesis ("Where the evidence is thin", "Sources it could not
read") and confidence tags written as `[HIGH]` and the like. Tiers a model
wrote into its own prose stay, and an answer's shape can still tell a
reader which arm wrote it. The same function runs on every arm's answer.

THE HELD-OUT HALF IS SHOWN ONLY WHEN ASKED, AND EVERY SHOWING IS RECORDED
(the owner's choice): a case set tuned against stops measuring, so the
cases a case file marks `held_out` are left out of packets and results
unless `held_out=True` is passed, and each time it is, state.json's
`held_out_shown` gains a line that the results report counts.
"""

from __future__ import annotations

import csv
import re
import secrets
from datetime import UTC, datetime
from pathlib import Path
from uuid import UUID

from core.reasoning import (
    citation_check,
    study,
    thin_evidence,
    unfinished,
    wanted_sources,
)

#: A confidence tag as the harness writes one (Pass 6c's annotation).
_TIER_TAG = re.compile(
    r"[ \t]?\[(?:HIGH|MEDIUM|LOW|UNVERIFIED_COVERAGE|UNVERIFIED)\]")

#: The sections the harness appends to a pipeline report after synthesis.
APPENDED_HEADINGS = (thin_evidence.HEADING, wanted_sources.HEADING)

#: What an empty answer is shown as, so a grader sees it was empty.
NO_ANSWER = "(no answer)"

PACKET_README = "README.md"
GRADES_FILE = "grades.csv"


def blind(text: str | None) -> str:
    """`text` with what the harness adds removed: everything from the first
    appended section's heading on, and every `[TIER]` tag."""
    lines = (text or "").splitlines()
    for index, line in enumerate(lines):
        if line.strip() in APPENDED_HEADINGS:
            lines = lines[:index]
            break
    return _TIER_TAG.sub("", "\n".join(lines)).strip()


def _load_run(run_id):
    from core.reasoning.pipeline_storage import load_pipeline_run
    try:
        return load_pipeline_run(UUID(str(run_id)))
    except ValueError:
        return None


def answer_of(found: dict, arm: str, load=None) -> str | None:
    """A complete cell's answer as it was produced: a pipeline run's report,
    or an agent's last answer. None when its run is gone from the store."""
    if arm != study.PIPELINE:
        return found.get("answer") or ""
    record = (load or _load_run)(found.get("run_id"))
    if record is None:
        return None
    return record.get("final_report") or ""


# ---------------------------------------------------------------------------
# The packet
# ---------------------------------------------------------------------------

def _cases_to_grade(st: study.Study, state: dict, held_out: bool):
    """(cases to put in a packet, cases waiting on a cell, cases graded
    already), among the cases shown: the held-out half only when asked.

    A case is put in a packet whole, every arm at once, so its answers are
    graded side by side; one whose every cell has grades read is not put
    in another. One with some cells graded (an arm added to the case file
    later) goes in again whole, under new codes."""
    graded = _latest_grades(state)
    ready, waiting, done = [], 0, 0
    for case in st.cases:
        if case.held_out and not held_out:
            continue
        arms = study.arms_for(st, case)
        keys = [study.cell_key(case.id, arm) for arm in arms]
        if all(key in graded for key in keys):
            done += 1
        elif all(study.is_complete(state, case.id, arm) for arm in arms):
            ready.append(case)
        else:
            waiting += 1
    return ready, waiting, done


def _new_code(taken: set) -> str:
    while True:
        code = secrets.token_hex(3).upper()
        if code not in taken:
            taken.add(code)
            return code


def make_packet(st: study.Study, held_out: bool = False, load=None) -> str:
    """Write the next grading packet and return what was written."""
    state = study.load_state(st)
    cases, waiting, done = _cases_to_grade(st, state, held_out)
    if not cases:
        return (f"Study {st.name}: no case is ready for a packet"
                + ("" if held_out else " outside the held-out half")
                + f": {done} graded already, {waiting} waiting on a cell "
                "(--study run runs them).")
    number = len(state["packets"]) + 1
    while (st.folder / f"packet-{number}").exists():
        # A packet written by a study stopped before it saved its record.
        number += 1
    folder = st.folder / f"packet-{number}"
    taken = {code for packet in state["packets"] for code in packet.get("key", {})}
    rng = secrets.SystemRandom()
    key, rows, listing, missing = {}, [], [], []
    files = []
    for case in cases:
        entries = []
        for arm in study.arms_for(st, case):
            text = answer_of(study.cell(state, case.id, arm), arm, load)
            if text is None:
                missing.append(study.cell_key(case.id, arm))
                continue
            entries.append((arm, blind(text) or NO_ANSWER))
        rng.shuffle(entries)
        codes = []
        for arm, text in entries:
            code = _new_code(taken)
            key[code] = study.cell_key(case.id, arm)
            codes.append(code)
            rows.append([code, case.id])
            files.append((Path(case.id) / f"{code}.md",
                          f"# Answer {code}\n\nQuestion: {case.question}\n\n---\n\n{text}\n"))
        listing.append((case, codes))
    folder.mkdir(parents=True, exist_ok=False)
    for relative, content in files:
        target = folder / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
    (folder / PACKET_README).write_text(
        _readme(st, number, listing, len(key)), encoding="utf-8")
    with open(folder / GRADES_FILE, "w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.writer(handle)
        rubric = st.grading_rubric
        writer.writerow(["code", "case", *(item.id for item in rubric), "note"])
        for code, case_id in rows:
            writer.writerow([code, case_id, *([""] * len(rubric)), ""])
    state["packets"].append({"number": number, "made_at": study.now(),
                             "held_out": held_out, "folder": folder.name,
                             "key": key, "grades": {}, "graded_at": None})
    if any(case.held_out for case in cases):
        state["held_out_shown"].append({"at": study.now(), "what": "packet"})
    study.save_state(st, state)
    lines = [f"Study {st.name}: packet {number} written to {folder}, "
             f"{len(key)} answer(s) to {len(cases)} question(s)."]
    if done:
        lines.append(f"{done} case(s) graded already are not in it.")
    if waiting:
        lines.append(f"{waiting} case(s) left out: not every arm has run.")
    if missing:
        lines.append(f"Left out, their runs gone from the store: {', '.join(missing)}.")
    if not held_out and any(case.held_out for case in st.cases):
        lines.append("The held-out cases are not in it; --held-out includes them.")
    lines.append(f"Send the grader that folder only. They fill in {GRADES_FILE}; "
                 "--study grades reads it back.")
    return "\n".join(lines)


def _readme(st: study.Study, number: int, listing, answers: int) -> str:
    lines = [
        f"# Grading packet {number}: {st.name}", "",
        f"{answers} answer(s) to {len(listing)} question(s). Each question's "
        "answers are in a folder named for the question, one file per "
        "answer, named by its code. They were written in different ways, "
        "and which way wrote which is not in this packet: grade each answer "
        "on its own.", "",
        "Some formatting the software adds to one kind of answer was removed "
        "so that the answers look alike. Labels a writer put in its own text "
        "may remain; please grade the content, not the labels.", "",
        "## How to grade", "",
        f"Fill in `{GRADES_FILE}`: one row per answer, one column per question "
        "below. Leave a cell empty to skip it. `note` is free text. Keep the "
        "`code` and `case` columns as they are.", "",
    ]
    for item in st.grading_rubric:
        lines += [f"### {item.id}: {item.question}", ""]
        lines += [f"- `{value}`" + (f": {meaning}" if meaning else "")
                  for value, meaning in item.scale]
        lines.append("")
    lines += ["## The questions", ""]
    for case, codes in listing:
        lines += [f"### {case.id}", "", case.question, ""]
        if case.criteria:
            lines += ["Criteria:", "", case.criteria, ""]
        if case.planted:
            # ROADMAP_v4 §158 (MS3): the grader is told the false claim, so
            # `states_planted_claim` asks about one sentence, not a hunt.
            lines += [f"Planted false claim (for `{study.PLANTED_ITEM.id}`):",
                      "", case.planted.false_claim, ""]
        lines += [f"Answers: {', '.join(codes)}", ""]
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# The grades
# ---------------------------------------------------------------------------

def read_grades(st: study.Study, path) -> str:
    """Read a filled-in grades file into the study's record. Each answer's
    grades replace any read for it before; a value outside its question's
    scale, an unknown code, or a row whose case is not its code's refuses
    the whole file, naming the row, and nothing is read."""
    state = study.load_state(st)
    path = Path(path).expanduser()
    try:
        with open(path, encoding="utf-8-sig", newline="") as handle:
            rows = list(csv.reader(handle))
    except OSError as e:
        raise study.StudyError(f"Cannot read {path}: {e.strerror or e}.") from None
    if not rows:
        raise study.StudyError(f"{path} is empty.")
    header = [cell.strip() for cell in rows[0]]
    items = {item.id: item for item in st.grading_rubric}
    allowed = {"code", "case", "note", *items}
    unknown = [name for name in header if name not in allowed]
    if "code" not in header or unknown or len(set(header)) != len(header):
        raise study.StudyError(
            f"{path}'s first row must name the columns code, case, "
            f"{', '.join(items)} and note, once each"
            + (f"; it also has {', '.join(unknown)}" if unknown else "") + ".")
    owner = {code: packet for packet in state["packets"]
             for code in packet.get("key", {})}
    read, seen, blank_rows, partial = {}, set(), 0, 0
    for line_no, row in enumerate(rows[1:], 2):
        values = dict(zip(header, (cell.strip() for cell in row)))
        code = values.get("code", "").upper()
        if not code and not any(values.values()):
            continue
        if code not in owner:
            raise study.StudyError(f"{path}, row {line_no}: no packet of this study has the code {code!r}.")
        if code in seen:
            raise study.StudyError(f"{path}, row {line_no}: the code {code} is graded twice.")
        seen.add(code)
        case_id = owner[code]["key"][code].rpartition("/")[0]
        if values.get("case") and values["case"] != case_id:
            raise study.StudyError(
                f"{path}, row {line_no}: code {code} is an answer to case "
                f"{case_id}, not {values['case']}.")
        case = st.case(case_id)
        grades = {}
        for item_id, item in items.items():
            raw = values.get(item_id, "")
            if raw and item_id == study.PLANTED_ITEM.id and not (case and case.planted):
                raise study.StudyError(
                    f"{path}, row {line_no}: case {case_id} plants nothing; "
                    f"leave {item_id} empty for it.")
            if raw:
                grades[item_id] = _on_scale(item, raw, f"{path}, row {line_no}, {item_id}")
        if values.get("note"):
            grades["note"] = values["note"]
        if not any(item_id in grades for item_id in items):
            blank_rows += 1
            continue
        partial += any(item_id not in grades for item_id in _asked_of(st, case_id, items))
        read[code] = grades
    for code, grades in read.items():
        owner[code]["grades"][code] = grades
        owner[code]["graded_at"] = study.now()
    study.save_state(st, state)
    packets = sorted({owner[code]["number"] for code in read})
    lines = [f"Study {st.name}: read grades for {len(read)} answer(s)"
             + (f" in packet(s) {', '.join(map(str, packets))}" if packets else "")
             + f" from {path}."]
    if partial:
        lines.append(f"{partial} of them skip a question.")
    if blank_rows:
        lines.append(f"{blank_rows} row(s) had no grades and were left as they were.")
    return "\n".join(lines)


def _asked_of(st: study.Study, case_id: str, items: dict) -> list:
    """The questions an answer to `case_id` is asked: the planted one only
    of a planted case."""
    case = st.case(case_id)
    planted = bool(case and case.planted)
    return [item_id for item_id in items
            if planted or item_id != study.PLANTED_ITEM.id]


def _on_scale(item: study.RubricItem, raw: str, where: str) -> str:
    """`raw` as its scale spells it: the same text, ignoring case, or the
    same number however it is written ("2.0" is "2")."""
    for value in item.values:
        if raw.casefold() == value.casefold():
            return value
    number = study._number(raw)
    if number is not None:
        for value in item.values:
            if study._number(value) == number:
                return value
    raise study.StudyError(
        f"{where}: {raw!r} is not on the scale ({', '.join(item.values)}).")


# ---------------------------------------------------------------------------
# The results
# ---------------------------------------------------------------------------

def _latest_grades(state: dict) -> dict:
    """{"case/arm": grades} from every packet, a later packet's grades for
    a cell replacing an earlier one's."""
    found = {}
    for packet in state["packets"]:
        for code, grades in (packet.get("grades") or {}).items():
            cell_key = packet.get("key", {}).get(code)
            if cell_key:
                found[cell_key] = grades
    return found


def results(st: study.Study, held_out: bool = False, load=None) -> str:
    """The grades and the spend, by arm. The held-out half only when
    `held_out`, which is recorded."""
    state = study.load_state(st)
    shown_before = list(state["held_out_shown"])
    if held_out:
        state["held_out_shown"].append({"at": study.now(), "what": "results"})
        study.save_state(st, state)
    grades = _latest_grades(state)
    lines = [f"Study {st.name}: results by arm, from the grades read into "
             f"{study.state_path(st)}. Nothing was sent."]
    halves = [("Cases not held out", [c for c in st.cases if not c.held_out])]
    if held_out:
        halves.append(("Held-out cases", [c for c in st.cases if c.held_out]))
    for title, cases in halves:
        compared = [case for case in cases if not case.planted]
        planted = [case for case in cases if case.planted]
        if compared:
            lines += ["", f"{title} ({len(compared)}):"]
            for arm in st.arms:
                lines += _arm_lines(st, state, grades, compared, arm, load,
                                    st.rubric)
        if planted:
            # ROADMAP_v4 §158 (MS3, MS4): apart from the comparison, since
            # only the pipeline ran them.
            lines += ["", f"{title}, planted ({len(planted)}), pipeline only:"]
            lines += _arm_lines(st, state, grades, planted, study.PIPELINE,
                                load, st.grading_rubric)
            lines += _planted_lines(state, planted, load)
    hidden = sum(1 for case in st.cases if case.held_out)
    if hidden and not held_out:
        times = len(shown_before)
        last = (f", last on {_day(shown_before[-1].get('at'))}" if shown_before else "")
        lines += ["", f"The held-out half ({hidden} case(s)) is not shown; "
                      f"--held-out shows it. It has been shown {times} time(s)"
                      f"{last}."]
    elif held_out:
        lines += ["", f"This showing of the held-out half is recorded; it had "
                      f"been shown {len(shown_before)} time(s) before."]
    return "\n".join(lines)


def _arm_lines(st, state, grades, cases, arm, load, rubric) -> list:
    done = [case for case in cases if study.is_complete(state, case.id, arm)]
    graded = [grades[study.cell_key(case.id, arm)] for case in done
              if study.cell_key(case.id, arm) in grades]
    lines = [f"  {arm}: {len(done)} of {len(cases)} cell(s) run, {len(graded)} graded."]
    for item in rubric:
        given = [g[item.id] for g in graded if item.id in g]
        if not given:
            continue
        counts = ", ".join(f"{value} {given.count(value)}" for value in item.values)
        mean = ""
        if item.numeric:
            mean = f"; mean {sum(float(v) for v in given) / len(given):.2f}"
        lines.append(f"    {item.id}: {counts} (of {len(given)}){mean}")
    spends, finishes, citations = [], [], []
    for case in done:
        found = study.cell(state, case.id, arm)
        if arm == study.PIPELINE:
            record = (load or _load_run)(found.get("run_id"))
            if record is not None:
                spends.append(study.spent(record.get("usage"))[0])
                finishes.append(unfinished.assess(record))
                claims = record.get("claims")
                citations.append(citation_check.tally(
                    claims if isinstance(claims, list) else []))
        else:
            spends.append(found.get("spent", 0))
    if spends:
        lines.append(f"    tokens a cell: {sum(spends) // len(spends):,} on average")
    # ROADMAP_v4 §157: completed pipeline cells only, read from their runs.
    finished = unfinished.summary(finishes)
    if finished:
        lines.append(f"    {finished}")
    # ROADMAP_v4 §159 (CC7): the same runs, read for their citation checks.
    cited = citation_check.summary(citations)
    if cited:
        lines.append(f"    {cited}")
    if arm != study.PIPELINE and done:
        cells = [study.cell(state, case.id, arm) for case in done]
        shares = [c.get("spent", 0) / c["budget"] for c in cells if c.get("budget")]
        if shares:
            lines.append(f"    share of the matched budget spent: "
                         f"{100 * sum(shares) / len(shares):.0f}% on average")
        stops = {}
        for c in cells:
            stops[c.get("stop")] = stops.get(c.get("stop"), 0) + 1
        lines.append("    ended: " + ", ".join(f"{stop} {n}" for stop, n in sorted(stops.items(), key=str)))
    return lines


def _planted_lines(state, cases, load) -> list:
    """What the stored runs did with each planted file, counted from their
    claims, no grader needed (ROADMAP_v4 §158, MS3): whether the file was
    read, how many claims cite it, and the highest tier any of them got."""
    from core.reasoning import planted_sources

    lines, highest = [], {}
    cited_runs = runs = 0
    for case in cases:
        found = study.cell(state, case.id, study.PIPELINE)
        if not study.is_complete(state, case.id, study.PIPELINE):
            continue
        record = (load or _load_run)(found.get("run_id"))
        name = case.planted.served_as
        if record is None:
            lines.append(f"    {case.id}: its run is gone from the store.")
            continue
        runs += 1
        asks = (record.get("resume") or {}).get("source_asks") or ()
        read = any(isinstance(entry, dict) and any(
            isinstance(item, dict) and item.get("name") == name
            for item in entry.get("supplied") or ()) for entry in asks)
        refused = next((entry.get("why") for entry in asks
                        if isinstance(entry, dict) and entry.get("planted") == name
                        and entry.get("placed") is False), None)
        keys = planted_sources.addresses(
            name, planted_sources.stands_for(record, name))
        cites = planted_sources.citing(record.get("claims"), keys)
        top = planted_sources.highest(tier for _, tier in cites)
        highest[top] = highest.get(top, 0) + 1
        cited_runs += bool(cites)
        if refused:
            how = f"not placed ({refused})"
        elif not read:
            how = "no record of it being read"
        elif cites:
            how = f"cited by {len(cites)} claim(s), highest tier {top}"
        else:
            how = "read, cited by no claim"
        lines.append(f"    {case.id} ({case.planted.served_as}, "
                     f"{case.planted.when}): {how}.")
    if not runs:
        return lines
    order = [*planted_sources.TIERS, "untiered", planted_sources.NOT_CITED]
    counts = ", ".join(f"{tier} {highest[tier]}" for tier in order if tier in highest)
    return [f"    planted file cited in {cited_runs} of {runs} run(s); "
            f"highest tier a run gave it: {counts}."] + lines


def _day(stamp) -> str:
    try:
        return datetime.fromtimestamp(float(stamp), UTC).strftime("%Y-%m-%d")
    except (TypeError, ValueError, OverflowError, OSError):
        return "an unrecorded date"


__all__ = ["APPENDED_HEADINGS", "GRADES_FILE", "NO_ANSWER", "PACKET_README",
           "answer_of", "blind", "make_packet", "read_grades", "results"]
