"""
core/second_model.py

The model a run goes on with when its own provider stops a reply for its
content (ROADMAP_v4 §180).

ROADMAP_v4 §179 made such a stop visible: the turn ends as `refused`, says
why, and runs nothing the stopped reply held. This is what a person can set
so the turn goes on instead: one other model, from any configured provider,
kept as the `fallback` role in `core/pipeline_models.py`. Nothing is tried
until one is set.

WHAT IS SENT IS THE SAME REQUEST. The conversation goes to the second model
as it stands: nothing is reworded, shortened or explained to it, and there is
no second try after the second model. A person who set the model chose who
else may read the conversation, which is why no project file can (FB2).

This module holds the decisions and the sentences; `RunAgentLoop._run_steps`
holds the switch, because only the loop knows what was drawn, billed and
stored.
"""

from contextlib import contextmanager
from contextvars import ContextVar
from functools import wraps
from typing import Optional

from core import pipeline_models

#: The role's name in the store, and the word after `/`.
ROLE = "fallback"

#: FB4. The categories another model is not asked about, with what the turn
#: says instead. Anthropic documents the first two: `reasoning_extraction`
#: asks for a different prompt rather than another model, and its own
#: server-side fallback never retries `general_harms`. OpenAI names the
#: third, a stop of what the model itself was doing.
NOT_TRIED = frozenset({"reasoning_extraction", "general_harms",
                       "misalignment"})

SWITCHED = "second_model"
NOT_SWITCHED = "second_model_not_used"

_OFF: ContextVar = ContextVar("venastine_second_model_off", default=False)


@contextmanager
def off():
    """No second model while this is open (FB9). A study measures the models
    it names, so an answer another model gave is not its result."""
    token = _OFF.set(True)
    try:
        yield
    finally:
        _reset(token)


def never_used(stream):
    """`off` for as long as a generator runs, as a decorator."""
    @wraps(stream)
    def run(*args, **kwargs):
        with off():
            return (yield from stream(*args, **kwargs))
    return run


def _reset(token) -> None:
    try:
        _OFF.reset(token)
    except ValueError:
        # A generator closed from another context than the one it opened in.
        _OFF.set(False)


def label(provider_name: str, model: str) -> str:
    return f"{provider_name} | {model}"


def chosen() -> Optional[tuple]:
    """`(provider, model)` the person set, or None. Read when a reply is
    stopped, never before: a turn nothing stops asks for no file."""
    if _OFF.get():
        return None
    pair = pipeline_models.resolve(ROLE)
    return (pair["provider_name"], pair["model"]) if pair else None


def choose(provider_name: str, model: str, refusal: dict) -> tuple:
    """`(pair, why_not)`: the model to go on with, or None and the sentence
    that says why the one that is set was not asked. Both None when none is
    set, which is how every run was before this."""
    pair = chosen()
    if pair is None:
        return None, None
    if pair == (provider_name, model):
        return None, ("The second model is the one that stopped, so there "
                      "is no other to ask.")
    category = refusal.get("category")
    if category in NOT_TRIED:
        return None, (f"The second model was not asked: a stop for "
                      f"{category} is not one another model is tried on.")
    return pair, None


def record(first: tuple, second: tuple, refusal: dict) -> dict:
    """What is stored with every reply the second model gives (FB6), and
    read back by replay, a resumed pass and the research record."""
    return {"provider": second[0], "model": second[1],
            "instead_of": {"provider": first[0], "model": first[1],
                           "refusal": refusal}}


def pairs(switch) -> Optional[tuple]:
    """`(first, second)` from a stored record, or None for one that does not
    name both. A row is read back from disk, so its shape is checked."""
    if not isinstance(switch, dict) \
            or not isinstance(switch.get("instead_of"), dict):
        return None
    first = switch["instead_of"]
    found = (first.get("provider"), first.get("model"),
             switch.get("provider"), switch.get("model"))
    if not all(isinstance(part, str) and part for part in found):
        return None
    return found[:2], found[2:]


def going_on(messages, provider_name: str, model: str) -> Optional[dict]:
    """The switch a pass's own thread already made, or None (FB3).

    A research pass that is asked to correct its JSON is a second run on one
    thread, and the first model would be sent what it just declined. So the
    pass stays where it was, as long as this run was asked for the model
    that declined and the second model is still the one set: a person who
    resumes on another model, or clears the setting, gets what they chose."""
    for message in reversed(messages):
        found = pairs(message.get("second_model"))
        if found is not None:
            first, second = found
            if first == (provider_name, model) and second == chosen():
                return message["second_model"]
            return None
    return None


def sentence(text: str) -> str:
    """*text* ended with a full stop, unless it already ends as a sentence:
    what a provider said usually does."""
    return text if text.endswith((".", "!", "?")) else f"{text}."


def switched_line(switch, span: str = "turn") -> str:
    """The line a person reads, live and on replay. `span` is what the
    second model stays for: this turn, or this pass."""
    from core.loop import refusal_note

    found = pairs(switch)
    if found is None:
        return "Another model answered from here."
    first, second = found
    refusal = switch["instead_of"].get("refusal")
    note = refusal_note(refusal if isinstance(refusal, dict) else None)
    stopped = sentence(f"{label(*first)} stopped for the content{note}")
    return f"{stopped} {label(*second)} answers for the rest of this {span}."


def with_first(refusal: Optional[dict], switch: Optional[dict]) -> Optional[dict]:
    """A second model's own refusal, carrying the first one's (FB5): the
    turn ends with both reasons."""
    found = pairs(switch)
    if found is None:
        return refusal
    before = switch["instead_of"].get("refusal")
    return {**(refusal or {}),
            "before": {**(before if isinstance(before, dict) else {}),
                       "model": label(*found[0])}}
