import json
import logging
from datetime import UTC, datetime
from typing import Any, Optional
from uuid import UUID, uuid4

from sqlalchemy import (
    func as sa_func,  # real sqlalchemy; sqlmodel is faked in tests, this is not
)
from sqlmodel import JSON, Field, Session, SQLModel, select

from database import engine  # your SQLAlchemy engine, assumed to exist here

logger = logging.getLogger(__name__)


class ConversationThread(SQLModel, table=True):
    id: UUID = Field(default_factory=uuid4, primary_key=True)
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    extra_data: dict[str, Any] = Field(default_factory=dict, sa_type=JSON)
    # ROADMAP_v2 §27 (T1). What this thread IS: "chat" (a conversation a
    # human had), "research_pass" (one pass of the ten-pass pipeline) or
    # "subagent" (a spawned agent, the §20 reviewer, or the compactor).
    #
    # A COLUMN, not an extra_data key. That field exists and would need no
    # migration, but it is an opaque JSON blob -- filtering on it means
    # loading every row and testing in Python, and list_threads() is the
    # one query that must stay cheap on a database gaining ~10 rows per
    # research run.
    #
    # NOT indexed, deliberately. ensure_columns() ALTERs in a column and
    # does not build indexes, and create_all() will not add one to a table
    # that already exists -- so index=True here would produce an index on
    # fresh databases and none on migrated ones. A divergence that shows
    # up only as a performance difference is worse than no index at all;
    # the WHERE clause is what T1 was buying, not the index.
    kind: str = Field(default="chat")
    # (#32) When this thread was last written to -- ANY archived row,
    # user, assistant or tool alike. The picker orders by this rather
    # than by creation, because "most recent first" should surface the
    # conversation you were just in, not the one you merely opened last.
    #
    # Nullable deliberately, twice over. Semantically: NULL means "never
    # received a message", and the reader falls back to created_at --
    # which is also what every row predating this column reads as, since
    # the additive migration never backfills (M7). Mechanically: the
    # honest default is per-row Python (a timestamp), which has no SQL
    # literal, so the migrator could not have added it NOT NULL anyway
    # (#26's WARNING path). save_message is the single writer of
    # MessageLog rows in production and stamps this in the same session
    # it writes the message, so the two cannot drift.
    last_activity_at: Optional[datetime] = Field(default=None)
    # ROADMAP_v2 §47. WHO spawned this thread, and at which call.
    #
    # Before these, the only trace of the edge was the child's uuid
    # stringified inside the parent's tool-result row -- a repr inside a
    # JSON blob, not a field, not queryable, and skipped by replay's T4
    # anyway. A sidebar row and a `▸ spawn_subagent` line could describe
    # a run nobody could then open.
    #
    # COLUMNS, not `extra_data`, for `kind`'s reason exactly (T1): the
    # question asked of them is "which threads are children of this
    # one", and answering that from an opaque JSON blob means loading
    # every row and testing in Python. Not indexed, also for T1's
    # reason -- ensure_columns() ALTERs a column in and builds no index,
    # and create_all() adds none to a table that already exists, so
    # index=True would mean an index on fresh databases and none on
    # migrated ones.
    #
    # Nullable and additive, so database.ensure_columns() adds them to an
    # existing app.db exactly as it added `pinned`, `kind`, `thinking`
    # and `last_activity_at`. NULL is the honest value for every thread
    # that predates them and for every one nothing spawned.
    parent_thread_id: Optional[UUID] = Field(default=None)
    # The parent's `tool_call_id` for the call that made this thread --
    # the SAME id MessageLog stores on the parent's side, which is what
    # lets one specific `▸ spawn_subagent` line find one specific child
    # when a turn spawned three. None for a run no tool call made: the
    # compactor, the reviewer, /init's initializer.
    parent_call_id: Optional[str] = Field(default=None)
    # Which agent ran, for a reader who has only the row. `kind` says
    # what a thread IS; this says who it was. A viewer opening a stored
    # thread cannot ask the span, because the span is long gone.
    agent_name: Optional[str] = Field(default=None)


class MessageLog(SQLModel, table=True):
    id: UUID = Field(default_factory=uuid4, primary_key=True)
    thread_id: UUID = Field(foreign_key="conversationthread.id", index=True)
    role: str = Field(description="system, user, assistant, or tool")
    content: str  # always JSON-encoded, regardless of the original type
    name: Optional[str] = None
    tool_call_id: Optional[str] = None
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    # ROADMAP_v2 §21. Compaction-exempt within this thread (D26's pin
    # tool). This is the first field this project has ever added to a
    # table that already exists on disk, which is why database.py grew
    # ensure_columns() -- create_all() would have left every existing
    # app.db without it and failed at the next SELECT (M7).
    pinned: bool = Field(default=False)
    # §44. The turn's reasoning, JSON-encoded, or None -- assistant rows
    # only, and only where the provider returned any.
    #
    # A SEPARATE COLUMN rather than a key inside `content`, because these
    # are different KINDS of thing with different rules. `content` is what
    # the model said; this is the provider's own signed blocks, which go
    # back on the wire unchanged or not at all, and which every reader
    # that measures the conversation (the compactor's input, /summary's
    # distillation) has to be able to leave out without parsing around
    # them. Nullable and additive, so database.ensure_columns() adds it to
    # an existing database exactly as it added `pinned` -- see the note on
    # that field's migration in _ordered_rows.
    thinking: Optional[str] = None
    # Batch 91. Why the run this row STARTED failed, or None -- user rows
    # only, written by mark_turn_failed when an exception escapes the loop.
    #
    # A column on the user row rather than a row of its own, and that is
    # the whole design. A failed run leaves no assistant turn behind (D20
    # persists one only when a call returns), so without this a thread
    # whose first call failed read as a request nobody answered. An `error`
    # ROLE would have been a harness notice stored as conversation -- the
    # compactor's `_as_text` and /summary render every role, so it would
    # have been summarized into what the model later reads, which is M8's
    # mistake. A column is read by nothing that measures the conversation:
    # provider translation and the compactor take `content` alone. On the
    # user row because that is what says WHICH turn failed, which a
    # thread-level field could not for a chat. Nullable and additive, so
    # database.ensure_columns() adds it like `thinking`.
    error: Optional[str] = None
    # ROADMAP_v3 §49 (SS5). What wrote this row when the HARNESS did, as a
    # JSON object -- {"kind": "session_wake" | "session_killed_at_quit" |
    # "session_held", "sessions": [{"id", "call_id", "shape"}, ...]} -- or
    # None for everything a person or the model wrote.
    #
    # A column on a USER row, for batch 91's reason one field over. A
    # finished background session has to reach the model as a message that
    # starts a turn, and a tool result cannot carry it: every tool_use is
    # answered in the step that made it (D20, NA11), long before the session
    # ends. A user-role row is the one shape every provider accepts there,
    # and a compacted thread already sends one the person never wrote (M8's
    # summary). A `harness` ROLE would need translating and summarizing as
    # something new; a column is read by nothing that builds a request, so
    # the row goes out as the plain user message it is, while replay and
    # the compactor can still tell it was not the person.
    #
    # NEVER beside a tool_call_id. `pinned_through` treats any kept row's
    # tool_call_id as an answered call, so a wake row carrying its session's
    # start call id would hide the real tool_result -- the HTTP 400 M4
    # exists to prevent. The call id lives inside this JSON instead.
    harness: Optional[str] = None
    # ROADMAP_v3 §81 (IM2). The images a tool result carried, as a JSON list
    # of {"media_type", "data"} with `data` base64 -- tool rows only, and only
    # where `view_image` attached one. NULL everywhere else.
    #
    # A COLUMN rather than blocks inside `content`, for `thinking`'s reason:
    # `content` is read as a string by every consumer of the conversation --
    # replay, the transcript, /copy, the compactor, the summarizer -- and
    # only two readers have any use for the bytes, provider translation and
    # the compactor's size proxy. In the database rather than in a blob store
    # or as a path to the workspace file: a path would make a resumed thread
    # send whatever the file holds NOW, and a second store would be a second
    # place docs/PRIVACY.md's "wipe everything" has to name. Nullable and
    # additive, so database.ensure_columns() adds it like `thinking`.
    images: Optional[str] = None


class CompactionCheckpoint(SQLModel, table=True):
    """One compaction of one thread (ROADMAP_v2 §21).

    THE ARCHIVE IS NEVER EDITED. Compaction only ever ADDS a row here;
    MessageLog is append-only and stays complete forever, which is what
    §21 AC1 is about and what makes an aggressive compaction trigger safe --
    nothing is ever destroyed, only hidden from the next call. See
    archive_history() for the read that proves it.

    `summary_text` represents every message in this thread through
    `covers_up_to_message_id` EXCEPT the pinned ones (§21 AC2), which is why
    the derived view has to re-include them separately (M9) -- a single
    watermark cannot express "everything up to K except rows 5 and 6".

    `strategy` records which way this summary was produced: "rederive"
    (summarized the original messages, so exactly one summarization step
    sits between an original message and what the model sees) or "chain"
    (summarized the previous summary plus what followed it, bounded cost,
    compounding loss). M2 makes rederive the default and chain the
    configurable/fallback case; storing it per row means a thread's
    history of the two is auditable rather than inferred from settings
    that may since have changed.
    """

    id: UUID = Field(default_factory=uuid4, primary_key=True)
    thread_id: UUID = Field(foreign_key="conversationthread.id", index=True)
    summary_text: str
    covers_up_to_message_id: UUID
    strategy: str = Field(default="rederive")
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    # ROADMAP_v4 §172 (FD2). The folds `summary_text` lists, as JSON: one
    # entry per digest with its label numbers and the archive range it
    # stands for, which is what `unfold` reads back. None on every
    # checkpoint written without `compaction_fold_digests`, and on every
    # one written before it existed. Nullable and additive, so
    # database.ensure_columns() adds it to an existing database.
    digests: Optional[str] = None


class ThreadSummary(SQLModel, table=True):
    """A DESCRIPTION of one whole thread (ROADMAP_v2 §21c, M18).

    NOT A COMPACTION, and the distinction is the entire reason this is a
    separate table rather than a row in CompactionCheckpoint with a
    different `strategy`. The two carry almost the same columns and mean
    opposite things:

      * a CompactionCheckpoint CHANGES WHAT THE MODEL SEES. `latest_checkpoint`
        resolves by timestamp and feeds ConversationMemory._derived_view(), so
        writing one is an edit to the live conversation.
      * a ThreadSummary changes nothing. It is read by `/summary` to show a
        person, and by `/ref` to inject into a DIFFERENT thread. The thread it
        describes is untouched.

    So a summary row in the checkpoint table would silently compact the
    thread it was only meant to describe -- and it would win, because it
    would be the newest row. That is the failure this table exists to make
    impossible rather than to warn about.

    `covers_up_to_message_id` is the last archive row the summary accounts
    for, which is what makes staleness answerable: storage.advances() already
    knows whether a thread has moved past a given position, so a `/ref` of an
    unchanged thread costs no model call and a `/ref` of a grown one is
    re-summarized. Same column name as the checkpoint's on purpose -- it means
    the same thing there, and `advances()` serves both.
    """

    id: UUID = Field(default_factory=uuid4, primary_key=True)
    thread_id: UUID = Field(foreign_key="conversationthread.id", index=True)
    summary_text: str
    covers_up_to_message_id: UUID
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))


class UserMemory(SQLModel, table=True):
    """One durable fact, carried BETWEEN threads (ROADMAP_v2 §21b).

    Unlike everything else in this file, a row here is not part of any one
    conversation: `source_thread_id` records where it was learned, but the
    row outlives that thread and is injected into later ones. That is the
    whole point, and it is also why D26 gates `remember` and leaves `pin`
    ungated -- a wrong pin costs some context budget inside a conversation
    the user is watching, while a wrong memory silently shapes
    conversations that have not started yet.

    SCOPE IS TWO COLUMNS, not one (M12). §21's schema block carries only
    `scope`, but D25 says a project-scoped memory is "keyed to the same
    resolved project path the workspace-trust store uses" -- and with no
    path recorded, `"project"` cannot tell two projects apart, which makes
    §21 AC6 untestable rather than merely unenforced. `project_path` is the
    realpath for `scope="project"` and None for `scope="global"`, taken
    from config_loader.get_project_path() so "which project" means one
    thing across trust, config and memory.

    `category` is free text the model may set for its own grouping. It is
    deliberately not an enum: the harness has no basis to decide what
    kinds of fact are worth distinguishing, and a wrong enum would push
    every real memory into "other".
    """

    id: UUID = Field(default_factory=uuid4, primary_key=True)
    content: str
    category: Optional[str] = None
    # D25: "project" (default) or "global". Narrow by default because the
    # two error directions are not symmetric -- a memory that should have
    # been project-scoped but landed globally contaminates every later
    # conversation with a stale fact about a codebase you may not be
    # working in, and presents as the model simply being confident.
    scope: str = Field(default="project", index=True)
    project_path: Optional[str] = Field(default=None, index=True)
    source_thread_id: UUID = Field(foreign_key="conversationthread.id")
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    # ROADMAP_v4 §165 (FM3). When the fact stops applying, in the model's
    # words ("once PR #12 merges"), or None for a fact meant to last, which
    # a preference is. Kept apart from `content` so the list and /memories
    # can show it as a note on the fact rather than part of it. A condition,
    # not a date: the harness enforces nothing, the model and the user read
    # it. Nullable, so ensure_columns() adds it to an existing database and
    # every older row reads as a lasting fact.
    forget_when: Optional[str] = None


#: ROADMAP_v2 §27 (T1). The three things a thread can be. Not an Enum:
#: the column is a plain string so an unmigrated row reads back as data
#: rather than raising, and config.py's "plain values only" rule means a
#: vocabulary shared by storage and its callers belongs beside the table
#: that stores it.
THREAD_KIND_CHAT = "chat"
THREAD_KIND_RESEARCH_PASS = "research_pass"
THREAD_KIND_SUBAGENT = "subagent"


def create_thread(kind: str = THREAD_KIND_CHAT, *,
                  parent_thread_id: Optional[UUID] = None,
                  parent_call_id: Optional[str] = None,
                  agent_name: Optional[str] = None) -> UUID:
    """Starts a brand-new conversation thread and returns its id.

    `kind` defaults to "chat" (§27 AC1), so every existing caller keeps
    creating conversations and only the paths that know they are creating
    something else pass anything here.

    The three lineage arguments (§47) are keyword-only and all default to
    None, for the same reason: a caller that does not know it is creating
    a child is not one, and should not be able to say so by accident in a
    positional slot.
    """
    with Session(engine) as session:
        thread = ConversationThread(
            kind=kind, parent_thread_id=parent_thread_id,
            parent_call_id=parent_call_id, agent_name=agent_name)
        session.add(thread)
        session.commit()
        session.refresh(thread)
        return thread.id


def get_thread(thread_id: UUID) -> Optional[dict]:
    """The thread row as a plain column dict, or None if unknown (#31).

    Used to confirm a thread_id is real before resuming it, and by
    ConversationMemory to read extra_data and kind on resume. A PLAIN
    DICT, like every other public read here: returning a detached ORM
    instance worked only because nothing had expired it -- what a
    detached instance hands back depends on what happened to be loaded,
    which is exactly the question _ordered_rows' docstring says copying
    columns removes.

    THE `getattr` FALLBACKS COVER A NULL, NOT A MISSING COLUMN, and this
    paragraph said the second thing until batch 75. It read: "a row read
    from a database whose ALTER has not run yet has no attribute at all".
    It cannot -- `session.get` SELECTs every mapped column, so a database
    missing one raises OperationalError before any attribute is read, and
    the class always has the attribute anyway. What these actually absorb
    is a NULL on a row written before the column existed (and a hand-built
    stand-in in a test), which is why each pairs the lookup with a default
    the caller can use. The migration case belongs to
    `database.ensure_columns()`, which runs at startup.

    `kind` IS THE EXCEPTION, and the sentence above was wrong about it
    until #257. ensure_columns has added `kind` with DEFAULT 'chat' since
    §27 shipped it, and SQLite reads every row older than that ALTER as
    the default -- so a migrated row arrives as 'chat' before any reader
    runs (the lineage columns and `last_activity_at` have no SQL default
    and really are NULL there). A NULL `kind` takes SQL written by hand,
    on a database first migrated between §27 and #26 (2026-08-06 to
    08-22), where the column was added nullable. That is all the
    `or THREAD_KIND_CHAT` here, in child_threads and in list_threads
    absorbs; tests/test_storage_e2e.py builds that database and pins both
    the default and the fallback. list_threads filters in SQL, so its
    default picker never meets such a row at all.
    """
    with Session(engine) as session:
        thread = session.get(ConversationThread, thread_id)
        if thread is None:
            return None
        return {
            "id": thread.id,
            "created_at": thread.created_at,
            "extra_data": dict(thread.extra_data or {}),
            "kind": getattr(thread, "kind", None) or THREAD_KIND_CHAT,
            "last_activity_at": getattr(thread, "last_activity_at", None),
            # getattr for the kind fallback's reason, one column over --
            # see the docstring for what that reason actually is. NULL on
            # a row written before §47 means "no known parent", and a
            # viewer showing that is better than one that raises.
            "parent_thread_id": getattr(thread, "parent_thread_id", None),
            "parent_call_id": getattr(thread, "parent_call_id", None),
            "agent_name": getattr(thread, "agent_name", None),
        }


def child_threads(parent_thread_id: UUID) -> list[dict]:
    """The threads spawned by this one, oldest first (§47).

    Each entry: ``{"id", "created_at", "kind", "parent_call_id",
    "agent_name"}``. Empty for a thread that spawned nothing, which is
    most of them.

    ONE QUERY, not one per spawn line. A resumed conversation resolves
    every `▸ spawn_subagent` line it draws, and asking per line would be
    a query per row of a screen.

    Oldest first because that is the order the calls happened in, so a
    reader comparing this against the transcript walks both the same
    way. `parent_call_id` is what pairs an entry to a specific line;
    ordering is for the human, not for the lookup.

    ORDERED BY `(created_at, id)`, which is `_ordered_rows`' rule and was
    missing here (batch 75). That rule reads: timestamps have microsecond
    resolution so ties are unlikely, but "unlikely" is not an ordering
    guarantee. This is the query where it stopped being merely unlikely --
    §47's NA9 makes three `create_thread` calls land from three threads at
    once, which is the one place in this file that can actually tie.

    NO `kind` FILTER, deliberately. Every child of a chat thread is
    machinery of some sort, and which kinds exist is §27's question
    rather than this one's -- a filter here would have to be widened
    again the moment a sixth source appears, which is how §27's own
    picker missed the compactor.
    """
    with Session(engine) as session:
        statement = (
            select(ConversationThread)
            .where(ConversationThread.parent_thread_id == parent_thread_id)
            .order_by(ConversationThread.created_at.asc(),
                      ConversationThread.id.asc())
        )
        return [
            {
                "id": t.id,
                "created_at": t.created_at,
                # A hand-written NULL only (#257); see get_thread.
                "kind": getattr(t, "kind", None) or THREAD_KIND_CHAT,
                "parent_call_id": getattr(t, "parent_call_id", None),
                "agent_name": getattr(t, "agent_name", None),
            }
            for t in session.exec(statement).all()
        ]


def get_thread_extra(thread_id: UUID) -> dict[str, Any]:
    """Copy of the thread's extra_data JSON column (goal mode §18, todo
    list §23). Raises ValueError for an unknown thread, same contract as
    the other accessors."""
    with Session(engine) as session:
        thread = session.get(ConversationThread, thread_id)
        if thread is None:
            raise ValueError(f"No conversation thread found with id {thread_id}")
        return dict(thread.extra_data or {})


def update_thread_extra(thread_id: UUID, key: str, value: Any) -> None:
    """Set one key of the thread's extra_data; value=None deletes it.
    Reassigns a fresh dict rather than mutating in place so SQLModel sees
    the JSON column change."""
    with Session(engine) as session:
        thread = session.get(ConversationThread, thread_id)
        if thread is None:
            raise ValueError(f"No conversation thread found with id {thread_id}")
        extra = dict(thread.extra_data or {})
        if value is None:
            extra.pop(key, None)
        else:
            extra[key] = value
        thread.extra_data = extra
        session.add(thread)
        session.commit()


def save_message(
    thread_id: UUID,
    role: str,
    content: Any,
    name: Optional[str] = None,
    tool_call_id: Optional[str] = None,
    thinking: Optional[dict] = None,
    harness: Optional[dict] = None,
    images: Optional[list] = None,
) -> None:
    """Append one archived row and stamp the thread's activity (#32).

    THE single production writer of MessageLog rows, which is what makes
    it the right place to maintain `last_activity_at`: the stamp rides in
    the same session and commit as the insert, so a message can never be
    persisted without its thread moving to the top of the picker. Any
    role counts (Q8b) -- a thread whose last event was tool output is
    still the one you were just in. An unknown thread_id writes the
    orphan message exactly as before; there is simply no row to stamp.
    """
    with Session(engine) as session:
        new_message = MessageLog(
            thread_id=thread_id,
            role=role,
            content=json.dumps(content),
            name=name,
            tool_call_id=tool_call_id,
            # Encoded separately from `content` and stored as NULL when
            # absent, so "this turn did no reasoning" costs no bytes and
            # reads back as None rather than as an empty structure.
            thinking=json.dumps(thinking) if thinking else None,
            # ROADMAP_v3 §49 (SS5), on `thinking`'s terms: NULL for every
            # row a person or the model wrote, which is nearly all of them.
            harness=json.dumps(harness) if harness else None,
            # ROADMAP_v3 §81 (IM2), on `thinking`'s terms again: NULL for
            # every row that attached no image.
            images=json.dumps(images) if images else None,
        )
        session.add(new_message)
        thread = session.get(ConversationThread, thread_id)
        if thread is not None:
            thread.last_activity_at = datetime.now(UTC)
            session.add(thread)
        session.commit()


def list_threads(
    kind: Optional[str] = THREAD_KIND_CHAT, limit: Optional[int] = None,
) -> list[dict]:
    """Conversation threads, most recently ACTIVE first (#32).

    Each entry: ``{"id": UUID, "created_at": datetime, "kind": str,
    "preview": str}``. Used by the CLI / TUI layer for thread browsing —
    core/memory.py does NOT call this.

    `limit` caps the result AFTER ordering (#30/#32 together). The default
    of None is uncached and changes nothing for existing callers -- a
    caller that wants everything still gets everything. The TUI picker
    passes a cap because a modal listing thousands of conversations is its
    own usability defect; with activity ordering the cap costs the least,
    since the threads most likely to be wanted are exactly the ones that
    survive it. Anything older stays reachable by id (/resume, --thread).

    The order key is `last_activity_at`, falling back to `created_at`
    when it is NULL -- never-received-a-message threads, and every row
    that predates the column (the additive migration never backfills).
    §27 made the picker correct by filtering and identifiable by preview;
    ordering is the third axis: resume yesterday's long thread, work in
    it an hour, and it stays pinned at the top rather than sinking below
    three threads opened and abandoned this morning.

    ROADMAP_v2 §27 AC2: CONVERSATIONS ONLY by default. One research run
    creates ~10 pass threads plus up to 4 retry-round threads plus the
    reviewer's, and every automatic compaction creates one more — so the
    unfiltered list was mostly machinery, which is what made the picker
    unusable. `kind=None` returns everything, for a caller that genuinely
    wants the machinery (see §27's note on reaching a run's pass threads).

    `preview` is the thread's first user message, truncated (§27's picker
    decision). A row of bare uuid + timestamp is filterable but still not
    recognisable, and identifying a conversation was the actual complaint.
    It costs ONE extra query for the whole list rather than one per row --
    and ONE ROW per thread, not one row per user message (#30).
    """
    with Session(engine) as session:
        statement = select(ConversationThread)
        if kind is not None:
            statement = statement.where(ConversationThread.kind == kind)
        statement = statement.order_by(
            sa_func.coalesce(
                ConversationThread.last_activity_at,
                ConversationThread.created_at,
            ).desc(),
            ConversationThread.created_at.desc(),
        )
        if limit is not None:
            statement = statement.limit(limit)
        threads = session.exec(statement).all()
        previews = _first_user_messages(session, [t.id for t in threads])
        return [
            {
                "id": t.id,
                "created_at": t.created_at,
                # The fallback absorbs a hand-written NULL only: the
                # migration fills a row older than the column with 'chat'
                # (#257). get_thread's docstring has the whole of it. NOT a
                # database whose ALTER has not run: the mapped class always
                # has the attribute, and a database missing the column
                # raises OperationalError at the SELECT above, before any
                # attribute is read.
                "kind": getattr(t, "kind", None) or THREAD_KIND_CHAT,
                "preview": previews.get(t.id, ""),
            }
            for t in threads
        ]


#: How much of a thread's first user message list_threads() carries. Long
#: enough to tell two conversations apart, short enough for one row.
_PREVIEW_CHARS = 70


def thread_preview(thread_id: UUID) -> str:
    """The picker's preview for ONE thread (#171).

    The same first-user-message text `list_threads()` computes -- read
    from the ARCHIVE, so a compacted thread is labelled by what the user
    actually said, never by §21a's synthesized summary (the reason T3
    makes replay do the same) -- through the same one-row window query,
    so a caller with a single id pays one row too.

    A PUBLIC wrapper rather than a list_threads() scan because the CLI's
    --ref takes ANY thread id (#171): the picker list is chat-kind-
    filtered and capped at 200, and a pass thread or an older
    conversation is exactly the thing worth referencing by name. Unknown
    id -> "", which the reader renders as "(no preview)".
    """
    with Session(engine) as session:
        return _first_user_messages(session, [thread_id]).get(thread_id, "")


def _first_user_messages(session, thread_ids: list[UUID]) -> dict[UUID, str]:
    """thread id -> truncated first user message, for the given threads.

    ONE query for the whole list, walked oldest-first so the first row seen
    per thread is the earliest one. Reads the ARCHIVE (every MessageLog row
    of the thread) rather than the derived view, for the same reason §27's
    T3 makes replay do it: on a compacted thread the view begins with the
    synthesized summary, and previewing THAT would label harness-generated
    text as something the user said.

    The "one query" claim is now true of ROWS too (#30): the first-user
    message is picked by `ROW_NUMBER() OVER (PARTITION BY thread_id ...)`,
    so SQLite materializes one user message per thread instead of loading
    every user message of every thread into ORM objects and discarding all
    but one in Python -- measured at 40x over-read on a realistic database
    (~98% of the picker's cost). A plain LIMIT-per-thread loop would need
    one query per thread; the window function keeps the count at one.
    """
    if not thread_ids:
        return {}
    ranked = (
        select(
            MessageLog.thread_id.label("thread_id"),
            MessageLog.content.label("content"),
            sa_func.row_number().over(
                partition_by=MessageLog.thread_id,
                order_by=(MessageLog.created_at.asc(), MessageLog.id.asc()),
            ).label("rn"),
        )
        .where(MessageLog.role == "user")
        .where(MessageLog.thread_id.in_(thread_ids))
        .cte("first_user_messages_ranked")
    )
    rows = session.exec(
        select(ranked.c.thread_id, ranked.c.content)
        .where(ranked.c.rn == 1)
    ).all()
    out: dict[UUID, str] = {}
    for thread_id, raw in rows:
        try:
            text = json.loads(raw)
        except (TypeError, ValueError):
            text = raw
        text = " ".join(str(text).split())
        out[thread_id] = (
            text[:_PREVIEW_CHARS] + "…" if len(text) > _PREVIEW_CHARS else text
        )
    return out


def _decode_thinking(raw):
    """A stored thinking record, or None for anything unusable.

    Degrades rather than raising, like every other read on this path: the
    column is a convenience for replay and for echoing blocks back to the
    model that wrote them, and a row whose JSON cannot be parsed must cost
    that convenience rather than the ability to resume the thread at all.
    """
    if not raw:
        return None
    try:
        value = json.loads(raw)
    except (TypeError, ValueError):
        return None
    return value if isinstance(value, dict) and value.get("blocks") else None


def _decode_harness(raw):
    """A stored harness record (ROADMAP_v3 §49, SS5), or None for anything
    unusable -- `_decode_thinking`'s rule for `_decode_thinking`'s reason: a
    mark that cannot be read costs the mark, never the thread."""
    if not raw:
        return None
    try:
        value = json.loads(raw)
    except (TypeError, ValueError):
        return None
    return value if isinstance(value, dict) and value.get("kind") else None


def starts_turn(row: dict) -> bool:
    """Whether this row OPENS a turn: a user row, unless the harness wrote it
    inside one (ROADMAP_v3 §95, RO3).

    A turn starts at a user message -- the wrapper adds one, then the loop
    appends assistant and tool rows until it stops -- and six readers were
    written on that rule: the turn list behind `completed_turns`, the fold
    boundaries and the pin cap in core/compaction.py, the request a
    mid-turn watermark re-adds, and the row a failure is recorded on, here
    and in core/memory.py. Since §95 the loop can write a user row
    INSIDE a turn, to ask the model to follow a reasoning-only reply, and
    such a row carries `mid_turn: true` in its harness record. Read as a
    turn start, it would move the current-turn floor past the turn's own
    earlier steps while the turn is still running -- the floor the mid-turn
    compaction valve calls safe by construction -- and a mid-turn
    watermark would re-add it in place of the person's request.

    Takes either shape: an `_ordered_rows` dict, whose `harness` is the
    stored JSON string, or a neutral message, whose `harness` is decoded.
    `is True`, A29's rule: a record carrying a quoted "true" still opens a
    turn, as every harness row did before §95.
    """
    if row.get("role") != "user":
        return False
    harness = row.get("harness")
    if isinstance(harness, str):
        harness = _decode_harness(harness)
    return not (isinstance(harness, dict) and harness.get("mid_turn") is True)


def _decode_images(raw):
    """A tool row's stored images (ROADMAP_v3 §81, IM2), or None.

    `_decode_thinking`'s rule: an entry that cannot be read costs that
    entry, never the thread. An entry is usable when it names a media type
    and carries data, both as non-empty strings -- what translation needs to
    build a block, and nothing it would have to guess at.
    """
    if not raw:
        return None
    try:
        value = json.loads(raw)
    except (TypeError, ValueError):
        return None
    if not isinstance(value, list):
        return None
    usable = [entry for entry in value
              if isinstance(entry, dict)
              and isinstance(entry.get("media_type"), str)
              and entry["media_type"]
              and isinstance(entry.get("data"), str)
              and entry["data"]]
    return usable or None


def _to_neutral(msg: dict) -> dict:
    """Reconstructs the exact neutral shape core/memory.py's add_* methods
    write, per msg.role -- this is the counterpart to memory.py only ever
    persisting the role-specific payload (see that file's docstring for
    why there's no separate normalization step on the read side either).

    ONE reconstruction point. Every read below is a filter over the same
    rows fed through this function, so a change to the neutral shape
    cannot reach one read and miss another -- which is the same reason
    memory.py fixes shapes on the write side rather than per-role at each
    reader. tests/conftest.py's FakeStorage mirrors this function; if it
    changes, that changes identically.
    """
    decoded = json.loads(msg["content"])
    role = msg["role"]

    if role == "assistant":
        # decoded is {"text": ..., "tool_calls": [...]} -- exactly
        # what add_assistant_message persisted, nothing nested.
        payload = {
            "role": "assistant",
            "text": decoded.get("text", ""),
            "tool_calls": decoded.get("tool_calls", []),
        }
        # §44, from its own column rather than from `content`. Present
        # ONLY when the row carried reasoning, so every message this
        # project has ever written reconstructs to exactly the shape it
        # did before -- which is what keeps _messages_for_provider,
        # compactable_span and the fake's mirror unchanged for them.
        thinking = _decode_thinking(msg.get("thinking"))
        if thinking is not None:
            payload["thinking"] = thinking
        # ROADMAP_v3 §104 (OC6), on §44's terms: present ONLY when the row
        # was a reply the output ceiling ended, the one value it is
        # written with, so every other row reconstructs as it always has.
        if decoded.get("finish_reason") == "length":
            payload["finish_reason"] = "length"
    elif role == "tool":
        # decoded is the plain result string add_tool_result persisted.
        payload = {"role": "tool", "tool_call_id": msg["tool_call_id"], "content": decoded}
        # ROADMAP_v3 §81 (IM2), on §44's terms for `thinking`: present ONLY
        # when the row attached an image, so every tool row written before
        # reconstructs to exactly the shape it did. Read by translation and
        # the compactor's size proxy; never by anything that renders text.
        images = _decode_images(msg.get("images"))
        if images is not None:
            payload["images"] = images
    else:
        # user (and any future plain-content role): decoded is
        # already the right value for "content".
        payload = {"role": role, "content": decoded}
        if msg["tool_call_id"]:
            payload["tool_call_id"] = msg["tool_call_id"]
        # Batch 91, on §44's terms for `thinking`: present ONLY when the row
        # records a failed run, so every message written before reconstructs
        # to exactly the shape it did. Nothing that builds a request reads
        # it -- _messages_for_provider takes a user row's `content` alone,
        # and so does the compactor's _as_text.
        if msg.get("error"):
            payload["error"] = msg["error"]
        # ROADMAP_v3 §49 (SS5), on the same terms: present ONLY when the HARNESS
        # wrote the row, so every other message reconstructs exactly as it did.
        # Read by replay and the compactor's labelling; never by translation.
        harness = _decode_harness(msg.get("harness"))
        if harness is not None:
            payload["harness"] = harness

    if msg["name"]:
        payload["name"] = msg["name"]

    return payload


def _ordered_rows(thread_id: UUID) -> list[dict]:
    """Every row of a thread as plain column values, oldest first.

    Ordered by (created_at, id) rather than created_at alone. Timestamps
    have microsecond resolution so ties are unlikely, but "unlikely" is
    not an ordering guarantee, and §21's watermark arithmetic slices this
    list by position -- an unstable sort there would move the fold
    boundary between two reads of the same thread.

    Plain dicts rather than ORM instances because every caller below
    reads these after the Session has closed, and what a detached
    instance will still hand back depends on what happened to be loaded.
    Copying six columns removes the question.

    `pinned` is coerced to bool: a database migrated by
    database.ensure_columns() gets the column with a DEFAULT, but a row
    written by an older build through some other path could still read
    back NULL, and None is not the same thing as "not pinned" to a
    caller doing `if row["pinned"]`.
    """
    with Session(engine) as session:
        statement = (
            select(MessageLog)
            .where(MessageLog.thread_id == thread_id)
            .order_by(MessageLog.created_at.asc(), MessageLog.id.asc())
        )
        return [
            {
                "id": m.id, "role": m.role, "content": m.content,
                "name": m.name, "tool_call_id": m.tool_call_id,
                "pinned": bool(m.pinned),
                # Not coerced, unlike `pinned`: NULL is the ordinary state
                # of this column and _decode_thinking answers None for it.
                "thinking": m.thinking,
                # Batch 91, and NULL is ordinary here too: a run failed.
                "error": m.error,
                # ROADMAP_v3 §49 (SS5). NULL for every row a person or the
                # model wrote.
                "harness": m.harness,
                # ROADMAP_v3 §81 (IM2). NULL for every row that attached no
                # image; the compactor's size proxy reads it (IM8).
                "images": m.images,
                # ROADMAP_v3 §98 (RS6): when a tool result arrived, which a
                # resumed run's rebuilt corpus keeps as the page's
                # retrieved_at. The ordering above already reads it.
                "created_at": m.created_at,
            }
            for m in session.exec(statement).all()
        ]


def tool_result_times(thread_id: UUID) -> dict:
    """When each tool result in a thread was written, by tool_call_id
    (ROADMAP_v3 §98, RS6). Over `_ordered_rows`, so the suite's fake
    storage answers it through the one read it already mirrors."""
    return {row["tool_call_id"]: row.get("created_at")
            for row in _ordered_rows(thread_id)
            if row["role"] == "tool" and row["tool_call_id"]}


def _split_at(rows: list[dict], message_id: Optional[UUID]) -> int:
    """Index just past `message_id` in `rows`, or 0 when it isn't there.

    Resolving a watermark by POSITION in the already-loaded, already-ordered
    list rather than by a `(created_at, id) > (t, i)` SQL predicate. The
    comparison a tuple-ordered watermark needs is awkward to express
    portably over a UUID column, and a thread is at most a few thousand
    rows that this function's callers are loading anyway. Simplicity wins
    over a query that has to be right about UUID collation.

    A watermark that names a row this thread does not have returns 0 --
    i.e. nothing is treated as covered. That is the safe direction: the
    caller shows the whole thread rather than silently hiding a prefix
    on the strength of an id it could not find.
    """
    if message_id is None:
        return 0
    for index, row in enumerate(rows):
        if row["id"] == message_id:
            return index + 1
    return 0


def get_session_history(
    thread_id: UUID, after_message_id: Optional[UUID] = None,
) -> list[dict]:
    """The thread's messages in neutral shape, oldest first.

    `after_message_id` (ROADMAP_v2 §21) loads only the UNCOMPACTED TAIL --
    everything strictly after that row. The rows before it are not gone;
    they are represented by a CompactionCheckpoint summary that
    core/memory.py prepends, and they remain readable in full via
    archive_history(). None (the default) returns the whole thread, which
    is what every pre-§21 caller gets and why their behaviour is
    unchanged.
    """
    rows = _ordered_rows(thread_id)
    return [_to_neutral(m) for m in rows[_split_at(rows, after_message_id):]]


def archive_history(thread_id: UUID) -> list[dict]:
    """Every message ever written to this thread, compaction or not.

    This is ROADMAP_v2 §21 AC1 made greppable: compaction adds
    CompactionCheckpoint rows and never edits or deletes a MessageLog
    row, so this read is complete no matter how many times a thread has
    been compacted. It is a distinct name rather than a comment on
    get_session_history because the guarantee is what callers want to
    find -- and because a future watermark default on that function
    would silently take this one with it.
    """
    return get_session_history(thread_id)


def _turn_opener_index(rows: list[dict], span: list[dict]) -> list[int]:
    """`[i]` for the user row that OPENS the turn a MID-TURN watermark cut
    into, or `[]`. Batch 120, register item 40.

    A sub-turn fold puts the watermark inside a turn, so the turn's own
    request falls on the covered side and would be summarized away -- and
    the model would then read a paraphrase of the question it is answering
    rather than the question. That is M5's objection to folding the current
    turn at all, and re-adding the request verbatim is what answers it.

    The TEST IS THE FIRST KEPT ROW, not a flag on the checkpoint. When the
    watermark is turn-aligned the tail opens with a `user` row and nothing
    needs re-adding; when it is mid-turn the tail opens with an `assistant`
    row, because that is the only boundary _sub_turn_span will place. So
    the state is derivable from the rows, which means no column, no
    migration, and no checkpoint written before this existed that lies
    about its own shape.
    """
    if not span or len(span) >= len(rows):
        return []
    if starts_turn(rows[len(span)]):
        return []
    for index in range(len(span) - 1, -1, -1):
        if starts_turn(span[index]):
            return [index]
    return []


def pinned_through(thread_id: UUID, message_id: Optional[UUID]) -> list[dict]:
    """Rows at or before the watermark the derived view must carry
    verbatim: the pinned set, made whole (§21 M9), plus the opening request
    of a turn a mid-turn watermark cut into (batch 120).

    A summary covers a contiguous span, but §21 AC2 says a pinned message is
    never summarized -- so pinned rows INSIDE the covered span have to
    come back verbatim, and a single `covers_up_to_message_id` cannot say
    "everything through K except these". The derived view is therefore
    summary + these rows + tail.

    Empty when nothing in the span is pinned, which is every thread until
    someone calls pin().

    THE PINNED SPAN IS MADE WHOLE HERE, which is M4's rule applied to the
    second boundary. The derived view has two of them and only the
    checkpoint watermark is turn-aligned: `pin` is dispatched from inside a
    turn, so the set it writes always ends mid-turn. D20 has already
    persisted the assistant message carrying the `tool_use` for `pin`
    itself, and the answering `tool` row is written after dispatch returns
    -- so it is never pinned. While the pin is still in the uncompacted
    tail this is invisible, because the tail carries both rows. The first
    compaction whose watermark passes the pinned region activates it: the
    assistant row comes back with an unanswered `tool_use`, its result
    having gone into the summary text instead, and a `tool_result` with no
    preceding `tool_use` is an HTTP 400 on Anthropic -- on a thread that
    was working a moment ago, with no visible connection to a `pin` several
    turns earlier. Durable, too: the checkpoint is a persisted row, so
    every later call and every resume rebuilds the same unsendable view.

    Fixed at the PRODUCER, where a pinned span becomes view content.
    Stopping pin_last at the last complete turn would change what "pin the
    last N turns" means and leave any other non-turn-aligned pinned set
    open; dropping unanswered tool_calls in _derived_view is consumer-side
    -- this project's canonical bug shape -- and would hide from the model
    a call it actually made.
    """
    rows = _ordered_rows(thread_id)
    span = rows[:_split_at(rows, message_id)]
    neutral = [_to_neutral(m) for m in span]
    return [neutral[i] for i in _pinned_indices(rows, span, neutral)]


def _pinned_indices(rows: list, span: list, neutral: list) -> list[int]:
    """The positions in `span` that `pinned_through` returns, in archive
    order: the pinned rows, the tool results that make them whole, and the
    opener of a turn a mid-turn watermark cut into.

    A PURE FUNCTION SINCE BATCH 216 (#231), split out of `pinned_through`
    so `tests/test_fake_storage_mirror.py` can compare it against
    `FakeStorage`'s copy the way it compares `_to_neutral` and `_split_at`
    -- the fake transcribes this algorithm, and a transcription nothing
    compares is a convention somebody has to remember. `rows` and `span`
    need only `role` and `pinned`; `neutral` is `span` reconstructed.
    """
    keep = [i for i, m in enumerate(span) if m["pinned"]]
    # `have`, the set() below and the role check are all BACKSTOPS, and the
    # measurement says so: each was deleted separately against the full
    # suite and each survived. What actually keeps the result duplicate-free
    # is the `not m["pinned"]` filter -- a pinned tool row is already in
    # `keep` and can never be re-added -- and reaching any of the three
    # needs two rows sharing one tool_call_id, or a non-tool row carrying
    # one, neither of which has a producer: add_tool_result writes exactly
    # one row per call, and add_user_message passes no tool_call_id.
    #
    # Kept rather than trimmed, and the reasoning recorded rather than
    # asserted: the failure they guard against is a duplicate tool_result,
    # which is the same wire error from the other direction as the one this
    # function exists to prevent. That is the wrong place to trade a free
    # backstop for a reachability argument.
    have = {neutral[i].get("tool_call_id") for i in keep}
    need = {call["id"] for i in keep
            for call in (neutral[i].get("tool_calls") or [])
            if call["id"] not in have}
    keep += [i for i, m in enumerate(span)
             if not m["pinned"] and m["role"] == "tool"
             and neutral[i].get("tool_call_id") in need]

    # Batch 120. ONE INDEX, AND THE SORT BELOW PLACES IT -- which is the
    # whole reason the turn opener lives here rather than in a function of
    # its own beside this one. The view needs these rows in ARCHIVE ORDER,
    # and `_derived_view` has no positions to merge two lists by: a pinned
    # row from an older turn belongs before the request and a pinned row
    # from inside this turn belongs after it, and either sibling-function
    # arrangement gets one of those wrong. `set()` covers the opener
    # already being pinned.
    keep += _turn_opener_index(rows, span)

    return sorted(set(keep))


def history_through(
    thread_id: UUID, message_id: Optional[UUID],
    after_message_id: Optional[UUID] = None,
) -> list[dict]:
    """The span a compaction is about to summarize, in neutral shape.

    Pinned rows are EXCLUDED (§21 AC2: a pinned message is never included in
    what the compactor is asked to summarize). `after_message_id` is what
    makes chaining possible -- M2's chain strategy summarizes only what
    followed the previous checkpoint, while rederive passes None and
    summarizes the whole span from the top.
    """
    rows = _ordered_rows(thread_id)
    start = _split_at(rows, after_message_id)
    end = _split_at(rows, message_id)
    return [_to_neutral(m) for m in rows[start:end] if not m["pinned"]]


def turn_start_ids(thread_id: UUID) -> list[UUID]:
    """Ids of the rows that BEGIN each turn, oldest first.

    A turn starts at a user message: the wrapper adds one, then the loop
    appends assistant and tool rows until it stops. `starts_turn` says
    which user rows, since §95 wrote one inside a turn. §21's M4 needs this
    because a fold boundary that lands anywhere else can separate an
    assistant message from its tool results, and a tool_result with no
    preceding tool_use is an HTTP 400 on Anthropic -- a hard wire error,
    not a degraded answer. M5's "keep the last N turns" needs it too.
    """
    return [m["id"] for m in _ordered_rows(thread_id) if starts_turn(m)]


def message_ids_from(thread_id: UUID, message_id: UUID) -> list[UUID]:
    """Ids of `message_id` and everything after it. Resolves pin()'s
    ordinal ("the last N turns") into the real row ids the pinned flag is
    written against -- §21 keeps MessageLog.id an implementation detail
    the model never sees, so the ordinal-to-id mapping has to happen
    somewhere below the tool."""
    rows = _ordered_rows(thread_id)
    start = _split_at(rows, message_id)
    if not start:
        return []
    return [message_id] + [m["id"] for m in rows[start:]]


def set_pinned(message_ids: list[UUID], pinned: bool = True) -> int:
    """Flag rows compaction-exempt. Returns how many rows changed."""
    if not message_ids:
        return 0
    changed = 0
    with Session(engine) as session:
        for message_id in message_ids:
            row = session.get(MessageLog, message_id)
            if row is None or row.pinned == pinned:
                continue
            row.pinned = pinned
            session.add(row)
            changed += 1
        session.commit()
    return changed


def mark_turn_failed(thread_id: UUID, error: str) -> bool:
    """Record on the thread's NEWEST user row why the run it started failed.

    Batch 91; see MessageLog.error for why this is a column. The newest user
    row is always the right one: every entry point writes the message that
    starts a run BEFORE the loop begins -- run_agent_conversation,
    continue_conversation, stream_deep_research_mode and the TUI turn -- so
    by the time a failure escapes the loop, the row that started it is the
    last user row there is. Ordered by (created_at, id), `_ordered_rows`'
    own order, so the two can never disagree about which row is newest.

    Returns False for a thread with no user row. Does not stamp
    last_activity_at the way save_message does: a failure is not a message.

    The newest row that STARTS a turn (ROADMAP_v3 §95, RO3), which skips a
    harness row the loop wrote inside the run -- the run did not start
    there, and replay draws the failure under the request that did.
    """
    with Session(engine) as session:
        statement = (
            select(MessageLog)
            .where(MessageLog.thread_id == thread_id)
            .where(MessageLog.role == "user")
            .order_by(MessageLog.created_at.desc(), MessageLog.id.desc())
        )
        row = next((candidate for candidate in session.exec(statement)
                    if starts_turn({"role": candidate.role,
                                    "harness": candidate.harness})), None)
        if row is None:
            return False
        row.error = error
        session.add(row)
        session.commit()
    return True


def _current_watermark(thread_id: UUID) -> Optional[UUID]:
    """The live checkpoint's watermark, or None if never compacted."""
    checkpoint = latest_checkpoint(thread_id)
    return checkpoint["covers_up_to_message_id"] if checkpoint else None


def advances(thread_id: UUID, current: Optional[UUID], proposed: UUID) -> bool:
    """Is `proposed` strictly later in this thread than `current`?

    The ordering test behind §21's one real monotonic invariant: a
    compaction watermark only ever moves FORWARD, and -- #27's half --
    it must name a row THIS THREAD actually has. `current` of None
    (no checkpoint yet) skips the ordering comparison but not the
    containment one: a watermark we cannot place is one we must not
    write, and "first compaction" is exactly when nothing else would
    catch a foreign id.

    A `proposed` this thread does not contain returns False -- the safe
    direction, since a watermark we cannot place is one we must not write.
    """
    rows = _ordered_rows(thread_id)
    if current is None:
        return _split_at(rows, proposed) > 0
    return _split_at(rows, proposed) > _split_at(rows, current) > 0


def latest_checkpoint(thread_id: UUID) -> Optional[dict]:
    """The most recent compaction of this thread as a plain column dict,
    or None if it has never been compacted (which is every thread until
    the trigger first fires).

    A dict rather than a detached ORM instance (#31): two of the three
    callers read it after their Session has closed, and one of them is
    the compaction path -- the one place in the project where a wrong
    read rewrites a live conversation. Copying the columns removes the
    question of what a detached instance still hands back.
    """
    with Session(engine) as session:
        statement = (
            select(CompactionCheckpoint)
            .where(CompactionCheckpoint.thread_id == thread_id)
            .order_by(CompactionCheckpoint.created_at.desc(),
                      CompactionCheckpoint.id.desc())
        )
        row = next(iter(session.exec(statement).all()), None)
        if row is None:
            return None
        return {
            "id": row.id,
            "thread_id": row.thread_id,
            "summary_text": row.summary_text,
            "covers_up_to_message_id": row.covers_up_to_message_id,
            "strategy": row.strategy,
            "created_at": row.created_at,
            # getattr: a row read through the suite's fake sqlmodel, or one
            # built before §172, has no such attribute.
            "digests": getattr(row, "digests", None),
        }


def save_checkpoint(
    thread_id: UUID, summary_text: str, covers_up_to_message_id: UUID,
    strategy: str = "rederive", digests: Optional[str] = None,
) -> UUID:
    """Record one compaction. Adds a row; touches nothing else (§21 AC1).

    REFUSES A WATERMARK THAT DOES NOT ADVANCE, returning the existing
    checkpoint's id instead. `latest_checkpoint` resolves ties by
    timestamp, so a backwards watermark written here does not merely fail
    to help -- it becomes the live one, and the thread UN-COMPACTS: the
    derived view jumps back to showing everything after the earlier
    boundary. That is what §21a shipped, and the caller-side guard in
    core/compaction.py is not enough on its own, because it only covers
    the one caller that exists today.

    Enforced rather than documented, for the same reason D24's declared-
    permission check is: the invariant is cheap to state and its violation
    is silent and durable.

    THE WRITE LOCK IS TAKEN BEFORE THE CHECK (ROADMAP_v3 §122, CK1), so
    the check and the insert are one step for every process and thread
    sharing app.db -- two terminals compacting one thread, say. The check
    used to run with no lock held, so a writer that had passed it could
    insert after a later watermark had landed, and its older one became
    the live checkpoint. Measured on a real database: with one writer
    held just after its check, the other's later watermark was undone 5
    times in 5.

    `BEGIN IMMEDIATE` asks for the lock at once, and a second writer waits
    for it within the busy timeout database.py sets, then is checked
    against what this one wrote. The driver's own BEGIN would not do: it
    is deferred to the insert, which is the window this closes. The reads
    keep sessions of their own, and that is safe while the lock is held:
    no other writer can commit until this transaction ends, so they read
    what it would. A refusal ends it by closing the session, whose
    connection the pool rolls back.
    """
    with Session(engine) as session:
        session.connection().exec_driver_sql("BEGIN IMMEDIATE")
        if not advances(thread_id, _current_watermark(thread_id),
                        covers_up_to_message_id):
            existing = latest_checkpoint(thread_id)
            logger.warning(
                "Refused a compaction checkpoint for thread %s whose "
                "watermark does not advance on the existing one; keeping "
                "the existing checkpoint. This would have made the thread "
                "larger, not smaller.", thread_id)
            return existing["id"] if existing is not None else None

        checkpoint = CompactionCheckpoint(
            thread_id=thread_id,
            summary_text=summary_text,
            covers_up_to_message_id=covers_up_to_message_id,
            strategy=strategy,
            digests=digests,
        )
        session.add(checkpoint)
        session.commit()
        session.refresh(checkpoint)
        return checkpoint.id


# ---------------------------------------------------------------------------
# ---- Thread summaries (ROADMAP_v2 §21c) -----------------------------------
# ---------------------------------------------------------------------------

def last_message_id(thread_id: UUID) -> Optional[UUID]:
    """The id of this thread's most recent archive row, or None if empty.

    §21c needs a position meaning "everything, as of now", to store as a
    summary's watermark and to compare against a stored one. Nothing existing
    answers it: `message_ids_from` needs a start id, `turn_start_ids` returns
    turn starts (and the last row is usually not one), and `_ordered_rows` is
    private for the reasons its docstring gives.

    Reads the ARCHIVE, like everything else here -- the ordering is
    `(created_at, id)`, so this is the same last row `advances()` compares
    positions within.
    """
    rows = _ordered_rows(thread_id)
    return rows[-1]["id"] if rows else None


def latest_thread_summary(thread_id: UUID) -> Optional[dict]:
    """The most recent summary of this thread as a plain column dict, or
    None if never summarized (#31 -- same reasoning as latest_checkpoint).

    Newest by `(created_at, id)`, matching `latest_checkpoint` -- but note
    that the resemblance ends at the query. A stale row winning here shows
    someone an out-of-date description, which `advances()` then detects and
    corrects; a stale row winning in `latest_checkpoint` silently rewrites a
    live conversation. See ThreadSummary's docstring.
    """
    with Session(engine) as session:
        statement = (
            select(ThreadSummary)
            .where(ThreadSummary.thread_id == thread_id)
            .order_by(ThreadSummary.created_at.desc(), ThreadSummary.id.desc())
        )
        row = next(iter(session.exec(statement).all()), None)
        if row is None:
            return None
        return {
            "id": row.id,
            "thread_id": row.thread_id,
            "summary_text": row.summary_text,
            "covers_up_to_message_id": row.covers_up_to_message_id,
            "created_at": row.created_at,
        }


def save_thread_summary(
    thread_id: UUID, summary_text: str, covers_up_to_message_id: UUID,
) -> UUID:
    """Record one summary of one thread. Adds a row; touches nothing else.

    NO ADVANCE GUARD, deliberately, and this is the one place the difference
    from `save_checkpoint` above is load-bearing rather than decorative. That
    function REFUSES a watermark that does not advance, because a backwards
    compaction watermark becomes the live one and un-compacts the thread. A
    summary row changes what NO model sees: the worst a redundant or
    backwards one can do is describe the thread as it was a moment ago, which
    the next `advances()` check notices.

    So the guard is absent because it would be cargo -- not because the
    monotonic property does not matter here. Do not add one, and do not route
    a summary through `save_checkpoint` to get one.
    """
    with Session(engine) as session:
        summary = ThreadSummary(
            thread_id=thread_id,
            summary_text=summary_text,
            covers_up_to_message_id=covers_up_to_message_id,
        )
        session.add(summary)
        session.commit()
        session.refresh(summary)
        return summary.id


# ---------------------------------------------------------------------------
# ---- Durable memory (ROADMAP_v2 §21b) -------------------------------------
# ---------------------------------------------------------------------------

def save_memory(
    content: str, source_thread_id: UUID, scope: str = "project",
    category: Optional[str] = None, project_path: Optional[str] = None,
    forget_when: Optional[str] = None,
) -> UUID:
    """Record one durable fact. Returns its id.

    `project_path` is required in substance for scope="project" and
    meaningless for "global" -- the caller resolves it, because this file
    knows nothing about config_loader or the trust store. memories/manager.py
    is the one place that decides.
    """
    with Session(engine) as session:
        row = UserMemory(
            content=content,
            category=category,
            scope=scope,
            project_path=project_path if scope == "project" else None,
            source_thread_id=source_thread_id,
            forget_when=forget_when or None,
        )
        session.add(row)
        session.commit()
        session.refresh(row)
        return row.id


def list_memories(
    project_path: Optional[str] = None, scope: Optional[str] = None,
) -> list[dict]:
    """Memories visible from `project_path`, NEWEST FIRST.

    Returns global memories plus the project ones recorded against exactly
    this path -- which is §21 AC6: a memory written in one project does not
    surface in a thread opened from another. `project_path=None` returns
    global memories only, which is the honest answer when no project has
    been resolved rather than a reason to show everything.

    `scope` filters to one kind, for the management commands. Absent means
    both, which is what prompt assembly wants.

    Both predicates are pushed INTO THE QUERY (#28): `UserMemory` declares
    indexes on `scope` and `project_path`, and this function used to load
    every row and filter in Python -- the exact pattern T1 rejected, run
    against two columns whose indexes had no reader. SQLite answers the
    visibility rule below from those indexes now.

    Plain dicts rather than ORM instances, for the same reason
    _ordered_rows returns them: every caller reads these after the Session
    has closed.
    """
    with Session(engine) as session:
        statement = select(UserMemory)
        if scope is not None:
            statement = statement.where(UserMemory.scope == scope)
        # Visibility: anything not project-scoped travels; a project memory
        # only matches its own path. A NULL path therefore matches nothing
        # except when the caller has no resolved project either -- same as
        # the Python filter this replaced, edge included deliberately.
        statement = statement.where(
            (UserMemory.scope != "project")
            | (UserMemory.project_path == project_path))
        statement = statement.order_by(
            UserMemory.created_at.desc(), UserMemory.id.desc())
        return [
            {
                "id": row.id, "content": row.content,
                "category": row.category, "scope": row.scope,
                "project_path": row.project_path,
                "source_thread_id": row.source_thread_id,
                "created_at": row.created_at,
                "forget_when": getattr(row, "forget_when", None),
            }
            for row in session.exec(statement).all()
        ]


def forget_memory(memory_id: UUID) -> bool:
    """Delete one memory. True if a row was removed.

    A REAL DELETE, unlike everything else here. MessageLog is append-only
    because a conversation is a record of what happened; a UserMemory is a
    standing assertion the harness keeps repeating, and "this is no longer
    true" has no useful archived form. Returning False for an unknown id
    rather than raising: the id came from a human reading a list, and a
    typo deserves "no such memory", not a traceback.
    """
    with Session(engine) as session:
        row = session.get(UserMemory, memory_id)
        if row is None:
            return False
        session.delete(row)
        session.commit()
        return True
