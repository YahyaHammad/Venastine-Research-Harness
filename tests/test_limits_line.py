"""ROADMAP_v4 §161: near the end of a turn, the model is told how much of its
step limit and spend cap is left.

The decisions (LS1-LS4) are the owner's, so each has a test that a reversal
of it would fail: nothing changes while `show_limits_to_model` is off, the
line appears only near a limit, it rides the newest tool result and never
the system prompt, and the caps still end the turn.
"""

import pytest

import config
from core.limits_line import RESULT_KEY, SHOWN_FROM, attach, limits_line
from core.loop import RunAgentLoop, run_to_completion
from tests.conftest import FakeMemory, make_model_response, make_stream_sequence


def _kwargs(memory, max_steps=4, max_total_tokens=None):
    return dict(memory=memory, system_prompt="the system prompt",
                provider_name="ANTHROPIC", model="ignored", context=None,
                max_steps=max_steps, max_total_tokens=max_total_tokens)


def _step(*call_ids, usage=None):
    return make_model_response(text="", usage=usage, tool_calls=[
        {"id": call_id, "name": "get_time", "input": {}}
        for call_id in call_ids])


def _done():
    return make_model_response(text="Done.", tool_calls=None)


@pytest.fixture
def showing(monkeypatch):
    monkeypatch.setattr(config, "SHOW_LIMITS_TO_MODEL", True, raising=False)


@pytest.fixture
def ran(mocker):
    calls = []

    def fake_dispatch(name, params, **_run_scoped):
        calls.append(name)
        return {"time": "noon"}

    mocker.patch("core.loop.registry.dispatch", side_effect=fake_dispatch)
    return calls


class TestTheLine:

    def test_nothing_while_both_limits_are_far(self):
        assert limits_line(steps_done=1, max_steps=100, tokens_used=10,
                           token_cap=1000) is None

    def test_steps_at_a_quarter_left(self):
        """LS2: 25 of 100 left is the first step that shows it."""
        assert limits_line(steps_done=74, max_steps=100, tokens_used=0,
                           token_cap=None) is None
        line = limits_line(steps_done=75, max_steps=100, tokens_used=0,
                           token_cap=None)
        assert line.startswith("25 of 100 steps left in this turn")
        assert "tokens" not in line

    def test_spend_at_three_quarters_used(self):
        assert limits_line(steps_done=1, max_steps=100, tokens_used=749,
                           token_cap=1000) is None
        line = limits_line(steps_done=1, max_steps=100, tokens_used=750,
                           token_cap=1000)
        assert "99 of 100 steps left" in line
        assert "750 of 1,000 tokens of this turn's budget used" in line

    def test_the_share_is_a_quarter(self):
        assert SHOWN_FROM == 0.25

    def test_no_cap_is_never_close(self):
        assert limits_line(steps_done=1, max_steps=100,
                           tokens_used=10**9, token_cap=None) is None

    def test_steps_left_never_goes_below_zero(self):
        line = limits_line(steps_done=5, max_steps=4, tokens_used=0,
                           token_cap=None)
        assert line.startswith("0 of 4 steps left")


class TestAttach:

    def test_the_last_dict_gets_it(self):
        first, last = {"a": 1}, {"b": 2}
        assert attach([first, last], "line")
        assert RESULT_KEY not in first
        assert last[RESULT_KEY] == "line"

    def test_a_string_result_is_left_alone(self):
        results = [{"a": 1}, "plain text"]
        assert attach(results, "line")
        assert results == [{"a": 1, RESULT_KEY: "line"}, "plain text"]

    def test_no_line_writes_nothing(self):
        result = {"a": 1}
        assert not attach([result], None)
        assert result == {"a": 1}


class TestTheLoop:

    def test_off_by_default_no_result_carries_it(self, mocker, ran):
        """LS1. With the key at its shipped value the loop is unchanged."""
        assert config.SHOW_LIMITS_TO_MODEL is False
        mocker.patch("core.loop.call_model_stream", side_effect=(
            make_stream_sequence(_step("t1"), _step("t2"), _step("t3"),
                                 _done())))
        memory = FakeMemory()

        run_to_completion(RunAgentLoop._run(**_kwargs(memory)))

        assert all(RESULT_KEY not in result
                   for _id, result in memory.tool_results)

    def test_only_the_steps_near_the_limit_carry_it(
            self, mocker, ran, showing):
        """LS2 with max_steps 4: one step left is the first at a quarter."""
        mocker.patch("core.loop.call_model_stream", side_effect=(
            make_stream_sequence(_step("t1"), _step("t2"), _step("t3"),
                                 _done())))
        memory = FakeMemory()

        response = run_to_completion(RunAgentLoop._run(**_kwargs(memory)))

        assert response.stop_reason == "complete"
        carried = {call_id: result.get(RESULT_KEY)
                   for call_id, result in memory.tool_results}
        assert carried["t1"] is None and carried["t2"] is None
        assert carried["t3"].startswith("1 of 4 steps left")

    def test_a_parallel_group_puts_it_on_the_last_result_only(
            self, mocker, ran, showing):
        """LS3: one line per step, on the newest result."""
        mocker.patch("core.loop.registry.parallel", return_value=True)
        mocker.patch("core.loop.call_model_stream", side_effect=(
            make_stream_sequence(_step("a", "b"), _done())))
        memory = FakeMemory()

        run_to_completion(RunAgentLoop._run(**_kwargs(memory, max_steps=1)))

        assert RESULT_KEY not in dict(memory.tool_results)["a"]
        assert dict(memory.tool_results)["b"][RESULT_KEY].startswith(
            "0 of 1 steps left")

    def test_the_spend_part_follows_the_cap(self, mocker, ran, showing):
        mocker.patch("core.loop.call_model_stream", side_effect=(
            make_stream_sequence(
                _step("t1", usage={"input_tokens": 700, "output_tokens": 100}),
                _done())))
        memory = FakeMemory()

        run_to_completion(RunAgentLoop._run(
            **_kwargs(memory, max_steps=100, max_total_tokens=1000)))

        line = dict(memory.tool_results)["t1"][RESULT_KEY]
        assert "800 of 1,000 tokens of this turn's budget used" in line

    def test_the_system_prompt_is_not_touched(self, mocker, ran, showing):
        """LS3: the cached prefix starts with the system prompt."""
        stream = mocker.patch("core.loop.call_model_stream", side_effect=(
            make_stream_sequence(_step("t1"), _done())))

        run_to_completion(RunAgentLoop._run(
            **_kwargs(FakeMemory(), max_steps=2)))

        assert [call.args[4] for call in stream.call_args_list] == [
            "the system prompt", "the system prompt"]

    def test_the_step_cap_still_ends_the_turn(self, mocker, ran, showing):
        """LS4: the line tells; the cap still stops."""
        mocker.patch("core.loop.call_model_stream", side_effect=(
            make_stream_sequence(_step("t1"), _step("t2"), _step("t3"))))

        response = run_to_completion(RunAgentLoop._run(
            **_kwargs(FakeMemory(), max_steps=2)))

        assert response.stop_reason == "max_steps_reached"
        assert ran == ["get_time", "get_time"]
