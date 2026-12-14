"""Check a built-in tool call's arguments against its own schema before it
runs (ROADMAP_v4 §153, TE1-TE3).

A model that leaves out a required argument, or names a mode a tool does
not have, used to learn that from whatever the handler raised, if it raised
anything readable. This answers first, from the schema the model was sent,
in one line that says which argument and what the tool accepts.

Two checks and no more (TE1), decided with the owner:

- **a required argument is missing**, unless its schema gives it a
  default (the owner's choice): shell lists `rationale` and
  `requires_network` as required so the model states them, and runs on
  their defaults when it does not, so refusing them would refuse calls that
  run today; and
- **a value is not one of the values a property lists** (an `enum`, also
  inside an `anyOf` or a `$ref`, which is how pydantic writes `Optional`
  and `Literal`).

No type checks: the handlers validate with pydantic in lax mode, which
accepts "5" for an int on purpose, and a strict check here would refuse
calls that run today. Only the top level, because that is where both kinds
of mistake were seen. **MCP tools are left out** (TE2): their schemas are a
third party's, and their servers answer for their own arguments.

A tool's own `refusal_check` answers first (the owner's choice: a generic
message is the last fallback), so a protected path or a session cap is
still named in the tool's own words; this answers only when that has
nothing to say.

The message names the argument and the accepted values, never the value the
model sent, for `tools/base.py`'s reason: a refusal that does not echo cannot
leak what no redaction pattern knows.
"""

from __future__ import annotations

from typing import Optional

_MISSING = object()


def _resolve(node: dict, defs: dict) -> dict:
    ref = node.get("$ref")
    if isinstance(ref, str) and ref.startswith("#/$defs/"):
        return defs.get(ref[len("#/$defs/"):], {})
    return node


def _allowed_values(prop: dict, defs: dict):
    """The values a property lists, or None when it lists none.

    `anyOf` counts only when every branch is an enum or null: a property
    that may be an enum OR a free string lists nothing."""
    prop = _resolve(prop, defs)
    if "enum" in prop:
        return list(prop["enum"])
    branches = prop.get("anyOf")
    if not isinstance(branches, list) or not branches:
        return None
    allowed = []
    for branch in branches:
        branch = _resolve(branch, defs)
        if "enum" in branch:
            allowed.extend(branch["enum"])
        elif branch.get("type") == "null":
            allowed.append(None)
        else:
            return None
    return allowed


def _spelled(value) -> str:
    return "null" if value is None else str(value)


def problems(tool_name: str, schema: dict, params) -> Optional[str]:
    """Why these arguments do not fit the tool's schema, in one line, or
    None. `schema` is the tool's whole schema, as registered."""
    if tool_name.startswith("mcp__"):
        return None
    input_schema = schema.get("input_schema") or {}
    if not isinstance(params, dict):
        return None  # a parse error, answered before this is asked
    defs = input_schema.get("$defs") or {}
    found = []
    props = input_schema.get("properties") or {}
    # A required field that declares a default is asked for, not needed:
    # shell's `rationale` and `requires_network` are listed so the model
    # states them, and run with their defaults when it does not.
    missing = [name for name in input_schema.get("required") or ()
               if name not in params
               and not (isinstance(props.get(name), dict)
                        and "default" in props[name])]
    if missing:
        found.append("missing required "
                     + ", ".join(f"`{name}`" for name in missing))
    for name, prop in props.items():
        value = params.get(name, _MISSING)
        if value is _MISSING or not isinstance(prop, dict):
            continue
        allowed = _allowed_values(prop, defs)
        if allowed is not None and value not in allowed:
            found.append(f"`{name}` must be one of "
                         + ", ".join(_spelled(v) for v in allowed))
    if not found:
        return None
    return (f"Invalid arguments for {tool_name}: {'; '.join(found)}. The "
            f"call was not made. Reissue it with arguments that fit the "
            f"tool's schema.")
