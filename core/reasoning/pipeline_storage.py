"""
core/reasoning/pipeline_storage.py

Persistence layer for deep-research pipeline runs (ROADMAP §5). A
PipelineRunRecord row is created at the start of
stream_deep_research_pipeline(), checkpointed with a data-only
update_pipeline_run() call after every pass's trace-log line, and
flipped to a terminal status (complete / failed) at the end. The
load_pipeline_run() read API returns the stored state as a plain dict
for inspection and debugging.

Schema deliberately mirrors the codebase convention established by
storage.py's MessageLog: semantically distinct data lives in separate
typed columns (claims_json / trace_json / coverage_gaps_json /
pass_threads_json / candidates_json / final_report), NOT one catch-all
blob. The *_json columns hold json.dumps'd strings (same pattern as
MessageLog.content); final_report is plain text. This keeps a serialization problem in one field from
corrupting the others -- a persistence layer built for crash-resilience
shouldn't itself be a single point of failure.

Tables created here are registered in SQLModel.metadata and built by
database.create_db_and_tables(), the same startup hook that creates
ConversationThread / MessageLog.
"""

from __future__ import annotations

import json
import logging
from contextlib import contextmanager
from datetime import UTC, datetime
from typing import Optional
from uuid import UUID, uuid4

from sqlalchemy.engine import Engine
from sqlmodel import Field, Session, SQLModel, select

from database import engine

# §27: the thread-kind vocabulary lives beside the table that stores it.
# This import direction is the only one that exists -- storage.py knows
# nothing about pipeline runs, and classify_legacy_pass_threads() below is
# where the two meet.
from storage import THREAD_KIND_CHAT, THREAD_KIND_RESEARCH_PASS

logger = logging.getLogger(__name__)

#: ROADMAP_v3 §113 (WT2). A scout that stopped after Pass 1, as asked: a
#: finished state of its own, and resumable.
SCOUTED = "scouted"


class PipelineRunRecord(SQLModel, table=True):
    """One row per stream_deep_research_pipeline() invocation. `status` is
    'running' from creation until the wrapping try/except in the
    orchestrator flips it to 'complete' or 'failed'. The NINE data columns
    carry the run's structured output (or the partial state available at
    failure time) so an operator can inspect what happened without a
    separate trace log.

    EIGHT, not the four this paragraph said until batch 154: T2 added
    pass_threads_json, E13 added candidates_json, §98 resume_json and
    ROADMAP_v3 §108 usage_json, and the first two batches found none of
    the enumerations written about them. The count is pinned by
    test_the_documented_record_shape_matches_what_load_returns, which
    reads it out of ARCHITECTURE.md's prose rather than out of a second
    list here."""

    id: UUID = Field(default_factory=uuid4, primary_key=True)
    user_query: str = Field(index=True)
    # "running" | "complete" | "failed" | "scouted" (ROADMAP_v3 §113, WT2)
    status: str = Field(default="running")
    claims_json: str = "[]"
    trace_json: str = "[]"
    coverage_gaps_json: str = "[]"
    # §27 (T2): [{"pass": ..., "thread_id": ...}] for this run's pass
    # threads. Persisted rather than left to the output directory alone
    # (where granted_calls and subagent_reviews live) because those are
    # written once, at the end, by a run that finished -- and a run whose
    # passes are worth chasing through their threads is frequently one
    # that did not. Checkpointed like the other data columns, so an
    # abandoned run keeps the ids it had reached.
    pass_threads_json: str = "[]"
    # E13/#77: [{"candidate", "provider_name", "model", "chars"}] per
    # ensemble-Pass-1 SURVIVOR, so a stored claim's
    # asserted_by_candidates names models this row can still identify.
    # Metadata only: the full texts are per-candidate artifacts and pass
    # threads, and update_pipeline_run strips the in-memory `text` key
    # here rather than duplicating bodies into the database.
    # Checkpointed like the other data columns, so an abandoned run keeps
    # what it had reached.
    candidates_json: str = "[]"
    final_report: str = ""
    # ROADMAP_v3 §98 (RS2): where a resume picks the run up. Written at the
    # end of each STAGE, never at a trace line inside one, and never by the
    # failure path, so it always describes a boundary the run reached in
    # full -- claims_json beside it is written on failure too, and may hold
    # a stage's work half applied. "{}" on every run recorded before §98,
    # which core/reasoning/resume.py reads from the trace instead (RS9).
    resume_json: str = "{}"
    # ROADMAP_v3 §108 (PW5): the run's calls, tokens and wall time, by pass
    # and then by model, as `usage_view.RunUsage.to_dict` writes them.
    # Checkpointed with the other data columns, the failure path included,
    # so a failed or abandoned run keeps what it had spent -- the runs whose
    # cost a person most wants to know. "{}" on every run recorded before
    # §108, which `/usage --run` reports as not recorded.
    usage_json: str = "{}"
    # A settings entry is appended at launch or resume, before any passes.
    # The additive migration gives older records an empty history.
    settings_json: str = "[]"
    started_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    finished_at: Optional[datetime] = None


# ---------------------------------------------------------------------------
# ---- Public write API ------------------------------------------------------
# ---------------------------------------------------------------------------

def create_pipeline_run(user_query: str, *, settings: Optional[dict] = None) -> UUID:
    """Inserts a 'running' PipelineRunRecord row and returns its id.
    The orchestrator assigns this id to PipelineRun.run_id so later
    updates can find the row."""
    with Session(engine) as session:
        record = PipelineRunRecord(user_query=user_query, status="running",
                                   settings_json=json.dumps([settings] if settings else []))
        session.add(record)
        session.commit()
        session.refresh(record)
        return record.id


def update_pipeline_run(
    run_id: UUID,
    run,
    status: Optional[str] = None,
) -> None:
    """Updates an existing row's data columns (claims / trace /
    coverage_gaps / pass_threads / candidates / final_report / usage) from the
    live PipelineRun, and -- only when `status` is given -- flips status
    and sets finished_at on a terminal transition. Raises ValueError if run_id doesn't exist (the
    record was never created or was deleted), which is a real bug, not an
    expected path.

    `status` is Optional by design: the minimal core only ever passes a
    terminal status, but §5 proper's deferred per-pass checkpointing will
    call this for plain data snapshots WITHOUT a status. Defaulting status
    to a value here would silently reset a 'complete'/'failed' record back
    to that default on a data-only update; Optional=None means "don't touch
    status unless told to," which makes that future extension safe by
    construction.

    Claims are serialized with vars(c), matching every other
    claim-serialization call site in orchestrator.py (3a/3b/5/6a/6c/final
    synthesis). If a nested-dataclass field is ever added to Claim, ALL of
    those sites migrate to asdict(c) together -- see the note on Claim in
    core/reasoning/base.py.

    resume_json is NOT written here (ROADMAP_v3 §98, RS2): this runs at
    every trace line and on the failure path, and the resume point must
    move only at the end of a stage. save_resume_point is its one writer.
    """
    with Session(engine) as session:
        record = session.get(PipelineRunRecord, run_id)
        if record is None:
            raise ValueError(f"No pipeline run found with id {run_id}")
        if status is not None:
            record.status = status
            if status in ("complete", "failed", SCOUTED):
                record.finished_at = datetime.now(UTC)
        record.claims_json = json.dumps([vars(c) for c in run.claims])
        record.trace_json = json.dumps(run.trace)
        record.coverage_gaps_json = json.dumps(run.coverage_gaps)
        record.pass_threads_json = json.dumps(run.pass_threads)
        # getattr, not run.candidates: this function is called with test
        # doubles and with runs reconstructed elsewhere, and a checkpoint
        # that raises on a missing optional field would take down the pass
        # that was only trying to record its progress.
        # `text` rides the in-memory entry (it feeds the artifacts and
        # Pass 3b) and is stripped HERE -- the database carries metadata
        # only; see PipelineRunRecord's column comment.
        record.candidates_json = json.dumps([
            {k: v for k, v in entry.items() if k != "text"}
            for entry in getattr(run, "candidates", []) or []
        ])
        record.final_report = run.final_report
        # §108 (PW5). getattr for `candidates`' reason above.
        record.usage_json = json.dumps(getattr(run, "usage", None) or {})
        session.add(record)
        session.commit()


def save_resume_point(run_id: UUID, point: dict) -> None:
    """Record where a resume would pick this run up (ROADMAP_v3 §98, RS2).

    The ONE writer of resume_json, called at the end of each stage and
    nowhere else. Its own function rather than an argument to
    update_pipeline_run, because that one runs at every trace line and on
    the failure path, and the point has to be a boundary the run reached in
    full. Self-contained -- the claims are copied into it -- so it needs no
    transaction shared with the data columns: claims_json beside it may be
    newer, and a resume reads this one."""
    with Session(engine) as session:
        record = session.get(PipelineRunRecord, run_id)
        if record is None:
            raise ValueError(f"No pipeline run found with id {run_id}")
        record.resume_json = json.dumps(point)
        session.add(record)
        session.commit()


@contextmanager
def _settings_record(run_id: UUID, *, lock: bool = True):
    with Session(engine) as session:
        if lock and isinstance(engine, Engine):
            # Settings writes and the artifact replacement share the same
            # lock so a delayed exporter cannot overwrite a newer history.
            session.connection().exec_driver_sql("BEGIN IMMEDIATE")
        record = session.get(PipelineRunRecord, run_id)
        if record is None:
            raise ValueError(f"No pipeline run found with id {run_id}")
        yield session, record


@contextmanager
def settings_snapshot(run_id: UUID):
    """Read the latest history while serializing exports with settings writes."""
    with _settings_record(run_id) as (_, record):
        yield json.loads(record.settings_json or "[]")


def reopen_pipeline_run(run_id: UUID, *, settings: Optional[dict] = None) -> list[dict]:
    """Put a failed or abandoned run back to 'running' for a resume
    (ROADMAP_v3 §98, RS1). `finished_at` is cleared because the run is no
    longer finished; the resume's own end sets it again. Raises ValueError
    for an unknown id, like every writer here. Returns the settings history
    after appending this attempt in the same transaction."""
    with _settings_record(run_id, lock=settings is not None) as (session, record):
        record.status = "running"
        record.finished_at = None
        history = json.loads(record.settings_json or "[]")
        if settings is not None:
            history.append(settings)
            record.settings_json = json.dumps(history)
        session.add(record)
        session.commit()
        return history


def save_settings_adjustment(run_id: UUID, attempt_id: str, adjustment: dict) -> None:
    """Append an observation to its original attempt, even if another has started."""
    with _settings_record(run_id) as (session, record):
        history = json.loads(record.settings_json or "[]")
        attempt = next((row for row in history if row.get("id") == attempt_id), None)
        if attempt is None:
            raise ValueError(f"No settings attempt {attempt_id} in research run {run_id}")
        attempt["adjustments"].append(adjustment)
        record.settings_json = json.dumps(history)
        session.add(record)
        session.commit()


# ---------------------------------------------------------------------------
# ---- Public read API -------------------------------------------------------
# ---------------------------------------------------------------------------

#: The statuses a resume is offered for (ROADMAP_v3 §98, RS1). 'running'
#: is a run that was abandoned -- a quit or a kill leaves it there, §22 --
#: or one still running in another process sharing app.db, and nothing in
#: the record can tell those apart, so the listing says both. 'scouted' is
#: a scout that stopped after Pass 1 as asked (§113, WT2), whose resume is
#: the rest of the run.
RESUMABLE_STATUSES = ("failed", "running", SCOUTED)


def list_resumable_runs(limit: int = 50) -> list[dict]:
    """The runs a resume can be offered for, newest first, as plain dicts:
    id, user_query, status, started_at, finished_at, trace and resume (the
    two fields the stage is read from). Bounded by `limit` because a
    long-lived database holds every run it ever started."""
    with Session(engine) as session:
        statement = (
            select(PipelineRunRecord)
            .where(PipelineRunRecord.status.in_(RESUMABLE_STATUSES))
            .order_by(PipelineRunRecord.started_at.desc())
            .limit(limit)
        )
        return [
            {
                "id": record.id,
                "user_query": record.user_query,
                "status": record.status,
                "started_at": record.started_at,
                "finished_at": record.finished_at,
                "trace": json.loads(record.trace_json or "[]"),
                "resume": json.loads(record.resume_json or "{}"),
            }
            for record in session.exec(statement).all()
        ]

def load_pipeline_run(run_id: UUID) -> dict:
    """Loads a PipelineRunRecord by id and returns its state as a plain
    dict. Raises ValueError if run_id doesn't exist (matching
    update_pipeline_run's convention -- a missing record is a real bug,
    not an expected path).

    Claims are returned as raw dicts (the shape vars(c) produced at write
    time), not reconstructed Claim dataclass instances. If/when
    programmatic pipeline resume is built, that function reconstructs
    Claim objects itself, using the same field-filtering pattern
    _claim_from_json already established in orchestrator.py.
    """
    with Session(engine) as session:
        record = session.get(PipelineRunRecord, run_id)
        if record is None:
            raise ValueError(f"No pipeline run found with id {run_id}")
        return {
            "id": record.id,
            "user_query": record.user_query,
            "status": record.status,
            "started_at": record.started_at,
            "finished_at": record.finished_at,
            "claims": json.loads(record.claims_json),
            "trace": json.loads(record.trace_json),
            "coverage_gaps": json.loads(record.coverage_gaps_json),
            # §27 AC6. The `or "[]"` is for a NULL written BY HAND, and
            # until #258 this said a migrated row was one. It is not:
            # ensure_columns adds the column with DEFAULT '[]', and SQLite
            # reads every row older than the ALTER as that default. A NULL
            # takes a database first migrated before #26 carried NOT NULL
            # (2026-08-06 to 08-22), where the column is nullable, and SQL
            # nobody here wrote -- on which json.loads(None) would raise.
            "pass_threads": json.loads(record.pass_threads_json or "[]"),
            # E13 arrived after #26, so this column is NOT NULL on every
            # database this project has built, and SQLite refuses the NULL
            # this would read past. Kept as the reader's own floor beside
            # its sibling's; tests/test_storage_e2e.py pins both facts.
            "candidates": json.loads(record.candidates_json or "[]"),
            "final_report": record.final_report,
            # §98 (RS2). The same floor as its two siblings: a NULL is SQL
            # nobody here wrote, and json.loads(None) would raise on it.
            "resume": json.loads(record.resume_json or "{}"),
            # §108 (PW5), with resume's floor for resume's reason.
            "usage": json.loads(record.usage_json or "{}"),
            "settings_history": json.loads(record.settings_json or "[]"),
        }


def list_pipeline_runs(limit: int = 50) -> list[dict]:
    """Every stored run, newest first, as plain dicts: id, user_query,
    status, started_at and finished_at -- what a picker shows (ROADMAP_v3
    §108, PW5: `/usage --run`). Any status, unlike `list_resumable_runs`,
    because a finished run's totals are as worth reading as a failed one's.
    Bounded by `limit` for that function's reason."""
    with Session(engine) as session:
        statement = (
            select(PipelineRunRecord)
            .order_by(PipelineRunRecord.started_at.desc())
            .limit(limit)
        )
        return [
            {
                "id": record.id,
                "user_query": record.user_query,
                "status": record.status,
                "started_at": record.started_at,
                "finished_at": record.finished_at,
            }
            for record in session.exec(statement).all()
        ]


def completed_run_ids() -> list[UUID]:
    """Every completed run's id, oldest first (ROADMAP_v3 §115, ME2): what the
    constants sweep reads when it is named no run. Unbounded, unlike the
    pickers' lists, because the sweep is asked about every run."""
    with Session(engine) as session:
        statement = (
            select(PipelineRunRecord.id)
            .where(PipelineRunRecord.status == "complete")
            .order_by(PipelineRunRecord.started_at)
        )
        return list(session.exec(statement).all())


def runs_for_model_table() -> list[dict]:
    """Every stored run's status, settings history, totals, trace and resume
    point, oldest first (ROADMAP_v3 §116, QA2): what the model table is
    built from. Unbounded for the sweep's reason, and five columns rather
    than the record, so a run's claims, sources and report are never read
    for it."""
    with Session(engine) as session:
        statement = (
            select(PipelineRunRecord.status, PipelineRunRecord.settings_json,
                   PipelineRunRecord.usage_json, PipelineRunRecord.trace_json,
                   PipelineRunRecord.resume_json)
            .order_by(PipelineRunRecord.started_at)
        )
        return [
            {
                "status": status,
                "settings_history": json.loads(settings or "[]"),
                "usage": json.loads(usage or "{}"),
                "trace": json.loads(trace or "[]"),
                "resume": json.loads(resume or "{}"),
            }
            for status, settings, usage, trace, resume
            in session.exec(statement).all()
        ]


# ---------------------------------------------------------------------------
# ---- One-time classification of pre-§27 threads ---------------------------
# ---------------------------------------------------------------------------

def _as_uuid_key(value) -> Optional[str]:
    """One id's single spelling, or None for anything that is not a UUID.

    THE TWO SIDES OF TIER 1 ARE SPELT DIFFERENTLY, and until batch 154
    they were compared literally. `pass_threads_json` carries
    `str(thread_id)` -- the dashed 36-character form, which is also what
    output_writer.py ships as an artifact and what an operator reads --
    while `conversationthread.id` comes back from the raw DBAPI as the
    32-character hex sqlmodel stores. `'a-b' in {'ab'}` is False for
    every id there has ever been, so the tier #82 calls authoritative
    matched nothing, ever. Measured end to end on real SQLite (the
    suite's fake sqlmodel cannot show a storage format): recorded
    'acb451c5-9c50-...', stored 'acb451c59c50...', relabelled 0.

    NONE RATHER THAN THE STRING ITSELF for a value that does not parse. A
    thread id IS a UUID (`ConversationThread.id`), so a record holding
    something else is not an id this function can speak about, and
    deciding that two unparseable strings denote one thread is the
    over-classifying direction -- the one that hides a real conversation.
    The caller treats None as "no tier-1 answer", which is how an entry
    with no usable thread_id has always been treated.

    ONE SIDE, NOT TWO, AND THE OTHER SIDE IS PINNED. This normalises the
    RECORDED ids only; the row ids are compared as the database hands
    them over. Normalising both was written first, and the control run
    as mutation C1 found it unearned -- removing the row-side call left
    every test green, because `conversationthread.id` is hex and so is
    this. The remaining assumption is that the column holds hex, which
    is a fact about sqlmodel's UUID type rather than about this project,
    so it is ASSERTED where it can be:
    `test_a_thread_id_is_stored_in_a_spelling_str_does_not_produce` in
    tests/test_storage_e2e.py fails naming this function if the library
    ever starts storing the dashed form. A pinned dependency beats a
    branch for a spelling nothing here has ever written.
    """
    try:
        return UUID(value).hex
    except (ValueError, AttributeError, TypeError):
        return None


def classify_legacy_pass_threads(connection) -> int:
    """Label pass threads that predate ConversationThread.kind. Returns the
    number of rows relabelled.

    WHY THIS IS NOT PART OF ensure_columns(). That function is additive
    only and explicitly never backfills (#21 M7) -- so every row already on
    disk takes `kind='chat'` from the column default, and the hundreds of
    pass threads in an existing database would still fill the picker #27
    exists to clear. Widening ensure_columns' contract to backfill would
    put data policy inside a schema migrator; if that function ever grows a
    DROP or an UPDATE, the project has outgrown it.

    WHY IT LIVES HERE rather than in storage.py. The signal is a pipeline
    fact -- which threads belong to which run -- and storage.py owns schema
    and CRUD without knowing what a run is. The dependency runs this way
    round only; storage.py does not import this module.

    TWO TIERS, EXACT FIRST (#82). Since T2, every run records the exact
    thread ids of its passes in `pass_threads_json`. That record is
    authoritative over any clock comparison -- so:

      * TIER 1 (exact): every thread id named in a populated
        `pass_threads_json` is a pass thread, whatever its timestamp says
        and whether or not the run ever finished. Membership was recorded
        at run time; there is nothing to infer. COMPARED AS UUIDS, NOT AS
        STRINGS -- the two sides are spelt differently and `_as_uuid_key`
        below is where they are made one thing (batch 154).
      * TIER 2 (window): only runs whose `pass_threads_json` is absent,
        NULL, empty, or unusable fall back to the time-window heuristic --
        "created between started_at and finished_at". That set is the
        pre-T2 population, WHICH CANNOT GROW: a run recorded after T2
        always names its own passes, so its window is never consulted and
        a chat thread another session creates during it is safe (#82's
        headline hazard).

    CORRUPTED JSON FALLS BACK, LOUDLY. An unparseable `pass_threads_json`
    puts THAT run in the window tier rather than crashing the launch --
    the under-classification direction, which this docstring already
    prefers -- and warns naming the run, because silently ignoring data
    the writer did write is how the corruption spreads unnoticed.

    A RUN WITH finished_at IS NULL GETS ONLY TIER 1. The window needs a
    closing bound: #22's abandoned-generator case deliberately leaves
    status='running', so an open window would swallow every thread created
    since -- including real conversations. Tier 1 needs no bound (exact
    ids), so an abandoned run's recorded passes ARE relabelled.
    Under-classifying leaves a straggler in the picker; over-classifying
    HIDES A REAL CONVERSATION, and only one of those is recoverable by the
    user.

    IDEMPOTENT BY CONSTRUCTION. It only ever moves rows still 'chat', so
    running it at every launch is a no-op after the first -- and a database
    last opened by an older build still gets classified, both for its
    pre-T2 rows (window tier) and its post-T2 rows (whose ids were recorded
    all along).

    Raw SQL over a DBAPI connection (`engine.raw_connection()` in
    production, stdlib `sqlite3.connect(...)` in tests), the same seam
    database.ensure_columns() uses and for the same reason: the suite's
    fake `sqlmodel` cannot execute DDL, and a seam that only works in
    production is not a seam. Does NOT close the connection -- the caller
    owns its lifetime. Computation happens in Python (fetch runs once,
    fetch chat rows once, one bounded UPDATE per chunk) so the two tiers'
    conditions are ordinary code a mutation can target, not a correlated
    subquery whose bounds the suite could only probe end-to-end.

    Threads a legacy compactor or subagent created are relabelled
    'research_pass' here if they happen to fall inside a PRE-T2 run's
    window, and left as 'chat' otherwise. Both acceptable: the first is
    hidden either way, and the second is under-classification.
    """
    cursor = connection.cursor()
    cursor.execute("PRAGMA table_info(conversationthread)")
    if not any(row[1] == "kind" for row in cursor.fetchall()):
        # No column yet, so nothing to classify. create_all/ensure_columns
        # run before this in production; a caller that skipped them gets a
        # no-op rather than "no such column".
        return 0
    cursor.execute("PRAGMA table_info(pipelinerunrecord)")
    run_columns = {row[1] for row in cursor.fetchall()}
    if not run_columns:
        # A database that has never run research. Nothing to classify, and
        # neither query below would find its table.
        return 0
    has_recorded = "pass_threads_json" in run_columns

    # ---- Fetch the runs once, and sort each into a tier -------------------
    cursor.execute(
        "SELECT id, started_at, finished_at"
        + (", pass_threads_json" if has_recorded else "")
        + " FROM pipelinerunrecord")
    run_rows = cursor.fetchall()

    exact_ids = set()       # tier 1: named in some run's pass_threads_json
    window_runs = []        # tier 2: (started_at, finished_at) pairs
    for row in run_rows:
        run_id, started_at, finished_at = row[0], row[1], row[2]
        raw = row[3] if has_recorded else None
        usable, corrupted = False, False
        if raw:
            try:
                entries = json.loads(raw)
            except ValueError:
                corrupted = True
            else:
                if not isinstance(entries, list):
                    corrupted = True
                else:
                    # T2's shape: [{"pass": ..., "thread_id": ...}]. Entries
                    # without a usable thread_id contribute nothing either
                    # way; an entry list that is merely EMPTY is the
                    # legitimate pre-T2 shape, i.e. window tier.
                    for entry in entries:
                        if (isinstance(entry, dict)
                                and isinstance(entry.get("thread_id"), str)):
                            # POPULATED is what puts this run in tier 1,
                            # whatever its ids turn out to parse as. An id
                            # this function cannot read contributes no
                            # membership, but it must not drop the run to
                            # the window either: that would consult a
                            # modern run's clock and hide the concurrent
                            # chat thread #82's headline is about.
                            usable = True
                            key = _as_uuid_key(entry["thread_id"])
                            if key is not None:
                                exact_ids.add(key)
        # raw None/"" (or a missing column) falls through with usable=False:
        # the legitimate pre-T2 shape, i.e. window tier -- not corruption.
        if corrupted:
            # #82, owner decision B3: fall back for THIS run, and say so --
            # data the writer did write must not vanish without a trace.
            logger.warning(
                "Classify pass threads: run %s has unparseable "
                "pass_threads_json (%r); using its time window instead.",
                run_id, raw[:80] if isinstance(raw, str) else raw)
        if not usable:
            # Window tier -- but only a CLOSED window. The intent guard
            # against a future edit "kindly" treating NULL finished_at as
            # open-ended lives here, in ordinary code, where removing it
            # turns a test red (it never could under the old correlated
            # subquery: SQL's x <= NULL was already not true).
            if started_at is not None and finished_at is not None:
                window_runs.append((started_at, finished_at))

    # ---- Fetch the still-chat rows once ------------------------------------
    cursor.execute(
        "SELECT id, created_at FROM conversationthread WHERE kind = ?",
        (THREAD_KIND_CHAT,))
    chat_rows = cursor.fetchall()

    to_relabel = []
    for thread_id, created_at in chat_rows:
        # `exact_ids` holds hex, which is the spelling this column is in.
        # ONE normalisation, on the recorded side, and the assumption on
        # this side is PINNED rather than branched on -- see _as_uuid_key.
        if thread_id in exact_ids:
            to_relabel.append(thread_id)
        elif created_at is not None and any(
                start <= created_at <= finish for start, finish in window_runs):
            to_relabel.append(thread_id)

    relabelled = 0
    # Chunked: SQLite's host-parameter ceiling is finite, and a long-lived
    # database can carry thousands of pass threads.
    for offset in range(0, len(to_relabel), 500):
        chunk = to_relabel[offset:offset + 500]
        placeholders = ",".join("?" * len(chunk))
        cursor.execute(
            f"UPDATE conversationthread SET kind = ? "
            f" WHERE kind = ? AND id IN ({placeholders})",
            (THREAD_KIND_RESEARCH_PASS, THREAD_KIND_CHAT, *chunk))
        relabelled += cursor.rowcount if cursor.rowcount > 0 else 0
    connection.commit()
    if relabelled:
        logger.info(
            "Classified %d pre-\u00a727 thread(s) as research passes; they no "
            "longer appear in the thread picker.", relabelled)
    return relabelled
