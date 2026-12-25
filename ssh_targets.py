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

WHO WRITES IT. A person, through the TUI's `/ssh` and the CLI's `--ssh`
(ST10), whose save rules are `form_problem`'s and whose writes are
`save_form`'s and `delete_with_secrets`', one copy for both shells; and the
launch that imports the retired `ssh_*` keys of `config.yaml` (ST9).

ONE LAUNCH'S PICK (ST10, ST37, ST39). `--ssh-target NAME` makes a saved target
the active one for this process without writing anything (`pick_for_launch`).
A `use` ends it, since the newer choice wins and is remembered; a rename
follows it; deleting it leaves NO target active for the rest of the launch,
as deleting the remembered one does (ST21), rather than handing commands to
the remembered target on a machine the session did not start on.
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
import getpass
import glob
import hashlib
import hmac
import ipaddress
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

#: The same three in words, which both shells label them with: the TUI's
#: form and the CLI's `--ssh` (ST10).
SECRET_WORDS = (
    ("key_passphrase", "Key passphrase"),
    ("login", "Login password"),
    ("sudo", "sudo password"),
)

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


#: Characters that Windows `cmd.exe` interprets as command separators,
#: redirections, or quote escapes when OpenSSH invokes a `.cmd` askpass
#: helper. `%` is allowed in `host`/`name` for RFC 6874 IPv6 zone IDs
#: (`fe80::1%eth0`, which work on POSIX and under `BatchMode=yes`) and is
#: refused separately on Windows when askpass is active (`sandbox.py`) and in
#: `identity_file`.
_CMD_UNSAFE_CHARS = frozenset('&|<>^"!')
_IDENTITY_CMD_UNSAFE_CHARS = _CMD_UNSAFE_CHARS | frozenset("%")


def _has_cmd_metacharacter(text: str, *, allow_percent: bool = True) -> bool:
    chars = _CMD_UNSAFE_CHARS if allow_percent else _IDENTITY_CMD_UNSAFE_CHARS
    return any(ch in chars for ch in text)


def _token_problem(field: str, value: Any, *, required: bool,
                   at_sign: bool = True) -> str:
    """Why *value* cannot be a name, host or user, or "".

    No whitespace, no control or format characters, no Windows shell
    metacharacters, and no leading `-`. The last is what keeps a user or
    host from being read by `ssh` as an OPTION: the target is one argv
    element, and `-oProxyCommand=...` there would run a command on this
    machine before any connection was made.
    """
    if not isinstance(value, str):
        return f"its {field} is not text"
    if not value:
        return f"it has no {field}" if required else ""
    if len(value) > MAX_TOKEN_LENGTH:
        return f"its {field} is longer than {MAX_TOKEN_LENGTH} characters"
    if any(ch.isspace() for ch in value) or _has_control(value):
        return f"its {field} contains a space or a control character"
    if _has_cmd_metacharacter(value):
        return f"its {field} contains a shell metacharacter"
    if value.startswith("-"):
        return (f"its {field} starts with `-`, which ssh would read as an "
                f"option rather than a {field}")
    if not at_sign and "@" in value:
        return f"its {field} contains `@`"
    return ""


def _host_problem(value: Any) -> str:
    """`_token_problem`'s rules, and a host with nothing else in it. `ssh`
    takes a whole `ssh://` address in the same place, and a port has a field
    of its own, so a `/`, or a `:` outside an IPv6 address, is a second
    answer to a question this record already answers."""
    problem = _token_problem("host", value, required=True, at_sign=False)
    if problem or not isinstance(value, str):
        return problem
    if "/" in value:
        return "its host contains `/`; write the host name or address alone"
    if ":" in value:
        bare = value[1:-1] if value[0] == "[" and value[-1] == "]" else value
        try:
            ipaddress.IPv6Address(bare)
        except ValueError:
            return ("its host contains `:` and is not an IPv6 address; the "
                    "port has a field of its own")
    return ""


def _user_problem(value: Any) -> str:
    """`_token_problem`'s rules, and nothing `ssh` reads as the start of an
    address. A `/` or a `:` alone stays allowed: some login gateways take
    a user name that names the machine behind them."""
    problem = _token_problem("user", value, required=False)
    if not problem and "://" in value:
        problem = "its user contains `://`, which ssh would read as an address"
    return problem


def _text_problem(field: str, value: Any, *, allow_newline: bool = False,
                  disallow_cmd_meta: bool = False) -> str:
    if not isinstance(value, str):
        return f"its {field} is not text"
    if _has_control(value, allow_newline=allow_newline):
        return f"its {field} contains a control character"
    if disallow_cmd_meta and _has_cmd_metacharacter(value, allow_percent=False):
        return f"its {field} contains a shell metacharacter"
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
    problem = _host_problem(host) or _user_problem(record.get("user", ""))
    if problem:
        raise TargetsError(problem)
    port = record.get("port", DEFAULT_PORT)
    # `bool` is an `int` in Python, and `true` is not a port: the reason
    # config_schema's `Port` is strict (#213).
    if isinstance(port, bool) or not isinstance(port, int) \
            or not 1 <= port <= 65535:
        raise TargetsError("its port is not a whole number from 1 to 65535")
    for field in ("identity_file", "remote_workspace"):
        problem = _text_problem(
            field.replace("_", " "),
            record.get(field, ""),
            disallow_cmd_meta=(field == "identity_file"),
        )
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


def field_problem(field: str, value: str) -> str:
    """Why *value* cannot be the target's *field*, as a whole sentence, or "".

    The CLI's `--ssh add` asks one field at a time and says why before the
    next (ST34); the sentences are `form_problem`'s, which still checks the
    whole target before anything is saved. *field* is one of `name`,
    `host`, `user`, `port`, `identity_file` and `remote_workspace`.
    """
    if field == "name":
        problem = name_problem(value)
    elif field == "host":
        if not value:
            return "A target needs a host."
        problem = _host_problem(value)
    elif field == "user":
        if not value:
            return "A target needs the user to log in as."
        problem = _user_problem(value)
    elif field == "port":
        if not value.isdigit() or not 1 <= int(value) <= 65535:
            return "The port is a whole number from 1 to 65535."
        return ""
    elif field == "identity_file":
        problem = _text_problem("identity file", value)
        if not problem and value and not os.path.isfile(
                os.path.expanduser(value)):
            return (f"The key file {value} is not a file on this machine. "
                    f"Leave it empty to offer ssh's default keys and the "
                    f"agent's.")
    elif field == "remote_workspace":
        if not value:
            return ("A target needs a remote folder: the absolute path on the "
                    "remote host that every command starts in.")
        problem = _text_problem("remote workspace", value)
        if not problem and not value.startswith("/"):
            return ("The remote folder must be an absolute path starting "
                    "with `/`: it is quoted when sent, so `~` would not be "
                    "expanded.")
    else:
        raise ValueError(f"an SSH target has no field called {field!r}")
    return f"The target cannot be saved: {problem}." if problem else ""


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


def lookup_name(host: str, port: int) -> str:
    """The name `ssh` looks a host's key up by, and writes it under: the
    host, or `[host]:port` off port 22, in lower case as ssh writes it."""
    return (host if port == DEFAULT_PORT else f"[{host}]:{port}").lower()


def _hosts_name(hosts: str, host: str, port: int) -> bool:
    """Whether a key line's host field matches the name `ssh` looks the key
    up by (`lookup_name`). A negated pattern that matches rules the line
    out, whatever else matches, as it does for ssh."""
    name = lookup_name(host, port)
    matched = False
    for pattern in hosts.split(","):
        if pattern.startswith("!"):
            if _wildcard_matches(name, pattern[1:].lower()):
                return False
        elif pattern.startswith("|"):
            matched = matched or _hashed_host_matches(pattern, name)
        elif _wildcard_matches(name, pattern.lower()):
            matched = True
    return matched


def _wildcard_matches(name: str, pattern: str) -> bool:
    """`known_hosts`' patterns: `*` and `?` are the only wildcards.
    Linear-time two-pointer matcher (immune to regex backtracking) -- not
    `fnmatch`, which reads the brackets of `[host]:2222` as a character
    class and would never match the name they spell."""
    i = j = 0
    star = -1
    match = 0
    n, m = len(name), len(pattern)
    while i < n:
        if j < m and (pattern[j] == "?" or pattern[j] == name[i]):
            i += 1
            j += 1
        elif j < m and pattern[j] == "*":
            star = j
            match = i
            j += 1
        elif star != -1:
            j = star + 1
            match += 1
            i = match
        else:
            return False
    while j < m and pattern[j] == "*":
        j += 1
    return j == m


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
    for hosts, _kind, _blob in entries:
        if not _hosts_name(hosts, host, port):
            return (f"its host key line is for {hosts}, and ssh looks this "
                    f"target's key up as {lookup_name(host, port)}: fetch "
                    f"the key again, or paste the line for that name")
    return ""


def _fingerprint(blob: bytes) -> str:
    return ("SHA256:" + base64.b64encode(hashlib.sha256(blob).digest())
            .decode().rstrip("="))


def host_key_fingerprints(text: str) -> list:
    """`type SHA256:...` for each key line, the hash `ssh-keygen -lf` prints
    for the same key; empty for text that does not parse."""
    try:
        entries = _host_key_entries(text)
    except TargetsError:
        return []
    return [f"{kind} {_fingerprint(blob)}" for _hosts, kind, blob in entries]


#: Where a stock OpenSSH server keeps each type's public host key, for the
#: command that prints the same fingerprint there (ST7).
_SERVER_KEY_FILES = {
    "ssh-ed25519": "ssh_host_ed25519_key.pub",
    "ecdsa-sha2-nistp256": "ssh_host_ecdsa_key.pub",
    "ecdsa-sha2-nistp384": "ssh_host_ecdsa_key.pub",
    "ecdsa-sha2-nistp521": "ssh_host_ecdsa_key.pub",
    "ssh-rsa": "ssh_host_rsa_key.pub",
}


@dataclasses.dataclass(frozen=True)
class HostKey:
    """One key offered for a target to pin (ST7, ST28, ST31): the line to
    pin, its type, its fingerprint, and the command that prints the same
    fingerprint on the server."""

    line: str
    kind: str
    fingerprint: str
    server_check: str


def host_keys(text: str) -> list:
    """A `HostKey` for each key line of *text*, in order, a repeated key
    once; empty for text that does not parse."""
    try:
        entries = _host_key_entries(text)
    except TargetsError:
        return []
    keys, seen = [], set()
    for hosts, kind, blob in entries:
        if (kind, blob) in seen:
            continue
        seen.add((kind, blob))
        file = _SERVER_KEY_FILES.get(kind)
        check = (f"ssh-keygen -lf /etc/ssh/{file}" if file else
                 "for f in /etc/ssh/ssh_host_*_key.pub; do ssh-keygen -lf "
                 "\"$f\"; done")
        line = f"{hosts} {kind} {base64.b64encode(blob).decode()}"
        keys.append(HostKey(line, kind, _fingerprint(blob), check))
    return keys


def pinned_among(pinned: str, keys: list) -> Optional[bool]:
    """Whether the key pinned in *pinned* is one of *keys*: None when
    nothing is pinned, False when the server's keys no longer include it
    (ST33)."""
    held = {(k.kind, k.fingerprint) for k in host_keys(pinned)}
    if not held:
        return None
    return any((k.kind, k.fingerprint) in held for k in keys)


def changed_key_warning(pinned: str, keys: list) -> str:
    """The sentence above a list of offered keys when a key is pinned and
    none of them is it, or "" (ST33). Both shells print it."""
    if pinned_among(pinned, keys) is not False:
        return ""
    held = "; ".join(f"{kind} {fingerprint}" for kind, fingerprint in
                     sorted({(k.kind, k.fingerprint)
                             for k in host_keys(pinned)}))
    return (f"None of these is the key pinned now ({held}). The server's key "
            f"has changed since it was pinned -- a reinstall, or someone in "
            f"the middle -- so check on the server before you pick one.")


def key_row(key: HostKey, pinned: str) -> str:
    """One offered key in words, two lines: its type and fingerprint, and
    the command that prints the same fingerprint on the server (ST28)."""
    held = {(k.kind, k.fingerprint) for k in host_keys(pinned)}
    now = "  (pinned now)" if (key.kind, key.fingerprint) in held else ""
    return (f"{key.kind}  {key.fingerprint}{now}\n"
            f"  on the server: {key.server_check}")


def host_key_words(text: str, picked: bool = False) -> str:
    """What a target's host key box holds, and the ways to fill it."""
    fingerprints = "; ".join(host_key_fingerprints(text))
    if picked:
        return f"Host key -- picked: {fingerprints}. Save pins it"
    if fingerprints:
        return (f"Host key -- pinned: {fingerprints}. Fetch or copy it "
                f"again to replace it, or paste a known_hosts line")
    return ("Host key -- none pinned; commands are refused until one is. "
            "Fetch it, copy it from ~/.ssh/known_hosts, or paste a "
            "known_hosts line")


def known_hosts_path() -> str:
    """The user's `known_hosts`, where ssh records a host trusted by hand."""
    return os.path.join(os.path.expanduser("~"), ".ssh", "known_hosts")


def known_host_keys(host: str, port: int, path: Optional[str] = None) -> list:
    """The keys `~/.ssh/known_hosts` holds for *host* on *port*, each a
    `HostKey` whose line is pinned under the plain `lookup_name` -- even
    for an entry that was hashed or a wildcard, so the pin says which host
    it is for (ST31). `OSError` when the file cannot be read.

    Matched as ssh matches: plain names, `*` and `?`, negation, and hashed
    `|1|` entries. A `@cert-authority` line is not a key of the host, and a
    key on a `@revoked` line is never offered, whatever other line holds
    it. A line that does not parse is skipped, as ssh skips it.
    """
    text = read_regular_text(path or known_hosts_path())
    name = lookup_name(host, port)
    found, revoked = [], set()
    for raw in text.splitlines():
        fields = raw.split()
        if not fields or fields[0].startswith("#"):
            continue
        marker = fields.pop(0) if fields[0].startswith("@") else ""
        if len(fields) < 3 or not _hosts_name(fields[0], host, port):
            continue
        try:
            (_hosts, kind, blob), = _host_key_entries(
                f"{name} {fields[1]} {fields[2]}")
        except (TargetsError, ValueError):
            continue
        if marker == "@revoked":
            revoked.add(blob)
        elif not marker:
            found.append((kind, blob))
    lines = "\n".join(f"{name} {kind} {base64.b64encode(blob).decode()}"
                      for kind, blob in found if blob not in revoked)
    return host_keys(lines)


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
# ---- An alias from ~/.ssh/config (ST6, ST29, ST30, ST32) ---------------------
# ---------------------------------------------------------------------------
#
# IMPORTED ONCE, NEVER HONOURED AT RUN TIME (ST6). The form copies an alias's
# address into its fields for a person to check and save; every command still
# runs with `-F none`. The file is read HERE rather than by `ssh -G`, which
# measured runs `Match exec` -- a command from the file, on this machine,
# before anyone has looked at it.
#
# ssh's rules, as measured against `ssh -G` on synthetic files: lines before
# the first `Host` apply to every host; a `Host` line applies when one of its
# patterns matches the name AS TYPED (case counts) and no `!` pattern does;
# the first value of a keyword wins, except `IdentityFile`, whose values add
# up in order; `Include` reads its files (sorted, `~/.ssh` for a relative
# path) in the state of the block it sits in, so an `Include` inside a block
# that does not apply reads nothing, not even the file's own `Host` blocks.
# `Match` is not evaluated: its block is skipped and named.

#: The keywords a target carries, by ssh_config's lower-case name.
_CARRIED = ("hostname", "user", "port", "identityfile")
#: An alias that sets one of these reaches its host through another (ST6).
_INDIRECT = ("proxyjump", "proxycommand")
#: Keywords that shape the file rather than set anything.
_STRUCTURE = ("host", "match", "include")
#: ssh's own limit on nested `Include` (READCONF_MAX_DEPTH).
_MAX_INCLUDE_DEPTH = 16
#: A keyword, then blanks or one `=`, then the value (OpenSSH's `strdelim`).
_CONFIG_LINE = re.compile(r"\s*([^\s=]+)\s*=?\s*(.*)\Z", re.S)


@dataclasses.dataclass(frozen=True)
class Alias:
    """What `ssh NAME` would connect to, as far as a target can carry it
    (ST6): the four fields, the sentence that refuses the import when the
    alias reaches its host through another, and notes for the form (ST30,
    ST32)."""

    name: str
    host: str
    user: str
    port: int = DEFAULT_PORT
    identity_file: str = ""
    refusal: str = ""
    notes: tuple = ()

    @property
    def summary(self) -> str:
        """What the alias resolves to, in a few words, for the picker."""
        if self.refusal:
            return self.refusal
        where = f"{self.user}@{self.host}"
        if self.port != DEFAULT_PORT:
            where += f":{self.port}"
        key = (f"key {self.identity_file}" if self.identity_file
               else "default keys and the agent")
        return f"{where}, {key}"


def ssh_config_path() -> str:
    """The user's `~/.ssh/config`, the one file the import reads (ST6)."""
    return os.path.join(os.path.expanduser("~"), ".ssh", "config")


def _config_words(text: str) -> list:
    """A value split as ssh splits it (OpenSSH's `argv_split`): words
    between blanks, single or double quotes grouping, a backslash escaping
    only a quote, a backslash or an unquoted blank, and a `#` that starts a
    word ending the line. Any other backslash stays, so a Windows path
    survives as written."""
    words, word, quote, started = [], [], "", False
    i = 0
    while i < len(text):
        ch = text[i]
        if not quote and ch in " \t\r\n":
            if started:
                words.append("".join(word))
                word, started = [], False
        elif not quote and not started and ch == "#":
            break
        elif ch == "\\" and i + 1 < len(text) and (
                text[i + 1] in "'\"\\" or (not quote and text[i + 1] == " ")):
            i += 1
            word.append(text[i])
            started = True
        elif quote and ch == quote:
            quote = ""
        elif not quote and ch in "'\"":
            quote, started = ch, True
        else:
            word.append(ch)
            started = True
        i += 1
    if started:
        words.append("".join(word))
    return words


def _host_line_matches(patterns: list, name: str) -> bool:
    matched = False
    for pattern in patterns:
        if pattern.startswith("!"):
            if _wildcard_matches(name, pattern[1:]):
                return False
        elif _wildcard_matches(name, pattern):
            matched = True
    return matched


def _literal(pattern: str) -> bool:
    """Whether a `Host` pattern names one host rather than many."""
    return not pattern.startswith("!") and not set(pattern) & set("*?")


class _ConfigReader:
    """One pass over the file for one name, or -- with no name -- for the
    literal names every `Host` line spells, following every `Include`."""

    def __init__(self, name: Optional[str], config_dir: str, texts: dict):
        self.name = name
        self.dir = config_dir
        self.texts = texts
        self.first: dict = {}      # keyword -> (order, spelling, words)
        self.identity: list = []   # every IdentityFile value, in order
        self.own = False           # a Host line naming the alias applied
        self.matches: list = []    # where each skipped Match block is
        self.unread: list = []     # sentences about files not read
        self.names: list = []      # literal Host names, in file order

    def _text(self, path: str) -> str:
        if path not in self.texts:
            try:
                self.texts[path] = read_regular_text(path)
            except OSError as exc:
                self.texts[path] = exc
        text = self.texts[path]
        if isinstance(text, OSError):
            raise text
        return text

    def read(self, path: str, depth: int = 0, active: bool = True,
             never: bool = False) -> None:
        text = self._text(path)
        for number, raw in enumerate(text.splitlines(), 1):
            match = _CONFIG_LINE.match(raw)
            if not match or match.group(1).startswith("#"):
                continue
            spelling, words = match.group(1), _config_words(match.group(2))
            keyword = spelling.lower()
            if not words:
                continue
            if keyword == "host":
                self.names += [w for w in words if _literal(w)]
                active = (not never and self.name is not None
                          and _host_line_matches(words, self.name))
                self.own = self.own or (active and self.name in words)
            elif keyword == "match":
                active = False
                if not never:
                    self.matches.append(f"{path} line {number}")
            elif keyword == "include":
                for word in words:
                    self._include(word, depth, never or not active)
            elif active:
                if keyword == "identityfile":
                    self.identity.append(words[0])
                elif keyword not in self.first:
                    self.first[keyword] = (len(self.first), spelling, words)

    def _include(self, word: str, depth: int, never: bool) -> None:
        if self.name is None:
            never = False          # the listing follows every Include
        if depth + 1 > _MAX_INCLUDE_DEPTH:
            self.unread.append(f"Include {word} nests more than "
                               f"{_MAX_INCLUDE_DEPTH} files deep and was not "
                               f"read.")
            return
        pattern = os.path.expanduser(word)
        if not os.path.isabs(pattern):
            pattern = os.path.join(self.dir, pattern)
        for path in sorted(glob.glob(pattern)):
            try:
                self.read(path, depth + 1, not never, never)
            except OSError as exc:
                self.unread.append(f"Include {path} could not be read "
                                   f"({exc.strerror or exc}).")

    def value(self, keyword: str) -> str:
        entry = self.first.get(keyword)
        return " ".join(entry[2]) if entry else ""


def _login_name() -> str:
    """This machine's login name, ssh's default User and its `%u`."""
    try:
        return getpass.getuser()
    except (OSError, KeyError, ImportError):
        return ""


def _expand_tokens(value: str, tokens: dict) -> tuple:
    """*value* with ssh's `%` tokens in *tokens* filled in, and the tokens
    it uses that are not."""
    out, unknown, i = [], [], 0
    while i < len(value):
        if value[i] == "%" and i + 1 < len(value):
            key = value[i + 1]
            if key in tokens:
                out.append(tokens[key])
                i += 2
                continue
            unknown.append("%" + key)
        out.append(value[i])
        i += 1
    return "".join(out), unknown


def _alias(reader: _ConfigReader, name: str) -> Alias:
    notes = []
    host, unknown = _expand_tokens(reader.value("hostname") or name,
                                   {"%": "%", "h": name})
    if unknown:
        notes.append(f"Its HostName uses {', '.join(unknown)}, which the "
                     f"import does not fill in.")
    user = reader.value("user")
    if not user:
        user = _login_name()
        notes.append("It sets no User, so this is ssh's default: your login "
                     "name on this machine.")
    port, port_text = DEFAULT_PORT, reader.value("port")
    if port_text:
        if port_text.isdigit() and 1 <= int(port_text) <= 65535:
            port = int(port_text)
        else:
            notes.append(f"Its Port {port_text} is not a port number, so the "
                         f"port is left at {DEFAULT_PORT}.")

    refusal = ""
    indirect = sorted((reader.first[k] for k in _INDIRECT if k in reader.first),
                      key=lambda entry: entry[0])
    if indirect and indirect[0][2][0].lower() != "none":
        _order, spelling, words = indirect[0]
        refusal = (f"needs {spelling} {' '.join(words)}, and a target "
                   f"connects straight to its host")

    tokens = {"%": "%", "d": os.path.expanduser("~"), "h": host, "n": name,
              "p": str(port), "r": user, "u": _login_name()}
    files, odd = [], []
    for value in reader.identity:
        text, unknown = _expand_tokens(value, tokens)
        text = re.sub(r"\$\{([A-Za-z_][A-Za-z0-9_]*)\}",
                      lambda m: os.environ.get(m.group(1), m.group(0)), text)
        files.append(text)
        odd += [token for token in unknown if token not in odd]
    present = [f for f in files if os.path.isfile(os.path.expanduser(f))]
    identity = present[0] if present else (files[0] if files else "")
    if len(files) > 1:
        others = ", ".join(f for f in files if f != identity)
        where = ("the first on this machine" if present
                 else "the first listed, and none is on this machine")
        notes.append(f"It names {len(files)} key files and a target holds "
                     f"one: {identity} is {where}. ssh would also try "
                     f"{others}.")
    if odd:
        notes.append(f"Its IdentityFile uses {', '.join(odd)}, which the "
                     f"import does not fill in.")

    skipped = [entry[1] for entry in sorted(reader.first.values())
               if entry[1].lower() not in _CARRIED + _INDIRECT + _STRUCTURE]
    if skipped:
        notes.append(f"Not carried, since commands run with `-F none`: "
                     f"{', '.join(skipped)}.")
    if reader.matches:
        notes.append(f"Match blocks are not read, so anything set at "
                     f"{'; '.join(reader.matches)} is not here.")
    notes += reader.unread
    return Alias(name=name, host=host, user=user, port=port,
                 identity_file=identity, refusal=refusal, notes=tuple(notes))


def resolve_alias(name: str, path: Optional[str] = None,
                  texts: Optional[dict] = None) -> Alias:
    """What `ssh NAME` would connect to, read from *path* (`~/.ssh/config`)
    by ssh's rules (ST6). `OSError` when the file cannot be read."""
    path = path or ssh_config_path()
    reader = _ConfigReader(name, os.path.dirname(path),
                           {} if texts is None else texts)
    reader.read(path)
    return _alias(reader, name)


def config_aliases(path: Optional[str] = None) -> list:
    """An `Alias` for each host the file names in a `Host` line of its own
    -- no wildcard, no `!` -- in file order, `Include`d files too (ST29).
    A name whose own block never applies to it (an `Include` inside a block
    for other hosts) is left out, since nothing in that block would be
    carried. `OSError` when the file cannot be read."""
    path = path or ssh_config_path()
    texts: dict = {}
    lister = _ConfigReader(None, os.path.dirname(path), texts)
    lister.read(path)
    aliases, seen = [], set()
    for name in lister.names:
        if name in seen:
            continue
        seen.add(name)
        reader = _ConfigReader(name, os.path.dirname(path), texts)
        reader.read(path)
        if reader.own:
            aliases.append(_alias(reader, name))
    return aliases


# ---------------------------------------------------------------------------
# ---- One launch's pick (ST10, ST37, ST39) ------------------------------------
# ---------------------------------------------------------------------------

@dataclasses.dataclass(frozen=True)
class _LaunchPick:
    """The target `--ssh-target` named, and whether it has been deleted
    since: a deleted pick leaves no target active (ST39)."""

    name: str
    deleted: bool = False


#: Set once by `main()` from `--ssh-target`, never written to the file.
_launch: Optional[_LaunchPick] = None


def launch_pick_problem(name: str) -> str:
    """Why `--ssh-target` cannot pick *name*, as a clause, or "": it is not
    a saved target this build can read. `main()` asks before anything runs,
    as an argument error."""
    store = load()
    if store.unreadable:
        return (f"the SSH targets file {store.path} cannot be read: "
                f"{store.unreadable}")
    if store.get(name) is not None:
        return ""
    if name in store.problems:
        return (f"the SSH target `{name}` in {store.path} cannot be used: "
                f"{store.problems[name]}")
    saved = ", ".join(f"`{n}`" for n in store.names) or "none"
    return (f"there is no SSH target called `{name}` (saved: {saved}). "
            f"`--ssh list` lists them, and `--ssh add` adds one")


def pick_for_launch(name: str) -> None:
    """`--ssh-target NAME`: SSH commands go to *name* for this launch, and
    the file is not written, so the next launch is where it was (ST10).
    Raises `TargetsError` with `launch_pick_problem`'s clause."""
    problem = launch_pick_problem(name)
    if problem:
        raise TargetsError(problem)
    _set_launch(_LaunchPick(name))
    # Nothing is written, but the target in force changed: the backend is
    # told as a write would tell it (ST12), so a read made before this --
    # none is, at launch -- could not outlive it.
    _notify()


def launch_pick() -> Optional[str]:
    """The name `--ssh-target` picked, while that pick still holds: None
    once a `use` ended it or its target was deleted."""
    pick = _launch
    return pick.name if pick is not None and not pick.deleted else None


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


#: ROADMAP_v3 §149, ST42. Called after a form save wrote or removed one of a
#: target's secrets, with the target's name and the suffixes it touched, so
#: the backend can try a replaced value the server refused before. Registered
#: once, by `security/sandbox.py` at import. Separate from `_listeners`
#: because a record write cannot say this: the three flags are the same
#: whether a password was replaced or kept (ST18).
_secret_listeners: list = []


def on_secrets_replaced(callback: Callable[[str, frozenset], None]) -> None:
    """Call *callback(name, suffixes)* after a form save writes or removes
    secrets of the target *name*."""
    if callback not in _secret_listeners:
        _secret_listeners.append(callback)


def _notify_secrets(name: str, suffixes: frozenset) -> None:
    for callback in list(_secret_listeners):
        try:
            callback(name, suffixes)
        except Exception:  # noqa: BLE001 - a listener's failure must not undo a write that happened
            logger.exception("ssh_targets: a secrets listener failed")


def _writable(store: Store) -> None:
    if store.unreadable:
        raise TargetsError(
            f"{store.path} was not changed: {store.unreadable}. Fix the file "
            f"or move it aside; it is never written over, because that would "
            f"lose the targets saved in it.")


def _write(store: Store, data: dict) -> None:
    data["version"] = STORE_VERSION
    try:
        # 0600, as the stores beside it: the record says which host a saved
        # secret is sent to, so only its owner may read or change it.
        write_json_atomic(store.path, data, mode=0o600, sort_keys=True,
                          trailing_newline=True)
    except OSError as exc:
        raise TargetsError(f"{store.path} could not be written ({exc})") from exc
    _notify()


def _notify() -> None:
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


def _write_moving_pick(store: Store, data: dict,
                       pick: Optional[_LaunchPick]) -> None:
    """`_write`, with this launch's pick moved to *pick* first, so the
    listeners see the target in force after the change; put back when the
    write fails, since then nothing changed."""
    before = _launch
    _set_launch(pick)
    try:
        _write(store, data)
    except TargetsError:
        _set_launch(before)
        raise


def _set_launch(pick: Optional[_LaunchPick]) -> None:
    """This launch's pick is *pick* (`None`: no pick)."""
    global _launch
    _launch = pick


def delete(name: str) -> bool:
    """Remove the target *name*. Returns whether it was there. The active
    target is cleared when it is the one removed, and so is this launch's
    pick (ST39): no target is active then until one is picked."""
    store = load()
    _writable(store)
    data = _document(store)
    if name not in data["targets"]:
        return False
    del data["targets"][name]
    if data.get("active") == name:
        data["active"] = None
    pick = _launch
    if pick is not None and pick.name == name and not pick.deleted:
        pick = _LaunchPick(name, deleted=True)
    _write_moving_pick(store, data, pick)
    return True


def use(name: Optional[str]) -> None:
    """Make *name* the active target (ST8), or clear it with None. Ends
    this launch's pick, if `--ssh-target` made one: the newer choice wins,
    and it is remembered (ST37)."""
    store = load()
    _writable(store)
    if name is not None and store.get(name) is None:
        if name in store.problems:
            raise TargetsError(f"The SSH target `{name}` cannot be used: "
                               f"{store.problems[name]}.")
        raise TargetsError(f"There is no SSH target called `{name}`.")
    data = _document(store)
    data["active"] = name
    _write_moving_pick(store, data, None)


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
    pick = _launch
    if pick is not None and pick.name == old and not pick.deleted:
        pick = _LaunchPick(target.name)
    _write_moving_pick(store, data, pick)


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
    says why no command can be sent anywhere. Reads the file.

    This launch's pick, while `--ssh-target` holds one, before the
    remembered target (ST10); once it is deleted, none (ST39)."""
    store = load()
    if store.unreadable:
        return None, (f"the SSH targets file {store.path} cannot be read: "
                      f"{store.unreadable}")
    pick = _launch
    if pick is not None:
        picked = (f"the SSH target `{pick.name}` picked for this launch with "
                  f"`--ssh-target`")
        if pick.deleted:
            return None, (f"{picked} was deleted, and no target is active. "
                          f"Pick one with `/ssh use NAME`")
        target = store.get(pick.name)
        if target is not None:
            return target, ""
        if pick.name in store.problems:
            return None, (f"{picked} cannot be used: "
                          f"{store.problems[pick.name]}")
        return None, (f"{picked} is no longer in {store.path}. Pick one with "
                      f"`/ssh use NAME`")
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


def active_name() -> Optional[str]:
    """The name SSH commands go to now: this launch's pick, else the
    remembered one; None once the pick was deleted (ST39). The name only:
    `active()` says whether it can be used."""
    pick = _launch
    if pick is not None:
        return None if pick.deleted else pick.name
    return load().active


# ---------------------------------------------------------------------------
# ---- A filled form, in either shell (ST3, ST10, ST19-ST21) -------------------
# ---------------------------------------------------------------------------
#
# THE FORM'S ANSWER is a dict both shells build: the TUI's `SshFormScreen` from
# its fields, the CLI's `--ssh add` and `--ssh edit` from their prompts.
#
#   name, host, user, port, identity_file, remote_workspace, host_key -- text
#   secrets -- per suffix: a value to store, "" to remove it, None to keep it
#   sudo_from_login -- the sudo password takes the login password's value
#   use -- make the target the active one once it is saved
#
# What a save MEANS is written once, here, so the shells cannot drift: which
# entries a rename moves, what a removal deletes, the flags recorded, and the
# words that report it. How each shell ASKS -- a modal, a masked prompt -- is
# its own.

class FormRefused(TargetsError):
    """A save refused for something the person can fix in the form, which
    the TUI opens again with the sentence under it (ST19)."""


def secret_words(flags) -> str:
    """Which secrets a target's flags say the store holds, in words."""
    held = [words.lower() for (_suffix, words), flag
            in zip(SECRET_WORDS, flags) if flag is True]
    unknown = any(flag is None for flag in flags)
    if held:
        said = "stored: " + ", ".join(held)
        return said + ("; the rest unchecked" if unknown else "")
    if unknown:
        return "secrets unchecked (the store is locked)"
    return "keys or agent only"


def row(store: Store, name: str) -> str:
    """One target in a list -- the TUI's picker, the CLI's `--ssh list` --
    with which secrets are held and never a value, and which target is
    active: the one `--ssh-target` picked says it is for this launch, and
    the remembered one that it is for the next (ST41)."""
    if name in store.problems:
        return f"{name} -- cannot be read: {store.problems[name]}"
    target = store.get(name)
    pick = _launch
    if pick is None or (not pick.deleted and pick.name == store.active):
        mark = " (active)" if store.active == name else ""
    elif not pick.deleted and pick.name == name:
        mark = " (active for this launch)"
    elif store.active == name:
        mark = " (remembered for the next launch)"
    else:
        mark = ""
    folder = target.remote_workspace or "no remote folder"
    key = "" if target.host_key.strip() else "; no host key"
    return (f"{name}{mark} -- {target.address}:{target.port} in {folder}; "
            f"{secret_words(target.stored)}{key}")


def form_target(answer: dict) -> tuple:
    """`(Target, "")` from a form's answer, or `(None, why)` for a port
    that is not one."""
    port_text = answer.get("port") or str(DEFAULT_PORT)
    if not port_text.isdigit() or not 1 <= int(port_text) <= 65535:
        return None, "The port is a whole number from 1 to 65535."
    return Target(
        name=answer["name"], host=answer["host"], user=answer["user"],
        port=int(port_text), identity_file=answer["identity_file"],
        remote_workspace=answer["remote_workspace"],
        host_key=answer["host_key"]), ""


def form_refusal(answer: dict, old: Optional[str], stored) -> Optional[str]:
    """Why a form's answer cannot be saved, or None (ST22, ST23):
    `form_problem`'s rules, a name not already saved, each typed secret by
    the secrets store's own rules, and a sudo password that has a login
    password to copy. *old* is the name the form opened on, None for a new
    target; *stored* its three flags."""
    from security import secrets

    target, problem = form_target(answer)
    if problem:
        return problem
    problem = form_problem(target)
    if problem:
        return problem
    if target.name != old and target.name in load().names:
        return (f"There is already an SSH target called `{target.name}`; "
                f"choose it from the list to edit it.")
    typed = answer["secrets"]
    for suffix, words in SECRET_WORDS:
        if typed.get(suffix):
            problem = secrets.value_problem(typed[suffix])
            if problem:
                return f"The {words.lower()} cannot be stored: {problem}."
    if answer.get("sudo_from_login"):
        if typed.get("sudo"):
            return ("Type a sudo password or tick \"sudo uses the login "
                    "password\", not both.")
        login_held = stored[SECRET_SUFFIXES.index("login")]
        if typed.get("login") == "" or (typed.get("login") is None
                                        and login_held is False):
            return "There is no login password for sudo to use: type one."
    return None


def secret_plan(answer: dict, old: Optional[str], new: str, stored) -> tuple:
    """`(values, copies, remove)` for `secrets.update`, before the store is
    open: names only, filtered against what it holds once it is. A rename
    moves only what the flags say may be there (ST13), so renaming a
    key-only target asks for nothing."""
    values, copies, remove = {}, {}, []
    source = old or new
    renamed = old is not None and old != new
    typed = answer["secrets"]
    for suffix, held in zip(SECRET_SUFFIXES, stored):
        entry = secret_name(new, suffix)
        if suffix == "sudo" and answer.get("sudo_from_login"):
            if typed.get("login"):
                values[entry] = typed["login"]
            else:
                copies[entry] = secret_name(source, "login")
            if renamed and held is not False:
                remove.append(secret_name(old, suffix))
            continue
        value = typed.get(suffix)
        if value:
            values[entry] = value
        elif value == "":
            remove.append(secret_name(source, suffix))
        elif renamed and held is not False:
            copies[entry] = secret_name(old, suffix)
        if renamed and held is not False and value != "":
            remove.append(secret_name(old, suffix))
    return values, copies, remove


def save_form(answer: dict, old: Optional[str], stored) -> Target:
    """Write a filled form (ST3, ST19): its secrets in ONE `secrets.update`,
    then the record -- renamed in one write when its name changed -- and
    the active mark when the answer asks. Returns the target saved, with
    its flags read from the secrets store when that is open.

    The secrets store must already be open when `secret_plan` touches it:
    each shell asks for the master passphrase in its own way first.
    Raises `FormRefused` when it is not, or when there is no stored login
    password for sudo to copy, and `TargetsError` with the sentence when the secrets store or
    the targets file refuses the write. A refused secrets write saves
    nothing.

    A save that writes or removes one of the target's secrets says so to
    `on_secrets_replaced`'s listeners (ST42): the backend stops offering a
    secret the server refused, and a person replacing it is the one event
    that should end that.
    """
    from security import secrets

    target, problem = form_target(answer)
    if target is None:
        raise FormRefused(problem)
    new = target.name
    values, copies, remove = secret_plan(answer, old, new, stored)
    flags = stored
    if not secrets.is_unlocked() and (
            values or (secrets.exists() and (copies or remove))):
        # Saved anyway, the record would be written without them: a typed
        # secret dropped, or one left under a name no target has.
        raise FormRefused("The secrets store is locked, and this save "
                          "changes what it holds.")
    if secrets.is_unlocked():
        try:
            held = set(secrets.names())
            sudo = secret_name(new, "sudo")
            if answer.get("sudo_from_login") and sudo in copies \
                    and copies[sudo] not in held:
                raise FormRefused("There is no stored login password for "
                                  "sudo to use.")
            plan = ({k: v for k, v in copies.items() if v in held},
                    [name for name in remove if name in held])
            if values or plan[0] or plan[1]:
                secrets.update(values, plan[0], plan[1])
            held = set(secrets.names())
        except secrets.SecretsError as exc:
            raise TargetsError(f"The SSH target `{new}` was not saved: "
                               f"{exc}.") from exc
        # ST42: what this save wrote or removed under the target's name. A
        # rename's moves land here too, which is harmless: a rename of the
        # active target is a switch, and a switch forgets every quarantine.
        written = set(values) | set(plan[0]) | set(plan[1])
        touched = frozenset(suffix for suffix in SECRET_SUFFIXES
                            if secret_name(new, suffix) in written)
        if touched:
            _notify_secrets(new, touched)
        flags = tuple(secret_name(new, suffix) in held
                      for suffix in SECRET_SUFFIXES)
    elif not secrets.exists():
        flags = (False, False, False)
    saved = dataclasses.replace(target, stored=flags)
    if old is not None and old != new:
        rename(old, saved)
    else:
        put(saved)
    if answer.get("use"):
        use(new)
    return saved


def saved_words(old: Optional[str], saved: Target, answer: dict, *,
                when: str) -> str:
    """What a save did, in words -- never a value. *when* finishes "SSH
    commands go there from ...": the TUI's next command, the CLI's next
    launch."""
    parts = []
    if old is None:
        parts.append(f"Saved the new SSH target `{saved.name}` "
                     f"({saved.address}, port {saved.port})")
    elif old != saved.name:
        parts.append(f"Renamed the SSH target `{old}` to `{saved.name}` and "
                     f"saved it ({saved.address}, port {saved.port})")
    else:
        parts.append(f"Saved the SSH target `{saved.name}` ({saved.address}, "
                     f"port {saved.port})")
    typed = answer["secrets"]
    for suffix, words in SECRET_WORDS:
        if suffix == "sudo" and answer.get("sudo_from_login"):
            parts.append("sudo password set to the login password")
        elif typed.get(suffix):
            parts.append(f"{words.lower()} stored")
        elif typed.get(suffix) == "":
            parts.append(f"{words.lower()} removed")
    if not saved.host_key.strip():
        parts.append("no host key pinned yet, so commands are refused until "
                     "one is")
    sentence = ", ".join(parts) + "."
    if answer.get("use"):
        sentence += (f" It is the active target: SSH commands go there from "
                     f"{when}.")
    return sentence


def delete_question(name: str) -> tuple:
    """`(body, may_hold)`: what deleting *name* removes, for the question
    asked first (ST20, ST21), and whether the secrets store may hold any of
    its secrets -- then it must be open for the delete."""
    store = load()
    target = store.get(name)
    flags = target.stored if target is not None else (None, None, None)
    address = f" ({target.address})" if target is not None else ""
    may_hold = any(flag is not False for flag in flags)
    body = f"This removes `{name}`{address} from {store.path}"
    if may_hold:
        body += (f", and the secrets the store holds for it "
                 f"({secret_words(flags)})")
    body += "."
    if active_name() == name:
        body += (" It is the active target: SSH commands are refused, naming "
                 "/ssh, until another is picked.")
    elif store.active == name:
        body += (" It is the remembered target, so the next launch starts "
                 "with none active.")
    return body, may_hold


def delete_with_secrets(name: str) -> int:
    """Delete *name* and, with the secrets store open, its entries in the
    same step (ST20). Returns how many secrets went. Raises `TargetsError`
    with the sentence; a refused secrets write deletes nothing, and nor does
    a locked store that may hold one of them."""
    from security import secrets

    removed = []
    if (not secrets.is_unlocked() and secrets.exists()
            and delete_question(name)[1]):
        raise TargetsError(f"`{name}` was not deleted: the secrets store is "
                           f"locked, and it may hold its secrets.")
    if secrets.is_unlocked():
        ours = {secret_name(name, suffix) for suffix in SECRET_SUFFIXES}
        try:
            removed = [entry for entry in secrets.names() if entry in ours]
            if removed:
                secrets.update(remove=removed)
        except secrets.SecretsError as exc:
            raise TargetsError(f"`{name}` was not deleted: {exc}.") from exc
    if not delete(name):
        raise TargetsError(f"The SSH target `{name}` was not saved.")
    return len(removed)


def deleted_words(name: str, removed: int, was_active: bool) -> str:
    """What a delete did, in words."""
    said = f"Deleted the SSH target `{name}`"
    if removed:
        said += f" and its {removed} stored secret" + (
            "s" if removed != 1 else "")
    said += "."
    if was_active:
        said += (" No target is active now: SSH commands are refused until "
                 "one is picked with /ssh.")
    return said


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
