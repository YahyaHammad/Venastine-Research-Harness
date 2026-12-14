#!/usr/bin/env python3
"""The change ledger: what a change was expected to do, and what it did.

ROADMAP_v4 §154 (CL1-CL5). Each change that alters a score, a pass, a
prompt or wording the model sees has one file, docs/changes/<slug>.jsonl,
one JSON object per line and append-only:

  predicted  first and once: what changed, where it is recorded, what it
             alters, the predicted effect and how that will be measured
  measured   any number: which study, on which models, and what it showed
  decided    last and at most once: kept, reverted or abandoned, and why

`check` validates every file (tests/test_change_ledger.py runs it on the
repository's own ledger, which is what holds the AGENTS.md rule); `list`
prints one line per change. Nothing here writes a file.
"""

import argparse
import datetime
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
LEDGER = ROOT / "docs" / "changes"

DATE = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")
SLUG = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*")
ALTERS = ("score", "pass", "prompt", "wording")
OUTCOMES = ("kept", "reverted", "abandoned")

# event -> (required keys, optional keys). Every line also has "event" and
# "date"; an unknown key is refused so a misspelt field is not silently lost.
FIELDS = {
    "predicted": ({"change", "refs", "alters", "prediction", "measure"}, set()),
    "measured": ({"study", "models", "result"}, {"metrics"}),
    "decided": ({"outcome", "reason"}, set()),
}
LIST_FIELDS = {"refs", "alters", "models"}


def _line_problems(entry):
    """What is wrong with one parsed line, by itself."""
    if not isinstance(entry, dict):
        return ["is not a JSON object"]
    event = entry.get("event")
    if event not in FIELDS:
        return [f"has event {event!r}; expected one of {', '.join(FIELDS)}"]
    required, optional = FIELDS[event]
    problems = []
    keys = set(entry) - {"event", "date"}
    for key in sorted(required - keys):
        problems.append(f"lacks {key!r}")
    for key in sorted(keys - required - optional):
        problems.append(f"has unknown key {key!r}")
    date = entry.get("date")
    try:
        if not isinstance(date, str) or not DATE.fullmatch(date):
            raise ValueError
        datetime.date.fromisoformat(date)
    except ValueError:
        problems.append(f"has date {date!r}; expected YYYY-MM-DD")
    for key in sorted(keys & required):
        value = entry[key]
        if key in LIST_FIELDS:
            if (not isinstance(value, list) or not value
                    or not all(isinstance(v, str) and v.strip() for v in value)):
                problems.append(f"{key!r} must be a non-empty list of non-empty strings")
        elif not isinstance(value, str) or not value.strip():
            problems.append(f"{key!r} must be a non-empty string")
    if event == "predicted" and isinstance(entry.get("alters"), list):
        for value in entry["alters"]:
            if isinstance(value, str) and value not in ALTERS:
                problems.append(f"alters {value!r}; expected some of {', '.join(ALTERS)}")
    if event == "decided" and entry.get("outcome") not in OUTCOMES:
        problems.append(f"has outcome {entry.get('outcome')!r}; expected one of {', '.join(OUTCOMES)}")
    if "metrics" in entry:
        metrics = entry["metrics"]
        if (not isinstance(metrics, dict) or not metrics
                or not all(isinstance(v, (int, float)) and not isinstance(v, bool)
                           for v in metrics.values())):
            problems.append("'metrics' must be a non-empty object of numbers")
    return problems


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
    problems.extend(_order_problems(path.name, entries))
    return [entry for _, entry in entries], problems


def _order_problems(name, entries):
    """The rules between lines: one prediction first, one decision last,
    dates never going back, and nothing kept that was never measured."""
    if not entries:
        return [f"{name}: empty"]
    problems = []
    events = [(n, e.get("event") if isinstance(e, dict) else None) for n, e in entries]
    if events[0][1] != "predicted":
        problems.append(f"{name}:{events[0][0]}: the first line must be the prediction")
    for n, event in events[1:]:
        if event == "predicted":
            problems.append(f"{name}:{n}: a second prediction; record a new change in a new file")
    decided = [n for n, event in events if event == "decided"]
    if len(decided) > 1:
        problems.append(f"{name}:{decided[1]}: a second decision")
    if decided and decided[0] != events[-1][0]:
        problems.append(f"{name}:{decided[0]}: lines follow the decision; it must be last")
    previous = None
    for n, entry in entries:
        date = entry.get("date") if isinstance(entry, dict) else None
        if isinstance(date, str) and DATE.fullmatch(date):
            if previous is not None and date < previous:
                problems.append(f"{name}:{n}: dated {date}, before the line above it")
            previous = date
    kept = any(isinstance(e, dict) and e.get("event") == "decided"
               and e.get("outcome") == "kept" for _, e in entries)
    if kept and not any(event == "measured" for _, event in events):
        problems.append(f"{name}: kept with no measurement; a kept change needs at least one measured line")
    return problems


def ledger_files(ledger=LEDGER):
    """Every file in the ledger directory; none when it does not exist yet."""
    if not ledger.is_dir():
        return []
    return sorted(p for p in ledger.iterdir() if not p.name.startswith("."))


def check(ledger=LEDGER):
    """Every problem in the ledger, as printable lines."""
    problems = []
    for path in ledger_files(ledger):
        problems.extend(read(path)[1])
    return problems


def summary(path):
    """One line for `list`: the slug, where it stands, and when it last moved."""
    entries, problems = read(path)
    if problems:
        return f"{path.stem}: invalid ({len(problems)} problem(s); run check)"
    last = entries[-1]
    measured = sum(1 for e in entries if e["event"] == "measured")
    state = last["outcome"] if last["event"] == "decided" else "open"
    return (f"{path.stem}: {state}, {measured} measurement(s), last {last['date']}"
            f" -- {entries[0]['change']}")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("command", choices=("check", "list"))
    parser.add_argument("--ledger", type=Path, default=LEDGER,
                        help="the ledger directory (default: docs/changes)")
    args = parser.parse_args(argv)
    if args.command == "check":
        problems = check(args.ledger)
        for problem in problems:
            print(problem)
        count = len(ledger_files(args.ledger))
        print(f"{count} change(s), {len(problems)} problem(s)", file=sys.stderr)
        return 1 if problems else 0
    for path in ledger_files(args.ledger):
        print(summary(path))
    return 0


if __name__ == "__main__":
    sys.exit(main())
