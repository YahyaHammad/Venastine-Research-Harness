"""
tools/builtin/forget.py

ROADMAP_v4 §165: the model deletes one of its own durable memories.

`remember` could write a memory and only the user could remove one
(`/forget`, ROADMAP_v2 §21b M15), so a memory the model knew was stale stayed
in every later prompt until somebody noticed. This is the other half.

APPROVAL-GATED, LIKE `remember` (FM1, the owner's choice A). A delete lasts as
long as a write: a memory removed by a page the model read is gone from every
later conversation, and nobody sees it go. So the user is asked, and the
prompt shows the memory's own text and the model's reason, never only a
label. A soft delete with a restore window was the close alternative (B); it
can follow if the prompts prove too frequent, which is §21's "make it visible
and undoable" answer rather than a reason to drop the gate.

BY LABEL, MADE BY THE HARNESS (FM2). The model names a memory by the label
the Remembered list shows (memories.manager.labels), never by its text (M15:
a phrase can match two) and never by a label it made up. A label that
matches no listed memory, or more than one, is refused before anyone is
asked (refusal_check), so nobody approves a delete that would not happen.

OFF UNTIL `forget_memories` IS ON (FM4), and offered to a conversation only
(FM5): GRANT_NEVER keeps it out of every research pass and every subagent
sign-off, as for `remember`.
"""

import config

TOOL_SCHEMA = {
    "name": "forget",
    "description": (
        "Delete one memory from the Remembered list in your instructions, "
        "when it is no longer true or its forget-when has come. Name it by "
        "the label the list shows at the start of the memory, exactly as "
        "written there, and say why it no longer applies. The user is asked "
        "to approve every deletion. Do not forget a memory only because the "
        "current task does not need it."
    ),
    "input_schema": {
        "type": "object",
        "properties": {
            "label": {
                "type": "string",
                "description": "The memory's label as the Remembered list "
                               "shows it, e.g. m3f2a.",
            },
            "reason": {
                "type": "string",
                "description": "Why the memory no longer applies, in one "
                               "sentence. The user reads it before "
                               "approving.",
            },
        },
        "required": ["label", "reason"],
    },
}


def _field(params, name: str):
    """One parameter, or None. Params need not be an object: the gates are
    total over whatever the model emitted (tests/test_tool_arguments.py)."""
    return params.get(name) if isinstance(params, dict) else None


def _find(params):
    from memories.manager import manager

    return manager.find(_field(params, "label"))


def refusal_check(params: dict, context=None):
    """A label that names no single listed memory is refused before the
    user is asked (FM2): approving a delete that cannot happen wastes their
    attention and teaches them to approve without reading."""
    row, why = _find(params)
    return None if row is not None else f"forget: {why}"


def approval_notice(params: dict, context) -> str:
    """What the user approves: the memory's own words and how far it
    reached, and the model's reason (FM1)."""
    from memories.manager import manager

    row, why = _find(params)
    if row is None:
        return f"forget: {why}"
    where = ("every conversation, in any project" if row["scope"] == "global"
             else f"conversations in {manager.scope_path() or 'this project'}")
    reason = " ".join(str(_field(params, "reason") or "").split()) or "(none given)"
    return (f"Will forget, from {where}:\n  {row['content']!r}\n"
            f"  because: {reason}")


def run(params: dict) -> dict:
    from storage import forget_memory

    if not config.FORGET_MEMORIES:
        return {"error": "forget is off. The user can remove a memory with "
                         "/forget."}
    row, why = _find(params)
    if row is None:
        return {"error": f"forget: {why}"}
    if not forget_memory(row["id"]):
        return {"error": f"forget: the memory {_field(params, 'label')!r} was "
                         f"already gone."}
    return {"result": f"Forgotten: {row['content']}"}


def available() -> bool:
    """ToolSpec.available_check: offered only while `forget_memories` is on
    (FM4) and the prompt lists memories, which is where its labels are."""
    return bool(config.FORGET_MEMORIES) and config.MAX_INJECTED_MEMORIES > 0
