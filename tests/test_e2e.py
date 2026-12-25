"""
test_e2e.py

End-to-end tests for the CLI entry point (ROADMAP §1): the full wiring
from main.py's run_chat / run_research through RunAgentLoop._run,
ConversationMemory persistence, and tool dispatch -- with mocked LLM
responses and mocked tool results (offline, no API keys).

Chat mode test: multi-turn conversation with a tool call in turn 1,
thread_id carried through to turn 2, clean exit on EOF.

Research mode test: run_research prints the pipeline's final report,
trace log, and run id.
"""

from unittest.mock import ANY
from uuid import uuid4

import pytest

from core.reasoning.base import PipelineRun
from main import run_chat, run_research
from tests.conftest import make_model_response, make_stream_from_response

# ===========================================================================
# ---- Chat mode: multi-turn with tool use ----------------------------------
# ===========================================================================

def test_chat_mode_e2e_multi_turn_with_tool_use(mocker, capsys, fake_storage,
                                                cli_stdin):
    """Full chat-mode wiring: argparse entry -> run_chat ->
    run_agent_conversation -> _run -> call_model (mocked) -> tool
    dispatch (mocked) -> response printed -> second turn resumes the
    same thread -> EOF exits cleanly.

    Turn 1: user asks "What time is it?" -> model calls get_time ->
            tool returns a result -> model says "The current UTC time is..."
    Turn 2: user says "Thanks!" -> model says "You're welcome!"
    Turn 3: EOF -> exit.

    Uses the fake_storage fixture (from tests/conftest.py) to replace
    the storage layer -- the fake sqlmodel's select().where().order_by()
    chain doesn't support the full query get_session_history needs, and
    the storage layer is already covered by test_memory_write_through.py.
    Everything else (CLI dispatch, ConversationMemory, _run loop, tool
    dispatch, stdout) runs for real.

    Verifies:
    - Thread id is printed after the first response.
    - Both agent responses appear in stdout.
    - The tool was dispatched (registry.dispatch called once).
    - The second turn reuses the same thread_id (multi-turn resume).
    - Messages were persisted write-through (fake_storage.saved_messages).
    """
    # --- Mock the LLM layer ---
    mocker.patch("core.loop.api_initialization", return_value=object())

    tool_call_response = make_model_response(
        text="",
        tool_calls=[{"id": "tc_01", "name": "get_time", "input": {}}],
        usage={"input_tokens": 50, "output_tokens": 20},
    )
    turn1_answer = make_model_response(
        text="The current UTC time is 2026-07-27 12:00:00.",
        usage={"input_tokens": 80, "output_tokens": 30},
    )
    turn2_answer = make_model_response(
        text="You're welcome!",
        usage={"input_tokens": 40, "output_tokens": 10},
    )
    _responses = [tool_call_response, turn1_answer, turn2_answer]
    _call_idx = {"n": 0}
    def _fake_stream(*args, **kwargs):
        resp = _responses[_call_idx["n"]]
        _call_idx["n"] += 1
        yield from make_stream_from_response(resp)()
    mock_call_model_stream = mocker.patch(
        "core.loop.call_model_stream",
        side_effect=_fake_stream,
    )

    # --- Mock the tool dispatch ---
    from tools.registry import registry
    mock_dispatch = mocker.patch.object(
        registry, "dispatch",
        return_value={"result": "2026-07-27T12:00:00Z"},
    )

    # --- Type two messages at the CLI's one reader, then let it EOF ---
    cli_stdin("What time is it?", "Thanks!")

    # --- Suppress configure_logging filesystem side effects ---
    mocker.patch("main.configure_logging")

    # --- Run ---
    run_chat(thread_id=None, provider_name="ANTHROPIC", model="test-model")

    # --- Verify stdout ---
    out = capsys.readouterr().out

    # Thread id printed after the first response.
    assert "[thread:" in out, f"Thread id should be printed. Output:\n{out}"

    # Both agent responses appear.
    assert "The current UTC time is 2026-07-27 12:00:00." in out
    assert "You're welcome!" in out

    # Clean exit message.
    assert "Exiting." in out

    # --- Verify call counts ---
    # 3 call_model_stream calls: tool-call response, turn-1 answer, turn-2 answer.
    assert mock_call_model_stream.call_count == 3, (
        f"Expected 3 call_model_stream calls (tool + turn1 + turn2), "
        f"got {mock_call_model_stream.call_count}"
    )

    # Tool dispatched exactly once (the get_time call in turn 1).
    assert mock_dispatch.call_count == 1
    # §15/§18: the loop forwards its ToolContext (None here -- no agent
    # active) and its RunInfo (parent_run) to every dispatch call.
    mock_dispatch.assert_called_once_with(
        "get_time", {}, context=None, approval_callback=None, approval_prompt=None, parent_run=ANY,
        response_channel=None, signoff=None, memory=ANY, activity=None,
        # ROADMAP_v3 61 (CN7/CN10). ANY, and then asserted by TYPE
        # below: this test drives the real CLI chat turn, which
        # builds a token per turn, so the useful claim is not that
        # the argument is present but that the SHELL'S OWN token is
        # what reached the tool layer. A spawn inside this call
        # inherits it from here, which is how Ctrl+C stops a child.
        cancel=ANY,
        # §47: the model's own id for this call reaches dispatch, so a
        # tool that creates something durable can record which call
        # created it.
        call_id="tc_01")
    # ...and it is a real CancelToken rather than whatever ANY
    # would also have accepted.
    from core.cancel import CancelToken

    assert isinstance(mock_dispatch.call_args.kwargs["cancel"],
                      CancelToken)

    # --- Verify multi-turn thread resume ---
    # call_model_stream is called with memory.messages as the 4th positional
    # arg. Turn 2's call should have MORE messages than turn 1's (the
    # conversation grew: user + assistant(tool_call) + tool_result +
    # assistant(answer) + user("Thanks!")).
    turn1_messages = mock_call_model_stream.call_args_list[0][0][3]
    turn2_first_call_messages = mock_call_model_stream.call_args_list[2][0][3]
    assert len(turn2_first_call_messages) > len(turn1_messages), (
        f"Turn 2 should have more messages than turn 1 "
        f"(multi-turn resume). Turn 1: {len(turn1_messages)}, "
        f"Turn 2: {len(turn2_first_call_messages)}"
    )

    # --- Verify write-through persistence ---
    # Turn 1: user msg + assistant(tool_call) + tool result + assistant(answer) = 4
    # Turn 2: user msg + assistant(answer) = 2
    # Total saved: 6 messages across both turns.
    assert len(fake_storage.saved_messages) == 6, (
        f"Expected 6 persisted messages (4 from turn 1 + 2 from turn 2), "
        f"got {len(fake_storage.saved_messages)}"
    )
    # All messages went to the same thread (multi-turn, not two separate threads).
    thread_ids_used = {m[0] for m in fake_storage.saved_messages}
    assert len(thread_ids_used) == 1, (
        f"All messages should go to one thread, got {len(thread_ids_used)} distinct ids"
    )


# ===========================================================================
# ---- Research mode: prints report + trace ---------------------------------
# ===========================================================================

def _events_for(run):
    """The PipelineEvent stream a canned run would have produced (§22).

    run_research ITERATES stream_deep_research_pipeline now, and prints
    each trace line as its event arrives -- the end-of-run trace dump is
    exactly what §22 removed. So a double that only hands back the run
    would leave stdout with no trace at all, and the assertions below
    would fail for the right reason rather than passing vacuously.
    """
    from core.reasoning.events import PipelineEvent
    for line in run.trace:
        yield PipelineEvent(kind="trace_line", text=line)
    yield PipelineEvent(kind="run_complete", run=run)


def test_research_mode_e2e_prints_report_and_trace(mocker, capsys):
    """Full research-mode wiring: run_research -> stream_deep_research_pipeline
    (mocked at the pipeline level -- the pipeline's internals are covered
    by test_orchestrator.py) -> write_run_artifacts (mocked -- the writer
    is covered by test_output_writer.py) -> prints final report, trace
    lines, run id, and artifacts path.

    Verifies:
    - The pipeline is called with the correct query/model/provider.
    - write_run_artifacts is called with the pipeline's run.
    - The final report appears in stdout.
    - Trace lines appear in stdout.
    - The run id and artifacts path are printed.
    """
    known_run_id = uuid4()

    canned_run = PipelineRun(user_query="What is quantum computing?")
    canned_run.run_id = known_run_id
    canned_run.final_report = "Quantum computing leverages qubits and superposition."
    canned_run.log("Pass 0: plan produced.")
    canned_run.log("Pass 1: initial generation complete.")
    canned_run.log("Final synthesis complete.")

    mock_pipeline = mocker.patch(
        "core.reasoning.orchestrator.stream_deep_research_pipeline",
        side_effect=lambda **kw: _events_for(canned_run),
    )

    fake_output_dir = f"./output/{known_run_id}"
    mock_writer = mocker.patch(
        "core.reasoning.output_writer.write_run_artifacts",
        return_value=fake_output_dir,
    )

    run_research("What is quantum computing?", "ANTHROPIC", "test-model")

    # --- Verify the pipeline was called correctly ---
    # §14: run_research forwards the settings.json ensemble knobs
    # (None here = fall back to config.py defaults inside the pipeline)
    mock_pipeline.assert_called_once_with(
        user_query="What is quantum computing?",
        model="test-model",
        provider_name="ANTHROPIC",
        ensemble_mode=None,
        ensemble_n=None,
        # §25: None is the default and the status quo -- no grants, nobody
        # to ask, every approval-gated tool hidden from every pass. Asserted
        # positionally here rather than left out, so a future default of
        # "grant something" cannot slip through this test unnoticed.
        authorization=None,
        # §20: same reasoning. review=None means nothing can be applied
        # (V6) and subagent_review=None defers to config.SUBAGENT_REVIEW,
        # which is False -- so a default research run is unchanged. Both
        # asserted so a future default of "review and apply" cannot slip
        # through unnoticed.
        review=None,
        subagent_review=None,
        # Batch 25 (#139): the CLI resolves effort beside provider/model
        # and forwards it. None here -- this test drives run_research
        # directly with no effort argument, and None is the parameter's
        # "send nothing" value, asserted so a future default of "always
        # force a level at this seam" cannot slip through unnoticed.
        effort=None,
        # ROADMAP_v3 §98: a query starts a NEW run. A resume id here would
        # mean run_research picked a run up that nobody named.
        resume=None,
        # ROADMAP_v3 §113 (WT5): nobody to ask about sources, and not
        # unattended -- the parameters' own defaults, forwarded.
        ask=None,
        unattended=False,
        # ROADMAP_v3 §113 (WT2): a full run, not a scout.
        scout=False,
    )

    # --- Verify write_run_artifacts was called with the run ---
    mock_writer.assert_called_once_with(canned_run)

    # --- Verify stdout ---
    out = capsys.readouterr().out

    # Final report printed.
    assert "Quantum computing leverages qubits and superposition." in out

    # Trace lines printed.
    assert "Pass 0: plan produced." in out
    assert "Pass 1: initial generation complete." in out
    assert "Final synthesis complete." in out

    # Run id printed.
    assert str(known_run_id) in out

    # Artifacts path printed.
    assert "Full artifacts written to:" in out
    assert fake_output_dir in out


# ===========================================================================
# ---- Audit fixes: error handling ------------------------------------------
# ===========================================================================

def test_chat_mode_survives_api_error(mocker, capsys, fake_storage, cli_stdin):
    """If run_agent_conversation raises (API key missing, network error,
    bad thread id), the chat loop must print the error and continue --
    NOT crash the interactive session. The user can retry or exit cleanly.
    """
    from core.loop import RunAgentLoop

    mocker.patch("main.configure_logging")
    cli_stdin("hello")

    # First call raises; the loop should catch it and continue to the
    # next read (EOF -> exit).
    mocker.patch.object(
        RunAgentLoop, "run_agent_conversation",
        side_effect=RuntimeError("API key missing"),
    )

    run_chat(thread_id=None, provider_name="ANTHROPIC", model="test-model")

    out = capsys.readouterr().out
    assert "[Error: API key missing]" in out, (
        f"Error should be printed, not crash the session. Output:\n{out}"
    )
    assert "Exiting." in out, (
        f"Session should exit cleanly after the error. Output:\n{out}"
    )


def test_research_mode_prints_report_when_artifacts_fail(mocker, capsys):
    """If write_run_artifacts raises (disk full, permission denied), the
    report and trace must STILL be printed -- the user waited for the
    pipeline; they should see the result even if the files can't be
    written. A warning about the artifact failure is printed instead.
    """
    known_run_id = uuid4()

    canned_run = PipelineRun(user_query="test query")
    canned_run.run_id = known_run_id
    canned_run.final_report = "The answer is 42."
    canned_run.log("Pass 0: plan produced.")

    mocker.patch(
        "core.reasoning.orchestrator.stream_deep_research_pipeline",
        side_effect=lambda **kw: _events_for(canned_run),
    )
    mocker.patch(
        "core.reasoning.output_writer.write_run_artifacts",
        side_effect=OSError("disk full"),
    )

    run_research("test query", "ANTHROPIC", "test-model")

    out = capsys.readouterr().out

    # Report is printed despite artifact failure.
    assert "The answer is 42." in out
    # Trace is printed.
    assert "Pass 0: plan produced." in out
    # Warning about the artifact failure.
    assert "[Warning: could not write artifacts:" in out
    assert "disk full" in out
    # "Full artifacts written to:" should NOT appear (no artifacts written).
    assert "Full artifacts written to:" not in out


def test_research_mode_survives_pipeline_failure(mocker, capsys):
    """If stream_deep_research_pipeline raises, run_research must print the
    error, log the traceback, and exit non-zero -- not crash with an
    unhandled traceback."""
    mocker.patch(
        "core.reasoning.orchestrator.stream_deep_research_pipeline",
        side_effect=RuntimeError("provider unreachable"),
    )

    with pytest.raises(SystemExit) as exc_info:
        run_research("test query", "ANTHROPIC", "test-model")

    assert exc_info.value.code == 1

    out = capsys.readouterr().out
    assert "Pipeline failed: provider unreachable" in out
    assert "If any partial results were persisted" in out
