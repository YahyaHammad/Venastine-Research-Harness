"""
core/tool_shaping.py

Shorter tool descriptions for a model whose profile asks for them.
ROADMAP_v4 §171 (TD1-TD5).

WHY THIS EXISTS. Every tool the model is offered arrives with its whole
description and a description per parameter, on every call. A frontier
model reads them and chooses well; the report behind ROADMAP_v4 found a
small model spending its window on them and choosing worse as the list
grew. The fix it proposed is per model, so it is a §169 profile setting:
`tool_descriptions: short` for a flagged model, `full` (the default) for
everyone else.

WHAT IS CUT, AND WHAT NEVER IS (TD2, TD3). A tool keeps its name, its
first paragraph and its whole input schema -- every parameter, type, enum,
default and `required` list -- because a call the model cannot form is
worse than a long description. Only description TEXT is shortened: a
tool's description to its first paragraph, a parameter's to its first
sentence. A sentence or paragraph that says a call needs approval, costs
money, or runs outside the sandbox is kept wherever it stands, because a
shorter description must never make a call look safer or cheaper than it
is. `KEPT_NOTES` below is that list; it only ever keeps text.

NEVER IN PLACE. The registry's schemas are shared by every run; this
returns new dicts and leaves the specs as they were, so one model's
profile cannot shorten what another model is shown.

ONE SHAPE PER RUN. The loop shapes the list once, where it builds it, so
the tools a model sees do not change between the steps of a turn and the
§151 cache prefix holds.
"""

from __future__ import annotations

import copy
import re
from typing import Optional

from core import model_profiles

#: Words that mark a note a shortened description keeps (TD3): a call that
#: is asked about first, one that costs or spends, and one that runs on the
#: user's own machine rather than in the sandbox. Matched on whole words,
#: case-insensitive, in English, which is the language of every built-in
#: description.
KEPT_NOTES = re.compile(
    r"\b(?:approv\w*|permission\w*|confirm\w*|cost\w*|charg\w*|spend\w*|"
    r"pay\w*|paid|price\w*|billed|billing|fee|fees|credits?|money|"
    r"host|sandbox\w*|unsandboxed)\b",
    re.IGNORECASE)

#: Where a sentence ends: a full stop, question or exclamation mark, then
#: space and something that can start a sentence. "(ls, cat, etc.) whose"
#: is not a break, because what follows is lower case.
_SENTENCE_BREAK = re.compile(r"(?<=[.!?])\s+(?=[A-Z0-9`(\"'*])")

#: Keys under which JSON Schema nests a schema that can carry its own
#: description. Walked so a nested object's fields are shortened the same
#: way, and nothing else in the schema is touched.
_NESTED_ONE = ("items", "additionalProperties", "not")
_NESTED_MANY = ("anyOf", "oneOf", "allOf", "prefixItems")
_NESTED_MAP = ("properties", "$defs", "definitions", "patternProperties")


def shortened_text(text: str, split) -> str:
    """The first piece of `text` and every later piece with a kept note,
    in their order, joined back the way they were split."""
    pieces, joiner = split(text)
    if len(pieces) <= 1:
        return text
    kept = [pieces[0]] + [piece for piece in pieces[1:]
                          if KEPT_NOTES.search(piece)]
    return joiner.join(kept)


def _paragraphs(text: str):
    return [p for p in re.split(r"\n\s*\n", text.strip()) if p], "\n\n"


def _sentences(text: str):
    return _SENTENCE_BREAK.split(text.strip()), " "


def shortened_description(text: str) -> str:
    """A tool's description: its first paragraph, and any later paragraph
    with a kept note."""
    return shortened_text(text, _paragraphs)


def shortened_field(text: str) -> str:
    """A parameter's description: its first sentence, and any later
    sentence with a kept note."""
    return shortened_text(text, _sentences)


def _shorten_schema(node) -> None:
    """Shorten every `description` string in a JSON Schema node, in place
    on the copy the caller made, and touch nothing else."""
    if not isinstance(node, dict):
        return
    if isinstance(node.get("description"), str):
        node["description"] = shortened_field(node["description"])
    for key in _NESTED_ONE:
        _shorten_schema(node.get(key))
    for key in _NESTED_MANY:
        for child in node.get(key) or ():
            _shorten_schema(child)
    for key in _NESTED_MAP:
        children = node.get(key)
        if isinstance(children, dict):
            for child in children.values():
                _shorten_schema(child)


def shortened(schema: dict) -> dict:
    """One tool schema with shorter descriptions, as a new dict."""
    out = copy.deepcopy(schema)
    if isinstance(out.get("description"), str):
        out["description"] = shortened_description(out["description"])
    for key in ("input_schema", "parameters", "inputSchema"):
        _shorten_schema(out.get(key))
    return out


def shaped(schemas: list, provider_name: Optional[str],
           model: Optional[str]) -> list:
    """The tool list as this model's profile asks for it (TD1). `full`, the
    default, is the list unchanged, the very same objects."""
    if model_profiles.value(provider_name, model, "tool_descriptions") \
            != model_profiles.SHORT:
        return schemas
    return [shortened(schema) for schema in schemas]
