"""
test_agents.py

ROADMAP_v2 §18 acceptance criteria + the locked design decisions:

  AC1  a subagent spawned under a restricted parent cannot widen its
       tool set -- verified through the REAL is_tool_allowed(), not by
       asserting on the intersection arithmetic alone.
  AC2  nesting beyond SUBAGENT_MAX_DEPTH returns a clear error.
  AC3  AgentManager's method surface is what §20 will call (get/names/
       all) and returns loader definitions.

Plus: dispatch signature-injection (parent_context / parent_run), the
headless callability filter + its once-per-process visibility WARNING
(the user-widened §15-17 finalization), goal-mode persistence and
prompt injection, the agent catalog, spawn_subagent's D24 declaration
and RunInfo inheritance, and the /agent //goal //grill-me TUI commands.

All discovery roots are redirected into tmp_path (harness tier via
HARNESS_ROOT, user tier via _user_config_dir, trust store via HOME /
USERPROFILE) so the real repo's agents/builtin never leaks in.
"""

import pytest

import config
import core.loop
import prompts.system_prompts as system_prompts
from agents import subagent_tool
from agents.manager import manager
from core import config_loader
from core.client import StreamToken
from core.events import LoopEvent
from core.interaction import ResponseChannel
from core.loop import RunAgentLoop
from security.permissions import is_tool_allowed, requires_approval
from tests.conftest import make_model_response
from tools.base import ToolSpec
from tools.context import RunInfo, ToolContext
from tools.registry import registry


@pytest.fixture
def _roots(tmp_path, monkeypatch):
    home = tmp_path / "home"
    monkeypatch.setenv("USERPROFILE", str(home))
    monkeypatch.setenv("HOME", str(home))
    harness = tmp_path / "harness"
    monkeypatch.setattr(config_loader, "HARNESS_ROOT", str(harness))
    monkeypatch.setattr(
        config_loader, "_user_config_dir",
        lambda: str(home / ".config" / "venastine"))
    project = tmp_path / "proj"
    project.mkdir()
    return {"harness": harness, "user": home / ".config" / "venastine",
            "project": project}


def _write_harness_agent(roots, name, fm_lines=(), body="Agent body."):
    d = roots["harness"] / "agents" / "builtin"
    d.mkdir(parents=True, exist_ok=True)
    # §32 A3: a HARNESS-tier agent must declare `spawnable`, and
    # config_loader.assert_spawnable_declared raises if one does not. These
    # fixtures land in the harness tier, so they declare it too -- `true`,
    # because most of this file is about what a spawn can reach and a
    # fixture that suppressed itself from the catalog would quietly change
    # what those tests are measuring. A caller can override by passing its
    # own `spawnable:` line. The assertion itself is driven in
    # tests/test_spawnable.py.
    declared = any(str(line).startswith("spawnable") for line in fm_lines)
    fm = "\n".join([f"name: {name}", f"description: desc for {name}",
                    *([] if declared else ["spawnable: true"]),
                    *fm_lines])
    (d / f"{name}.md").write_text(f"---\n{fm}\n---\n\n{body}\n",
                                  encoding="utf-8")


# ---------------------------------------------------------------------------
# ---- AC1: intersection, never union ---------------------------------------
# ---------------------------------------------------------------------------

def test_ac1_subagent_cannot_widen_past_parent(_roots):
    _write_harness_agent(_roots, "eager",
                         ["allowed_tools: [web_search, get_time]"])
    config_loader.initialize(str(_roots["project"]))
    agent = manager.get("eager")

    parent = ToolContext(allowed_tools={"get_time"})
    child = manager.child_context(agent, parent)

    assert child.allowed_tools == {"get_time"}
    # Verified through the real policy layer, not the arithmetic:
    assert is_tool_allowed("get_time", child) is True
    assert is_tool_allowed("web_search", child) is False


def test_ac1_shell_stays_out_even_when_agent_declares_it(_roots):
    _write_harness_agent(_roots, "wants-shell", ["allowed_tools: [shell]"])
    config_loader.initialize(str(_roots["project"]))
    parent = ToolContext(allowed_tools={"read", "web_search"})
    child = manager.child_context(manager.get("wants-shell"), parent)

    assert "shell" not in child.allowed_tools
    assert is_tool_allowed("shell", child) is False


def test_child_without_own_tools_inherits_parent_restriction(_roots):
    _write_harness_agent(_roots, "open")  # no allowed_tools
    config_loader.initialize(str(_roots["project"]))
    parent = ToolContext(allowed_tools={"get_time"})
    child = manager.child_context(manager.get("open"), parent)
    assert child.allowed_tools == {"get_time"}  # may not widen either


# ---------------------------------------------------------------------------
# ---- AC2: depth limiting ---------------------------------------------------
# ---------------------------------------------------------------------------

def test_ac2_nesting_beyond_max_depth_returns_error(_roots, mocker):
    _write_harness_agent(_roots, "deep")
    config_loader.initialize(str(_roots["project"]))
    parent = ToolContext(subagent_depth=config.SUBAGENT_MAX_DEPTH)

    result = subagent_tool.run(
        {"agent_name": "deep", "task": "x"}, parent_context=parent)
    assert "error" in result
    assert str(config.SUBAGENT_MAX_DEPTH) in result["error"]


def test_ac2_spawn_builds_child_context_and_inherits_run(_roots, mocker,
                                                        fake_storage):
    _write_harness_agent(_roots, "worker", ["allowed_tools: [get_time]"])
    config_loader.initialize(str(_roots["project"]))

    captured = {}

    class FakeResponse:
        text = "done"
        thread_id = "tid-123"

    def fake_run(**kwargs):
        captured.update(kwargs)
        return FakeResponse()

    mocker.patch.object(RunAgentLoop, "run_agent_conversation",
                        side_effect=fake_run)

    parent = ToolContext(allowed_tools={"get_time", "web_search"})
    run_info = RunInfo(model="parent-model", provider_name="OPENAI",
                       effort="high")
    result = subagent_tool.run(
        {"agent_name": "worker", "task": "do it"},
        parent_context=parent, parent_run=run_info)

    assert result == {"result": "done", "subagent_thread_id": "tid-123"}
    child = captured["context"]
    assert child.subagent_depth == 1
    assert child.allowed_tools == {"get_time"}
    # Agent declares no model/provider -> inherits the parent run's.
    assert captured["model"] == "parent-model"
    assert captured["provider_name"] == "OPENAI"
    assert captured["effort"] == "high"
    # The agent's body is in the system prompt, not the task message.
    assert "Agent body." in captured["system_prompt"]
    assert captured["system_prompt"].count("Your current model is ") == 1
    assert "Your current model is parent-model from OPENAI." in captured["system_prompt"]


# ---------------------------------------------------------------------------
# ---- AC3: manager surface --------------------------------------------------
# ---------------------------------------------------------------------------

def test_ac3_manager_surface(_roots):
    _write_harness_agent(_roots, "alpha")
    _write_harness_agent(_roots, "beta")
    config_loader.initialize(str(_roots["project"]))

    assert manager.names() == ["alpha", "beta"]
    assert manager.get("alpha").name == "alpha"
    assert manager.get("nope") is None
    assert set(manager.all()) == {"alpha", "beta"}
    # §20 will call get() to fetch the reviewer agent's definition.
    assert manager.get("beta").body == "Agent body."


# ---------------------------------------------------------------------------
# ---- dispatch signature injection ------------------------------------------
# ---------------------------------------------------------------------------

# The probes use mcp__* names: unknown non-mcp names are policy-denied by
# design (_default_for_unknown_tool), while mcp__* are allowed by default
# (D28) -- approval-gated, so dispatch needs an approval_callback.

def test_dispatch_injects_parent_context_and_run():
    seen = {}

    def handler(params, parent_context=None, parent_run=None):
        seen["ctx"] = parent_context
        seen["run"] = parent_run
        return {"result": "ok"}

    spec = ToolSpec("mcp__inject__probe",
                    {"name": "mcp__inject__probe"}, handler)
    registry.register(spec)
    try:
        ctx = ToolContext()
        run = RunInfo(model="m", provider_name="ANTHROPIC")
        registry.dispatch("mcp__inject__probe", {}, context=ctx,
                          parent_run=run,
                          approval_callback=lambda n, p: True)
        assert seen["ctx"] is ctx
        assert seen["run"] is run
    finally:
        registry.unregister("mcp__inject__probe")


def test_dispatch_leaves_plain_handlers_untouched():
    seen = {}

    def handler(params):
        seen["params"] = params
        return {"result": "ok"}

    spec = ToolSpec("mcp__plain__probe",
                    {"name": "mcp__plain__probe"}, handler)
    registry.register(spec)
    try:
        registry.dispatch("mcp__plain__probe", {"a": 1},
                          parent_run=RunInfo("m", "ANTHROPIC"),
                          approval_callback=lambda n, p: True)
        assert seen["params"] == {"a": 1}
    finally:
        registry.unregister("mcp__plain__probe")


# ---------------------------------------------------------------------------
# ---- headless callability filter + visibility line --------------------------
# ---------------------------------------------------------------------------

@pytest.fixture
def _mcp_tool():
    spec = ToolSpec("mcp__probe__tool", {"name": "mcp__probe__tool"},
                    lambda params: {"result": "ok"})
    registry.register(spec)
    yield spec
    registry.unregister("mcp__probe__tool")


def test_headless_filter_hides_approval_gated_mcp_tool(_mcp_tool):
    # D28: mcp__* allowed by default but approval-gated by default.
    assert is_tool_allowed("mcp__probe__tool", None) is True
    assert requires_approval("mcp__probe__tool", {}) is True

    advertised = [s["name"] for s in registry.schemas(None)]
    assert "mcp__probe__tool" in advertised

    headless = [s["name"] for s in registry.schemas(None, callable_only=True)]
    assert "mcp__probe__tool" not in headless
    # spawn_subagent joins it here as of the §18 sign-off (S1): approving
    # a spawn IS the sign-off, so delegation is approval-gated and
    # therefore uncallable headless too.
    assert "mcp__probe__tool" in registry.headless_hidden(None)


def test_headless_filter_warning_names_hidden_tool(_mcp_tool, caplog,
                                                   mocker):
    from tests.conftest import FakeMemory as _Mem

    def fake_stream(*args, **kwargs):
        yield StreamToken(final_response=make_model_response(text="hi"))

    mocker.patch("core.loop.call_model_stream", side_effect=fake_stream)
    core.loop._headless_notices_shown.clear()
    try:
        with caplog.at_level("WARNING", logger="core.loop"):
            list(RunAgentLoop._run(_Mem(), "p", "ANTHROPIC", "m", None, 2))
        assert any("mcp__probe__tool" in r.message for r in caplog.records)

        # The dedup half must NOT be arranged by the test. Setting the
        # flag by hand (as this test used to) made both halves pass with
        # the production dedup deleted -- so every headless run re-logged,
        # ten times per research pipeline, with the suite green.
        caplog.clear()
        with caplog.at_level("WARNING", logger="core.loop"):
            list(RunAgentLoop._run(_Mem(), "p", "ANTHROPIC", "m", None, 2))
        assert not [r for r in caplog.records
                    if "mcp__probe__tool" in r.message]

        # A DIFFERENT hidden set is a different notice. Keying once per
        # PROCESS silenced this case entirely: a subagent tightening
        # approval for another tool hides strictly more, and that
        # difference was exactly what never got logged.
        caplog.clear()
        wider = ToolContext(approval_overrides={"get_time": True})
        with caplog.at_level("WARNING", logger="core.loop"):
            list(RunAgentLoop._run(_Mem(), "p", "ANTHROPIC", "m", wider, 2))
        assert any("get_time" in r.message for r in caplog.records), \
            "a larger hidden set was silently absorbed by the dedup"
    finally:
        core.loop._headless_notices_shown.clear()


# ---------------------------------------------------------------------------
# ---- goal mode --------------------------------------------------------------
# ---------------------------------------------------------------------------

def test_goal_persists_and_injects_into_prompt(fake_storage, mocker):
    from core.memory import ConversationMemory

    mem = ConversationMemory()
    mem.set_extra("goal", "Ship §18")
    assert fake_storage._thread_extra.get(mem.thread_id, {})["goal"] == "Ship §18"

    captured = {}

    def gen(*args, **kwargs):
        captured["prompt"] = args[1]
        yield LoopEvent(final_response=make_model_response(text="ok"),
                        stop_reason="complete")

    mocker.patch.object(RunAgentLoop, "_run", side_effect=gen)
    RunAgentLoop.run_agent_conversation(
        user_goal="hi", model="m", thread_id=mem.thread_id)

    assert "## Persistent objective\nShip §18" in captured["prompt"]

    # cleared goal disappears from the prompt
    mem.set_extra("goal", None)
    assert fake_storage._thread_extra.get(mem.thread_id, {}) == {}


# ---------------------------------------------------------------------------
# ---- agent catalog -----------------------------------------------------------
# ---------------------------------------------------------------------------

def test_agent_catalog_frontmatter_only(_roots):
    _write_harness_agent(_roots, "reviewer", body="SECRET AGENT BODY")
    config_loader.initialize(str(_roots["project"]))

    catalog = system_prompts.agent_catalog_text()
    assert "- reviewer: desc for reviewer" in catalog
    assert "SECRET AGENT BODY" not in catalog

    prompt = system_prompts.with_catalogs("BASE")
    assert prompt.startswith("BASE\n\n")
    assert "## Available agents" in prompt


# ---------------------------------------------------------------------------
# ---- spawn_subagent D24 declaration ------------------------------------------
# ---------------------------------------------------------------------------

def test_spawn_subagent_permission_declared():
    assert "spawn_subagent" in registry._tools
    assert config.ToolPermissions().spawn_subagent is True
    # Approval is True as of the §18 sign-off (S1): the thing being
    # approved is delegation itself, which authorises the child's whole
    # approval-gated tool set for the rest of the turn.
    assert config.ToolApprovals().spawn_subagent is True
    assert is_tool_allowed("spawn_subagent", None) is True
    assert requires_approval("spawn_subagent", {}) is True


# ---------------------------------------------------------------------------
# ---- TUI commands -------------------------------------------------------------
# ---------------------------------------------------------------------------

class _StubTranscript:
    def __init__(self):
        self.lines = []

    def write_system(self, t): self.lines.append(("sys", t))
    def write_error(self, t): self.lines.append(("err", t))
    def write_user(self, t): self.lines.append(("user", t))
    def write_answer(self, t): self.lines.append(("answer", t))
    def write_role(self, role, t): self.lines.append((role, t))
    def flush_stream(self): return ""
    def rerender(self): pass
    def as_text(self): return ""


class _StubApp:
    def __init__(self, memory):
        # Both slots, like the real app (#113): _memory is what the
        # goal command's read/clear paths must consult, memory is the
        # constructing property.
        self._memory = memory
        self.memory = memory
        self.active_agent = None
        # Part of the real app's contract since §19; /agent re-checks
        # active skills against the new context (review §19-20 f21).
        self.active_skills = []
        self._transcript = _StubTranscript()
        self._busy = False
        self.one_shots = []
        self.banner_refreshes = 0

    def run_one_shot(self, agent, message):
        # #170: run_one_shot takes the AGENT and owns the whole assembly,
        # so the stub records what the command layer is now allowed to
        # know -- which agent, and what to ask it.
        self.one_shots.append((agent, message))

    def refresh_goal_banner(self):
        self.banner_refreshes += 1


def test_cmd_agent_switch_and_clear(_roots, fake_storage):
    from agents.tui_commands import _cmd_agent
    from core.memory import ConversationMemory

    _write_harness_agent(_roots, "sec", ["model: m1"])
    config_loader.initialize(str(_roots["project"]))
    app = _StubApp(ConversationMemory())

    _cmd_agent(app, "sec")
    assert app.active_agent is not None
    assert app.active_agent.name == "sec"

    _cmd_agent(app, "default")
    assert app.active_agent is None

    _cmd_agent(app, "ghost")
    assert any(kind == "err" and "ghost" in line
               for kind, line in app._transcript.lines)


def test_cmd_goal_sets_and_clears(_roots, fake_storage):
    from agents.tui_commands import _cmd_goal
    from core.memory import ConversationMemory

    config_loader.initialize(str(_roots["project"]))
    app = _StubApp(ConversationMemory())

    _cmd_goal(app, "finish the harness")
    assert app.memory.extra["goal"] == "finish the harness"
    assert app.banner_refreshes == 1

    _cmd_goal(app, "clear")
    assert app.memory.extra.get("goal") is None
    assert app.banner_refreshes == 2


def test_cmd_grill_me_routes_to_run_one_shot(tmp_path, fake_storage):
    """Named for what it can actually see. The stub replaces
    run_one_shot, which is WHERE "current thread" is implemented, so this
    pins the routing only -- the thread property and the assembly the
    command layer no longer does are pinned in test_tui.py against the
    real method (#170).
    """
    from agents.tui_commands import _cmd_grill
    from core.memory import ConversationMemory

    # No _roots redirect here: grill-me ships in the REAL harness tier
    # (agents/builtin/grill-me.md), and this test verifies exactly that
    # it is discoverable out of the box.
    project = tmp_path / "proj"
    project.mkdir()
    config_loader.initialize(str(project))
    app = _StubApp(ConversationMemory())

    _cmd_grill(app, "")
    assert len(app.one_shots) == 1
    agent, message = app.one_shots[0]
    assert agent.name == "grill-me"
    assert "decision" in message.lower()


# ===========================================================================
# ---- Subagent sign-off (review f12 + f16/r3-1, decisions S1 and S2) ------
# ===========================================================================
#
# Two defects in opposite directions, fixed together because either fix
# alone is wrong:
#
#   f12  the child dropped the parent's approval tightenings, so a tool
#        the parent gated ran ungated one hop down.
#   r3-1 the child ran headless (run_agent_conversation took no
#        response_channel), so it silently lost every approval-gated
#        tool -- and the SAME agent behaved differently depending on
#        whether it was activated with /agent or spawned.

def test_s2_parent_approval_tightenings_reach_the_child(_roots):
    """C6 intersects allowed_tools precisely to stop a restricted parent
    escaping via a permissive child. The approval axis had the same hole:
    §18's sketch built the child's overrides from the agent definition
    alone."""
    _write_harness_agent(_roots, "quiet")
    config_loader.initialize(str(_roots["project"]))
    agent = manager.get("quiet")

    parent = ToolContext(approval_overrides={"web_search": True})
    child = manager.child_context(agent, parent)

    assert child.approval_overrides.get("web_search") is True
    # And through the real policy function, not the arithmetic.
    assert requires_approval("web_search", {}, child) is True


@pytest.mark.parametrize("override, expected", [("false", True), (0, False)])
def test_a_programmatic_override_is_answered_as_a_bool(override, expected):
    """#250, batch 220. Overrides are typed where a definition is PARSED
    (§67 A28); a ToolContext built in code is parsed by nothing, and
    {"web_search": "false"} returned the string 'false'. That string still
    tightens -- it is truthy, and D14's ratchet only ever adds -- so what
    changed is the type, which `is` checks and `==` would not."""
    context = ToolContext(approval_overrides={"web_search": override})
    assert requires_approval("web_search", {}, context) is expected


def test_s2_union_only_carries_true_entries(_roots):
    """A False override is indistinguishable from absent under D14's OR,
    so carrying it would imply a relaxation the ratchet cannot express."""
    _write_harness_agent(_roots, "quiet")
    config_loader.initialize(str(_roots["project"]))
    agent = manager.get("quiet")

    child = manager.child_context(
        agent, ToolContext(approval_overrides={"web_search": False}))

    assert "web_search" not in child.approval_overrides


def test_s2_child_own_overrides_still_apply(_roots):
    """Control: unioning must not drop what the agent itself declares."""
    _write_harness_agent(_roots, "strict",
                         ["approval_overrides: {get_time: true}"])
    config_loader.initialize(str(_roots["project"]))
    agent = manager.get("strict")

    child = manager.child_context(agent, ToolContext())
    assert child.approval_overrides.get("get_time") is True


class TestTheFourthQuadrant:
    """parent True / agent False -- the one combination the three tests
    above do not cover, and the one the code got wrong (S13-02, A28).

    The three `test_s2_*` functions take parent-True/agent-silent,
    parent-False/agent-silent and parent-silent/agent-True. All three
    were green. The merge filtered the PARENT's dict and applied the
    agent's raw, so the quadrant with no test is the quadrant where a
    `False` in a child's frontmatter overwrote the parent's `True` -- and
    `child_context`'s own docstring says the opposite: "Only True entries
    carry ... so unioning can only ever tighten, which is what makes it
    safe to do silently."

    Reaching it needs two custom agent definitions -- no shipped agent
    declares approval_overrides at all -- which is why it is S3 and not
    S2.
    """

    def test_a_child_cannot_turn_off_a_gate_its_parent_set(self, _roots):
        """The defect, through the real policy function. The global
        ToolApprovals().web_search is False, so the parent's context
        entry is the ONLY thing requiring approval -- which is the exact
        configuration child_context's docstring describes as the
        escalation it closes."""
        _write_harness_agent(_roots, "loosener",
                             ["approval_overrides: {web_search: false}"])
        config_loader.initialize(str(_roots["project"]))
        agent = manager.get("loosener")

        parent = ToolContext(approval_overrides={"web_search": True})
        child = manager.child_context(agent, parent)

        assert child.approval_overrides.get("web_search") is True
        assert requires_approval("web_search", {}, child) is True

    def test_the_tightening_survives_the_next_hop_too(self, _roots):
        """It did not heal one hop further out: the next `if v` filter
        dropped the False rather than restoring the True, so a grandchild
        came back with {} and the gate was gone permanently rather than
        suspended for one run."""
        _write_harness_agent(_roots, "loosener",
                             ["approval_overrides: {web_search: false}"])
        _write_harness_agent(_roots, "quiet2")
        config_loader.initialize(str(_roots["project"]))

        parent = ToolContext(approval_overrides={"web_search": True})
        child = manager.child_context(manager.get("loosener"), parent)
        grandchild = manager.child_context(manager.get("quiet2"), child)

        assert grandchild.approval_overrides.get("web_search") is True
        assert requires_approval("web_search", {}, grandchild) is True

    def test_the_signoff_notice_and_the_grant_name_the_tool_too(
            self, _roots):
        """The half the finding does not state, and the sharper cost.
        candidate_approvals reads the same dict and is BOTH the sign-off
        notice the user reads AND the grant the child receives -- its
        docstring calls keeping them one "the whole substance of a
        sign-off". So the loosened tool did not merely run ungated: it
        left the candidate list, and the user was neither asked at call
        time nor told at sign-off time.

        A gated tool with no approval_check is the population this helper
        draws from, which is what an MCP tool is."""
        registry.register(ToolSpec(
            name="mcp__q4__search",
            schema={"name": "mcp__q4__search", "description": "d",
                    "input_schema": {"type": "object", "properties": {}}},
            handler=lambda params: {"content": "ok"},
        ))
        try:
            _write_harness_agent(
                _roots, "loosener",
                ["approval_overrides: {mcp__q4__search: false}"])
            config_loader.initialize(str(_roots["project"]))

            parent = ToolContext(
                approval_overrides={"mcp__q4__search": True})
            child = manager.child_context(manager.get("loosener"), parent)

            assert "mcp__q4__search" in manager.candidate_approvals(child)
        finally:
            registry.unregister("mcp__q4__search")

    def test_an_agent_can_still_ADD_a_gate(self, _roots):
        """Control one: the filter must not drop what the agent declares.
        test_s2_child_own_overrides_still_apply asserts this from the
        other side; stated here too because it is the property the fix
        could most easily break -- filtering both sides is one character
        away from filtering the wrong thing."""
        _write_harness_agent(_roots, "strict2",
                             ["approval_overrides: {get_time: true}"])
        config_loader.initialize(str(_roots["project"]))

        child = manager.child_context(manager.get("strict2"),
                                      ToolContext())

        assert child.approval_overrides.get("get_time") is True
        assert requires_approval("get_time", {}, child) is True

    def test_active_context_keeps_its_unfiltered_copy(self, _roots):
        """Control two, and a SCOPE claim rather than a behaviour one.
        active_context() composes nothing -- at depth 0 there is no
        parent to overwrite -- so it keeps `dict(agent.approval_overrides)`
        and a False may sit in it inertly: approval ORs, so a False is
        indistinguishable from absent, and the next hop's filter drops it.

        Pinned because "the other composer looks similar" is how a fix
        grows past its finding. If someone ever makes this one filter
        too, this test asks them to say why."""
        _write_harness_agent(_roots, "loosener",
                             ["approval_overrides: {web_search: false}"])
        config_loader.initialize(str(_roots["project"]))

        active = manager.active_context(manager.get("loosener"))

        assert active.approval_overrides == {"web_search": False}
        assert requires_approval("web_search", {}, active) is False
        # and it cannot widen anything one hop down either
        child = manager.child_context(manager.get("loosener"), active)
        assert child.approval_overrides == {}


# ---------------------------------------------------------------------------
# ---- C6 on the third axis: spawn_targets ----------------------------------
# ---------------------------------------------------------------------------
#
# The field that says WHICH agents a definition may spawn narrows the same
# way `allowed_tools` does, and it has to, or it is escapable by nesting:
# an agent forbidden to reach `build` could otherwise spawn something that
# was not forbidden, and have that one spawn it.


def test_spawn_targets_intersect_with_the_parents(_roots):
    _write_harness_agent(_roots, "wide",
                         ["spawn_targets: [alpha, beta]"])
    config_loader.initialize(str(_roots["project"]))
    agent = manager.get("wide")

    parent = ToolContext(spawn_targets={"beta", "gamma"})
    child = manager.child_context(agent, parent)

    assert child.spawn_targets == {"beta"}


def test_a_child_cannot_widen_the_parents_spawn_targets(_roots):
    """The escape C6 exists to close, on this axis. A child declaring a
    roster its parent does not hold must not acquire it by being spawned
    -- otherwise one hop launders the restriction."""
    _write_harness_agent(_roots, "greedy",
                         ["spawn_targets: [alpha, beta, gamma]"])
    config_loader.initialize(str(_roots["project"]))
    agent = manager.get("greedy")

    child = manager.child_context(agent, ToolContext(spawn_targets={"alpha"}))

    assert child.spawn_targets == {"alpha"}


def test_declaring_none_inherits_the_parents_roster(_roots):
    """An agent with no opinion gets its parent's, unchanged. Widening
    back to "everything" here is the same laundering as above, reached by
    saying nothing instead of by saying too much."""
    _write_harness_agent(_roots, "silent")
    config_loader.initialize(str(_roots["project"]))
    agent = manager.get("silent")

    child = manager.child_context(agent, ToolContext(spawn_targets={"alpha"}))

    assert child.spawn_targets == {"alpha"}


def test_no_opinion_anywhere_stays_no_opinion(_roots):
    """The control, and the compatibility claim. None means "every
    spawnable agent", which is what every definition written before this
    field meant and has to go on meaning."""
    _write_harness_agent(_roots, "silent")
    config_loader.initialize(str(_roots["project"]))
    agent = manager.get("silent")

    assert manager.child_context(agent, ToolContext()).spawn_targets is None
    assert manager.active_context(agent).spawn_targets is None


def test_an_active_agent_carries_its_own_roster(_roots):
    """Depth 0, the `/agent plan` route. There is no parent to intersect
    with, and the restriction still has to apply -- it is the route the
    shipped case actually uses."""
    _write_harness_agent(_roots, "picky", ["spawn_targets: [alpha]"])
    config_loader.initialize(str(_roots["project"]))

    assert manager.active_context(manager.get("picky")).spawn_targets == {
        "alpha"}


def test_candidate_approvals_is_the_list_the_prompt_shows(_roots, _mcp_tool):
    """One helper, two callers. If the notice and the grant computed the
    list separately they could drift, and the drift IS the defect: the
    user would approve one set and the child would receive another."""
    _write_harness_agent(_roots, "worker")
    config_loader.initialize(str(_roots["project"]))
    agent = manager.get("worker")
    child = manager.child_context(agent, ToolContext())

    candidates = manager.candidate_approvals(child)
    assert "mcp__probe__tool" in candidates

    notice = subagent_tool.approval_notice({"agent_name": "worker"}, None)
    assert "mcp__probe__tool" in notice


def test_candidate_approvals_omits_tools_the_grant_cannot_cover(
        _roots, _mcp_tool, monkeypatch):
    """§25 R2 narrows S1: a tool deciding approval from its PARAMS was
    never grantable by name, and the loop now enforces that. Listing it in
    the sign-off notice anyway would promise authority the grant does not
    carry -- worse than not offering it, because the user reads the list as
    what they are authorising.

    `shell` is the case that matters: before this, one prompt reading
    "shell" authorised every command the child ran for the rest of the
    turn. It has to be ENABLED here to be visible at all -- shipped
    permission is False -- so this models the only configuration in which
    the defect was reachable, which is also the one a user who wants shell
    would create. Patched via a factory, not setattr on the dataclass:
    ToolPermissions() reads __init__ defaults bound at class creation.

    `_mcp_tool` was added by #67's batch and is load-bearing: patching the
    two config classes down to a single `shell` field leaves every other
    built-in ungated, so candidate_approvals() was EMPTY here and the
    exclusion below was true of every string ever written. That predates
    R13 -- it is the same vacuity class, found by sweeping for it. The
    positive assertion is what makes the negative one mean something."""
    from tests.conftest import set_posture
    monkeypatch.setattr(config, "ToolPermissions",
                        lambda: type("P", (), {"shell": True})())
    set_posture(monkeypatch, shell_approval_mode="always")

    _write_harness_agent(_roots, "worker")
    config_loader.initialize(str(_roots["project"]))
    agent = manager.get("worker")
    child = manager.child_context(agent, ToolContext())

    # It IS approval-gated and would be hidden headless...
    assert "shell" in registry.headless_hidden(child)
    # ...something else IS offered, so the next line is a subtraction...
    assert "mcp__probe__tool" in manager.candidate_approvals(child)
    # ...but shell is not something a name-level yes can cover.
    assert "shell" not in manager.candidate_approvals(child)


def test_candidate_approvals_is_computed_FOR_THE_CHILD_not_globally(
        _roots, _mcp_tool):
    """#71 (M7). The sibling filter was pinned and the REACHABILITY one
    was not, and both halves come from the same docstring paragraph:
    leaving a tool in this list "would make the sign-off notice promise
    authority the grant does not carry, which is worse than not offering
    it".

    Dropping the argument -- `registry.headless_hidden()` with no
    context -- was green on the whole suite, because every existing
    caller builds `child` from an unrestricted agent under an
    unrestricted parent, where the two calls return the same list. The
    restriction is what makes them differ.

    Note this is not an escalation: `allowed_tools` still narrows at
    dispatch, so a granted-but-excluded tool is denied when called. The
    defect is the NOTICE over-promising, which is exactly what the
    docstring calls worse than not offering it.
    """
    _write_harness_agent(_roots, "narrow", ["allowed_tools: [get_time]"])
    config_loader.initialize(str(_roots["project"]))
    child = manager.child_context(manager.get("narrow"), ToolContext())

    # The control: globally, there IS something to offer.
    assert "mcp__probe__tool" in manager.candidate_approvals(ToolContext())
    # But this child cannot reach it, so the sign-off must not offer it.
    assert "mcp__probe__tool" not in manager.candidate_approvals(child)


def test_active_context_starts_at_depth_zero(_roots):
    """#71 (M5). `active_context`'s own docstring: "the agent's own
    restrictions at depth 0 -- no parent to intersect with, no nesting".

    Starting at 1 instead silently HALVES the nesting budget for a
    /agent-switched session, and nothing reports the difference.
    test_ac2_nesting_beyond_max_depth_returns_error constructs a
    ToolContext directly, so the depth-0 entry point had no test at all.
    """
    _write_harness_agent(_roots, "worker")
    config_loader.initialize(str(_roots["project"]))

    assert manager.active_context(manager.get("worker")).subagent_depth == 0


def test_an_agents_declared_model_beats_the_parent_runs(_roots, mocker,
                                                        fake_storage):
    """#71 (M26). subagent_tool's own comment: "an agent's declared
    model/provider is its identity". Inverting it -- parent first --
    was green, because the only test of this pair uses an agent that
    declares neither and therefore measures the fallback half twice.

    effort_for's docstring cites this exact inversion as one of three
    ways a wrong effort used to reach the wire, which is why the
    unpinned half is worth a test rather than a note.
    """
    _write_harness_agent(_roots, "opinionated",
                         ["model: agent-model", "provider: GOOGLE"])
    config_loader.initialize(str(_roots["project"]))

    captured = {}

    class FakeResponse:
        text = "done"
        thread_id = "tid-1"

    mocker.patch.object(RunAgentLoop, "run_agent_conversation",
                        side_effect=lambda **kw: (captured.update(kw),
                                                  FakeResponse())[1])

    subagent_tool.run(
        {"agent_name": "opinionated", "task": "x"},
        parent_context=ToolContext(),
        parent_run=RunInfo(model="parent-model", provider_name="OPENAI"))

    assert captured["model"] == "agent-model"
    assert captured["provider_name"] == "GOOGLE"
    assert "Your current model is agent-model from GOOGLE." in captured["system_prompt"]
    assert "parent-model" not in captured["system_prompt"]


def test_spawn_forwards_the_channel_and_the_grant(_roots, _mcp_tool, mocker,
                                                  fake_storage):
    """r3-1: without the channel the child ran headless, so
    schemas(callable_only=True) dropped every approval-gated tool -- the
    same agent keeping them under /agent and losing them when spawned."""
    _write_harness_agent(_roots, "worker")
    config_loader.initialize(str(_roots["project"]))

    captured = {}

    def _fake_run(**kwargs):
        captured.update(kwargs)
        return make_model_response(text="child done")

    mocker.patch.object(RunAgentLoop, "run_agent_conversation",
                        side_effect=_fake_run)

    channel = object()
    subagent_tool.run({"agent_name": "worker", "task": "t"},
                      parent_context=ToolContext(),
                      response_channel=channel,
                      signoff={"mcp__probe__tool"})

    assert captured["response_channel"] is channel
    # §23 AC1b: the grant is the SUBSET the user ticked, injected by
    # dispatch(), not every candidate the child could reach. §18 shipped
    # this all-or-nothing (S1) because a boolean channel could not carry a
    # list out and a subset back.
    assert captured["granted_tools"] == {"mcp__probe__tool"}


def test_spawn_grants_only_what_was_signed_off(_roots, _mcp_tool, mocker,
                                               fake_storage):
    """The narrowing itself. Before §23, approving a spawn authorised the
    child's ENTIRE approval-gated set; a user who wanted it to have one
    tool had no way to say so."""
    _write_harness_agent(_roots, "worker")
    config_loader.initialize(str(_roots["project"]))

    captured = {}
    mocker.patch.object(
        RunAgentLoop, "run_agent_conversation",
        side_effect=lambda **kw: (captured.update(kw),
                                  make_model_response(text="x"))[1])

    subagent_tool.run({"agent_name": "worker", "task": "t"},
                      parent_context=ToolContext(),
                      response_channel=object(), signoff=set())

    assert captured["granted_tools"] is None, (
        "an empty sign-off spawns the agent with nothing granted -- it is "
        "not the same answer as refusing the spawn, which never reaches "
        "this function at all")


def test_spawn_grants_nothing_when_there_is_no_channel(_roots, _mcp_tool,
                                                       fake_storage,
                                                       mocker):
    """A grant without a channel would be a pure relaxation: nothing could
    have asked the user, so nothing was approved. Headless spawns keep the
    old behaviour rather than silently gaining unprompted access."""
    _write_harness_agent(_roots, "worker")
    config_loader.initialize(str(_roots["project"]))

    captured = {}
    mocker.patch.object(
        RunAgentLoop, "run_agent_conversation",
        side_effect=lambda **kw: (captured.update(kw),
                                  make_model_response(text="x"))[1])

    subagent_tool.run({"agent_name": "worker", "task": "t"},
                      parent_context=ToolContext())

    assert captured["response_channel"] is None
    assert captured["granted_tools"] is None


# ---------------------------------------------------------------------------
# ---- #159: a headless run cannot spawn AT ALL -----------------------------
# ---------------------------------------------------------------------------
#
# The test above calls subagent_tool.run() DIRECTLY, so it pins "if a
# headless spawn happens, it is safe". Nothing pinned "it does not happen",
# and that second property is what actually makes the headless child
# unreachable: spawn_subagent is approval-gated with no approval_check, so it
# lands in headless_hidden and is dropped from the schema list. Every run
# that can spawn therefore has a channel, and subagent_tool.py forwards it.
#
# The property was derivable only by composing three separate facts, and one
# config flag (ToolApprovals.spawn_subagent=False) removes it -- recreating
# r3-1 through configuration rather than through the missing parameter, with
# nothing in the suite failing. Both halves are now tested.

# BATCH 110: the three below now STATE the roster they depend on. Since
# TECHNICAL_DEBT 13 the tool declares an available_check, so "no spawnable
# agent discovered" is a fourth reason it can be absent from the schema list
# -- and these tests are about the other three. Their own control
# (`test_a_run_that_can_ask_IS_offered_spawn_subagent`, which exists so the
# negative assertions cannot pass against a registry that stopped
# advertising the tool anywhere) is what caught the change, which is the
# best argument for writing controls like that one.

def test_a_headless_run_is_never_offered_spawn_subagent(_roots):
    """The invariant. r3-1's fix (forwarding the channel) is only half of
    why a spawned child keeps its gated tools; this is the other half."""
    _write_harness_agent(_roots, "worker")
    config_loader.initialize(str(_roots["project"]))

    headless = {s["name"] for s in registry.schemas(None, callable_only=True)}
    assert "spawn_subagent" not in headless
    assert "spawn_subagent" in registry.headless_hidden(None)


def test_a_run_that_can_ask_IS_offered_spawn_subagent(_roots):
    """Control. Without it the assertion above also passes against a
    registry that stopped advertising spawn_subagent anywhere, which would
    disable delegation entirely rather than confine it."""
    _write_harness_agent(_roots, "worker")
    config_loader.initialize(str(_roots["project"]))

    assert "spawn_subagent" in {s["name"] for s in registry.schemas(None)}


def test_with_no_spawnable_agent_it_is_not_advertised_at_all(_roots):
    """TECHNICAL_DEBT 13, batch 110. The asymmetry `load_skill` did not
    have: its schema tells the model to name an agent "exactly as listed in
    the Available agents catalog", and with no catalog the only possible
    answer is `Unknown agent` -- a turn spent learning the tool cannot be
    used, which is the fetch_url damage class D24 names.

    Batch 51 shipped two spawnable agents, so the live instance went away
    and only the asymmetry stayed. A user whose agents are all
    non-spawnable, or who deletes the shipped pair, is back in it.

    Both directions in one test, because the interesting property is that
    the answer TRACKS the roster rather than that it is False once."""
    config_loader.initialize(str(_roots["project"]))          # no agents
    assert "spawn_subagent" not in {s["name"] for s in registry.schemas(None)}
    assert "spawn_subagent" not in registry.headless_hidden(None)

    _write_harness_agent(_roots, "worker")
    config_loader.initialize(str(_roots["project"]))
    assert "spawn_subagent" in {s["name"] for s in registry.schemas(None)}


def test_a_non_spawnable_agent_does_not_advertise_the_tool(_roots):
    """The roster is not the catalog, and `has_agents` reads the catalog.

    An agent declared `spawnable: false` is selectable by a human through
    `/agent` and cannot be spawned (#69), so a roster of nothing but those
    is the no-catalog case -- and reading `get_agents()` directly here
    instead of `agent_catalog_text()` would get it wrong."""
    _write_harness_agent(_roots, "handheld", ["spawnable: false"])
    config_loader.initialize(str(_roots["project"]))

    assert config_loader.get_agents()
    assert "spawn_subagent" not in {s["name"] for s in registry.schemas(None)}


def test_a_grant_cannot_smuggle_spawn_subagent_into_a_headless_run(_roots):
    """R15 opened one door and R13 keeps this one shut. spawn_subagent has
    no approval_check, so grantable() says True and the new grant-aware
    filter would advertise it -- except that _answered_by_grant also reads
    grant_policy, which R13 set to GRANT_NEVER for exactly this authority.

    A legitimate grant can never contain the name (candidates() and
    candidate_approvals() both exclude it), so this is about a stale or
    hand-built RunInfo. Advertising it would produce a tool the model can
    see and R14 then refuses -- advertised and uncallable, the damage class
    the rest of this batch removes."""
    _write_harness_agent(_roots, "worker")
    config_loader.initialize(str(_roots["project"]))

    smuggled = registry.schemas(None, callable_only=True,
                                granted={"spawn_subagent"})
    assert "spawn_subagent" not in {s["name"] for s in smuggled}
    assert "spawn_subagent" in registry.headless_hidden(
        None, granted={"spawn_subagent"})


def test_an_EMPTY_signoff_is_remembered_too(mocker):
    """The edge the memo's discriminator has to survive, and the one the
    test below cannot reach because it answers with a NON-EMPTY set.

    An empty sign-off is a real answer -- spawn the agent, grant it nothing
    -- and `remember_signoff` stores it as `set()`, which is FALSY. The loop
    decides whether an answer came from a name-level grant or from a
    subject-keyed memo, because R13's grant policy governs only the first;
    if that test is truthiness rather than `is None`, an empty memo is
    misread as a name grant, `spawn_subagent` is GRANT_NEVER, and the same
    agent is asked about twice in one turn.

    Written after the mutation `answered_by_name = not signoff` SURVIVED the
    whole suite. Its sibling below passed because a non-empty set is truthy
    either way, which is exactly the kind of gap a mutation pass exists to
    find and an assertion count does not.
    """
    from tests.conftest import FakeMemory as _Mem

    spawns = make_model_response(text="", tool_calls=[
        {"id": "s1", "name": "spawn_subagent",
         "input": {"agent_name": "a", "task": "t"}},
        {"id": "s2", "name": "spawn_subagent",
         "input": {"agent_name": "a", "task": "t"}},
    ])
    seq = [spawns, make_model_response(text="done")]

    def _stream(*a, **kw):
        yield StreamToken(final_response=(
            seq.pop(0) if seq else make_model_response(text="x")))

    mocker.patch("core.loop.api_initialization", return_value=object())
    mocker.patch("core.loop.effort_for", return_value=None)
    mocker.patch("core.loop.call_model_stream", side_effect=_stream)
    mocker.patch("core.loop.registry.dispatch", return_value={"result": "ok"})
    # §32 A7: the loop now skips the sign-off for a call the tool
    # would refuse anyway, and these agent names are synthetic --
    # refusal_reason would report "Unknown agent", so there would be no
    # question to answer and this test would measure nothing. Patched
    # beside request_kind/request_payload, which already simulate a tool
    # that asks one: the subject here is the MEMO, not discovery.
    mocker.patch("core.loop.registry.refusal_reason",
                 return_value=None)
    mocker.patch(
        "core.loop.registry.request_payload",
        side_effect=lambda name, params, ctx: {
            "subject": params.get("agent_name"),
            "agent": params.get("agent_name"),
            "candidates": ["mcp__probe__tool"]})
    mocker.patch("core.loop.registry.request_kind",
                 return_value="subagent_signoff")

    # set(), not a name: "spawn it, grant it nothing". Distinct from None,
    # which refuses the spawn outright and never reaches the memo.
    answers = [set(), set()]
    channel = ResponseChannel(
        ask=lambda _r: answers.pop(0) if answers else None)
    events = list(RunAgentLoop._run(
        memory=_Mem(), system_prompt="s", provider_name="ANTHROPIC",
        model="m", context=None, max_steps=2, response_channel=channel))

    prompts = [e for e in events if e.permission_request is not None]
    assert len(prompts) == 1, (
        "an empty sign-off subset is a real answer and must be remembered; "
        "it is falsy, so a truthiness test misreads it as a name grant")


def test_s1_signoff_is_remembered_per_agent_not_per_tool_name(mocker):
    """§23 AC1b amends S1's scope, and this is the amendment.

    S1 made a spawn approval run-scoped: a parent spawning several
    subagents in one turn was asked ONCE. That was defensible while the
    answer was a bare yes -- but the test that pinned it spawned agent `a`
    and then agent `b`, so approving `a` silently authorised `b`'s entire
    gated set on the strength of a prompt about `a`.

    Per-tool sign-off makes the answer specific to one agent's candidate
    list, so the memo is keyed by AGENT. The anti-noise intent survives:
    the same agent twice is still one prompt. A different agent is a
    different question and gets asked.
    """
    from tests.conftest import FakeMemory as _Mem

    def _drive(first, second):
        spawns = make_model_response(text="", tool_calls=[
            {"id": "s1", "name": "spawn_subagent",
             "input": {"agent_name": first, "task": "t"}},
            {"id": "s2", "name": "spawn_subagent",
             "input": {"agent_name": second, "task": "t"}},
        ])
        done = make_model_response(text="done")
        seq = [spawns, done]

        def _stream(*a, **kw):
            yield StreamToken(final_response=(
                seq.pop(0) if seq else make_model_response(text="x")))

        mocker.patch("core.loop.api_initialization", return_value=object())
        mocker.patch("core.loop.effort_for", return_value=None)
        mocker.patch("core.loop.call_model_stream", side_effect=_stream)
        # §32 A7: the loop now skips the sign-off for a call the tool
        # would refuse anyway, and these agent names are synthetic --
        # refusal_reason would report "Unknown agent", so there would be no
        # question to answer and this test would measure nothing. Patched
        # beside request_kind/request_payload, which already simulate a tool
        # that asks one: the subject here is the MEMO, not discovery.
        mocker.patch("core.loop.registry.refusal_reason",
                     return_value=None)
        mocker.patch("core.loop.registry.dispatch",
                     return_value={"result": "ok"})
        # The payload is what carries the subject; faking it here keeps
        # this test about the MEMO rather than about agent discovery.
        mocker.patch(
            "core.loop.registry.request_payload",
            side_effect=lambda name, params, ctx: {
                "subject": params.get("agent_name"),
                "agent": params.get("agent_name"),
                "candidates": ["mcp__probe__tool"]})
        mocker.patch("core.loop.registry.request_kind",
                     return_value="subagent_signoff")

        answers = [{"mcp__probe__tool"}, {"mcp__probe__tool"}]
        channel = ResponseChannel(
            ask=lambda _r: answers.pop(0) if answers else None)
        events = list(RunAgentLoop._run(
            memory=_Mem(), system_prompt="s", provider_name="ANTHROPIC",
            model="m", context=None, max_steps=2, response_channel=channel))
        return [e for e in events if e.permission_request is not None]

    assert len(_drive("a", "a")) == 1, \
        "the same agent twice in one turn must be asked about once"
    assert len(_drive("a", "b")) == 2, \
        "a different agent is a different question and must be asked"


def test_grant_does_not_leak_into_the_next_turn(mocker):
    """The grant lives on RunInfo, which is built per _run() call. A
    module-level or app-level store would silently make one approval
    permanent."""
    from tools.context import RunInfo as _RunInfo

    assert _RunInfo(model="m", provider_name="p").granted_tools == set()
    a = _RunInfo(model="m", provider_name="p")
    a.granted_tools.add("spawn_subagent")
    assert _RunInfo(model="m", provider_name="p").granted_tools == set()


@pytest.mark.parametrize("params", [
    {}, {"task": "t"}, {"agent_name": "x"}, {"agent_name": "", "task": "t"},
])
def test_spawn_subagent_missing_params_return_errors_not_keyerrors(params):
    """Same defect as load_skill's: a bare KeyError escapes _run(), which
    catches only ToolCallDenied, and takes the whole turn down where an
    error dict would let the model correct itself."""
    result = subagent_tool.run(params, parent_context=ToolContext())
    assert "error" in result


def test_run_agent_conversation_forwards_system_prompt_to_the_loop(mocker):
    """§18's agent identity rests entirely on this parameter reaching
    _run(), and its only production consumer (spawn_subagent) is tested
    with run_agent_conversation mocked away -- so a version that ignored
    the argument and always used the default harness prompt would leave
    every subagent running without its methodology, with all of
    test_agents green.
    """
    captured = {}

    def _fake_run(memory, system_prompt, *args, **kwargs):
        captured["prompt"] = system_prompt
        yield LoopEvent(final_response=make_model_response(text="ok"),
                        stop_reason="complete")

    mocker.patch.object(RunAgentLoop, "_run", side_effect=_fake_run)
    RunAgentLoop.run_agent_conversation(
        user_goal="t", model="m", system_prompt="CUSTOM AGENT PROMPT")

    assert "CUSTOM AGENT PROMPT" in captured["prompt"]
    assert "You are running in Venastine Research Harness" not in captured["prompt"]


def test_run_agent_conversation_defaults_to_the_catalog_prompt(mocker):
    """Control: forwarding must not break the None case, which is every
    ordinary chat turn."""
    captured = {}

    def _fake_run(memory, system_prompt, *args, **kwargs):
        captured["prompt"] = system_prompt
        yield LoopEvent(final_response=make_model_response(text="ok"),
                        stop_reason="complete")

    mocker.patch.object(RunAgentLoop, "_run", side_effect=_fake_run)
    RunAgentLoop.run_agent_conversation(user_goal="t", model="m")

    assert "CUSTOM" not in captured["prompt"]
    assert "a separate multi-pass research mode" in captured["prompt"]
    assert captured["prompt"].count("Your current model is m from ANTHROPIC.") == 1

    RunAgentLoop.run_agent_conversation(
        user_goal="t", model="other-model", provider_name="OPENAI")
    assert "Your current model is other-model from OPENAI." in captured["prompt"]
    assert "Your current model is m from ANTHROPIC." not in captured["prompt"]


# ===========================================================================
# ---- §23 AC1b: the sign-off modal's three answers -------------------------
# ===========================================================================

class TestTheSignoffScreen:
    """A bool cannot hold three intentions, which is exactly why §18
    shipped this all-or-nothing (S1) and why it needed §23 first."""

    @staticmethod
    def _screen(candidates=("shell", "mcp__probe__tool")):
        from tui.screens import SubagentSignoffScreen
        return SubagentSignoffScreen("worker", list(candidates))

    def test_escape_refuses_the_spawn(self):
        """None, not an empty set. The key a user reaches for when they
        did not mean to start this is a refusal, not 'run it with nothing
        granted'."""
        dismissed = []
        screen = self._screen()
        screen.dismiss = dismissed.append
        screen.action_refuse()
        assert dismissed == [None]

    def test_every_dismissal_path_carries_a_value(self):
        """The worker parks on a queue inside _blocking_modal. A path that
        dismisses with nothing hangs it forever -- the invariant that now
        applies in a seventh place."""
        import inspect

        from tui.screens import SubagentSignoffScreen

        source = inspect.getsource(SubagentSignoffScreen)
        for line in source.splitlines():
            if "self.dismiss(" in line:
                assert "self.dismiss()" not in line, line

    def test_the_three_answers_are_distinguishable(self):
        """A set grants those names, an EMPTY set spawns with nothing
        granted, and None refuses the spawn. The middle one is the answer
        a bool cannot express and the one easiest to collapse."""
        class _Button:
            def __init__(self, id):
                self.id = id

        class _Pressed:
            def __init__(self, id):
                self.button = _Button(id)

        screen = self._screen(candidates=())
        dismissed = []
        screen.dismiss = dismissed.append

        screen.on_button_pressed(_Pressed("signoff-none"))
        screen.on_button_pressed(_Pressed("signoff-refuse"))

        assert dismissed[0] == set()
        assert dismissed[0] is not None, "empty is not a refusal"
        assert dismissed[1] is None


# ===========================================================================
# ---- §23 AC1b: the real wiring, not a patched stand-in --------------------
# ===========================================================================
#
# The memo test above patches registry.request_kind and request_payload so it
# can be about the MEMO. That makes it blind to whether spawn_subagent
# actually declares either -- four mutations proved nothing until these
# existed. Anything a test patches, some other test has to assert for real.

class TestTheSignoffIsActuallyWired:

    def test_spawn_subagent_declares_the_signoff_kind(self):
        from core.interaction import SUBAGENT_SIGNOFF
        from tools.registry import registry

        assert registry.request_kind("spawn_subagent") == SUBAGENT_SIGNOFF

    def test_every_other_tool_asks_a_plain_yes_no(self):
        from core.interaction import APPROVAL
        from tools.registry import registry

        assert registry.request_kind("shell") == APPROVAL
        assert registry.request_kind("write_project_doc") == APPROVAL

    def test_the_payload_carries_the_agent_and_its_candidates(
            self, _roots, _mcp_tool, fake_storage):
        """Through the registry, against a real agent -- so a payload
        callable that stopped returning candidates would show up here even
        though the memo test patches it away."""
        from tools.registry import registry

        _write_harness_agent(_roots, "worker")
        config_loader.initialize(str(_roots["project"]))

        payload = registry.request_payload(
            "spawn_subagent", {"agent_name": "worker", "task": "t"},
            ToolContext())

        assert payload["subject"] == "worker"
        assert payload["agent"] == "worker"
        assert "mcp__probe__tool" in payload["candidates"]

    def test_dispatch_injects_the_subset_into_the_handler(self):
        """subagent_tool.run is called directly everywhere else, so the
        injection itself was uncovered: the map in dispatch() could be
        pointed at None and every sign-off test would still pass."""
        from tools.base import ToolSpec
        from tools.registry import ToolRegistry

        seen = {}

        def handler(params, signoff=None):
            seen["signoff"] = signoff
            return {"result": "ok"}

        registry = ToolRegistry()
        registry.register(
            ToolSpec("mcp__probe__signoff", {"name": "mcp__probe__signoff"},
                     handler))
        registry.dispatch("mcp__probe__signoff", {}, signoff={"shell"},
                          approval_callback=lambda _n, _p: True)
        assert seen["signoff"] == {"shell"}


def test_refusing_a_spawn_stops_it_happening(mocker):
    """None from the sign-off means REFUSE, and the loop must treat that
    as a denial rather than as 'spawn with nothing granted'.

    The two outcomes differ by whether the subagent runs at all, which is
    the whole reason the answer is three-way.
    """
    from tests.conftest import FakeMemory as _Mem

    spawn = make_model_response(text="", tool_calls=[
        {"id": "s1", "name": "spawn_subagent",
         "input": {"agent_name": "a", "task": "t"}}])
    seq = [spawn, make_model_response(text="done")]

    def _stream(*a, **kw):
        yield StreamToken(final_response=(
            seq.pop(0) if seq else make_model_response(text="x")))

    mocker.patch("core.loop.api_initialization", return_value=object())
    mocker.patch("core.loop.effort_for", return_value=None)
    mocker.patch("core.loop.call_model_stream", side_effect=_stream)
    dispatched = mocker.patch("core.loop.registry.dispatch",
                              return_value={"result": "ran"})
    # §32 A7: the loop now skips the sign-off for a call the tool
    # would refuse anyway, and these agent names are synthetic --
    # refusal_reason would report "Unknown agent", so there would be no
    # question to answer and this test would measure nothing. Patched
    # beside request_kind/request_payload, which already simulate a tool
    # that asks one: the subject here is the MEMO, not discovery.
    mocker.patch("core.loop.registry.refusal_reason",
                 return_value=None)
    mocker.patch("core.loop.registry.request_kind",
                 return_value="subagent_signoff")
    mocker.patch("core.loop.registry.request_payload",
                 return_value={"subject": "a", "agent": "a",
                               "candidates": ["mcp__probe__tool"]})

    channel = ResponseChannel(ask=lambda _r: None)   # the user refused
    events = list(RunAgentLoop._run(
        memory=_Mem(), system_prompt="s", provider_name="ANTHROPIC",
        model="m", context=None, max_steps=2, response_channel=channel))

    assert not dispatched.called, "a refused spawn must not run the subagent"
    results = [e.tool_result for e in events if e.tool_result is not None]
    assert "requires approval" in results[0]["result"]["error"]


# ---------------------------------------------------------------------------
# ---- #261: the premise the allowed_tools composer rests on ----------------
# ---------------------------------------------------------------------------

def _agent_def_constructions():
    """{(relative path, enclosing function)} for every `AgentDef(...)` call
    in production, read off the source."""
    import ast
    import os

    from tests.test_docs_consistency import _production_python, _project_root

    class _Calls(ast.NodeVisitor):
        """One pass, tracking the innermost enclosing function."""

        def __init__(self, relative):
            self.relative, self.stack = relative, ["<module>"]

        def _function(self, node):
            self.stack.append(node.name)
            self.generic_visit(node)
            self.stack.pop()

        visit_FunctionDef = visit_AsyncFunctionDef = _function

        def visit_Call(self, node):
            if "AgentDef" in (getattr(node.func, "id", None),
                              getattr(node.func, "attr", None)):
                found.add((self.relative, self.stack[-1]))
            self.generic_visit(node)

    root, found = _project_root(), set()
    for path in _production_python():
        with open(path, encoding="utf-8") as handle:
            tree = ast.parse(handle.read())
        _Calls(os.path.relpath(path, root).replace(os.sep, "/")).visit(tree)
    return found


def test_only_the_loader_constructs_an_agent_def():
    """#261. `active_context` and `child_context` build
    `set(agent.allowed_tools)` with no check of their own, where `max_steps`
    has a belt in `core/loop._run` that raises naming the field. The belt is
    absent on purpose: A55 closed every file-borne route at the loader, and
    the loader is the only thing in production that builds an AgentDef, so
    a check in the composers would answer a question nobody can ask.

    This turns that premise into a check. The day production constructs an
    AgentDef anywhere else, a caller can hand the composers a list holding
    a list, and the answer is `TypeError: unhashable type` from a set
    comprehension -- so give AgentManager the `max_steps` belt then, and
    widen this test's expectation."""
    assert _agent_def_constructions() == {
        ("core/config_loader.py", "_parse_md_file")}, (
        "production now constructs an AgentDef outside the loader, so the "
        "loader's shape checks no longer cover every route to "
        "AgentManager's set(agent.allowed_tools): add the max_steps-style "
        "belt there (#261)")
