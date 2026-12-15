"""Tell the model how much of its step limit and spend cap is left, near the
end (ROADMAP_v4 §161).

The loop stops a turn at `max_steps` and at the spend cap
(`max_token_budget` in settings.json) whether or not the model knew either
existed. A model that cannot see a limit cannot plan around it: it starts a
search it has no steps left to finish, and the turn ends on
`max_steps_reached` with nothing written. This module writes one line the
model can read once a limit is close.

Decided with the owner:

- **Off by default** (LS1): `show_limits_to_model` in `config.yaml`, because
  it changes what the model is told, until a study shows what it does.
- **Only near a limit** (LS2): from the step where a quarter or less of the
  steps are left, or three quarters or more of the spend cap is used.
  Earlier, the line costs tokens on every step and can push a model with
  plenty left to cut its work short.
- **In the newest tool result, never the system prompt** (LS3). The system
  prompt is the start of the cached prefix (§151); a count that changes
  every step written there would rewrite the whole cache every step. The
  last result of the step is already new, so the line costs only itself.
- **The caps stay** (LS4). The line informs; `max_steps` and the spend cap
  still end the turn exactly where they did.

A leaf: no project imports, so the loop and its tests can use it alone.
"""

from __future__ import annotations

from typing import Optional

#: LS2. The line is written once this share of a limit or less is left.
SHOWN_FROM = 0.25

#: The key the line is written under in a tool result.
RESULT_KEY = "limits"


def limits_line(*, steps_done: int, max_steps: int, tokens_used: int,
                token_cap: Optional[int]) -> Optional[str]:
    """LS2. The line for the model, or None while no limit is close.

    `steps_done` counts the step whose tool results the line rides on, so
    the steps left are the model calls this turn can still make.
    """
    steps_left = max(max_steps - steps_done, 0)
    steps_close = steps_left <= max_steps * SHOWN_FROM
    spend_close = (token_cap is not None and token_cap > 0
                   and tokens_used >= token_cap * (1 - SHOWN_FROM))
    if not (steps_close or spend_close):
        return None
    parts = [f"{steps_left} of {max_steps} steps left in this turn"]
    if token_cap is not None and token_cap > 0:
        parts.append(f"{tokens_used:,} of {token_cap:,} tokens of this "
                     f"turn's budget used")
    return ("; ".join(parts) + ". The turn ends when either runs out, "
            "so finish or write up what you have before then.")


def attach(results: list, line: Optional[str]) -> bool:
    """LS3. Put `line` on the last dict among `results`, in the model's call
    order. Returns whether it was written.

    A result that is not a dict is left alone: every built-in tool returns
    one, and a line written into a string would change what the tool said.
    """
    if line is None:
        return False
    for result in reversed(results):
        if isinstance(result, dict):
            result[RESULT_KEY] = line
            return True
    return False
