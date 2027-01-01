"""
core/presets.py

ROADMAP_v3 §141 (CP7, CP8). What a launch says about its preset, and what a
failed command says about a hardening flag.

WHAT IS NOT HERE. The presets themselves -- their names, the keys they cover
and every value -- are `config_schema`'s, because `config_update` reads them
at merge time and they are values of that file's keys. Writing one is
`config_edit.propose`'s, behind `/config`'s confirmation or `--preset`.
Applying one to the launch that wrote it is `main.py`'s. This module only
SAYS things, from the state `config_schema.preset_state` works out and the
posture the launch froze.

WHY A FAILED COMMAND IS TOLD, AND NOT REFUSED (CP8, the owner's answer).
Hardened turns on protections that were measured to break an ordinary
workflow, and which workflow breaks is a property of the project that no
launch-time check can read. So nothing is refused: when a command fails, its
output carries the signature of one of those protections, and that
protection is on, the result says which key it is, whether a preset set it,
and how to relax it. A signature is a matched phrase, so the line says
"may".
"""

from __future__ import annotations

from typing import Optional

import config_schema
from security import posture, sandbox


def _hardened_says() -> str:
    """What hardened is known to break (CP7). The figures come from the
    preset, never a copy of them."""
    values = config_schema.PRESETS["hardened"]
    return (
        "every shell command asks first; write and edit stay off until you "
        "set them, and `ask` keeps a question before each one; "
        "container commands run as you rather than root, with no "
        "capabilities and the image read-only, so chown, changing a file an "
        "earlier root command made, and installing into the image fail (a "
        "venv in the workspace or /tmp works); a command is stopped once it "
        f"has used {values['shell_max_disk_growth_mb']:,} MB of disk, and "
        f"no file it writes may pass {values['shell_max_file_mb']:,} MB; "
        "a file path a link leads out of the workspace is refused, and every "
        "file prompt about a path outside it carries a warning; and a write "
        "or an edit to a file git runs at a commit is refused")


_SAYS = {
    "default": ("the shipped settings, with read, write, edit and shell off "
                "until you turn them on. --preset hardened or --preset "
                "permissive switches"),
    "permissive": ("read, write, edit, view_image and shell are on, with "
                   "background, monitor and interactive shells; a command "
                   "the container confines without network runs without "
                   "asking, code the agent wrote included; the agent may "
                   "write .git. The host fallback stays off"),
}


def state() -> config_schema.PresetState:
    """The preset state of the config this process runs."""
    return config_schema.preset_state(config_schema.current())


def launch_line(current: Optional[config_schema.PresetState] = None) -> str:
    """The `[preset]` line every launch carries (CP7)."""
    current = current or state()
    if current.differs:
        return (f"[preset] {current.describe()}. config.yaml is run as it "
                f"stands; --preset {current.base} puts every one of those "
                f"keys back.")
    says = (_hardened_says() if current.base == "hardened"
            else _SAYS[current.base])
    return f"[preset] {current.base}: {says}."


def badge_lines(current: Optional[config_schema.PresetState] = None) -> list:
    """The sidebar's lines, and none for the shipped default (CP7).

    Nothing for `default`, for the posture badge's reason: the shipped state
    needs nothing said, and a row spent saying it is a row the sidebar does
    not have. Short, because the sidebar is twenty columns.
    """
    current = current or state()
    if current.differs:
        return [f"preset: {config_schema.CUSTOM}", f"  from {current.base}"]
    if current.base == "default":
        return []
    return [f"preset: {current.base}"]


# ---------------------------------------------------------------------------
# ---- A failed command, and the protection that may explain it (CP8) -------
# ---------------------------------------------------------------------------

#: `(key, phrases, where, what it does)`. A phrase is matched in the
#: lowercased output; `where` is the `ran_on` values the protection reaches.
#: The order is the order the lines are added in.
_SIGNATURES = (
    ("sandbox_read_only_root", ("read-only file system",), ("container",),
     "the container's own files are read-only, so installing into the "
     "image and writing the home folder fail; write in the workspace or "
     "/tmp instead -- a venv there works"),
    ("sandbox_run_as_user", ("permission denied",), ("container",),
     "commands run as you rather than root, so a file an earlier root "
     "command made, the home folder and the image's site-packages are not "
     "writable"),
    ("sandbox_drop_capabilities", ("operation not permitted",),
     ("container",),
     "root in the container has no capabilities, so chown fails, and on a "
     "Linux host so does changing a file you own"),
    ("shell_max_file_mb", ("file size limit exceeded",),
     ("container", "host"),
     "no file a command writes may grow past {value:,} MB"),
    ("shell_max_disk_growth_mb", ("shell_max_disk_growth_mb",),
     ("container", "host", "wsl"),
     "a command is stopped once it has used {value:,} MB of disk"),
)

#: The value that turns each one off, for the sentence that says how.
_RELAXED = {
    "sandbox_read_only_root": "false",
    "sandbox_run_as_user": "false",
    "sandbox_drop_capabilities": "false",
    "shell_max_file_mb": "0",
    "shell_max_disk_growth_mb": "0",
}


def _value(key: str):
    """The key's value in the frozen posture, which is what the command ran
    under -- never `config`, which a launch could have moved since."""
    current = posture.current()
    hardening, bounds = current.container_hardening, current.disk_bounds
    return {
        "sandbox_read_only_root": hardening.read_only_root,
        "sandbox_run_as_user": hardening.run_as_user,
        "sandbox_drop_capabilities": hardening.drop_capabilities,
        "shell_max_file_mb": bounds.max_file_mb,
        "shell_max_disk_growth_mb": bounds.max_growth_mb,
    }[key]


def _set_by(key: str, value) -> str:
    """` (the hardened preset sets it)`, when the base preset holds this
    value for the key and the shipped default does not."""
    current = state()
    if (config_schema.PRESETS[current.base].get(key) == value
            and config_schema.PRESETS["default"].get(key) != value):
        verb = "set" if current.differs else "sets"
        return f" (the {current.base} preset {verb} it)"
    return ""


def failure_hints(output: str, ran_on: str) -> list:
    """The lines a FAILED command's result gains: one per protection that is
    on, can reach where the command ran, and whose phrase is in its output.
    The caller decides that the command failed."""
    if not output:
        return []
    text = output.lower()
    hints = []
    for key, phrases, where, does in _SIGNATURES:
        if ran_on not in where:
            continue
        if (key == "shell_max_file_mb" and ran_on == "host"
                and sandbox.fallback_limits_disabled_reason() is not None):
            continue
        if not any(phrase in text for phrase in phrases):
            continue
        value = _value(key)
        if not value:
            continue
        shown = "on" if value is True else f"{value:,}"
        relaxed = _RELAXED[key]
        hints.append(
            f"Hardening may explain this: {key} is {shown}"
            f"{_set_by(key, value)}, so {does.format(value=value)}. To relax "
            f"it, set {key}: {relaxed} in config.yaml (in the TUI, /config "
            f"{key} {relaxed}) and relaunch.")
    return hints


def note_failure(result: dict) -> dict:
    """A one-shot command's result, with the hints as the last lines of its
    stderr when it failed (CP8). An error result, which ran nothing, and a
    success are returned as they came."""
    if not isinstance(result, dict) or "error" in result:
        return result
    if result.get("return_code") in (0, None):
        return result
    output = f"{result.get('stdout') or ''}\n{result.get('stderr') or ''}"
    hints = failure_hints(output, str(result.get("ran_on") or ""))
    if hints:
        stderr = result.get("stderr") or ""
        result["stderr"] = (stderr + ("\n" if stderr else "")
                            + "\n".join(hints))
    return result
