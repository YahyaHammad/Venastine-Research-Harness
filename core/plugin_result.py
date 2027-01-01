"""
core/plugin_result.py

ROADMAP_v4 §166 (PN60). How much of a plugin tool's result reaches the
model: `max_tool_output_chars`, the bound an MCP tool's result has.

A LONGER ONE KEEPS ITS SHAPE (owner). A plugin returns a JSON object, and
what the model needs next -- a total, the marker of the next page -- is
often its smallest field and its last. So small fields stay whole, a long
text keeps its start and a long list its first items, and one field, NOTE,
says what is missing. It is JSON either way.

No I/O, no plugin, no registry: core/plugin_tools.py calls it on what the
runner sent. A plugin's MCP servers do not come through here, because
mcp_client/client.py bounds their results as it does your own servers'.
"""

from __future__ import annotations

import json
import logging

import config
from safety.policy_enforcement import cut_text, redact_output_text

logger = logging.getLogger(__name__)

#: The field that says what was left out. It is the harness's: a field the
#: plugin gave this name is replaced when the result is cut.
NOTE = "result_cut"
#: The note is on top of the bound, as an MCP result's is, so it has bounds
#: of its own: how many places it names, and how much of each one's path.
MAX_PLACES = 10
MAX_PATH_CHARS = 80
#: A value with less room than this is left out rather than cut to a scrap.
MIN_ROOM = 40
#: How deep it looks for something to shorten.
MAX_DEPTH = 12


def bounded(result: dict, tool: str) -> dict:
    """`result`, or a shorter one that says what it left out."""
    bound = int(config.MAX_TOOL_OUTPUT_CHARS)
    try:
        size = _size(result)
    except RecursionError:
        return {"error": "the result is nested too deeply to be measured"}
    if size <= bound:
        return result
    notes: list = []
    kept = _fields({k: v for k, v in result.items() if k != NOTE}, bound, "",
                   notes, 0)
    if NOTE in result:
        notes.append(f"this note replaces the tool's own {NOTE}")
    if not notes:
        # The output policy took enough out of it on its own.
        return kept
    places = notes[:MAX_PLACES]
    if len(notes) > MAX_PLACES:
        places.append(f"and {len(notes) - MAX_PLACES} more places")
    kept[NOTE] = (f"This result had {size:,} characters and may have "
                  f"{bound:,} (max_tool_output_chars), so it was shortened: "
                  f"{'; '.join(places)}. The rest is whole. Ask the tool for "
                  f"less, or for the next part, if it takes that.")
    logger.warning("Plugin tool %s returned %d characters; it was shortened "
                   "(max_tool_output_chars is %d) and the result says so in band.",
                   tool, size, bound)
    return kept


def _size(value) -> int:
    """How many characters `value` takes as JSON, as an MCP result's is
    measured."""
    return len(json.dumps(value, ensure_ascii=False))


def _place(path: str) -> str:
    """A path as the note names it. Its words are the plugin's."""
    return path if len(path) <= MAX_PATH_CHARS else (
        cut_text(path, MAX_PATH_CHARS) + "...")


def _shorter(value, room: int, path: str, notes: list, depth: int):
    """`value` in about `room` characters, or None when nothing of it is
    worth keeping. Each thing left out adds a line to `notes`."""
    size = _size(value)
    if size <= room:
        return value
    if room >= MIN_ROOM and depth < MAX_DEPTH:
        if isinstance(value, dict):
            return _fields(value, room, path, notes, depth + 1)
        if isinstance(value, list):
            return _items(value, room, path, notes, depth + 1)
        if isinstance(value, str):
            # The output policy reads the text whole, before the cut.
            clean = redact_output_text(value)
            if _size(clean) <= room:
                return clean
            # In proportion, since JSON writes some characters as two or six,
            # and again while the start is where those are.
            text = clean
            while (taken := _size(text)) > room:
                text = cut_text(text, room * len(text) // taken)
            notes.append(f"{_place(path)} has its first {len(text):,} of "
                         f"{len(clean):,} characters")
            return text
    notes.append(f"{_place(path)} is left out ({size:,} characters)")
    return None


def _items(items: list, room: int, path: str, notes: list, depth: int) -> list:
    """The first items that fit, or part of the first when it does not."""
    kept, left = [], room - 2
    for item in items:
        left -= _size(item) + 2
        if left < 0:
            break
        kept.append(item)
    if not kept:
        kept = [_shorter(items[0], room - 2, f"{path}[0]", notes, depth)]
    if len(kept) < len(items):
        notes.append(f"{_place(path)} has its first "
                     f"{len(kept):,} of {len(items):,} items")
    return kept


def _fields(fields: dict, room: int, path: str, notes: list,
            depth: int) -> dict:
    """Every field: the small ones whole, and the others an equal share of
    what those leave. A table with too many fields for that keeps the ones
    that fit, in order."""
    names = {key: _size(key) + 4 for key in fields}
    sizes = {key: _size(value) for key, value in fields.items()}
    left = room - 2 - sum(names.values())
    if left < sum(min(size, MIN_ROOM) for size in sizes.values()):
        kept, left = {}, room - 2
        for key, value in fields.items():
            if names[key] + sizes[key] <= left:
                kept[key] = value
                left -= names[key] + sizes[key]
        notes.append(f"{_place(path) or 'the result'} has "
                     f"{len(kept):,} of its {len(fields):,} fields")
        return kept
    out = {}
    for n, key in enumerate(sorted(fields, key=sizes.get)):
        share = left // (len(fields) - n)
        out[key] = _shorter(fields[key], share,
                            f"{path}.{key}" if path else key, notes, depth)
        left -= min(sizes[key], share)
    return {key: out[key] for key in fields}
