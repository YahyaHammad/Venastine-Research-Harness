"""
ROADMAP_v3 §49, slices 1 and 2: the seven session tools
(tools/builtin/shell_sessions.py) and how they are registered.

Offline, with no container and no real process: the manager is replaced by
one driven by conftest's FakeSessionProcess, so what is measured here is the
TOOL layer -- what is advertised, what is refused before a human is asked,
what the approval question says, and what reaches the manager.

The approval tests drive the real `registry.approval_needed` rather than
asserting a copy of shell's rules, because the claim is that a start asks
exactly when the same command through `shell` would (SS16). A test that
re-stated the rules would pass while the two drifted.
"""

import pytest

import config
from core import shell_sessions as ss
from security.permissions import APPROVAL_BY_SHELL_MODE
from tests.conftest import set_posture
from tools.base import ToolSpec
from tools.builtin import shell, shell_sessions
from tools.registry import (
    _SHELL_MODE_GATES,
    _assert_shell_mode_exemption,
    registry,
)

NAMES = ("shell_background", "shell_monitor", "shell_interactive",
         "shell_input", "shell_sessions", "shell_output",
         "shell_kill")
STARTERS = ("shell_background", "shell_monitor", "shell_interactive")
# The starts whose gate is shell's own, asked about the COMMAND they were
# given. `shell_interactive` is not one: its yes covers every later line,
# so it is asked about the session instead (SS29, SS32), and the test
# below pins that difference rather than letting a widened tuple hide it.
COMMAND_GATED = ("shell_background", "shell_monitor")

SECRET = "sk-" + "abc123def456ghi789jkl012mno345pqr678"


class _FakeMemory:
    """What the handlers read: the thread that owns what they start."""

    def __init__(self, thread_id="t1"):
        self.thread_id = thread_id


@pytest.fixture
def manager(session_starter, monkeypatch):
    """The process's manager, replaced by one with a fake backend. The tool
    module reads `sessions` off the module at call time, so this reaches it
    without the tools knowing they are under test."""
    replacement = ss.SessionManager(starter=session_starter, poll_s=0.01)
    monkeypatch.setattr(ss, "sessions", replacement)
    return replacement


@pytest.fixture
def workspace(monkeypatch, tmp_path):
    monkeypatch.setattr(config, "WORKSPACE_DIR", str(tmp_path))
    return str(tmp_path)


@pytest.fixture
def enabled(monkeypatch):
    """The five tools callable. They ship permission False, and a disabled
    tool is refused by is_tool_allowed long before any gate -- so a test
    written without this passes while proving nothing (test_grants.py's
    own lesson)."""
    permissions = config.ToolPermissions()
    for name in NAMES:
        setattr(permissions, name, True)
    monkeypatch.setattr(config, "ToolPermissions", lambda: permissions)


@pytest.fixture
def runtime_up(monkeypatch):
    monkeypatch.setattr(shell, "is_docker_available", lambda: True)


def _params(command="pytest -x", timeout_s=60, **extra):
    params = {"command": command, "rationale": "because", "timeout_s": timeout_s}
    params.update(extra)
    return params


def _start(name="shell_background", params=None, memory=None, call_id="c1"):
    with ss.consuming():
        return registry.dispatch(name, params or _params(),
                                 memory=memory or _FakeMemory(),
                                 call_id=call_id)


# ===========================================================================
# ---- How they are registered ----------------------------------------------
# ===========================================================================


class TestRegistration:

    def test_all_seven_are_registered_and_only_the_three_that_start_nothing_ship_on(
            self):
        """SS11 as amended by ROADMAP_v3 §100 (BG6): the tools that START a
        session or TYPE INTO one ship off; the three that list, read and
        stop the conversation's own sessions ship on, because a background
        subagent is a session and they are how the agent sees and stops
        one."""
        permissions = config.ToolPermissions()
        for name in NAMES:
            assert name in registry._tools, name
        for name in STARTERS + ("shell_input",):
            assert getattr(permissions, name) is False, name
        for name in ("shell_sessions", "shell_output", "shell_kill"):
            assert getattr(permissions, name) is True, name

    def test_only_the_start_tools_skip_the_approvals_table(self):
        """SS11/SS16: starting a session is a command, so it is gated by
        `shell_approval_mode` and has no second switch; listing, reading
        and stopping act on sessions already approved, so they are ordinary
        ungated tools."""
        approvals = config.ToolApprovals()
        for name in STARTERS:
            assert not hasattr(approvals, name), name
        for name in ("shell_input", "shell_sessions", "shell_output",
                     "shell_kill"):
            assert getattr(approvals, name) is False, name

    def test_the_start_tools_carry_shells_own_gate_by_identity(self):
        """SS16, as amended in batch 100: every exempt tool carries the
        gate `_SHELL_MODE_GATES` names for it, by identity.

        Per tool rather than one shared function, because slice 2 added a
        start whose gate is deliberately a different one -- and naming it
        pins more than the old check did, since a name added to the exempt
        set with no entry in the mapping now fails.
        """
        assert APPROVAL_BY_SHELL_MODE == {"shell", *STARTERS}
        assert set(_SHELL_MODE_GATES) == APPROVAL_BY_SHELL_MODE
        for name in COMMAND_GATED:
            assert (registry._tools[name].approval_check
                    is shell._shell_approval_check), name
        assert (registry._tools["shell_interactive"].approval_check
                is shell._interactive_approval_check)
        for name, gate in _SHELL_MODE_GATES.items():
            assert registry._tools[name].approval_check is gate, name

    def test_the_other_three_decide_no_approval_of_their_own(self):
        """No approval_check at all, which is also what makes them
        grantable in the ordinary sense -- there is no per-call question
        for a name-level grant to have skipped."""
        for name in ("shell_sessions", "shell_output", "shell_kill"):
            assert registry._tools[name].approval_check is None, name
            assert registry.grantable(name) is True, name

    def test_an_exempt_tool_that_lost_the_gate_is_refused_at_import(self):
        """The exemption is a HOLE in D24's check, and its whole argument is
        that the mode gates these instead. A start tool registered without
        shell's check would be a command-running tool with no approval
        question anywhere."""
        specs = dict(registry._tools)
        specs["shell_background"] = ToolSpec(
            "shell_background", {}, lambda p: {}, approval_check=None)

        with pytest.raises(RuntimeError, match="shell_background"):
            _assert_shell_mode_exemption(specs)

    def test_the_check_passes_on_the_real_registry(self):
        _assert_shell_mode_exemption(registry._tools)  # must not raise


# ===========================================================================
# ---- SS16: the approval question is shell's -------------------------------
# ===========================================================================


class TestApproval:

    @pytest.mark.parametrize("mode", ["always", "tiered", "contained",
                                      "never"])
    @pytest.mark.parametrize("command", ["ls", "python x.py",
                                         "cat /etc/passwd",
                                         "curl http://example.com"])
    def test_a_start_asks_exactly_when_the_same_command_would(
            self, mode, command, monkeypatch, workspace, runtime_up):
        set_posture(monkeypatch, shell_approval_mode=mode)

        for name in COMMAND_GATED:
            assert registry.approval_needed(
                name, _params(command=command)) is registry.approval_needed(
                "shell", {"command": command}), f"{name} under {mode}"

    @pytest.mark.parametrize("mode", ["tiered", "contained"])
    def test_opening_a_shell_asks_where_the_same_first_line_would_not(
            self, mode, monkeypatch, workspace, runtime_up):
        """SS29/SS32, and the reason `shell_interactive` has its own gate.

        `pwd` through `shell` is a read that nobody is asked about. Opening
        an interactive session WITH `pwd` as its first line is not a read:
        the yes covers every line typed afterwards. A gate reading the
        first line would have handed back a shell that can run anything,
        approved as a directory listing.
        """
        set_posture(monkeypatch, shell_approval_mode=mode)

        assert registry.approval_needed("shell", {"command": "pwd"}) is False
        assert registry.approval_needed(
            "shell_interactive", _params(command="pwd")) is True

    def test_the_notice_says_where_it_runs_and_for_how_long(
            self, monkeypatch, workspace, runtime_up):
        set_posture(monkeypatch, shell_approval_mode="tiered")

        notice = registry.approval_prompt("shell_background",
                                          _params(timeout_s=60)).text

        assert shell.shell_approval_prompt(_params(timeout_s=60)).text in notice
        assert "up to 60s" in notice

    def test_a_clamped_timeout_is_on_the_prompt_not_only_in_the_result(
            self, monkeypatch, workspace, runtime_up):
        set_posture(monkeypatch, shell_approval_mode="tiered")

        notice = registry.approval_prompt("shell_background",
                                          _params(timeout_s=7200)).text

        assert "up to 3600s" in notice and "asked for 7200s" in notice

    def test_a_monitors_prompt_says_what_would_wake_the_agent(
            self, monkeypatch, workspace, runtime_up):
        set_posture(monkeypatch, shell_approval_mode="tiered")

        notice = registry.approval_prompt(
            "shell_monitor", _params(pattern="FAILED")).text

        assert "FAILED" in notice and "wakes the agent" in notice.lower()


class TestHostFallbackApproval:
    """Real gate, prompt, dispatch and handlers. Stop at the process boundary."""

    @pytest.fixture(autouse=True)
    def _host(self, monkeypatch, workspace, enabled, manager, mocker):
        config.ToolPermissions().shell = True
        monkeypatch.setattr(shell, "is_docker_available", lambda: False)
        set_posture(monkeypatch, shell_approval_mode="tiered",
                    allow_host_backend=True, allow_insecure_fallback=True, auto_approve_host_commands=False)
        self.once = mocker.patch.object(shell, "run_sandboxed",
                                        return_value={"ran_on": "host"})
        self.session = mocker.patch.object(manager, "start",
                                           return_value={"ran_on": "host"})

    @staticmethod
    def _args(name):
        args = {"command": "python --version"}
        if name != "shell":
            args.update(timeout_s=60, rationale="Check the version")
        if name == "shell_monitor":
            args["pattern"] = "Python"
        return args

    def _through_loop(self, name, answer):
        from core.client import ToolCallRequest
        from core.interaction import ResponseChannel
        from core.loop import _dispatch_one
        from tools.context import RunInfo

        with ss.consuming():
            events = _dispatch_one(
                ToolCallRequest("c1", name, self._args(name)), context=None,
                run_info=RunInfo("m", "p"), response_channel=ResponseChannel(ask=answer),
                memory=_FakeMemory(), activity=None)
            notice = next(events).permission_request["notice"]
            with pytest.raises(StopIteration) as end:
                next(events)
            return notice, end.value.value.result

    @pytest.mark.parametrize("name", ["shell", *COMMAND_GATED])
    @pytest.mark.parametrize("unisolated", [False, True])
    def test_host_prompt_authorizes_only_this_call(self, monkeypatch, name, unisolated):
        set_posture(monkeypatch, host_inherit_environment=unisolated, host_no_limits=unisolated)
        notice, result = self._through_loop(name, lambda request: True)
        assert "on the HOST" in notice
        assert ("host environment and PATH" in notice) is unisolated
        assert result == {"ran_on": "host"}
        launch = self.once if name == "shell" else self.session
        assert launch.call_args.kwargs["docker_available"] is False
        _, denied = self._through_loop(name, lambda request: False)
        assert "error" in denied
        launch.assert_called_once()

    @pytest.mark.parametrize("name", ["shell", *COMMAND_GATED])
    @pytest.mark.parametrize("auto", [False, True])
    def test_container_prompt_cannot_authorize_fallback(self, monkeypatch, name, auto):
        set_posture(monkeypatch, shell_approval_mode="always",
                    auto_approve_host_commands=auto, host_inherit_environment=True, host_no_limits=True)
        monkeypatch.setattr(shell, "is_docker_available", lambda: True)
        monkeypatch.setattr(shell, "known_runtime", lambda: "docker")

        def approve_container(request):
            monkeypatch.setattr(shell, "is_docker_available", lambda: False)
            return True

        notice, result = self._through_loop(name, approve_container)
        assert "Docker container" in notice
        assert "became unavailable" in result["error"]
        self.once.assert_not_called()
        self.session.assert_not_called()

    @pytest.mark.parametrize("name", ["shell", *COMMAND_GATED])
    def test_direct_dispatch_checks_the_route_before_the_callback(self, name, monkeypatch):
        args = self._args(name)
        with ss.consuming():
            result = registry.dispatch(name, args, memory=_FakeMemory(),
                                       approval_callback=lambda *_: True)
            assert result == {"ran_on": "host"}
            monkeypatch.setattr(shell, "is_docker_available", lambda: True)

            def approve_container(*_):
                monkeypatch.setattr(shell, "is_docker_available", lambda: False)
                return True

            changed = registry.dispatch(name, args, memory=_FakeMemory(),
                                        approval_callback=approve_container)
        assert "became unavailable" in changed["error"]
        assert self.once.call_count + self.session.call_count == 1

    @pytest.mark.parametrize("name", ["shell", *COMMAND_GATED])
    def test_never_does_not_supply_host_consent(self, name, monkeypatch):
        set_posture(monkeypatch, shell_approval_mode="never")
        with ss.consuming():
            result = registry.dispatch(name, self._args(name), memory=_FakeMemory(),
                                       approval_callback=lambda *_: True)
        assert "error" in result
        self.once.assert_not_called()
        self.session.assert_not_called()

    @pytest.mark.parametrize("name", ["shell", *COMMAND_GATED])
    @pytest.mark.parametrize("mode", ["always", "tiered", "classified", "contained", "never"])
    @pytest.mark.parametrize("auto", [False, True])
    def test_explicit_host_consent(self, monkeypatch, name, mode, auto):
        set_posture(monkeypatch, shell_approval_mode=mode,
                    allow_insecure_fallback=False, auto_approve_host_commands=auto)
        monkeypatch.setattr(shell, "is_docker_available", lambda: pytest.fail("container probe"))
        args = dict(self._args(name), command="ls", backend="host")
        asked = []
        with ss.consuming():
            result = registry.dispatch(name, args, memory=_FakeMemory(),
                                       approval_callback=lambda *a: asked.append(a) or True)
        launch = self.once if name == "shell" else self.session
        assert bool(asked) is (not auto and mode != "never")
        if mode == "never" and not auto:
            assert "error" in result
            launch.assert_not_called()
        else:
            assert result["ran_on"] == "host"
            assert launch.call_args.kwargs["backend"] == "host"

    @pytest.mark.parametrize("name", ["shell", *COMMAND_GATED])
    @pytest.mark.parametrize("backend", ["host", None])
    @pytest.mark.parametrize("mode", ["always", "never"])
    def test_disabled_host_denies_all_read_tiers_even_with_both_overrides(
            self, monkeypatch, mocker, name, backend, mode):
        set_posture(monkeypatch, shell_approval_mode=mode, allow_host_backend=False,
                    auto_approve_host_commands=True, host_inherit_environment=True, host_no_limits=True)
        # Use the actual runners here. No mock may stand in for the final denial.
        from security import sandbox
        # Release the fixture's mock with the same patcher. Layering a
        # monkeypatch over it restores the mock after mocker tears down.
        mocker.stop(self.once)
        monkeypatch.setattr(ss, "sessions", ss.SessionManager())

        def forbidden(*args, **kwargs):
            pytest.fail("disabled host ran a process")

        monkeypatch.setattr(sandbox, "_run_subprocess_fallback", forbidden)
        monkeypatch.setattr(sandbox, "_popen_session", forbidden)
        for command in ("ls", "cat ../example", "python test.py"):
            args = dict(self._args(name), command=command)
            if backend:
                args["backend"] = backend
            with ss.consuming():
                result = registry.dispatch(name, args, memory=_FakeMemory(),
                                           approval_callback=lambda *a: True)
            assert "error" in result and "ran_on" not in result
            assert ("host_commands" if backend else "No container runtime") in result["error"]

    @pytest.mark.parametrize("name", ["shell", *COMMAND_GATED])
    def test_host_auto_does_not_answer_for_explicit_container(self, monkeypatch, name):
        set_posture(monkeypatch, shell_approval_mode="always", auto_approve_host_commands=True)
        args = dict(self._args(name), backend="container")
        assert registry.approval_needed(name, args)
        assert not registry.approval_needed(name, self._args(name))
        monkeypatch.setattr(shell, "is_docker_available", lambda: True)
        assert registry.approval_needed(name, self._args(name))
        assert not registry.approval_needed(name, dict(args, backend="host"))

    @pytest.mark.parametrize("name", ["shell", *COMMAND_GATED])
    @pytest.mark.parametrize("backend", ["host", None])
    def test_approval_cannot_change_between_fallback_and_selection(self, name, backend):
        args = self._args(name)
        if backend:
            args["backend"] = backend

        def change(_, params):
            if backend:
                params.pop("backend")
            else:
                params["backend"] = "host"
            return True

        with ss.consuming():
            result = registry.dispatch(name, args, memory=_FakeMemory(), approval_callback=change)
        assert "error" in result
        self.once.assert_not_called()
        self.session.assert_not_called()

    @pytest.mark.parametrize("name", ["shell", *COMMAND_GATED])
    def test_schema_tracks_the_frozen_backend_permissions(self, monkeypatch, name):
        def choices():
            with ss.consuming():
                schema = next(s for s in registry.schemas() if s["name"] == name)
            return schema["input_schema"]["properties"]["backend"]["enum"]

        set_posture(monkeypatch, allow_host_backend=False)
        assert choices() == ["container"]
        set_posture(monkeypatch, allow_wsl_backend=True, allow_ssh_backend=True)
        assert choices() == ["container", "wsl", "ssh"]
        set_posture(monkeypatch, allow_host_backend=True)
        assert "host" in choices()
        set_posture(monkeypatch, allow_host_backend=False)
        assert "host" not in choices()

    def test_host_auto_is_callable_headless_even_under_always(self, monkeypatch):
        set_posture(monkeypatch, shell_approval_mode="always", auto_approve_host_commands=True)
        assert "shell" in {s["name"] for s in registry.schemas(callable_only=True)}

    def test_single_user_can_only_fall_back(self, monkeypatch):
        from security import hosted
        monkeypatch.setattr(hosted, "MODE", hosted.SINGLE_USER)
        args = self._args("shell")
        result = registry.dispatch("shell", dict(args, backend="host"),
                                   approval_callback=lambda *a: True)
        assert "error" in result
        self.once.assert_not_called()
        assert registry.dispatch("shell", args, approval_callback=lambda *a: True)["ran_on"] == "host"
        assert self.once.call_args.kwargs["backend"] is None

    def test_approval_does_not_travel_to_a_different_command(self):
        args = self._args("shell")

        def change_command(_, params):
            params["command"] = "python --help"
            return True

        result = registry.dispatch("shell", args, approval_callback=change_command)
        assert "error" in result
        self.once.assert_not_called()

    def test_a_failed_notice_cannot_become_host_consent(self, monkeypatch):
        def unavailable(*_):
            raise RuntimeError("could not render")

        monkeypatch.setattr(registry._tools["shell"], "approval_notice", unavailable)
        notice, result = self._through_loop("shell", lambda request: True)
        assert notice is None
        assert "error" in result
        self.once.assert_not_called()

    def test_explicit_auto_approval_still_works_without_a_prompt(self, monkeypatch):
        set_posture(monkeypatch, auto_approve_host_commands=True)
        result = registry.dispatch("shell", self._args("shell"))
        assert result == {"ran_on": "host"}
        self.once.assert_called_once()

    def test_caller_arguments_cannot_supply_consent(self, monkeypatch):
        set_posture(monkeypatch, shell_approval_mode="never")
        result = registry.dispatch("shell", dict(
            self._args("shell"), approved=True, approved_prompt={"scope": "host"}))
        assert "error" in result
        self.once.assert_not_called()


# ===========================================================================
# ---- SS17 and A7: refused before anyone is asked --------------------------
# ===========================================================================


class TestRefusedBeforeApproval:

    def test_a_start_with_nothing_to_wake_is_refused(self, manager):
        refusal = registry.refusal_reason("shell_background", _params())

        assert refusal and "woken" in refusal
        with ss.consuming():
            assert registry.refusal_reason("shell_background",
                                           _params()) is None

    @pytest.mark.parametrize("params, expected", [
        ({"command": "pytest", "rationale": "r"}, "timeout_s"),
        (_params(timeout_s=0), "timeout_s"),
        (_params(timeout_s=True), "timeout_s"),
        (_params(timeout_s="60"), "timeout_s"),
        (_params(command=""), "command"),
        ("not a dict", "object"),
    ])
    def test_unusable_arguments_are_refused_rather_than_asked_about(
            self, params, expected, manager):
        with ss.consuming():
            refusal = registry.refusal_reason("shell_background", params)

        assert refusal and expected in refusal

    def test_an_invalid_pattern_is_refused_before_anything_starts(
            self, manager):
        with ss.consuming():
            refusal = registry.refusal_reason(
                "shell_monitor", _params(pattern="(unclosed"))

        assert refusal and "pattern" in refusal.lower()

    def test_at_the_cap_the_refusal_names_no_other_conversation(
            self, manager, session_starter, monkeypatch):
        """The pre-approval check is handed params and a context and never
        learns the thread, so it must not claim whose sessions are live."""
        monkeypatch.setattr(config, "SHELL_SESSION_MAX_LIVE", 1)
        with ss.consuming():
            manager.start(kind=ss.KIND_BACKGROUND, command="sleep 1",
                          profile=None, docker_available=True,
                          requested_timeout_s=60, owner_thread="somebody",
                          workspace_dir="/ws")
            refusal = registry.refusal_reason("shell_background", _params())

        assert refusal and "limit" in refusal
        assert "Yours" not in refusal and "this conversation's" not in refusal

    def test_the_loop_never_asks_about_a_refused_start(
            self, manager, enabled, monkeypatch, workspace, runtime_up):
        """A7 through the real dispatch: the refusal short-circuits above
        the approval gate, so the callback is never consulted."""
        set_posture(monkeypatch, shell_approval_mode="always")

        def never(name, params):
            raise AssertionError("a human was asked about a refused start")

        result = registry.dispatch("shell_background", _params(),
                                   approval_callback=never,
                                   memory=_FakeMemory())

        assert "woken" in result["error"]


# ===========================================================================
# ---- SS17: not offered where nothing can be woken -------------------------
# ===========================================================================


class TestAdvertisement:

    def test_hidden_where_nothing_would_wake_the_run(self, enabled,
                                                     monkeypatch):
        """Under `never` the gate answers "no approval", so the headless
        filter would have advertised a start tool to a research pass --
        which is exactly the run nothing can wake (F9)."""
        set_posture(monkeypatch, shell_approval_mode="never")

        advertised = {s["name"] for s in registry.schemas(None)}

        assert not advertised & set(NAMES)

    def test_offered_inside_a_run_that_will_be_woken(self, enabled,
                                                     monkeypatch):
        set_posture(monkeypatch, shell_approval_mode="never")

        with ss.consuming():
            advertised = {s["name"] for s in registry.schemas(None)}

        assert set(NAMES) <= advertised

    def test_the_shipped_install_offers_only_the_three_that_start_nothing(
            self, monkeypatch):
        """The shipped install, in a run that will be woken: nothing that
        starts or types into a session is offered, and that must not depend
        on the consumer rule having noticed. Since ROADMAP_v3 §100 (BG6) the
        three that list, read and stop ARE offered -- a background subagent
        is a session they reach."""
        set_posture(monkeypatch, shell_approval_mode="never")

        with ss.consuming():
            advertised = {s["name"] for s in registry.schemas(None)}

        assert not advertised & set(STARTERS + ("shell_input",))
        assert {"shell_sessions", "shell_output", "shell_kill"} <= advertised


# ===========================================================================
# ---- What reaches the manager ---------------------------------------------
# ===========================================================================


class TestStarting:

    @pytest.fixture(autouse=True)
    def _ungated(self, monkeypatch, workspace, runtime_up, enabled):
        set_posture(monkeypatch, shell_approval_mode="never")

    def test_a_start_carries_the_calls_own_facts_to_the_manager(
            self, manager, session_starter):
        result = _start(memory=_FakeMemory("t9"), call_id="call-42")

        assert result["session"] == "s1"
        assert result["status"] == ss.RUNNING
        assert result["ran_on"] == "container"
        assert result["timeout_s"] == 60
        row = manager.row("s1")
        assert (row.owner_thread, row.call_id) == ("t9", "call-42")
        assert row.rationale == "because"
        assert session_starter.started[0]["command"] == "pytest -x"
        assert session_starter.started[0]["timeout_s"] == 60

    def test_a_monitor_carries_its_pattern(self, manager):
        result = _start("shell_monitor",
                        _params(command="tail -f log", pattern="ERROR"))

        assert result["pattern"] == "ERROR"
        assert manager.row("s1").pattern == "ERROR"

    def test_a_timeout_above_the_cap_is_clamped_and_the_result_says_so(
            self, manager, session_starter):
        result = _start(params=_params(timeout_s=7200))

        assert result["timeout_s"] == 3600
        assert result["timeout_capped"] is True
        assert "3600" in result["note"]
        assert session_starter.started[0]["timeout_s"] == 3600

    def test_never_without_host_auto_approval_explains_the_refusal(
            self, manager, session_starter, monkeypatch):
        """No prompt was shown. Retrying in the same mode cannot resolve it."""
        monkeypatch.setattr(shell, "is_docker_available", lambda: False)
        set_posture(monkeypatch, allow_host_backend=True, allow_insecure_fallback=True)
        set_posture(monkeypatch, auto_approve_host_commands=False)

        result = _start(params=_params(command="python x.py"))

        assert "shell_approval_mode is never" in result["error"]
        assert session_starter.started == []

    def test_outside_a_conversation_the_tools_say_so(self, manager):
        with ss.consuming():
            for name, params in ((("shell_background"), _params()),
                                 ("shell_sessions", {}),
                                 ("shell_output", {"session": "s1"}),
                                 ("shell_kill", {"session": "s1"})):
                result = registry.dispatch(name, params, memory=None)
                assert "inside a conversation" in result["error"], name


# ===========================================================================
# ---- Listing, reading and stopping ----------------------------------------
# ===========================================================================


class TestTheOtherThree:

    @pytest.fixture(autouse=True)
    def _ungated(self, monkeypatch, workspace, runtime_up, enabled):
        set_posture(monkeypatch, shell_approval_mode="never")

    def test_a_conversation_sees_only_its_own_sessions(self, manager,
                                                       session_starter):
        _start(memory=_FakeMemory("mine"))

        listed = registry.dispatch("shell_sessions", {},
                                   memory=_FakeMemory("mine"))
        theirs = registry.dispatch("shell_sessions", {},
                                   memory=_FakeMemory("other"))
        read = registry.dispatch("shell_output", {"session": "s1"},
                                 memory=_FakeMemory("other"))
        killed = registry.dispatch("shell_kill", {"session": "s1"},
                                   memory=_FakeMemory("other"))

        assert [s["session"] for s in listed["sessions"]] == ["s1"]
        assert theirs["sessions"] == []
        assert "No session" in read["error"]
        assert "No session" in killed["error"]

    def test_a_memory_with_no_thread_sees_nothing_rather_than_everything(
            self, manager, session_starter):
        """TECHNICAL_DEBT 29, batch 110. The tool layer's whole ownership
        story is that the owning thread is the injected memory's and never
        a parameter -- which rests on `memory.thread_id` never being None,
        a property of core/memory.py that nothing checked.

        It was a skeleton key: `_owned_locked` treated None as "no
        ownership check", so a caller that lost its thread -- a replay
        path, a reconstructed session, a subagent whose run raised -- would
        have been handed every session in the process rather than an error.
        Unreachable today and pinned anyway, because what makes it
        unreachable lives in a different module."""
        _start(memory=_FakeMemory("mine"))
        nobody = _FakeMemory(None)

        assert registry.dispatch("shell_sessions", {},
                                 memory=nobody)["sessions"] == []
        assert "No session" in registry.dispatch(
            "shell_output", {"session": "s1"}, memory=nobody)["error"]
        assert "No session" in registry.dispatch(
            "shell_kill", {"session": "s1"}, memory=nobody)["error"]

    @pytest.mark.parametrize("host_tool", [None, *COMMAND_GATED])
    def test_output_is_paged_and_redacted(self, manager, session_starter, monkeypatch, host_tool):
        if host_tool:
            set_posture(monkeypatch, allow_host_backend=True, auto_approve_host_commands=True,
                        host_inherit_environment=True, host_no_limits=True, shell_approval_mode="always")
            params = _params(backend="host")
            if host_tool == "shell_monitor":
                params["pattern"] = "key"
            _start(host_tool, params)
            assert session_starter.started[0]["backend"] == "host"
        else:
            _start()
        process = session_starter.started[0]["process"]
        process.write(f"key {SECRET}\n")
        process.exit(0)

        def page():
            return registry.dispatch("shell_output", {"session": "s1"},
                                     memory=_FakeMemory())

        assert _until(lambda: page()["total_chars"] > 0)
        result = page()

        assert SECRET not in str(result)
        assert "[REDACTED]" in result["text"]

    def test_a_limit_above_the_cap_is_capped(self, manager,
                                             session_starter):
        """Measured where the cap can actually SHOW: a page read from the
        TAIL of output longer than the cap.

        Two earlier drafts could not see it. The first wrote 200 characters
        and asserted `<= MAX_TOOL_OUTPUT_CHARS`, which is true of any short page --
        it survived the mutation that removed the cap outright. The second
        wrote past the cap but read from offset 0, where a page stops at the
        head buffer's own bound (10 000) and is shorter than the 50 000 cap
        whether or not the cap exists.
        """
        head = int(config.SHELL_SESSION_OUTPUT_HEAD_CHARS)
        written = head + config.MAX_TOOL_OUTPUT_CHARS * 3
        _start()
        session_starter.started[0]["process"].write("x" * written)
        assert _until(lambda: manager.row("s1").output_chars == written)

        result = registry.dispatch(
            "shell_output",
            {"session": "s1", "offset": head,
             "limit": config.MAX_TOOL_OUTPUT_CHARS * 10},
            memory=_FakeMemory())

        assert len(result["text"]) == config.MAX_TOOL_OUTPUT_CHARS
        assert result["more"] is True

    def test_the_agents_own_kill_reports_instead_of_waking_it(
            self, manager, session_starter):
        """SS-level behaviour asserted through the tool: the result carries
        what a wake would have said, and nothing is left to wake with."""
        _start("shell_monitor", _params(command="tail -f log",
                                        pattern="ERROR"))
        process = session_starter.started[0]["process"]
        process.write("ERROR one\nstill going\n")
        assert _until(lambda: manager.row("s1").match_count == 1)

        result = registry.dispatch("shell_kill", {"session": "s1"},
                                   memory=_FakeMemory())

        assert result["status"] == ss.KILLED
        assert "still going" in result["output_tail"]
        assert result["unreported_matches"]["lines"] == ["ERROR one"]
        assert not manager.pending("t1")


def _until(predicate, timeout=5.0):
    import time
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.01)
    return predicate()


# ===========================================================================
# ---- The control field the gate reads (batch 108) -------------------------
# ===========================================================================

class TestTheControlFieldIsCoerced:
    """`declared_control`, and why a `params.get()` was not enough.

    A control key skips approval (SS30), the skip sits ABOVE the mode
    switch, and the gate reads the model's tool-call input BEFORE Pydantic
    has seen it. So the question "is this a control key" was being asked
    as "is this truthy", which is a wider question than
    `Optional[Literal["interrupt", "eof"]]` asks two layers down.

    WHAT WOULD MAKE THIS CLASS VACUOUS: testing only the two good values.
    They worked before. Everything here is about the values that are NOT
    control keys and were being treated as though they were.
    """

    @pytest.mark.parametrize("value,expected", [
        ("interrupt", "interrupt"),
        ("eof", "eof"),
        # Every one of these was truthy, and none is a control key.
        ("xyz", ""),
        ("INTERRUPT", ""),
        (True, ""),
        (1, ""),
        (["interrupt"], ""),
        ({"control": "interrupt"}, ""),
        (None, ""),
    ])
    def test_only_a_recognised_key_counts(self, value, expected):
        assert shell_sessions.declared_control({"control": value}) == expected

    def test_a_missing_field_and_a_non_dict_are_both_empty(self):
        assert shell_sessions.declared_control({}) == ""
        assert shell_sessions.declared_control("not a dict") == ""
        assert shell_sessions.declared_control(None) == ""

    def test_the_vocabulary_is_the_runners_own(self):
        """Read off `core.shell_sessions.CONTROLS` rather than a second
        spelling of the two literals. A gate and a runner each carrying
        their own copy of a vocabulary is the drift #157 came from."""
        for name in ss.CONTROLS:
            assert shell_sessions.declared_control({"control": name}) == name

    def test_the_schema_and_the_gate_admit_the_same_two(self):
        """The third copy. `InputParams.control` is a `Literal`, so a
        widening there with no matching widening in `CONTROLS` would give
        the runner a key the gate never saw."""
        import typing

        field = shell_sessions.InputParams.model_fields["control"]
        admitted = set()
        for arg in typing.get_args(field.annotation):
            admitted.update(a for a in typing.get_args(arg)
                            if isinstance(a, str))
        assert admitted == set(ss.CONTROLS)


class TestOnlyARecognisedControlSkipsTheQuestion:
    """The gate's own behaviour, at both polarities.

    Under `always` a control key is STILL ungated -- that is SS30 and it is
    deliberate. What must not happen is a value that merely looks like one
    being waved past the same step.
    """

    def test_a_real_control_is_ungated_even_under_always(self, monkeypatch):
        set_posture(monkeypatch, shell_approval_mode="always")

        assert shell_sessions.input_approval_check(
            "shell_input", {"session": "s1", "control": "interrupt"}) is False

    def test_a_lookalike_falls_through_to_the_ordinary_ladder(
            self, monkeypatch):
        set_posture(monkeypatch, shell_approval_mode="always")

        assert shell_sessions.input_approval_check(
            "shell_input", {"session": "s1", "control": "xyz",
                            "text": "echo hi"}) is True

    def test_a_lookalike_carrying_a_protected_segment_asks_under_tiered(
            self, monkeypatch):
        """The case the old read got wrong in the direction that matters:
        `control` truthy meant the text was never examined at all."""
        set_posture(monkeypatch, shell_approval_mode="tiered")

        assert shell_sessions.input_approval_check(
            "shell_input", {"session": "s1", "control": True,
                            "text": "cat .venastine/settings.json"}) is True
