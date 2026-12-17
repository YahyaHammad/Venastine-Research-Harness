"""
test_storage_e2e.py

Everything in this project that runs against REAL `storage.py` on a real
SQLite database, rather than against tests/conftest.py's FakeStorage.

ONE FILE, because there can be only one swap. The root conftest installs a
FAKE `sqlmodel` before collection; swapping it back out and importing
`storage` declares the table classes on the real `SQLModel.metadata`, and
doing that twice raises "Table 'conversationthread' is already defined". A
second module-scoped fixture elsewhere would hit exactly that. So new
real-storage tests belong HERE, using the fixture below.

  * ROADMAP_v2 §21a -- compaction run REPEATEDLY on one thread through the
    loop path, and the monotonic watermark invariant.
  * ROADMAP_v2 §21b -- durable memory scope filtering (AC6), which is a
    question about what SQL actually returns and so is worth asking of the
    real thing.

§21a: compaction run REPEATEDLY on one thread, through the loop path,
against real `storage.py` on a real SQLite database.

WHY THIS FILE EXISTS. §21a shipped with 849 green tests and a defect none
of them could see: turn counting was done over the DERIVED VIEW, where M8's
checkpoint summary is a `role: "user"` message that is not a turn. On an
uncompacted thread the view and the archive agree, so every test passed. On
the second automatic compaction the computed watermark went BACKWARDS and
the view grew instead of shrinking.

Nothing caught it because no test drove real memory against real storage
across more than one compaction:

  * test_memory_compaction.py compacts once, or calls save_checkpoint by hand
  * test_compaction.py's repeat test goes through the /compact path, where
    `current_turn_start` is None -- the exact argument that was wrong
  * test_loop_compaction.py asserts the VALUE passed, against a FakeMemory
    with no archive at all, so it cannot tell the two spaces apart

So this file asserts on the three properties that must hold every time
compaction runs, not on the arguments it was called with:

  1. the watermark advances
  2. the view shrinks
  3. the archive still returns everything (AC1)

REAL SQLITE, not FakeStorage. The project's own rule: a passing test against
the fake proves the fake and the code agree, not that either is right. The
root conftest installs a FAKE `sqlmodel` before collection, so the fixture
below swaps it back out, points `config.DB_PATH` at tmp_path, reloads
`database` and `storage`, and rebinds core.memory's storage symbols at the
reloaded module -- then puts all of it back.
"""

import ast
import contextlib
import json
import os
import pathlib
import site
import sqlite3
import subprocess  # nosec B404 - a second interpreter of this one, no shell
import sys
import threading
from datetime import UTC
from types import SimpleNamespace

import pytest

# AT MODULE LEVEL, and neither needs the swap: classify_legacy_pass_threads()
# takes a DBAPI connection (that is the seam) and _record_pass_thread() is
# a pure function over a list, so they bind against the root conftest's FAKE
# sqlmodel like every other test module's imports do. The pipeline-run API
# itself is a different matter -- it holds an engine -- and since #258
# `real_storage` swaps `core.reasoning.pipeline_storage` with the rest; a
# test reaches the real module through `_real_pipeline_storage()`.
from core.reasoning.orchestrator import _record_pass_thread
from core.reasoning.pipeline_storage import classify_legacy_pass_threads

# ---------------------------------------------------------------------------
# ---- Real sqlmodel, real sqlite --------------------------------------------
# ---------------------------------------------------------------------------

#: #258 added the last one. Until then the pipeline-run write and read API
#: had run only against the conftest's fake, NULL guards included -- the
#: shape S09-01 already paid for once in the same subsystem.
_SWAPPED = ("sqlmodel", "config", "database", "storage",
            "core.reasoning.pipeline_storage")


@pytest.fixture(scope="module")
def _schema_cache_is_put_back():
    """Batch 110. Asserts, AFTER `real_storage` has torn down, that the
    schema cache is the object this module started with.

    The ordering is the whole design and it is why `real_storage` requests
    this rather than the other way round: a fixture is finalised in reverse
    setup order, so being set up FIRST is what buys the last word. By the
    time this runs, the last test's function-scoped fixtures have restored
    their own "before" (which is the poisoned value -- see below) and
    `real_storage` has put the real one back.

    Nothing inside a module can otherwise watch its own module-scoped
    teardown, and the leak this guards is invisible from inside the module
    anyway: it costs the NEXT file in the process, not this one. The
    reproduction, for anyone who wants to see it fail rather than read
    about it, is `pytest tests/test_storage_e2e.py
    tests/test_config_edit.py` with the restore in `real_storage` removed
    -- four failures, none of them here.
    """
    import config_schema

    before = config_schema._cached
    yield
    assert config_schema._cached is before, (
        "real_storage left config_schema._cached holding a different "
        "document. It re-imports `config` under APP_DB_PATH, which runs "
        "`config_schema.load(force=True)` and refills the cache with a "
        "db_path in a tmp directory -- so every later test in this process "
        "compares config.yaml against a database that does not exist. "
        "`restore_config_schema_cache` in tests/conftest.py cannot catch "
        "this: it is function-scoped, so the 'before' it captures is taken "
        "AFTER this module's setup has already poisoned the value."
    )


@pytest.fixture(scope="module")
def _replay_is_put_back():
    """Batch 232. The same last word as `_schema_cache_is_put_back`, for
    `core.replay`, which binds `archive_history` at import.

    Two tests here used to `importlib.reload(core.replay)` to point it at
    the real database. Restoring `sys.modules` cannot undo a reload -- the
    module object is the same one, with a new function in it -- so every
    later test on the worker replayed threads out of this file's deleted
    database, through a fake storage that had the rows. MEASURED:
    `pytest tests/test_storage_e2e.py tests/test_cli_commands.py::TestCall`
    failed six tests, and a full run failed them whenever xdist happened to
    schedule the two files on one worker in that order.
    """
    import core.replay

    before = core.replay.archive_history
    yield
    assert core.replay.archive_history is before, (
        "core.replay still reads a storage module real_storage has torn "
        "down. Patch `core.replay.archive_history` with monkeypatch in the "
        "test that needs the real one; never reload the module.")


@pytest.fixture(scope="module")
def real_storage(tmp_path_factory, _schema_cache_is_put_back,
                 _replay_is_put_back):
    """`storage` and `database` running on real SQLModel against a
    throwaway database, with core.memory rebound to them.

    MODULE-scoped, and that is not a performance choice. Declaring a
    SQLModel table class registers it on `SQLModel.metadata`, so importing
    `storage` twice against the same real sqlmodel raises "Table
    'conversationthread' is already defined". Swapping once per module means
    the tables register exactly once; the tests below each work on their own
    thread, so sharing one database costs nothing.

    Modules are POPPED and re-imported rather than reloaded, for the same
    reason: `importlib.reload` re-executes the class bodies against metadata
    that already has them.

    Everything is restored afterwards, including a fresh import of the three
    modules against the fake -- otherwise every later test in the session
    gets a real engine pointed at a tmp_path that no longer exists. The root
    conftest's docstring claims per-test fixtures already do this swap; that
    claim was stale, and no test doing it is part of why the defect this
    file exists for survived.

    `config_schema._cached` IS PART OF "EVERYTHING", and until batch 110 it
    was the one thing left out. Re-importing `config` runs
    `config_schema.load(force=True)` -- deliberately, and `config.py`'s own
    comment names this fixture as the reason -- so the schema's cache comes
    back holding `db_path = <tmp>/e2e.db`. `config_schema` is not in
    `_SWAPPED` and cannot be, so restoring `sys.modules` puts the old
    `config` module object back without re-reading anything, and the cache
    keeps the throwaway path for the rest of the process.

    MEASURED, not hypothetical, and not an xdist problem:
    `pytest tests/test_storage_e2e.py tests/test_config_edit.py` failed FOUR
    tests before this line existed -- including
    `TestTheLoaderCacheDoesNotLeakBetweenTests`, which exists to catch
    exactly this, and `test_the_shipped_file_is_untouched`, whose message
    accuses the run of writing the real `config.yaml` when nothing had. The
    full suite passed only because collection is alphabetical and
    `test_config_edit` sorts before `test_storage_e2e` -- the same sentence
    `restore_config_schema_cache` in `tests/conftest.py` already uses about
    a different pair, which is why that fixture cannot help here: it is
    function-scoped, so it captures its "before" AFTER this module-scoped
    setup has already run, and faithfully restores the poisoned value.
    """
    import config_schema
    import core.memory as memory_mod
    from tests.conftest import MEMORY_STORAGE_SYMBOLS

    saved_modules = {name: sys.modules.get(name) for name in _SWAPPED}
    saved_db_path = os.environ.get("APP_DB_PATH")
    saved_schema_cache = config_schema._cached
    saved_symbols = {name: getattr(memory_mod, name)
                     for name in MEMORY_STORAGE_SYMBOLS}

    for name in _SWAPPED:
        sys.modules.pop(name, None)
    os.environ["APP_DB_PATH"] = str(tmp_path_factory.mktemp("e2e") / "e2e.db")

    # All three BEFORE create_db_and_tables(): a table registers when its
    # module is imported, and that call builds only what is registered --
    # which since #258 includes the pipeline-run table.
    import core.reasoning.pipeline_storage  # noqa: F401
    import database
    import storage
    database.create_db_and_tables()

    # core.memory bound its storage functions at import, against the fake.
    # Rebind every one -- the same list the fake installer uses, so adding a
    # storage import to core/memory.py cannot leave this behind.
    for name in MEMORY_STORAGE_SYMBOLS:
        setattr(memory_mod, name, getattr(storage, name))

    yield storage

    for name, module in saved_modules.items():
        if module is None:
            sys.modules.pop(name, None)
        else:
            sys.modules[name] = module
        # A DOTTED module is also an attribute of its package, and the
        # import above rebound `core.reasoning.pipeline_storage` to the
        # real one. `from core.reasoning import pipeline_storage` reads
        # that attribute before sys.modules, so restoring the dict alone
        # would hand the next test file a module bound to a deleted
        # database.
        package, _, leaf = name.rpartition(".")
        if package in sys.modules:
            if module is None:
                sys.modules[package].__dict__.pop(leaf, None)
            else:
                setattr(sys.modules[package], leaf, module)
    if saved_db_path is None:
        os.environ.pop("APP_DB_PATH", None)
    else:
        os.environ["APP_DB_PATH"] = saved_db_path
    # Beside the variable it was derived from, because they are one fact:
    # the cache was re-read under that variable and has to go back with it.
    config_schema._cached = saved_schema_cache
    for name, value in saved_symbols.items():
        setattr(memory_mod, name, value)


def test_this_file_declares_no_test_class():
    """Batch 110. "One file, because there can be only one swap" -- and
    under `--dist loadscope` that sentence also means ONE GROUP.

    loadscope groups a test by its CLASS where it has one and by its MODULE
    where it does not. So a `Test*` class in this file is a SECOND group,
    asking for a second `real_storage`, and pytest tears a module-scoped
    fixture down when the worker leaves the module -- so the second setup
    re-imports `storage` against a `SQLModel.metadata` that already has the
    tables and raises `Table 'conversationthread' is already defined`,
    which is exactly what this module's docstring has always predicted.

    FOUND BY MEASURING, and it is a scheduling LOTTERY rather than a
    deterministic break, which is the worst shape for something to be left
    as a comment: five full runs at `-n auto` (11 workers) put the two
    groups on different workers and were green, and a run at `-n logical`
    (16) put both on gw6 and errored the pair. `TestConcurrentWriters` was
    flattened to module level for this reason; the tests are unchanged.
    """
    import ast

    with open(__file__, encoding="utf-8") as handle:
        tree = ast.parse(handle.read())

    classes = [node.name for node in tree.body
               if isinstance(node, ast.ClassDef)
               and node.name.startswith("Test")]

    assert not classes, (
        f"{classes} would be collected as separate --dist loadscope "
        f"group(s), each wanting its own `real_storage`. Two of them on "
        f"one worker raises \"Table 'conversationthread' is already "
        f"defined\". Write the tests at module level; the helper classes "
        f"in this file are fine because pytest collects `Test*` only."
    )


#: The scopes that outlive a single test, and so outlive nothing a loadscope
#: group guarantees. "function" is the default and is the safe one.
_LONG_SCOPES = ("module", "session", "class", "package")


def _long_scoped_fixtures(tree) -> list:
    """The names in `tree` decorated as a fixture of more than one test.

    Reads the DECORATOR rather than grepping `scope="module"`, so
    `@pytest.fixture(autouse=True, scope="session")` is found and a string
    in a docstring is not. A positional scope is not a form pytest accepts,
    so there is no positional case to handle.
    """
    found = []
    for node in ast.walk(tree):
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        for decorator in node.decorator_list:
            if not isinstance(decorator, ast.Call):
                continue
            target = decorator.func
            name = getattr(target, "attr", None) or getattr(target, "id", None)
            if name != "fixture":
                continue
            for keyword in decorator.keywords:
                if (keyword.arg == "scope"
                        and isinstance(keyword.value, ast.Constant)
                        and keyword.value.value in _LONG_SCOPES):
                    found.append(f"{node.name} (scope={keyword.value.value})")
    return found


def test_every_file_with_a_module_scoped_fixture_declares_no_test_class():
    """The rule above, for every file in the suite rather than this one.

    THE GENERAL FORM, BECAUSE THE COUNT COULD NOT BE KEPT TRUE (batch 151,
    S19-01). Four sentences in this tree said `real_storage` was the
    suite's only non-function-scoped fixture, which stopped being true in
    batch 110 when `_schema_cache_is_put_back` arrived beside it; batch 128
    corrected two of six copies and missed four, because it grepped the
    SENTENCE and the four phrase it differently. A reader who adds a third
    such fixture and greps for whether that is allowed should get the rule,
    and the rule should be enforced for the file they are writing -- not
    for the one that happened to have the fixtures in 2026.

    `AGENTS.md` states the rule and this is its mechanism:
    "If you add a module- or session-scoped fixture, its file must hold no
    test class."

    The domain is asserted in both directions, which is S19-04's finding in
    this same batch: a walk that finds no files and a walk that finds no
    fixtures both pass an `assert not offenders` while checking nothing.
    """
    tests_dir = pathlib.Path(__file__).resolve().parent
    paths = sorted(tests_dir.glob("test_*.py"))
    assert len(paths) > 20, (
        f"the scan found {len(paths)} test modules under {tests_dir}, so it "
        f"is looking in the wrong place and would pass whatever this suite "
        f"contains")

    owners, offenders = {}, {}
    for path in paths:
        tree = ast.parse(path.read_text(encoding="utf-8"))
        fixtures = _long_scoped_fixtures(tree)
        if not fixtures:
            continue
        owners[path.name] = fixtures
        classes = [node.name for node in tree.body
                   if isinstance(node, ast.ClassDef)
                   and node.name.startswith("Test")]
        if classes:
            offenders[path.name] = (fixtures, classes)

    assert owners, (
        "no file in the suite declares a module- or session-scoped fixture, "
        "which has not been true since batch 110 -- the decorator shape "
        "changed and this gate is now checking nothing")

    assert not offenders, (
        f"these files hold a fixture that outlives one test AND a `Test*` "
        f"class, so --dist loadscope makes the class a second group and a "
        f"worker that takes both sets the fixture up twice: {offenders}. "
        f"Write those tests at module level, as this file does, or move "
        f"the fixture to a conftest. The failure is a scheduling LOTTERY "
        f"rather than a certainty, which is why it is checked here instead "
        f"of being left to a run that puts the two groups on one worker.")


class _Resp:
    def __init__(self, text="", tool_calls=()):
        self.text = text
        self.tool_calls = list(tool_calls)


class _ToolCall:
    """The three attributes add_assistant_message reads off a ModelResponse's
    tool calls before persisting them in the neutral shape."""
    def __init__(self, id, name, input):
        self.id = id
        self.name = name
        self.input = input


@pytest.fixture
def compactor(mocker, real_harness_tier):
    """The compactor agent, stubbed at the model call. Returns a short
    summary and counts how many times it ran."""
    from core import config_loader
    config_loader.initialize(str(real_harness_tier))

    calls = []

    def _summarize(**kwargs):
        calls.append(kwargs)
        return _Response(f"Summary #{len(calls)}.")

    mocker.patch("core.loop.RunAgentLoop.run_agent_conversation",
                 side_effect=_summarize)
    mocker.patch("core.loop.RunAgentLoop.continue_conversation",
                 side_effect=_summarize)
    yield calls
    config_loader.reset()


class _Response:
    def __init__(self, text):
        self.text = text
        self.thread_id = "compactor-thread"


OVERRIDES = {"keep_recent_turns": 2, "keep_recent_tokens": 1,
             "trigger_tokens": 1000, "warning_margin_tokens": 100}


def _add_turns(memory, count, tag):
    for index in range(count):
        memory.add_user_message(f"{tag} question {index} " + "x" * 200)
        memory.add_assistant_message(_Resp(f"{tag} answer {index} " + "x" * 200))


# ---------------------------------------------------------------------------
# ---- The repeated-compaction properties ------------------------------------
# ---------------------------------------------------------------------------

def test_compaction_makes_progress_every_time_it_runs(real_storage, compactor):
    """THE REGRESSION. Four compactions through the loop path, each with a
    `current_turn_start` supplied -- the argument the shipped code got wrong.

    ONE turn between rounds, deliberately. That is the production pattern:
    after a compaction the thread is still near the threshold, so the very
    next turn compacts again. Adding SEVERAL turns between rounds masks the
    defect entirely -- the archive then grows faster than the view-space
    floor shrinks and the watermark limps forward anyway, which is exactly
    how the first draft of this test passed against the broken code.

    Asserted on effects, not on arguments: the watermark advances every
    round and the view never grows.
    """
    from core import compaction
    from core.memory import ConversationMemory

    memory = ConversationMemory()
    _add_turns(memory, 6, "first")

    watermarks = []
    view_sizes = []
    for round_index in range(4):
        turn_start = memory.completed_turns()
        notice = compaction.compact(
            memory, "claude-sonnet-5", "ANTHROPIC",
            current_turn_start=turn_start, overrides=OVERRIDES)
        assert notice is not None, f"round {round_index} compacted nothing"

        checkpoint = real_storage.latest_checkpoint(memory.thread_id)
        rows = [r["id"] for r in real_storage._ordered_rows(memory.thread_id)]
        watermarks.append(rows.index(checkpoint["covers_up_to_message_id"]))
        view_sizes.append(len(memory.messages))

        _add_turns(memory, 1, f"round{round_index}")

    assert watermarks == sorted(watermarks) and len(set(watermarks)) == len(watermarks), (
        f"the watermark must advance every compaction; got {watermarks}")
    assert max(view_sizes) <= view_sizes[0], (
        f"the view must not grow across compactions; got {view_sizes}")

    archive = real_storage.archive_history(memory.thread_id)
    for round_index, size in enumerate(view_sizes):
        assert size < len(archive), (
            f"round {round_index} left a view of {size} against an archive "
            f"of {len(archive)} -- compaction did not reduce anything")


def test_a_pinned_pin_call_leaves_no_unanswered_tool_use_in_the_view(
        real_storage, compactor):
    """#88. The derived view has TWO span boundaries and only the checkpoint
    watermark is turn-aligned (M4). The pinned set is not, and cannot be:
    `pin` is dispatched from inside a turn, so the write order below is the
    only order a pin can have.

    Needs a REAL compaction, which is why it is in this file and not in
    test_memory_compaction.py: the two boundaries coincide until a
    checkpoint exists, so an uncompacted thread cannot show the defect.
    Nothing caught it because the M9 test pins an assistant row whose
    `tool_calls` is `[]` -- the one thing a pinned assistant row carries in
    production is the one thing that fixture leaves empty.
    """
    from core import compaction
    from core.memory import SUMMARY_PREFIX, ConversationMemory

    memory = ConversationMemory()
    _add_turns(memory, 3, "before")

    # The pin turn, in the loop's own write order.
    memory.add_user_message("keep this one " + "x" * 200)
    #   D20 -- the assistant turn is persisted BEFORE any branching, so the
    #   tool_use for `pin` itself is already on disk when the tool runs.
    memory.add_assistant_message(
        _Resp("Pinning that.", [_ToolCall("call-pin", "pin", {"last_n": 1})]))
    #   ...the tool runs, and pins the turn start plus everything that
    #   exists AT THAT MOMENT.
    pinned_rows = memory.pin_last(1)
    assert pinned_rows == 2, (
        f"expected the turn start and the assistant row to be pinned, and "
        f"the tool result not to exist yet; got {pinned_rows} rows")
    #   ...and only now is the answering row written, so it is never pinned.
    memory.add_tool_result("call-pin", {"result": "Pinned the last 1 turn(s)."})

    _add_turns(memory, 4, "after")

    notice = compaction.compact(
        memory, "claude-sonnet-5", "ANTHROPIC",
        current_turn_start=memory.completed_turns(), overrides=OVERRIDES)
    assert notice is not None, "nothing compacted -- the two boundaries never diverged"

    # Preconditions, asserted beside the claim they support: a real fold
    # happened, it covered the pinned turn, and the pinned assistant row is
    # actually in the view. Without the last one `called` would be empty and
    # the real assertion below would hold vacuously.
    view = memory.messages
    assert view[0]["content"].startswith(SUMMARY_PREFIX)
    row_ids = [r["id"] for r in real_storage._ordered_rows(memory.thread_id)]
    checkpoint = real_storage.latest_checkpoint(memory.thread_id)
    pin_row = next(i for i, r in enumerate(
        real_storage._ordered_rows(memory.thread_id))
        if r["role"] == "assistant" and "call-pin" in r["content"])
    assert row_ids.index(checkpoint["covers_up_to_message_id"]) > pin_row, (
        "the watermark did not pass the pinned turn, so this thread cannot "
        "show the defect")

    called = {call["id"] for m in view if m["role"] == "assistant"
              for call in m.get("tool_calls", [])}
    assert "call-pin" in called, "the pinned assistant row is not in the view"

    answered = {m["tool_call_id"] for m in view if m["role"] == "tool"}
    assert not (called - answered), (
        f"unanswered tool_use in the view: {called - answered}. A "
        f"tool_result with no preceding tool_use is an HTTP 400 on "
        f"Anthropic, on a thread that was working a moment ago."
    )


def test_the_archive_survives_three_compactions_intact(real_storage, compactor):
    """AC1 against a real database. Compaction adds CompactionCheckpoint
    rows and never edits MessageLog, however many times it has run."""
    from core import compaction
    from core.memory import ConversationMemory

    memory = ConversationMemory()
    _add_turns(memory, 6, "first")
    expected = real_storage.archive_history(memory.thread_id)

    for _ in range(3):
        compaction.compact(
            memory, "claude-sonnet-5", "ANTHROPIC",
            current_turn_start=memory.completed_turns(), overrides=OVERRIDES)
        _add_turns(memory, 3, "more")

    assert real_storage.archive_history(memory.thread_id)[:len(expected)] == expected


def test_a_resumed_thread_sees_the_same_view_the_run_left(real_storage, compactor):
    """The derived view is a computation over the archive, so reopening the
    thread in a fresh ConversationMemory must reproduce it exactly. If it
    does not, the in-run view and the persisted state disagree and a resume
    silently changes what the model can see."""
    from core import compaction
    from core.memory import ConversationMemory

    memory = ConversationMemory()
    _add_turns(memory, 6, "first")
    compaction.compact(
        memory, "claude-sonnet-5", "ANTHROPIC",
        current_turn_start=memory.completed_turns(), overrides=OVERRIDES)

    resumed = ConversationMemory(thread_id=memory.thread_id)

    assert resumed.messages == memory.messages


def test_a_pinned_turn_survives_every_compaction(real_storage, compactor):
    """M9/AC2 across repeats. A pin is a promise that outlives one
    compaction, and the pinned rows fall further behind the watermark each
    round -- which is exactly when a single-watermark design loses them."""
    from core import compaction
    from core.memory import ConversationMemory

    memory = ConversationMemory()
    _add_turns(memory, 6, "first")
    rows = real_storage._ordered_rows(memory.thread_id)
    real_storage.set_pinned([rows[1]["id"]])
    pinned_text = "first answer 0"

    for _ in range(3):
        compaction.compact(
            memory, "claude-sonnet-5", "ANTHROPIC",
            current_turn_start=memory.completed_turns(), overrides=OVERRIDES)
        _add_turns(memory, 3, "more")

    assert any(pinned_text in str(m.get("text", "")) for m in memory.messages), (
        "the pinned message was lost after repeated compaction")


def test_the_migration_runs_against_a_real_database(real_storage):
    """database.ensure_columns() end to end -- test_schema_migration.py
    drives it against raw sqlite3 with hand-built declarations, so this is
    the only place the REAL _declared_columns() output meets a real
    database. `pinned` is the column §21a added."""
    import database

    connection = database.engine.raw_connection()
    try:
        cursor = connection.cursor()
        cursor.execute("PRAGMA table_info(messagelog)")
        columns = {row[1] for row in cursor.fetchall()}
    finally:
        connection.close()

    assert "pinned" in columns
    # Batch 91. The failure column, added to existing databases the same way.
    assert "error" in columns
    # ROADMAP_v3 §49 (SS5). The harness-written mark, the same way again.
    assert "harness" in columns
    assert database.ensure_columns(
        database.engine.raw_connection(), database._declared_columns()) == []


def test_a_harness_row_survives_a_write_and_a_read(real_storage):
    """ROADMAP_v3 §49 (SS5), on real SQLite, because the claim is about a
    COLUMN. A background session's result reaches the model as a user-role
    row the HARNESS wrote: it must come back marked, carry no tool_call_id
    (pinned_through reads one as an answered call), resume into the same
    shape a live memory holds, and count as a turn -- it starts one."""
    import storage
    from core.memory import ConversationMemory, append_harness_row

    wake = {"kind": "session_wake",
            "sessions": [{"id": "s1", "call_id": "call_9", "shape": "exited"}]}
    killed = {"kind": "session_killed_at_quit",
              "sessions": [{"id": "s2", "call_id": "call_10",
                            "shape": "killed"}]}
    memory = ConversationMemory()
    memory.add_user_message("run the suite in the background")
    memory.add_harness_message("[harness] s1 exited with code 0.", wake)
    append_harness_row(memory.thread_id, "[harness] s2 was killed at quit.",
                       killed)

    history = storage.archive_history(memory.thread_id)
    assert history == [
        {"role": "user", "content": "run the suite in the background"},
        {"role": "user", "content": "[harness] s1 exited with code 0.",
         "harness": wake},
        {"role": "user", "content": "[harness] s2 was killed at quit.",
         "harness": killed},
    ]
    resumed = ConversationMemory(thread_id=memory.thread_id)
    assert resumed.messages == history
    assert resumed.completed_turns() == 2


def test_a_failed_run_is_recorded_on_the_user_row_that_started_it(
        real_storage):
    """Batch 91, on real SQLite: the claim is about a COLUMN, which is what
    this file is for.

    The NEWEST user row, because every entry point writes the message that
    starts a run before the loop begins. Present in the neutral shape only
    on that row, so every other message reconstructs exactly as it did --
    and a resumed memory carries it the way a live one does."""
    import storage
    from core.memory import ConversationMemory

    failure = "APIError: The service is temporarily unavailable."
    memory = ConversationMemory()
    memory.add_user_message("first")
    memory.add_user_message("second")
    memory.mark_turn_failed(failure)

    history = storage.archive_history(memory.thread_id)
    assert history == [
        {"role": "user", "content": "first"},
        {"role": "user", "content": "second", "error": failure},
    ]
    assert memory.messages[-1]["error"] == failure
    resumed = ConversationMemory(thread_id=memory.thread_id)
    assert resumed.messages == history


def test_marking_a_thread_with_no_user_row_changes_nothing(real_storage):
    from uuid import uuid4

    import storage

    assert storage.mark_turn_failed(uuid4(), "x") is False


def test_an_ask_inside_a_turn_opens_no_turn(real_storage):
    """ROADMAP_v3 §95 (RO3), on real SQLite, where the harness record is the
    JSON text its column holds rather than the fake's dict. The loop's ask
    is a user row INSIDE a turn: the turn list skips it, so completed_turns
    stays where the turn began, and a failure lands on the request that
    started the run, not on the ask."""
    import storage
    from core.memory import ConversationMemory

    ask = {"kind": "reasoning_only", "mid_turn": True}
    memory = ConversationMemory()
    memory.add_user_message("first")
    memory.add_user_message("second")
    memory.add_harness_message("[harness] ask", ask)
    rows = storage._ordered_rows(memory.thread_id)

    assert storage.turn_start_ids(memory.thread_id) == [rows[0]["id"],
                                                        rows[1]["id"]]
    assert memory.completed_turns() == 1

    memory.mark_turn_failed("boom")
    history = storage.archive_history(memory.thread_id)
    assert history == [
        {"role": "user", "content": "first"},
        {"role": "user", "content": "second", "error": "boom"},
        {"role": "user", "content": "[harness] ask", "harness": ask},
    ]
    assert ConversationMemory(thread_id=memory.thread_id).messages == history


def test_a_migrated_column_matches_the_fresh_schema_exactly(real_storage,
                                                            tmp_path):
    """#26's acceptance criterion: a column added by ensure_columns() on a
    database that predates it must carry the same TYPE, NOT NULL flag and
    pk flag as what create_all builds on a fresh one -- the flags that
    change what the schema permits. Compared directly, so future drift
    between the two paths fails here rather than surfacing as a subtly
    laxer schema on exactly the databases running longest.

    One deliberate residual difference: the migrated column carries a
    DEFAULT literal and the fresh one does not. That is not drift -- ALTER
    TABLE cannot backfill existing rows without a DEFAULT, while
    create_all needs none because the ORM supplies every value on INSERT.
    Both sides read the same value everywhere; only raw-SQL inserts into a
    migrated database would see the fill."""
    import sqlite3

    import database

    def _flags(conn):
        for row in conn.execute("PRAGMA table_info(messagelog)"):
            if row[1] == "pinned":
                # (type, notnull, pk) -- deliberately excluding dflt_value.
                return row[2], row[3], row[5]
        raise AssertionError("no pinned column on one side")

    real_conn = database.engine.raw_connection()
    try:
        fresh_flags = _flags(real_conn)
    finally:
        real_conn.close()

    assert fresh_flags[1] == 1, (
        "the model declares pinned non-Optional; if this fails the "
        "reference itself moved")

    legacy = sqlite3.connect(tmp_path / "legacy.db")
    try:
        legacy.execute(
            "CREATE TABLE messagelog ("
            " id VARCHAR PRIMARY KEY, thread_id VARCHAR, role VARCHAR,"
            " content VARCHAR, name VARCHAR, tool_call_id VARCHAR,"
            " created_at DATETIME)"
        )
        legacy.execute(
            "INSERT INTO messagelog (id, thread_id, role, content)"
            " VALUES ('m1', 't1', 'user', '\"hello\"')"
        )
        database.ensure_columns(legacy, database._declared_columns())
        assert _flags(legacy) == fresh_flags
    finally:
        legacy.close()


# ---------------------------------------------------------------------------
# ---- The monotonic invariant, made to fire ---------------------------------
# ---------------------------------------------------------------------------
#
# The guards below cannot fire once the root fix is in -- the watermark
# simply never goes backwards. Tested directly rather than left as
# defence-in-depth nobody exercises: a guard with no test that makes it fire
# is indistinguishable from a guard that does not work.

def test_reasoning_survives_a_write_and_a_read(real_storage):
    """§44, end to end on real SQLite: what core/loop.py hands
    add_assistant_message comes back out of archive_history unchanged.

    Against the REAL storage rather than the fake, because the claim is
    about a COLUMN -- one this project added to a table that already
    exists on disk, which is the case database.ensure_columns() exists
    for. A test against FakeStorage would prove the fake and the code
    agree about a dict key.
    """
    from core.client import ModelResponse
    from core.memory import ConversationMemory

    record = {"provider": "ANTHROPIC", "model": "claude-opus-5",
              "blocks": [{"type": "thinking", "thinking": "Let me think.",
                          "signature": "abc123"}]}

    memory = ConversationMemory()
    memory.add_user_message("why?")
    memory.add_assistant_message(
        ModelResponse(text="Because.", thinking=record))

    # The live view and the archive carry the same shape, which is what
    # makes a resumed turn indistinguishable from one that never stopped.
    assert memory.messages[-1]["thinking"] == record
    stored = real_storage.archive_history(memory.thread_id)[-1]
    assert stored["thinking"] == record
    assert stored["text"] == "Because."

    # And a fresh read of the same thread -- the resume path -- agrees.
    assert ConversationMemory(
        thread_id=memory.thread_id).messages[-1]["thinking"] == record


def test_a_turn_with_no_reasoning_writes_no_record(real_storage):
    """NULL, not an empty envelope. Every message this project has ever
    written must reconstruct to exactly the shape it did before §44, or
    something that reads the archive meets a key it was not built for."""
    from core.client import ModelResponse
    from core.memory import ConversationMemory

    memory = ConversationMemory()
    memory.add_user_message("q")
    memory.add_assistant_message(ModelResponse(text="a"))

    assert "thinking" not in memory.messages[-1]
    stored = real_storage.archive_history(memory.thread_id)[-1]
    assert stored == {"role": "assistant", "text": "a", "tool_calls": []}


def test_an_unreadable_record_costs_the_reasoning_not_the_thread(real_storage):
    """The column is a convenience for replay and for the echo. A row
    whose JSON cannot be parsed must cost that convenience, never the
    ability to resume the conversation at all."""
    from core.client import ModelResponse
    from core.memory import ConversationMemory

    memory = ConversationMemory()
    memory.add_user_message("q")
    memory.add_assistant_message(ModelResponse(text="a"))

    row = dict(real_storage._ordered_rows(memory.thread_id)[-1])
    row["thinking"] = "{not json"
    neutral = real_storage._to_neutral(row)

    assert neutral["text"] == "a"
    assert "thinking" not in neutral


def test_an_attached_image_survives_a_write_and_a_read(real_storage):
    """ROADMAP_v3 §81 (IM2), end to end on real SQLite, for the reason the
    reasoning test above gives: the claim is about a COLUMN added to a table
    that already exists on disk, and the fake would only prove a dict key.

    The image a tool attached comes back on the tool row, from the archive
    and from a fresh read of the thread -- the resume path -- while the
    row's `content` stays the plain string every text reader expects.
    """
    from core.client import ModelResponse, ToolCallRequest
    from core.memory import ConversationMemory

    image = {"media_type": "image/png", "data": "iVBORw0KGgo="}
    memory = ConversationMemory()
    memory.add_user_message("look")
    memory.add_assistant_message(ModelResponse(text="", tool_calls=[
        ToolCallRequest(id="call_1", name="view_image",
                        input={"path": "s.png"})]))
    memory.attach_image("call_1", image["media_type"], image["data"])
    memory.add_tool_result("call_1", {"content": "Attached s.png"})

    stored = real_storage.archive_history(memory.thread_id)[-1]
    assert stored == {"role": "tool", "tool_call_id": "call_1",
                      "content": "{'content': 'Attached s.png'}",
                      "images": [image]}
    assert ConversationMemory(
        thread_id=memory.thread_id).messages[-1]["images"] == [image]

    # NULL for a row that attached nothing, so every tool row written
    # before §81 reconstructs to exactly the shape it did.
    memory.add_tool_result("call_2", {"content": "x"})
    assert "images" not in real_storage.archive_history(
        memory.thread_id)[-1]


def test_a_backwards_watermark_is_refused(real_storage, compactor):
    """save_checkpoint enforces the invariant regardless of caller.
    latest_checkpoint resolves by timestamp, so a backwards watermark does
    not merely fail to help -- it becomes the live one and the thread
    UN-COMPACTS."""
    from core.memory import ConversationMemory

    memory = ConversationMemory()
    _add_turns(memory, 6, "first")
    rows = real_storage._ordered_rows(memory.thread_id)
    good = real_storage.save_checkpoint(memory.thread_id, "Good.", rows[7]["id"])

    returned = real_storage.save_checkpoint(memory.thread_id, "Backwards.", rows[3]["id"])

    assert returned == good
    live = real_storage.latest_checkpoint(memory.thread_id)
    assert live["covers_up_to_message_id"] == rows[7]["id"]
    assert live["summary_text"] == "Good."


def test_an_unchanged_watermark_is_refused(real_storage, compactor):
    """Equal is not progress. Accepting it would let a thread rewrite the
    same checkpoint forever, spending a model call each time."""
    from core.memory import ConversationMemory

    memory = ConversationMemory()
    _add_turns(memory, 6, "first")
    rows = real_storage._ordered_rows(memory.thread_id)
    first = real_storage.save_checkpoint(memory.thread_id, "First.", rows[7]["id"])

    assert real_storage.save_checkpoint(
        memory.thread_id, "Second.", rows[7]["id"]) == first
    assert real_storage.latest_checkpoint(
        memory.thread_id)["summary_text"] == "First."


# ---------------------------------------------------------------------------
# ---- ROADMAP_v3 §122 (CK1): the write lock is taken before the check -------
# ---------------------------------------------------------------------------

def test_a_writer_held_after_its_check_cannot_undo_a_later_watermark(
        real_storage, compactor, monkeypatch):
    """CK1. Two writers on one thread: A proposes row 4 and is held just
    after its `advances()` check -- a call the code before §122 makes too --
    until B, proposing row 8, has finished or 1.5 s have passed. Before §122
    B finished during the hold and A's older watermark then went in on top,
    so the thread un-compacted. Now A holds the write lock through its
    check: B waits for it, and is checked against A's checkpoint, which row
    8 still advances."""
    from core.memory import ConversationMemory

    memory = ConversationMemory()
    _add_turns(memory, 6, "first")
    rows = real_storage._ordered_rows(memory.thread_id)
    real_storage.save_checkpoint(memory.thread_id, "First.", rows[1]["id"])

    a_checked, b_done = threading.Event(), threading.Event()
    seen = {}
    real_advances = real_storage.advances

    def held(*args, **kwargs):
        answer = real_advances(*args, **kwargs)
        if threading.current_thread().name == "writer-a":
            a_checked.set()
            b_done.wait(1.5)
            seen["B finished while A was held"] = b_done.is_set()
        return answer

    monkeypatch.setattr(real_storage, "advances", held)

    def writer_b():
        a_checked.wait(30)
        real_storage.save_checkpoint(memory.thread_id, "B.", rows[7]["id"])
        b_done.set()

    a = threading.Thread(target=real_storage.save_checkpoint, name="writer-a",
                         args=(memory.thread_id, "A.", rows[3]["id"]))
    b = threading.Thread(target=writer_b, name="writer-b")
    a.start()
    b.start()
    a.join(60)
    b.join(60)

    live = real_storage.latest_checkpoint(memory.thread_id)
    assert (live["summary_text"], live["covers_up_to_message_id"]) == (
        "B.", rows[7]["id"])
    assert seen == {"B finished while A was held": False}


# The other process, with the real storage against the same file: it writes
# a checkpoint and holds its transaction open for 1.5 s after the insert.
_ANOTHER_PROCESS = """
import sys, time
from uuid import UUID
sys.path.insert(0, sys.argv[1])
import core.reasoning.pipeline_storage  # noqa: F401 -- registers its table
import sqlmodel
import storage

commit = sqlmodel.Session.commit

def commit_late(self):
    self.flush()
    print("holding", flush=True)
    time.sleep(1.5)
    commit(self)

sqlmodel.Session.commit = commit_late
storage.save_checkpoint(UUID(sys.argv[2]), "The other process.", UUID(sys.argv[3]))
"""


def test_another_process_writing_first_is_waited_for(real_storage, compactor,
                                                     tmp_path):
    """CK1 across processes, with nothing held in this one. Another process
    writes row 8's checkpoint and keeps its transaction open; this one then
    proposes row 4. Before §122 this one read the watermark with no lock,
    saw row 2, and its insert waited for the other's commit and went in on
    top. Now it waits for the lock before it reads, sees row 8, and is
    refused."""
    from core.memory import ConversationMemory

    memory = ConversationMemory()
    _add_turns(memory, 6, "first")
    rows = real_storage._ordered_rows(memory.thread_id)
    real_storage.save_checkpoint(memory.thread_id, "First.", rows[1]["id"])

    script = tmp_path / "another_process.py"
    script.write_text(_ANOTHER_PROCESS, encoding="utf-8")
    root = pathlib.Path(__file__).resolve().parents[1]
    # The home is tmp_path's; PYTHONUSERBASE keeps a user site's packages
    # importable there, as they are in this process.
    env = dict(os.environ, HOME=str(tmp_path), USERPROFILE=str(tmp_path),
               PYTHONUSERBASE=site.getuserbase(),
               AGENT_LOG_FILE=str(tmp_path / "app.log"))
    other = subprocess.Popen(  # nosec B603 - this interpreter, a script written above
        [sys.executable, str(script), str(root), str(memory.thread_id),
         str(rows[7]["id"])], cwd=root, env=env, text=True,
        stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    try:
        for line in other.stdout:
            if line.strip() == "holding":
                break
        else:
            pytest.fail("the other process never wrote: " + other.stderr.read())
        returned = real_storage.save_checkpoint(
            memory.thread_id, "This process.", rows[3]["id"])
    finally:
        _, errors = other.communicate(timeout=120)
    assert other.returncode == 0, errors

    live = real_storage.latest_checkpoint(memory.thread_id)
    assert (live["summary_text"], live["covers_up_to_message_id"]) == (
        "The other process.", rows[7]["id"])
    assert returned == live["id"]


def test_a_refused_watermark_lets_go_of_the_write_lock(real_storage, compactor):
    """CK1. A refusal ends the transaction it opened, so the next writer, in
    any process, gets the lock at once."""
    from core.memory import ConversationMemory

    memory = ConversationMemory()
    _add_turns(memory, 6, "first")
    rows = real_storage._ordered_rows(memory.thread_id)
    good = real_storage.save_checkpoint(memory.thread_id, "Good.", rows[7]["id"])
    assert real_storage.save_checkpoint(
        memory.thread_id, "Backwards.", rows[3]["id"]) == good

    probe = sqlite3.connect(os.environ["APP_DB_PATH"], timeout=0,
                            isolation_level=None)
    try:
        probe.execute("BEGIN IMMEDIATE")
        probe.execute("ROLLBACK")
    finally:
        probe.close()


def test_a_first_compaction_refuses_a_watermark_from_another_thread(
        real_storage, compactor, caplog):
    """>#27. `advances()` used to return True unconditionally when the
    thread had no checkpoint yet -- which is the ONLY compaction most
    threads ever get, and the one moment nothing else stands between a
    foreign id and the live watermark row. With current=None there was no
    ordering comparison to fail, so an id from another thread (or from
    nowhere) became this thread's checkpoint and `_split_at` resolved it
    to 0: the derived view grew instead of shrinking, silently."""
    import uuid as uuid_mod

    from core.memory import ConversationMemory

    memory = ConversationMemory()
    _add_turns(memory, 6, "first")
    rows = real_storage._ordered_rows(memory.thread_id)

    other = ConversationMemory()
    _add_turns(other, 2, "other")
    other_rows = real_storage._ordered_rows(other.thread_id)
    assert other_rows[0]["id"] != rows[0]["id"]

    with caplog.at_level("WARNING"):
        returned_foreign = real_storage.save_checkpoint(
            memory.thread_id, "Foreign.", other_rows[0]["id"])
        returned_missing = real_storage.save_checkpoint(
            memory.thread_id, "Missing.", uuid_mod.uuid4())

    assert returned_foreign is None and returned_missing is None
    assert real_storage.latest_checkpoint(memory.thread_id) is None
    assert "does not advance" in caplog.text

    # The honest first compaction still works.
    good = real_storage.save_checkpoint(
        memory.thread_id, "Good.", rows[7]["id"])
    assert real_storage.latest_checkpoint(
        memory.thread_id)["covers_up_to_message_id"] == rows[7]["id"]
    assert good is not None


def test_advances_containment_holds_before_any_checkpoint(real_storage):
    """The unit-level half of #27, on both sides of the line: a real row
    of THIS thread advances from nothing; a foreign row does not. The old
    early return made the second call True without ever looking."""
    from core.memory import ConversationMemory

    memory = ConversationMemory()
    _add_turns(memory, 3, "x")
    own = real_storage._ordered_rows(memory.thread_id)[2]["id"]

    other = ConversationMemory()
    _add_turns(other, 1, "y")
    foreign = real_storage._ordered_rows(other.thread_id)[0]["id"]

    assert real_storage.advances(memory.thread_id, None, own) is True
    assert real_storage.advances(memory.thread_id, None, foreign) is False


def test_no_new_turns_means_no_model_call(real_storage, compactor):
    """The caller-side half. save_checkpoint would refuse the write anyway,
    but the model call happens BEFORE that -- so without this check a
    thread sitting over the threshold pays for a summary on every step
    that produces nothing."""
    from core import compaction
    from core.memory import ConversationMemory

    memory = ConversationMemory()
    _add_turns(memory, 6, "first")
    compaction.compact(memory, "claude-sonnet-5", "ANTHROPIC",
                       current_turn_start=memory.completed_turns(),
                       overrides=OVERRIDES)
    spent = len(compactor)

    again = compaction.compact(memory, "claude-sonnet-5", "ANTHROPIC",
                               current_turn_start=memory.completed_turns(),
                               overrides=OVERRIDES)

    assert again["status"] == "no-progress"
    assert len(compactor) == spent, "a second compaction spent a call for nothing"


def test_the_token_floor_measures_the_archive_not_the_view(real_storage, compactor):
    """M11 for the keep-tokens floor specifically.

    A keep_recent_tokens larger than the whole thread must protect
    everything. Measured over the VIEW -- which after one compaction holds
    a summary and a couple of turns -- the walk runs out of view turns long
    before it runs out of budget and leaves a foldable boundary anyway, so
    the floor silently under-protects on exactly the threads that have been
    compacted before.
    """
    from core import compaction
    from core.memory import ConversationMemory

    memory = ConversationMemory()
    _add_turns(memory, 6, "first")
    compaction.compact(memory, "claude-sonnet-5", "ANTHROPIC",
                       current_turn_start=memory.completed_turns(),
                       overrides=OVERRIDES)
    _add_turns(memory, 2, "after")

    # keep_recent_tokens must stay below trigger_tokens (the loader rejects
    # the inverse), so the trigger goes up rather than the floor going
    # absurd. ~920 estimated tokens of thread against a 5k floor.
    span = compaction.compactable_span(
        memory, current_turn_start=memory.completed_turns(),
        overrides={**OVERRIDES, "keep_recent_tokens": 5_000,
                   "trigger_tokens": 100_000})

    assert span is None


# ---------------------------------------------------------------------------
# ---- Durable memory scope filtering (ROADMAP_v2 §21b, AC6) -----------------
# ---------------------------------------------------------------------------

def test_a_project_memory_is_invisible_from_another_project(real_storage):
    """AC6, and the reason M12 added a `project_path` column §21's schema
    block omits. D25 says a project-scoped memory is keyed to the resolved
    project path; with only a `scope` string, "project" cannot tell two
    projects apart and this test could not be written at all."""
    from core.memory import ConversationMemory

    thread = ConversationMemory().thread_id
    real_storage.save_memory("uses pnpm", thread, project_path="/proj/a")
    real_storage.save_memory("uses yarn", thread, project_path="/proj/b")

    visible = real_storage.list_memories(project_path="/proj/a")

    assert [m["content"] for m in visible] == ["uses pnpm"]


def test_a_global_memory_is_visible_from_every_project(real_storage):
    """D25's other half. Durable PREFERENCES about how to work are the
    global-shaped case and must not be trapped in whichever directory the
    user happened to be in when they said it."""
    from core.memory import ConversationMemory

    thread = ConversationMemory().thread_id
    real_storage.save_memory("prefers concise answers", thread, scope="global")

    for path in ("/proj/a", "/proj/b"):
        assert any(m["content"] == "prefers concise answers"
                   for m in real_storage.list_memories(project_path=path))


def test_a_global_memory_records_no_project_path(real_storage):
    """Written from within a project, so a naive implementation stamps the
    path anyway -- and then the row is global in name and project-scoped
    in effect the moment anything filters on the column."""
    from core.memory import ConversationMemory

    thread = ConversationMemory().thread_id
    real_storage.save_memory("global fact", thread, scope="global",
                             project_path="/proj/a")

    row = next(m for m in real_storage.list_memories(scope="global")
               if m["content"] == "global fact")
    assert row["project_path"] is None


def test_no_resolved_project_shows_global_memories_only(real_storage):
    """`project_path=None` means no project was resolved. Showing every
    project's memories would surface another codebase's facts on the
    strength of not knowing where we are."""
    from core.memory import ConversationMemory

    thread = ConversationMemory().thread_id
    real_storage.save_memory("scoped fact", thread, project_path="/proj/a")
    real_storage.save_memory("global fact", thread, scope="global")

    contents = [m["content"] for m in real_storage.list_memories()]

    assert "global fact" in contents
    assert "scoped fact" not in contents


def test_memories_come_back_newest_first(real_storage):
    """M14 injects the most recent N, so the ordering is what decides
    which memories survive the cap."""
    from core.memory import ConversationMemory

    thread = ConversationMemory().thread_id
    for index in range(3):
        real_storage.save_memory(f"fact {index}", thread, scope="global")

    contents = [m["content"] for m in real_storage.list_memories(scope="global")]

    assert contents[:3] == ["fact 2", "fact 1", "fact 0"]


def test_the_pushed_down_visibility_query_matches_the_old_filter_exactly(
        real_storage):
    """>#28's acceptance test. list_memories used to load every row and
    filter in Python; the predicates now live in the WHERE clause and the
    indexes on scope/project_path have a reader. Result equivalence is
    pinned over the full edge set -- both scopes, an explicit scope=
    narrowing, another project's rows, a NULL-path project row (which only
    matches when the caller has no resolved project either), and newest-
    first order throughout -- because a push-down that silently changes
    ONE of these edges changes what the model is told about the world."""
    import time as _time

    from core.memory import ConversationMemory

    thread = ConversationMemory().thread_id

    def _write(content, **kwargs):
        real_storage.save_memory(content, thread, **kwargs)
        _time.sleep(0.002)  # created_at has microsecond resolution; make it monotonic

    _write("g1", scope="global")
    _write("a1", project_path="/proj/a")
    _write("b1", project_path="/proj/b")
    _write("g2", scope="global")
    # The degenerate row: project-scoped with no path. save_memory's caller
    # contract says this cannot happen; if it ever does, the old Python
    # filter showed it ONLY to a caller with no resolved project, and the
    # SQL must agree.
    _write("orphan", project_path=None)

    def _mine(rows):
        """The shared module-scoped database carries earlier tests'
        memories too; every assertion below is about THIS thread's rows
        and their relative order."""
        return [m for m in rows if m["source_thread_id"] == thread]

    # Caller inside /proj/a: globals + own project rows only.
    assert [(m["content"], m["scope"]) for m in
            _mine(real_storage.list_memories(project_path="/proj/a"))] == [
        ("g2", "global"), ("a1", "project"), ("g1", "global")]
    # No resolved project: globals plus the NULL-path orphan, never other projects.
    assert [m["content"] for m in
            _mine(real_storage.list_memories())] == ["orphan", "g2", "g1"]
    # Explicit scope narrowing composes with visibility.
    assert [m["content"] for m in
            _mine(real_storage.list_memories(project_path="/proj/a",
                                             scope="project"))] == ["a1"]
    assert len([m for m in real_storage.list_memories(scope="global")
                if m["source_thread_id"] == thread]) == 2


def test_forgetting_removes_the_row(real_storage):
    """A REAL delete, unlike everything else in storage.py. A UserMemory is
    a standing assertion the harness keeps repeating, and "this is no
    longer true" has no useful archived form."""
    from core.memory import ConversationMemory

    thread = ConversationMemory().thread_id
    memory_id = real_storage.save_memory("wrong fact", thread, scope="global")

    assert real_storage.forget_memory(memory_id) is True
    assert not any(m["id"] == memory_id
                   for m in real_storage.list_memories(scope="global"))


def test_forgetting_an_unknown_id_reports_rather_than_raises(real_storage):
    """The id came from a human reading a list. A typo deserves "no such
    memory", not a traceback."""
    from uuid import uuid4

    assert real_storage.forget_memory(uuid4()) is False


# ---------------------------------------------------------------------------
# ---- ROADMAP_v2 §27: what the picker query returns, and what replay reads ---
# ---------------------------------------------------------------------------
#
# HERE rather than in test_thread_legibility.py because both questions are
# about what SQL actually returns and what a REAL compacted thread looks
# like. This project's own rule: a passing test against the fake proves the
# fake and the code agree, not that either is right -- and §27's whole point
# is a WHERE clause that must not have to load every row to filter.

@contextlib.contextmanager
def _captured_sql(engine):
    """Every statement the driver is actually asked to execute.

    Issue #29: the set a call RETURNS cannot distinguish a SQL filter from a
    Python one -- they are equal by construction. So the observation has to
    be the statement itself, and SQLAlchemy's before_cursor_execute is the
    seam that already exists for it. No production change.
    """
    from sqlalchemy import event

    statements = []

    def record(conn, cursor, statement, parameters, context, executemany):
        statements.append(statement)

    event.listen(engine, "before_cursor_execute", record)
    try:
        yield statements
    finally:
        event.remove(engine, "before_cursor_execute", record)


def _thread_selects(statements):
    return [s for s in statements
            if s.lstrip().lower().startswith("select")
            and "conversationthread" in s.lower()]


def test_list_threads_filters_by_kind_in_sql(real_storage):
    """AC2 against the real query. The fake mirrors this filter, but T1
    chose a column over an extra_data key precisely so the database does the
    work, and only real SQL can show that it does.

    THIS TEST USED TO ASSERT ON THE RETURNED SET, which a Python-side filter
    satisfies identically -- so it was named for a mechanism it could not
    observe, and replacing the WHERE with a list comprehension left all 1406
    tests green (issue #29). The set assertions are kept, because AC2 is
    also about behaviour; the statement assertions are what pin T1.
    """
    chat = real_storage.create_thread()
    pass_thread = real_storage.create_thread(kind="research_pass")
    subagent = real_storage.create_thread(kind="subagent")

    with _captured_sql(real_storage.engine) as statements:
        listed = {row["id"] for row in real_storage.list_threads()}
    filtered_sql = _thread_selects(statements)

    with _captured_sql(real_storage.engine) as statements:
        everything = {row["id"] for row in real_storage.list_threads(kind=None)}
    unfiltered_sql = _thread_selects(statements)

    # --- behaviour (AC2), unchanged
    assert chat in listed
    assert pass_thread not in listed
    assert subagent not in listed
    assert {chat, pass_thread, subagent} <= everything

    # --- the MECHANISM T1 bought: the database does the filtering
    assert filtered_sql, "no SELECT over conversationthread was executed at all"
    assert any("where" in s.lower() and "kind" in s.lower() for s in filtered_sql), (
        "list_threads() fetched conversationthread rows with no WHERE on "
        "kind, so the filtering is happening in Python. T1 chose a COLUMN "
        "over an extra_data key precisely so it would not -- and the picker "
        "query runs against a database gaining ~10 threads per research "
        f"run. Statements: {filtered_sql}")

    # ... and kind=None genuinely asks for everything, rather than filtering
    # to a wildcard. The pair is what makes the assertion above discriminate
    # rather than just observe that the word "kind" appears somewhere.
    assert unfiltered_sql, "no SELECT over conversationthread was executed at all"
    assert not any("where" in s.lower() and "kind" in s.lower()
                   for s in unfiltered_sql), (
        f"list_threads(kind=None) still filtered on kind: {unfiltered_sql}")


def test_a_row_carries_the_first_user_message(real_storage):
    """The preview is one extra query for the whole list, and it must pick
    the EARLIEST user row -- previewing the latest would label every long
    conversation with whatever was asked last."""
    thread = real_storage.create_thread()
    real_storage.save_message(thread, "user", "first question about quorum")
    real_storage.save_message(thread, "assistant",
                              {"text": "an answer", "tool_calls": []})
    real_storage.save_message(thread, "user", "second question")

    row = next(r for r in real_storage.list_threads() if r["id"] == thread)

    assert row["preview"] == "first question about quorum"


def test_thread_preview_matches_the_picker_row(real_storage):
    """#171. The CLI's --ref now labels with this, so it must be the SAME
    text the picker computes -- one wording of what a thread is, not two
    that drift the way the two shells' rows already had."""
    thread = real_storage.create_thread()
    real_storage.save_message(thread, "user", "the quorum question")

    row = next(r for r in real_storage.list_threads() if r["id"] == thread)

    assert real_storage.thread_preview(thread) == row["preview"]


def test_thread_preview_of_an_unknown_id_is_empty(real_storage):
    """--ref takes any uuid; a mistyped one must store no label rather
    than raise -- the reader renders '' as '(no preview)'."""
    import uuid as uuid_module

    assert real_storage.thread_preview(uuid_module.uuid4()) == ""


def test_thread_preview_reads_the_archive_not_the_view(
        real_storage, compactor):
    """T3's rule at #171's new reader: on a compacted thread the derived
    view BEGINS with §21a's synthesized summary (M8), and previewing THAT
    would label harness-generated text as something the user said --
    permanently, in every referencing conversation's prompt tier.

    Asserted against a REAL compaction: archive and view coincide until a
    checkpoint exists, which is exactly how §21a's watermark defect
    survived 849 tests."""
    from core import compaction
    from core.memory import ConversationMemory

    memory = ConversationMemory()
    memory.add_user_message("what is a bloom filter used for")
    _add_turns(memory, 5, "filler")
    first_line = "what is a bloom filter used for"

    notice = compaction.compact(
        memory, "claude-sonnet-5", "ANTHROPIC",
        current_turn_start=memory.completed_turns(), overrides=OVERRIDES)
    assert notice is not None, "the thread never compacted"

    preview = real_storage.thread_preview(memory.thread_id)
    assert preview.startswith(first_line), (
        f"preview followed the view into the summary: {preview!r}")
    assert "Summary" not in preview


def test_replaying_a_compacted_thread_shows_the_original_first_message(
        real_storage, compactor, monkeypatch):
    """AC5, and T3's reason for existing.

    `memory.messages` on a compacted thread BEGINS with the synthesized
    summary M8 says must never be taken for something a person said --
    replaying the derived view would render harness-generated text under a
    `you ›` label. Replaying the ARCHIVE shows what was actually asked.

    Asserted against a REAL compaction rather than a hand-written
    checkpoint: the two spaces (archive and view) coincide until a
    checkpoint exists, which is exactly how §21a's watermark defect survived
    849 tests.
    """
    import core.replay as replay_module
    from core import compaction
    from core.memory import SUMMARY_PREFIX, ConversationMemory

    # core/replay.py bound archive_history at import, against the fake
    # storage every other module was rebound away from. PATCHED, NOT
    # RELOADED (batch 232): a reload outlives the test and leaves
    # core.replay reading this file's deleted database in every later test
    # on the worker. See `_replay_is_put_back`.
    monkeypatch.setattr(replay_module, "archive_history",
                        real_storage.archive_history)

    memory = ConversationMemory()
    memory.add_user_message("THE ORIGINAL FIRST QUESTION " + "x" * 200)
    memory.add_assistant_message(_Resp("an answer " + "x" * 200))
    _add_turns(memory, 4, "later")
    compaction.compact(memory, "claude-sonnet-5", "ANTHROPIC",
                       overrides=OVERRIDES)

    # The premise: the derived view now leads with the summary.
    assert memory.messages[0]["content"].startswith(SUMMARY_PREFIX)

    entries = replay_module.replay_entries(memory.thread_id)

    assert entries[0][0] == "user"
    assert "THE ORIGINAL FIRST QUESTION" in entries[0][1]
    assert not any(SUMMARY_PREFIX in text for _r, text, _l, _c in entries), \
        "a replay must never render the summary as something the user said"


# ---------------------------------------------------------------------------
# ---- ROADMAP_v2 §21c: a summary is not a checkpoint ------------------------
# ---------------------------------------------------------------------------
#
# HERE rather than in test_thread_refs.py because the question is what the two
# TABLES do to each other on a real database. The fake keeps them in separate
# dicts, which is exactly what a test asserting they stay separate must not
# rely on.

def test_a_thread_summary_does_not_compact_the_thread(real_storage, compactor,
                                                      monkeypatch):
    """M18, against real SQL. ThreadSummary and CompactionCheckpoint carry
    almost the same columns and mean opposite things: `latest_checkpoint`
    resolves by timestamp and drives the derived view, so a summary written
    into that table would become the live watermark -- being newest -- and fold
    the thread it was only meant to describe.
    """
    import core.replay as replay_module
    from core import compaction
    from core.memory import ConversationMemory

    monkeypatch.setattr(replay_module, "archive_history",
                        real_storage.archive_history)

    memory = ConversationMemory()
    memory.add_user_message("THE ORIGINAL FIRST QUESTION " + "x" * 200)
    memory.add_assistant_message(_Resp("an answer " + "x" * 200))
    _add_turns(memory, 4, "later")
    before = list(memory.messages)

    notice = compaction.summarize_thread(
        memory.thread_id, "claude-sonnet-5", "ANTHROPIC")

    assert notice is not None
    assert real_storage.latest_thread_summary(memory.thread_id) is not None
    assert real_storage.latest_checkpoint(memory.thread_id) is None
    assert ConversationMemory(thread_id=memory.thread_id).messages == before


def test_a_summary_of_a_compacted_thread_describes_the_conversation(
        real_storage, compactor):
    """The archive, not the derived view. A view-based summary would describe
    the SUMMARY of the early conversation rather than the conversation -- the
    compounding loss M2 arranges the fold to avoid, arriving through a
    different door.

    Needs a REAL compaction: the archive and the view coincide until a
    checkpoint exists, which is how §21a's watermark defect survived 849 tests.
    """
    from core import compaction
    from core.memory import ConversationMemory

    memory = ConversationMemory()
    memory.add_user_message("THE ORIGINAL FIRST QUESTION " + "x" * 200)
    memory.add_assistant_message(_Resp("an answer " + "x" * 200))
    # Big enough that the DERIVED VIEW alone still exceeds
    # SUMMARY_TARGET_CHARS. Without this the view-based version returns the
    # verbatim short-thread result, makes no call at all, and the assertions
    # below read the COMPACTION's call instead -- which carries the original
    # text and so passes. That is how this test was wrong the first time.
    _add_turns(memory, 12, "later")
    compaction.compact(memory, "claude-sonnet-5", "ANTHROPIC",
                       overrides=OVERRIDES)
    assert real_storage.latest_checkpoint(memory.thread_id) is not None
    calls_before = len(compactor)

    compaction.summarize_thread(
        memory.thread_id, "claude-sonnet-5", "ANTHROPIC")

    assert len(compactor) > calls_before, \
        "the summary made no model call, so the assertions below would be " \
        "reading the compaction's call rather than the summary's"
    sent = compactor[-1]["user_goal"]
    assert "THE ORIGINAL FIRST QUESTION" in sent
    assert "Summary #" not in sent, \
        "the summary was built from the compaction summary, not the archive"


def test_the_stored_summary_survives_and_reports_staleness(real_storage,
                                                          compactor):
    """The cache is the point: a `/ref` of an unchanged thread must cost no
    model call however many times it is referenced."""
    from core import compaction
    from core.memory import ConversationMemory

    memory = ConversationMemory()
    _add_turns(memory, 6, "material")
    compaction.summarize_thread(memory.thread_id, "claude-sonnet-5", "ANTHROPIC")
    calls_after_first = len(compactor)

    again = compaction.summarize_thread(
        memory.thread_id, "claude-sonnet-5", "ANTHROPIC")

    assert len(compactor) == calls_after_first, "an unchanged thread paid twice"
    assert again["fresh"] is False

    _add_turns(memory, 1, "new")
    fresh = compaction.summarize_thread(
        memory.thread_id, "claude-sonnet-5", "ANTHROPIC")

    assert len(compactor) > calls_after_first
    assert fresh["fresh"] is True


# ---------------------------------------------------------------------------
# ---- Activity ordering (#32) -----------------------------------------------
# ---------------------------------------------------------------------------

def test_working_in_an_old_thread_lifts_it_above_a_newer_one(real_storage):
    """#32's whole point. The picker ordered by CREATION: resume
    yesterday's long thread, work in it an hour, and it stayed below
    three threads opened and abandoned this morning. last_activity_at is
    what 'most recent first' should have meant all along."""
    import time as _time

    from core.memory import ConversationMemory

    old = ConversationMemory()          # created first...
    _time.sleep(0.002)
    newer = ConversationMemory()        # ...and ahead of it in the picker
    _time.sleep(0.002)

    # Work in the OLD thread LAST -- that is the lift. Messaging the
    # newer one afterwards would just make it the most active honestly.
    real_storage.save_message(newer.thread_id, "user", json.dumps("newer thread"))
    _time.sleep(0.002)
    real_storage.save_message(old.thread_id, "user", json.dumps("back to work"))

    order = [r["id"] for r in real_storage.list_threads()]
    assert order.index(old.thread_id) < order.index(newer.thread_id)


def test_any_archived_row_stamps_activity_including_tool_results(real_storage):
    """Q8b. A thread whose last event was tool output is still the one you
    were just in; branching on role in the writer would buy nothing and
    split the truth across two code paths."""
    from core.memory import ConversationMemory

    memory = ConversationMemory()
    real_storage.save_message(memory.thread_id, "assistant",
                              json.dumps({"text": "running the tool"}))
    after_assistant = _thread_activity(real_storage, memory.thread_id)
    assert after_assistant is not None

    real_storage.save_message(memory.thread_id, "tool", json.dumps("tool out"))
    assert _thread_activity(real_storage, memory.thread_id) >= after_assistant


def test_a_thread_with_no_messages_sorts_by_creation(real_storage):
    """The COALESCE half. NULL activity means creation order -- which is
    also what every row predating the column reads as, since the additive
    migration never backfills."""
    import time as _time

    from core.memory import ConversationMemory

    first = ConversationMemory()
    _time.sleep(0.002)
    second = ConversationMemory()

    ids = [r["id"] for r in real_storage.list_threads()]
    assert ids.index(second.thread_id) < ids.index(first.thread_id)


def _thread_activity(real_storage, thread_id):
    row = real_storage.get_thread(thread_id)
    return row["last_activity_at"]

# ---------------------------------------------------------------------------
# ---- §47: the lineage columns, and the query that walks them --------------
# ---------------------------------------------------------------------------

def test_a_child_thread_records_who_spawned_it(real_storage):
    """The three columns end to end. Before them the only trace of the
    edge was the child's uuid stringified into the parent's tool-result
    row -- a repr inside a JSON blob, which nothing can query and replay
    skips outright (T4)."""
    import storage

    parent = storage.create_thread()
    child = storage.create_thread(
        storage.THREAD_KIND_SUBAGENT, parent_thread_id=parent,
        parent_call_id="call_7", agent_name="explore")

    row = storage.get_thread(child)
    assert row["parent_thread_id"] == parent
    assert row["parent_call_id"] == "call_7"
    assert row["agent_name"] == "explore"
    assert storage.get_thread(parent)["parent_thread_id"] is None


def test_child_threads_returns_this_parents_children_oldest_first(real_storage):
    """Oldest first because that is the order the calls happened in, so a
    reader comparing this against the transcript walks both the same way."""
    import storage

    parent = storage.create_thread()
    other = storage.create_thread()
    first = storage.create_thread(
        storage.THREAD_KIND_SUBAGENT, parent_thread_id=parent,
        parent_call_id="call_1", agent_name="explore")
    second = storage.create_thread(
        storage.THREAD_KIND_SUBAGENT, parent_thread_id=parent,
        parent_call_id="call_2", agent_name="review")
    storage.create_thread(
        storage.THREAD_KIND_SUBAGENT, parent_thread_id=other,
        parent_call_id="call_3", agent_name="explore")

    kids = storage.child_threads(parent)

    assert [k["id"] for k in kids] == [first, second], (
        "child_threads returned the wrong set or the wrong order")
    assert [k["parent_call_id"] for k in kids] == ["call_1", "call_2"]
    assert [k["agent_name"] for k in kids] == ["explore", "review"]


def test_children_written_on_one_tick_still_come_back_in_a_fixed_order(
        real_storage):
    """`_ordered_rows`' rule, at the one query that can actually tie.

    That rule reads: timestamps have microsecond resolution so ties are
    unlikely, but "unlikely" is not an ordering guarantee. Four other
    queries in storage.py carry `(created_at, id)` because of it; this one
    was added with `created_at` alone -- and §47's NA9 is what makes three
    `create_thread` calls land from three threads at once, so this is where
    a tie stopped being merely unlikely.

    The clock is FROZEN rather than raced, because what is under test is
    the ORDER BY, and a test that hoped for a collision would pass on a
    machine whose clock is coarse and prove nothing anywhere else.
    """
    from datetime import datetime
    from uuid import UUID

    import storage

    parent = storage.create_thread()
    one_tick = datetime(2026, 9, 10, 12, 0, 0, tzinfo=UTC)
    # Ids chosen, and written in DESCENDING order, so insertion order and id
    # order disagree. Left to uuid4 they would agree one time in six and the
    # test would pass against the unfixed query on those runs.
    ids = [UUID(f"0000000{n}-0000-4000-8000-000000000000") for n in (3, 2, 1)]
    with storage.Session(storage.engine) as session:
        for n, tid in enumerate(ids):
            session.add(storage.ConversationThread(
                id=tid, created_at=one_tick,
                kind=storage.THREAD_KIND_SUBAGENT, parent_thread_id=parent,
                parent_call_id=f"call_{n}", agent_name="explore"))
        session.commit()

    kids = [k["id"] for k in storage.child_threads(parent)]

    assert kids == sorted(ids, key=str), (
        f"child_threads returned {kids}; with the timestamps tied, the id "
        "is what has to decide, and it has to decide the same way twice")
    assert kids == [k["id"] for k in storage.child_threads(parent)], (
        "two reads of one parent's children disagreed about their order")


def test_two_spawns_of_one_agent_are_told_apart_by_their_call(real_storage):
    """THE reason the call id is stored at all. A goal turn can spawn
    `explore` twice, so the agent name identifies the roster entry and
    not the run -- only the call id ties one child to one line."""
    import storage

    parent = storage.create_thread()
    first = storage.create_thread(
        storage.THREAD_KIND_SUBAGENT, parent_thread_id=parent,
        parent_call_id="call_1", agent_name="explore")
    second = storage.create_thread(
        storage.THREAD_KIND_SUBAGENT, parent_thread_id=parent,
        parent_call_id="call_2", agent_name="explore")

    by_call = {k["parent_call_id"]: k["id"] for k in
               storage.child_threads(parent)}

    assert by_call == {"call_1": first, "call_2": second}


def test_a_grandchild_hangs_off_its_own_parent(real_storage):
    """Depth 2 is reachable (SUBAGENT_MAX_DEPTH), so the edge has to be a
    tree rather than one level of children."""
    import storage

    root = storage.create_thread()
    child = storage.create_thread(
        storage.THREAD_KIND_SUBAGENT, parent_thread_id=root,
        parent_call_id="call_1", agent_name="explore")
    grandchild = storage.create_thread(
        storage.THREAD_KIND_SUBAGENT, parent_thread_id=child,
        parent_call_id="call_9", agent_name="review")

    assert [k["id"] for k in storage.child_threads(root)] == [child]
    assert [k["id"] for k in storage.child_threads(child)] == [grandchild]


def test_a_thread_that_spawned_nothing_has_no_children(real_storage):
    """Most threads. Empty rather than an error, matching replay_entries'
    rule for a thread with no messages."""
    import storage

    assert storage.child_threads(storage.create_thread()) == []


def test_child_threads_does_not_filter_by_kind(real_storage):
    """Deliberate. Which kinds exist is §27's question, and a filter here
    would need widening the moment a sixth source appears -- which is
    exactly how §27's own picker missed the compactor."""
    import storage

    parent = storage.create_thread()
    subagent = storage.create_thread(
        storage.THREAD_KIND_SUBAGENT, parent_thread_id=parent,
        parent_call_id="call_1", agent_name="explore")
    a_pass = storage.create_thread(
        storage.THREAD_KIND_RESEARCH_PASS, parent_thread_id=parent,
        parent_call_id=None, agent_name=None)

    assert {k["id"] for k in storage.child_threads(parent)} == {subagent, a_pass}


def test_the_lineage_columns_migrate_onto_a_database_that_predates_them(
        real_storage, tmp_path):
    """M7's contract for the three §47 columns: additive, nullable, and
    never backfilled -- so every thread written before them reads as one
    nothing spawned, which is what it was."""
    import sqlite3

    import database

    old = tmp_path / "predates.db"
    connection = sqlite3.connect(str(old))
    connection.execute(
        "CREATE TABLE conversationthread (id VARCHAR PRIMARY KEY, "
        "created_at DATETIME, extra_data JSON, kind VARCHAR)")
    connection.execute(
        "INSERT INTO conversationthread VALUES "
        "('11111111-1111-1111-1111-111111111111', '2026-01-01', '{}', 'chat')")
    connection.commit()

    added = database.ensure_columns(connection, database._declared_columns())

    columns = {row[1] for row in
               connection.execute("PRAGMA table_info(conversationthread)")}
    existing = connection.execute(
        "SELECT parent_thread_id, parent_call_id, agent_name "
        "FROM conversationthread").fetchone()
    connection.close()

    for name in ("parent_thread_id", "parent_call_id", "agent_name"):
        assert f"conversationthread.{name}" in added, (
            f"{name} was not added to a database that predates it")
        assert name in columns
    assert existing == (None, None, None), (
        "the migration backfilled a value onto a row nothing spawned")


# ---------------------------------------------------------------------------
# ---- Concurrent writers (ROADMAP_v2 §47 slice 8, hazard 7) ----------------
# ---------------------------------------------------------------------------

# ---------------------------------------------------------------------------
# ---- NA9: several subagents writing at once -------------------------------
# ---------------------------------------------------------------------------
#
# NA9 lets several subagents run at once, and each writes its own thread.
# SQLite allows one writer at a time, so the question is whether the
# engine's configuration turns that into waiting or into failing.
#
# HERE, because this is the only file in the suite that meets a real
# database -- the root conftest fakes `sqlmodel` before collection, and
# there can be only one swap. A FakeStorage version of these tests could
# not fail: the defect is in SQLite's locking, which the fake does not
# have.
#
# EIGHT WRITERS, NOT THREE, and that is the whole discriminating choice.
# Measured on the shipped engine: at three -- SUBAGENT_MAX_PARALLEL -- a
# rollback-journal database does NOT lock, so a test at the real ceiling
# passes with or without the fix and proves nothing. Eight is where the
# unfixed configuration produced "database is locked", so it is where a
# test can tell the two apart. The gap between them is also the reason WAL
# is on at all: the ceiling is a tunable constant, and the failure it walks
# into when raised is a lost message rather than a slow one.
#
# NOT A CLASS, since batch 110, and the reason is the whole file's: one
# swap per process. `--dist loadscope` groups by CLASS where there is one
# and by MODULE where there is not, so a class in this file is a SECOND
# group wanting a second `real_storage` -- and the two landing on one
# worker raises "Table 'conversationthread' is already defined" from the
# re-import. Pinned below by
# `test_this_file_declares_no_test_class`.

def test_the_engine_is_configured_for_them(real_storage):
    """The two pragmas, asked of a live connection rather than of the
    source. `journal_mode` is persistent in the FILE, so reading it back
    is the only way to know the listener actually reached the database
    this process opened."""
    from sqlalchemy import text

    import database

    with database.engine.connect() as conn:
        assert conn.execute(
            text("PRAGMA journal_mode")).scalar().lower() == "wal", (
            "the database is not in WAL mode; concurrent subagent "
            "writes will contend on a rollback journal")
        assert conn.execute(
            text("PRAGMA busy_timeout")).scalar() >= 5000, (
            "the busy timeout is below the 5000ms the concurrency "
            "measurements were taken at")

def test_eight_concurrent_writers_all_land(real_storage):
    """Each writer does what a child run does: create its own thread,
    then append messages to it. A barrier starts them together, so the
    contention is real rather than incidental.

    Asserts the ROWS, not merely the absence of an exception. A writer
    that swallowed a failure would leave a short thread, and "no
    exception reached the test" is not the same claim as "every message
    the model was told about is in the archive".
    """
    import storage

    writers, rows = 8, 60
    barrier = threading.Barrier(writers, timeout=30)
    failures, made = [], {}
    guard = threading.Lock()

    def writer(n):
        try:
            barrier.wait()
            thread_id = storage.create_thread(
                kind=storage.THREAD_KIND_SUBAGENT)
            for i in range(rows):
                # role "user", so the archive's assistant decoder is
                # not handed a bare string. The claim here is about
                # concurrent WRITES; the payload shape is another
                # test's subject.
                storage.save_message(
                    thread_id, "user", "w%d r%d" % (n, i))
            with guard:
                made[n] = thread_id
        except Exception as e:            # noqa: BLE001 -- the measurement
            with guard:
                failures.append((n, repr(e)))

    threads = [threading.Thread(target=writer, args=(n,))
               for n in range(writers)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(60)

    assert failures == [], (
        f"{len(failures)} of {writers} concurrent writers failed: "
        f"{failures[:3]}")
    assert len(made) == writers

    for n, thread_id in made.items():
        archived = storage.archive_history(thread_id)
        assert len(archived) == rows, (
            f"writer {n} wrote {len(archived)} of {rows} rows; a "
            "message the model was told about is missing from the "
            "archive")


# ---------------------------------------------------------------------------
# ---- S09-01: the two spellings of one thread id ---------------------------
# ---------------------------------------------------------------------------

def test_a_thread_id_is_stored_in_a_spelling_str_does_not_produce(
        real_storage):
    """The premise the whole of tier 1 rests on, and the one claim in it
    that only a real database can answer.

    `ConversationThread.id` is a `UUID`, and sqlmodel 0.0.39 over
    SQLAlchemy 2.0.51 stores it as 32 hex characters with no dashes --
    while `str(thread_id)`, which is what every producer and artifact in
    this project writes, is the dashed 36-character form. Nothing in the
    suite's fake sqlmodel has a storage format, so this asymmetry was
    invisible to all 44 tests in test_thread_legibility.py, which
    hand-wrote one string on both sides of the comparison.

    THIS IS A PIN, NOT A CURIOSITY. `classify_legacy_pass_threads`
    normalises the recorded ids to hex and leaves the row ids alone, so
    this sentence is the half of that comparison which is not expressed
    in code. A library upgrade that changes the stored spelling fails
    HERE, with the function named, rather than silently emptying tier 1
    again.
    """
    thread_id = real_storage.create_thread()

    connection = sqlite3.connect(os.environ["APP_DB_PATH"])
    try:
        stored = {row[0] for row in
                  connection.execute("SELECT id FROM conversationthread")}
    finally:
        connection.close()

    assert thread_id.hex in stored, (
        "the database no longer holds the hex spelling. "
        "classify_legacy_pass_threads normalises the RECORDED ids to hex "
        "and compares the row ids as they come, which is correct only "
        "while this holds -- it is pinned here instead of being branched "
        "on, because no build of this project has written anything else "
        "(sqlmodel 0.0.39 from the pin's introduction, and 0.0.48 since "
        "batch 234, held here on each)")
    assert str(thread_id) not in stored, (
        "the database holds the dashed spelling too -- which would make "
        "the literal comparison tier 1 used until batch 154 correct")


def test_a_recorded_pass_thread_is_relabelled_with_both_sides_real(
        real_storage):
    """S09-01 end to end: the thread id comes from `create_thread` on
    real SQLite, the recorded id comes from the real
    `_record_pass_thread`, and the classification is the real one. Before
    batch 154 this relabelled 0 rows -- `'a-b' in {'ab'}` -- and the
    thread stayed in the picker.

    THE RUN ROW GOES THROUGH THE REAL WRITER since #258 put
    `core.reasoning.pipeline_storage` in `_SWAPPED`. Until then it was
    inserted with raw SQL into a table this test created, because the
    module bound the fake's engine -- so the recorded id now travels
    through `update_pipeline_run`'s real `json.dumps` too.

    Its window is around "now" and is never consulted: a run that names
    its passes is tier 1, which is #82's whole point, and is also what
    keeps this run from sweeping the shared database's other chat threads
    into the research_pass kind. The row is deleted afterwards, so a later
    classification here meets no run this test left.
    """
    thread_id = real_storage.create_thread()
    recorded = []
    _record_pass_thread("Pass 1", SimpleNamespace(thread_id=thread_id),
                        recorded)
    assert recorded == [{"pass": "Pass 1", "thread_id": str(thread_id)}]

    pipeline_storage = _real_pipeline_storage()
    run_id = pipeline_storage.create_pipeline_run("s09-01")
    pipeline_storage.update_pipeline_run(
        run_id, SimpleNamespace(claims=[], trace=[], coverage_gaps=[],
                                pass_threads=recorded, final_report=""),
        status="complete")

    connection = sqlite3.connect(os.environ["APP_DB_PATH"])
    try:
        relabelled = classify_legacy_pass_threads(connection)

        kind = connection.execute(
            "SELECT kind FROM conversationthread WHERE id = ?",
            (thread_id.hex,)).fetchone()[0]
    finally:
        connection.execute("DELETE FROM pipelinerunrecord WHERE id = ?",
                           (run_id.hex,))
        connection.commit()
        connection.close()

    assert relabelled == 1, (
        f"tier 1 relabelled {relabelled} rows: the run recorded "
        f"{str(thread_id)!r} and the database holds {thread_id.hex!r}")
    assert kind == "research_pass"


# ---------------------------------------------------------------------------
# ---- #258: the pipeline-run API against real SQLite ------------------------
# ---------------------------------------------------------------------------

def _real_pipeline_storage():
    """The pipeline-run module `real_storage` imported against the real
    sqlmodel (#258). Read from sys.modules rather than imported here, so no
    test can be the one that registers its table: that has to happen before
    create_db_and_tables(), which is the fixture's job."""
    return sys.modules["core.reasoning.pipeline_storage"]


def _startup_on(path):
    """create_db_and_tables()' two steps -- create_all, then ensure_columns
    -- run on the database at `path` instead of the module's, returning a
    REAL engine bound to it.

    For the questions only a database OLDER than its schema can answer:
    the test builds the old shape with stdlib sqlite3, and this runs the
    startup the next launch would run on it, with the same registered
    tables. The caller disposes of the engine."""
    from sqlmodel import SQLModel, create_engine

    import database

    engine = create_engine(f"sqlite:///{path}")
    SQLModel.metadata.create_all(engine)
    connection = engine.raw_connection()
    try:
        database.ensure_columns(connection, database._declared_columns())
    finally:
        connection.close()
    return engine


def _delete_run(run_id):
    connection = sqlite3.connect(os.environ["APP_DB_PATH"])
    try:
        connection.execute("DELETE FROM pipelinerunrecord WHERE id = ?",
                           (run_id.hex,))
        connection.commit()
    finally:
        connection.close()


def test_a_pipeline_run_survives_a_write_and_a_read(real_storage):
    """#258. The create -> update -> load trio on real SQLite, which until
    this batch had met only the conftest's fake.

    Measured before it was written: the two agree on everything asserted
    here. The one difference is recorded rather than asserted -- the real
    columns hand back NAIVE datetimes for the UTC-aware ones written, as
    every DateTime column on SQLite does, and nothing reads either
    timestamp off this dict today.

    The row is deleted afterwards: a finished run is a window for
    classify_legacy_pass_threads' second tier, and the database is shared."""
    from uuid import uuid4

    from core.reasoning.base import Claim, PipelineRun

    pipeline_storage = _real_pipeline_storage()
    run = PipelineRun(user_query="real round trip")
    run.claims.append(Claim(id="C1", text="A claim.", type="factual",
                            entities=["A"]))
    run.log("Trace line.")
    run.coverage_gaps.append({"entity": "A", "tier": "UNVERIFIED_COVERAGE"})
    run.pass_threads = [{"pass": "Pass 1", "thread_id": "not-a-thread"}]
    run.candidates = [{"candidate": 1, "provider_name": "P", "model": "m",
                       "chars": 4, "text": "body"}]
    run.final_report = "Report."

    initial = {"kind": "start", "settings": {"effort": "low"}}
    resumed = {"kind": "resume", "settings": {"effort": "high"}}
    run_id = pipeline_storage.create_pipeline_run("real round trip", settings=initial)
    try:
        fresh = pipeline_storage.load_pipeline_run(run_id)
        assert (fresh["status"], fresh["finished_at"]) == ("running", None)
        assert fresh["settings_history"] == [initial]
        assert [fresh[key] for key in (
            "claims", "trace", "coverage_gaps", "pass_threads",
            "candidates", "final_report")] == [[], [], [], [], [], ""]

        pipeline_storage.update_pipeline_run(run_id, run)
        assert pipeline_storage.load_pipeline_run(run_id)["status"] == \
            "running", "a data-only checkpoint changed the status"

        pipeline_storage.update_pipeline_run(run_id, run, status="complete")
        done = pipeline_storage.load_pipeline_run(run_id)
        assert done["status"] == "complete"
        assert done["finished_at"] is not None
        assert done["claims"] == [vars(run.claims[0])]
        assert done["trace"] == run.trace
        assert done["coverage_gaps"] == run.coverage_gaps
        assert done["pass_threads"] == run.pass_threads
        assert done["candidates"] == [{"candidate": 1, "provider_name": "P",
                                       "model": "m", "chars": 4}], (
            "a candidate's text reached the database; the record carries "
            "metadata only")
        assert done["final_report"] == "Report."

        pipeline_storage.update_pipeline_run(run_id, run)
        again = pipeline_storage.load_pipeline_run(run_id)
        assert (again["status"], again["finished_at"]) == (
            "complete", done["finished_at"])
        assert pipeline_storage.reopen_pipeline_run(run_id, settings=resumed) == [initial, resumed]
        pipeline_storage.update_pipeline_run(run_id, run, status="failed")
        assert pipeline_storage.load_pipeline_run(run_id)["settings_history"] == [initial, resumed]
    finally:
        _delete_run(run_id)

    with pytest.raises(ValueError, match="No pipeline run found"):
        pipeline_storage.load_pipeline_run(uuid4())
    with pytest.raises(ValueError, match="No pipeline run found"):
        pipeline_storage.update_pipeline_run(uuid4(), run)


def test_the_runs_a_resume_is_offered_on_real_sqlite(real_storage):
    """ROADMAP_v3 §98 (RS1). `list_resumable_runs` is the one query here the
    conftest's fake cannot run -- it filters on status and orders by start
    -- so it is measured on real SQLite: failed and abandoned runs, newest
    first, a complete one left out; and a resume point written by
    `save_resume_point` and nothing else, a reopen putting a run back to
    'running' with no finish time."""
    from core.reasoning.base import PipelineRun

    pipeline_storage = _real_pipeline_storage()
    run = PipelineRun(user_query="resumable")
    ids = []
    try:
        for status in ("failed", "complete", None, "failed"):
            run_id = pipeline_storage.create_pipeline_run("resumable")
            ids.append(run_id)
            pipeline_storage.update_pipeline_run(run_id, run, status=status)
        failed_first, complete, running, failed_last = ids
        pipeline_storage.save_resume_point(failed_last, {"version": 1,
                                                         "stage": "D0"})

        listed = [r["id"] for r in pipeline_storage.list_resumable_runs(
            limit=500) if r["id"] in ids]
        assert listed == [failed_last, running, failed_first]
        row = next(r for r in pipeline_storage.list_resumable_runs(limit=500)
                   if r["id"] == failed_last)
        assert row["resume"] == {"version": 1, "stage": "D0"}
        assert pipeline_storage.load_pipeline_run(complete)["resume"] == {}

        pipeline_storage.reopen_pipeline_run(failed_last)
        reopened = pipeline_storage.load_pipeline_run(failed_last)
        assert (reopened["status"], reopened["finished_at"]) == (
            "running", None)
        assert reopened["resume"]["stage"] == "D0"
    finally:
        for run_id in ids:
            _delete_run(run_id)


def test_every_stored_run_is_listed_on_real_sqlite(real_storage):
    """ROADMAP_v3 §108 (PW5). `list_pipeline_runs`, behind `/usage
    --run`'s picker, orders by start, which the conftest's fake cannot:
    every status, newest first, bounded by its limit. And a run's totals
    survive a write and a read on the real column."""
    from core.reasoning.base import PipelineRun

    pipeline_storage = _real_pipeline_storage()
    run = PipelineRun(user_query="listed")
    run.usage = {"version": 1, "seconds": 5.0, "passes": [
        {"pass": "Pass 0", "runs": 1, "seconds": 5.0, "models": [
            {"provider": "P", "model": "m", "calls": 1,
             "totals": {"input_tokens": 10}, "reported": {"input_tokens": 1}}
        ]}]}
    ids = []
    try:
        for status in ("complete", None, "failed"):
            run_id = pipeline_storage.create_pipeline_run("listed")
            ids.append(run_id)
            pipeline_storage.update_pipeline_run(run_id, run, status=status)
        listed = [r for r in pipeline_storage.list_pipeline_runs(limit=500)
                  if r["id"] in ids]
        assert [r["id"] for r in listed] == list(reversed(ids))
        assert [r["status"] for r in listed] == ["failed", "running",
                                                 "complete"]
        assert set(listed[0]) == {"id", "user_query", "status", "started_at",
                                  "finished_at"}
        assert len(pipeline_storage.list_pipeline_runs(limit=1)) == 1
        assert pipeline_storage.load_pipeline_run(ids[0])["usage"] == run.usage
    finally:
        for run_id in ids:
            _delete_run(run_id)


def test_the_completed_runs_the_sweep_reads_on_real_sqlite(real_storage):
    """ROADMAP_v3 §115 (ME2). `completed_run_ids`, what the constants sweep
    reads when it is named no run, asked of real SQL: completed runs only,
    oldest first, as ids a stored run can be loaded by."""
    from core.reasoning.base import PipelineRun

    pipeline_storage = _real_pipeline_storage()
    run = PipelineRun(user_query="swept")
    ids = []
    try:
        for status in ("complete", None, "failed", "complete"):
            run_id = pipeline_storage.create_pipeline_run("swept")
            ids.append(run_id)
            pipeline_storage.update_pipeline_run(run_id, run, status=status)
        listed = [run_id for run_id in pipeline_storage.completed_run_ids()
                  if run_id in ids]
        assert listed == [ids[0], ids[3]]
        assert pipeline_storage.load_pipeline_run(listed[0])["status"] == "complete"
    finally:
        for run_id in ids:
            _delete_run(run_id)


def test_a_run_older_than_its_newer_columns_reads_them_as_empty(
        real_storage, tmp_path, monkeypatch):
    """#258, and what measuring it found. `load_pipeline_run` reads the two
    columns §27 and E13 added through `or "[]"`, and both comments gave the
    reason: a row written before the column existed is NULL after
    ensure_columns' ALTER. It is not. The migrator adds each column with
    DEFAULT '[]', and SQLite reads every row older than the ALTER as that
    default -- so the startup a real database goes through never leaves
    the NULL those comments described.

    This builds a database the way one migrated through both batches is.
    `pass_threads_json` arrived on 2026-08-06, before #26 (08-22) carried
    NOT NULL into the migrator, so it was added NULLABLE with its default;
    `candidates_json` arrived on 08-23 and is added here by the real
    startup, NOT NULL. Three facts follow, and each is asserted:

      * the old row reads '[]' in both columns, before any reader runs;
      * a NULL in `pass_threads_json` takes SQL written by hand, and the
        reader's guard is what turns it into [] -- without the guard,
        json.loads(None) raises here;
      * a NULL in `candidates_json` cannot be written at all."""
    from uuid import uuid4

    pipeline_storage = _real_pipeline_storage()
    path = tmp_path / "pre_e13.db"
    old, by_hand = uuid4(), uuid4()
    connection = sqlite3.connect(path)
    try:
        connection.execute(
            "CREATE TABLE pipelinerunrecord ("
            " id CHAR(32) NOT NULL PRIMARY KEY, user_query VARCHAR NOT NULL,"
            " status VARCHAR NOT NULL, claims_json VARCHAR NOT NULL,"
            " trace_json VARCHAR NOT NULL,"
            " coverage_gaps_json VARCHAR NOT NULL,"
            " final_report VARCHAR NOT NULL, started_at DATETIME NOT NULL,"
            " finished_at DATETIME)")
        connection.execute(
            "INSERT INTO pipelinerunrecord VALUES (?, 'pre-§27', 'complete',"
            " '[]', '[]', '[]', '', '2026-08-01 00:00:00.000000',"
            " '2026-08-01 00:01:00.000000')", (old.hex,))
        # §27's ALTER as the migrator wrote it before #26: a default, and
        # nullable.
        connection.execute(
            "ALTER TABLE pipelinerunrecord"
            " ADD COLUMN pass_threads_json VARCHAR DEFAULT '[]'")
        connection.commit()
    finally:
        connection.close()

    engine = _startup_on(path)
    try:
        connection = sqlite3.connect(path)
        try:
            connection.execute(
                "INSERT INTO pipelinerunrecord (id, user_query, status,"
                " claims_json, trace_json, coverage_gaps_json, final_report,"
                " started_at, pass_threads_json) VALUES (?, 'by hand',"
                " 'complete', '[]', '[]', '[]', '',"
                " '2026-08-10 00:00:00.000000', NULL)", (by_hand.hex,))
            connection.commit()
            stored = {row[0]: (row[1], row[2]) for row in connection.execute(
                "SELECT id, pass_threads_json, candidates_json"
                " FROM pipelinerunrecord")}
            with pytest.raises(sqlite3.IntegrityError, match="NOT NULL"):
                connection.execute(
                    "UPDATE pipelinerunrecord SET candidates_json = NULL"
                    " WHERE id = ?", (old.hex,))
        finally:
            connection.close()

        assert stored[old.hex] == ("[]", "[]"), (
            "the migration no longer fills an old row with the column's "
            "default; the guards in load_pipeline_run are now the only "
            "thing between that row and json.loads(None)")
        assert stored[by_hand.hex] == (None, "[]")

        monkeypatch.setattr(pipeline_storage, "engine", engine)
        for run_id in (old, by_hand):
            loaded = pipeline_storage.load_pipeline_run(run_id)
            assert (loaded["pass_threads"], loaded["candidates"]) == ([], [])
            # ROADMAP_v3 §108 (PW5): a run older than its totals has none,
            # which `/usage --run` says as "not recorded".
            assert loaded["usage"] == {}
    finally:
        engine.dispose()


# ---------------------------------------------------------------------------
# ---- #257: a thread older than its kind ------------------------------------
# ---------------------------------------------------------------------------

def test_a_thread_older_than_its_kind_reads_as_a_conversation(
        real_storage, tmp_path, monkeypatch):
    """#257. `get_thread`, `child_threads` and `list_threads` each read
    `kind` as `getattr(t, "kind", None) or THREAD_KIND_CHAT`, and no test
    put a NULL in front of any of them -- deleting all three fallbacks was
    green.

    Measured for this test, the NULL their comments described is not what
    a migration leaves: ensure_columns has added `kind` with DEFAULT
    'chat' since §27 shipped it, so a row older than the column reads
    'chat' out of SQLite before any reader runs. A NULL takes a database
    whose column was added NULLABLE -- first migrated between 2026-08-06
    and #26 on 08-22 -- and SQL written by hand. This builds exactly that
    database and asks every reader about both rows.

    The picker's filter is SQL, so `list_threads()` never meets the NULL
    row at all, while `kind=None` lists it as a conversation. Recorded
    here as what the code does, not as a promise."""
    from uuid import uuid4

    path = tmp_path / "pre26.db"
    old, by_hand, parent = uuid4(), uuid4(), uuid4()
    connection = sqlite3.connect(path)
    try:
        connection.execute(
            "CREATE TABLE conversationthread ("
            " id CHAR(32) NOT NULL PRIMARY KEY,"
            " created_at DATETIME NOT NULL)")
        connection.execute(
            "INSERT INTO conversationthread VALUES (?,"
            " '2026-08-01 00:00:00.000000')", (old.hex,))
        # §27's ALTER as the migrator wrote it before #26.
        connection.execute("ALTER TABLE conversationthread"
                           " ADD COLUMN kind VARCHAR DEFAULT 'chat'")
        connection.commit()
    finally:
        connection.close()

    engine = _startup_on(path)
    try:
        connection = sqlite3.connect(path)
        try:
            connection.execute(
                "INSERT INTO conversationthread (id, created_at, kind,"
                " parent_thread_id) VALUES (?, '2026-08-10 00:00:00.000000',"
                " NULL, ?)", (by_hand.hex, parent.hex))
            connection.commit()
            stored = dict(connection.execute(
                "SELECT id, kind FROM conversationthread"))
        finally:
            connection.close()
        assert stored == {old.hex: "chat", by_hand.hex: None}, (
            "the migration no longer fills an old row with 'chat'; the "
            "readers' fallbacks are now the only thing that does")

        monkeypatch.setattr(real_storage, "engine", engine)
        assert real_storage.get_thread(old)["kind"] == "chat"
        assert real_storage.get_thread(by_hand)["kind"] == "chat"
        assert [(child["id"], child["kind"]) for child in
                real_storage.child_threads(parent)] == [(by_hand, "chat")]
        assert {row["id"]: row["kind"] for row in
                real_storage.list_threads(kind=None)} == {
            old: "chat", by_hand: "chat"}
        assert [row["id"] for row in real_storage.list_threads()] == [old]
    finally:
        engine.dispose()


# ---------------------------------------------------------------------------
# ---- #231: FakeStorage's re-derived queries against the real ones ---------
# ---------------------------------------------------------------------------
#
# tests/test_fake_storage_mirror.py compares the fake's PURE algorithms to
# production's directly. These four are QUERIES -- ORDER BY and WHERE in
# production, a sort and a filter in the fake -- so the only honest
# comparison drives both sides with the same rows, and real rows exist only
# here. Each test gives both sides ONE set of ids and ONE set of timestamps
# and asks about those rows only, because the database is shared.

def _ancient(seconds):
    """A naive timestamp in 1998 -- naive, as the real columns hand them
    back, and old enough to sort below every row other tests write."""
    from datetime import datetime, timedelta
    return datetime(1998, 1, 1) + timedelta(seconds=seconds)


def _column(stamp):
    return None if stamp is None else stamp.strftime("%Y-%m-%d %H:%M:%S.%f")


def _twin_threads(real_storage, monkeypatch, specs):
    """Create `specs` -- [(label, kind, created_at, last_activity_at,
    parent label or None)] -- on real SQLite AND on a FakeStorage, with
    the same ids and the same stamps. Returns (fake, {label: id}).

    The real side takes its ids from create_thread and its stamps by SQL.
    The fake is handed the same ids through `uuid.uuid4`, which its
    create_thread imports at call time, and the same stamps in its own
    fields."""
    import uuid as uuid_module

    from tests.conftest import FakeStorage

    fake, ids = FakeStorage(), {}
    connection = sqlite3.connect(os.environ["APP_DB_PATH"])
    try:
        for label, kind, created, active, parent in specs:
            parent_id = ids[parent] if parent else None
            thread_id = real_storage.create_thread(
                kind=kind, parent_thread_id=parent_id)
            ids[label] = thread_id
            connection.execute(
                "UPDATE conversationthread SET created_at = ?,"
                " last_activity_at = ? WHERE id = ?",
                (_column(created), _column(active), thread_id.hex))
            # Committed per row: an open write here would lock out the
            # real writer's next create_thread.
            connection.commit()
            with monkeypatch.context() as patch:
                patch.setattr(uuid_module, "uuid4", lambda tid=thread_id: tid)
                fake.create_thread(kind=kind, parent_thread_id=parent_id)
            fake._thread_created_at[thread_id] = created
            fake._thread_last_activity[thread_id] = active
    finally:
        connection.close()
    return fake, ids


def test_the_fake_lists_threads_in_the_real_order(real_storage, monkeypatch):
    """`FakeStorage.list_threads` re-derives production's ORDER BY --
    COALESCE(last_activity_at, created_at) DESC, then created_at DESC --
    and its kind filter, and claims both. The rows are chosen so every
    rule decides something: B is newest by activity, C and D TIE on the
    coalesced key and creation breaks it, A was never messaged and falls
    back to creation, and E is machinery only `kind=None` may list."""
    fake, ids = _twin_threads(real_storage, monkeypatch, [
        ("A", "chat", _ancient(1), None, None),
        ("B", "chat", _ancient(0), _ancient(5), None),
        # D BEFORE C, deliberately: both sorts are stable, so a tie
        # written in the order it should come out would pass without the
        # tiebreaker it exists to test.
        ("D", "chat", _ancient(2), _ancient(3), None),
        ("C", "chat", _ancient(3), None, None),
        ("E", "subagent", _ancient(4), None, None),
    ])
    label = {thread_id: name for name, thread_id in ids.items()}

    for kind, expected in (("chat", "BCDA"), (None, "BECDA"),
                           ("subagent", "E")):
        real = "".join(label[row["id"]]
                       for row in real_storage.list_threads(kind=kind)
                       if row["id"] in label)
        mirrored = "".join(label[row["id"]]
                           for row in fake.list_threads(kind=kind))
        assert real == expected, (
            f"production's order for kind={kind!r} is {real}, not "
            f"{expected}; the rows no longer test what they were chosen for")
        assert mirrored == real, (
            f"FakeStorage.list_threads(kind={kind!r}) gives {mirrored} where "
            f"production gives {real}")


def test_the_fake_orders_child_threads_as_the_real_query_does(
        real_storage, monkeypatch):
    """`FakeStorage.child_threads` claims the id tiebreaker "as it is in
    the real query". Five children share one creation instant -- the case
    the tiebreaker exists for, since §47's NA9 lands create_thread calls
    from several threads at once -- and a sixth is earlier, so creation
    decides it. Five, so that ids happening to come out in insertion order
    is a 1-in-120 accident rather than a coin toss."""
    specs = [("P", "chat", _ancient(0), None, None),
             ("late", "subagent", _ancient(9), None, "P")]
    specs += [(f"tied{n}", "subagent", _ancient(5), None, "P")
              for n in range(5)]
    fake, ids = _twin_threads(real_storage, monkeypatch, specs)
    tied = sorted(ids[f"tied{n}"] for n in range(5))

    real = [child["id"] for child in real_storage.child_threads(ids["P"])]
    mirrored = [child["id"] for child in fake.child_threads(ids["P"])]

    assert real == [*tied, ids["late"]], (
        "production no longer orders children by (created_at, id)")
    assert mirrored == real


def test_the_fake_shows_the_memories_the_real_query_shows(real_storage):
    """`FakeStorage.list_memories` re-derives §21 AC6 -- a global memory is
    visible everywhere, a project memory only from its own path -- which
    #28 pushed into SQL. Asked from every vantage point and scope, edge
    included: a project memory with no path, which #28 kept visible to a
    caller with no project, deliberately.

    The fake orders by insertion where production orders by
    (created_at, id); the two agree while rows are stamped in the order
    they are written, which is the only order save_memory has. The stamps
    are set explicitly so a microsecond tie cannot make this a coin toss."""
    from tests.conftest import FakeStorage

    fake = FakeStorage()
    thread = real_storage.create_thread()
    saved = [("twin-g1", "global", None), ("twin-a1", "project", "/twin/a"),
             ("twin-b1", "project", "/twin/b"),
             ("twin-a2", "project", "/twin/a"),
             ("twin-n1", "project", None), ("twin-g2", "global", None)]
    connection = sqlite3.connect(os.environ["APP_DB_PATH"])
    try:
        for second, (content, scope, path) in enumerate(saved):
            memory_id = real_storage.save_memory(
                content, thread, scope=scope, project_path=path)
            connection.execute(
                "UPDATE usermemory SET created_at = ? WHERE id = ?",
                (_column(_ancient(second)), memory_id.hex))
            connection.commit()
            fake.save_memory(content, thread, scope=scope, project_path=path)
    finally:
        connection.close()

    def _twins(memories):
        return [m["content"] for m in memories
                if m["content"].startswith("twin-")]

    for project_path in (None, "/twin/a", "/twin/b", "/twin/elsewhere"):
        for scope in (None, "global", "project"):
            real = _twins(real_storage.list_memories(
                project_path=project_path, scope=scope))
            mirrored = _twins(fake.list_memories(
                project_path=project_path, scope=scope))
            assert mirrored == real, (project_path, scope, real, mirrored)
    assert _twins(real_storage.list_memories(project_path="/twin/a")) == [
        "twin-g2", "twin-a2", "twin-a1", "twin-g1"]


def test_the_fake_marks_the_same_row_failed(real_storage):
    """`FakeStorage.mark_turn_failed` claims "the thread's NEWEST user row,
    and False when it has none" -- production's rule, which orders by
    (created_at, id). Driven with the same rows on both sides, including
    the thread with no user row at all."""
    from uuid import uuid4

    from tests.conftest import FakeStorage

    fake = FakeStorage()
    real_thread, fake_thread = real_storage.create_thread(), \
        fake.create_thread()
    for role, text in (("user", "u1"), ("assistant", "a1"),
                       ("user", "u2"), ("assistant", "a2")):
        content = (text if role == "user"
                   else {"text": text, "tool_calls": []})
        real_storage.save_message(real_thread, role, content)
        fake.save_message(fake_thread, role, content)

    assert real_storage.mark_turn_failed(real_thread, "boom") is True
    assert fake.mark_turn_failed(fake_thread, "boom") is True
    real_marked = [index for index, row in enumerate(
        real_storage.archive_history(real_thread)) if row.get("error")]
    fake_marked = [index for index, row in enumerate(
        fake._ordered_rows(fake_thread)) if row.get("error")]
    assert real_marked == fake_marked == [2]

    quiet_real, quiet_fake = real_storage.create_thread(), \
        fake.create_thread()
    only = {"text": "only", "tool_calls": []}
    real_storage.save_message(quiet_real, "assistant", only)
    fake.save_message(quiet_fake, "assistant", only)
    assert real_storage.mark_turn_failed(quiet_real, "boom") is False
    assert fake.mark_turn_failed(quiet_fake, "boom") is False
    assert real_storage.mark_turn_failed(uuid4(), "boom") is False
    assert fake.mark_turn_failed(uuid4(), "boom") is False


# ---------------------------------------------------------------------------
# ---- ROADMAP_v4 §172: fold digests and unfold on a real database -----------
# ---------------------------------------------------------------------------

def _digests_on(monkeypatch):
    """Through each module's OWN `config`: real_storage swaps `config` in
    sys.modules, so a module imported before or after the swap may hold
    either object, and setting one leaves the other off."""
    from core import fold_digests
    from tools.builtin import unfold
    for module in (fold_digests.config, unfold.config):
        monkeypatch.setattr(module, "COMPACTION_FOLD_DIGESTS", True)


def test_fold_digests_survive_a_real_write_and_unfold_reads_the_archive(
        real_storage, compactor, monkeypatch):
    """FD2 and FD4 against real storage: the digests column round-trips,
    each digest's ids bound exactly its own stretch of MessageLog, and
    unfold returns that stretch as the archive holds it."""
    from core import compaction, fold_digests
    from core.memory import ConversationMemory
    from tools.builtin import unfold

    _digests_on(monkeypatch)
    memory = ConversationMemory()
    _add_turns(memory, 6, "first")
    compaction.compact(memory, "claude-sonnet-5", "ANTHROPIC",
                       current_turn_start=memory.completed_turns(),
                       overrides=OVERRIDES)
    _add_turns(memory, 3, "second")
    compaction.compact(memory, "claude-sonnet-5", "ANTHROPIC",
                       current_turn_start=memory.completed_turns(),
                       overrides=OVERRIDES)

    checkpoint = real_storage.latest_checkpoint(memory.thread_id)
    digests = fold_digests.parsed(checkpoint["digests"])
    assert [fold_digests.label(d) for d in digests] == ["F1", "F2"]
    assert checkpoint["summary_text"] == fold_digests.rendered(digests)

    first = unfold.run({"id": "F1"}, memory=memory)["content"]
    second = unfold.run({"id": "F2"}, memory=memory)["content"]
    # The two recent turns kept out of the first fold go into the second;
    # no turn is in both, and none is lost between them.
    assert "first question 0" in first and "first question 4" not in first
    assert "first question 4" in second and "first question 0" not in second
    assert "second" not in first
    assert [e["id"] for e in memory.extra[unfold.RECORD_KEY]] == ["F1", "F2"]
    assert real_storage.get_thread_extra(memory.thread_id)[
        unfold.RECORD_KEY] == memory.extra[unfold.RECORD_KEY]


def test_unfold_on_a_real_database_reads_only_its_own_thread(
        real_storage, compactor, monkeypatch):
    """FD4's boundary on the real read path: a second thread with no
    digests of its own gets nothing back, however the first is folded."""
    from core import compaction
    from core.memory import ConversationMemory
    from tools.builtin import unfold

    _digests_on(monkeypatch)
    folded = ConversationMemory()
    _add_turns(folded, 6, "secret")
    compaction.compact(folded, "claude-sonnet-5", "ANTHROPIC",
                       current_turn_start=folded.completed_turns(),
                       overrides=OVERRIDES)
    other = ConversationMemory()
    _add_turns(other, 1, "other")

    result = unfold.run({"id": "F1"}, memory=other)

    assert "nothing to unfold" in result["error"]
    assert "secret" not in json.dumps(result)
