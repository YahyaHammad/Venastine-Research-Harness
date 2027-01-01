"""
skills/tui_commands.py

ROADMAP_v2 §19, D7: `/skill` registers into §16's slash registry. The
shell hosts the command; this section owns it -- the same
mechanism-vs-policy split tools/registry.py uses for tools and
agents/tui_commands.py uses for /agent.

Handlers receive the app object from tui.commands.dispatch(); this module
deliberately does NOT import tui.app, so app.py can import it without a
cycle.

The app owns `active_skills` (K5: session-scoped, unpersisted, matching
/agent rather than /goal). This module reads and replaces it through the
manager, which holds no state of its own (K3).
"""

from skills.manager import manager as skills
from tui.commands import bind
from tui.commands import registry as commands


def _cmd_skill(app, args: str) -> None:
    """Activate a skill for this session: its full body is pinned into
    every subsequent turn's system prompt until deactivated (K1)."""
    app.active_skills, messages = skills.skill_command(
        args, app.active_skills, app.active_agent)
    for kind, text in messages:
        if kind == "error":
            app._transcript.write_error(text)
        else:
            app._transcript.write_system(text)


def register_skill_commands() -> None:
    """Idempotent -- registering by name overwrites, matching §16's
    register_builtin_commands() and §18's register_agent_commands()."""
    commands.register(bind("skill", _cmd_skill))
