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
  CX2  a fold sets it at once and says so in the fold's own line; `/compact`
       redraws the sidebar. As amended (docs/devlog/YahyaHammad/
       context-after-a-fold.md): what is left, at the characters a token came
       to on the last call the provider counted. It was the last measurement
       less the estimated view that went, which the owner found 3 to 6 times
       too high on two models that are sent their reasoning back
  CX3  a call that reported no input count replaces the old figure with an
       estimate of what the thread now holds
  CX4  both shells mark an estimated figure: the sidebar `ctx ~N…,
       estimated`, the CLI's stopped-early figures `(estimated)`
"""

import json
import random
import re
from types import SimpleNamespace

import pytest

from core import client, compaction, config_loader
from core.memory import (
    INPUT_ESTIMATED,
    INPUT_MEASURED_CALL,
    ConversationMemory,
)
from tests.conftest import FakeMemory, make_model_response, make_stream_sequence

OVERRIDES = {"keep_recent_turns": 2, "keep_recent_tokens": 1,
             "trigger_tokens": 1000, "warning_margin_tokens": 100,
             "strategy": "rederive"}


class _Resp:
    def __init__(self, text="", tool_calls=(), thinking=None):
        self.text = text
        self.tool_calls = list(tool_calls)
        self.thinking = thinking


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
        assert after < memory.last_input_tokens < 100_000
        assert memory.input_tokens_estimated

    def test_what_is_left_is_priced_at_the_last_count(
            self, fake_storage, summary):
        """CX2 as amended. 2 characters a token on the last call, so 2
        characters a token on what the fold left, the system prompt and the
        tools included."""
        memory = ConversationMemory()
        _thread(memory)
        memory.record_input_tokens(50_000, {"chars": 100_000, "fixed": 30_000})
        compaction.compact(memory, "claude-sonnet-5", "ANTHROPIC",
                           overrides=OVERRIDES)
        left = compaction._chars(memory.messages)
        assert memory.last_input_tokens == (30_000 + left) // 2

    def test_a_thread_counted_before_calls_were_kept_is_scaled_by_its_view(
            self, fake_storage, summary):
        """A thread resumed from an earlier version: a count, and nothing on
        what it was a count of."""
        memory = ConversationMemory()
        _thread(memory)
        memory.record_input_tokens(100_000)
        before = compaction._chars(memory.messages)
        compaction.compact(memory, "claude-sonnet-5", "ANTHROPIC",
                           overrides=OVERRIDES)
        after = compaction._chars(memory.messages)
        assert memory.last_input_tokens == 100_000 * after // before

    def test_a_second_fold_is_priced_at_the_count_not_at_the_first_estimate(
            self, fake_storage, summary):
        """Two folds with no call between them, on a thread resumed after the
        first: both read the one call that was counted."""
        memory = ConversationMemory()
        _thread(memory)
        call = {"chars": 100_000, "fixed": 30_000}
        memory.record_input_tokens(50_000, call)
        compaction.compact(memory, "claude-sonnet-5", "ANTHROPIC",
                           overrides=OVERRIDES)
        memory = ConversationMemory(thread_id=memory.thread_id)
        assert memory.last_measured_call == {"tokens": 50_000, **call}

        _thread(memory, turns=4)
        outcome = compaction.compact(memory, "claude-sonnet-5", "ANTHROPIC",
                                     overrides=OVERRIDES)
        assert outcome["status"] == "folded"
        left = compaction._chars(memory.messages)
        assert memory.last_input_tokens == (30_000 + left) // 2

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

    def test_the_call_the_old_figure_came_from_goes_with_it(
            self, turn, fake_storage):
        """The next fold would price the thread by a provider it has left."""
        memory = ConversationMemory()
        memory.add_user_message("q")
        memory.record_input_tokens(180_000, {"chars": 9, "fixed": 1})
        turn(memory, _answer({"input_tokens": 0, "output_tokens": 0},
                             ("input_tokens", "output_tokens")))
        assert memory.last_measured_call is None
        assert INPUT_MEASURED_CALL not in fake_storage.get_thread(
            memory.thread_id)["extra_data"]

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
# ---- CX2 as amended: the size of a counted call, and how close a fold comes --
# ===========================================================================

ECHO, PLAIN = "ECHO_PROVIDER", "PLAIN_PROVIDER"
MODEL = "a-model"


@pytest.fixture
def providers(monkeypatch):
    monkeypatch.setattr(client, "load_provider_data", lambda: {
        ECHO: {"is_v1_compatible": True, "echoes_reasoning": True},
        PLAIN: {"is_v1_compatible": True, "echoes_reasoning": False}})


def _thinking(provider, text, model=MODEL):
    """One turn's stored reasoning, in the block that provider's branch of
    `call_model_stream` keeps."""
    block = {
        "ANTHROPIC": {"type": "thinking", "thinking": text, "signature": "s"},
        "CHATGPT": {"type": "reasoning",
                    "summary": [{"type": "summary_text", "text": text}]},
    }.get(provider, {"type": "reasoning", "text": text})
    return {"provider": provider, "model": model, "blocks": [block]}


def _wire(messages, provider, model=MODEL):
    """The messages as `call_model_stream` sends them, as text."""
    entry = client.load_provider_data().get(provider, {})
    return json.dumps(client._messages_for_provider(
        provider, messages, model, entry.get("echoes_reasoning", False)))


class TestTheReasoningThatIsSent:

    @pytest.mark.parametrize("wrote, sent_to, model, travels", [
        (ECHO, ECHO, MODEL, True),
        (PLAIN, PLAIN, MODEL, False),
        ("ANTHROPIC", "ANTHROPIC", MODEL, True),
        ("CHATGPT", "CHATGPT", MODEL, True),
        (ECHO, ECHO, "another-model", False),
        (ECHO, "ANTHROPIC", MODEL, False),
    ])
    def test_it_is_counted_exactly_where_it_travels(
            self, providers, wrote, sent_to, model, travels):
        """Held against the request itself, so a route whose rule changes
        fails here rather than miscounting in silence."""
        text = "because of this " * 50
        messages = [{"role": "user", "content": "q"},
                    {"role": "assistant", "text": "a", "tool_calls": [],
                     "thinking": _thinking(wrote, text)}]
        assert (text in _wire(messages, sent_to, model)) is travels
        counted = client.sent_reasoning_chars(sent_to, model, messages)
        if travels:
            assert len(text) <= counted < len(text) + 200
        else:
            assert counted == 0

    def test_a_google_signature_is_counted(self):
        messages = [{"role": "assistant", "text": "", "thinking": {
            "provider": "GOOGLE", "model": MODEL, "blocks": [
                {"type": "thought_signature", "call_id": "c",
                 "signature": "A" * 400}]}}]
        assert client.sent_reasoning_chars("GOOGLE", MODEL, messages) >= 400

    def test_none_of_the_folded_reasoning_goes_back(
            self, fake_storage, summary, providers):
        """The owner's question: is the reasoning from before the fold sent
        again after it? No: the turns that stayed carry theirs, and nothing
        else does."""
        memory = ConversationMemory()
        for index in range(6):
            memory.add_user_message(f"question {index} " + "x" * 400)
            memory.add_assistant_message(_Resp(
                f"answer {index}",
                thinking=_thinking(ECHO, f"reasoning-{index}")))
        assert all(f"reasoning-{i}" in _wire(memory.messages, ECHO)
                   for i in range(6))

        compaction.compact(memory, MODEL, ECHO, overrides=OVERRIDES)

        for view in (memory, ConversationMemory(thread_id=memory.thread_id)):
            sent = _wire(view.messages, ECHO)
            assert [i for i in range(6) if f"reasoning-{i}" in sent] == [4, 5]


class TestACountedCallIsKeptWithItsSize:

    def test_the_loop_keeps_what_the_call_was_sent(self, mocker, fake_storage,
                                                   providers):
        """The system prompt, the tools and the reasoning included. Not the
        reply, which joins the thread before the count is recorded and which
        the count does not cover."""
        from core.loop import RunAgentLoop

        memory = ConversationMemory()
        memory.add_user_message("the question")
        memory.add_assistant_message(
            _Resp("an answer", thinking=_thinking(ECHO, "because " * 90)))
        memory.add_user_message("another")
        thread = compaction._chars(memory.messages) + len("because " * 90)
        response = _answer({"input_tokens": 9_000, "output_tokens": 10})
        response.text = "a long reply " * 500
        mocker.patch("core.loop.api_initialization", return_value=object())
        call_model = mocker.patch("core.loop.call_model_stream",
                                  side_effect=make_stream_sequence(response))
        list(RunAgentLoop._run(
            memory=memory, system_prompt="be brief", provider_name=ECHO,
            model=MODEL, context=None, max_steps=3))

        tools = call_model.call_args.args[5]
        assert tools
        fixed = len("be brief") + len(str(tools))
        call = memory.last_measured_call
        assert call == {"tokens": 9_000, "fixed": fixed,
                        "chars": fixed + thread}
        again = ConversationMemory(thread_id=memory.thread_id)
        assert again.last_measured_call == call

    def test_a_later_count_replaces_it(self, fake_storage):
        memory = ConversationMemory()
        memory.record_input_tokens(10, {"chars": 40, "fixed": 4})
        memory.record_input_tokens(0, {"chars": 9, "fixed": 9})
        assert memory.last_measured_call["tokens"] == 10
        memory.record_input_tokens(20)
        assert memory.last_measured_call is None


#: Near enough a tokenizer for what matters here: words are cheap, and digits
#: and punctuation are not. Prose comes to about 4 characters a token, and
#: records and hashes to between 1 and 2.
_PIECES = re.compile(r" ?[A-Za-z]{1,6}|[0-9]{1,2}|\s+|[^\sA-Za-z0-9]")


def _tokens(text) -> int:
    return len(_PIECES.findall(text))


_WORDS = ("the model reads every source before it writes an answer and says "
          "which claim rests on which page because a reader will want to "
          "check that later").split()


def _prose(rng, size):
    return " ".join(rng.choices(_WORDS, k=size // 5))


def _records(rng, size):
    return json.dumps([{"id": rng.randrange(10**9), "year": 2020,
                        "score": round(rng.random(), 6)}
                       for _ in range(size // 50)])


def _hashes(rng, size):
    return "\n".join(f"{rng.getrandbits(160):040x}" for _ in range(size // 41))


class TestHowCloseAFoldComes:
    """The owner's report (0.4.10): 200-300k shown after folding 400-500k, and
    50-100k counted by the next call, on two providers that are sent their
    reasoning back. The provider here counts the request that is really sent,
    so nothing in these tests shares the arithmetic they check."""

    SYSTEM = " ".join(_WORDS * 160)
    TOOLS = [{"name": f"tool_{number}", "description": " ".join(_WORDS * 5),
              "input_schema": {"type": "object", "properties": {}}}
             for number in range(20)]

    def _count(self, memory, provider):
        return (_tokens(self.SYSTEM) + _tokens(json.dumps(self.TOOLS))
                + _tokens(_wire(memory.messages, provider)))

    def _fold(self, kinds, provider, reasoning):
        rng = random.Random(7)  # nosec B311 - a seeded sample of words
        memory = ConversationMemory()
        for number in range(12):
            memory.add_user_message(_prose(rng, 300))
            for step in range(4):
                call = SimpleNamespace(id=f"c{number}-{step}", name="read",
                                       input={"path": "core/loop.py"})
                memory.add_assistant_message(_Resp(
                    _prose(rng, 200), [call],
                    _thinking(provider, _prose(rng, reasoning))))
                memory.add_tool_result(call.id, {
                    "content": rng.choice(kinds)(rng, 4_000)})
        measured = self._count(memory, provider)
        memory.record_input_tokens(measured, compaction.request_size(
            self.SYSTEM, self.TOOLS, memory.messages, provider, MODEL))
        before = compaction.estimated_tokens(memory.messages)
        outcome = compaction.compact(memory, MODEL, provider,
                                     overrides=OVERRIDES)
        assert outcome["status"] == "folded"
        after = compaction.estimated_tokens(memory.messages)
        real = self._count(memory, provider)
        was = max(after, measured - (before - after))
        return memory.last_input_tokens / real, was / real

    @pytest.mark.parametrize("provider, reasoning", [
        (PLAIN, 1_500), (ECHO, 1_500), (ECHO, 5_000)])
    @pytest.mark.parametrize("kinds", [
        (_prose,), (_prose, _records), (_records, _hashes)],
        ids=["prose", "mixed", "data"])
    def test_near_what_the_next_call_is_sent(
            self, fake_storage, summary, providers, kinds, provider,
            reasoning):
        """High on data, where one rate prices the system prompt and the tools
        as if they were data too; the gap register has it."""
        now, was = self._fold(kinds, provider, reasoning)
        assert 0.85 < now < 1.45
        if provider == ECHO or kinds != (_prose,):
            # The control: these are threads the old figure was wrong on.
            assert was > 1.4
            assert was - 1 > 2 * abs(now - 1)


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
