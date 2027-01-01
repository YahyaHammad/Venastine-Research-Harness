"""
core/plugin_credentials.py

ROADMAP_v4 §166 (PN56). The keys a plugin's contacts sign in with. The plugin
declares a name and what it is; you give the value with `/plugin key`; it is
kept in the encrypted secrets store (security/secrets.py) beside your SSH
targets' and handed to the code that uses it.

WHERE A VALUE GOES, AND WHERE IT DOES NOT. A plugin's own tool gets the keys
of the contacts that list it, with each call, on the runner's pipe. An MCP
server gets them once, when it starts, in the environment variables its
mcp.json names. Neither puts one in an argument list, in a file or in a
container's configuration, and the store redacts its values from every result
while it is open, as it does for SSH.

WHAT THIS DOES NOT PROMISE. The code that is given a key can send it to
whatever it can reach. That is the hosts you granted and nothing else (PN61),
but where nothing holds it to them, which the prompts say.

A NAME IS NOT A KEY. `<plugin>/credentials.json` keeps the names of the keys
you gave, so a call opens the store only when there is something in it to
fetch, and another plugin that takes this one's name starts with none.
"""

import logging
import threading
from collections.abc import Callable
from typing import Optional

from core import plugin_store
from security import secrets

logger = logging.getLogger(__name__)

#: (title, body) -> what was typed at a masked prompt, or None.
Ask = Callable[[str, str], Optional[str]]

#: Held across the prompt, so two calls arriving at once put one question.
_opening = threading.Lock()

#: Plugins whose question was dismissed this session. One that can do without
#: its key does, rather than ask again at every call.
_dismissed: set = set()


class Refused(Exception):
    """A key that cannot be had, with the sentence that says why."""


def _names(credentials) -> str:
    return ", ".join(c.name for c in credentials)


def missing_reason(record, credentials) -> str:
    first = credentials[0]
    return (f"it needs {_names(credentials)}, which has not been given. "
            f"/plugin key {record.id} {first.name} asks for it")


def collect(record, credentials, ask: Optional[Ask]) -> dict:
    """{name: value} for the `credentials` you gave this plugin, opening the
    secrets store if it is locked. One that is not required and cannot be had
    is left out. Refused otherwise."""
    if not credentials:
        return {}
    origin = plugin_store.origin(record)
    stored = plugin_store.stored_credentials(record.name, record.id,
                                             origin=origin)
    missing = [c for c in credentials if c.required and c.name not in stored]
    if missing:
        raise Refused(missing_reason(record, missing))
    held = [c for c in credentials if c.name in stored]
    if not held:
        return {}
    required = any(c.required for c in held)
    if not required and record.name in _dismissed:
        ask = None
    why = _open(record, held, ask)
    if why:
        if required:
            raise Refused(why)
        return {}
    found, gone = {}, []
    try:
        for credential in held:
            secret = secrets.get(
                plugin_store.secret_name(record.id, credential.name))
            if secret is None:
                gone.append(credential)
            else:
                found[credential.name] = secret.reveal().decode("utf-8")
    except secrets.SecretsError as exc:
        raise Refused(f"the secrets store closed before its keys were read "
                      f"({exc})") from None
    if gone:
        # Deleted with /secrets since: the names here follow the store.
        plugin_store.set_stored_credentials(
            record.name, record.id, stored - {c.name for c in gone},
            origin=origin)
        needed = [c for c in gone if c.required]
        if needed:
            raise Refused(missing_reason(record, needed))
    return found


def _open(record, held, ask: Optional[Ask]) -> Optional[str]:
    """Open the store for a call that needs `held`, or why it is not open."""
    with _opening:
        if secrets.is_unlocked():
            return None
        if not secrets.exists():
            return missing_reason(record, held)
        if ask is None:
            return (f"it needs {_names(held)} from the secrets store, which "
                    f"is locked, and nobody is here to type the master "
                    f"passphrase")
        answer = ask(
            f"Unlock the secrets store for the plugin {record.id}",
            f"One of its tools is about to run and uses {_names(held)}. Type "
            f"the master passphrase to open the store for this session, or "
            f"dismiss this to keep it shut.\n\nStored at "
            f"{secrets.store_path()}.")
        if not answer:
            _dismissed.add(record.name)
            return (f"it needs {_names(held)} from the secrets store, and the "
                    f"master passphrase was not given")
        try:
            secrets.unlock(answer)
        except secrets.WrongPassphrase:
            return "that master passphrase did not open the secrets store"
        except secrets.SecretsError as exc:
            return f"the secrets store could not be opened ({exc})"
        finally:
            del answer  # the passphrase is not held past the unlock
        return None


# ---- /plugin key -----------------------------------------------------------

def give(record, credential, ask: Ask) -> str:
    """Ask for one key and keep it, making the store if there is none. What
    to tell the person. Refused when nothing was kept."""
    if not secrets.exists():
        first = ask("Choose a master passphrase",
                    "It encrypts the secrets store, where plugin keys and SSH "
                    "passwords are kept. There is no recovery: if you forget "
                    "it, delete the file and start again.")
        if not first:
            raise Refused("No passphrase was chosen, so nothing was kept.")
        _tried(lambda: secrets.create(first))
    elif not secrets.is_unlocked():
        answer = ask("Unlock the secrets store",
                     f"Stored at {secrets.store_path()}.")
        if not answer:
            raise Refused("The secrets store stayed locked, so nothing was "
                          "kept.")
        _tried(lambda: secrets.unlock(answer))
    value = ask(f"{credential.name} for the plugin {record.id}",
                credential.description)
    if not value:
        raise Refused("Nothing was entered, so nothing changed.")
    _tried(lambda: secrets.put(
        plugin_store.secret_name(record.id, credential.name), value))
    _mark(record, credential.name, True)
    return (f"Kept {credential.name} for {record.id} in the secrets store. "
            f"/plugin key {record.id} {credential.name} --forget removes it.")


def forget(record, name: str, ask: Ask) -> str:
    if secrets.exists():
        if not secrets.is_unlocked():
            answer = ask("Unlock the secrets store",
                         f"To remove {name} from it. Stored at "
                         f"{secrets.store_path()}.")
            if not answer:
                raise Refused("The secrets store stayed locked, so nothing "
                              "was removed.")
            _tried(lambda: secrets.unlock(answer))
        _tried(lambda: secrets.delete(
            plugin_store.secret_name(record.id, name)))
    _mark(record, name, False)
    return f"Removed {name} of {record.id} from the secrets store."


def _tried(action) -> None:
    try:
        action()
    except secrets.WrongPassphrase:
        raise Refused("That master passphrase did not open the secrets "
                      "store.") from None
    except secrets.StoreUnreadable as exc:
        raise Refused(f"{exc}. {secrets.recovery_hint()}") from None
    except (secrets.SecretsError, OSError) as exc:
        raise Refused(f"The secrets store could not be changed: "
                      f"{exc}.") from None


def _mark(record, name: str, kept: bool) -> None:
    origin = plugin_store.origin(record)
    stored = plugin_store.stored_credentials(record.name, record.id,
                                             origin=origin)
    plugin_store.set_stored_credentials(
        record.name, record.id, stored | {name} if kept else stored - {name},
        origin=origin)


def purge(record, names) -> list:
    """Remove `names` after an uninstall with --purge. Returns the entries
    still in a locked store, for the person to remove: an uninstall is no
    place to ask for a passphrase."""
    left = []
    for name in sorted(names):
        entry = plugin_store.secret_name(record.id, name)
        try:
            secrets.delete(entry)
        except (secrets.SecretsError, OSError):
            left.append(entry)
    return left
