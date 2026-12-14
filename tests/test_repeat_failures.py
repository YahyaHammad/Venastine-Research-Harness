"""ROADMAP_v4 §152: a tool call that already failed twice, unchanged, in
this turn is refused instead of run a third time.

The decisions (RF1-RF4) are the owner's, so each has a test that a
reversal of it would fail: only an `error` result counts, any success
clears every count, the count is the turn's, and nothing changes while
`refuse_repeated_failures` is off.
"""

import pytest

import config
from core.loop import RunAgentLoop, run_to_completion
from core.repeat_failures import (
    FAILURES_BEFORE_REFUSAL,
    RepeatFailures,
    call_key,
    refusal,
)
from tests.conftest import FakeMemory, make_model_response, make_stream_sequence


def _kwargs(memory, max_steps=10):
    return dict(memory=memory, system_prompt="ignored",
                provider_name="ANTHROPIC", model="ignored", context=None,
                max_steps=max_steps, max_total_tokens=None)


def _step(*calls):
    return make_model_response(text="", tool_calls=[
        {"id": call_id, "name": name, "input": arguments}
        for call_id, name, arguments in calls])


def _dispatcher(mocker, answer):
    """Patch registry.dispatch to answer `answer(name, params)` and record
    each call that actually ran."""
    ran = []

    def fake_dispatch(name, params, **_run_scoped):
        ran.append((name, params))
        return answer(name, params)

    mocker.patch("core.loop.registry.dispatch", side_effect=fake_dispatch)
    return ran


def _always_fails(name, params):
    return {"error": f"{name} failed"}


@pytest.fixture
def refusing(monkeypatch):
    monkeypatch.setattr(config, "REFUSE_REPEATED_FAILURES", True,
                        raising=False)


class TestTheCounter:

    def test_the_third_identical_failure_is_refused(self):
        repeats = RepeatFailures()
        for _ in range(FAILURES_BEFORE_REFUSAL):
            assert not repeats.refuses("read_file", {"path": "a"})
            repeats.record("read_file", {"path": "a"}, {"error": "missing"})
        assert repeats.refuses("read_file", {"path": "a"})

    def test_other_arguments_are_another_call(self):
        repeats = RepeatFailures()
        for _ in range(2):
            repeats.record("read_file", {"path": "a"}, {"error": "missing"})
        assert not repeats.refuses("read_file", {"path": "b"})
        assert not repeats.refuses("write_file", {"path": "a"})

    def test_key_order_does_not_make_another_call(self):
        assert (call_key("edit", {"a": 1, "b": 2})
                == call_key("edit", {"b": 2, "a": 1}))

    def test_a_success_clears_every_count(self):
        """RF2: the owner chose this over a count that survives successes."""
        repeats = RepeatFailures()
        for _ in range(2):
            repeats.record("read_file", {"path": "a"}, {"error": "missing"})
            repeats.record("shell", {"command": "x"}, {"error": "denied"})
        repeats.record("get_time", {}, {"time": "now"})
        assert not repeats.refuses("read_file", {"path": "a"})
        assert not repeats.refuses("shell", {"command": "x"})

    def test_a_non_zero_exit_is_not_a_failure(self):
        """RF1: rerunning a failing test after an edit is the ordinary loop,
        and the shell reports a non-zero exit as a result, not an error."""
        repeats = RepeatFailures()
        for _ in range(3):
            repeats.record("shell", {"command": "pytest"},
                           {"exit_code": 1, "stdout": "1 failed"})
        assert not repeats.refuses("shell", {"command": "pytest"})

    def test_the_refusal_names_the_tool_and_is_an_error(self):
        result = refusal("read_file")
        assert "read_file" in result["error"]
        assert set(result) == {"error"}


class TestTheLoop:

    def test_a_third_identical_failing_call_is_not_run(self, mocker, refusing):
        call = ("read_file", {"path": "missing.txt"})
        mocker.patch("core.loop.call_model_stream", side_effect=(
            make_stream_sequence(
                _step(("t1", *call)), _step(("t2", *call)),
                _step(("t3", *call)),
                make_model_response(text="Done.", tool_calls=None))))
        ran = _dispatcher(mocker, _always_fails)
        memory = FakeMemory()

        response = run_to_completion(RunAgentLoop._run(**_kwargs(memory)))

        assert response.stop_reason == "complete"
        assert ran == [call, call]
        assert memory.tool_results[2] == ("t3", refusal("read_file"))

    def test_off_by_default_every_call_runs(self, mocker):
        """RF4. With the key at its shipped value the loop is unchanged."""
        assert config.REFUSE_REPEATED_FAILURES is False
        call = ("read_file", {"path": "missing.txt"})
        mocker.patch("core.loop.call_model_stream", side_effect=(
            make_stream_sequence(
                _step(("t1", *call)), _step(("t2", *call)),
                _step(("t3", *call)),
                make_model_response(text="Done.", tool_calls=None))))
        ran = _dispatcher(mocker, _always_fails)

        run_to_completion(RunAgentLoop._run(**_kwargs(FakeMemory())))

        assert ran == [call, call, call]

    def test_a_success_in_between_lets_the_call_run_again(
            self, mocker, refusing):
        failing = ("read_file", {"path": "late.txt"})
        working = ("get_time", {})
        mocker.patch("core.loop.call_model_stream", side_effect=(
            make_stream_sequence(
                _step(("t1", *failing)), _step(("t2", *failing)),
                _step(("t3", *working)), _step(("t4", *failing)),
                make_model_response(text="Done.", tool_calls=None))))
        ran = _dispatcher(mocker, lambda name, params: (
            {"time": "noon"} if name == "get_time"
            else {"error": "missing"}))

        run_to_completion(RunAgentLoop._run(**_kwargs(FakeMemory())))

        assert ran == [failing, failing, working, failing]

    def test_each_turn_starts_clean(self, mocker, refusing):
        """RF3. The count lives in one _run, and a turn is one _run."""
        call = ("read_file", {"path": "missing.txt"})
        ran = _dispatcher(mocker, _always_fails)
        for _ in range(2):
            mocker.patch("core.loop.call_model_stream", side_effect=(
                make_stream_sequence(
                    _step(("a", *call)), _step(("b", *call)),
                    make_model_response(text="Done.", tool_calls=None))))
            run_to_completion(RunAgentLoop._run(**_kwargs(FakeMemory())))
        assert ran == [call] * 4

    def test_a_parallel_group_runs_its_other_calls(self, mocker, refusing):
        """The refused call is taken out of its group, and the rest of the
        group still runs, its results kept in the model's order."""
        mocker.patch("core.loop.registry.parallel", return_value=True)
        failing = ("read_file", {"path": "missing.txt"})
        other = ("read_file", {"path": "present.txt"})
        mocker.patch("core.loop.call_model_stream", side_effect=(
            make_stream_sequence(
                _step(("t1", *failing)), _step(("t2", *failing)),
                _step(("t3", *failing), ("t4", *other)),
                make_model_response(text="Done.", tool_calls=None))))
        ran = _dispatcher(mocker, lambda name, params: (
            {"content": "ok"} if params["path"] == "present.txt"
            else {"error": "missing"}))
        memory = FakeMemory()

        run_to_completion(RunAgentLoop._run(**_kwargs(memory)))

        assert ran == [failing, failing, other]
        assert memory.tool_results[2:] == [
            ("t3", refusal("read_file")), ("t4", {"content": "ok"})]
