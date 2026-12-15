"""
agents/manager.py

ROADMAP_v2 §18. AgentManager discovers agent `.md` files across the three
tiers and exposes lookup by name plus the §18 scope-composition rules.

Thin by design: discovery, frontmatter parsing, and tier precedence
(D29: harness > user > project) all live in core/config_loader.py, which
runs at initialize() time. This file adds only the agent-specific policy
composition that §18 owns and that §20 (subagent review) will call:

  * active_context()  -- the ToolContext for a session-scoped active
    agent (/agent switch): the agent's own restrictions at depth 0.
  * child_context()   -- the ToolContext for a spawned subagent: C6's
    intersection-with-parent (never union) plus a depth increment (C3).
  * system_prompt_for() -- base + catalogs + the agent's body + opt-in
    project context, assembled in one place so the TUI worker and
    spawn_subagent cannot drift apart.
"""

import logging
import os
from typing import Optional

import config
from core import config_loader
from core.config_loader import AgentDef
from json_store import read_regular_text
from memories.manager import manager as memory_manager
from tools.context import ToolContext

#: What /grill-me asks, in either shell (§18; shared since ROADMAP_v3 §89).
GRILL_ME_TASK = "Grill this thread: surface what still needs a decision."

logger = logging.getLogger(__name__)

#: ROADMAP_v4 §162 (GG1-GG3). The second set of instructions for the shipped
#: `general` agent, picked by `general_agent_instructions: goals`. It lives
#: outside agents/builtin/ because that folder is discovered: a file there
#: would load as an agent of its own. It is a body with no frontmatter, so
#: the tools, the step limit and every other field still come from
#: general.md, and a comparison of the two measures the wording alone.
GENERAL_GOALS_PATH = os.path.join(
    os.path.dirname(os.path.abspath(__file__)), "variants", "general-goals.md")


def instructions_for(agent: AgentDef) -> str:
    """The body this agent runs with: its own, except the harness `general`
    agent under `general_agent_instructions: goals` (GG1).

    Harness tier only (GG2): a user or project agent that names itself
    `general` cannot be one, since a harness builtin wins every name
    collision (D18), but the check costs nothing and keeps the setting from
    ever reaching a file the harness did not ship.

    An unreadable variant file falls back to the shipped body with a
    warning (GG3), the posture this module's loader takes with a broken
    definition: a missing file costs the run its setting, not its turn."""
    if (agent.name != "general" or agent.tier != "harness"
            or getattr(config, "GENERAL_AGENT_INSTRUCTIONS",
                       "process") != "goals"):
        return agent.body
    try:
        return read_regular_text(GENERAL_GOALS_PATH).strip()
    except OSError as e:
        logger.warning(
            "general_agent_instructions is goals, but %s could not be read "
            "(%s); the general agent runs with general.md's instructions.",
            GENERAL_GOALS_PATH, e)
        return agent.body


class AgentManager:
    """Lookup + scope composition over the loader's discovered agents."""

    def get(self, name: str) -> Optional[AgentDef]:
        return config_loader.get_agent(name)

    def names(self) -> list:
        return sorted(config_loader.get_agents())

    def all(self) -> dict:
        return config_loader.get_agents()

    @staticmethod
    def active_context(agent: AgentDef) -> ToolContext:
        """ToolContext for running AS this agent (session-scoped /agent
        switch). The agent's own restrictions at depth 0 -- no parent to
        intersect with, no nesting."""
        allowed = (
            set(agent.allowed_tools)
            if agent.allowed_tools is not None else None
        )
        targets = (
            set(agent.spawn_targets)
            if agent.spawn_targets is not None else None
        )
        return ToolContext(
            allowed_tools=allowed,
            approval_overrides=dict(agent.approval_overrides),
            subagent_depth=0,
            spawn_targets=targets,
        )

    @staticmethod
    def child_context(
        agent: AgentDef, parent_context: Optional[ToolContext],
    ) -> ToolContext:
        """ToolContext for a subagent spawned WHILE running under
        parent_context. C6: intersection, never union -- a restricted
        parent must not escape its restriction by spawning a permissive
        child. C3: depth increments so the nesting limit is enforceable.

        An agent that declares no allowed_tools inherits the parent's
        restriction unchanged (it may not widen it either).

        APPROVAL COMPOSES THE SAME WAY (§14-§18 review f12, decision S2).
        §18's spec sketch built the child's overrides from the agent
        definition alone, which drops the parent's. C6 reasoned about
        allowed_tools and never considered the approval axis, so the same
        escalation it exists to prevent was open one field over: a parent
        declaring `approval_overrides: {web_search: true}` prompts on
        every search, then spawns a child that computes
        approval_needed(web_search) == False and runs it ungated.

        Union rather than replace. Only True entries carry -- a False is
        indistinguishable from absent under D14's OR, so unioning can
        only ever tighten, which is what makes it safe to do silently.

        BOTH SIDES ARE FILTERED, and batch 150 is why. The parent's dict
        was filtered and the agent's was merged over it raw, so a `False`
        in the child's frontmatter OVERWROTE the parent's `True` and the
        sentence above was false of the line below it: a parent that
        prompts on every search spawned a child that did not, which is
        the exact escalation the paragraph before this one describes.
        It did not heal one hop further out either -- the next `if v`
        dropped the False rather than restoring the True, so the
        tightening was gone permanently rather than suspended for one
        run. Three of the four quadrants had tests; the one the code got
        wrong was the one with none.

        The cost is not only the gate. `candidate_approvals` reads this
        same dict, and it is BOTH the sign-off notice and the grant the
        child receives -- measured, the loosened tool left the candidate
        list entirely, so the user was neither asked at call time nor
        told at sign-off time.

        `active_context` needs no filter and deliberately has none: at
        depth 0 there is no parent to overwrite, a False is inert under
        D14's OR, and the next hop's filter drops it. Measured both
        ways rather than reasoned about, because "the other composer
        looks similar" is how a fix grows past its finding."""
        parent = parent_context or ToolContext()
        if agent.allowed_tools is not None:
            own = set(agent.allowed_tools)
            child_allowed = own & (
                parent.allowed_tools if parent.allowed_tools is not None
                else own
            )
        else:
            child_allowed = (
                set(parent.allowed_tools)
                if parent.allowed_tools is not None else None
            )
        overrides = {k: v for k, v in parent.approval_overrides.items() if v}
        overrides.update(
            {k: v for k, v in agent.approval_overrides.items() if v})
        # SPAWN TARGETS COMPOSE THE SAME WAY, for C6's own reason one
        # field further out. The refusal that reads this field is checked
        # against the context a run holds, so a field that applied only at
        # depth 0 would be escapable by nesting: an agent forbidden to
        # reach `build` could spawn something that was not, and have that
        # one spawn it. Intersection makes the restriction survive the
        # hop, and an agent declaring none inherits its parent's roster
        # unchanged rather than widening back to everything.
        if agent.spawn_targets is not None:
            own_targets = set(agent.spawn_targets)
            child_targets = own_targets & (
                parent.spawn_targets if parent.spawn_targets is not None
                else own_targets
            )
        else:
            child_targets = (
                set(parent.spawn_targets)
                if parent.spawn_targets is not None else None
            )
        return ToolContext(
            allowed_tools=child_allowed,
            approval_overrides=overrides,
            subagent_depth=parent.subagent_depth + 1,
            spawn_targets=child_targets,
        )

    @staticmethod
    def candidate_approvals(child_context: ToolContext) -> list:
        """Tools the subagent could reach that would each need approval.

        ONE helper, TWO callers -- the sign-off prompt's notice text and
        the grant the child actually receives. Computing the list twice
        would let what the user approved drift from what the child got,
        which is the whole substance of the sign-off.

        Params are empty because there are none yet: a path-dependent
        approval_check (file_ops outside the workspace, shell on a
        non-inert command) cannot be resolved before the call exists, so
        those still prompt at call time through the inherited channel.

        §25 (R2) filters those tools OUT of the list rather than merely
        letting them re-prompt. They were never grantable by name, and the
        loop now enforces that -- so leaving them here would make the
        sign-off notice promise authority the grant does not carry, which
        is worse than not offering it. What the user reads and what the
        child receives have to be the same list; that is the whole
        substance of a sign-off, and this helper exists to keep them one.

        §25 (R13) adds the second filter, and #67 is why it is here rather
        than only in core/reasoning/authorization.py. Both functions
        answer "what may be pre-granted", both were built from
        headless_hidden + grantable, and only the pipeline's one then
        subtracted an exclusion list -- which lived in the pipeline's
        module where this one could not see it. So this list offered
        `spawn_subagent` and `remember`, the two tools R4 and M17 exist to
        keep out of a grant, and R4's argument is ABOUT this sign-off.
        Now both read one per-tool declaration.

        EMPTY FOR EVERY SHIPPED AGENT, on every install, and that is a
        ruled scope rather than a gap (TECHNICAL_DEBT 83, batch 139).
        The pool this returns from is the gated-with-no-approval_check
        set -- the MCP tools plus `write_project_doc` -- and the
        intersection with `child_context` is what empties it: all six
        spawnable shipped agents narrow `allowed_tools` to built-ins,
        and an agent file cannot name `mcp__server__tool` for a server
        that did not exist when it was written. So the sign-off's
        PICKER branch belongs to an agent that declines to narrow, or
        one naming a gated tool outright, which is a user- or
        project-tier file. A shipped spawn gets the no-candidates
        branch, which `tui/screens.py` builds deliberately.

        The LOOSE half of the pair: GRANT_SIGNOFF_ONLY passes here and is
        refused by the pipeline. A human answering in the moment, about
        one named agent, for one turn, is the consent write_project_doc's
        notice was written for; ten unattended passes on one launch-time
        tick is not.
        """
        from tools.base import GRANT_NEVER
        from tools.registry import registry

        return sorted(
            name for name in registry.headless_hidden(child_context)
            if registry.grantable(name)
            and registry.grant_policy(name) != GRANT_NEVER
        )

    @staticmethod
    def system_prompt_for(agent: AgentDef, base_prompt: str,
                          active_skills=None, context=None,
                          callable_only: bool = False,
                          granted=None) -> str:
        """The full system prompt for a run AS this agent: base + skill /
        agent catalogs, then the agent's own body, then the project's
        AGENTS.md iff the agent opts in (use_project_context). One
        assembly point so every caller produces the same prompt.

        active_skills (§19) reaches only the catalog, where it MARKS the
        skills whose bodies the shell pins separately. Bodies are not
        added here -- see with_catalogs' K6 note.

        context (§20 review f19, generalised): the ToolContext this run
        will actually use. It reaches with_catalogs, which suppresses a
        catalog whose tool the context excludes -- otherwise a restricted
        agent is told to "call the load_skill tool" it does not have.
        Pass the SAME context the run gets: child_context() for a spawned
        subagent, so a parent's restriction suppresses the invitation too;
        active_context() for a /agent switch. None means the run is under
        global policy only, and both catalogs apply."""
        import prompts.system_prompts as system_prompts

        # callable_only / granted (#68): forwarded, not decided here.
        # This function knows which agent is running; whether anything
        # can answer an approval question is the RUN's fact, and the
        # caller is the one holding it. Defaulting to the attended
        # answer keeps both TUI call sites correct with no argument.
        prompt = system_prompts.with_catalogs(
            base_prompt, active_skills, context,
            callable_only=callable_only, granted=granted)
        prompt = (f"{prompt}\n\n## Agent: {agent.name}\n\n"
                  f"{instructions_for(agent)}")
        context = config_loader.context_for_agent(agent)
        if context:
            prompt = f"{prompt}\n\n## Project context\n\n{context}"
        # ROADMAP_v2 §21b: durable memories, the third context tier beside
        # the project's AGENTS.md and gated the same way (use_memory).
        # Appended HERE and not inside with_catalogs, which feeds
        # pass_prompt() -- injecting there would put every memory into all
        # ten research passes, which is §19's K6 trap in its second
        # instance.
        memories = memory_manager.prompt_fragment(agent)
        if memories:
            prompt = f"{prompt}\n\n{memories}"
        return prompt


manager = AgentManager()
