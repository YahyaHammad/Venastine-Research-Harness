"""
core/replay.py

Turns a stored thread back into something a shell can display
(ROADMAP_v2 §27, bug 1).

WHY THIS EXISTS AT ALL. Resuming a thread loaded its history correctly and
showed NOTHING: `ConversationMemory(thread_id=...)` reads the full history
at construction, but the TUI's picker callback swapped the object and wrote
one line, and `main.py --thread` printed "Resuming thread: <uuid>" and
dropped straight into the prompt. In the TUI it was worse than blank -- the
PREVIOUS thread's transcript stayed on screen under the new thread's id, so
the screen actively lied about which conversation was loaded.

WHY IT IS ONE FUNCTION AND NOT TWO RENDERERS. D12 makes the CLI a permanent
fallback, so both shells replay (§27 T5, §26's L6 again). What may be shown,
and in what form, is a policy decision that must not differ between them --
so the policy lives here and each shell only decides how to paint the
entries it is handed. §26 spent a decision (L2, "one translation site") on
exactly this shape.

THE ARCHIVE, NEVER THE DERIVED VIEW (T3). `storage.archive_history()`
returns every message ever written, compaction or not.
`ConversationMemory.messages` on a compacted thread BEGINS with the
synthesized summary that §21's M8 says must never be mistaken for something
a person said -- and replaying it would render harness-generated text under
a `you ›` label, which is precisely the mistake M8 exists to prevent. It
also means a replayed thread shows what was originally said rather than a
condensation of it, which is what a human resuming a conversation is looking
for.

THE LIVE VIEW SHOWS MORE THAN THIS ONE, DELIBERATELY (§41). Since batch 41
the TUI renders a `write` or an `edit` as an inline diff, and a REPLAYED one
here still shows `param_digest`. That is not a gap to close: a replay reads
the archive, which records what was called and never what the file held at
the time, so the digest is genuinely all this function has. The live view is
better informed because it was there.

REASONING IS REPLAYED, SINCE §44. §38 captured thinking for display and
persisted none of it, so reopening a thread showed the answers with the
reasoning silently missing -- the same conversation rendered two different
ways depending on whether the session had been closed. The blocks are
stored now (storage.MessageLog.thinking) and _reasoning_text pulls the
prose back out of them. What a shell does with the entry is still the
shell's: the TUI honours tui.show_thinking, because that is a display
setting rather than a fact about the thread.

TOOL RESULTS ARE SKIPPED, TOOL CALLS ARE ONE LINE (T4). A grounding-heavy
thread carries hundreds of kilobytes of fetched page text in its
`tool_result` rows; replaying that would bury the conversation in the
material the conversation was about. The call is what says what happened,
and `param_digest` says WHICH url or query -- redacted, because a tool
argument can carry a credential and this is now the third place one could
surface.

T4 IS UNCHANGED BY §55, AND §55 IS WHY IT CAN STAY. A result is still not
replayed into the conversation; it is now REACHABLE from the line that
produced it, because every tool line carries `(OPENS_CALL, call id)` and
`core/call_view.py` reads the same archive on demand (TR6/TR7). That is
the distinction worth keeping straight if either side is ever revisited:
T4 is about what a replay PUTS IN FRONT of a reader, and §55 is about what
a reader can ask for. A feature that inlined the output would be T4 undone
rather than extended.
"""

from __future__ import annotations

from typing import Optional
from uuid import UUID

from storage import archive_history
from tools.registry import registry

#: One replayed entry: (role, text, links). The roles are transcript palette
#: roles (tui/themes.role_styles), so the TUI can paint them with what it
#: already has and the CLI can label them. Deliberately NOT the neutral
#: message shape -- a caller of this function is rendering, not reasoning
#: about history, and handing it messages would invite a second policy
#: decision about tool results at the call site.
#:
#: `links` is batch 65's, and it does not narrow the sentence above: a
#: click target is a RENDERING fact about a line, not part of what was
#: said. It is here because the alternative is worse -- a tool line's
#: digest truncates a long URL, so without it a resumed thread would draw
#: the same characters as a live turn and quietly refuse to open them,
#: which is the one conversation rendered two ways that Section 44 removed
#: for thinking spans. Empty for every entry that is not a tool call.
#:
#: `opens` is §47's, widened by ROADMAP_v3 §49 (SS14) and again by §55
#: (TR7): `(kind, call id)` for a tool line, and `()` only where there is
#: no call id to carry. The id is the model's own id for the call that
#: drew the line, and the kind is `OPENS_THREAD`, `OPENS_SESSION` or
#: `OPENS_CALL` -- the registry is asked, so this file does not have to
#: know that `spawn_subagent` is special and cannot come to disagree with
#: the TUI about which lines are openable.
#:
#: SINCE §55 THE GATE IS THE ID, NOT THE KIND. `registry.opens()` has no
#: empty answer any more, so an unarmed line is one whose call the archive
#: cannot be asked about rather than one whose tool declared nothing.
#: It does not widen the sentence above either: a caller is still
#: rendering rather than reasoning about history, and what a line opened
#: is a fact about the LINE. Without it a resumed conversation would draw
#: `▸ spawn_subagent` exactly as the live turn did and refuse to open it
#: -- the same divergence §44 removed for thinking spans, and batch 65
#: for a truncated URL.
#:
#: IT CARRIES THE KIND, not just the id, and that is what SS14 needed:
#: a `▸ shell_background` line opens a SESSION, which is read from the
#: manager or rebuilt from the wake rows it wrote rather than replayed
#: from the archive. A bare id would have left the reader on the other
#: side of the click guessing, and guessing by tool name there is the
#: second copy this slot exists to avoid.
ReplayEntry = tuple[str, str, tuple[str, ...], tuple]


def replay_entries(thread_id: UUID) -> list[ReplayEntry]:
    """A stored thread as display entries, oldest first (§27 T3/T4).

    Empty for a thread with no messages -- a `/new` thread that was never
    used is a real state, and the shells write their own "nothing here yet"
    line rather than this function inventing one.
    """
    entries: list[ReplayEntry] = []
    switch = None
    for message in archive_history(thread_id):
        role = message.get("role")
        if role == "user":
            text = _as_text(message.get("content"))
            if not message.get("harness"):
                switch = None
            if message.get("harness"):
                # ROADMAP_v3 §49 (SS5). The HARNESS wrote this row -- a
                # background session's result -- so it must not replay under
                # `you ›`, which is M8's mistake for the compaction summary.
                # Its first line only, for T4's reason: the rest is program
                # output the model was given, which can run to thousands of
                # lines and would bury the conversation it interrupted.
                header = text.split("\n", 1)[0].strip()
                if header:
                    entries.append(("wake", header, (), ()))
            elif text:
                entries.append(("user", text, (), ()))
            # Batch 91. The run this message started FAILED, and why. Right
            # after it, because nothing else from that run was ever written:
            # without this a subagent whose first call failed replays as its
            # task and nothing else, which is indistinguishable from a run
            # still thinking. `error` is a harness voice (META_ROLES), so
            # /copy conversation leaves it out as it leaves out the live
            # `[error: ...]` line.
            failure = message.get("error")
            if failure:
                entries.append(("error", f"This run failed: {failure}", (), ()))
        elif role == "assistant":
            text = _as_text(message.get("text"))
            calls = message.get("tool_calls") or []
            if message.get("second_model") not in (None, switch):
                # ROADMAP_v4 §180 (FB6). Every reply the second model gave
                # carries the record, and the live turn said it once.
                from core.second_model import switched_line

                entries.append(("system", "— " + switched_line(
                    message["second_model"]) + " —", (), ()))
            switch = message.get("second_model")
            if is_empty_reply(text, message.get("thinking"), calls):
                # ROADMAP_v3 §126 (NR6). Derived from the row, with no
                # marker stored (the owner's choice), so the empty replies
                # stored before this line existed are drawn too.
                entries.append(("system", EMPTY_REPLY_LINE, (), ()))
            else:
                entries.extend(step_entries(
                    _reasoning_text(message.get("thinking")), text, calls))
            if message.get("finish_reason") == "refused":
                # ROADMAP_v4 §179 (SF4). The live turn's own line, so a
                # reopened thread does not show half an answer, or a call
                # that never ran, as if the turn had finished. Imported here
                # because core/loop.py imports this module.
                from core.loop import REFUSED_STOP, stop_note

                note = stop_note(REFUSED_STOP, refusal=message.get("refusal"))
                entries.append(("system", f"[stopped early: {REFUSED_STOP}"
                                          f"{note}]", (), ()))
        # role == "tool": skipped by T4. Not a gap -- see the module
        # docstring. The CALL above is the record that it happened.
    return entries


def step_entries(reasoning: str, text: str, tool_calls) -> list[ReplayEntry]:
    """One model step as display entries: its reasoning, its text, then a
    line per tool call.

    BEFORE the answer, because that is the order it happened in and the
    order the live transcript drew it in (§43 RM1 puts one `venastine ›`
    above whichever came first). A replay that reordered the turn would be
    the same defect as one that reflowed it.

    PUBLIC SINCE ROADMAP_v3 §86 (A81), because the CLI's live turn prints
    each step through this as it finishes. A replay and the turn it
    replays are then one function's output over the same three things,
    which is what keeps the CLI from showing a turn one way while it runs
    and another way when its thread is resumed (#225).
    """
    entries: list[ReplayEntry] = []
    if reasoning:
        entries.append(("thinking", reasoning, (), ()))
    if text:
        entries.append(("assistant", text, (), ()))
    for call in tool_calls:
        entries.append(("tool", *_tool_marker(call)))
    return entries


def reasoning_text(record) -> str:
    """`_reasoning_text`, for a caller outside this module (§86, A81): the
    CLI reads a live response's reasoning with the replay's own reader."""
    return _reasoning_text(record)


#: ROADMAP_v3 §126 (NR6). How a bare empty reply is drawn: by replay for a
#: stored row, and by both shells live, beside the ask or the end notice.
#: The owner's wording. A `system` line, so /copy conversation leaves it out.
EMPTY_REPLY_LINE = "[empty reply: no text, no reasoning and no tool call]"


def is_empty_reply(text, thinking, tool_calls) -> bool:
    """§126 (NR5): a reply with no text, no readable reasoning and no tool
    call. Whitespace counts as no text, RO1's rule, because none of it
    reaches a person; reasoning is read through `_reasoning_text`, so a
    record holding only `redacted_thinking` or a signature is empty to a
    reader too. The loop asks about such a reply and replay draws it, and
    this one rule is what keeps the two from disagreeing about which."""
    return (not tool_calls and not (text or "").strip()
            and not _reasoning_text(thinking))


def _reasoning_text(record) -> str:
    """The displayable prose out of a stored thinking record (§44).

    The record holds the PROVIDER'S blocks, because that is what goes back
    on the wire; this is the other half of the same data, for a human. Two
    shapes reach here -- Anthropic's `thinking` blocks and the
    v1-compatible `reasoning_content` one -- and both are read by field
    name rather than by provider, so a third costs a name and not a
    branch.

    `redacted_thinking` contributes NOTHING and that is correct: it is
    opaque ciphertext meaningful only to the model, so rendering it would
    put a wall of base64 under a `venastine ›` label. It still travels on
    the wire; this function is about what a person sees.

    The third shape arrived with ROADMAP_v3 §83 and cost the name it was
    promised: a ChatGPT plan's `reasoning` item keeps its readable part in
    `summary`, a list of `summary_text` parts, beside `encrypted_content`,
    which contributes nothing for `redacted_thinking`'s reason.
    """
    if not isinstance(record, dict):
        return ""
    parts = []
    for block in record.get("blocks") or []:
        if not isinstance(block, dict):
            continue
        values = [block.get("thinking") or block.get("text")]
        values += [part.get("text") for part in block.get("summary") or []
                   if isinstance(part, dict)]
        parts.extend(value.strip() for value in values
                     if isinstance(value, str) and value.strip())
    return "\n\n".join(parts)


def _tool_marker(call: dict) -> tuple[str, tuple[str, ...], str]:
    """One line for one tool call, its click targets, and its own id.

    The line is the name, then a redacted param digest.

    The digest comes from `registry.call_digest` rather than from a
    local copy -- it redacts BEFORE truncating, and a second
    implementation is how that ordering regresses in one place and
    not the other (§27's note on _param_digest, and the project's
    canonical producer/consumer bug).

    Through the REGISTRY since §42 (RA3), not `param_digest` direct,
    because dropping a tool's declared rationale param is part of the
    same rule and belongs at the same producer. Importing the registry
    here costs nothing measurable: `main.py` is this module's only
    caller and has already imported it, so it is in `sys.modules`
    (1.9s cold at process start, 0.0s here).
    """
    name = call.get("name") or "tool"
    params = call.get("input")
    digest = registry.call_digest(name, params)
    # Standardised to ▸ like the live transcript (tui/app.py both modes).
    # Replay stays redacted via param_digest, same producer as live.
    #
    # And the click targets from the same producer for the same reason
    # (batch 65): a resumed thread that armed fewer URLs than the live
    # turn would be the archive disagreeing with the screen it came from.
    line = f"▸ {name}  {digest}".rstrip() if digest else f"▸ {name}"
    # §47, widened by §49 (SS14) and §55 (TR7). The registry is what says
    # WHICH kind -- naming `spawn_subagent` here would be a second copy of
    # a fact the tool already declares, free to disagree with the TUI's
    # copy. `str()` because it crosses into style metadata.
    #
    # `if opens` SURVIVES AS A GUARD WITH NOTHING LEFT TO GUARD: TR7 gave
    # `opens()` a fallback kind, so it is never empty now and the id below
    # is the only thing that can leave a line unarmed. Kept rather than
    # deleted because the tuple is indexed on the next line, and a reader
    # who has not met TR7 should find the shape intact.
    opens = registry.opens(name)
    call_id = str(call.get("id") or "") if opens else ""
    return (line, registry.call_links(name, params),
            (opens[0], call_id) if call_id else ())


def _as_text(value: Optional[object]) -> str:
    """Message content as a displayable string.

    `content` is whatever was persisted through json.dumps, so it is
    normally a string but need not be; str() rather than a type assertion,
    because a replay that raises on one odd row would take the whole resumed
    conversation with it.
    """
    if value is None:
        return ""
    return value.strip() if isinstance(value, str) else str(value)


def tool_lines(thread_id: UUID) -> list[tuple[str, tuple]]:
    """Every tool-call line a replay of `thread_id` draws, in order, with
    what each one opens: `(line, (kind, call_id))`, the second slot empty
    for a call with no id (ROADMAP_v3 §89, register item 45).

    THE CLI'S ROUTE TO A CALL, and read off `replay_entries` rather than
    walked separately: `/call` numbers these lines, and a second walk that
    drew one line differently, or skipped one, would number a call the
    reader cannot match to the line they are looking at.
    """
    return [(entry[1], entry[3]) for entry in replay_entries(thread_id)
            if entry[0] == "tool"]


def thread_row(thread: dict) -> str:
    """One row of a thread list: timestamp, first message, id (§27).

    The TUI's picker draws it and the CLI's `/threads` prints it, so a
    conversation reads the same in either list (moved from tui/screens.py
    by §89).

    `created_at` and `id` are INDEXED deliberately, not .get: a row
    without either has nothing honest to render -- storage.list_threads()
    always supplies both, and the id is the row's whole payload on
    selection. Only `preview` is optional (.get): §27 added it, so
    hand-built test rows predate it, and a missing preview degrades to an
    id-only row rather than a KeyError in a test-only construction.
    """
    created = thread["created_at"]
    stamp = (f"{created:%Y-%m-%d %H:%M}"
             if hasattr(created, "strftime") else str(created))
    preview = (thread.get("preview") or "").strip()
    return f"{stamp}  {preview}  ({thread['id']})" if preview \
        else f"{stamp}  {thread['id']}"
