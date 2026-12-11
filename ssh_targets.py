"""
ssh_targets.py

ROADMAP_v3 §149 (ST2, ST3, ST8, ST9, ST12-ST15, ST18, ST22, ST23). The SSH
backend's saved targets: where a command with `backend: "ssh"` goes, kept as
named records in `~/.config/venastine/ssh_targets.json`, one of them active.

WHAT A TARGET IS (ST2). A name, a host, a user, a port, an optional key file,
the remote folder every command starts in, the pinned host-key line, and which
of the target's three secrets the secrets store holds -- never a secret
itself. The values live in `security/secrets.py`'s store under the master
passphrase, named after the TARGET (`ssh.<target>.key_passphrase`, `.login`,
`.sudo`; ST3, amending SS58), so two users of one host never share an entry.
The file holds nothing secret, so it is plain JSON, readable without a
passphrase, and a list of targets costs no unlock.

WHO WRITES IT. A person, through the TUI's `/ssh` and the CLI's `--ssh` (a
later batch of §149), whose save rules are `form_problem`'s; and the launch that
imports the retired `ssh_*` keys of `config.yaml` (ST9).
Never the agent: it asks for `backend: "ssh"` and gets the active target, and
`~/.config/venastine` is a critical path, so neither the container nor the
file tools reach this file.

WHEN A CHANGE APPLIES (ST12, the owner's choice). The backend reads the active
target at the first SSH command and again only after THIS process changes the
store, which is what `on_change` is for. A change made by another process -- a
second launch, an approved command on WSL -- applies at the next launch, as a
`config.yaml` edit does. Read before every command instead, a rewrite landing
between an approval that named one machine and the run could send that command
to another.

WHAT A READ REFUSES. A file this build cannot read -- not JSON, not an object,
another version -- is reported and never written over: every write refuses
until the file is fixed or removed, because overwriting it would lose targets a
person saved. One record that does not validate is reported by name and kept as
it is on disk, and every other record still works.

`AGENT_SSH_TARGETS_FILE` names another file, resolved at call time like
`AGENT_SECRETS_FILE`: the seam for tests and a hosted image.
"""

from __future__ import annotations

import base64
import binascii
import copy
import dataclasses
import hashlib
import hmac
import json
import logging
import os
import re
import unicodedata
from collections.abc import Callable
from typing import Any, Optional

from json_store import read_regular_text, write_json_atomic
from security import protected_paths

logger = logging.getLogger(__name__)

STORE_VERSION = 1

#: The three secrets a target can hold (ST4), in the order a form shows them.
#: Each is an entry `ssh.<target>.<suffix>` in the secrets store.
SECRET_SUFFIXES = ("key_passphrase", "login", "sudo")

DEFAULT_PORT = 22

#: Longest name, host or user accepted. A DNS name is at most 253
#: characters; this leaves room for an IPv6 literal with a zone.
MAX_TOKEN_LENGTH = 255

#: The variable that names another file (ST2).
FILE_VARIABLE = "AGENT_SSH_TARGETS_FILE"


class TargetsError(Exception):
    """A change to the store that was refused, with the sentence why."""


@dataclasses.dataclass(frozen=True)
class Target:
    """One saved SSH target (ST2).

    `stored` says, per secret, whether the secrets store holds it: True,
    False, or None for "not yet checked" (ST13). None is what a target
    imported while the store was locked records, and a record written by hand
    without the field reads as None too: the reading that asks rather than
    the one that guesses.
    """

    name: str
    host: str
    user: str = ""
    port: int = DEFAULT_PORT
    identity_file: str = ""
    remote_workspace: str = ""
    host_key: str = ""
    stored: tuple = (None, None, None)

    @property
    def address(self) -> str:
        """`user@host`, or the host alone when no user is set."""
        return f"{self.user}@{self.host}" if self.user else self.host

    def holds(self, suffix: str) -> Optional[bool]:
        """Whether the secrets store holds this target's *suffix* secret."""
        return self.stored[SECRET_SUFFIXES.index(suffix)]

    @property
    def connection(self) -> Target:
        """This target with its secret flags blanked: what says WHERE a
        command goes and as WHOM (ST18). A change to the active target that
        leaves this equal is not a switch -- correcting the flags after an
        unlock must not forget a quarantined password."""
        return dataclasses.replace(self, stored=(None, None, None))

    def to_record(self) -> dict:
        """The JSON object this target is written as, without its name."""
        return {
            "host": self.host,
            "user": self.user,
            "port": self.port,
            "identity_file": self.identity_file,
            "remote_workspace": self.remote_workspace,
            "host_key": self.host_key,
            "stored": dict(zip(SECRET_SUFFIXES, self.stored)),
        }


def secret_name(target_name: str, suffix: str) -> str:
    """The secrets-store entry for one of a target's secrets (ST3)."""
    if suffix not in SECRET_SUFFIXES:
        raise ValueError(f"an SSH target has no secret called {suffix!r}")
    return f"ssh.{target_name}.{suffix}"


@dataclasses.dataclass(frozen=True)
class Store:
    """What `load()` found.

    `targets` are the records that validate, in name order. `problems` maps
    the name of every record that does not to the sentence saying why.
    `unreadable` is set when the file itself could not be read, and then
    nothing else is: a store in that state is reported and never written.
    `raw` is the document as read, kept so a write changes only what it
    means to and a record this build cannot read survives it.
    """

    path: str
    active: Optional[str] = None
    targets: tuple = ()
    problems: dict = dataclasses.field(default_factory=dict)
    unreadable: str = ""
    raw: dict = dataclasses.field(default_factory=dict)

    def get(self, name: str) -> Optional[Target]:
        return next((t for t in self.targets if t.name == name), None)

    @property
    def names(self) -> list:
        """Every saved name, readable or not, sorted."""
        return sorted({t.name for t in self.targets} | set(self.problems))

    @property
    def empty(self) -> bool:
        return not self.targets and not self.problems


def store_path() -> str:
    """`~/.config/venastine/ssh_targets.json`, resolved at CALL time, or the
    file `AGENT_SSH_TARGETS_FILE` names."""
    override = os.environ.get(FILE_VARIABLE, "")
    if override:
        return override
    return os.path.join(protected_paths.user_config_dir(), "ssh_targets.json")


# ---------------------------------------------------------------------------
# ---- Validation -------------------------------------------------------------
# ---------------------------------------------------------------------------

def _has_control(text: str, *, allow_newline: bool = False) -> bool:
    for ch in text:
        if allow_newline and ch in "\n\r":
            continue
        if unicodedata.category(ch) in ("Cc", "Cf", "Zl", "Zp"):
            return True
    return False


def _token_problem(field: str, value: Any, *, required: bool,
                   at_sign: bool = True) -> str:
    """Why *value* cannot be a name, host or user, or "".

    No whitespace, no control or format characters, and no leading `-`. The
    last is what keeps a user or host from being read by `ssh` as an
    OPTION: the target is one argv element, and `-oProxyCommand=...` there
    would run a command on this machine before any connection was made.
    """
    if not isinstance(value, str):
        return f"its {field} is not text"
    if not value:
        return f"it has no {field}" if required else ""
    if len(value) > MAX_TOKEN_LENGTH:
        return f"its {field} is longer than {MAX_TOKEN_LENGTH} characters"
    if any(ch.isspace() for ch in value) or _has_control(value):
        return f"its {field} contains a space or a control character"
    if value.startswith("-"):
        return (f"its {field} starts with `-`, which ssh would read as an "
                f"option rather than a {field}")
    if not at_sign and "@" in value:
        return f"its {field} contains `@`"
    return ""


def _text_problem(field: str, value: Any, *, allow_newline: bool = False) -> str:
    if not isinstance(value, str):
        return f"its {field} is not text"
    if _has_control(value, allow_newline=allow_newline):
        return f"its {field} contains a control character"
    return ""


def name_problem(name: Any) -> str:
    """Why *name* cannot name a target, or "". A name is also part of three
    secret names, so it follows the host's rules: a host is always a valid
    name, which is what lets ST9's import name a target after its host."""
    return _token_problem("name", name, required=True)


def _parse_stored(value: Any) -> tuple:
    if value is None:
        return (None, None, None)
    if not isinstance(value, dict):
        raise TargetsError("its `stored` is not an object")
    out = []
    for suffix in SECRET_SUFFIXES:
        flag = value.get(suffix)
        if flag is not None and not isinstance(flag, bool):
            raise TargetsError(f"its `stored.{suffix}` is not true, false "
                               f"or null")
        out.append(flag)
    return tuple(out)


def target_from_record(name: Any, record: Any) -> Target:
    """A validated `Target`, or `TargetsError` with the sentence why."""
    problem = name_problem(name)
    if problem:
        raise TargetsError(problem)
    if not isinstance(record, dict):
        raise TargetsError("it is not an object")
    host = record.get("host", "")
    problem = (_token_problem("host", host, required=True, at_sign=False)
               or _token_problem("user", record.get("user", ""),
                                 required=False))
    if problem:
        raise TargetsError(problem)
    port = record.get("port", DEFAULT_PORT)
    # `bool` is an `int` in Python, and `true` is not a port: the reason
    # config_schema's `Port` is strict (#213).
    if isinstance(port, bool) or not isinstance(port, int) \
            or not 1 <= port <= 65535:
        raise TargetsError("its port is not a whole number from 1 to 65535")
    for field in ("identity_file", "remote_workspace"):
        problem = _text_problem(field.replace("_", " "), record.get(field, ""))
        if problem:
            raise TargetsError(problem)
    problem = _text_problem("host key", record.get("host_key", ""),
                            allow_newline=True)
    if problem:
        raise TargetsError(problem)
    return Target(
        name=name,
        host=host,
        user=record.get("user", ""),
        port=port,
        identity_file=record.get("identity_file", ""),
        remote_workspace=record.get("remote_workspace", ""),
        host_key=record.get("host_key", ""),
        stored=_parse_stored(record.get("stored")),
    )


def validate(target: Target) -> str:
    """Why *target* cannot be saved, or ""."""
    try:
        target_from_record(target.name, target.to_record())
    except TargetsError as exc:
        return str(exc)
    return ""


def _host_key_entries(text: str) -> list:
    """`(hosts, type, key bytes)` for each key line of *text*, the format
    `ssh-keyscan` prints and `known_hosts` holds; `#` lines are skipped, as
    the backend skips them. `TargetsError` names the first line that is not
    one."""
    entries = []
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        fields = line.split()
        if fields[0].startswith("@"):
            raise TargetsError(
                f"its host key line starts with {fields[0]}, a marker this "
                f"harness does not read")
        if len(fields) < 3:
            raise TargetsError(
                "its host key line is not `host type key`, the line "
                "`ssh-keyscan` prints")
        hosts, kind, encoded = fields[:3]
        try:
            blob = base64.b64decode(encoded, validate=True)
        except (binascii.Error, ValueError):
            raise TargetsError(f"its {kind} host key is not base64") from None
        # The key's bytes begin with its own type, length-prefixed: a line
        # whose two disagree was cut or pasted from two places.
        length = int.from_bytes(blob[:4], "big") if len(blob) >= 4 else -1
        if blob[4:4 + length] != kind.encode("ascii", "replace"):
            raise TargetsError(f"its {kind} host key is not a {kind} key")
        entries.append((hosts, kind, blob))
    return entries


def _hashed_host_matches(entry: str, name: str) -> bool:
    """A `known_hosts` hashed name, `|1|salt|hash`: HMAC-SHA1 of the name
    under the salt."""
    parts = entry.split("|")
    if len(parts) != 4 or parts[1] != "1":
        return False
    try:
        salt = base64.b64decode(parts[2], validate=True)
        wanted = base64.b64decode(parts[3], validate=True)
    except (binascii.Error, ValueError):
        return False
    got = hmac.new(salt, name.encode("utf-8"), hashlib.sha1).digest()
    return hmac.compare_digest(got, wanted)


def _hosts_name(hosts: str, host: str, port: int) -> bool:
    """Whether a key line's host field matches the name `ssh` looks the key
    up by: the host, or `[host]:port` off port 22."""
    name = (host if port == DEFAULT_PORT else f"[{host}]:{port}").lower()
    for pattern in hosts.split(","):
        if pattern.startswith("!"):
            continue
        if pattern.startswith("|"):
            if _hashed_host_matches(pattern, name):
                return True
        elif _wildcard_matches(name, pattern.lower()):
            return True
    return False


def _wildcard_matches(name: str, pattern: str) -> bool:
    """`known_hosts`' patterns: `*` and `?` are the only wildcards. Not
    `fnmatch`, which reads the brackets of `[host]:2222` as a character
    class and would never match the name they spell."""
    regex = "".join(".*" if ch == "*" else "." if ch == "?" else re.escape(ch)
                    for ch in pattern)
    return re.fullmatch(regex, name) is not None


def host_key_problem(text: str, host: str, port: int) -> str:
    """Why *text* cannot be the pinned host key of *host* on *port*, or "".
    Empty text is no problem here: a target may be saved before its key is
    pinned, and the backend refuses until it is (ST22)."""
    if not text.strip():
        return ""
    try:
        entries = _host_key_entries(text)
    except TargetsError as exc:
        return str(exc)
    if not entries:
        return "its host key has comment lines and no key line"
    keyscan = (f"ssh-keyscan {host}" if port == DEFAULT_PORT
               else f"ssh-keyscan -p {port} {host}")
    for hosts, _kind, _blob in entries:
        if not _hosts_name(hosts, host, port):
            return (f"its host key line is for {hosts}, and ssh looks this "
                    f"target's key up as "
                    f"{host if port == DEFAULT_PORT else f'[{host}]:{port}'}: "
                    f"paste what `{keyscan}` prints")
    return ""


def host_key_fingerprints(text: str) -> list:
    """`type SHA256:...` for each key line, the hash `ssh-keygen -lf` prints
    for the same key; empty for text that does not parse."""
    try:
        entries = _host_key_entries(text)
    except TargetsError:
        return []
    return [f"{kind} SHA256:"
            f"{base64.b64encode(hashlib.sha256(blob).digest()).decode().rstrip('=')}"
            for _hosts, kind, blob in entries]


def form_problem(target: Target) -> str:
    """Why `/ssh` cannot save *target*, or "" -- a whole sentence, shown
    under the form while it is still open (ST22, ST23).

    The host, the user and the remote folder are required, the host key is
    not: it can be pinned later, and the backend refuses until it is. The
    folder is an absolute path because the backend quotes it (SS51), so a
    `~` there would never be expanded. A key file is checked on THIS
    machine, where `ssh` reads it.
    """
    problem = name_problem(target.name)
    if problem:
        return f"The target cannot be saved: {problem}."
    if not target.host:
        return "A target needs a host."
    if not target.user:
        return "A target needs the user to log in as."
    if not target.remote_workspace:
        return ("A target needs a remote folder: the absolute path on the "
                "remote host that every command starts in.")
    problem = validate(target)
    if problem:
        return f"The target cannot be saved: {problem}."
    if not target.remote_workspace.startswith("/"):
        return ("The remote folder must be an absolute path starting with "
                "`/`: it is quoted when sent, so `~` would not be expanded.")
    if target.identity_file and not os.path.isfile(
            os.path.expanduser(target.identity_file)):
        return (f"The key file {target.identity_file} is not a file on this "
                f"machine. Leave it empty to offer ssh's default keys and "
                f"the agent's.")
    problem = host_key_problem(target.host_key, target.host, target.port)
    if problem:
        return f"The target cannot be saved: {problem}."
    return ""


# ---------------------------------------------------------------------------
# ---- Reading and writing -----------------------------------------------------
# ---------------------------------------------------------------------------

def load() -> Store:
    """The store as it is on disk. Never raises for its content.

    A missing file is an empty store. A file that cannot be read as this
    build's document is `unreadable`, with the sentence why.
    """
    path = store_path()
    if not os.path.lexists(path):
        return Store(path=path)
    try:
        text = read_regular_text(path)
    except OSError as exc:
        return Store(path=path, unreadable=f"it could not be read ({exc})")
    try:
        data = json.loads(text)
    except ValueError as exc:
        return Store(path=path, unreadable=f"it is not valid JSON ({exc})")
    if not isinstance(data, dict):
        return Store(path=path, unreadable="it is not a JSON object")
    if data.get("version") != STORE_VERSION:
        return Store(path=path, unreadable=(
            f"it is version {data.get('version')!r} and this build reads "
            f"version {STORE_VERSION}"))
    records = data.get("targets", {})
    if not isinstance(records, dict):
        return Store(path=path, unreadable="its `targets` is not an object")
    active = data.get("active")
    if active is not None and not isinstance(active, str):
        return Store(path=path, unreadable="its `active` is not a name")

    targets, problems = [], {}
    for name in sorted(records):
        try:
            targets.append(target_from_record(name, records[name]))
        except TargetsError as exc:
            problems[name] = str(exc)
    return Store(path=path, active=active, targets=tuple(targets),
                 problems=problems, raw=data)


#: ST12. Called after every write this process makes, so the backend forgets
#: what it read and the next command uses the change. Registered once, by
#: `security/sandbox.py` at import.
_listeners: list = []


def on_change(callback: Callable[[], None]) -> None:
    """Call *callback* after every change this process writes to the store."""
    if callback not in _listeners:
        _listeners.append(callback)


def _writable(store: Store) -> None:
    if store.unreadable:
        raise TargetsError(
            f"{store.path} was not changed: {store.unreadable}. Fix the file "
            f"or move it aside; it is never written over, because that would "
            f"lose the targets saved in it.")


def _write(store: Store, data: dict) -> None:
    data["version"] = STORE_VERSION
    try:
        write_json_atomic(store.path, data, sort_keys=True,
                          trailing_newline=True)
    except OSError as exc:
        raise TargetsError(f"{store.path} could not be written ({exc})") from exc
    for callback in list(_listeners):
        try:
            callback()
        except Exception:  # noqa: BLE001 - a listener's failure must not undo a write that happened
            logger.exception("ssh_targets: a change listener failed")


def _document(store: Store) -> dict:
    data = copy.deepcopy(store.raw) if store.raw else {}
    if not isinstance(data.get("targets"), dict):
        data["targets"] = {}
    return data


def put(target: Target) -> None:
    """Add *target*, or replace the record of that name. Raises
    `TargetsError` for a target that does not validate or a store that
    cannot be written."""
    problem = validate(target)
    if problem:
        raise TargetsError(f"The SSH target `{target.name}` was not saved: "
                           f"{problem}.")
    store = load()
    _writable(store)
    data = _document(store)
    data["targets"][target.name] = target.to_record()
    _write(store, data)


def delete(name: str) -> bool:
    """Remove the target *name*. Returns whether it was there. The active
    target is cleared when it is the one removed."""
    store = load()
    _writable(store)
    data = _document(store)
    if name not in data["targets"]:
        return False
    del data["targets"][name]
    if data.get("active") == name:
        data["active"] = None
    _write(store, data)
    return True


def use(name: Optional[str]) -> None:
    """Make *name* the active target (ST8), or clear it with None."""
    store = load()
    _writable(store)
    if name is not None and store.get(name) is None:
        if name in store.problems:
            raise TargetsError(f"The SSH target `{name}` cannot be used: "
                               f"{store.problems[name]}.")
        raise TargetsError(f"There is no SSH target called `{name}`.")
    data = _document(store)
    data["active"] = name
    _write(store, data)


def rename(old: str, target: Target) -> None:
    """Save *target* in place of the record *old*, in ONE write, keeping it
    active when *old* was (ST3). Its secrets move separately and first,
    through `security.secrets.update`: this file holds none."""
    problem = validate(target)
    if problem:
        raise TargetsError(f"The SSH target `{target.name}` was not saved: "
                           f"{problem}.")
    store = load()
    _writable(store)
    data = _document(store)
    if old not in data["targets"]:
        raise TargetsError(f"There is no SSH target called `{old}`.")
    if target.name != old and target.name in data["targets"]:
        raise TargetsError(f"There is already an SSH target called "
                           f"`{target.name}`.")
    del data["targets"][old]
    data["targets"][target.name] = target.to_record()
    if data.get("active") == old:
        data["active"] = target.name
    _write(store, data)


def correct_stored(names) -> list:
    """Set every target's three flags from the secrets store's entry *names*
    (ST13): True where `ssh.<target>.<suffix>` is there, False where it is
    not. Returns the targets whose flags changed, written in one write.

    Called with the store OPEN -- after an unlock and after each change to it
    -- so the flags say what it holds, and a null ("not yet checked") becomes
    an answer. Names only, never a value. A record that does not validate is
    left as it is on disk. An unreadable file is not written: it loads no
    targets, so nothing changes -- which is why there is no check for it here
    (one was written, and the revert check showed it could never fire).
    """
    held = set(names)
    store = load()
    changed = []
    data = _document(store)
    for target in store.targets:
        flags = tuple(secret_name(target.name, suffix) in held
                      for suffix in SECRET_SUFFIXES)
        if flags != target.stored:
            data["targets"][target.name] = dataclasses.replace(
                target, stored=flags).to_record()
            changed.append(target.name)
    if changed:
        _write(store, data)
    return changed


def active() -> tuple:
    """`(target, reason)`: the active target, or None and the sentence that
    says why no command can be sent anywhere. Reads the file."""
    store = load()
    if store.unreadable:
        return None, (f"the SSH targets file {store.path} cannot be read: "
                      f"{store.unreadable}")
    if not store.active:
        if store.empty:
            return None, "no SSH target is set up. Add one with `/ssh`"
        return None, "no SSH target is chosen. Pick one with `/ssh use NAME`"
    target = store.get(store.active)
    if target is not None:
        return target, ""
    if store.active in store.problems:
        return None, (f"the active SSH target `{store.active}` in "
                      f"{store.path} cannot be used: "
                      f"{store.problems[store.active]}")
    return None, (f"the active SSH target `{store.active}` is not in "
                  f"{store.path}. Pick another with `/ssh`")


# ---------------------------------------------------------------------------
# ---- The retired config.yaml keys (ST9, ST14) --------------------------------
# ---------------------------------------------------------------------------

def _set_keys(values: dict, unset: dict) -> list:
    return [name for name in unset if values.get(name) != unset[name]]


def _named(keys: list) -> str:
    quoted = [f"`{key}`" for key in keys]
    if len(quoted) == 1:
        return quoted[0]
    return ", ".join(quoted[:-1]) + " and " + quoted[-1]


def import_retired_keys(values: dict, unset: dict, *,
                        secrets_exist: bool,
                        clear: Callable[[list], None]) -> list:
    """Turn `config.yaml`'s retired SSH keys into a target, once (ST9).

    *values* is what the six keys hold, *unset* what each holds when it is
    not set, and *clear* puts each key it is given back to its unset value
    in `config.yaml`.
    Returns the lines the launch says, which are none when no key is set.

    IMPORTED INTO AN EMPTY STORE ONLY (ST14, the owner's choice). When the
    keys name a host and no target is saved, they become a target named
    after the host -- so its `ssh.<host>.*` secrets resolve under ST3's
    names unchanged -- which is made active, and the keys are cleared. Once
    any target exists, the keys are not read, and every launch says so
    until they are cleared.

    `stored` is "not yet checked" when a secrets store exists, since a
    locked store cannot say what it holds (ST13), and "none" when there is
    no store at all.
    """
    set_keys = _set_keys(values, unset)
    if not set_keys:
        return []
    store = load()
    named = _named(set_keys)
    if store.unreadable:
        return [f"[ssh] {named} in config.yaml {'is' if len(set_keys) == 1 else 'are'} "
                f"retired and was not imported, because the SSH targets file "
                f"{store.path} cannot be read: {store.unreadable}. Fix or move "
                f"that file and relaunch."]
    if not store.empty:
        return [f"[ssh] {named} in config.yaml "
                f"{'is' if len(set_keys) == 1 else 'are'} not read: SSH "
                f"targets are kept in {store.path} and edited with `/ssh` "
                f"(ROADMAP_v3 §149). Clear "
                f"{'it' if len(set_keys) == 1 else 'them'} to stop this line."]
    host = (values.get("ssh_host") or "").strip()
    if not host:
        return [f"[ssh] {named} in config.yaml "
                f"{'is' if len(set_keys) == 1 else 'are'} not read, and "
                f"there was nothing to import without `ssh_host`. SSH targets "
                f"are kept in {store.path} and edited with `/ssh`."]
    flag = None if secrets_exist else False
    target = Target(
        name=host,
        host=host,
        user=(values.get("ssh_user") or "").strip(),
        port=values.get("ssh_port", DEFAULT_PORT),
        identity_file=(values.get("ssh_identity_file") or "").strip(),
        remote_workspace=(values.get("ssh_remote_workspace") or "").strip(),
        host_key=(values.get("ssh_host_key") or "").strip(),
        stored=(flag, flag, flag),
    )
    try:
        put(target)
        use(target.name)
    except TargetsError as exc:
        return [f"[ssh] The SSH settings in config.yaml could not be "
                f"imported: {exc} They are not read; set the target up with "
                f"`/ssh`."]
    lines = [f"[ssh] The SSH settings in config.yaml are now the target "
             f"`{target.name}` ({target.address}), and it is the active one. "
             f"SSH targets are kept in {store.path} and edited with `/ssh`; "
             f"the `ssh_*` keys in config.yaml are retired (ROADMAP_v3 "
             f"§149)."]
    try:
        clear(set_keys)
    except Exception as exc:  # noqa: BLE001 - any failure to clear is reported, and the import stands
        lines.append(f"[ssh] {named} could not be cleared from config.yaml "
                     f"({exc}). They are not read; clear them by hand to "
                     f"stop the line that says so.")
    return lines
