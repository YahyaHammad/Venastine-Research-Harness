"""
test_prompt_cache.py -- prompt caching markers (ROADMAP_v4 §151).

What is pinned here, at the wire the SDK fakes capture:

  * the three markers -- the last tool, the end of the system prompt's
    stable part, the newest message's last block -- and no fourth;
  * the split itself: the base before the session tiers carries the
    marker, the tiers after it do not, and the blocks' texts add up to the
    prompt the model was always sent;
  * `prompt_cache: 1h` puts the one-hour TTL on every marker, and
    `disabled` sends the request exactly as it was before §151;
  * nothing the request is built from is changed in place -- the registry's
    schemas and the conversation memory's content lists are shared;
  * OpenRouter's Claude models get the system marker and the top-level
    automatic marker, and no other OpenAI-compatible request gets either.
"""

import copy

import pytest

import config
from core import prompt_cache
from core.client import call_model_stream
from core.prompt_cache import TieredPrompt
from tests.test_client_translation import _stream_anthropic, _stream_openai


@pytest.fixture(autouse=True)
def _no_provider_data(monkeypatch):
    # The same isolation tests/test_client_translation.py uses: the
    # gitignored providers.json must not decide what these send.
    monkeypatch.setattr("core.client.load_provider_data", lambda: {})


@pytest.fixture
def five_minutes(monkeypatch):
    monkeypatch.setattr(config, "PROMPT_CACHE", "5m")


def _drain(client, provider, model, messages, system_prompt, tools):
    for _ in call_model_stream(client, provider, model, messages,
                               system_prompt, tools):
        pass


TOOLS = [
    {"name": "read_file", "description": "Read.",
     "input_schema": {"type": "object", "properties": {}}},
    {"name": "web_search", "description": "Search.",
     "input_schema": {"type": "object", "properties": {}}},
]

HISTORY = [
    {"role": "user", "content": "first question"},
    {"role": "assistant", "text": "",
     "tool_calls": [{"id": "t1", "name": "read_file", "input": {}}]},
    {"role": "tool", "tool_call_id": "t1", "content": "file text"},
]

EPHEMERAL = {"type": "ephemeral"}


def _markers(captured):
    """Every cache_control in the captured request, by where it sits."""
    found = []
    for index, tool in enumerate(captured.get("tools") or []):
        if "cache_control" in tool:
            found.append(("tool", index, tool["cache_control"]))
    system = captured.get("system")
    if isinstance(system, list):
        for index, block in enumerate(system):
            if "cache_control" in block:
                found.append(("system", index, block["cache_control"]))
    for m_index, message in enumerate(captured.get("messages") or []):
        content = message.get("content")
        if isinstance(content, list):
            for b_index, block in enumerate(content):
                if isinstance(block, dict) and "cache_control" in block:
                    found.append(("message", (m_index, b_index),
                                  block["cache_control"]))
    return found


class TestTheAnthropicRequest:

    def test_three_markers_at_the_three_boundaries(self, five_minutes):
        captured = {}
        prompt = TieredPrompt("BASE\n\n## Persistent objective\nG", 4)
        _drain(_stream_anthropic(captured), "ANTHROPIC", "claude-opus-5-5",
               HISTORY, prompt, TOOLS)
        assert _markers(captured) == [
            ("tool", 1, EPHEMERAL),
            ("system", 0, EPHEMERAL),
            ("message", (2, 0), EPHEMERAL),
        ]

    def test_the_tiers_are_not_inside_the_marked_block(self, five_minutes):
        captured = {}
        tail = "\n\n## Persistent objective\nfinish the survey"
        prompt = TieredPrompt("BASE" + tail, 4)
        _drain(_stream_anthropic(captured), "ANTHROPIC", "claude-opus-5-5",
               HISTORY, prompt, TOOLS)
        system = captured["system"]
        assert system[0] == {"type": "text", "text": "BASE",
                             "cache_control": EPHEMERAL}
        assert system[1] == {"type": "text", "text": tail}
        # The model reads the same words it always did.
        assert "".join(block["text"] for block in system) == prompt

    def test_a_plain_prompt_is_cached_whole(self, five_minutes):
        """A string that lost its split -- built by concatenation, say --
        is one marked block: the safe reading, never a wrong cut."""
        captured = {}
        _drain(_stream_anthropic(captured), "ANTHROPIC", "claude-opus-5-5",
               HISTORY, "BASE" + "\n\ntail", TOOLS)
        assert captured["system"] == [{"type": "text", "text": "BASE\n\ntail",
                                       "cache_control": EPHEMERAL}]

    def test_one_hour_is_on_every_marker(self, monkeypatch):
        monkeypatch.setattr(config, "PROMPT_CACHE", "1h")
        captured = {}
        _drain(_stream_anthropic(captured), "ANTHROPIC", "claude-opus-5-5",
               HISTORY, TieredPrompt("BASE tail", 4), TOOLS)
        marks = [mark for _, _, mark in _markers(captured)]
        assert marks == [{"type": "ephemeral", "ttl": "1h"}] * 3

    def test_disabled_sends_the_request_as_before(self, monkeypatch):
        monkeypatch.setattr(config, "PROMPT_CACHE", "disabled")
        captured = {}
        _drain(_stream_anthropic(captured), "ANTHROPIC", "claude-opus-5-5",
               HISTORY, TieredPrompt("BASE tail", 4), TOOLS)
        assert captured["system"] == "BASE tail"
        assert captured["tools"] == TOOLS
        assert _markers(captured) == []

    def test_a_string_message_becomes_one_marked_text_block(self,
                                                            five_minutes):
        captured = {}
        _drain(_stream_anthropic(captured), "ANTHROPIC", "claude-opus-5-5",
               [{"role": "user", "content": "hello"}], "BASE", TOOLS)
        assert captured["messages"] == [{"role": "user", "content": [
            {"type": "text", "text": "hello", "cache_control": EPHEMERAL}]}]

    def test_no_tools_means_no_tool_marker(self, five_minutes):
        captured = {}
        _drain(_stream_anthropic(captured), "ANTHROPIC", "claude-opus-5-5",
               HISTORY, "BASE", [])
        assert [where for where, _, _ in _markers(captured)] == [
            "system", "message"]

    def test_nothing_shared_is_changed_in_place(self, five_minutes):
        tools = [dict(tool) for tool in TOOLS]
        user_blocks = [{"type": "text", "text": "look"}]
        history = [{"role": "user", "content": user_blocks}]
        _drain(_stream_anthropic({}), "ANTHROPIC", "claude-opus-5-5",
               history, "BASE", tools)
        assert all("cache_control" not in tool for tool in tools)
        assert user_blocks == [{"type": "text", "text": "look"}]


class TestTheMessageMarker:

    def test_a_thinking_block_is_never_marked(self):
        messages = [{"role": "assistant", "content": [
            {"type": "thinking", "thinking": "", "signature": "s"}]}]
        assert prompt_cache.mark_last_message(messages, EPHEMERAL) is messages

    def test_an_empty_message_is_left_alone(self):
        messages = [{"role": "user", "content": ""}]
        assert prompt_cache.mark_last_message(messages, EPHEMERAL) is messages

    def test_a_tool_result_carries_the_marker(self):
        block = {"type": "tool_result", "tool_use_id": "t1", "content": "x"}
        marked = prompt_cache.mark_last_message(
            [{"role": "user", "content": [block]}], EPHEMERAL)
        assert marked[0]["content"][0] == {**block,
                                           "cache_control": EPHEMERAL}


class TestTieredPrompt:

    def test_it_is_the_string_it_holds(self):
        prompt = TieredPrompt("BASE tail", 4)
        assert prompt == "BASE tail"
        assert isinstance(prompt, str)
        assert prompt_cache.split(prompt) == ("BASE", " tail")

    def test_a_length_past_the_end_means_all_of_it(self):
        assert TieredPrompt("BASE", 99).stable_length == 4

    def test_building_a_new_string_drops_the_split(self):
        """The safe direction: a concatenation is a plain str, cached as
        one block, rather than a TieredPrompt cut in the wrong place."""
        joined = TieredPrompt("BASE tail", 4) + " more"
        assert type(joined) is str
        assert prompt_cache.split(joined) == ("BASE tail more", "")

    def test_it_survives_a_deep_copy(self):
        """copy and pickle rebuild a str subclass through __new__, which
        needs the length; without __reduce__ they raise TypeError."""
        prompt = copy.deepcopy(TieredPrompt("BASE tail", 4))
        assert isinstance(prompt, TieredPrompt)
        assert prompt.stable_length == 4


class TestOpenRouter:

    def test_claude_gets_the_system_and_automatic_markers(self,
                                                          five_minutes):
        captured = {}
        _drain(_stream_openai(captured), "OPENROUTER",
               "anthropic/claude-opus-5-5", HISTORY,
               TieredPrompt("BASE tail", 4), TOOLS)
        assert captured["messages"][0] == {"role": "system", "content": [
            {"type": "text", "text": "BASE", "cache_control": EPHEMERAL},
            {"type": "text", "text": " tail"}]}
        assert captured["extra_body"] == {"cache_control": EPHEMERAL}

    def test_another_openrouter_model_gets_neither(self, five_minutes):
        captured = {}
        _drain(_stream_openai(captured), "OPENROUTER", "qwen/qwen3-coder",
               HISTORY, TieredPrompt("BASE tail", 4), TOOLS)
        assert captured["messages"][0] == {"role": "system",
                                           "content": "BASE tail"}
        assert "extra_body" not in captured

    def test_another_provider_serving_a_claude_name_gets_neither(
            self, five_minutes):
        """Only OpenRouter documents the markers on this wire; a strict
        provider refuses a key it does not know."""
        captured = {}
        _drain(_stream_openai(captured), "DEEPSEEK",
               "anthropic/claude-opus-5-5", HISTORY, "BASE", TOOLS)
        assert "extra_body" not in captured
        assert captured["messages"][0]["content"] == "BASE"

    def test_disabled_sends_neither(self, monkeypatch):
        monkeypatch.setattr(config, "PROMPT_CACHE", "disabled")
        captured = {}
        _drain(_stream_openai(captured), "OPENROUTER",
               "anthropic/claude-opus-5-5", HISTORY, "BASE", TOOLS)
        assert "extra_body" not in captured
