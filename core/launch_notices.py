"""
core/launch_notices.py

Things a launch says ONCE per user and then never again (ROADMAP_v3 §123,
WD4). One so far: that the workspace is the folder the harness was launched
from, and that a subfolder made for the agent keeps its reach smaller.

WHY ONCE. The sentence is advice about a default, not a warning about a
state: once read, repeating it at every launch would teach the user to skip
the lines above the prompt, which is where the warnings that matter are
written. The posture badge is where a weakened setting stays visible; this
is not one.

WHERE IT IS KEPT. `~/.config/venastine/notices.json`, beside the other
user-tier state, resolved at call time so tests redirect it. Read with
`json_store.read_versioned`, which treats a missing, unreadable or
unknown-version file as empty: the worst a lost file costs is the sentence
once more. A write that fails is logged and the notice is still returned,
so it is shown now and again next time rather than never.
"""

from __future__ import annotations

import logging
import os
from datetime import UTC, datetime

import config
from json_store import read_versioned, write_json_atomic

logger = logging.getLogger(__name__)

STORE_VERSION = 1

#: The one notice so far. A name, so a later notice is a second key rather
#: than a second file.
WORKSPACE_IS_LAUNCH_FOLDER = "workspace-is-launch-folder"


def store_path() -> str:
    return os.path.expanduser("~/.config/venastine/notices.json")


def _shown() -> dict:
    data = read_versioned(store_path(), STORE_VERSION,
                          "launch notices may be shown again.")
    shown = data.get("shown")
    return shown if isinstance(shown, dict) else {}


def _record(name: str) -> None:
    shown = _shown()
    shown[name] = datetime.now(UTC).isoformat(timespec="seconds")
    try:
        write_json_atomic(store_path(), {"version": STORE_VERSION,
                                         "shown": shown}, sort_keys=True)
    except OSError as exc:
        logger.warning("Could not record a launch notice in %s (%s); it will "
                       "be shown again.", store_path(), exc)


def workspace_is_the_launch_folder() -> bool:
    """Whether the workspace in force is the shipped default, the launch
    folder: `workspace_dir` spelled `.` (or any spelling of it) and no
    AGENT_WORKSPACE naming another."""
    if "AGENT_WORKSPACE" in os.environ:
        return False
    return os.path.normpath(config.WORKSPACE_DIR) == "."


def workspace_notice() -> str | None:
    """The sentence about the default workspace, the first time it applies,
    and None every time after. Records it as shown."""
    if not workspace_is_the_launch_folder():
        return None
    if WORKSPACE_IS_LAUNCH_FOLDER in _shown():
        return None
    _record(WORKSPACE_IS_LAUNCH_FOLDER)
    return workspace_notice_text()


def workspace_notice_text() -> str:
    return (
        f"The workspace is the folder you launched from "
        f"({os.path.realpath(config.WORKSPACE_DIR)}). Once the file tools "
        f"or the shell are on, the agent can "
        f"change files anywhere in it without asking. A subfolder made for "
        f"the agent, such as ./workspace, is recommended: it keeps that "
        f"reach smaller, so a mistaken or hijacked agent can do less harm. "
        f"Set workspace_dir: ./workspace in config.yaml to use one. This "
        f"is shown once.")
