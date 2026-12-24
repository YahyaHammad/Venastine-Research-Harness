"""ROADMAP_v3 §115 (ME4, ME15-ME17, ME22): the change ledger's schema, what may
stand behind a change, and recording one.

`test_the_repository_ledger_is_valid` holds the entries that are there to the
schema, and every part of a default run to an entry that shipped it. That a
change HAS an entry is test_shipped_run.py's to catch, which works out what a
default run is; here the parts are made up.
"""

import json
import os
from types import SimpleNamespace

import pytest

from scripts import change_ledger

PREDICTED = {
    "event": "predicted", "date": "2026-12-13",
    "change": "Refuse a third identical failing call",
    "refs": ["ROADMAP_v3 §115"], "alters": ["prompt"],
    "prediction": "Fewer repeated failing calls per run",
    "measure": "Repeated-failure count in the misleading-source study",
}
MEASURED = {
    "event": "measured", "date": "2026-12-20",
    "kind": "study", "what": "20 questions, the arm beside the pipeline", "models": 1,
    "graded_by": "person", "result": "Repeats fell from 9 to 2 across 20 runs",
    "metrics": {"repeats_before": 9, "repeats_after": 2},
}
SHIPPED = {"event": "shipped", "date": "2026-12-21", "behind": "study",
           "reason": "Fewer repeats", "parts": {"prompt/Pass 1": "sha256:b"}}
KEPT = {"event": "decided", "date": "2026-12-21", "outcome": "kept",
        "reason": "Fewer repeats and no drop in the pass rate"}


def write(tmp_path, *lines, name="repeat-detector.jsonl", raw=None):
    ledger = tmp_path / "changes"
    ledger.mkdir(exist_ok=True)
    text = raw if raw is not None else "".join(json.dumps(line) + "\n" for line in lines)
    (ledger / name).write_text(text, encoding="utf-8")
    return ledger


def check(ledger):
    """Every problem in a ledger of the test's own, which no run rests on."""
    return change_ledger.check(ledger, shipped=ledger.parent / "no-such-record.json")


def problems(tmp_path, *lines, **kw):
    return check(write(tmp_path, *lines, **kw))


def run(ledger, *command):
    """The command line on a ledger of the test's own. Its record of what
    each part rests on is beside it, so nothing reads the repository's."""
    return change_ledger.main(["--ledger", str(ledger),
                               "--shipped", str(ledger.parent / "shipped.json"), *command])


def test_the_repository_ledger_is_valid():
    assert change_ledger.check() == []
    assert change_ledger.read_shipped(), "no part of a default run rests on anything"


def test_a_whole_history_is_valid(tmp_path):
    assert problems(tmp_path, PREDICTED, MEASURED, MEASURED, SHIPPED, KEPT) == []


def test_an_open_change_is_valid(tmp_path):
    assert problems(tmp_path, PREDICTED) == []
    assert problems(tmp_path, PREDICTED, MEASURED) == []


@pytest.mark.parametrize("outcome", ["reverted", "abandoned"])
def test_a_change_dropped_unmeasured_is_valid(tmp_path, outcome):
    """An abandoned route is recorded too, and needs no study to be dropped."""
    assert problems(tmp_path, PREDICTED, {**KEPT, "outcome": outcome}) == []


def without(line, key):
    return {name: value for name, value in line.items() if name != key}


def of_kind(kind):
    """MEASURED as another kind of measurement has it: who graded it is a
    study's to say."""
    return MEASURED if kind == "study" else {**without(MEASURED, "graded_by"), "kind": kind}


@pytest.mark.parametrize("graded_by", change_ledger.GRADERS)
def test_a_study_says_who_graded_it(tmp_path, graded_by):
    assert problems(tmp_path, PREDICTED, {**MEASURED, "graded_by": graded_by}) == []


def test_a_study_that_does_not_say_who_graded_it_is_refused(tmp_path):
    assert problems(tmp_path, PREDICTED, without(MEASURED, "graded_by")) == [
        "repeat-detector.jsonl:2: lacks 'graded_by': a study says who graded it, "
        "person, model, both"]


def test_a_grader_the_ledger_does_not_know_is_refused(tmp_path):
    (found,) = problems(tmp_path, PREDICTED, {**MEASURED, "graded_by": "nobody"})
    assert "has graded_by 'nobody'; expected one of person, model, both" in found


@pytest.mark.parametrize("kind", [k for k in change_ledger.KINDS if k != "study"])
def test_nothing_but_a_study_says_who_graded_it(tmp_path, kind):
    assert problems(tmp_path, PREDICTED, of_kind(kind)) == []
    assert problems(tmp_path, PREDICTED, {**MEASURED, "kind": kind}) == [
        "repeat-detector.jsonl:2: has 'graded_by', which only a study has"]


def test_a_change_does_not_ship_behind_a_study_only_a_model_graded(tmp_path):
    """ME22: such a study is recorded like any other, and nothing rests on it
    until a person has graded a sample."""
    by_model = {**MEASURED, "graded_by": "model"}
    assert problems(tmp_path, PREDICTED, by_model) == []
    assert problems(tmp_path, PREDICTED, by_model, SHIPPED) == [
        "repeat-detector.jsonl:3: shipped behind a study only a model graded; a "
        "person must have graded at least a sample of it"]


@pytest.mark.parametrize("first, second", [
    ("model", "both"), ("model", "person"), ("both", "model"), ("person", "model")])
def test_one_study_a_person_graded_is_enough(tmp_path, first, second):
    assert problems(tmp_path, PREDICTED, {**MEASURED, "graded_by": first},
                    {**MEASURED, "graded_by": second}, SHIPPED) == []


def test_a_model_s_study_does_not_stop_a_change_shipping_on_something_else(tmp_path):
    by_model = {**MEASURED, "graded_by": "model"}
    assert problems(tmp_path, PREDICTED, by_model, of_kind("comparison"),
                    {**SHIPPED, "behind": "comparison"}) == []
    assert problems(tmp_path, PREDICTED, by_model,
                    {**SHIPPED, "behind": "exception"}) == []


def test_a_person_s_grades_shipped_after_the_change_are_too_late(tmp_path):
    found = problems(tmp_path, PREDICTED, {**MEASURED, "graded_by": "model"}, SHIPPED,
                     {**MEASURED, "date": SHIPPED["date"]})
    assert len(found) == 1 and "only a model graded" in found[0]


def test_kept_needs_a_measurement(tmp_path):
    found = problems(tmp_path, PREDICTED, KEPT)
    assert len(found) == 1 and "kept with no measurement" in found[0]


def test_the_prediction_comes_first_and_once(tmp_path):
    assert any("first line must be the prediction" in p
               for p in problems(tmp_path, MEASURED, PREDICTED))
    assert any("second prediction" in p
               for p in problems(tmp_path, PREDICTED, PREDICTED))


def test_the_decision_comes_last_and_once(tmp_path):
    assert any("must be last" in p for p in problems(
        tmp_path, PREDICTED, MEASURED, KEPT, {**MEASURED, "date": KEPT["date"]}))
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
    found = problems(tmp_path, {**PREDICTED, "alters": alters})
    assert len(found) == 1 and "alters" in found[0]


def test_every_alters_value_is_accepted(tmp_path):
    assert problems(tmp_path, {**PREDICTED, "alters": list(change_ledger.ALTERS)}) == []


@pytest.mark.parametrize("field,value", [
    ("change", ""), ("change", "   "), ("prediction", 3), ("refs", []), ("refs", [1]),
])
def test_text_fields_are_not_empty(tmp_path, field, value):
    found = problems(tmp_path, {**PREDICTED, field: value})
    assert len(found) == 1 and repr(field) in found[0]


@pytest.mark.parametrize("models", [["some-model"], "some-model", None, -1, True, 1.5])
def test_a_measurement_counts_its_models_and_names_none(tmp_path, models):
    """A provider or a model is not named in a tracked file."""
    found = problems(tmp_path, PREDICTED, {**MEASURED, "models": models})
    assert found == ["repeat-detector.jsonl:2: 'models' must be how many models "
                     "it ran on, a whole number"]
    assert problems(tmp_path, PREDICTED, {**MEASURED, "models": 0}) == []


@pytest.mark.parametrize("metrics", [{}, {"a": "9"}, {"a": True}, [1]])
def test_metrics_are_numbers(tmp_path, metrics):
    assert problems(tmp_path, PREDICTED, {**MEASURED, "metrics": metrics}) == [
        "repeat-detector.jsonl:2: 'metrics' must be a non-empty object of numbers"]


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
    assert check(ledger) == ["repeat-detector.jsonl: not UTF-8"]


def test_a_link_is_not_followed(tmp_path):
    outside = tmp_path / "outside.jsonl"
    outside.write_text(json.dumps(PREDICTED) + "\n", encoding="utf-8")
    ledger = tmp_path / "changes"
    ledger.mkdir()
    try:
        (ledger / "linked.jsonl").symlink_to(outside)
    except OSError:
        pytest.skip("symbolic links unavailable")
    assert check(ledger) == ["linked.jsonl: not a regular file"]


def test_no_ledger_directory_is_no_change(tmp_path):
    assert check(tmp_path / "missing") == []


def test_check_exits_non_zero_on_a_problem(tmp_path, capsys):
    ledger = write(tmp_path, PREDICTED, KEPT)
    assert run(ledger, "check") == 1
    out, err = capsys.readouterr()
    assert "kept with no measurement" in out and "1 change(s), 1 problem(s)" in err
    ledger = write(tmp_path, PREDICTED, MEASURED, KEPT)
    assert run(ledger, "check") == 0


# ---------------------------------------------------------------------------
# What may stand behind a change (ME17)
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("behind", change_ledger.INSTRUMENTS)
def test_an_instrument_stands_behind_a_change_only_once_it_was_used(tmp_path, behind):
    shipped = {**SHIPPED, "behind": behind}
    assert problems(tmp_path, PREDICTED, shipped) == [
        f"repeat-detector.jsonl:2: shipped behind a {behind} with no measured "
        "line of that kind above it"]
    assert problems(tmp_path, PREDICTED, of_kind(behind), shipped) == []
    # Used afterwards is not behind it, and nor is another instrument.
    after = {**of_kind(behind), "date": SHIPPED["date"]}
    assert len(problems(tmp_path, PREDICTED, shipped, after)) == 1
    another = next(k for k in change_ledger.KINDS if k != behind)
    assert len(problems(tmp_path, PREDICTED, of_kind(another), shipped)) == 1


def test_a_measurement_that_is_none_of_the_three_stands_behind_nothing(tmp_path):
    other = of_kind("other")
    assert problems(tmp_path, PREDICTED, other) == []
    assert problems(tmp_path, PREDICTED, other, {**SHIPPED, "behind": "other"}) == [
        "repeat-detector.jsonl:3: has behind 'other'; expected one of comparison, "
        "sweep, study, exception"]


def test_an_exception_says_why_and_needs_no_measurement(tmp_path):
    excepted = {**SHIPPED, "behind": "exception", "reason": "A misspelt word."}
    assert problems(tmp_path, PREDICTED, excepted) == []
    assert problems(tmp_path, PREDICTED, {**excepted, "reason": " "}) == [
        "repeat-detector.jsonl:2: 'reason' must be a non-empty string"]


def test_a_change_ships_only_what_it_said_it_would_alter(tmp_path):
    """A prompt edit that also moved a score did something its author did not
    expect, which is what the prediction is there to show."""
    both = {**SHIPPED, "parts": {"prompt/Pass 1": "sha256:b", "score/claims": "sha256:c"}}
    assert problems(tmp_path, PREDICTED, MEASURED, both) == [
        "repeat-detector.jsonl:3: ships a change to score, which 'alters' does not name"]
    assert problems(tmp_path, {**PREDICTED, "alters": ["prompt", "score"]}, MEASURED, both) == []


@pytest.mark.parametrize("parts", [{}, [], {"Pass 1": "x"}, {"prompt/Pass 1": 3},
                                   {"prompt/Pass 1": ""}])
def test_parts_are_named_and_have_values(tmp_path, parts):
    assert len(problems(tmp_path, PREDICTED, MEASURED, {**SHIPPED, "parts": parts})) == 1


# ---------------------------------------------------------------------------
# Recording a change (ME15, ME16)
# ---------------------------------------------------------------------------

BASE = {**PREDICTED, "change": "What there was", "alters": list(change_ledger.ALTERS)}
THEN = {"prompt/Pass 1": "sha256:a", "score/claims": "sha256:s", "pass/steps": "100"}
NOW = {**THEN, "prompt/Pass 1": "sha256:b"}


@pytest.fixture
def book(tmp_path):
    """A ledger whose one entry shipped THEN, and `repeat-detector` predicted
    and measured. `book.rests_on()` reads which change each part rests on."""
    ledger = write(tmp_path, BASE, name="base.jsonl")
    write(tmp_path, PREDICTED, MEASURED)
    where = {"ledger": ledger, "shipped": tmp_path / "shipped.json"}
    change_ledger.ship("base", "exception", "What there was.", parts=THEN,
                       today="2026-12-13", **where)

    def ship(slug="repeat-detector", behind="study", parts=NOW, today="2026-12-22"):
        return change_ledger.ship(slug, behind, "Why.", parts=parts, today=today, **where)

    def revert(slug="repeat-detector", parts=THEN, today="2026-12-23"):
        return change_ledger.revert(slug, "Worse.", parts=parts, today=today, **where)

    def moved(parts):
        return change_ledger.moved(parts, change_ledger.read_shipped(where["shipped"]),
                                   change_ledger.read_all(ledger))

    def text():
        return {p.name: p.read_bytes() for p in [*ledger.iterdir(), where["shipped"]]}

    return SimpleNamespace(
        ship=ship, revert=revert, moved=moved, text=text, ledger=ledger,
        check=lambda: change_ledger.check(**where),
        report=lambda: change_ledger.report(**where),
        rests_on=lambda: change_ledger.read_shipped(where["shipped"]),
        entries=lambda slug: change_ledger.read(ledger / f"{slug}.jsonl")[0])


def test_a_part_that_moved_is_seen_until_it_is_shipped(book):
    assert book.moved(THEN) == {}
    assert book.moved(NOW) == {"prompt/Pass 1": ("sha256:a", "sha256:b")}
    assert book.ship() == {"prompt/Pass 1": ("sha256:a", "sha256:b")}
    assert book.moved(NOW) == {}
    assert book.rests_on() == {"prompt/Pass 1": "repeat-detector", "score/claims": "base",
                               "pass/steps": "base"}
    assert book.entries("repeat-detector")[-1] == {
        "event": "shipped", "date": "2026-12-22", "behind": "study", "reason": "Why.",
        "parts": {"prompt/Pass 1": "sha256:b"}}
    assert book.check() == []


def test_going_back_to_an_earlier_value_unsaid_is_seen(book):
    """A merge that takes the wrong side of a conflict puts an old prompt back.
    That it shipped once is not that it ships now."""
    book.ship()
    assert book.moved(THEN) == {"prompt/Pass 1": ("sha256:b", "sha256:a")}


def test_a_part_a_run_gains_or_loses_is_a_change_too(book):
    parts = {"prompt/Pass 1": "sha256:a", "score/claims": "sha256:s", "wording/tool": "sha256:t"}
    assert book.moved(parts) == {"pass/steps": ("100", None), "wording/tool": (None, "sha256:t")}
    write(book.ledger.parent, {**PREDICTED, "alters": ["pass", "wording"]}, name="tools.jsonl")
    book.ship("tools", "exception", parts)
    assert book.moved(parts) == {} and "pass/steps" not in book.rests_on()
    assert book.entries("tools")[-1]["parts"] == {"pass/steps": None, "wording/tool": "sha256:t"}
    assert book.check() == []


def test_nothing_is_written_when_a_change_cannot_be_recorded(book):
    before = book.text()
    with pytest.raises(change_ledger.LedgerError, match="already has"):
        book.ship(parts=THEN)
    with pytest.raises(change_ledger.LedgerError, match="no measured line of that kind"):
        book.ship(behind="sweep")
    with pytest.raises(change_ledger.LedgerError, match="does not name"):
        book.ship(parts={**NOW, "score/claims": "sha256:other"})
    with pytest.raises(change_ledger.LedgerError, match="before the line above it"):
        book.ship(today="2026-12-01")
    with pytest.raises(change_ledger.LedgerError, match="'predicted' line first"):
        book.ship("no-such-change")
    assert book.text() == before


def test_a_change_with_something_wrong_in_it_ships_nothing(book):
    write(book.ledger.parent, raw="oops\n", name="broken.jsonl")
    with pytest.raises(change_ledger.LedgerError, match="not JSON"):
        book.ship("broken", "exception")


def test_a_recorded_value_changed_by_hand_is_seen(book):
    """Editing the record so that it agrees is what a red check invites."""
    book.ship()
    path = book.ledger.parent / "shipped.json"
    for by_hand, expected in [
            ("base", {"prompt/Pass 1": ("sha256:a", "sha256:b")}),
            ("no-such-change", {"prompt/Pass 1": (None, "sha256:b")})]:
        path.write_text(json.dumps({**book.rests_on(), "prompt/Pass 1": by_hand}), encoding="utf-8")
        assert book.moved(NOW) == expected
    assert book.check() == [
        "shipped.json: 'prompt/Pass 1' rests on 'no-such-change', which has no valid entry"]
    path.write_text(json.dumps({**book.rests_on(), "prompt/Pass 1": "base",
                                "score/claims": "repeat-detector"}), encoding="utf-8")
    assert book.check() == [
        "shipped.json: 'score/claims' rests on 'repeat-detector', which did not ship it"]


def test_a_change_taken_out_rests_its_parts_where_they_were(book):
    book.ship()
    with pytest.raises(change_ledger.LedgerError, match="still what repeat-detector shipped"):
        book.revert(parts=NOW)
    book.revert()
    assert set(book.rests_on().values()) == {"base"} and book.moved(THEN) == {}
    assert book.entries("repeat-detector")[-1] == {
        "event": "decided", "date": "2026-12-23", "outcome": "reverted", "reason": "Worse."}
    assert book.check() == []


def test_a_revert_is_only_of_what_the_change_shipped(book):
    book.ship()
    before = book.text()
    with pytest.raises(change_ledger.LedgerError, match="did not ship what else has moved: pass/steps"):
        book.revert(parts={**THEN, "pass/steps": "250"})
    with pytest.raises(change_ledger.LedgerError, match="not what any other change shipped"):
        book.revert(parts={**THEN, "prompt/Pass 1": "sha256:new"})
    with pytest.raises(change_ledger.LedgerError, match="still what base shipped"):
        book.revert("base", parts=NOW)
    write(book.ledger.parent, PREDICTED, name="unshipped.jsonl")
    with pytest.raises(change_ledger.LedgerError, match="shipped nothing"):
        book.revert("unshipped")
    (book.ledger / "unshipped.jsonl").unlink()
    assert book.text() == before


def test_a_revert_leaves_a_later_change_s_parts_alone(book):
    """`repeat-detector` shipped two parts and a later change has moved one."""
    first = {**NOW, "prompt/Pass 2": "sha256:p"}
    book.ship(parts=first)
    write(book.ledger.parent, PREDICTED, MEASURED, name="later.jsonl")
    after = {**first, "prompt/Pass 1": "sha256:c"}
    book.ship("later", parts=after)
    gone = {k: v for k, v in after.items() if k != "prompt/Pass 2"}
    with pytest.raises(change_ledger.LedgerError, match="what else has moved: prompt/Pass 1"):
        book.revert(parts={**gone, "prompt/Pass 1": "sha256:a"})
    book.revert(parts=gone)
    assert book.rests_on()["prompt/Pass 1"] == "later" and "prompt/Pass 2" not in book.rests_on()
    assert book.moved(gone) == {} and book.check() == []


def test_a_revert_does_not_rest_a_part_on_a_change_that_was_dropped(book):
    book.ship()
    book.revert()
    write(book.ledger.parent, PREDICTED, MEASURED, name="later.jsonl")
    book.ship("later", parts={**THEN, "prompt/Pass 1": "sha256:c"}, today="2026-12-24")
    with pytest.raises(change_ledger.LedgerError, match="not what any other change shipped"):
        book.revert("later", parts=NOW, today="2026-12-24")


def test_nothing_rests_on_a_change_that_was_dropped(book):
    book.ship()
    with open(book.ledger / "repeat-detector.jsonl", "a", encoding="utf-8") as handle:
        handle.write(json.dumps({**KEPT, "date": "2026-12-23", "outcome": "abandoned"}) + "\n")
    assert book.check() == [
        "shipped.json: 'prompt/Pass 1' rests on 'repeat-detector', which was abandoned"]


def test_list_says_where_each_change_stands_and_what_nothing_is_behind(book):
    book.ship()
    write(book.ledger.parent, {**PREDICTED, "change": "Template tool errors"}, name="templates.jsonl")
    write(book.ledger.parent, raw="oops\n", name="broken.jsonl")
    assert book.report() == [
        "base: shipped on an exception, 0 measurement(s), 2 part(s) of a default run, "
        "last 2026-12-13 -- What there was",
        "broken: invalid (2 problem(s); run check)",
        "repeat-detector: shipped behind a study, 1 measurement(s), 1 part(s) of a default "
        "run, last 2026-12-22 -- Refuse a third identical failing call",
        "templates: open, 0 measurement(s), 0 part(s) of a default run, last 2026-12-13 "
        "-- Template tool errors",
        "",
        "No measurement stands behind 2 of the 3 part(s) of a default run. The exceptions:",
        "  base, 2 part(s): What there was.",
    ]


def test_the_command_line_records_and_refuses(book, monkeypatch, capsys):
    monkeypatch.setattr(change_ledger, "default_run_parts", lambda: NOW)
    assert run(book.ledger, "ship", "repeat-detector", "--behind", "sweep", "--reason", "x") == 1
    assert "no measured line of that kind" in capsys.readouterr().err
    assert run(book.ledger, "ship", "repeat-detector", "--behind", "study", "--reason", "x") == 0
    assert capsys.readouterr().out == "prompt/Pass 1: sha256:a -> sha256:b\n"
    monkeypatch.setattr(change_ledger, "default_run_parts", lambda: THEN)
    assert run(book.ledger, "revert", "repeat-detector", "--reason", "Worse.") == 0
    assert run(book.ledger, "check") == 0


def test_a_run_that_could_not_be_worked_out_says_why(monkeypatch):
    def failed(command, **kwargs):
        assert "AGENT_WORKSPACE" not in kwargs["env"]
        return SimpleNamespace(stdout="1 error\n", stderr="boom")
    monkeypatch.setitem(os.environ, "AGENT_WORKSPACE", "somewhere")
    monkeypatch.setattr(change_ledger.subprocess, "run", failed)
    with pytest.raises(change_ledger.LedgerError, match="could not work out(?s:.*)boom"):
        change_ledger.default_run_parts()
