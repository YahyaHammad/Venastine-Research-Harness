"""
core/memory.py

Keeps the running message history for one agent conversation, backed by
real persistence. Stores history in a PROVIDER-NEUTRAL shape -- not
Anthropic's content-block format, not OpenAI's tool_calls format -- so
this file has no idea which provider is in use. core/client.py is the
only place that translates this neutral shape into whatever wire format
a specific provider's API actually wants, the same way it already
translates tool schemas per provider.

Neutral shapes stored in self._messages:
  user:      {"role": "user", "content": "text"}
  assistant: {"role": "assistant", "text": "...", "tool_calls": [
                  {"id": "...", "name": "...", "input": {...}}, ...]}
  tool:      {"role": "tool", "tool_call_id": "...", "content": "..."}
             (one entry per individual tool result; plus "images": [
              {"media_type": "...", "data": "<base64>"}, ...] only when a
              tool attached one -- ROADMAP_v3 §81)

PERSISTENCE, AND WHY THERE'S NO NORMALIZATION STEP HERE:
  Each add_* method passes storage.save_message() only the PAYLOAD that
  role actually needs -- plain text for user, {"text", "tool_calls"} for
  assistant, a plain result string for tool -- never the whole neutral
  entry dict, which would redundantly re-wrap "role" (and, for tool rows,
  "tool_call_id") a second time inside the persisted content itself.
  storage.get_session_history() reconstructs the exact neutral shape
  above directly, per msg.role, so what comes back on resume is
  identical to what a fresh add_* call would have produced -- no
  post-hoc reshaping step is needed here, for this role or any future one.

  An earlier version of this file had exactly the bug this design avoids:
  add_assistant_message's persisted shape was nested and lossy on
  resume, a read-side "_normalize_resumed_history()" function was added
  to fix it -- but only for role == "assistant". add_tool_result had the
  identical root cause (same "pass the whole entry dict" pattern) and was
  never touched, because the fix lived one layer above where the actual
  divergence was produced. Fixing what gets WRITTEN, once, here, closes
  this for every role without a matching special case at every point
  it's read back. See tests/test_memory_write_through.py for the
  regression tests (now covering the tool row's `content`, not just its
  `role`/`tool_call_id`, which is exactly the assertion that was missing
  before).
"""

from typing import Optional
from uuid import UUID

from core.client import OUTPUT_CEILING
from storage import (
    THREAD_KIND_CHAT,
    create_thread,
    get_session_history,
    get_thread,
    latest_checkpoint,
    mark_turn_failed,
    message_ids_from,
    pinned_through,
    save_message,
    set_pinned,
    starts_turn,
    turn_start_ids,
    update_thread_extra,
)

# ROADMAP_v2 §21 (M8). How a compaction summary is introduced to the model.
#
# The neutral shape has three roles -- user, assistant, tool -- and no
# "system" among them, because the system prompt travels separately. A
# leading USER message is therefore the only form all three providers
# accept in the message list, and it is where a conversation naturally
# starts anyway.
#
# It is NEVER persisted as a MessageLog row. Doing so would put derived
# content in an append-only archive whose whole value is being original,
# and the next compaction would then summarize the previous summary as if
# it were something the user said -- chaining by accident, on a code path
# that means to re-derive.
SUMMARY_PREFIX = (
    "[Summary of the earlier part of this conversation, compacted to save "
    "context. The full history is preserved and unedited; this is what is "
    "being shown to you now.]\n\n"
)


def _require_harness_record(harness) -> None:
    if not isinstance(harness, dict) or not harness.get("kind"):
        raise ValueError(
            "a harness message needs its record -- a dict with a `kind` -- "
            "or it is indistinguishable from something the person wrote")


def append_harness_row(thread_id: UUID, text: str, harness: dict) -> None:
    """ROADMAP_v3 §49 (SS6). The same row `add_harness_message` writes, for a
    thread no ConversationMemory in this process holds.

    The quit path needs it: a session belongs to the thread that STARTED it,
    which need not be the one on screen, and building a ConversationMemory
    just to append one row would load and derive that thread's whole view to
    throw it away. Like every writer here, it knows no SQL.
    """
    _require_harness_record(harness)
    save_message(thread_id, role="user", content=text, harness=harness)


#: ROADMAP_v3 §128 (CX1). The extra_data key that marks
#: `last_input_tokens` as an estimate no call has measured yet.
INPUT_ESTIMATED = "last_input_estimated"

#: ROADMAP_v3 §128 (CX2 as amended). The extra_data key holding the last
#: MEASURED call beside the size of what it was sent: `tokens`, the provider's
#: count; `chars`, the whole request; `fixed`, the part of `chars` no fold
#: removes, the system prompt and the tool schemas.
INPUT_MEASURED_CALL = "last_input_measured_call"


class ConversationMemory:
    def __init__(self, thread_id: Optional[UUID] = None,
                 kind: str = THREAD_KIND_CHAT, *,
                 parent_thread_id: Optional[UUID] = None,
                 parent_call_id: Optional[str] = None,
                 agent_name: Optional[str] = None) -> None:
        """`kind` (§27 T1) says what a NEW thread is, and is forwarded to
        storage.create_thread and nowhere else.

        This class does not learn what a kind means, store it, or read it
        back. It owns active in-run state and must stay unaware of what
        data exists -- that boundary is storage.py's. Ignored when
        `thread_id` is given, because resuming does not reclassify: a
        thread's kind was decided when it was created.

        The three lineage arguments (§47) are forwarded the same way and
        are ignored on a resume for the same reason: who spawned a thread
        was settled when it was created, and reopening it settles nothing.
        Keyword-only, so a caller that does not know it is creating a
        child cannot say it is by filling a positional slot.
        """
        # Session-scoped billing (#4): zero on EVERY construction, fresh or
        # resumed -- see record_billed for why this one is deliberately not
        # extra_data like its neighbour.
        self.billed_tokens = 0
        # ROADMAP_v3 §81 (IM3). Images a tool attached for a call whose
        # result has not been written yet, keyed by the call's id.
        # add_tool_result takes them into the row it writes; nothing else
        # reads this, and it is never persisted on its own.
        self._pending_images: dict[str, list] = {}
        if thread_id is None:
            self.thread_id = create_thread(
                kind=kind, parent_thread_id=parent_thread_id,
                parent_call_id=parent_call_id, agent_name=agent_name)
            self._messages: list[dict] = []
            self._extra: dict = {}
            self._kind = kind
        else:
            thread = get_thread(thread_id)
            if thread is None:
                raise ValueError(f"No conversation thread found with id {thread_id}")
            self.thread_id = thread_id
            self._extra = dict(thread.get("extra_data") or {})
            self._messages = self._derived_view()
            # The kind fallback (missing column on a database whose ALTER
            # has not run) lives inside get_thread's copy now; resuming is
            # not reclassifying, so the stored kind is simply reported.
            self._kind = thread.get("kind") or THREAD_KIND_CHAT

    @property
    def kind(self) -> str:
        """What this thread IS (§27 T1): "chat", "research_pass" or
        "subagent".

        A deliberate boundary bend, recorded rather than slipped in
        (#43, batch 16). §27 says this class "learns nothing from kind" --
        it forwards the kwarg at creation and ignores it on resume --
        because kind SEMANTICS are storage's to store and the loop's to
        decide. That still holds: nothing here branches on the value.
        What changed is that the loop can now ASK, because batch 16 gave
        it a decision to make from the answer -- which compaction mode a
        re-entered thread runs under derives from what the thread IS
        (research_pass and subagent threads get M6's backstop wherever
        they are resumed), and the memory is the object holding the
        thread. Reporting a stored fact is not interpreting it.
        """
        return self._kind

    # -- the derived view (§21) --------------------------------------------

    def _derived_view(self) -> list[dict]:
        """What the agent sees this turn: a view computed over the archive,
        not a second copy of it.

        Three parts, in order:
          1. the latest checkpoint's summary, as a leading user message
          2. pinned rows from inside the span that summary covers (M9),
             verbatim -- the summary skipped them, and one watermark
             cannot say "everything through K except these"
          3. every archive row after the watermark, verbatim

        A thread that has never been compacted has no checkpoint, so this
        returns exactly what get_session_history() always returned. That
        equivalence is what keeps every pre-§21 caller untouched until the
        trigger first fires on a thread, and it is asserted directly.
        """
        checkpoint = latest_checkpoint(self.thread_id)
        if checkpoint is None:
            return get_session_history(self.thread_id)

        watermark = checkpoint["covers_up_to_message_id"]
        summary = {
            "role": "user",
            "content": f"{SUMMARY_PREFIX}{checkpoint['summary_text']}",
        }
        return (
            [summary]
            + pinned_through(self.thread_id, watermark)
            + get_session_history(self.thread_id, after_message_id=watermark)
        )

    def apply_checkpoint(self) -> None:
        """Rebuild the in-memory view after a compaction was recorded.

        Deliberately re-reads rather than splicing the summary into the
        list it already holds. The assembly rules (a leading summary,
        pinned re-inclusion, the tail) then live in exactly one place, so
        a mid-run compaction and a resumed thread cannot produce different
        views of the same checkpoint -- which is the divergence a second
        assembly path would eventually introduce.
        """
        self._messages = self._derived_view()

    # -- measured context size (§21) ----------------------------------------

    @property
    def last_input_tokens(self) -> int:
        """The provider's own count of everything it was last sent on this
        thread, or 0 if it has never been measured.

        This is what §21's compaction trigger reads. It is exact and it
        comes from the provider rather than from a local tokenizer that
        would have to be right per model -- but it is retrospective, which
        is why the trigger is evaluated after a response and acts before
        the next call.

        PERSISTED, via the same extra_data write-through goal mode uses.
        §21 says a resumed thread needs a rough character estimate before
        its first call because nothing has been measured yet; carrying the
        last real measurement across the process boundary means the
        estimate is only ever needed for a thread written before this
        section existed.
        """
        return int(self._extra.get("last_input_tokens") or 0)

    def record_input_tokens(self, tokens: int,
                            sent: Optional[dict] = None) -> None:
        """Store the measurement from the call that just returned. Ignores
        a zero, which is what D21's raise exists to prevent reaching here
        and what a provider reporting no usage would otherwise write over
        a real earlier number. A measurement replaces an estimate, so the
        figure stops saying it is one (ROADMAP_v3 §128, CX1).

        `sent` is `compaction.request_size` of that call. Kept with the
        count it belongs to, so the next fold knows how many characters
        this provider's tokens came to on this thread (CX2)."""
        if tokens:
            self.set_extra("last_input_tokens", int(tokens))
            self._set_measured_call(
                {"tokens": int(tokens), **sent} if sent else None)
            if self._extra.get(INPUT_ESTIMATED):
                self.set_extra(INPUT_ESTIMATED, None)

    def _set_measured_call(self, call: Optional[dict]) -> None:
        if call is not None or INPUT_MEASURED_CALL in self._extra:
            self.set_extra(INPUT_MEASURED_CALL, call)

    @property
    def last_measured_call(self) -> Optional[dict]:
        """`{"tokens", "chars", "fixed"}` of the last call a provider counted
        (INPUT_MEASURED_CALL), or None: nothing counted yet, or counted by a
        version that did not keep it. It outlives a fold, whose own figure is
        an estimate and must not become the next one's yardstick."""
        return self._extra.get(INPUT_MEASURED_CALL)

    def record_input_estimate(self, tokens: int, *,
                              keep_measured_call: bool = False) -> None:
        """Store an ESTIMATE of what the next call will be sent, marked as
        one until a call measures it (ROADMAP_v3 §128, CX1-CX3).

        Two moments have no measurement to give and a figure that would be
        wrong without this: a fold, after which the last call's count is the
        size of a conversation that no longer exists, and a call whose
        provider reported no usage, after which the count is whatever an
        earlier provider measured -- possibly days and a thread's worth ago.
        Both the sidebar's `ctx` and §21's trigger read this, so both see
        the estimate rather than the stale count.

        `keep_measured_call` is the fold's: the same provider is still the
        last one that counted. After a call that reported nothing it is not,
        so the kept call goes with the count it belonged to.
        """
        self.set_extra("last_input_tokens", max(0, int(tokens)))
        self.set_extra(INPUT_ESTIMATED, True)
        if not keep_measured_call:
            self._set_measured_call(None)

    @property
    def input_tokens_estimated(self) -> bool:
        """Whether `last_input_tokens` is an estimate no call has measured
        yet (§128, CX1). Persisted beside it, for its reason."""
        return bool(self._extra.get(INPUT_ESTIMATED))

    # -- session billing (#4) -------------------------------------------------

    def record_billed(self, tokens: int) -> None:
        """Accumulate this thread's billed input+output for the SESSION.

        Deliberately NOT persisted, unlike last_input_tokens beside it:
        the scope the TUI's usage line shows is THREAD-SINCE-RESUME. A
        lifetime total would need a schema column to mean anything (a
        resumed thread would silently restart at zero anyway, reading as
        a reset), and #4's figure exists for relative reasoning about
        this session, not as a ledger.
        """
        self.billed_tokens += int(tokens or 0)

    def completed_turns(self) -> int:
        """How many turns of this thread are already finished (§21 M5/M11).

        COUNTED FROM THE ARCHIVE, never from `self._messages`. M8 makes a
        checkpoint summary a `role: "user"` message, so a compacted view
        holds one user message that is not a turn -- and this number is
        compared against archive-space turn indices in
        compaction.compactable_span(). Counting the view was §21a's shipped
        defect: the floor came out several turns too low, the computed
        watermark went BACKWARDS, and the second automatic compaction of a
        thread un-compacted it. See tests/test_storage_e2e.py.

        Lives here rather than in core/loop.py because this is the file
        that owns the thread's persistence -- the loop imports no storage
        at all, and should not start.

        Called before the first model call of a turn, and every wrapper
        adds the user message first, so the turn about to run is the last
        entry and is excluded. That off-by-one IS the structural floor:
        everything from this index on is the current turn and can never be
        folded.

        Archive-space also makes the value STABLE for a whole turn. The
        archive never changes under compaction, so a count taken at the top
        of a turn stays correct after a mid-turn compaction rebuilds the
        view; the view-based version silently went stale at exactly that
        point.
        """
        return len(turn_start_ids(self.thread_id)) - 1

    # -- pinning (§21) ------------------------------------------------------

    def pin_last(self, turns: int = 1) -> int:
        """Mark the last `turns` turns compaction-exempt. Returns how many
        rows were newly pinned.

        ORDINAL, not an id. §21 keeps MessageLog.id out of the neutral
        shape -- the model never sees one and so cannot name one -- and
        adding it would put a persistence concept into the provider-neutral
        contract the whole memory design rests on, with three translation
        branches then needing to strip it before the wire. "Pin the last N
        turns" needs no id and is how the tool would actually be used.

        A turn starts at a user message and runs to just before the next
        one, so pinning a turn keeps the question together with its answer
        and any tool results between them. Asking for more turns than the
        thread has pins the whole thread rather than erroring: the intent
        ("keep this conversation") is unambiguous and there is nothing to
        clarify.
        """
        return self._set_last_pinned(turns, pinned=True)

    def unpin_last(self, turns: int = 1) -> int:
        """Release the protection on the last `turns` turns (#89). The
        mirror of pin_last, and what D26's "reversible" premise needed to
        become true: set_pinned's pinned=False branch was written since
        §21 and unreachable until this existed.

        Same ordinal interface, same clamp (asking for more turns than
        the thread has releases everything -- the intent is unambiguous),
        same return contract (rows actually flipped, so "nothing was
        pinned" reads as zero)."""
        return self._set_last_pinned(turns, pinned=False)

    def _set_last_pinned(self, turns: int, *, pinned: bool) -> int:
        if turns < 1:
            return 0
        starts = turn_start_ids(self.thread_id)
        if not starts:
            return 0
        first = starts[max(0, len(starts) - turns)]
        return set_pinned(message_ids_from(self.thread_id, first),
                          pinned=pinned)

    @property
    def extra(self) -> dict:
        """Snapshot of the thread's extra_data (goal mode §18). A copy --
        mutate via set_extra(), which persists write-through like the
        message methods."""
        return dict(self._extra)

    def set_extra(self, key: str, value) -> None:
        """Write one extra_data key (value=None deletes), persisting
        immediately so a goal set from the TUI is visible to the next
        run in any shell."""
        update_thread_extra(self.thread_id, key, value)
        if value is None:
            self._extra.pop(key, None)
        else:
            self._extra[key] = value

    def mark_turn_failed(self, error: str) -> None:
        """Batch 91. Record that the run this thread's newest user message
        started FAILED, and why -- write-through, like every add_* method.

        On the user row because that is what names the turn; see
        storage.MessageLog.error for why it is a column and not a row. The
        in-memory entry carries it too, for §44's reason on `thinking`: a
        live turn and a resumed one must hand every reader the same shape,
        and a resumed thread gets the key from storage._to_neutral. Nothing
        that builds a request reads it -- _messages_for_provider takes a user
        row's `content` alone.
        """
        mark_turn_failed(self.thread_id, error)
        for entry in reversed(self._messages):
            # The row storage chose (ROADMAP_v3 §95, RO3): a harness row
            # the loop wrote inside the run did not start it.
            if starts_turn(entry):
                entry["error"] = error
                break

    def add_user_message(self, text: str) -> None:
        entry = {"role": "user", "content": text}
        self._messages.append(entry)
        save_message(self.thread_id, role="user", content=text)

    def add_harness_message(self, text: str, harness: dict) -> None:
        """ROADMAP_v3 §49 (SS5). A message the HARNESS wrote to start a turn --
        a background session's result, or the record that one was killed --
        write-through like every add_* method.

        A user-role entry, because that is the only shape the model can be
        handed between turns (storage.MessageLog.harness says why), marked so
        replay and the compactor can tell it from the person. Nothing that
        builds a request reads the mark, and it never carries a tool_call_id.

        The record is REQUIRED. A harness message without one would be a
        user message the harness wrote and nobody could tell apart -- the
        exact confusion M8 names for the compaction summary.
        """
        _require_harness_record(harness)
        entry = {"role": "user", "content": text, "harness": harness}
        self._messages.append(entry)
        save_message(self.thread_id, role="user", content=text,
                     harness=harness)

    def add_assistant_message(self, response) -> None:
        """
        Takes the NORMALIZED ModelResponse from
        core.client.call_model_stream() directly -- not a raw SDK object.
        This is what eliminated the previous Anthropic-only
        `response.raw.content` reach-through in loop.py; all three
        provider branches produce the same ModelResponse shape (.text,
        .tool_calls), so this method never needs to know which provider
        generated it.

        This used to name `call_model()`, which had no production caller
        (#38) -- so the one sentence telling a reader where this argument
        comes from named a function that never produced one. `raw` went
        with it: it was set only there, so it was None on every live path
        while its comment said it held the SDK response.
        """
        tool_calls = [
            {"id": tc.id, "name": tc.name, "input": tc.input}
            for tc in response.tool_calls
        ]
        entry = {"role": "assistant", "text": response.text, "tool_calls": tool_calls}
        # §44: the turn's reasoning, in the provider's own blocks. Read
        # off the response rather than accumulated from the display
        # deltas, because an Anthropic block carries a signature the
        # prose does not -- see ModelResponse.thinking. Attached to the
        # in-memory entry as well as persisted, so a live turn and a
        # resumed one hand _messages_for_provider the same shape; that is
        # the whole point, and it is why this is one field and not two
        # code paths.
        thinking = getattr(response, "thinking", None)
        if thinking:
            entry["thinking"] = thinking
        # ROADMAP_v3 §104 (OC6). A reply the output ceiling ended says so in
        # its row, so a resume can tell an unfinished answer from a
        # malformed one. Present ONLY on such a reply, so every other row
        # is written, and reconstructs, exactly as before; on the entry too,
        # so a live turn and a resumed one carry the same shape. Nothing
        # sends it to a provider: translation reads text, calls and
        # reasoning by name.
        cut = getattr(response, "finish_reason", None) == OUTPUT_CEILING
        if cut:
            entry["finish_reason"] = OUTPUT_CEILING
        self._messages.append(entry)
        # Persist only the assistant-specific payload, not the whole
        # entry -- "role" is already carried by save_message's own
        # `role=` argument, and duplicating it inside `content` is
        # exactly the redundancy that caused the resume-shape bug. The
        # reasoning has its own column for the same reason: it is not
        # part of what the model said.
        content = {"text": response.text, "tool_calls": tool_calls}
        if cut:
            content["finish_reason"] = OUTPUT_CEILING
        save_message(
            self.thread_id,
            role="assistant",
            content=content,
            thinking=thinking,
        )

    def attach_image(self, tool_call_id: str, media_type: str,
                     data: str) -> None:
        """ROADMAP_v3 §81 (IM3). Hold an image for the result of
        `tool_call_id`, to be written WITH that result's row.

        The bytes reach the thread this way rather than inside the tool's
        result dict, and that is the design: a result passes the output
        redactor, the tool_result event and every shell's transcript, all of
        which read text. A base64 payload run through the secret patterns can
        be altered -- and an altered image is one the provider rejects -- so
        the exemption from redaction is structural: the bytes never enter
        that path. Only first-party code holding this object can attach; an
        MCP server's result is a dict and cannot.

        `data` is base64. Nothing is written here: a call that never gets a
        result row never gets its image either.
        """
        self._pending_images.setdefault(tool_call_id, []).append(
            {"media_type": media_type, "data": data})

    def add_tool_result(self, tool_call_id: str, result: dict) -> None:
        result_text = str(result)
        entry = {"role": "tool", "tool_call_id": tool_call_id, "content": result_text}
        # §81 (IM2). Taken whatever the result says: the tool attaches only
        # on its success path, immediately before returning, so an image
        # pending here belongs to this result.
        images = self._pending_images.pop(tool_call_id, None)
        if images:
            entry["images"] = images
        self._messages.append(entry)
        # Persist only the result string. tool_call_id already has its
        # own column (passed below) -- it doesn't need to also be
        # duplicated inside content. The images have their own column too.
        save_message(self.thread_id, role="tool", content=result_text,
                     tool_call_id=tool_call_id, images=images)

    @property
    def messages(self) -> list[dict]:
        return self._messages
