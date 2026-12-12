"""Prompt caching markers (ROADMAP_v4 §151).

A tool loop sends the same prefix on every step: the tool list, the system
prompt, and every message before the newest one. Anthropic bills a cached
read of that prefix at a small fraction of the input price, but only for
the parts of a request marked with `cache_control`, so a request that marks
nothing pays the full input price for the whole conversation on every step.

THREE MARKERS, each at a boundary where what comes before it changes less
often than what comes after (PC1):

  1. the last tool schema, so the tool list is read back even on a turn
     whose system prompt changed;
  2. the end of the STABLE part of the system prompt -- the persona and the
     catalogs, or an agent's own prompt -- and not the session tiers that
     `core.loop.session_tiers` appends after it, which change between turns
     (a new goal, a ticked checklist item, a file mention);
  3. the last block of the newest message, so each step reads back every
     step before it.

The API allows four. The fourth is left free.

WHY THE STABLE LENGTH RIDES ON THE STRING (PC2). The system prompt reaches
`call_model_stream` through a dozen callers -- a CLI turn, a TUI turn, a
wake turn, a one-shot, a subagent, a research pass -- most of which only
pass it on. `session_tiers` returns a `TieredPrompt`, a `str` that also
remembers how much of it is the base. Every caller that passes the prompt
along unchanged keeps that knowledge with no new argument, and any code
that builds a new string from it (a concatenation, a format) gets a plain
`str` back and so loses it -- which is the SAFE direction: a prompt whose
split is unknown is marked as one block, cached whole, exactly as a prompt
no tier was ever added to.

The TTL is `config.yaml`'s `prompt_cache`: `5m` (the API's default),
`1h` (twice the write price, for runs whose steps are often more than five
minutes apart), or `disabled`, which sends no marker at all and so is the
request this harness sent before §151.

Only two routes are marked: the Anthropic API, and OpenRouter when the
model is one of Anthropic's (`anthropic/...`), which OpenRouter documents
as taking the same markers. No other OpenAI-compatible provider is sent
one, because a key a provider does not know is a refused request on the
strict ones.
"""

from __future__ import annotations

from typing import Optional

import config

#: `prompt_cache` values, as config_schema's Literal spells them.
DISABLED = "disabled"
TTL_ONE_HOUR = "1h"


class TieredPrompt(str):
    """A system prompt that knows how much of itself is the stable base.

    `stable_length` is a character count into the string. It is clamped
    to the string's length, so a value past the end means "all of it".
    """

    stable_length: int

    def __new__(cls, text: str, stable_length: int) -> TieredPrompt:
        prompt = super().__new__(cls, text)
        prompt.stable_length = max(0, min(int(stable_length), len(text)))
        return prompt

    def __reduce__(self):
        # copy and pickle rebuild a str subclass by calling __new__ with
        # the text alone, which raises TypeError here (measured); this
        # hands them the length too.
        return (TieredPrompt, (str(self), self.stable_length))


def split(system_prompt: str) -> tuple[str, str]:
    """(stable, tail): the base and what the session tiers appended.

    A plain string is all base, so the whole prompt is cached as one
    block -- right for a prompt no tier was added to, and the safe
    reading of one whose split was lost.
    """
    if isinstance(system_prompt, TieredPrompt):
        cut = system_prompt.stable_length
        text = str(system_prompt)
        return text[:cut], text[cut:]
    return str(system_prompt), ""


def marker() -> Optional[dict]:
    """The `cache_control` value to send, or None when caching is off."""
    setting = getattr(config, "PROMPT_CACHE", DISABLED)
    if setting == DISABLED:
        return None
    if setting == TTL_ONE_HOUR:
        return {"type": "ephemeral", "ttl": "1h"}
    return {"type": "ephemeral"}


def anthropic_system(system_prompt: str, mark: Optional[dict]):
    """The `system` argument: the string as before when nothing is marked,
    otherwise text blocks with the marker at the end of the stable part.

    The blocks' texts concatenate to exactly the prompt, so the model
    reads the same words either way.
    """
    if mark is None:
        return system_prompt
    stable, tail = split(system_prompt)
    blocks = []
    if stable:
        blocks.append({"type": "text", "text": stable,
                       "cache_control": dict(mark)})
    if tail:
        blocks.append({"type": "text", "text": tail})
    # An empty prompt: the API refuses an empty text block, so send the
    # empty string the request carried before.
    return blocks or system_prompt


def mark_last_tool(tools, mark: Optional[dict]):
    """The tool list with the marker on its last schema. A COPY of that one
    schema: the registry hands out the same dicts on every call."""
    if mark is None or not tools:
        return tools
    marked = list(tools)
    marked[-1] = {**marked[-1], "cache_control": dict(mark)}
    return marked


#: Blocks the API does not accept a marker on.
_UNMARKABLE = frozenset({"thinking", "redacted_thinking"})


def mark_last_message(messages: list, mark: Optional[dict]) -> list:
    """The Anthropic messages with the marker on the last block of the
    newest one. Copies the message and the block it changes and nothing
    else, because the translated history can share its content lists
    with the conversation memory.

    A string content becomes one text block, which is the same message to
    the API. A message whose last block cannot carry a marker, or an empty
    one, is left as it is: the request is still made, uncached past the
    markers before it.
    """
    if mark is None or not messages:
        return messages
    last = messages[-1]
    content = last.get("content")
    if isinstance(content, str):
        if not content:
            return messages
        blocks = [{"type": "text", "text": content,
                   "cache_control": dict(mark)}]
    elif isinstance(content, list) and content:
        block = content[-1]
        if not isinstance(block, dict) or block.get("type") in _UNMARKABLE:
            return messages
        if block.get("type") == "text" and not block.get("text"):
            return messages
        blocks = list(content[:-1]) + [{**block, "cache_control": dict(mark)}]
    else:
        return messages
    return list(messages[:-1]) + [{**last, "content": blocks}]


#: The provider name OpenRouter's entry has in providers.json, and the
#: prefix of its model names that are Anthropic's.
OPENROUTER = "OPENROUTER"
_OPENROUTER_ANTHROPIC = "anthropic/"


def openrouter_marks(provider_name: str, model: str) -> bool:
    """Whether this OpenAI-compatible request is sent markers."""
    return (provider_name == OPENROUTER
            and str(model).lower().startswith(_OPENROUTER_ANTHROPIC))


def openrouter_system_message(system_prompt: str, mark: dict) -> dict:
    """OpenRouter's system message with the marker on the stable part, as
    content parts -- the shape its prompt-caching guide shows for an
    explicit breakpoint. The tail goes in a second, unmarked part."""
    stable, tail = split(system_prompt)
    parts = []
    if stable:
        parts.append({"type": "text", "text": stable,
                      "cache_control": dict(mark)})
    if tail:
        parts.append({"type": "text", "text": tail})
    return {"role": "system", "content": parts or str(system_prompt)}
