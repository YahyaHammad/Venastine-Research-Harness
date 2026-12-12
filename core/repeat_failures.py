"""Refuse a tool call that has already failed twice, unchanged, in this turn
(ROADMAP_v4 §152).

A model that gets an error back sometimes sends the same call again, and
again, each time paying for the whole prompt to learn what it was already
told. The third byte-identical call that would follow two failures is
answered by the loop instead of run, with an error that says why.

What counts, decided with the owner:

- **A failure is a result with an `error` key** (RF1): a denial, arguments
  that never parsed, an unknown tool, a tool that raised or refused. A shell
  command that ran and exited non-zero is a result, not a failure, because
  running a failing test again after an edit is the ordinary loop.
- **Any successful call clears every count** (RF2). Otherwise a read that
  fails twice and then works after the file is written would be refused. The
  owner accepted the cost: fail, fail, something else, fail is never caught.
- **Per turn** (RF3): one `RepeatFailures` per `_run`, so a new message from
  the person starts clean.
- **Off by default** (RF4): `refuse_repeated_failures` in `config.yaml`,
  until a study shows what it does to a run.

A leaf: no project imports, so the loop and its tests can use it alone.
"""

from __future__ import annotations

import json

#: Two failures of one exact call are allowed; the third is refused.
FAILURES_BEFORE_REFUSAL = 2


def is_failure(result) -> bool:
    """RF1. A dict with an `error` key, and nothing else."""
    return isinstance(result, dict) and "error" in result


def call_key(name: str, arguments) -> tuple[str, str]:
    """The identity of one call: its tool and its arguments, written out
    with sorted keys so two dicts that hold the same values in a different
    order are the same call. `default=repr` keeps an argument JSON cannot
    write (it never should) from failing the call instead of the check."""
    return name, json.dumps(arguments, sort_keys=True, ensure_ascii=False,
                            separators=(",", ":"), default=repr)


def refusal(name: str) -> dict:
    """The result the model is told in place of running the call.

    Built by the loop from the tool's name alone, so it echoes nothing a
    tool or a page wrote; like the loop's other errors it does not pass
    through `check_output_policy`, and needs nothing from it."""
    return {"error": (
        f"Not run: this {name} call, with exactly these arguments, has "
        f"already failed {FAILURES_BEFORE_REFUSAL} times in this turn, and "
        f"would fail the same way again. Read the earlier errors, then "
        f"change the arguments or take another approach.")}


class RepeatFailures:
    """One turn's count of consecutive failures, per exact call."""

    def __init__(self):
        self._failures: dict[tuple[str, str], int] = {}

    def refuses(self, name: str, arguments) -> bool:
        return (self._failures.get(call_key(name, arguments), 0)
                >= FAILURES_BEFORE_REFUSAL)

    def record(self, name: str, arguments, result) -> None:
        """Count a call that ran. A refused call is not recorded: it did
        not run, so it neither fails again nor clears anything."""
        if is_failure(result):
            key = call_key(name, arguments)
            self._failures[key] = self._failures.get(key, 0) + 1
        else:
            self._failures.clear()
