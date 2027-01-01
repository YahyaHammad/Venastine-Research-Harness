"""
memories/manager.py

ROADMAP_v2 §21b. Durable memory: what is in scope for this session, how
much of it reaches a prompt, and the one place that text is assembled.

Mirrors skills/manager.py deliberately -- a manager over rows the loader
does not own, holding no session state, plus a single prompt_fragment().
A package rather than a module under core/ because `core/memory.py`
already means the in-run conversation state, and two names that close
together is a trap rather than a convention.

WHAT THIS OWNS
  scope resolution -- which rows this session may see (D25/M12)
  the injection cap -- how many of them reach a prompt (M14)
  prompt_fragment() -- the text, assembled once
  labels() and find() -- the label each listed memory shows, made from its
    id, and the one row a label names, when `forget_memories` is on
    (ROADMAP_v4 §165, FM2)

WHAT IT DOES NOT OWN
  Persistence (storage.py), the decision to write one (the `remember`
  tool plus D26's approval gate), and WHERE the fragment is appended --
  which is agents/manager.py for an agent run and the shells for a plain
  chat turn.

THE FRAGMENT MUST BE APPENDED OUTSIDE with_catalogs() (M13). That function
feeds prompts.system_prompts.pass_prompt(), so injecting there would put
every durable memory into all ten research passes -- a run the user
started separately, from a shell that wrote none of them. This is the same
trap §19 recorded as K6 for skill bodies, and this is its second instance.
"""

import logging
import re
from typing import Optional

import config
from core import config_loader

logger = logging.getLogger(__name__)

#: ROADMAP_v4 §165 (FM2). The fewest hex digits of a memory's id that make
#: up its label. Four keeps a label short; more are used when four would
#: give two listed memories the same one.
LABEL_MIN_DIGITS = 4
_LABEL = re.compile(r"^m([0-9a-f]{%d,32})$" % LABEL_MIN_DIGITS)


def labels(rows) -> dict:
    """id -> label for every row, made by the harness (§165 FM2).

    A label is "m" and the first digits of the memory's id, as few as
    keep every label in `rows` distinct and never fewer than
    LABEL_MIN_DIGITS. Made here, from the id, and never written by the
    model, so two memories cannot share one (the owner's condition). From
    the id rather than a counter so a memory keeps its label across
    launches and a resumed conversation's old label still means the same
    memory. All labels in one list take the same length.
    """
    hexes = {row["id"]: row["id"].hex for row in rows}
    digits = LABEL_MIN_DIGITS
    while len({h[:digits] for h in hexes.values()}) < len(hexes):
        digits += 1
    return {row_id: "m" + h[:digits] for row_id, h in hexes.items()}


def _can_forget(context, callable_only: bool, granted) -> bool:
    """Whether this run is offered `forget`: the registry's own answer, so
    the list and the menu cannot disagree (§165, FM4, FM5)."""
    if not config.FORGET_MEMORIES:
        return False
    from tools.registry import registry

    return registry.is_advertised("forget", context, callable_only, granted)


class MemoryManager:
    """Scope resolution and prompt assembly over storage's UserMemory rows."""

    @staticmethod
    def scope_path() -> Optional[str]:
        """The project path memories are scoped to this session, or None.

        One resolution point, over config_loader's already-resolved value,
        so "which project" cannot mean one thing to the trust store and
        another to memory (D25).
        """
        return config_loader.get_project_path()

    def visible(self) -> list:
        """Every memory this session may see, newest first.

        Global rows plus the project rows recorded against exactly this
        path (§21 AC6).

        NO RESOLVED PROJECT MEANS NO MEMORIES AT ALL, not global-only.
        scope_path() is None exactly when config_loader.initialize() has
        not run, and main.py runs it at startup -- so this is "there is no
        session", not "this session happens to be outside a project". It
        follows the convention get_agents()/get_skills() already set:
        uninitialized is materially the same state as initialized-and-empty
        for every consumer, and answering with rows would mean reading a
        database on behalf of a session that does not exist.
        """
        from storage import list_memories

        path = self.scope_path()
        if path is None:
            return []
        return list_memories(project_path=path)

    def wants_memories(self, agent) -> bool:
        """Does this run get memories injected?

        M13: `agent=None` -- a plain chat turn with no active agent -- counts
        as opted IN. The frontmatter parser already defaults `use_memory` to
        True, so an agent that says nothing gets them, and treating "no agent
        at all" differently would make the whole feature invisible in the
        default shell until someone happened to run /agent. That is the §25
        shape: a capability a whole shell cannot reach.

        `use_memory: false` still opts out, which is how the compactor and
        the pipeline reviewer stay out of it.
        """
        return agent is None or bool(getattr(agent, "use_memory", True))

    def prompt_fragment(self, agent=None, context=None,
                        callable_only: bool = False, granted=None) -> str:
        """The `## Remembered` block for this session, or "".

        ONE assembly point, mirroring skills.manager.prompt_fragment and
        core.loop.with_goal, so every shell that injects memories produces
        the same text.

        CAPPED, AND THE CAP IS STATED IN THE TEXT (M14). Every in-scope
        memory would otherwise enter every turn forever, which is the
        unbounded context growth §21 exists to fight. Newest first, because
        recency is the only staleness signal available without asking a
        model. The count is reported to the MODEL and not only to a log:
        the model is the consumer, and one that can see it is looking at a
        truncated list can say so, while a log line reaches nobody
        mid-conversation. Same "no silent caps" rule as §20's
        MAX_REVIEW_FINDINGS.

        A CAP OF 0 MEANS OFF, IN THIS HALF TOO (batch 154). config.yaml
        says so where the value is set, and `remember`'s available_check
        already honours it by hiding the tool. This half did not: `rows[:0]`
        is empty, `total > 0` fires the truncation branch, and every turn
        got a "## Remembered" header announcing "the 0 most recent of 2"
        with a WARNING behind it -- telling the model that remembered
        content exists and is being withheld, while the tool that could
        have earned it is not on the menu.

        `context`, `callable_only` and `granted` are the run's own facts, as
        with_catalogs takes them (§20 f19, #68): the labels and the sentence
        about `forget` appear only in a run that is offered the tool, so a
        subagent or a piped chat is not told to call one it does not have
        (§165, FM5).
        """
        if not self.wants_memories(agent):
            return ""
        rows = self.visible()
        if not rows:
            return ""

        cap = config.MAX_INJECTED_MEMORIES
        if cap <= 0:
            # `<= 0` because the sentence is "a non-positive cap is off".
            # Only 0 is reachable -- config_schema types this key
            # NonNegativeInt -- so the other half of the comparison is the
            # schema's job and not this line's.
            return ""
        shown, total = rows[:cap], len(rows)
        header = "## Remembered"
        forgetting = _can_forget(context, callable_only, granted)
        if total > cap:
            logger.warning(
                "Injecting %s of %s memories; the oldest %s are not in this "
                "prompt. Raise max_injected_memories in config.yaml or prune with "
                "/forget.", cap, total, total - cap)
            header = (f"{header}\n\nShowing the {cap} most recent of {total}. "
                      f"Older ones exist and are not listed here.")
        if forgetting:
            # §165 (FM1, FM2). Only where `forget` is offered, so with
            # `forget_memories` off this is the text it was before.
            header = (f"{header}\n\nEach memory starts with its label. When "
                      f"one is no longer true, or its forget-when has come, "
                      f"call `forget` with that label.")
        tags = labels(rows) if forgetting else {}

        lines = [header, ""]
        for row in shown:
            marker = "global" if row["scope"] == "global" else "this project"
            category = f" [{row['category']}]" if row.get("category") else ""
            label = f"{tags[row['id']]} " if forgetting else ""
            note = (f" (forget when: {row['forget_when']})"
                    if forgetting and row.get("forget_when") else "")
            lines.append(f"- {label}({marker}){category} {row['content']}{note}")
        return "\n".join(lines)

    def find(self, label) -> tuple:
        """(row, None) for the listed memory `label` names, or (None, why).

        ROADMAP_v4 §165 (FM2). Looked up among the memories the prompt
        lists -- the newest `max_injected_memories` -- because those are
        the labels the model was shown. Two matches is refused rather than
        guessed: a memory saved since the list was made can lengthen every
        label, and a delete must name one memory exactly (M15's rule, which
        is why removal was never by text).
        """
        match = _LABEL.match(str(label or "").strip().lower())
        if match is None:
            return None, (f"{label!r} is not a memory label. Use the label "
                          f"the Remembered list shows, such as m3f2a.")
        cap = config.MAX_INJECTED_MEMORIES
        listed = self.visible()[:cap] if cap > 0 else []
        found = [row for row in listed
                 if row["id"].hex.startswith(match.group(1))]
        if not found:
            return None, (f"No listed memory has the label {label!r}. It may "
                          f"have been forgotten already.")
        if len(found) > 1:
            return None, (f"{label!r} matches {len(found)} memories now. The "
                          f"list has changed; use the label it shows now.")
        return found[0], None


manager = MemoryManager()
