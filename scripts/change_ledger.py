#!/usr/bin/env python3
"""The change ledger: what a change to a research run was expected to do,
what stood behind shipping it, and what it did.

ROADMAP_v3 §115 (ME4, ME15-ME17, ME22). No change to a score, a pass, a
prompt or the wording a model sees ships in a default research run without a
comparison, a sweep or a study behind it, or the owner's exception. A study
only a model graded is worth recording and is not enough (ME22).

Each such change has one file, docs/changes/<slug>.jsonl, one JSON object
per line and append-only:

  predicted  first and once: what changes, where it is recorded, which of
             score, pass, prompt and wording it alters, the effect expected
             and how that will be measured
  measured   any number: a comparison (ME1), a sweep (ME2), a study (ME3)
             or something else, on how many models, and what it showed.
             Providers and models are counted, never named. A study also
             says who graded it: a person, a model, or both
  shipped    any number: the parts of a default run that moved, each with
             its new value, and what stands behind it
  decided    last and at most once: kept, reverted or abandoned, and why

tests/shipped_run.json says which change each part of a default run rests
on. tests/test_shipped_run.py works the parts out by driving the real
pipeline with a scripted model, and fails when one is not what its change
recorded. That is how a change without an entry is caught, and why a
refactor, which sends the same text, is not.

  check                    every problem in the ledger
  list                     where each change stands, and what no
                           measurement stands behind
  ship <slug> --behind .. --reason ..
                           record what moved under that change's entry
  revert <slug> --reason ..
                           what it shipped is gone: rest those parts on the
                           changes they rested on before, and close it
"""

import argparse
import datetime
import json
import os
import re
import subprocess  # nosec B404 - runs this repository's own test, fixed arguments
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
LEDGER = ROOT / "docs" / "changes"
SHIPPED = ROOT / "tests" / "shipped_run.json"
CHECK = "tests/test_shipped_run.py::test_a_default_run_is_what_was_recorded"
#: Where the check writes the parts it worked out, when this is set.
PARTS_OUT = "SHIPPED_RUN_OUT"

DATE = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")
SLUG = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*")
#: What the rule covers. A part's name starts with one of these and a "/".
ALTERS = ("score", "pass", "prompt", "wording")
#: ME4's three instruments. "other" is worth recording and is not one.
INSTRUMENTS = ("comparison", "sweep", "study")
KINDS = INSTRUMENTS + ("other",)
#: Who graded a study's answers (ME22). "both" is a model that graded them and
#: a person who graded a sample of the same ones.
GRADERS = ("person", "model", "both")
EXCEPTION = "exception"
BEHIND = INSTRUMENTS + (EXCEPTION,)
OUTCOMES = ("kept", "reverted", "abandoned")

# event -> (required keys, optional keys). Every line also has "event" and
# "date"; an unknown key is refused so a misspelt field is not silently lost.
FIELDS = {
    "predicted": ({"change", "refs", "alters", "prediction", "measure"}, set()),
    "measured": ({"kind", "what", "models", "result"}, {"metrics", "graded_by"}),
    "shipped": ({"behind", "reason", "parts"}, set()),
    "decided": ({"outcome", "reason"}, set()),
}
LIST_FIELDS = {"refs", "alters"}
CHOICES = {("measured", "kind"): KINDS, ("shipped", "behind"): BEHIND,
           ("decided", "outcome"): OUTCOMES, ("measured", "graded_by"): GRADERS}


class LedgerError(Exception):
    """A request this script refuses, in words for the person who made it."""


# ---------------------------------------------------------------------------
# One file
# ---------------------------------------------------------------------------

def _line_problems(entry):
    """What is wrong with one parsed line, by itself."""
    if not isinstance(entry, dict):
        return ["is not a JSON object"]
    event = entry.get("event")
    if not isinstance(event, str) or event not in FIELDS:
        return [f"has event {event!r}; expected one of {', '.join(FIELDS)}"]
    required, optional = FIELDS[event]
    problems = []
    keys = set(entry) - {"event", "date"}
    for key in sorted(required - keys):
        problems.append(f"lacks {key!r}")
    for key in sorted(keys - required - optional):
        problems.append(f"has unknown key {key!r}")
    if event == "measured" and entry.get("kind") == "study" and "graded_by" not in keys:
        problems.append("lacks 'graded_by': a study says who graded it, "
                        f"{', '.join(GRADERS)}")
    if event == "measured" and entry.get("kind") != "study" and "graded_by" in keys:
        problems.append("has 'graded_by', which only a study has")
    if not _is_a_day(entry.get("date")):
        problems.append(f"has date {entry.get('date')!r}; expected YYYY-MM-DD")
    for key in sorted(keys & (required | optional)):
        problems.extend(_field_problems(event, key, entry[key]))
    return problems


def _is_a_day(value):
    if not isinstance(value, str) or not DATE.fullmatch(value):
        return False
    try:
        datetime.date.fromisoformat(value)
    except ValueError:
        return False
    return True


def _is_text(value):
    return isinstance(value, str) and bool(value.strip())


def _field_problems(event, key, value):
    if key in LIST_FIELDS:
        if not isinstance(value, list) or not value or not all(map(_is_text, value)):
            return [f"{key!r} must be a non-empty list of non-empty strings"]
        if key == "alters":
            return [f"alters {v!r}; expected some of {', '.join(ALTERS)}"
                    for v in value if v not in ALTERS]
        return []
    if key == "models":
        # A count: a provider or a model is not named in a tracked file.
        if not isinstance(value, int) or isinstance(value, bool) or value < 0:
            return ["'models' must be how many models it ran on, a whole number"]
        return []
    if key == "metrics":
        if (not isinstance(value, dict) or not value
                or not all(isinstance(v, (int, float)) and not isinstance(v, bool)
                           for v in value.values())):
            return ["'metrics' must be a non-empty object of numbers"]
        return []
    if key == "parts":
        if not isinstance(value, dict) or not value:
            return ["'parts' must be a non-empty object"]
        return [f"gives {name!r} the value {v!r}; expected text, or null for "
                "a part a run no longer has"
                for name, v in value.items() if v is not None and not _is_text(v)]
    if not _is_text(value):
        return [f"{key!r} must be a non-empty string"]
    allowed = CHOICES.get((event, key))
    if allowed and value not in allowed:
        return [f"has {key} {value!r}; expected one of {', '.join(allowed)}"]
    return []


def read(path):
    """(entries, problems) for one ledger file. Problems name the line."""
    problems = []
    if not SLUG.fullmatch(path.stem) or path.suffix != ".jsonl":
        problems.append(f"{path.name}: the name must be <slug>.jsonl, lower case words joined by '-'")
    if path.is_symlink() or not path.is_file():
        return [], problems + [f"{path.name}: not a regular file"]
    try:
        text = path.read_text(encoding="utf-8")
    except UnicodeDecodeError:
        return [], problems + [f"{path.name}: not UTF-8"]
    if not text.endswith("\n"):
        problems.append(f"{path.name}: the last line has no newline")
    entries = []
    for number, line in enumerate(text.splitlines(), 1):
        where = f"{path.name}:{number}"
        if not line.strip():
            problems.append(f"{where}: blank line")
            continue
        try:
            entry = json.loads(line)
        except json.JSONDecodeError as e:
            problems.append(f"{where}: not JSON ({e.msg})")
            continue
        problems.extend(f"{where}: {p}" for p in _line_problems(entry))
        entries.append((number, entry))
    if not entries:
        problems.append(f"{path.name}: empty")
    if not problems:
        # The rules between lines are asked of lines that are each sound.
        problems = _order_problems(path.name, entries)
    return [entry for _, entry in entries], problems


def _order_problems(name, entries):
    """The rules between lines: one prediction first, one decision last,
    dates never going back, nothing shipped on an instrument that was not
    used or on a study no person graded any of, nothing shipped that the
    prediction did not say it would alter, and nothing kept that was never
    measured."""
    problems = []
    first_number, first = entries[0]
    if first["event"] != "predicted":
        problems.append(f"{name}:{first_number}: the first line must be the prediction")
    alters = first.get("alters", ())
    measured, by_a_person, previous, decided = set(), False, None, None
    for number, entry in entries:
        event, where = entry["event"], f"{name}:{number}"
        if decided is not None:
            problems.append(f"{where}: a second decision" if event == "decided"
                            else f"{where}: follows the decision, which must be last")
        if previous is not None and entry["date"] < previous:
            problems.append(f"{where}: dated {entry['date']}, before the line above it")
        previous = entry["date"]
        if event == "predicted" and number != first_number:
            problems.append(f"{where}: a second prediction; record a new change in a new file")
        elif event == "measured":
            measured.add(entry["kind"])
            by_a_person = by_a_person or entry.get("graded_by") in ("person", "both")
        elif event == "shipped":
            if entry["behind"] != EXCEPTION and entry["behind"] not in measured:
                problems.append(f"{where}: shipped behind a {entry['behind']} with no "
                                f"measured line of that kind above it")
            elif entry["behind"] == "study" and not by_a_person:
                problems.append(f"{where}: shipped behind a study only a model graded; "
                                "a person must have graded at least a sample of it")
            unsaid = sorted({part.partition("/")[0] for part in entry["parts"]} - set(alters))
            if unsaid:
                problems.append(f"{where}: ships a change to {', '.join(unsaid)}, which "
                                "'alters' does not name")
        elif event == "decided":
            decided = number
            if entry["outcome"] == "kept" and not measured:
                problems.append(f"{where}: kept with no measurement; a kept change needs "
                                "at least one measured line")
    return problems


# ---------------------------------------------------------------------------
# The ledger, and the run it accounts for
# ---------------------------------------------------------------------------

def ledger_files(ledger=LEDGER):
    """Every file in the ledger directory; none when it does not exist yet."""
    if not ledger.is_dir():
        return []
    return sorted(p for p in ledger.iterdir() if not p.name.startswith("."))


def read_all(ledger=LEDGER):
    """{slug: entries} of the files with nothing wrong in them."""
    found = {}
    for path in ledger_files(ledger):
        entries, problems = read(path)
        if not problems:
            found[path.stem] = entries
    return found


def shipped_values(entries):
    """{part: the value this change last shipped it with}; None for a part
    it took out of the run."""
    values = {}
    for entry in entries:
        if entry["event"] == "shipped":
            values.update(entry["parts"])
    return values


def outcome(entries):
    return entries[-1]["outcome"] if entries[-1]["event"] == "decided" else None


def read_shipped(path=SHIPPED):
    """{part: the slug of the change it rests on}."""
    return json.loads(Path(path).read_text(encoding="utf-8"))


def recorded(rests_on, changes):
    """{part: value} of a default run as the ledger has it. A part whose
    change is missing or did not ship it is left out: `check` names it."""
    values = {}
    for part, slug in rests_on.items():
        value = shipped_values(changes.get(slug, ())).get(part)
        if value is not None:
            values[part] = value
    return values


def moved(parts, rests_on, changes):
    """{part: (recorded value, value now)} where the two differ; None on
    either side is a part that side does not have."""
    then = recorded(rests_on, changes)
    return {name: (then.get(name), parts.get(name))
            for name in sorted(set(then) | set(parts))
            if then.get(name) != parts.get(name)}


def _shipped_problems(rests_on, changes, name=SHIPPED.name):
    problems = []
    for part, slug in rests_on.items():
        entries = changes.get(slug)
        if entries is None:
            problems.append(f"{name}: {part!r} rests on {slug!r}, which has no valid entry")
        elif shipped_values(entries).get(part) is None:
            problems.append(f"{name}: {part!r} rests on {slug!r}, which did not ship it")
        elif outcome(entries) in ("reverted", "abandoned"):
            problems.append(f"{name}: {part!r} rests on {slug!r}, which was {outcome(entries)}")
    return problems


def check(ledger=LEDGER, shipped=SHIPPED):
    """Every problem in the ledger, as printable lines."""
    problems = []
    for path in ledger_files(ledger):
        problems.extend(read(path)[1])
    if Path(shipped).is_file():
        problems.extend(_shipped_problems(read_shipped(shipped), read_all(ledger),
                                          Path(shipped).name))
    return problems


def summary(path, holds=()):
    """One line for `list`: the slug, where it stands, what is behind it and
    when it last moved. `holds` is the parts of a default run resting on it."""
    entries, problems = read(path)
    if problems:
        return f"{path.stem}: invalid ({len(problems)} problem(s); run check)"
    measured = sum(1 for e in entries if e["event"] == "measured")
    ships = [e for e in entries if e["event"] == "shipped"]
    state = outcome(entries) or ("shipped" if ships else "open")
    if ships:
        state += (" on an exception" if ships[-1]["behind"] == EXCEPTION
                  else f" behind a {ships[-1]['behind']}")
    return (f"{path.stem}: {state}, {measured} measurement(s), "
            f"{len(holds)} part(s) of a default run, last {entries[-1]['date']}"
            f" -- {entries[0]['change']}")


def report(ledger=LEDGER, shipped=SHIPPED):
    """`list`: a line a change, then what no measurement stands behind."""
    rests_on = read_shipped(shipped) if Path(shipped).is_file() else {}
    held = {}
    for part, slug in rests_on.items():
        held.setdefault(slug, []).append(part)
    lines = [summary(path, held.get(path.stem, ())) for path in ledger_files(ledger)]
    excepted = []
    for slug, entries in read_all(ledger).items():
        behind = {part: entry for entry in entries if entry["event"] == "shipped"
                  for part in entry["parts"]}
        by_reason = {}
        for part in held.get(slug, ()):
            entry = behind.get(part)
            if entry is not None and entry["behind"] == EXCEPTION:
                by_reason.setdefault(entry["reason"], []).append(part)
        excepted += [(slug, reason, parts) for reason, parts in by_reason.items()]
    if excepted:
        count = sum(len(parts) for _slug, _reason, parts in excepted)
        lines += ["", f"No measurement stands behind {count} of the {len(rests_on)} "
                      "part(s) of a default run. The exceptions:"]
        lines += [f"  {slug}, {len(parts)} part(s): {reason}"
                  for slug, reason, parts in excepted]
    return lines


# ---------------------------------------------------------------------------
# Recording a change
# ---------------------------------------------------------------------------

def default_run_parts():
    """What a default run is made of now, worked out by the check itself, in
    the suite's own isolation: a run of the pipeline anywhere else would read
    and write the person's real preferences and store."""
    with tempfile.TemporaryDirectory() as folder:
        out = Path(folder) / "parts.json"
        env = {k: v for k, v in os.environ.items() if k.upper() != "AGENT_WORKSPACE"}
        env[PARTS_OUT] = str(out)
        done = subprocess.run(  # nosec B603 - this interpreter and a fixed test id, no shell
            [sys.executable, "-m", "pytest", "-q", "-n0", CHECK],
            cwd=ROOT, env=env, capture_output=True, text=True, check=False)
        if not out.is_file():
            raise LedgerError("The check could not work out what a default run is:\n"
                              + (done.stdout + done.stderr)[-3000:])
        return json.loads(out.read_text(encoding="utf-8"))


def _write_shipped(path, rests_on):
    Path(path).write_text(json.dumps(rests_on, indent=1, sort_keys=True) + "\n",
                          encoding="utf-8", newline="\n")


def _append(ledger, slug, entries, line):
    """Add `line` to a change's file, refusing one the rules do not allow."""
    problems = _line_problems(line)
    if not problems:
        problems = _order_problems(f"{slug}.jsonl", list(enumerate([*entries, line], 1)))
    if problems:
        raise LedgerError("Nothing was recorded:\n" + "\n".join(problems))
    with open(Path(ledger) / f"{slug}.jsonl", "a", encoding="utf-8", newline="\n") as handle:
        handle.write(json.dumps(line, ensure_ascii=False) + "\n")


def _entry(ledger, slug):
    path = Path(ledger) / f"{slug}.jsonl"
    if not path.is_file():
        raise LedgerError(f"{path} does not exist. Write its 'predicted' line first.")
    entries, problems = read(path)
    if problems:
        raise LedgerError("\n".join(problems))
    return entries


def ship(slug, behind, reason, *, ledger=LEDGER, shipped=SHIPPED, parts=None, today=None):
    """Record every part of a default run that is not what was recorded, as
    shipped by `slug`. Returns {part: (before, now)}."""
    entries = _entry(ledger, slug)
    parts = default_run_parts() if parts is None else parts
    rests_on = read_shipped(shipped) if Path(shipped).is_file() else {}
    changed = moved(parts, rests_on, read_all(ledger))
    if not changed:
        raise LedgerError("Nothing was recorded: a default run sends and scores what "
                          "the ledger already has.")
    _append(ledger, slug, entries, {
        "event": "shipped", "date": today or datetime.date.today().isoformat(),
        "behind": behind, "reason": reason,
        "parts": {name: now for name, (_then, now) in changed.items()}})
    for name, (_then, now) in changed.items():
        if now is None:
            rests_on.pop(name, None)
        else:
            rests_on[name] = slug
    _write_shipped(shipped, rests_on)
    return changed


def revert(slug, reason, *, ledger=LEDGER, shipped=SHIPPED, parts=None, today=None):
    """What `slug` shipped is no longer in a default run: rest each of its
    parts on the change that recorded the value it has again, and decide
    `slug` reverted. What shipped before needs nothing new behind it."""
    entries = _entry(ledger, slug)
    ours = shipped_values(entries)
    if not ours:
        raise LedgerError(f"Nothing was recorded: {slug} shipped nothing to revert.")
    changes = read_all(ledger)
    rests_on = read_shipped(shipped)
    parts = default_run_parts() if parts is None else parts
    # A part of its own that a later change has moved since is that change's.
    mine = {name for name in ours if rests_on.get(name, slug) == slug}
    others = sorted(set(moved(parts, rests_on, changes)) - mine)
    if others:
        raise LedgerError(f"Nothing was recorded: {slug} did not ship what else has moved: "
                          f"{', '.join(others)}.")
    for name in sorted(mine):
        now = parts.get(name)
        if now == ours[name]:
            raise LedgerError(f"Nothing was recorded: {name!r} is still what {slug} shipped.")
        if now is None:
            rests_on.pop(name, None)
            continue
        before = [other for other, lines in changes.items()
                  if other != slug and shipped_values(lines).get(name) == now
                  and outcome(lines) not in ("reverted", "abandoned")]
        if not before:
            raise LedgerError(f"Nothing was recorded: {name!r} is not what any other "
                              "change shipped. Record it with ship.")
        rests_on[name] = max(before, key=lambda other: changes[other][-1]["date"])
    _append(ledger, slug, entries, {
        "event": "decided", "date": today or datetime.date.today().isoformat(),
        "outcome": "reverted", "reason": reason})
    _write_shipped(shipped, rests_on)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0].replace("\n", " "))
    parser.add_argument("--ledger", type=Path, default=LEDGER,
                        help="the ledger directory (default: docs/changes)")
    parser.add_argument("--shipped", type=Path, default=SHIPPED,
                        help="which change each part of a default run rests on "
                             "(default: tests/shipped_run.json)")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("check", help="every problem in the ledger")
    commands.add_parser("list", help="where each change stands")
    one = commands.add_parser("ship", help="record what moved under a change's entry")
    one.add_argument("slug")
    one.add_argument("--behind", required=True, choices=BEHIND,
                     help="what stands behind it; an exception is the owner's to give")
    one.add_argument("--reason", required=True, help="what it showed, or why it is excepted")
    back = commands.add_parser("revert", help="close a change whose parts are gone")
    back.add_argument("slug")
    back.add_argument("--reason", required=True)
    args = parser.parse_args(argv)
    where = {"ledger": args.ledger, "shipped": args.shipped}
    if args.command == "check":
        problems = check(**where)
        for problem in problems:
            print(problem)
        count = len(ledger_files(args.ledger))
        print(f"{count} change(s), {len(problems)} problem(s)", file=sys.stderr)
        return 1 if problems else 0
    if args.command == "list":
        print("\n".join(report(**where)))
        return 0
    try:
        if args.command == "ship":
            changed = ship(args.slug, args.behind, args.reason, **where)
            for name, (then, now) in changed.items():
                print(f"{name}: {then or 'not in a run'} -> {now or 'not in a run'}")
        else:
            revert(args.slug, args.reason, **where)
            print(f"{args.slug}: reverted")
    except LedgerError as e:
        print(e, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
