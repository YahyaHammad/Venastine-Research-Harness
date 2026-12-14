"""ROADMAP_v4 §154 (CL1-CL5): the change ledger's schema, and the
repository's own ledger held to it.

`test_the_repository_ledger_is_valid` is what holds AGENTS.md's rule that a
change altering a score, a pass, a prompt or wording the model sees carries
an entry: an entry that is there must be readable by the next person, and
the rest of this file pins what "readable" means.
"""

import json

import pytest

from scripts import change_ledger

PREDICTED = {
    "event": "predicted", "date": "2026-12-13",
    "change": "Refuse a third identical failing call",
    "refs": ["ROADMAP_v4 §152"], "alters": ["prompt"],
    "prediction": "Fewer repeated failing calls per run",
    "measure": "Repeated-failure count in the misleading-source study",
}
MEASURED = {
    "event": "measured", "date": "2026-12-20",
    "study": "studies/misleading-source.yaml", "models": ["deepseek-chat"],
    "result": "Repeats fell from 9 to 2 across 20 runs",
    "metrics": {"repeats_before": 9, "repeats_after": 2},
}
KEPT = {"event": "decided", "date": "2026-12-21", "outcome": "kept",
        "reason": "Fewer repeats and no drop in the pass rate"}


def write(tmp_path, *lines, name="repeat-detector.jsonl", raw=None):
    ledger = tmp_path / "changes"
    ledger.mkdir(exist_ok=True)
    text = raw if raw is not None else "".join(json.dumps(line) + "\n" for line in lines)
    (ledger / name).write_text(text, encoding="utf-8")
    return ledger


def problems(tmp_path, *lines, **kw):
    return change_ledger.check(write(tmp_path, *lines, **kw))


def test_the_repository_ledger_is_valid():
    assert change_ledger.check() == []


def test_a_whole_history_is_valid(tmp_path):
    assert problems(tmp_path, PREDICTED, MEASURED, MEASURED, KEPT) == []


def test_an_open_change_is_valid(tmp_path):
    assert problems(tmp_path, PREDICTED) == []
    assert problems(tmp_path, PREDICTED, MEASURED) == []


@pytest.mark.parametrize("outcome", ["reverted", "abandoned"])
def test_a_change_dropped_unmeasured_is_valid(tmp_path, outcome):
    """An abandoned route is recorded too, and needs no study to be dropped."""
    assert problems(tmp_path, PREDICTED, {**KEPT, "outcome": outcome}) == []


def test_kept_needs_a_measurement(tmp_path):
    found = problems(tmp_path, PREDICTED, KEPT)
    assert len(found) == 1 and "kept with no measurement" in found[0]


def test_the_prediction_comes_first_and_once(tmp_path):
    assert any("first line must be the prediction" in p
               for p in problems(tmp_path, MEASURED, PREDICTED))
    assert any("second prediction" in p
               for p in problems(tmp_path, PREDICTED, PREDICTED))


def test_the_decision_comes_last_and_once(tmp_path):
    assert any("must be last" in p
               for p in problems(tmp_path, PREDICTED, MEASURED, KEPT, MEASURED))
    assert any("second decision" in p
               for p in problems(tmp_path, PREDICTED, MEASURED, KEPT, KEPT))


def test_dates_do_not_go_back(tmp_path):
    found = problems(tmp_path, PREDICTED, {**MEASURED, "date": "2026-12-01"})
    assert found == ["repeat-detector.jsonl:2: dated 2026-12-01, before the line above it"]


@pytest.mark.parametrize("date", ["2026-13-01", "20261213", "2026-W50-1", "13/12/2026", 20261213, None])
def test_a_date_is_a_calendar_day(tmp_path, date):
    found = problems(tmp_path, {**PREDICTED, "date": date})
    assert any("expected YYYY-MM-DD" in p for p in found)


def test_a_missing_field_is_named(tmp_path):
    line = {k: v for k, v in PREDICTED.items() if k != "measure"}
    assert problems(tmp_path, line) == ["repeat-detector.jsonl:1: lacks 'measure'"]


def test_an_unknown_key_is_refused(tmp_path):
    """A misspelt field would otherwise be kept and never read."""
    found = problems(tmp_path, {**PREDICTED, "predicton": "x"})
    assert found == ["repeat-detector.jsonl:1: has unknown key 'predicton'"]


def test_an_unknown_event_is_refused(tmp_path):
    found = problems(tmp_path, PREDICTED, {"event": "observed", "date": "2026-12-14"})
    assert any("has event 'observed'" in p for p in found)


@pytest.mark.parametrize("alters", [[], ["latency"], "prompt", [""]])
def test_alters_names_what_the_rule_covers(tmp_path, alters):
    assert problems(tmp_path, {**PREDICTED, "alters": alters})


def test_every_alters_value_is_accepted(tmp_path):
    assert problems(tmp_path, {**PREDICTED, "alters": list(change_ledger.ALTERS)}) == []


@pytest.mark.parametrize("field,value", [
    ("change", ""), ("change", "   "), ("prediction", 3), ("refs", []), ("refs", [1]),
])
def test_text_fields_are_not_empty(tmp_path, field, value):
    assert problems(tmp_path, {**PREDICTED, field: value})


@pytest.mark.parametrize("models", [[], "deepseek-chat", None])
def test_a_measurement_names_its_models(tmp_path, models):
    assert problems(tmp_path, PREDICTED, {**MEASURED, "models": models})


@pytest.mark.parametrize("metrics", [{}, {"a": "9"}, {"a": True}, [1]])
def test_metrics_are_numbers(tmp_path, metrics):
    assert problems(tmp_path, PREDICTED, {**MEASURED, "metrics": metrics})


def test_an_unknown_outcome_is_refused(tmp_path):
    assert any("has outcome 'shipped'" in p
               for p in problems(tmp_path, PREDICTED, MEASURED, {**KEPT, "outcome": "shipped"}))


@pytest.mark.parametrize("raw,expected", [
    ("not json\n", "not JSON"),
    ("[1, 2]\n", "not a JSON object"),
    (json.dumps(PREDICTED) + "\n\n", "blank line"),
    (json.dumps(PREDICTED), "no newline"),
    ("", "empty"),
])
def test_a_malformed_file_is_reported(tmp_path, raw, expected):
    found = problems(tmp_path, raw=raw)
    assert any(expected in p for p in found), found


@pytest.mark.parametrize("name", ["Repeat.jsonl", "repeat_detector.jsonl", "repeat.json", "-x.jsonl"])
def test_the_file_name_is_a_slug(tmp_path, name):
    found = problems(tmp_path, PREDICTED, name=name)
    assert any("<slug>.jsonl" in p for p in found)


def test_a_file_that_is_not_utf8_is_reported(tmp_path):
    ledger = write(tmp_path, PREDICTED)
    (ledger / "repeat-detector.jsonl").write_bytes(b"\xff\xfe{}\n")
    assert change_ledger.check(ledger) == ["repeat-detector.jsonl: not UTF-8"]


def test_a_link_is_not_followed(tmp_path):
    outside = tmp_path / "outside.jsonl"
    outside.write_text(json.dumps(PREDICTED) + "\n", encoding="utf-8")
    ledger = tmp_path / "changes"
    ledger.mkdir()
    try:
        (ledger / "linked.jsonl").symlink_to(outside)
    except OSError:
        pytest.skip("symbolic links unavailable")
    assert change_ledger.check(ledger) == ["linked.jsonl: not a regular file"]


def test_no_ledger_directory_is_no_change(tmp_path):
    assert change_ledger.check(tmp_path / "missing") == []


def test_check_exits_non_zero_on_a_problem(tmp_path, capsys):
    ledger = write(tmp_path, PREDICTED, KEPT)
    assert change_ledger.main(["check", "--ledger", str(ledger)]) == 1
    out, err = capsys.readouterr()
    assert "kept with no measurement" in out and "1 change(s), 1 problem(s)" in err
    ledger = write(tmp_path, PREDICTED, MEASURED, KEPT)
    assert change_ledger.main(["check", "--ledger", str(ledger)]) == 0


def test_list_says_where_each_change_stands(tmp_path, capsys):
    ledger = write(tmp_path, PREDICTED, MEASURED, KEPT)
    write(tmp_path, {**PREDICTED, "change": "Template tool errors"}, name="tool-error-templates.jsonl")
    write(tmp_path, raw="oops\n", name="broken.jsonl")
    assert change_ledger.main(["list", "--ledger", str(ledger)]) == 0
    assert capsys.readouterr().out.splitlines() == [
        "broken: invalid (2 problem(s); run check)",
        "repeat-detector: kept, 1 measurement(s), last 2026-12-21 -- Refuse a third identical failing call",
        "tool-error-templates: open, 0 measurement(s), last 2026-12-13 -- Template tool errors",
    ]
