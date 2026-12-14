"""ROADMAP_v4 §153: a built-in tool call is checked against its own schema
before it runs (TE1-TE3), and the harness's own errors say what happened and
what to do next (TE4-TE5).
"""

import pytest

import config
from tests.test_parallel_calls import _drive, _make_parallel, _results
from tools import argument_check, error_templates
from tools.registry import ToolCallDenied, registry

_TOKEN = "ghp_" + "a1B2c3D4e5F6g7H8i9J0k1L2m3N4o5P6q7R8"

_SCHEMA = {"name": "demo", "input_schema": {
    "required": ["path", "mode", "why"],
    "properties": {
        "path": {"type": "string"},
        "mode": {"enum": ["read", "write"]},
        "scope": {"anyOf": [{"enum": ["project", "user"]}, {"type": "null"}]},
        "kind": {"$ref": "#/$defs/Kind"},
        "note": {"anyOf": [{"enum": ["a"]}, {"type": "string"}]},
        "why": {"type": "string", "default": ""},
    },
    "$defs": {"Kind": {"enum": ["x", "y"]}},
}}


class TestTheSchemaCheck:

    def test_arguments_that_fit_pass(self):
        assert argument_check.problems(
            "demo", _SCHEMA, {"path": "a", "mode": "read"}) is None

    def test_a_missing_required_argument_is_named(self):
        problem = argument_check.problems("demo", _SCHEMA, {"mode": "read"})
        assert "missing required `path`" in problem
        assert "not made" in problem

    def test_a_value_outside_the_list_names_the_accepted_values(self):
        problem = argument_check.problems(
            "demo", _SCHEMA, {"path": "a", "mode": "append"})
        assert "`mode` must be one of read, write" in problem

    def test_the_value_sent_is_never_echoed(self):
        problem = argument_check.problems(
            "demo", _SCHEMA, {"path": "a", "mode": _TOKEN})
        assert _TOKEN not in problem

    def test_an_optional_enum_takes_null_and_its_values(self):
        fits = {"path": "a", "mode": "read"}
        assert argument_check.problems(
            "demo", _SCHEMA, {**fits, "scope": None}) is None
        assert argument_check.problems(
            "demo", _SCHEMA, {**fits, "scope": "user"}) is None
        assert "`scope` must be one of project, user, null" in (
            argument_check.problems("demo", _SCHEMA, {**fits, "scope": "x"}))

    def test_an_enum_behind_a_ref_is_checked(self):
        problem = argument_check.problems(
            "demo", _SCHEMA, {"path": "a", "mode": "read", "kind": "z"})
        assert "`kind` must be one of x, y" in problem

    def test_an_enum_or_free_text_lists_nothing(self):
        assert argument_check.problems(
            "demo", _SCHEMA,
            {"path": "a", "mode": "read", "note": "anything"}) is None

    def test_a_required_argument_with_a_default_is_not_needed(self):
        """TE1 (owner, 2026-12-12): asked for, as shell asks for its
        `rationale`, but the call runs on the default without it."""
        assert argument_check.problems(
            "demo", _SCHEMA, {"path": "a", "mode": "read"}) is None

    def test_types_are_not_checked(self):
        """TE1: the handlers' pydantic models are lax, and accept "5"."""
        assert argument_check.problems(
            "demo", _SCHEMA, {"path": 5, "mode": "read"}) is None

    def test_an_mcp_tool_is_not_checked(self):
        """TE2."""
        assert argument_check.problems("mcp__srv__demo", _SCHEMA, {}) is None


class TestTheRegistry:

    def test_a_missing_argument_is_refused_before_anything_runs(self, mocker):
        handler = mocker.patch.object(
            registry._tools["web_search"], "handler")
        result = registry.dispatch("web_search", {})
        assert "missing required `query`" in result["error"]
        handler.assert_not_called()

    def test_a_shell_call_without_its_command_is_not_asked_about(self):
        """The loop does not ask a person about a call that cannot run."""
        assert "missing required `command`" in registry.refusal_reason(
            "shell", {"rationale": "r", "requires_network": False})

    def test_shell_still_runs_without_its_defaulted_arguments(self):
        """`rationale` and `requires_network` are required so the model
        states them, and default when it does not (tools/builtin/shell.py)."""
        assert registry.refusal_reason("shell", {"command": "ls"}) is None

    def test_a_tools_own_refusal_comes_before_the_generic_one(self):
        """TE3 (owner, 2026-12-12): generic messages are the last fallback.
        spawn_subagent's own check names both of its arguments."""
        reason = registry.refusal_reason("spawn_subagent",
                                         {"agent_name": "x"})
        assert "Invalid arguments" not in reason
        assert "task" in reason

    def test_on_by_default_and_off_when_turned_off(self, monkeypatch):
        """TE3."""
        assert config.CHECK_TOOL_ARGUMENTS is True
        monkeypatch.setattr(config, "CHECK_TOOL_ARGUMENTS", False)
        assert registry.refusal_reason("web_search", {}) is None


class TestTheHarnessErrors:

    def test_each_keeps_its_old_opening_and_says_what_to_do(self):
        assert error_templates.not_available("x").startswith(
            "x is not available in this context")
        assert error_templates.disabled("x").startswith(
            "x is disabled by policy")
        assert error_templates.declined("x").startswith(
            "x requires approval and was not given")
        for text in (error_templates.not_available("x"),
                     error_templates.disabled("x"),
                     error_templates.declined("x")):
            assert "not made" in text

    def test_a_declined_call_says_the_person_declined(self, mocker):
        mocker.patch.object(registry, "approval_needed", return_value=True)
        with pytest.raises(ToolCallDenied) as raised:
            registry.dispatch("get_time", {}, approval_callback=lambda *a: False)
        assert "the person did not approve" in str(raised.value)


class TestAParallelCrash:

    def test_its_text_is_redacted(self, mocker):
        """TE5. The loop built this result, so nothing else scanned it, and
        an exception's text carried a credential straight to the model."""
        _make_parallel(mocker, "get_time")

        def dispatch(name, params, **kw):
            if params.get("boom"):
                raise RuntimeError(f"upstream said {_TOKEN}")
            return {"ok": True}

        mocker.patch.object(registry, "dispatch", side_effect=dispatch)
        events, _ = _drive(mocker, [("get_time", {"boom": True}),
                                    ("get_time", {})])
        crashed = _results(events)[0]["error"]
        assert _TOKEN not in crashed
        assert "RuntimeError" in crashed
        assert "other calls in this batch ran normally" in crashed
