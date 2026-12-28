"""
core/setup.py

What the guided installer does, without a screen (ROADMAP_v4 §178): when it
opens by itself, where somebody left off, whether a key works, whether a
sandbox can run, and what an update brought that is worth a question.
`tui/setup_screens.py` draws it.

IT NEVER STOPS A LAUNCH (GI5). `opens_by_itself` answers None over anything it
cannot read, and every probe here answers with a sentence instead of raising.
"""

from __future__ import annotations

import logging
import os
import platform
from datetime import UTC, datetime
from typing import NamedTuple, Optional

import config_catalog
import config_schema
import config_update
from json_store import read_versioned, write_json_atomic
from security import hosted

logger = logging.getLogger(__name__)

STATE_VERSION = 1

#: What `opens_by_itself` and `--setup` ask the app to open on.
FIRST, UPDATE, ASKED = "first", "update", "asked"

#: Every install step is done with, however it ended.
FINISHED = "finished"


# ---- Where somebody left off (GI20) ------------------------------------------

def state_path() -> str:
    return os.path.expanduser("~/.config/venastine/setup.json")


def _state() -> dict:
    return read_versioned(state_path(), STATE_VERSION,
                          "the setup may be offered again.")


def steps_done() -> set:
    done = _state().get("done")
    return set(done) if isinstance(done, dict) else set()


def record(step: str) -> None:
    """Note that *step* is done. A file that cannot be written costs one more
    offer of the setup, so it is logged and nothing else."""
    done = _state().get("done")
    done = dict(done) if isinstance(done, dict) else {}
    done[step] = datetime.now(UTC).isoformat(timespec="seconds")
    try:
        write_json_atomic(state_path(), {"version": STATE_VERSION,
                                         "done": done}, sort_keys=True)
    except OSError as exc:
        logger.warning("Could not record the setup's progress in %s (%s).",
                       state_path(), exc)


# ---- When it opens (GI1 to GI4) ----------------------------------------------

def provider_is_set_up() -> bool:
    """Whether some provider could answer: one with a key or a sign-in, or an
    endpoint of the person's own that needs none, which is what a plain
    `http://` address is."""
    import credentials
    from core import connect

    return bool(connect.connected_providers()) or any(
        str(entry.get("API_URL") or "").startswith("http://")
        for entry in credentials.load_provider_data().values())


def opens_by_itself(terminal: bool) -> Optional[str]:
    """What a TUI launch opens on: FIRST, UPDATE, or None for the app.
    *terminal* is whether somebody can see it and answer.

    Never raises: a setup that cannot tell is a setup that stays closed.
    """
    try:
        if hosted.is_hosted() or config_update.is_checkout():
            return None
        if not terminal:
            return None
        import credentials

        if credentials.store_problem():
            return None                 # its keys are there and locked
        done = steps_done()
        if FINISHED not in done and (done or not provider_is_set_up()):
            return FIRST
        return UPDATE if whats_new() else None
    except Exception:                   # noqa: BLE001 -- GI5
        logger.exception("Could not tell whether to open the setup")
        return None


def plain_launch_line() -> str:
    """What the line-based CLI says in place of the setup, or "".

    It has no screens to show one on, so it says so while no provider is set
    up. It records nothing: a `--tui` launch after it opens the setup as a
    first launch does. Never raises, for `opens_by_itself`'s reason.
    """
    try:
        import credentials

        if (hosted.is_shared() or credentials.store_problem()
                or provider_is_set_up()):
            return ""
    except Exception:                   # noqa: BLE001 -- GI5
        logger.exception("Could not tell whether a provider is set up")
        return ""
    return ("The guided setup needs the full-screen interface, so it does not "
            "open here. Run venastine --setup to connect a model.")


# ---- What an update brought (GI3) --------------------------------------------

class New(NamedTuple):
    """One setting an update added, or gave another default."""

    name: str
    before: object
    after: object
    added: bool
    security: bool


def whats_new() -> list:
    """The everyday and the security settings that the last update added, or
    whose default moved under somebody who was using it."""
    changes = config_update.last_changes()
    if not changes:
        return []
    now = config_update.leaves(config_schema.read_document())
    rows = [New(name, None, now.get(name), True, _is_security(name))
            for name in changes["added"]]
    rows += [New(name, before, after, False, _is_security(name))
             for name, before, after in changes["defaults"]]
    return [row for row in rows if row.name in now and (
        row.security or config_catalog.SETTINGS[
            row.name.partition(".")[0]].level == config_catalog.EVERYDAY)]


def _is_security(name: str) -> bool:
    return name.partition(".")[0] in config_schema.HARNESS_AUTHORITY_KEYS


# ---- Does the key work, and which models are there (GI14) --------------------

#: Providers that list their models to anybody, so that a list says nothing
#: about the key.
LISTS_WITHOUT_A_KEY = frozenset({
    "OPENROUTER", "HUGGINGFACE", "MODELSCOPE", "MODELSCOPE_CN"})
#: ... and the ones that have no list to ask for.
NO_LIST = frozenset({"CHATGPT"})


class KeyCheck(NamedTuple):
    #: True, False, or None when nothing could be told.
    works: Optional[bool]
    says: str
    models: tuple = ()


def check_key(provider: str) -> KeyCheck:
    """Ask *provider* for its list of models, which costs nothing.

    Called from a worker: it waits for the network. Never raises, and never
    repeats what a provider answered, which can hold a part of the key.
    """
    if provider in NO_LIST:
        return KeyCheck(None, f"{provider} has no list of models to ask for, "
                              f"so this could not be checked.")
    from core import client as model_client

    try:
        models = tuple(_model_names(
            model_client.api_initialization(provider)))
    except Exception as exc:            # noqa: BLE001 -- any SDK's own
        status = getattr(exc, "status_code", None) or getattr(
            exc, "code", None)
        logger.info("Listing %s's models failed: %s (%s)", provider,
                    type(exc).__name__, status)
        # Google answers 400 for a key that is not one.
        if status in (401, 403) or (provider == "GOOGLE" and status == 400):
            return KeyCheck(False, f"{provider} refused the key.")
        return KeyCheck(None, f"Could not check the key: {provider} did not "
                              f"answer with a list of models"
                              + (f" (HTTP {status})." if isinstance(status, int)
                                 else "."))
    if provider in LISTS_WITHOUT_A_KEY:
        return KeyCheck(None, f"{provider} lists its models without a key, so "
                              f"the key could not be checked.", models)
    return KeyCheck(True, f"{provider} accepted the key.", models)


#: More than any provider lists, so a server that never ends its list cannot
#: hold the worker.
MOST_MODELS = 5000


def _model_names(client) -> list:
    names = []
    for model in client.models.list():
        name = getattr(model, "id", None) or getattr(model, "name", None)
        if isinstance(name, str) and name:
            names.append(name.removeprefix("models/"))
        if len(names) >= MOST_MODELS:
            break
    return sorted(dict.fromkeys(names))


# ---- Can a sandbox run here (GI15) -------------------------------------------

def check_sandbox() -> tuple[bool, str]:
    """`(whether one runs, what to say)`: Docker, then Podman, then WSL on
    Windows. Called from a worker, since a stopped daemon takes seconds."""
    from security import sandbox

    name, reason, _refused = sandbox.runtime_status()
    if name:
        pretty = "Docker" if name == sandbox.DOCKER else "Podman"
        return True, (f"{pretty} answers, so shell commands can run in a "
                      f"container.")
    says = [f"No container program can run the sandbox: {reason}.",
            "Shell commands stay off until one can. Install Docker or Podman, "
            "start it, and launch the harness again."]
    if platform.system() == "Windows":
        distro = sandbox.wsl_installed()
        if distro:
            says.append(f"WSL has {distro}. Commands can run there, but it is "
                        f"not a sandbox: they reach your files. wsl_commands "
                        f"turns it on.")
    return False, "\n".join(says)
