"""
skills/manager.py

ROADMAP_v2 §19. SkillManager exposes lookup over the loader's discovered
skills plus the activation semantics §19 owns.

Thin for the same reason agents/manager.py is thin: discovery, frontmatter
parsing, category derivation and tier precedence all live in
core/config_loader.py and run at initialize() time. This file adds only:

  * activate() / deactivate() -- the §19 D7 slash-command semantics.
  * missing_tools()  -- K2's precondition check.
  * prompt_fragment() -- K1's pinned bodies, assembled in ONE place.

HOLDS NO STATE (K3). Every function takes the active list and returns a
new one; the shell owns it, exactly as tui/app.py owns `active_agent`.
§25 demonstrated what "TUI-only" costs when a capability turns out to be
needed elsewhere -- a manager holding session state is precisely what
would make wiring a second shell a redesign rather than a call site.

WHAT ACTIVATION IS FOR (K1). load_skill already returns any skill's body
on request, so activation cannot be about *reading* one. It pins the body
into every subsequent turn's system prompt: a tool result is a single
message that scrolls away and is subject to §21 compaction, while an
activated skill governs the session.
"""

from typing import Optional

from core import config_loader
from core.config_loader import SkillDef


class SkillManager:
    """Lookup + activation semantics over the loader's discovered skills."""

    def get(self, name: str) -> Optional[SkillDef]:
        return config_loader.get_skill(name)

    def names(self) -> list:
        return sorted(config_loader.get_skills())

    def by_category(self) -> dict:
        """{category: [SkillDef, ...]} with names sorted inside each.

        Same grouping the catalog uses, so `/skill`'s listing and the
        system prompt's catalog cannot present different structures for
        the same set of files.
        """
        # One snapshot: get_skills() builds a fresh copy per call, so the
        # old N+1 pattern copied the dict once per skill and read two
        # independent snapshots where the intent is one (review f23).
        skills = config_loader.get_skills()
        out: dict = {}
        for name in sorted(skills):
            out.setdefault(skills[name].category, []).append(skills[name])
        return out

    @staticmethod
    def missing_tools(skill: SkillDef, context=None) -> list:
        """Tools this skill declares that the current context cannot
        provide (K2).

        `additional_tools` is a DECLARATION OF NEED, not a grant, and it
        cannot be anything else. ToolContext.allowed_tools is a whitelist
        that NARROWS -- None means "no opinion", a set restricts to that
        set -- so there is no configuration in which this field widens
        anything: with no active agent everything globally allowed is
        already available, with one §19 AC1 forbids widening, and a
        globally disabled tool is unreachable by D14 unconditionally.

        Checked through registry.is_allowed so the answer comes from the
        same policy function that would refuse the call later. Reporting
        one thing at activation and enforcing another mid-turn is the
        divergence this routes around.

        Registration is checked too (review §19-20 f12): policy alone says
        "allowed" for an mcp__ name whose server was never connected, and
        the activation note would then silently miss exactly the tools
        that will fail mid-turn.
        """
        from tools.registry import registry

        return [
            name for name in (skill.additional_tools or [])
            if not registry.is_allowed(name, context)
            or not registry.is_registered(name)
        ]

    @staticmethod
    def activate(name: str, active: list) -> list:
        """Return `active` with `name` appended, or unchanged if already
        present. Activation ORDER is preserved rather than sorted: it is
        the order the bodies are pinned in, and a user activating a
        general skill then a specific one is expressing a precedence the
        prompt should reflect.

        Does NOT validate that the skill exists -- the caller has already
        looked it up to report a good error, and re-deriving that here
        would mean two places deciding what an unknown skill is.
        """
        if name in active:
            return list(active)
        return [*active, name]

    @staticmethod
    def deactivate(name: str, active: list) -> list:
        return [n for n in active if n != name]

    def incompatible_skill_notes(self, active_skills: list,
                                 active_agent) -> list[str]:
        """Advisory notes after an /agent switch for active skills whose
        expected tools are now unavailable (review §19-20 f21)."""
        from agents.manager import manager as agents

        context = (agents.active_context(active_agent)
                   if active_agent is not None else None)
        label = active_agent.name if active_agent is not None else "default"
        notes = []
        for name in active_skills:
            skill = self.get(name)
            if skill is None:
                continue
            missing = self.missing_tools(skill, context)
            if missing:
                notes.append(
                    f"Note: {name} expects {', '.join(missing)}, which are "
                    f"not available under agent {label}.")
        return notes

    def skill_command(self, args: str, active_skills: list,
                      active_agent) -> tuple[list, list[tuple[str, str]]]:
        """Run `/skill` for either shell; returns `(new_active, messages)`
        where each message is `("system"|"error", text)`."""
        from agents.manager import manager as agents

        args = (args or "").strip()
        if not args:
            grouped = self.by_category()
            if not grouped:
                return active_skills, [("system", "No skills discovered.")]
            lines = ["Skills (* = active):"]
            for category in sorted(grouped):
                if category:
                    lines.append(f"  [{category}]")
                for skill in grouped[category]:
                    mark = "*" if skill.name in active_skills else "-"
                    lines.append(f"  {mark} {skill.name}: {skill.description}")
            lines.append(f"Active: {', '.join(active_skills) or 'none'}.")
            lines.append(
                "/skill <name> to activate, /skill off <name>, /skill clear.")
            return active_skills, [("system", "\n".join(lines))]

        if args == "clear":
            return [], [("system", "All skills deactivated.")]

        if args.startswith("off "):
            name = args[4:].strip()
            if name not in active_skills:
                return active_skills, [("error", f"{name!r} is not active.")]
            return self.deactivate(name, active_skills), [
                ("system", f"Deactivated {name}.")]

        skill = self.get(args)
        if skill is None:
            return active_skills, [(
                "error",
                f"Unknown skill {args!r}. "
                f"Available: {', '.join(self.names()) or 'none'}.")]

        already = args in active_skills
        updated = self.activate(args, active_skills)
        if already:
            return updated, [("system", f"{skill.name} is already active.")]

        messages = [(
            "system",
            f"Activated {skill.name} — {skill.description}. "
            "Its full instructions now apply to every turn until /skill off.")]
        # K2: report, do not refuse. A skill is often useful without an
        # optional tool, and a hard failure here would make a restrictive agent
        # silently un-pairable with half the catalog. Saying it now beats the
        # model discovering it mid-turn as a denied call.
        context = (agents.active_context(active_agent)
                   if active_agent is not None else None)
        missing = self.missing_tools(skill, context)
        if missing:
            messages.append((
                "system",
                f"Note: {skill.name} expects {', '.join(missing)}, which "
                f"{'is' if len(missing) == 1 else 'are'} not available in "
                "this session. The skill is active; those steps will not be."))
        return updated, messages

    def prompt_fragment(self, active: list) -> str:
        """The `## Active skill:` blocks for the current session, or "".

        ONE assembly point, mirroring core.loop.with_goal, so every shell
        that ever pins a skill produces the same text.

        MUST be appended OUTSIDE prompts.system_prompts.with_catalogs()
        (K6). That function feeds pass_prompt(), so pinning inside it
        would inject skill bodies into all ten research passes -- a shell
        the user activated nothing from.

        A name with no matching skill is skipped silently: skills are
        rediscovered on initialize(), so an active name can legitimately
        stop resolving mid-session (a project's trust was revoked, a file
        was deleted), and that is not worth failing a turn over.
        """
        blocks = []
        for name in active or ():
            skill = self.get(name)
            if skill is None:
                continue
            blocks.append(f"## Active skill: {skill.name}\n\n{skill.body}")
        return "\n\n".join(blocks)


manager = SkillManager()
