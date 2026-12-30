"""ROADMAP_v4 §166, PN60: how much of a plugin tool's result reaches the
model, and what it says about the rest.

`bounded` is called here on plain dicts. The last class goes through a real
runner under `process`, as tests/test_plugin_tools.py does.
"""

import json

import pytest

import config
from core import plugin_result, plugin_runner, plugin_tools
from core.plugin_result import NOTE, bounded
from tests.test_plugin_tools import (
    call,
    home,
    install,
    needs_process,
    project,
    tool_files,
    tools_env,
)

__all__ = ["home", "project", "tools_env"]  # fixtures, used by name

BOUND = 5_000
KEY = "ghp_" + "a1B2" * 9


@pytest.fixture(autouse=True)
def small_bound(monkeypatch):
    monkeypatch.setattr(config, "MAX_TOOL_OUTPUT_CHARS", BOUND)


def size(value) -> int:
    return len(json.dumps(value, ensure_ascii=False))


def cut(result: dict) -> dict:
    out = bounded(result, "plugin__words__probe")
    without = {k: v for k, v in out.items() if k != NOTE}
    assert size(without) <= BOUND
    assert len(out[NOTE]) < 1_500
    json.dumps(out)
    return out


def test_a_result_inside_the_bound_is_the_same_object():
    result = {"text": "a" * (BOUND - len('{"text": ""}'))}
    assert size(result) == BOUND
    assert bounded(result, "t") is result
    result["text"] += "a"
    assert NOTE in bounded(result, "t")


def test_a_long_list_keeps_its_first_items_and_the_fields_after_it():
    papers = [{"title": f"Paper {i}", "abstract": "word " * 40}
              for i in range(300)]
    out = cut({"papers": papers, "total": 812, "next_page": "marker-2"})
    assert out["total"] == 812 and out["next_page"] == "marker-2"
    n = len(out["papers"])
    assert n > 10 and out["papers"] == papers[:n]
    assert f"papers has its first {n} of 300 items" in out[NOTE]
    assert "5,000 (max_tool_output_chars)" in out[NOTE]


def test_a_long_text_keeps_its_start():
    out = cut({"title": "T", "text": "word " * 5_000, "pages": 31})
    assert out["title"] == "T" and out["pages"] == 31
    assert out["text"].startswith("word word")
    assert f"text has its first {len(out['text']):,} of 25,000" in out[NOTE]


def test_long_fields_share_what_the_small_ones_leave():
    out = cut({"a": "x " * 9_000, "ok": True, "b": "y " * 9_000, "c": "z " * 500})
    assert out["c"] == "z " * 500 and out["ok"] is True
    assert abs(len(out["a"]) - len(out["b"])) < 10 and len(out["a"]) > 1_500
    assert list(out)[:4] == ["a", "ok", "b", "c"], "the plugin's own order"


def test_it_looks_inside_an_only_item_that_is_too_long():
    out = cut({"docs": [{"id": 7, "text": "word " * 5_000}, {"id": 8}], "n": 2})
    (doc,) = out["docs"]
    assert doc["id"] == 7 and doc["text"].startswith("word")
    assert "docs[0].text has its first" in out[NOTE]
    assert "docs has its first 1 of 2 items" in out[NOTE]


def test_a_table_of_too_many_fields_keeps_the_ones_that_fit():
    out = cut({"rows": {f"k{i}": i for i in range(5_000)}, "ok": True})
    n = len(out["rows"])
    assert out["ok"] is True and list(out["rows"])[:2] == ["k0", "k1"]
    assert f"rows has {n} of its 5,000 fields" in out[NOTE]
    out = cut({"text": "word " * 5_000, **{f"k{i}": i for i in range(2_000)}})
    assert "k0" in out and "the result has" in out[NOTE], (
        "one long field does not take the short ones after it with it")
    # Names that leave almost no room: whole fields, not a name beside nothing.
    out = cut({"k" * 100 + str(i): "word " * 30 for i in range(45)})
    assert len(out) > 15
    assert all(v == "word " * 30 for k, v in out.items() if k != NOTE)


def test_a_list_of_small_items_counts_what_is_between_them():
    out = cut({"counts": [1] * 50_000})
    assert 1_500 < len(out["counts"]) < 1_700


def test_json_that_writes_a_character_as_two_still_fits():
    cut({"text": '"\n' * 20_000})
    cut({"text": "\x01" * 20_000})
    cut({"text": "\x01" * 5_000 + "word " * 20_000})


def test_what_cannot_be_shortened_is_named():
    out = cut({"n": int("9" * 4_000), "m": int("8" * 4_000), "ok": 1})
    assert out["ok"] == 1 and None in (out["n"], out["m"])
    assert "is left out (4,000 characters)" in out[NOTE]


def test_many_cuts_name_ten_places_and_count_the_rest():
    out = cut({f"part{i}": "word " * 900 for i in range(15)})
    assert out[NOTE].count("has its first") == plugin_result.MAX_PLACES
    assert "and 5 more places" in out[NOTE]


def test_a_long_field_name_does_not_make_the_note_long():
    out = cut({"name " * 300: "word " * 5_000})
    assert "..." in out[NOTE]


def test_the_note_is_the_harnesss_own():
    out = cut({NOTE: "nothing is missing", "text": "word " * 5_000})
    assert "nothing is missing" not in out[NOTE] and "shortened" in out[NOTE]
    kept = {NOTE: "a short result's own field"}
    assert bounded(kept, "t") is kept


def test_a_result_that_is_short_once_it_is_redacted_has_no_note():
    text = " ".join([KEY] * 130)
    assert size({"text": text}) > BOUND
    out = bounded({"text": text, "n": 1}, "t")
    assert out["n"] == 1 and KEY not in out["text"] and NOTE not in out


def test_a_result_too_deep_to_measure_is_an_error(monkeypatch):
    # Patched, because the depth json.dumps gives up at is Python's own.
    def too_deep(*args, **kwargs):
        raise RecursionError
    monkeypatch.setattr(plugin_result.json, "dumps", too_deep)
    assert "nested too deeply" in bounded({"a": {}}, "t")["error"]


def test_one_long_text_far_down_is_left_out_whole():
    value = "word " * 5_000
    for _ in range(plugin_result.MAX_DEPTH + 2):
        value = {"a": value}
    assert "is left out" in cut({"deep": value, "ok": True})[NOTE]


@pytest.mark.parametrize("bound", [1, 30, 200])
def test_a_tiny_bound_still_answers(monkeypatch, bound):
    monkeypatch.setattr(config, "MAX_TOOL_OUTPUT_CHARS", bound)
    for result in ({"text": "word " * 100}, {"a": [1] * 500, "b": "c" * 500}):
        assert "shortened" in bounded(result, "t")[NOTE]


@pytest.mark.parametrize("before", range(4_900, 4_990, 3))
def test_no_piece_of_a_key_survives_a_cut(before):
    """The policy that runs after this matches only a whole one."""
    out = cut({"text": "x" * (before - 1) + " " + KEY + " tail" * 2_000})
    assert not any(KEY[i:i + 8] in out["text"] for i in range(len(KEY) - 7))


class TestThroughTheRunner:

    CODE = ('def run(params, context):\n'
            '    if params.get("fail"):\n'
            '        raise ValueError("word " * 30_000)\n'
            '    if params.get("plain"):\n'
            '        return "word " * 30_000\n'
            '    return {"items": ["word " * 20] * 900, "next_page": 2}\n')

    @pytest.fixture
    def long(self, tools_env, tmp_path):  # noqa: F811
        install(tmp_path, tool_files(workspace="none", code=self.CODE))

    @needs_process
    def test_a_long_result(self, long):
        out = call({})
        assert out["next_page"] == 2 and "of 900 items" in out[NOTE]
        assert size(out) < BOUND + 1_500

    @needs_process
    def test_a_bare_value(self, long):
        assert "result has its first" in call({"plain": True})[NOTE]

    @needs_process
    def test_a_failed_call_is_held_to_it_too(self, long, monkeypatch):
        monkeypatch.setattr(config, "MAX_TOOL_OUTPUT_CHARS", 50_000)
        out = call({"fail": True})
        assert "ValueError: word" in out["error"] and NOTE not in out
        assert all(len(line) <= plugin_tools.MAX_ERROR_CHARS
                   for line in out["trace"])
        monkeypatch.setattr(config, "MAX_TOOL_OUTPUT_CHARS", 1_000)
        out = call({"fail": True})
        assert "ValueError: word" in out["error"] and NOTE in out
        assert size(out) < 2_500

    def test_the_runners_own_limit_is_the_larger(self):
        assert plugin_runner.MAX_RESULT_BYTES > 50_000
