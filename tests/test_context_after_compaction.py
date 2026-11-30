"""
test_context_after_compaction.py

ROADMAP_v3 §128 (batch 303): the context figure after a fold, and after a
call that reported no usage.

The owner reported that after compaction the sidebar's `ctx` kept the
figure from before it, with no word of an error, so whether the fold went
through could not be told; it moved only after a later exchange. Verified
in the code before anything was built: `last_input_tokens` is written only
by `record_input_tokens`, after a model call, and compaction never touched
it, so the sidebar -- and §21's trigger, which reads the same number --
kept the size of a conversation that no longer existed until the next
call returned, and `/compact` in the TUI did not redraw the line at all.
And a call whose provider reported no input count wrote nothing, so a
thread that moved to such a provider kept an earlier provider's figure for
good.

  CX1  the figure is an estimate, marked as one, until a call measures it;
       a measurement clears the mark, a zero does not
  CX2  a fold sets it at once -- the last measurement, less the estimated
       view that went, plus the one that replaced it -- and says so in the
       fold's own line; `/compact` redraws the sidebar
  CX3  a call that reported no input count replaces the old figure with an
       estimate of what the thread now holds
  CX4  both shells mark an estimated figure: the sidebar `ctx ~N…,
       estimated`, the CLI's stopped-early figures `(estimated)`
"""

from types import SimpleNamespace

import pytest

from core import compaction, config_loader
from core.memory import INPUT_ESTIMATED, ConversationMemory
from tests.conftest import FakeMemory, make_model_response, make_stream_sequence

OVERRIDES = {"keep_recent_turns": 2, "keep_recent_tokens": 1,
             "trigger_tokens": 1000, "warning_margin_tokens": 100,
             "strategy": "rederive"}


class _Resp:
    def __init__(self, text="", tool_calls=()):
        self.text = text
        self.tool_calls = list(tool_calls)


def _thread(memory, turns=6, body="x" * 400):
    for index in range(turns):
        memory.add_user_message(f"question {index} {body}")
        memory.add_assistant_message(_Resp(f"answer {index} {body}"))


@pytest.fixture(autouse=True)
def _real_agents(real_harness_tier):
    """The compactor is a real harness-tier agent (test_compaction.py's
    reason)."""
    config_loader.initialize(str(real_harness_tier))
    yield
    config_loader.reset()
    compaction._set_compacting(False)


@pytest.fixture
def summary(mocker):
    """The compactor answers with one short summary."""
    answer = SimpleNamespace(text="A short summary.",
                             thread_id="compactor-thread")
    mocker.patch("core.loop.RunAgentLoop.run_agent_conversation",
                 return_value=answer)
    mocker.patch("core.loop.RunAgentLoop.continue_conversation",
                 return_value=answer)


# ===========================================================================
# ---- CX1: an estimate is marked until a call measures it -------------------
# ===========================================================================

class TestTheMark:

    def test_an_estimate_is_marked(self, fake_storage):
        memory = ConversationMemory()
        memory.record_input_estimate(12_000)
        assert memory.last_input_tokens == 12_000
        assert memory.input_tokens_estimated

    def test_a_measurement_clears_it(self, fake_storage):
        memory = ConversationMemory()
        memory.record_input_estimate(12_000)
        memory.record_input_tokens(13_500)
        assert memory.last_input_tokens == 13_500
        assert not memory.input_tokens_estimated

    def test_a_zero_clears_nothing(self, fake_storage):
        """D21's guard holds for the estimate as for a measurement."""
        memory = ConversationMemory()
        memory.record_input_estimate(12_000)
        memory.record_input_tokens(0)
        assert memory.last_input_tokens == 12_000
        assert memory.input_tokens_estimated

    def test_it_is_persisted_beside_the_figure(self, fake_storage):
        memory = ConversationMemory()
        memory.record_input_estimate(12_000)
        again = ConversationMemory(thread_id=memory.thread_id)
        assert again.last_input_tokens == 12_000
        assert again.input_tokens_estimated

    def test_a_measured_thread_is_not_marked(self, fake_storage):
        memory = ConversationMemory()
        memory.record_input_tokens(41_000)
        assert not memory.input_tokens_estimated
        assert INPUT_ESTIMATED not in fake_storage.get_thread(
            memory.thread_id)["extra_data"]


# ===========================================================================
# ---- CX2: a fold sets the figure at once -----------------------------------
# ===========================================================================

class TestAFold:

    def test_the_figure_moves_the_moment_the_fold_is_made(
            self, fake_storage, summary):
        """The owner's report. Before: still 100,000 after the fold, at the
        sidebar and at the trigger, until the next call returned."""
        memory = ConversationMemory()
        _thread(memory)
        memory.record_input_tokens(100_000)
        before = compaction.estimated_tokens(memory.messages)

        outcome = compaction.compact(memory, "claude-sonnet-5", "ANTHROPIC",
                                     overrides=OVERRIDES)

        after = compaction.estimated_tokens(memory.messages)
        assert outcome["status"] == "folded"
        assert after < before
        assert memory.last_input_tokens == 100_000 - (before - after)
        assert memory.input_tokens_estimated

    def test_the_fold_says_what_it_is_now(self, fake_storage, summary):
        memory = ConversationMemory()
        _thread(memory)
        memory.record_input_tokens(100_000)
        outcome = compaction.compact(memory, "claude-sonnet-5", "ANTHROPIC",
                                     overrides=OVERRIDES)
        assert outcome["text"].endswith(
            f"; the thread is now about {memory.last_input_tokens:,} tokens, "
            f"estimated until the next call measures it")

    def test_an_unmeasured_thread_is_given_the_view_s_estimate(
            self, fake_storage, summary):
        memory = ConversationMemory()
        _thread(memory)
        compaction.compact(memory, "claude-sonnet-5", "ANTHROPIC",
                           overrides=OVERRIDES)
        assert memory.last_input_tokens == compaction.estimated_tokens(
            memory.messages)
        assert memory.input_tokens_estimated

    def test_never_below_what_is_left(self, fake_storage, summary):
        """A measurement smaller than the estimate it is compared with -- a
        provider that counts differently -- does not go under the view."""
        memory = ConversationMemory()
        _thread(memory)
        memory.record_input_tokens(10)
        compaction.compact(memory, "claude-sonnet-5", "ANTHROPIC",
                           overrides=OVERRIDES)
        assert memory.last_input_tokens == compaction.estimated_tokens(
            memory.messages)

    def test_the_trigger_reads_the_new_figure(self, fake_storage, summary):
        """The stale figure kept the trigger open after a fold. Now the
        next evaluation asks the folded size, and it is below the
        trigger."""
        memory = ConversationMemory()
        _thread(memory)
        memory.record_input_tokens(5_000)
        compaction.compact(memory, "claude-sonnet-5", "ANTHROPIC",
                           overrides=OVERRIDES)
        assert memory.last_input_tokens < 5_000

    def test_nothing_folded_moves_nothing(self, fake_storage):
        """Control: a thread with nothing foldable keeps its measurement."""
        memory = ConversationMemory()
        memory.add_user_message("one question")
        memory.record_input_tokens(41_000)
        outcome = compaction.compact(memory, "claude-sonnet-5", "ANTHROPIC",
                                     overrides=OVERRIDES)
        assert outcome["status"] != "folded"
        assert memory.last_input_tokens == 41_000
        assert not memory.input_tokens_estimated


# ===========================================================================
# ---- CX3: a call that reported no input count -------------------------------
# ===========================================================================

@pytest.fixture
def turn(mocker):
    """One loop turn under a scripted provider (test_reasoning_only.py's
    shape)."""
    from core.loop import RunAgentLoop

    mocker.patch("core.loop.api_initialization", return_value=object())

    def run(memory, response):
        mocker.patch("core.loop.call_model_stream",
                     side_effect=make_stream_sequence(response))
        return list(RunAgentLoop._run(
            memory=memory, system_prompt="ignored",
            provider_name="LOCAL", model="m", context=None, max_steps=3))
    return run


def _answer(usage, unreported=()):
    response = make_model_response(text="done")
    response.usage = usage
    response.usage_unreported = unreported
    return response


class TestACallThatReportedNoUsage:

    def test_the_old_figure_gives_way_to_an_estimate(self, turn):
        """The owner's other case: a thread measured at 180,000 by one
        provider, carried on with one that reports no usage, kept 180,000
        for good, at the sidebar and at the trigger."""
        memory = FakeMemory()
        memory.last_input_tokens = 180_000
        turn(memory, _answer({"input_tokens": 0, "output_tokens": 0},
                             ("input_tokens", "output_tokens")))
        assert memory.recorded_estimates == [
            compaction.estimated_tokens(memory.messages)]
        assert memory.recorded_tokens == []
        assert memory.input_tokens_estimated
        assert memory.last_input_tokens != 180_000

    def test_a_measured_call_is_recorded_as_before(self, turn):
        memory = FakeMemory()
        turn(memory, _answer({"input_tokens": 9_000, "output_tokens": 10}))
        assert memory.recorded_tokens == [9_000]
        assert memory.recorded_estimates == []
        assert not memory.input_tokens_estimated

    def test_an_unreported_output_count_alone_is_still_a_measurement(
            self, turn):
        memory = FakeMemory()
        turn(memory, _answer({"input_tokens": 9_000, "output_tokens": 0},
                             ("output_tokens",)))
        assert memory.recorded_tokens == [9_000]
        assert memory.recorded_estimates == []


# ===========================================================================
# ---- CX4: both shells mark it ------------------------------------------------
# ===========================================================================

def _line_text(widget) -> str:
    rendered = widget.render()
    return getattr(rendered, "plain", None) or str(rendered)


class TestTheSidebar:

    def test_an_estimate_reads_as_one(self):
        from tui.widgets import UsageLine

        line = UsageLine()
        line.update_usage(118_000, 41_000, 180_000, False, 200_000,
                          estimated=True)
        assert "ctx ~41k/200k (fold 180k), estimated · billed 118k" in \
            _line_text(line)

    def test_a_measurement_reads_as_before(self):
        from tui.widgets import UsageLine

        line = UsageLine()
        line.update_usage(118_000, 41_000, 180_000, False, 200_000)
        text = _line_text(line)
        assert "ctx 41k/200k (fold 180k) · billed 118k" in text
        assert "estimated" not in text

    def test_the_mark_alone_redraws_the_line(self):
        """The change-guard's key carries it: a measurement that lands on
        the same number as the estimate still clears the mark."""
        from tui.widgets import UsageLine

        line = UsageLine()
        line.update_usage(118_000, 41_000, 180_000, False, 200_000,
                          estimated=True)
        line.update_usage(118_000, 41_000, 180_000, False, 200_000)
        assert "estimated" not in _line_text(line)

    @pytest.mark.asyncio
    async def test_the_app_passes_the_mark(self):
        from tui.app import VenastineApp

        app = VenastineApp("ANTHROPIC", "claude-sonnet-5", {})
        async with app.run_test() as pilot:
            app._memory = SimpleNamespace(billed_tokens=118_000,
                                          last_input_tokens=41_000,
                                          input_tokens_estimated=True)
            app.refresh_usage_line()
            await pilot.pause()
            assert "ctx ~41k" in _line_text(app._usage_line)
            assert "estimated" in _line_text(app._usage_line)

    @pytest.mark.asyncio
    async def test_compact_redraws_the_line(self, mocker):
        """CX2: the TUI's /compact redrew nothing, so the figure waited for
        the next turn's first event."""
        from tui.app import VenastineApp, _cmd_compact

        app = VenastineApp("ANTHROPIC", "claude-sonnet-5", {})
        async with app.run_test() as pilot:
            memory = SimpleNamespace(thread_id="t", billed_tokens=118_000,
                                     last_input_tokens=180_000,
                                     input_tokens_estimated=False)
            app._memory = memory

            def fold(target, *args, **kwargs):
                target.last_input_tokens = 41_000
                target.input_tokens_estimated = True
                return {"status": "folded", "kind": "compaction",
                        "text": "12 earlier messages compacted into a summary"}

            mocker.patch.object(type(app), "memory",
                                new_callable=mocker.PropertyMock,
                                return_value=memory)
            mocker.patch("core.compaction.compact", side_effect=fold)
            _cmd_compact(app, "")
            await app.workers.wait_for_complete()
            await pilot.pause()
            assert "ctx ~41k" in _line_text(app._usage_line)


class TestTheCli:
    """The CLI's figures are its only `ctx` (test_spend_and_size.py's
    TestCliEarlyStopLine), so that is where the mark goes."""

    def _stopped_turn(self, mocker, cli_stdin, memory):
        import main

        response = make_model_response(
            text="cut", stop_reason="token_budget_exceeded",
            turn_billed_tokens=5_000)
        response.thread_id = memory.thread_id
        mocker.patch.object(main.RunAgentLoop, "run_agent_conversation",
                            return_value=response)
        cli_stdin("hello")
        main.run_chat(response.thread_id, "ANTHROPIC", "m")

    def test_an_estimate_says_so(self, mocker, capsys, fake_storage,
                                 cli_stdin):
        memory = ConversationMemory()
        memory.add_user_message("q")
        memory.record_input_estimate(41_000)
        self._stopped_turn(mocker, cli_stdin, memory)
        assert ("billed 5,000 this turn · ctx ~41,000 (estimated)"
                in capsys.readouterr().out)

    def test_a_measurement_reads_as_before(self, mocker, capsys,
                                           fake_storage, cli_stdin):
        memory = ConversationMemory()
        memory.add_user_message("q")
        memory.record_input_tokens(41_000)
        self._stopped_turn(mocker, cli_stdin, memory)
        out = capsys.readouterr().out
        assert "billed 5,000 this turn · ctx ~41,000" in out
        assert "(estimated)" not in out
