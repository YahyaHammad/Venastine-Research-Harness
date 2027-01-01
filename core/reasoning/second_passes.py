"""Which passes a second model answered (ROADMAP_v4 §180, FB8).

A research report rests on which model did what, so a pass that went on with
the second model is on the run's record, in its trace and in its report, by
name. The record is an adjustment on the attempt's stored settings, as a
dropped effort level is: written the moment the loop switches, so a run that
fails after it still says so, and kept across a resume.

THE CRITIC. A critic is worth having because it is not the model that wrote
the claims. A second model can end up on both sides, which nobody chose, so
the run says when that happens. A run with no critic of its own had one model
on both sides from the start, and nothing here is news to it.
"""

from __future__ import annotations

from core import second_model
from core.reasoning import run_settings

#: The setting an adjustment names, beside `effort` and `max_tokens`.
SETTING = "model"

#: The passes the critic's model answers (`orchestrator`, §11).
CRITIC_PASSES = ("Pass 3a", "Pass 3b", "Pass 6b")

#: What a switch outside a pass is called: the loop knows it is a helper run
#: and not which.
HELPER = "A subagent, the reviewer or the compactor"

HEADING = "## Answered by the second model"


def note(pass_id: str | None, switch: dict) -> str | None:
    """Put a switch on the run's record, and return what to say about the
    critic when it leaves one model checking its own work. A pass that is
    not part of a stored run records nothing."""
    from core.loop import refusal_note

    found = second_model.pairs(switch)
    if found is None:
        return None
    first, second = found
    refusal = switch["instead_of"].get("refusal")
    said = refusal_note(refusal if isinstance(refusal, dict) else None)
    run_settings.record_adjustment(
        *first, SETTING, second_model.label(*first),
        second_model.label(*second), f"stopped for its content{said}",
        pass_id=pass_id or HELPER)
    return own_check(run_settings.current_attempt())


def switched(attempt) -> list[dict]:
    """The recorded switches of one attempt."""
    return [item for item in (attempt or {}).get("adjustments") or ()
            if isinstance(item, dict) and item.get("setting") == SETTING]


def _pair_label(entry) -> str | None:
    if not isinstance(entry, dict) or not entry.get("model"):
        return None
    return second_model.label(entry.get("provider"), entry["model"])


def own_check(attempt) -> str | None:
    """The sentence for a second model that ended up on both sides of the
    critic, or None."""
    models = ((attempt or {}).get("settings") or {}).get("models") or {}
    writer, critic = (_pair_label(models.get(name))
                      for name in ("primary", "critic"))
    moved = switched(attempt)
    if not moved or critic in (None, writer):
        return None
    writers = {writer, *map(_pair_label, models.get("ensemble") or ())}
    checkers = {critic}
    for item in moved:
        if str(item.get("pass", "")).startswith(CRITIC_PASSES):
            checkers.add(item.get("applied"))
        elif item.get("pass") != HELPER:
            writers.add(item.get("applied"))
    both = sorted((writers & checkers) - {None})
    if not both:
        return None
    return (f"{both[0]} both wrote and checked part of this run, so those "
            f"checks are not independent of what they check.")


def lines(history) -> list[str]:
    """One line for each switch the run's attempts recorded, then the
    critic's where it applies."""
    found, checks = [], []
    for attempt in history or ():
        for item in switched(attempt):
            line = (f"{item.get('pass')}: {item.get('applied')} answered in "
                    f"place of {item.get('requested')}, which "
                    f"{item.get('reason')}")
            found.append(second_model.sentence(line))
        check = own_check(attempt)
        if check:
            checks.append(check)
    return list(dict.fromkeys(found + checks))


def section(history) -> str:
    listed = lines(history)
    if not listed:
        return ""
    return "\n".join([
        HEADING, "",
        "A provider stopped a reply for its content in these passes, and the "
        "second model set for this harness was given the same request.", "",
        *(f"- {line}" for line in listed)])
