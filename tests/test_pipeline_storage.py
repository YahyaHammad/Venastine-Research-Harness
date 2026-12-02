"""
test_pipeline_storage.py

ROADMAP §5: unit tests for the create_pipeline_run / update_pipeline_run
/ load_pipeline_run trio in core/reasoning/pipeline_storage.py.

These tests run against the upgraded fake sqlmodel in conftest.py
(construction + in-memory CRUD) -- no real sqlite needed.

The tests:

  1. create_pipeline_run() returns a UUID and persists a 'running' row
     whose user_query matches and whose six data columns sit at their
     empty defaults ([] / [] / [] / [] / [] / "").
  2. update_pipeline_run(run_id, run, status='complete') flips the row's
     status, sets finished_at, and serializes claims / trace /
     coverage_gaps / final_report into their SEPARATE columns (matching
     the MessageLog separate-typed-columns convention, not one blob).
  3. update_pipeline_run() with a nonexistent run_id raises ValueError
     with a clear message (catches forgetting create_pipeline_run first,
     or a deleted record).
  4. When update_pipeline_run ITSELF raises inside the orchestrator's
     except block, the ORIGINAL pipeline exception still propagates (not
     the persistence error), and the persistence failure is logged at
     ERROR with the offending run_id named in the message.
  5. load_pipeline_run() round-trips all 11 fields (id, user_query,
     status, started_at, finished_at, claims, trace, coverage_gaps,
     pass_threads, candidates, final_report) through create -> update ->
     load, and asserts the KEY SET -- see test 8.
  6. load_pipeline_run() with a nonexistent run_id raises ValueError
     (matching update_pipeline_run's convention).
  7. load_pipeline_run() on a just-created 'running' record (no update
     yet) returns the empty defaults and finished_at=None.
  8. ARCHITECTURE's documented record shape IS the shape load_pipeline_run
     returns -- the relation gate, after T2 and E13 each grew the record
     by a column and left every enumeration written about it behind.
"""

import json
import logging
import re
from datetime import datetime
from uuid import UUID, uuid4

import pytest

from core.reasoning.base import Claim, PipelineRun
from core.reasoning.pipeline_storage import (
    PipelineRunRecord,
    create_pipeline_run,
    load_pipeline_run,
    update_pipeline_run,
)
from tests.conftest import run_pipeline

# ---------------------------------------------------------------------------
# ---- Helper ---------------------------------------------------------------
# ---------------------------------------------------------------------------

def _make_sample_run(user_query="test query") -> PipelineRun:
    """Builds a PipelineRun with one claim so the serialized columns have
    non-trivial content (a dataclass list, a dict, plain fields)."""
    run = PipelineRun(user_query=user_query)
    run.plan = {"key_entities_or_subjects": ["x"], "outline": ["a"]}
    run.raw_response = "A synthetic response."
    run.claims.append(
        Claim(id="C1", text="A claim.", type="factual", entities=["A"])
    )
    run.log("Trace line 1.")
    run.log("Trace line 2.")
    return run


def _fetch_record(run_id: UUID) -> PipelineRunRecord:
    """Retrieves a row through the same Session engine the production
    code uses (reaching through the fake sqlmodel's in-memory store)."""
    from sqlmodel import Session

    from database import engine
    with Session(engine) as session:
        return session.get(PipelineRunRecord, run_id)


# ===========================================================================
# ---- Test 1: create_pipeline_run -----------------------------------------
# ===========================================================================

def test_create_pipeline_run_returns_uuid_and_persists_running_row():
    """create_pipeline_run() must return a UUID, persist a row with
    status='running' and the given user_query, and leave the four data
    columns at their empty defaults and finished_at at None (nothing has
    been written yet at creation)."""
    run_id = create_pipeline_run("what is the meaning of life?")

    assert isinstance(run_id, UUID)

    record = _fetch_record(run_id)
    assert record is not None, "create_pipeline_run should persist a row"
    assert record.user_query == "what is the meaning of life?"
    assert record.status == "running"
    # Separate-column defaults (NOT one snapshot blob).
    assert record.claims_json == "[]"
    assert record.trace_json == "[]"
    assert record.coverage_gaps_json == "[]"
    assert record.candidates_json == "[]"
    assert record.final_report == ""
    assert record.finished_at is None


# ===========================================================================
# ---- Test 2: update_pipeline_run on success -------------------------------
# ===========================================================================

def test_update_pipeline_run_on_complete_marks_complete_and_stores_columns():
    """A successful update_pipeline_run(run_id, run, status='complete')
    must set status='complete', set finished_at to a non-None datetime,
    and serialize the run into the FOUR separate columns.

    Each column round-trips independently through json.loads (final_report
    is plain text, not JSON) -- a serialization problem in one field must
    not corrupt the others, which is the whole reason this is separate
    columns rather than one blob."""
    run_id = create_pipeline_run("synthesis query")
    run = _make_sample_run("synthesis query")
    run.coverage_gaps = [{"gap": "missing X", "tier": "UNVERIFIED_COVERAGE"}]
    # Pretend the pipeline finished and populated the report.
    run.final_report = "A synthetic final report."

    update_pipeline_run(run_id, run, status="complete")

    record = _fetch_record(run_id)
    assert record is not None
    assert record.status == "complete"
    assert record.finished_at is not None
    assert isinstance(record.finished_at, datetime)

    # claims_json: list[Claim] -> list[dict] (one dict per claim, via vars()).
    claims = json.loads(record.claims_json)
    assert isinstance(claims, list)
    assert len(claims) == 1
    claim_dict = claims[0]
    assert claim_dict["id"] == "C1"
    assert claim_dict["text"] == "A claim."
    assert claim_dict["type"] == "factual"
    assert claim_dict["entities"] == ["A"]

    # trace_json: list of strings preserved in order.
    assert json.loads(record.trace_json) == ["Trace line 1.", "Trace line 2."]

    # coverage_gaps_json: list of gap dicts.
    gaps = json.loads(record.coverage_gaps_json)
    assert gaps == [{"gap": "missing X", "tier": "UNVERIFIED_COVERAGE"}]

    # final_report: plain text, NOT JSON-encoded.
    assert record.final_report == "A synthetic final report."


# ===========================================================================
# ---- Test 3: update_pipeline_run with nonexistent run_id raises ----------
# ===========================================================================

def test_update_pipeline_run_with_unknown_run_id_raises_value_error():
    """update_pipeline_run(bogus_uuid, ...) should raise ValueError with
    a clear message -- the bug it catches is someone forgetting to
    create_pipeline_run first, or the record being deleted out from
    under the pipeline."""
    bogus = uuid4()
    run = _make_sample_run("lost query")

    with pytest.raises(ValueError, match="No pipeline run found with id"):
        update_pipeline_run(bogus, run, status="failed")

    # Sanity: a valid run_id should still work for the same call,
    # confirming the ValueError is about the unknown id specifically,
    # not a generic failure.
    valid = create_pipeline_run("real query")
    update_pipeline_run(valid, run, status="failed")  # should not raise


# ===========================================================================
# ---- Test 4: inner storage failure preserves the original exception ------
# ===========================================================================

def test_inner_storage_failure_propagates_original_exception_and_logs_run_id(mocker, caplog):
    """If update_pipeline_run ITSELF raises while the orchestrator is
    already inside its except block (DB locked, disk full, whatever), the
    ORIGINAL pipeline exception must still be the one that propagates --
    the secondary persistence failure must NOT mask it. The persistence
    failure is instead logged at ERROR, and the log message must name the
    offending run_id (a log line that doesn't say WHICH run failed isn't
    doing its job).

    Setup: make Pass 0 return malformed JSON on every attempt so the
    pipeline raises ValueError (the original error), and make
    update_pipeline_run raise unconditionally so the failure-path
    persistence write inside the except block also fails.
    """
    import core.reasoning.orchestrator as orch_mod
    from core.loop import RunAgentLoop
    from tests.conftest import make_model_response, pass_stream

    # A known run_id so we can assert it appears verbatim in the log line.
    known_run_id = uuid4()
    mocker.patch.object(orch_mod, "create_pipeline_run", return_value=known_run_id)

    # Pass 0 always returns malformed JSON -> _run_pass_with_json_retry
    # exhausts its retries and raises ValueError (the original error).
    def fake_run_dr_mode(*, pass_input, model, pass_id, provider_name="ANTHROPIC", **kwargs):
        resp = make_model_response(text="not valid json {{{")
        resp.thread_id = uuid4()
        return resp
    # The attempt and every corrective retry answer the same way: the
    # retries come through this entry point too since ROADMAP_v3 §99.
    mocker.patch.object(RunAgentLoop, "stream_deep_research_mode",
        side_effect=pass_stream(fake_run_dr_mode))

    # The failure-path write inside the orchestrator's except block
    # raises (the secondary error). ONLY that write: since §99 a failed
    # parse checkpoints the run before its retry (SR3), and a write that
    # failed there would end the pass first -- a different test.
    persist_error = RuntimeError("database is locked")

    def failing_write(run_id, run, status=None, **kwargs):
        if status == "failed":
            raise persist_error

    mocker.patch.object(orch_mod, "update_pipeline_run", side_effect=failing_write)

    with caplog.at_level(logging.ERROR, logger="core.reasoning.orchestrator"):
        with pytest.raises(ValueError, match="did not return valid JSON"):
            run_pipeline(
                user_query="test", model="claude-test", provider_name="ANTHROPIC",
            )

    # The secondary persistence failure was logged at ERROR ...
    error_records = [r for r in caplog.records if r.levelno == logging.ERROR]
    assert error_records, "Expected an ERROR log record for the failed persistence write"
    # ... and the message names the specific run that failed (not just
    # "some run"). Assert the known run_id appears verbatim.
    assert any(str(known_run_id) in r.getMessage() for r in error_records), (
        f"ERROR log message must name the failing run_id {known_run_id}; "
        f"got: {[r.getMessage() for r in error_records]}"
    )


# ===========================================================================
# ---- Tests 5-7: load_pipeline_run (ROADMAP §5 proper) ---------------------
# ===========================================================================

def test_load_pipeline_run_round_trips_all_fields():
    """create -> update (with claims, trace, gaps, report, pass
    threads, candidates) -> load must return all ELEVEN fields intact:
    id, user_query, status, started_at, finished_at, claims (list of raw
    dicts), trace (list of strings), coverage_gaps (list of dicts),
    pass_threads (§27's thread index), candidates (metadata per ensemble
    survivor), final_report (plain text).

    THE KEY SET IS ASSERTED, which BREAKING_CHANGES.md has said this test
    does since §5 and which it did not do until batch 154: every
    assertion below named one key, so a twelfth field was green and
    dropping `pass_threads` was green. The same sentence the candidates
    assertion already makes about `text` -- asserting the exact shape is
    what turns a silent change into a red test.

    Claims come back as raw dicts (the shape vars(c) produced at write
    time), NOT reconstructed Claim dataclass instances -- the read API
    is for inspection, not pipeline re-entry.

    The candidate entries round-trip WITHOUT their `text` key (#77/E13):
    the database carries metadata only, the full texts being artifacts
    and pass threads. A persisted body would be a third copy of every
    candidate response."""
    run_id = create_pipeline_run("round-trip query")
    run = _make_sample_run("round-trip query")
    run.coverage_gaps = [{"gap": "missing Y", "tier": "UNVERIFIED_COVERAGE"}]
    run.final_report = "A round-tripped report."
    run.candidates = [
        {"candidate": 1, "provider_name": "ANTHROPIC", "model": "claude-opus-5",
         "chars": 16, "text": "Candidate one's full response."},
        {"candidate": 2, "provider_name": "GOOGLE", "model": "gemini-2.5-pro",
         "chars": 18, "text": "Candidate two's fuller response."},
    ]

    run.pass_threads = [
        {"pass": "Pass 1", "thread_id": "f1f0c3de-0000-4000-8000-00000000f00d"},
    ]

    update_pipeline_run(run_id, run, status="complete")
    loaded = load_pipeline_run(run_id)

    assert set(loaded) == {
        "id", "user_query", "status", "started_at", "finished_at",
        "claims", "trace", "coverage_gaps", "pass_threads", "candidates",
        "final_report", "resume", "usage", "settings_history",
    }, "the return shape changed; BREAKING_CHANGES.md:191 names this test"
    # ROADMAP_v3 §98 (RS2): only save_resume_point writes the point, so a
    # data checkpoint and a terminal status leave it empty.
    assert loaded["resume"] == {}
    assert loaded["id"] == run_id
    assert loaded["user_query"] == "round-trip query"
    assert loaded["status"] == "complete"
    assert isinstance(loaded["started_at"], datetime)
    assert isinstance(loaded["finished_at"], datetime)

    # claims: list of raw dicts, one per Claim, fields intact.
    assert isinstance(loaded["claims"], list)
    assert len(loaded["claims"]) == 1
    claim_dict = loaded["claims"][0]
    assert isinstance(claim_dict, dict)
    assert claim_dict["id"] == "C1"
    assert claim_dict["text"] == "A claim."
    assert claim_dict["type"] == "factual"
    assert claim_dict["entities"] == ["A"]

    # trace: list of strings, order preserved.
    assert loaded["trace"] == ["Trace line 1.", "Trace line 2."]

    # coverage_gaps: list of dicts.
    assert loaded["coverage_gaps"] == [{"gap": "missing Y", "tier": "UNVERIFIED_COVERAGE"}]

    # candidates: metadata per survivor, `text` stripped at the writer.
    # The strip is the contract, not an optimisation -- asserting the
    # exact key set is what turns "the database grew a copy of every
    # response" into a red test rather than a slow leak.
    assert loaded["candidates"] == [
        {"candidate": 1, "provider_name": "ANTHROPIC", "model": "claude-opus-5",
         "chars": 16},
        {"candidate": 2, "provider_name": "GOOGLE", "model": "gemini-2.5-pro",
         "chars": 18},
    ]

    # pass_threads: §27's index of which thread ran which pass, in the
    # DASHED spelling the producer writes -- which is not the spelling
    # the database stores a thread id in, and is why
    # classify_legacy_pass_threads normalises both sides (S09-01).
    assert loaded["pass_threads"] == [
        {"pass": "Pass 1", "thread_id": "f1f0c3de-0000-4000-8000-00000000f00d"},
    ]

    # final_report: plain text, not JSON-encoded.
    assert loaded["final_report"] == "A round-tripped report."


def test_load_pipeline_run_with_unknown_run_id_raises_value_error():
    """load_pipeline_run(bogus_uuid) must raise ValueError with a clear
    message -- matching update_pipeline_run's convention. A missing
    record is a real bug (wrong id, deleted row), not an expected path."""
    bogus = uuid4()

    with pytest.raises(ValueError, match="No pipeline run found with id"):
        load_pipeline_run(bogus)


def test_load_pipeline_run_returns_empty_defaults_for_running_record():
    """A just-created record (create_pipeline_run only, no
    update_pipeline_run yet) must load with status='running',
    finished_at=None, and the six data columns at their empty defaults
    ([] / [] / [] / [] / [] / ""). This is the state a hard-killed run
    sits in if the kill happens before the first per-pass checkpoint
    fires."""
    run_id = create_pipeline_run("fresh query")

    loaded = load_pipeline_run(run_id)

    assert loaded["id"] == run_id
    assert loaded["user_query"] == "fresh query"
    assert loaded["status"] == "running"
    assert isinstance(loaded["started_at"], datetime)
    assert loaded["finished_at"] is None
    assert loaded["claims"] == []
    assert loaded["trace"] == []
    assert loaded["coverage_gaps"] == []
    assert loaded["candidates"] == []
    assert loaded["final_report"] == ""


def test_load_pipeline_run_survives_a_legacy_null_candidates_column():
    """The reader's `or "[]"` guard on `candidates_json`, pinned against
    the fake, which can hold a NULL there.

    THIS SAID A MIGRATED ROW READS BACK NULL until #258, and it does not.
    ensure_columns adds the column NOT NULL DEFAULT '[]' -- E13 arrived
    after #26 -- so a row older than it reads '[]' and SQLite refuses a
    NULL outright, both measured on real SQLite in
    tests/test_storage_e2e.py. The guard is kept as the reader's own
    floor; this keeps it from being deleted as dead without a decision."""
    run_id = create_pipeline_run("pre-batch-19 query")
    record = _fetch_record(run_id)
    record.candidates_json = None
    from sqlmodel import Session

    from database import engine
    with Session(engine) as session:
        session.add(record)
        session.commit()

    loaded = load_pipeline_run(run_id)
    assert loaded["candidates"] == []


# ---------------------------------------------------------------------------
# ---- Fresh-database table creation (found during §16) ---------------------
# ---------------------------------------------------------------------------

def test_main_registers_every_table_before_creating_the_database():
    """A fresh database must get pipelinerunrecord, not just the two
    conversation tables.

    The defect this guards: SQLModel table classes register on
    SQLModel.metadata at MODULE IMPORT time, and create_db_and_tables()
    creates only what is registered when it runs. storage reached metadata
    by luck (main -> core.loop -> core.memory -> storage); pipeline_storage
    did not, because main.py imports the orchestrator lazily inside
    run_research() — after create_db_and_tables() has already run. So a
    fresh app.db had no pipelinerunrecord table and the first research run
    died on "no such table". It looked fine here only because an existing
    app.db already had it, and *.db is gitignored — a clone got nothing.

    Asserted against main.py's own import statements, parsed from source.
    Two weaker forms were tried first and both were wrong:

      - checking SQLModel.metadata fails, because the suite runs against
        the fake sqlmodel from the root conftest, whose metadata is not the
        real registry;
      - checking `"core.reasoning.pipeline_storage" in sys.modules` is
        VACUOUS — this very test file imports that module, so the
        assertion passes with main.py's import deleted. It was verified to
        pass against the broken code before being replaced.

    The AST check is the one that fails when the import is removed, which
    is the only property that makes this test worth having.
    """
    import ast
    import pathlib

    # Anchored on THIS file, not the process cwd. Running pytest from
    # anywhere but the repo root made the guard raise FileNotFoundError
    # instead of asserting -- an unrelated error in place of the check.
    repo_root = pathlib.Path(__file__).resolve().parents[1]
    tree = ast.parse((repo_root / "main.py").read_text(encoding="utf-8"))
    imported = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported.add(node.module)

    assert "storage" in imported, (
        "main.py must import storage for its table-registration side effect"
    )
    assert "core.reasoning.pipeline_storage" in imported, (
        "main.py must import core.reasoning.pipeline_storage for its table "
        "registration side effect; without it a fresh database has no "
        "pipelinerunrecord table and the first research run fails on "
        "'no such table'"
    )


def test_create_db_and_tables_refuses_to_create_an_empty_database(mocker):
    """The total-failure case fails loudly instead of silently creating
    nothing and surfacing as 'no such table' at the first write."""
    import database

    mocker.patch.object(database.SQLModel, "metadata", mocker.Mock(tables={}))
    with pytest.raises(RuntimeError, match="no table classes registered"):
        database.create_db_and_tables()


# ===========================================================================
# ---- #86 items 1-2: guards documented as load-bearing ---------------------
# ===========================================================================

def test_a_data_only_checkpoint_never_touches_a_terminal_status():
    """"#86 item 1. The `status is not None` guard exists for a caller
    that §5 proper has not built yet -- deferred per-pass checkpointing,
    which will write plain data snapshots WITHOUT a status. Defaulting
    status here would silently reset a 'complete'/'failed' record on
    exactly those updates; the docstring promises safe-by-construction,
    and this pins the promise against the day the caller arrives."""
    run_id = create_pipeline_run("guard query")
    run = _make_sample_run("guard query")

    update_pipeline_run(run_id, run, status="complete")
    finished_before = _fetch_record(run_id).finished_at

    update_pipeline_run(run_id, run)  # the future checkpointing call shape

    record = _fetch_record(run_id)
    assert record.status == "complete"
    assert record.finished_at == finished_before


def test_load_pipeline_run_survives_a_legacy_null_pass_threads_column():
    """#86 item 2 -- the sibling of the candidates_json pin above, and
    /claims <run id> reads this function.

    The guarded path is NOT live on every database that predates §27, as
    this said until #258: ensure_columns adds the column with DEFAULT
    '[]', so an older row reads '[]'. It is live for a NULL written by
    hand on a database first migrated between §27 and #26, where the
    column is nullable -- tests/test_storage_e2e.py builds that database
    and drives this guard on real SQLite."""
    run_id = create_pipeline_run("pre-§27 query")
    record = _fetch_record(run_id)
    record.pass_threads_json = None
    from sqlmodel import Session

    from database import engine
    with Session(engine) as session:
        session.add(record)
        session.commit()

    loaded = load_pipeline_run(run_id)
    assert loaded["pass_threads"] == []


# ---------------------------------------------------------------------------
# ---- The documented shape, against the real one (S09-04) ------------------
# ---------------------------------------------------------------------------

# Whitespace-tolerant between the names: ARCHITECTURE's 4.14 is one long
# line today and a later reflow must not silently empty this gate.
_DOCUMENTED_SHAPE = re.compile(
    r"plain dict with (\d+) fields:\s*((?:`[a-z_]+`(?:,\s*)?)+)\)")
_DOCUMENTED_COUNT = re.compile(r"returns an? (\d+)-field dict")


def test_the_documented_record_shape_matches_what_load_returns():
    """§4.14 and §9 of ARCHITECTURE.md both state the size of
    `load_pipeline_run`'s return dict, and §4.14 enumerates it. Both were
    stale by two: T2 added `pass_threads` and E13 added `candidates`, and
    neither batch found the sentences written about the thing it grew.

    A RELATION, not a pinned number. The gate reads the count and the
    names out of the prose and compares them to the keys the function
    actually returns, so a twelfth column cannot land without the
    sentence moving with it -- and so this test cannot be satisfied by
    editing it to agree with itself.

    Over the two sentences that have the relation, and no further: the
    past-tense accounts in DEVLOG and ROADMAP say "returns 9 fields"
    about a function that did, at the time they were written, and those
    are the record rather than the contract.
    """
    import pathlib

    architecture = (pathlib.Path(__file__).resolve().parents[1]
                    / "docs" / "ARCHITECTURE.md").read_text(encoding="utf-8")
    actual = sorted(load_pipeline_run(create_pipeline_run("shape query")))

    enumerated = _DOCUMENTED_SHAPE.findall(architecture)
    assert len(enumerated) == 1, (
        f"expected exactly one enumeration of load_pipeline_run's return "
        f"shape in ARCHITECTURE.md, found {len(enumerated)}")
    count, names = enumerated[0]
    documented = sorted(name.strip().strip("`") for name in names.split(","))
    assert documented == actual, (
        f"ARCHITECTURE.md §4.14 lists {documented}; load_pipeline_run "
        f"returns {actual}")
    assert int(count) == len(actual), (
        f"ARCHITECTURE.md §4.14 says {count} fields and lists "
        f"{len(documented)}")

    bare = _DOCUMENTED_COUNT.findall(architecture)
    assert bare, "ARCHITECTURE.md §9's 'returns an N-field dict' is gone"
    assert {int(n) for n in bare} == {len(actual)}, (
        f"ARCHITECTURE.md calls it a {sorted(set(bare))}-field dict; it "
        f"has {len(actual)} fields")
