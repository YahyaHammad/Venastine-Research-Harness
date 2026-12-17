"""ROADMAP_v4 §171: shorter tool descriptions for a model whose profile asks.

The decisions (TD1-TD5) are the owner's, so each has a test that a reversal
of it would fail: `full` is the list unchanged, `short` cuts only description
text, nothing a call needs is removed, an approval, cost or where-it-runs
note is kept wherever it stands, and the registry's own schemas are never
changed.
"""

import copy
import json

import pytest

from core import model_profiles, tool_shaping
from tests.conftest import make_model_response, make_stream_sequence
from tools.registry import registry, schema_now

PAIR = ("ANTHROPIC", "claude-haiku-5-5")
OTHER = ("ANTHROPIC", "claude-sonnet-5")


def _builtins() -> list:
    return [schema_now(spec) for spec in registry._tools.values()]


def _without_descriptions(node):
    """The schema with every description string taken out: what a call is
    formed from, and what `short` must leave exactly as it was."""
    if isinstance(node, dict):
        return {key: _without_descriptions(value) for key, value in node.items()
                if not (key == "description" and isinstance(value, str))}
    if isinstance(node, list):
        return [_without_descriptions(value) for value in node]
    return node


def _descriptions(node, path=""):
    if isinstance(node, dict):
        for key, value in node.items():
            if key == "description" and isinstance(value, str):
                yield path, value
            else:
                yield from _descriptions(value, f"{path}/{key}")
    elif isinstance(node, list):
        for index, value in enumerate(node):
            yield from _descriptions(value, f"{path}[{index}]")


def _short(pair=PAIR) -> None:
    saved, message = model_profiles.set_value(*pair, "tool_descriptions",
                                              "short")
    assert saved, message


SYNTHETIC = {
    "name": "book_room",
    "description": "Book a meeting room.\n\nRooms are listed by floor and "
                   "the list is refreshed hourly.\n\nEach booking needs the "
                   "user's approval first.\n\nA room on floor 9 is billed "
                   "to the team's cost centre.",
    "input_schema": {
        "type": "object",
        "properties": {
            "room": {"type": "string", "description": "The room's id. Ids "
                     "come from the list. A room outside the building is "
                     "paid for by the hour."},
            "when": {"type": "object", "description": "When to book it. "
                     "Times are local.",
                     "properties": {"start": {"type": "string",
                                              "description": "Start time. "
                                              "ISO 8601 only."}}},
            "guests": {"type": "array", "items": {
                "type": "string", "description": "A guest's address. The "
                "invite goes out at once."}},
            "kind": {"anyOf": [{"type": "string", "enum": ["a", "b"],
                                "description": "A kind. Rarely needed."}]},
        },
        "required": ["room", "when"],
    },
}


class TestFullIsTheDefault:
    """TD1: nothing changes until a profile says `short`."""

    def test_the_default_is_full(self):
        assert model_profiles.value(*PAIR, "tool_descriptions") == "full"

    def test_full_is_the_same_list(self):
        schemas = _builtins()
        assert tool_shaping.shaped(schemas, *PAIR) is schemas

    def test_short_is_for_its_own_model_only(self):
        _short()
        schemas = _builtins()
        assert tool_shaping.shaped(schemas, *OTHER) is schemas
        assert tool_shaping.shaped(schemas, *PAIR) != schemas

    def test_the_setting_takes_only_its_two_values(self):
        saved, message = model_profiles.set_value(*PAIR, "tool_descriptions",
                                                  "tiny")
        assert not saved
        assert "full or short" in message

    def test_a_hand_edited_value_outside_the_two_is_ignored(self):
        import os
        path = model_profiles.store_path()
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as handle:
            json.dump({"version": model_profiles.STORE_VERSION, "profiles": {
                "|".join(PAIR): {"tool_descriptions": "none"}}}, handle)
        assert model_profiles.value(*PAIR, "tool_descriptions") == "full"
        schemas = _builtins()
        assert tool_shaping.shaped(schemas, *PAIR) is schemas


class TestOnlyTextIsCut:
    """TD2: a call is formed from the same schema either way."""

    @pytest.mark.parametrize("schema", _builtins() + [SYNTHETIC],
                             ids=lambda schema: schema["name"])
    def test_everything_but_the_descriptions_is_unchanged(self, schema):
        assert _without_descriptions(tool_shaping.shortened(schema)) \
            == _without_descriptions(schema)

    def test_the_tool_keeps_its_first_paragraph(self):
        out = tool_shaping.shortened(SYNTHETIC)
        assert out["description"].startswith("Book a meeting room.")
        assert "refreshed hourly" not in out["description"]

    def test_a_field_keeps_its_first_sentence(self):
        fields = tool_shaping.shortened(SYNTHETIC)["input_schema"][
            "properties"]
        assert fields["when"]["description"] == "When to book it."
        assert fields["when"]["properties"]["start"]["description"] \
            == "Start time."
        assert fields["kind"]["anyOf"][0]["description"] == "A kind."
        assert fields["guests"]["items"]["description"] \
            == "A guest's address."

    def test_a_one_sentence_field_is_left_alone(self):
        assert tool_shaping.shortened_field("Search query") == "Search query"

    def test_an_abbreviation_in_brackets_is_not_a_sentence_end(self):
        text = "A read-only command (ls, cat, etc.) whose arguments stay in."
        assert tool_shaping.shortened_field(text) == text

    def test_an_abbreviation_before_lower_case_is_not_a_sentence_end(self):
        text = "A path to read, e.g. a file in the workspace. Relative is fine."
        assert tool_shaping.shortened_field(text) \
            == "A path to read, e.g. a file in the workspace."

    def test_the_built_in_list_gets_shorter(self):
        full = json.dumps(_builtins())
        short = json.dumps([tool_shaping.shortened(s) for s in _builtins()])
        assert len(short) < 0.9 * len(full)


class TestNotesThatAreKept:
    """TD3: a shorter description never makes a call look safer or cheaper."""

    def test_an_approval_paragraph_is_kept(self):
        out = tool_shaping.shortened(SYNTHETIC)["description"]
        assert "Each booking needs the user's approval first." in out

    def test_a_cost_paragraph_is_kept(self):
        out = tool_shaping.shortened(SYNTHETIC)["description"]
        assert "billed to the team's cost centre" in out

    def test_a_cost_sentence_in_a_field_is_kept(self):
        room = tool_shaping.shortened(SYNTHETIC)["input_schema"][
            "properties"]["room"]["description"]
        assert room == ("The room's id. A room outside the building is paid "
                        "for by the hour.")

    def test_a_host_sentence_is_kept(self):
        assert tool_shaping.shortened_field(
            "The command to run. It runs on the host.") \
            == "The command to run. It runs on the host."

    def test_kept_notes_stay_in_their_order(self):
        out = tool_shaping.shortened(SYNTHETIC)["description"]
        assert out.index("approval") < out.index("billed")

    @pytest.mark.parametrize("schema", _builtins(),
                             ids=lambda schema: schema["name"])
    def test_no_built_in_note_is_lost(self, schema):
        """Every sentence of every built-in description that carries a kept
        note is still there, word for word."""
        shortened = dict(_descriptions(tool_shaping.shortened(schema)))
        for path, text in _descriptions(schema):
            for sentence in tool_shaping._SENTENCE_BREAK.split(text):
                if tool_shaping.KEPT_NOTES.search(sentence):
                    assert sentence.strip() in shortened[path], (path,
                                                                 sentence)

    def test_the_shell_command_still_says_it_may_run_on_the_host(self):
        shell = tool_shaping.shortened(schema_now(registry._tools["shell"]))
        assert "ON THE HOST" in shell["input_schema"]["properties"][
            "command"]["description"]
        assert "runs on the HOST" in shell["description"]


class TestTheRegistryIsUntouched:
    """TD4: shaping returns new dicts; the specs stay as they were."""

    def test_shortening_changes_nothing_shared(self):
        before = copy.deepcopy(_builtins())
        _short()
        tool_shaping.shaped(_builtins(), *PAIR)
        assert _builtins() == before

    def test_the_synthetic_schema_is_not_changed(self):
        before = copy.deepcopy(SYNTHETIC)
        tool_shaping.shortened(SYNTHETIC)
        assert SYNTHETIC == before

    def test_an_mcp_style_schema_is_shortened_too(self):
        mcp = {"name": "mcp__x__y", "description": "One.\n\nTwo.",
               "inputSchema": {"properties": {"a": {
                   "description": "First. Second."}}}}
        out = tool_shaping.shortened(mcp)
        assert out["description"] == "One."
        assert out["inputSchema"]["properties"]["a"]["description"] \
            == "First."


class TestTheLoopShapesIt:
    """TD5: the model is sent the shaped list, once per turn."""

    def _sent(self, mocker, pair) -> list:
        from core.loop import RunAgentLoop

        mocker.patch("core.loop.api_initialization", return_value=object())
        stream = mocker.patch(
            "core.loop.call_model_stream",
            side_effect=make_stream_sequence(make_model_response(text="ok")))
        RunAgentLoop.run_agent_conversation(
            user_goal="hi", model=pair[1], provider_name=pair[0],
            max_total_tokens=None)
        return stream.call_args.args[5]

    def test_a_short_profile_reaches_the_model(self, mocker, fake_storage):
        _short()
        sent = self._sent(mocker, PAIR)
        assert sent
        assert all(s == tool_shaping.shortened(s) for s in sent)
        full = {s["name"]: s for s in self._sent(mocker, OTHER)}
        assert any(s != full[s["name"]] for s in sent)
        assert [s["name"] for s in sent] == list(full)

    def test_another_model_gets_the_full_list(self, mocker, fake_storage):
        _short()
        sent = self._sent(mocker, OTHER)
        assert sent == [schema_now(registry._tools[s["name"]]) for s in sent]
