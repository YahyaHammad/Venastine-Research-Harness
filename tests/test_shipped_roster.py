"""
test_shipped_roster.py

ROADMAP_v2 §32 (A12-A15), batch 51. What the DEFAULT INSTALL ships, as a
set, driven against the real `agents/builtin/` and `skills/builtin/`
files rather than against fixtures.

`test_spawnable.py` owns the semantics of the `spawnable` field and the
roster that declares it. This file owns everything else about the shipped
definitions that only becomes checkable once there is more than one of
them:

  A12  the roster itself -- three agents added for a harness whose two
       modes are research and development, plus four more after: build,
       test and writer as spawnable C6 leaves, general as the only
       spawnable branch.
  A13  `plan`'s and `general`'s whitelists are strict SUPERSETS of every
       spawnable leaf's, because C6 intersects a child's tools with its
       parent's and a silently narrowed child is A4's failure arriving
       through the permission axis.
  A15  `explore` and `review` are read-only by OMISSION rather than by
       gating. Asserted through the real policy layer for the writing
       tools global config ALLOWS, and against the declaration for the
       two it already denies -- because `is_tool_allowed` answers False
       for those whatever the whitelist says, and a test that cannot
       come out the other way is not testing the whitelist.

And the typo class nothing caught before: `allowed_tools` is a WHITELIST,
so a misspelled entry does not warn, does not fail, and does not grant --
it silently subtracts the tool the author meant to include. Same for a
skill's `additional_tools`, one file over, where the consequence is an
activation note that misses exactly the tools that will fail mid-turn.
"""
import dataclasses

import pytest

import prompts.system_prompts as system_prompts
from agents.manager import manager
from core import config_loader
from security.permissions import is_tool_allowed
from tools.context import ToolContext
from tools.registry import registry

#: Writing tools that are ALLOWED by global config, so excluding them is
#: this roster's own decision and `is_tool_allowed` can see it.
#: `spawn_subagent` is here for R4's reason rather than for writing:
#: approving a spawn IS the sign-off, so a spawned agent that can spawn
#: again compounds one human yes into unbounded delegated authority.
GLOBALLY_ALLOWED_WRITERS = ("write_project_doc", "remember",
                            "spawn_subagent")

#: Writing tools `config.ToolPermissions` already denies to everything.
#: Asserting on the policy layer for these would be VACUOUS -- it answers
#: False whatever the whitelist says -- so they are asserted against the
#: declaration, which is the only thing about them that can be wrong.
GLOBALLY_DENIED_WRITERS = ("write", "edit")

#: What a STOCK install can actually call from these agents' sets. The
#: rest of what they declare (`read`, `write`, `edit`, `shell`) is globally
#: denied and reaches them only where the operator has turned it on in
#: config.py.
STOCK_TOOLS = {
    "explore": {"read_project_doc", "web_search", "fetch_url",
                "arxiv_search", "load_skill", "unfold"},
    "review": {"read_project_doc", "load_skill", "unfold"},
    "build": {"read_project_doc", "todo_write", "load_skill", "unfold"},
    "test": {"read_project_doc", "todo_write", "load_skill", "unfold"},
    "writer": {"read_project_doc", "web_search", "fetch_url",
               "arxiv_search", "todo_write", "load_skill", "unfold"},
    "general": {"read_project_doc", "web_search", "fetch_url",
                "arxiv_search", "load_skill", "todo_write", "ask_user",
                "spawn_subagent", "unfold"},
}

#: ROADMAP_v4 §172 (FD4). `unfold` is permitted everywhere and declared by
#: every agent that reads, so it counts above; it is still not OFFERED on a
#: stock install, because its availability follows
#: `compaction_fold_digests`, which ships off. Permission and availability
#: are separate filters, and this table is the first.

READ_ONLY_AGENTS = ("explore", "review")

#: Spawnable leaves: task string in, answer out, no spawn_subagent of
#: their own. `general` is the only spawnable branch and is covered
#: separately — it declares `spawn_subagent` by design, so the read-only
#: assertions below do not apply to it.
SPAWNABLE_LEAVES = ("build", "test", "writer", "explore", "review")


@pytest.fixture
def signoff_candidate_tool():
    """A tool the spawn sign-off COULD offer, registered the way an MCP
    server's tools are: `mcp__*` so D28 allows it and gates it, and no
    `approval_check` so R2 does not filter it out of the grant paths.

    Without this the roster sweeps below assert an empty set against an
    empty pool, which is the vacuity `tests/test_agents.py` records hitting
    in the same place (`_mcp_tool` "is load-bearing: ... the exclusion below
    was true of every string ever written").
    """
    from tools.base import GRANT_ANYWHERE, ToolSpec

    name = "mcp__probe__signoff"
    registry.register(ToolSpec(name, {"name": name},
                               lambda params: {"result": "ok"},
                               grant_policy=GRANT_ANYWHERE))
    try:
        yield name
    finally:
        registry.unregister(name)

@pytest.fixture
def roster(real_harness_tier):
    """The real shipped definitions, with the user tier and the trust
    store redirected into tmp so no developer's own files leak in."""
    config_loader.initialize(str(real_harness_tier))
    return config_loader.get_agents()


# ===========================================================================
# ---- the typo that subtracts a tool ---------------------------------------
# ===========================================================================

class TestEveryDeclaredToolExists:

    def test_every_tool_a_shipped_agent_names_is_registered(self, roster):
        """`allowed_tools` is a whitelist that NARROWS, so a misspelled
        entry is not an error anywhere -- it is silently one fewer tool
        than the author wrote down, and the agent goes on working with a
        capability missing.

        The failure is the shape §32 A4 is about, one axis over: nothing
        breaks, the agent underperforms, and the person who wrote the
        file has no way to tell.
        """
        assert roster, "no agents discovered, so this cannot discriminate"

        unknown = {
            name: [t for t in (agent.allowed_tools or ())
                   if not registry.is_registered(t)]
            for name, agent in roster.items()
        }
        offenders = {n: t for n, t in unknown.items() if t}

        assert not offenders, (
            f"shipped agents name tools that are not registered, which "
            f"silently removes them from the agent's set: {offenders}")

    def test_every_tool_a_shipped_skill_names_is_registered(
            self, real_harness_tier):
        """K2's `additional_tools` grants nothing, so a typo here costs
        the activation NOTE rather than the capability -- `missing_tools`
        reports an unregistered name as missing, which is true and
        useless, while the tool the author meant goes unchecked.
        """
        config_loader.initialize(str(real_harness_tier))
        skills = config_loader.get_skills()
        assert skills, "no skills discovered, so this cannot discriminate"

        offenders = {
            name: [t for t in (skill.additional_tools or ())
                   if not registry.is_registered(t)]
            for name, skill in skills.items()
        }
        offenders = {n: t for n, t in offenders.items() if t}

        assert not offenders, (
            f"shipped skills declare tools that do not exist: {offenders}")


# ===========================================================================
# ---- A15: read-only by omission, through the real policy layer ------------
# ===========================================================================

class TestTheReadOnlyAgentsAreReadOnly:

    def test_neither_can_reach_a_writing_tool_global_config_allows(
            self, roster):
        """Asserted through `is_tool_allowed` under the context a spawn
        actually builds, not by reading the frontmatter. A whitelist is a
        claim; the policy function is the answer, and §18 AC1 established
        that this is the layer to ask.

        Only the tools global config ALLOWS are asserted here. For
        `write` and `edit` this function returns False whatever the
        whitelist says, so including them would make the test pass for a
        roster that declared them -- the vacuity trap, in the file whose
        subject is permissions.
        """
        for name in READ_ONLY_AGENTS:
            child = manager.child_context(roster[name], ToolContext())
            reachable = [t for t in GLOBALLY_ALLOWED_WRITERS
                         if is_tool_allowed(t, child)]

            assert not reachable, (
                f"{name} is advertised as read-only and can reach "
                f"{reachable}. These are absent from its whitelist by "
                f"decision (A15), not merely gated")

    def test_neither_even_declares_the_two_global_config_denies(
            self, roster):
        """The other half, asserted where it can be wrong. `write` and
        `edit` are denied to everything by `config.ToolPermissions`, so
        a roster that listed them would be harmless TODAY and would
        become a defect the moment an operator enabled them for a
        different tool's sake.
        """
        for name in READ_ONLY_AGENTS:
            declared = set(roster[name].allowed_tools)

            assert not declared & set(GLOBALLY_DENIED_WRITERS), (
                f"{name} declares {sorted(declared & set(GLOBALLY_DENIED_WRITERS))}, "
                f"which is inert only while global config keeps denying it")

    @pytest.mark.parametrize("name", READ_ONLY_AGENTS)
    def test_what_a_stock_install_can_actually_call(self, roster, name):
        """The control, and the fact the plan for this batch got wrong.

        `config.ToolPermissions` ships `read`, `write`, `edit` and
        `shell` as False, and D14's global check is unconditional -- so
        on a default install these agents cannot read a file or run a
        command, whatever their whitelist says. README states this twice
        ("denied by default and cannot be enabled at runtime").

        They still DECLARE `read` and `shell`, deliberately. Nothing
        uncallable is advertised, because `registry.schemas(context)`
        filters by this same function; whereas an agent that omitted
        them would stay crippled on an install where the operator had
        turned them on. The whitelist is the agent's intent, the global
        switch is the operator's, and this test pins where the line
        between the two currently falls.
        """
        child = manager.child_context(roster[name], ToolContext())
        callable_now = {t for t in roster[name].allowed_tools
                        if is_tool_allowed(t, child)}

        assert callable_now == STOCK_TOOLS[name]
        assert not is_tool_allowed("read", child)
        assert not is_tool_allowed("shell", child)

    def test_the_schema_list_never_offers_what_it_cannot_call(self, roster):
        """D24 stated where it lands for this roster: the model is told
        about the five it can use, not the seven the file names. This is
        why declaring a globally-denied tool costs nothing."""
        child = manager.child_context(roster["explore"], ToolContext())

        advertised = {s["name"] for s in registry.schemas(child)}

        assert "read" not in advertised and "shell" not in advertised
        assert "web_search" in advertised

    def test_signing_off_a_spawn_grants_neither_of_them_anything(
            self, roster):
        """What the human is actually agreeing to, measured.

        §18's sign-off hands the child every tool `candidate_approvals`
        names, for the rest of the turn. For these two that list is
        EMPTY: `shell` carries an `approval_check`, so R2 excludes it
        from every grant path by name, and everything else in their sets
        is ungated already. So the one yes that starts the spawn creates
        no standing authority, and each non-inert command still reaches
        the person who gave it.

        That is the substance of "the permissions make sense" for a
        spawnable agent holding `shell`, and it is a property of the
        tool sets rather than of the prose, so it is pinned here.
        """
        from agents import subagent_tool

        for name in READ_ONLY_AGENTS:
            child = manager.child_context(roster[name], ToolContext())

            assert manager.candidate_approvals(child) == []
            assert subagent_tool.approval_notice({"agent_name": name}) == (
                f"{name} needs no approval-gated tools.")


# ===========================================================================
# ---- the four new agents: stock sets + deliberate declarations ------------
# ===========================================================================

class TestNewAgentsStockBehavior:

    @pytest.mark.parametrize("name", ("build", "test", "writer", "general"))
    def test_what_a_stock_install_can_actually_call(self, roster, name):
        """Same line as the read-only control one class up: the whitelist
        is the agent's intent, the global switch is the operator's.
        `read`/`write`/`edit`/`shell` ship denied, so a stock install
        sees these agents without them."""
        child = manager.child_context(roster[name], ToolContext())
        callable_now = {t for t in roster[name].allowed_tools
                        if is_tool_allowed(t, child)}

        assert callable_now == STOCK_TOOLS[name]

    def test_build_declares_write_and_edit_deliberately(self, roster):
        """The A15 shape, one tool over: `write`/`edit` are denied by
        global config, so declaring them costs nothing on a stock
        install and keeps `build` whole where the operator enabled
        them. Asserted against the DECLARATION, since the policy layer
        answers False either way -- the vacuity trap the class above
        documents."""
        declared = set(roster["build"].allowed_tools)

        assert {"write", "edit"} <= declared

    def test_only_general_reaches_spawn_subagent(self, roster):
        """The branch/leaf split: `general` declares `spawn_subagent`
        by design, and no spawnable leaf does. A leaf that could spawn
        would compound one sign-off into unbounded delegated authority
        (R4), and would need the spawning discipline `general` exists
        to teach exactly once."""
        assert "spawn_subagent" in (roster["general"].allowed_tools or ())

        for name in SPAWNABLE_LEAVES:
            assert "spawn_subagent" not in (
                roster[name].allowed_tools or ()), (
                f"{name} is a C6 leaf and must not declare spawn_subagent")

    def test_signing_off_a_leaf_spawn_grants_it_nothing(self, roster):
        """Like the read-only control: every leaf's gated surface is
        per-call (`shell` carries an `approval_check`), so the sign-off
        list is empty and one yes creates no standing authority."""
        for name in ("build", "test"):
            child = manager.child_context(roster[name], ToolContext())

            assert manager.candidate_approvals(child) == []


# ===========================================================================
# ---- A13: delegation must not narrow the child ----------------------------
# ===========================================================================

def _can_spawn(agent) -> bool:
    """Whether this definition can reach `spawn_subagent` at all.

    `allowed_tools` unset counts. None means the layer expresses NO
    opinion, not "no tools", so an agent that declares nothing runs under
    global policy and `spawn_subagent` is in it -- `grill-me` is the
    shipped case. A predicate that only looked for the name in a list
    would call that agent a non-spawner and skip every check below for
    the one definition whose spawning nothing else constrains either.
    """
    return (agent.allowed_tools is None
            or "spawn_subagent" in agent.allowed_tools)


def _may_spawn(agent, roster) -> set:
    """The agents this one may actually spawn: `spawn_targets` where it
    declares them, every spawnable agent where it does not."""
    spawnable = {name for name, a in roster.items() if a.spawnable}
    if agent.spawn_targets is None:
        return spawnable
    return spawnable & set(agent.spawn_targets)


class TestDelegationDoesNotNarrowTheChild:
    """A13, swept rather than named.

    This class used to hardcode `plan` and `general` in four tests, and
    that is exactly how batch 51's expansion broke it: `build` arrived
    declaring `write`/`edit`, `plan` did not hold them, and the invariant
    was restated in a comment above `plan`'s frontmatter while the
    whitelist under it stayed as it was. The comment was the only thing
    that changed, so the file CLAIMED the superset it did not have.

    The sweep below asks the roster instead of the author. A twelfth
    agent that can spawn is covered the day it lands, which is the
    property the named version did not have.
    """

    def test_every_spawner_holds_a_superset_of_what_it_may_spawn(
            self, roster):
        """C6 intersects a child's `allowed_tools` with its parent's, so
        a parent missing a tool the child declares REMOVES it from the
        child. Every agent that can spawn therefore has to cover every
        agent it may spawn, or delegation silently degrades them.

        Scoped by `spawn_targets` since this batch, and that is the half
        worth reading twice: `plan` satisfies this by NOT being able to
        reach `build` rather than by holding `write`/`edit`. Widening it
        would have satisfied the assertion and reversed the decision the
        agent exists for -- the plan is the deliverable, and a person
        reads it before anything is built.
        """
        assert roster, "no agents discovered, so this cannot discriminate"

        offenders = []
        for name, agent in sorted(roster.items()):
            if not _can_spawn(agent) or agent.allowed_tools is None:
                continue
            held = set(agent.allowed_tools)
            for child_name in sorted(_may_spawn(agent, roster)):
                lost = set(roster[child_name].allowed_tools or ()) - held
                if lost:
                    offenders.append((name, child_name, sorted(lost)))

        assert not offenders, (
            "an agent cannot delegate without narrowing its child:\n"
            + "".join(f"  {parent} -> {child}: {lost} would be removed\n"
                      for parent, child, lost in offenders)
            + "Either widen the parent's whitelist or take the child out "
              "of its spawn_targets. Widening is not automatically the "
              "right answer -- see plan.md, where the narrowing was the "
              "symptom of a delegation that should not happen at all.")

    def test_a_spawn_loses_nothing_through_the_composition(self, roster):
        """The invariant above, driven through `child_context()` rather
        than through the declaration -- so it fails on what a spawn
        actually receives, which is the thing that matters.

        The declaration version above cannot see a composition bug, and
        this one cannot see a whitelist that is wrong in a way the
        composition happens to mask. Both, for that reason.
        """
        offenders = []
        for name, agent in sorted(roster.items()):
            if not _can_spawn(agent):
                continue
            parent = manager.active_context(agent)
            for child_name in sorted(_may_spawn(agent, roster)):
                child = manager.child_context(roster[child_name], parent)
                declared = set(roster[child_name].allowed_tools or ())
                lost = declared - (child.allowed_tools or set())
                if lost:
                    offenders.append((name, child_name, sorted(lost)))

        assert not offenders, (
            "".join(f"spawning {child} from {parent} removes {lost}\n"
                    for parent, child, lost in offenders))

    def test_every_declared_spawn_target_is_a_spawnable_agent(self, roster):
        """The whitelist-typo class, one field over.

        `spawn_targets` narrows by NAME, so a misspelled entry does not
        warn and does not grant -- it silently removes an agent the
        author meant to allow, and the parent discovers it as a refusal
        mid-run. A name that exists but is not spawnable is the same
        defect with an extra step: `spawn_subagent` could not have fed it
        anyway, so listing it reads as permission and grants nothing.
        """
        spawnable = {name for name, a in roster.items() if a.spawnable}

        offenders = {}
        for name, agent in sorted(roster.items()):
            if agent.spawn_targets is None:
                continue
            bad = [t for t in agent.spawn_targets if t not in spawnable]
            if bad:
                offenders[name] = bad

        assert not offenders, (
            f"shipped agents name spawn_targets that are not spawnable "
            f"agents, which silently removes them from what the agent may "
            f"delegate to: {offenders}")

    def test_plan_cannot_reach_either_agent_that_writes(self, roster):
        """The decision itself, pinned where reversing it fails.

        Both halves matter and only together. `build` is the agent that
        writes; `general` is the one that can spawn `build`, so leaving it
        in would have made the restriction one hop deep and no more. The
        superset sweep above passes for a `plan` that holds `write`/`edit`
        and may spawn anything, which is the other way to make it green
        and the one this forbids.
        """
        targets = _may_spawn(roster["plan"], roster)

        assert "build" not in targets and "general" not in targets, (
            f"plan may spawn {sorted(targets)}. The plan is the "
            f"deliverable and a person reads it before anything is built; "
            f"an agent that can hand the work to build has skipped the "
            f"step it exists to create")
        assert targets, (
            "plan may spawn nothing at all, which is a different decision "
            "from this one -- it still fans out investigation")

    def test_a_restricted_parent_still_narrows_it(self, roster):
        """The control, and C6 itself. The superset above is a property
        of one shipped pairing, never a hole in the intersection rule --
        a parent restricted to `read` must still hand its child `read`
        alone, however much the child declares.
        """
        parent = ToolContext(allowed_tools={"read"})
        child = manager.child_context(roster["explore"], parent)

        assert child.allowed_tools == {"read"}
        assert not is_tool_allowed("shell", child)


# ===========================================================================
# ---- A14: the three that read the project they are working in -------------
# ===========================================================================

class TestTheProjectContextTheyOptedInTo:
    """A14. Found by a mutation, not by review: flipping
    `use_project_context` to false on `plan` left the whole suite green.

    Every agent §32 shipped with sets it false and each has a reason --
    the compactor summarises a transcript it is handed, the initializer
    is WRITING the file, the pipeline-reviewer reviews a research run.
    These three read a codebase in order to answer a question about it,
    which is the case the file was made for, so the flag is a decision
    here rather than an inherited default, and a decision nothing checks
    is one that reverts by tidying.
    """

    CANARY = "CANARY b51 -- this project pins its own conventions here."

    @pytest.fixture(autouse=True)
    def _no_memory_tier(self, monkeypatch):
        """§21b's fragment is assembled by the same function and needs a
        database. This class is about the PROJECT-CONTEXT tier, so the
        memory tier is silenced rather than stubbed into the assertion --
        `context_for_agent` does not consult it either way, and
        test_memory_injection.py owns that half.
        """
        import agents.manager as agents_manager

        monkeypatch.setattr(agents_manager.memory_manager, "prompt_fragment",
                            lambda agent: "")

    def _project(self, root):
        from core import workspace_trust

        (root / "AGENTS.md").write_text(self.CANARY, encoding="utf-8")
        workspace_trust.grant_trust(str(root))
        config_loader.initialize(str(root))

    @pytest.mark.parametrize("name", ("plan", "explore", "review", "build",
                                       "test", "writer", "general"))
    def test_each_one_receives_the_projects_own_agents_md(
            self, real_harness_tier, name):
        """Through the assembled prompt, because that is what the run
        gets -- the frontmatter is a claim and `context_for_agent` is
        the function that would stop honouring it."""
        self._project(real_harness_tier)

        prompt = manager.system_prompt_for(
            config_loader.get_agent(name), "BASE")

        assert self.CANARY in prompt, (
            f"{name} is not reading the project's AGENTS.md. A14 opts all "
            f"three in deliberately; without it the agent still answers, "
            f"and answers without the project's own conventions")

    def test_an_agent_that_did_not_opt_in_still_does_not(
            self, real_harness_tier):
        """The control. `context_for_agent` returning the context
        unconditionally would satisfy every assertion above, and would
        put this file into every compactor run at its own token cost."""
        self._project(real_harness_tier)

        prompt = manager.system_prompt_for(
            config_loader.get_agent("compactor"), "BASE")

        assert self.CANARY not in prompt


# ===========================================================================
# ---- A12: what the model is now told exists -------------------------------
# ===========================================================================

class TestTheCatalogTheDefaultInstallNowCarries:

    def test_the_agent_catalog_reaches_an_attended_prompt(self, roster):
        """Until batch 51 `agent_catalog_text()` was `""` for the default
        install, so `with_catalogs` appended nothing and the string
        "## Available agents" had never appeared in a prompt this harness
        produced -- while `spawn_subagent` was advertised in every
        attended run, telling the model to name an agent "exactly as
        listed in the Available agents catalog".

        The default here is the ATTENDED answer, matching
        `registry.schemas()`, which is the case that changed.
        """
        prompt = system_prompts.with_catalogs("BASE")

        assert "## Available agents" in prompt
        for name in ("build", "explore", "general", "review", "test",
                     "writer"):
            assert f"- {name}:" in prompt

    def test_a_headless_run_is_still_told_about_no_agents(self, roster):
        """#68/A1: `spawn_subagent` is gated with no `approval_check`, so
        a headless run cannot call it (R16) and `is_advertised` returns
        False -- which means the ten research passes gain NOTHING from
        this roster and their prompts are unchanged in this respect.

        The skills half is the opposite and deliberately so: `load_skill`
        is callable headless, so the enlarged skill catalog does reach
        every pass.
        """
        prompt = system_prompts.with_catalogs("BASE", callable_only=True)

        assert "## Available agents" not in prompt
        assert "## Available skills" in prompt

    def test_every_skill_is_reachable_by_its_own_name(self, real_harness_tier):
        """K4: the category folder groups the catalog and never becomes
        part of the name. `software/` is the first category folder added
        since §19 shipped, so this is the assertion that it changed
        nothing about identity."""
        config_loader.initialize(str(real_harness_tier))
        skills = config_loader.get_skills()

        for name, skill in skills.items():
            assert "/" not in name
            assert config_loader.get_skill(name) is skills[name]

        assert config_loader.get_skill("software/code-review") is None
        assert config_loader.get_skill("code-review") is not None


# ===========================================================================
# ---- TECHNICAL_DEBT 83: the sign-off nothing on the roster can reach ------
# ===========================================================================

class TestTheSpawnSignoffIsUnreachableOnTheShippedRoster:
    """`docs/TECHNICAL_DEBT.md` 83, found in batch 137 and filed in 138.

    The two classes above already assert `candidate_approvals(child) == []`
    for `explore`, `review`, `build` and `test`, and argue it as a design
    property per agent: "the one yes that starts the spawn creates no
    standing authority." That argument is sound and is not what this class
    is about.

    What nothing pinned is the GLOBAL claim. It holds for all SIX spawnable
    agents, which means §18's spawn sign-off has no reachable configuration
    on a stock install -- a consent mechanism the shipped roster cannot
    reach. `writer` and `general` were the two nobody had measured, and
    `writer` is the striking one: the agent whose name most suggests it
    would hold `write_project_doc` declares no writing tool at all.

    Before A16 (batch 137) the shipped sign-off fired only when a
    NON-SPAWNABLE agent was spawned -- `grill-me`, which declares
    `allowed_tools: None` and so inherited `write_project_doc` from global
    policy. A16 closed that route, which is how the gap was noticed.

    This class does not change behaviour. It pins the claim so that the day
    a whitelist widens, the sweep goes red and item 83 is what the reader
    comes back to -- it offers three answers and they are not equivalent.
    """

    def test_no_spawnable_shipped_agent_offers_a_signoff(self, roster):
        """The sweep, over the roster rather than over a typed list.

        A hand-written list of agent names is how this check would stop
        covering the seventh agent, which is the shape item 79 files
        against a doc gate.
        """
        spawnable = sorted(name for name, agent in roster.items()
                           if agent.spawnable is True)

        assert len(spawnable) >= 5, (
            f"only {len(spawnable)} spawnable agents discovered, so this "
            f"sweep cannot discriminate -- did the roster or the fixture "
            f"move?")

        offered = {name: manager.candidate_approvals(
            manager.child_context(roster[name], ToolContext()))
            for name in spawnable}
        reachable = {name: tools for name, tools in offered.items() if tools}

        assert not reachable, (
            f"{reachable} -- a spawnable agent now offers a spawn sign-off. "
            f"That is not a regression: it makes §18's sign-off reachable on "
            f"a stock install for the first time. Read TECHNICAL_DEBT 83, "
            f"which records why it was not and names the three ways to "
            f"resolve it, then update or close the entry.")

    def test_the_signoff_vocabulary_on_a_stock_install_is_one_tool(self):
        """WHY the sweep above comes out empty, which the sweep alone does
        not say.

        `write_project_doc` is the only gated-and-grantable tool a stock
        install has, and global policy ALLOWS it -- so the reason no agent
        offers it is that no agent declares it, not that it is denied.
        (The triage note for item 83 got this backwards, which is why the
        mechanism is pinned here rather than described in prose.) The other
        candidates never reach the list: `write`/`edit` are globally denied,
        and `shell` plus the file tools carry a per-call `approval_check`,
        which §25 R2 filters out of every grant path by name.
        """
        assert sorted(manager.candidate_approvals(ToolContext())) == [
            "write_project_doc"]
        assert is_tool_allowed("write_project_doc", ToolContext())

    def test_a_spawnable_agent_declaring_it_would_offer_one(self, roster):
        """The control that keeps the sweep from being vacuous.

        If `candidate_approvals` ever answered `[]` unconditionally -- a
        broken filter, a renamed declaration -- the sweep above would stay
        green while measuring nothing. This drives the same helper through
        a synthetic spawnable definition that declares the one grantable
        tool, so the helper is shown able to come out the other way.
        """
        probe = dataclasses.replace(
            roster["review"], name="signoff-probe",
            allowed_tools=["read_project_doc", "write_project_doc"])

        child = manager.child_context(probe, ToolContext())

        assert manager.candidate_approvals(child) == ["write_project_doc"], (
            "a spawnable agent declaring write_project_doc must offer it; "
            "otherwise the sweep above is asserting about a helper that "
            "cannot answer non-empty, and proves nothing")

    def test_request_payload_offers_nothing_for_every_shipped_agent(
            self, roster):
        """The same claim at the PRODUCTION entry point.

        `core/loop.py` does not call `candidate_approvals`; it asks the
        registry for `request_payload`, which builds the sign-off question.
        Everything above drives the helper, and a helper is not where this
        defect could hide -- it hid because nothing drove the payload from
        the real roster, so the picker branch was only ever tested with
        arguments hand-written by its own tests.
        """
        from agents import subagent_tool

        spawnable = sorted(name for name, agent in roster.items()
                           if agent.spawnable is True)
        assert len(spawnable) >= 5, "the sweep cannot discriminate"

        payloads = {name: subagent_tool.request_payload(
            {"agent_name": name}) for name in spawnable}

        for name, payload in payloads.items():
            assert payload["agent"] == name, (
                f"the payload for {name} is about {payload.get('agent')!r}")
            assert payload["candidates"] == [], (
                f"{name} now carries candidates {payload['candidates']} into "
                f"the sign-off, so SubagentSignoffScreen takes its PICKER "
                f"branch for a shipped agent for the first time. Read "
                f"TECHNICAL_DEBT 83.")

    def test_the_picker_is_reachable_only_for_an_agent_that_declines_to_narrow(
            self, roster, signoff_candidate_tool):
        """The ruling, as a measurement (TECHNICAL_DEBT 83).

        `AGENTS.md` records for the PIPELINE path that "`candidates()` is
        empty on a default install, by design ... the population both grant
        paths serve is MCP tools, which are allowed-but-gated by default and
        carry no `approval_check`." For the SIGN-OFF path the property is
        stronger, and this is what makes it so: the candidate set is
        intersected with the CHILD's reachable tools, and every spawnable
        shipped agent narrows `allowed_tools` to built-ins. An agent file
        cannot name `mcp__server__tool` for a server that did not exist when
        it was written.

        So configuring an MCP server -- the one thing that populates the
        candidate pool -- does not make the picker reachable for anything
        this project ships. What does is an agent that declines to narrow,
        or one that names a gated tool outright, and both are user- or
        project-tier files. That is the operator-configured scope the
        sign-off is for, measured here rather than asserted in prose.
        """
        import dataclasses

        from agents.manager import manager

        # The pool is populated: a wide-open context can see it.
        assert signoff_candidate_tool in manager.candidate_approvals(
            ToolContext()), (
            "the fixture tool is not a candidate even globally, so nothing "
            "below is a subtraction")

        for name, agent in roster.items():
            if agent.spawnable is not True:
                continue
            child = manager.child_context(agent, ToolContext())
            assert manager.candidate_approvals(child) == [], (
                f"{name} reaches {signoff_candidate_tool} despite narrowing")

        # Declines to narrow at all -- which is the shape `grill-me` had, and
        # the reason the sign-off ever fired before A16 refused it.
        unnarrowed = dataclasses.replace(
            roster["review"], name="unnarrowed", allowed_tools=None)
        offered = manager.candidate_approvals(
            manager.child_context(unnarrowed, ToolContext()))
        assert signoff_candidate_tool in offered, (
            f"an agent declaring no allowed_tools must inherit global policy; "
            f"got {offered}")

        # Or names the gated tool outright.
        named = dataclasses.replace(
            roster["review"], name="named",
            allowed_tools=["read_project_doc", signoff_candidate_tool])
        assert manager.candidate_approvals(
            manager.child_context(named, ToolContext())) == [
                signoff_candidate_tool]
