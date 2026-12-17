"""
core/model_profiles.py

A tuning profile per (provider, model). ROADMAP_v4 §169 (MP1-MP6).

WHY THIS EXISTS. The report behind ROADMAP_v4 found that the same harness
setting helps one model and hurts another: a small local model gains from
seeing how many steps are left, a frontier model does not need it; a model
with a short window wants to fold earlier than one with a long window. One
global value in config.yaml has to pick a side. A profile lets each model
have its own answer without touching anyone else's.

PERFORMANCE ONLY, AND THAT IS ENFORCED HERE rather than promised (MP2).
`SETTINGS` below is the whole list of what a profile may change, and each
entry is a setting that changes how well a model does, never what it is
allowed to do. Approvals, presets, tool permissions, network policy, the
sandbox and the output policy are not in it and cannot be added through
the file: a key this build does not list is refused on write and ignored
on read. A hand-edited `"auto_approve": true` is a line nobody reads. A new
key needs a code change, a test and a review, which is the gate a setting
that moves the model's behaviour should pass.

THE USER'S FILE, NEVER THE REPOSITORY'S (MP1). A profile names a provider
and a model, which the project never puts in a tracked file -- the same
reason §116's model table is built from this machine's runs rather than
committed. So it lives beside `model_windows.json` in the user tier, read
at call time, versioned, atomic on write, failing soft on anything
unreadable. Its own file rather than a key in model_windows.json, because
that store holds a FACT about a deployment and this holds CHOICES about
one; forgetting a window costs the derived window, while a profile the user
cleared must not come back with it.

NOTHING HERE IS ON UNTIL SOMEONE SETS IT (MP3). An empty store answers
every read with the config.yaml value, so a fresh install behaves exactly
as before this module existed.

A PROFILE WINS OVER config.yaml FOR ITS OWN MODEL, AND ONLY THERE (MP4).
config.yaml stays the default for every model without one, and an
explicit `compaction_trigger_tokens` still wins over any fraction, because
the derived trigger is the only number a fraction feeds. A run on another
model -- a critic (§11), an agent that pins its own (§18) -- reads that
model's profile, not this one's.
"""

from __future__ import annotations

import logging
import math
import os
from collections.abc import Callable
from dataclasses import dataclass
from typing import Optional

import config
from json_store import read_versioned, write_json_atomic

logger = logging.getLogger(__name__)

STORE_VERSION = 1

#: §170's two values for `pass_prompts`.
SHORT = "short"
ELABORATED = "elaborated"
PASS_PROMPT_CHOICES = (SHORT, ELABORATED)

#: §171's two values for `tool_descriptions`.
FULL = "full"
TOOL_DESCRIPTION_CHOICES = (FULL, SHORT)


@dataclass(frozen=True)
class Setting:
    """One thing a profile may change.

    `parse` turns the text someone typed into the stored value, raising
    ValueError with a sentence to show them. `valid` checks a value read
    back from the hand-editable file. `default` reads the config.yaml value
    at call time, so a test or an edited config is picked up.
    """

    name: str
    help: str
    parse: Callable[[str], object]
    valid: Callable[[object], bool]
    default: Callable[[], object]


def _parse_bool(text: str) -> bool:
    lowered = text.strip().lower()
    if lowered in ("on", "true", "yes"):
        return True
    if lowered in ("off", "false", "no"):
        return False
    raise ValueError("takes on or off.")


def _is_bool(value) -> bool:
    return isinstance(value, bool)


def _parse_choice(*choices: str) -> Callable[[str], str]:
    def parse(text: str) -> str:
        lowered = text.strip().lower()
        if lowered not in choices:
            raise ValueError("takes " + " or ".join(choices) + ".")
        return lowered
    return parse


def _parse_fraction(text: str) -> float:
    try:
        value = float(text.strip())
    except ValueError:
        raise ValueError("takes a number above 0 and at most 1, like 0.8.") \
            from None
    if not _is_fraction(value):
        raise ValueError("takes a number above 0 and at most 1, like 0.8.")
    return value


def _is_fraction(value) -> bool:
    # Above 0 rather than config.yaml's [0, 1]: a fraction of 0 asks for a
    # fold at every step, which nobody means for one model while every other
    # keeps the default. NaN fails both comparisons and is refused with them.
    return (isinstance(value, (int, float)) and not isinstance(value, bool)
            and math.isfinite(value) and 0 < value <= 1)


#: The whole of what a profile may change (MP2). Adding a key here is the
#: only way to widen a profile, and nothing that grants, approves or
#: permits belongs in this list.
SETTINGS: dict[str, Setting] = {
    setting.name: setting for setting in (
        Setting(
            name="show_limits_to_model",
            help="whether this model is told, near a limit, how many steps "
                 "and tokens are left (§161)",
            parse=_parse_bool, valid=_is_bool,
            default=lambda: config.SHOW_LIMITS_TO_MODEL),
        Setting(
            name="compaction_trigger_fraction",
            help="how full this model's window gets before a thread folds",
            parse=_parse_fraction, valid=_is_fraction,
            default=lambda: config.COMPACTION_TRIGGER_FRACTION),
        # ROADMAP_v4 §170 (PX2). No config.yaml key: short is the shipped
        # prompt, and a model gets the longer one only by its own profile.
        Setting(
            name="pass_prompts",
            help="short, or elaborated: each JSON research pass's prompt "
                 "with a made-up worked example and a checklist (§170)",
            parse=_parse_choice(*PASS_PROMPT_CHOICES),
            valid=lambda value: value in PASS_PROMPT_CHOICES,
            default=lambda: SHORT),
        # ROADMAP_v4 §171 (TD1). No config.yaml key, for §170's reason.
        Setting(
            name="tool_descriptions",
            help="full, or short: each tool's description cut to its first "
                 "paragraph and each parameter's to its first sentence, "
                 "approval, cost and where-it-runs notes kept (§171)",
            parse=_parse_choice(*TOOL_DESCRIPTION_CHOICES),
            valid=lambda value: value in TOOL_DESCRIPTION_CHOICES,
            default=lambda: FULL),
    )
}


def store_path() -> str:
    # Call time, like model_windows.store_path: tests redirect it and a
    # moved HOME is picked up without a restart.
    return os.path.expanduser("~/.config/venastine/model_profiles.json")


def _key(provider_name: str, model: str) -> str:
    # model_windows' separator and for the same reason: an OpenRouter id is
    # `vendor/model`, and a provider name never contains a pipe.
    return f"{provider_name}|{model}"


def _read_raw() -> dict:
    data = read_versioned(store_path(), STORE_VERSION,
                          "using config.yaml for every model.")
    profiles = data.get("profiles")
    return profiles if isinstance(profiles, dict) else {}


def cleaned(entry) -> dict:
    """The listed, valid keys of one stored profile.

    A key this build does not list, or a value its check refuses, is
    dropped here, on every read, which is what makes the list in SETTINGS
    a boundary rather than a convention (MP2). A dropped entry is logged
    once per read at debug level: the file is the user's and a key from a
    newer build is not an error.
    """
    if not isinstance(entry, dict):
        return {}
    kept = {}
    for name, value in entry.items():
        setting = SETTINGS.get(name)
        if setting is not None and setting.valid(value):
            kept[name] = value
        else:
            logger.debug("Ignored model profile entry %r.", name)
    return kept


def _write(profiles: dict, action: str) -> bool:
    path = store_path()
    try:
        write_json_atomic(path, {"version": STORE_VERSION,
                                 "profiles": profiles}, sort_keys=True)
    except OSError as exc:
        logger.warning("Could not %s the model profile in %s (%s).",
                       action, path, exc)
        return False
    return True


def profile_for(provider_name: Optional[str],
                model: Optional[str]) -> dict:
    """This pair's profile, listed keys only. {} when none is set."""
    if not provider_name or not model:
        return {}
    return cleaned(_read_raw().get(_key(provider_name, model)))


def value(provider_name: Optional[str], model: Optional[str],
          name: str):
    """What `name` is for this model: its profile's value, or config.yaml's.

    The one reader every caller goes through, so precedence is decided in
    one place (MP4). An unlisted name raises KeyError: that is a bug in
    the caller, not a setting the user forgot.
    """
    setting = SETTINGS[name]
    profile = profile_for(provider_name, model)
    return profile[name] if name in profile else setting.default()


def set_value(provider_name: str, model: str, name: str,
              text: str) -> tuple[bool, str]:
    """Parse and store one setting. (saved, message).

    Refuses an unlisted name before reading the file, so a typo or an
    attempt at a permission never reaches disk (MP2).
    """
    setting = SETTINGS.get(name)
    if setting is None:
        return False, (f"{name!r} is not a profile setting. A profile can "
                       f"set: {', '.join(SETTINGS)}.")
    try:
        parsed = setting.parse(text)
    except ValueError as exc:
        return False, f"{name} {exc}"
    profiles = _read_raw()
    key = _key(provider_name, model)
    entry = cleaned(profiles.get(key))
    entry[name] = parsed
    profiles[key] = entry
    if not _write(profiles, "save"):
        return False, "The profile could not be saved."
    return True, f"{name} = {_shown(parsed)} for {provider_name} | {model}."


def clear(provider_name: str, model: str,
          name: Optional[str] = None) -> str:
    """Drop one setting, or the whole profile. "removed", "absent" or
    "failed" -- model_windows.forget_window's three outcomes and reason."""
    if name is not None and name not in SETTINGS:
        return "absent"
    profiles = _read_raw()
    key = _key(provider_name, model)
    entry = cleaned(profiles.get(key))
    if name is None:
        if key not in profiles:
            return "absent"
        profiles.pop(key)
    else:
        if name not in entry:
            return "absent"
        entry.pop(name)
        if entry:
            profiles[key] = entry
        else:
            profiles.pop(key, None)
    return "removed" if _write(profiles, "clear") else "failed"


def _shown(value) -> str:
    if isinstance(value, bool):
        return "on" if value else "off"
    return f"{value:g}" if isinstance(value, float) else str(value)


def summary(profile: dict) -> str:
    """One line, `name=value, ...` in SETTINGS order, for a table row."""
    return ", ".join(f"{name}={_shown(profile[name])}"
                     for name in SETTINGS if name in profile)


def report(provider_name: str, model: str) -> str:
    """What /profile shows: every setting, where its value comes from."""
    profile = profile_for(provider_name, model)
    lines = [f"Profile for {provider_name} | {model}"
             + ("" if profile else " (none set; every value is config.yaml's)")
             + ":"]
    for name, setting in SETTINGS.items():
        source = "profile" if name in profile else "config.yaml"
        shown = _shown(profile[name] if name in profile else setting.default())
        lines.append(f"  {name} = {shown} ({source}): {setting.help}.")
    lines.append("Set one with /profile <setting> <value>, drop one with "
                 "/profile <setting> default, or all with /profile clear.")
    lines.append("/research --models shows how each setup has done on this "
                 "machine, with the profile its runs used.")
    return "\n".join(lines)
