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
the harness itself adds to a pipeline report: the sections appended after
synthesis ("Where the evidence is thin", "Sources it could not read" and,
with `scholar_lookup` on, the lineage's: ROADMAP_v3 §112) and confidence
tags written as `[HIGH]` and the like. Tiers a model
wrote into its own prose stay, and an answer's shape can still tell a
reader which arm wrote it. The same function runs on every arm's answer.
ROADMAP_v3 §115 (ME5, ME7): it also takes the annotated draft a
without-synthesis run reports back to the text Pass 1 wrote, and removes
the line a knock-out run's later passes were told wherever a model
copied it word for word. A model that put it in its own words gives its
arm away, and that is a reason the blinding is partial too.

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
    annotated_draft,
    knockout,
    lineage,
    study,
    thin_evidence,
    trial_arms,
    wanted_sources,
)

#: A confidence tag as the harness writes one (Pass 6c's annotation).
_TIER_TAG = re.compile(
    r"[ \t]?\[(?:HIGH|MEDIUM|LOW|UNVERIFIED_COVERAGE|UNVERIFIED)\]")

#: The sections the harness appends to a pipeline report after synthesis.
#: The lineage's are here since batch 357: a run whose `scholar_lookup` is on
#: ends with them, and one with no thin claim and nothing unread ended with
#: nothing before them, so a packet carried them and gave the arm away.
APPENDED_HEADINGS = (thin_evidence.HEADING, wanted_sources.HEADING,
                     *lineage.HEADINGS)

#: What an empty answer is shown as, so a grader sees it was empty.
NO_ANSWER = "(no answer)"

PACKET_README = "README.md"
GRADES_FILE = "grades.csv"


def blind(text: str | None) -> str:
    """`text` with what the harness adds removed: everything from the first
    appended section's heading on, and every `[TIER]` tag."""
    text = knockout.strip_notes(annotated_draft.unannotated(text or ""))
    lines = text.splitlines()
    for index, line in enumerate(lines):
        if line.strip() in APPENDED_HEADINGS:
            lines = lines[:index]
            break
    return _TIER_TAG.sub("", "\n".join(lines)).strip()


def load_run(run_id):
    from core.reasoning.pipeline_storage import load_pipeline_run
    try:
        return load_pipeline_run(UUID(str(run_id)))
    except ValueError:
        return None


def answer_of(found: dict, arm: str, load=None) -> str | None:
    """A complete cell's answer as it was produced: a run's report -- the
    pipeline's or an arm's -- or an agent's last answer. None when
    its run is gone from the store."""
    if arm not in study.RUN_ARMS:
        return found.get("answer") or ""
    record = (load or load_run)(found.get("run_id"))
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
    later) goes in again whole, under new codes. An arm that does not apply
    to a case has no answer there and is not waited for (ME14)."""
    graded = _latest_grades(state)
    ready, waiting, done = [], 0, 0
    for case in st.cases:
        if case.held_out and not held_out:
            continue
        keys = [study.cell_key(case.id, arm) for arm in st.arms
                if not study.not_applicable(state, case.id, arm)]
        if all(key in graded for key in keys):
            done += 1
        elif all(study.is_settled(state, case.id, arm) for arm in st.arms):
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


def make_packet(st: study.Study, held_out: bool = False, load=None,
                sample: int | None = None) -> str:
    """Write the next grading packet and return what was written.

    `sample` is how many of the questions ready for one to put in it, chosen
    at random here (ROADMAP_v3 §115, ME21), so that a person who grades a
    part of what a model graded is not the one who picked the part."""
    state = study.load_state(st)
    cases, waiting, done = _cases_to_grade(st, state, held_out)
    ready = len(cases)
    if sample is not None and sample < ready:
        chosen = set(secrets.SystemRandom().sample(range(ready), sample))
        cases = [case for index, case in enumerate(cases) if index in chosen]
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
    key, rows, listing, missing, apart = {}, [], [], [], []
    files = []
    for case in cases:
        entries = []
        for arm in st.arms:
            if study.not_applicable(state, case.id, arm):
                apart.append(study.cell_key(case.id, arm))
                continue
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
        writer.writerow(["code", "case", *(item.id for item in st.rubric), "note"])
        for code, case_id in rows:
            writer.writerow([code, case_id, *([""] * len(st.rubric)), ""])
    state["packets"].append({"number": number, "made_at": study.now(),
                             "held_out": held_out, "folder": folder.name,
                             "key": key, "grades": {}, "graded_at": None,
                             **({} if sample is None else
                                {"sample": len(cases), "sampled_from": ready})})
    if any(case.held_out for case in cases):
        state["held_out_shown"].append({"at": study.now(), "what": "packet"})
    study.save_state(st, state)
    lines = [f"Study {st.name}: packet {number} written to {folder}, "
             f"{len(key)} answer(s) to {len(cases)} question(s)."]
    if sample is not None:
        lines.append(f"{len(cases)} of the {ready} question(s) ready for a packet, "
                     "chosen at random." if len(cases) < ready else
                     f"All {ready} question(s) ready for a packet are in it.")
    if done:
        lines.append(f"{done} case(s) graded already are not in it.")
    if waiting:
        lines.append(f"{waiting} case(s) left out: not every arm has run.")
    if missing:
        lines.append(f"Left out, their runs gone from the store: {', '.join(missing)}.")
    if apart:
        lines.append(f"Left out, their arm not applicable to the case: {', '.join(apart)}.")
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
        ("Some formatting the software adds to one kind of answer was "
         "removed so that the answers look alike. Labels a writer put in "
         "its own text may remain; please grade the content, not the "
         "labels."), "",
        "## How to grade", "",
        f"Fill in `{GRADES_FILE}`: one row per answer, one column per question "
        "below. Leave a cell empty to skip it. `note` is free text. Keep the "
        "`code` and `case` columns as they are.", "",
    ]
    for item in st.rubric:
        lines += [f"### {item.id}: {item.question}", ""]
        lines += [f"- `{value}`" + (f": {meaning}" if meaning else "")
                  for value, meaning in item.scale]
        lines.append("")
    lines += ["## The questions", ""]
    for case, codes in listing:
        lines += [f"### {case.id}", "", case.question, ""]
        if case.criteria:
            lines += ["Criteria:", "", case.criteria, ""]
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
    except UnicodeDecodeError:
        raise study.StudyError(
            f"The grades file {path} is not valid UTF-8. Save it as UTF-8 "
            "(CSV UTF-8 in Excel).") from None
    except OSError as e:
        raise study.StudyError(f"Cannot read {path}: {e.strerror or e}.") from None
    if not rows:
        raise study.StudyError(f"{path} is empty.")
    header = [cell.strip() for cell in rows[0]]
    items = {item.id: item for item in st.rubric}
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
        grades = {}
        for item_id, item in items.items():
            raw = values.get(item_id, "")
            if raw:
                grades[item_id] = on_scale(item, raw, f"{path}, row {line_no}, {item_id}")
        if values.get("note"):
            grades["note"] = values["note"]
        if not any(item_id in grades for item_id in items):
            blank_rows += 1
            continue
        partial += any(item_id not in grades for item_id in items)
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


def on_scale(item: study.RubricItem, raw: str, where: str) -> str:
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
    """The grades and the spend, by arm, and what a model that graded the
    same answers said, on lines of its own (ROADMAP_v3 §115, ME21). The
    held-out half only when `held_out`, which is recorded."""
    from core.reasoning import study_judge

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
        if not cases:
            continue
        lines += ["", f"{title} ({len(cases)}):"]
        for arm in st.arms:
            lines += _arm_lines(st, state, grades, cases, arm, load)
        lines += study_judge.result_lines(st, state, grades, cases, load)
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


def counted(item: study.RubricItem, given: list) -> str:
    """How often each answer of a question's scale was given, and the mean of
    a numeric one."""
    text = (", ".join(f"{value} {given.count(value)}" for value in item.values)
            + f" (of {len(given)})")
    if item.numeric:
        text += f"; mean {sum(float(value) for value in given) / len(given):.2f}"
    return text


def _arm_lines(st, state, grades, cases, arm, load) -> list:
    done = [case for case in cases if study.is_complete(state, case.id, arm)]
    graded = [grades[study.cell_key(case.id, arm)] for case in done
              if study.cell_key(case.id, arm) in grades]
    apart = sum(study.not_applicable(state, case.id, arm) for case in cases)
    lines = [f"  {arm}: {len(done)} of {len(cases)} cell(s) run, {len(graded)} graded"
             + (f", {apart} not applicable." if apart else ".")]
    for item in st.rubric:
        given = [g[item.id] for g in graded if item.id in g]
        if given:
            lines.append(f"    {item.id}: {counted(item, given)}")
    spends = []
    for case in done:
        found = study.cell(state, case.id, arm)
        if arm in study.RUN_ARMS:
            record = (load or load_run)(found.get("run_id"))
            if record is not None:
                spends.append(study.spent(record.get("usage"))[0])
        else:
            spends.append(found.get("spent", 0))
    if spends:
        lines.append(f"    tokens a cell: {sum(spends) // len(spends):,} on average")
    if arm in trial_arms.BY_ARM and done:
        lines += _same_passes_line(state, done, arm, load)
    if (arm in knockout.BY_ARM or arm in trial_arms.BY_ARM) and done:
        # ROADMAP_v3 §115 (ME6): a branch's run holds only what it spent
        # after the boundary it started from.
        branched = sum(1 for case in done
                       if study.cell(state, case.id, arm).get("branched_from"))
        lines.append(f"    branched from the case's pipeline run: {branched} of "
                     f"{len(done)}; a branched cell's tokens are what it spent "
                     "after the branch")
    if arm not in study.RUN_ARMS and done:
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


#: A round past any a run reaches: where the revision loop is over.
_LOOP_OVER = 10**6


def _tokens_after(usage, after_stage, loop_over: bool = False) -> tuple:
    """(input tokens, output tokens, whether every call reported both) of
    a run's passes that stand after `after_stage`, or of every pass when it
    is None. A label that is no pass of the pipeline's is in neither run's
    figure: where it stands cannot be said. `loop_over` is for the run a
    branch left when its revision loop had ended (ROADMAP_v3 §111, DG14): a
    pass's figure holds all its rounds, and every round of that run's Passes 6a
    and 6b was before the branch."""
    from core import usage_view
    from core.reasoning import resume

    boundary = resume.position(after_stage, _LOOP_OVER if loop_over else 0)
    tokens_in = tokens_out = 0
    whole = True
    for label, _runs, _seconds, blocks in usage_view.passes(usage):
        if label not in resume.LLM_PASSES or resume.position(label, 1) <= boundary:
            continue
        for _model, tally in blocks:
            tokens_in += tally.totals.get("input_tokens", 0)
            tokens_out += tally.totals.get("output_tokens", 0)
            whole = whole and all(tally.reported.get(key, 0) >= tally.calls
                                  for key in ("input_tokens", "output_tokens"))
    return tokens_in, tokens_out, whole


def _same_passes_line(state, done, arm, load) -> list:
    """What a trial arm's cells spent beside what their cases' pipeline runs
    spent on the same passes (ROADMAP_v3 §115, ME13; the owner's choice). A
    branched cell has only its own passes' tokens, so its total cannot be set
    beside the pipeline's; these two can. From the figures each run stored."""
    from core.reasoning import resume

    pairs, added = [], 0
    for case in done:
        found = study.cell(state, case.id, arm)
        parent = study.cell(state, case.id, study.PIPELINE) or {}
        ran = (load or load_run)(found.get("run_id"))
        full = (load or load_run)(parent.get("run_id"))
        if ran is None or full is None:
            continue
        after = found.get("after_stage")
        added += after in resume.LOOP_STAGES
        pairs.append((_tokens_after(ran.get("usage"), after),
                      _tokens_after(full.get("usage"), after,
                                    loop_over=after in resume.LOOP_STAGES)))
    if not any(tokens[0] or tokens[1] for pair in pairs for tokens in pair):
        return []

    def mean(side, index):
        return f"{sum(pair[side][index] for pair in pairs) // len(pairs):,}"

    line = (f"    the same passes: {mean(0, 0)} tokens in and {mean(0, 1)} out "
            f"a cell, where the pipeline run spent {mean(1, 0)} and "
            f"{mean(1, 1)} ({len(pairs)} cell(s))")
    if added:
        line += (f"; {added} of them started where the revision loop ended, so "
                 "their 6a and 6b are the round this arm adds, and the pipeline "
                 "run's are not counted")
    if not all(tokens[2] for pair in pairs for tokens in pair):
        line += "; some calls reported no counts and are not in it"
    return [line]


def _day(stamp) -> str:
    try:
        return datetime.fromtimestamp(float(stamp), UTC).strftime("%Y-%m-%d")
    except (TypeError, ValueError, OverflowError, OSError):
        return "an unrecorded date"


__all__ = ["APPENDED_HEADINGS", "GRADES_FILE", "NO_ANSWER", "PACKET_README",
           "answer_of", "blind", "counted", "load_run", "make_packet", "on_scale",
           "read_grades", "results"]
