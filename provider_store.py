"""
provider_store.py

ROADMAP_v3 §124 (KS1-KS7). The provider entries, encrypted at rest, one store
per user -- in place of a plaintext `providers.json`.

WHAT IS ENCRYPTED, AND WHAT IS NOT (KS2). Each provider is one row of a
SQLite file at `~/.config/venastine/providers.db`. Its API key is sealed with
AES-256-GCM under a data key, with the store's id and the provider's NAME as
associated data, so a key moved onto another row fails its tag rather than
answering for the wrong provider. Everything else on the row -- the URL and the
flags (`is_v1_compatible`, `supports_stream_usage`, `echoes_reasoning`,
`accepts_images`, and any key a later version adds) -- is plain JSON. None of it
is a secret, and keeping it readable is what lets a launch list the providers
and say which have no key without unlocking anything.

WHERE THE DATA KEY LIVES (KS1). In the OS keystore -- Windows Credential
Manager, the macOS Keychain, a Linux Secret Service -- through the `keyring`
package, so nothing asks and an unattended run starts. Where there is no usable
keystore, the data key is WRAPPED under a key derived from a passphrase (scrypt,
the parameters §49's secret store measured) and the passphrase is asked for
once per launch. Which of the two a store uses is decided when it is made and
recorded in it.

WHAT THAT DEFENDS AGAINST, stated precisely because a half-understood control is
worse than none (UN4). The file leaving the machine -- a backup, a sync client,
an accidental commit -- and the CONTAINED agent, which sees the workspace mount
and nothing of the keystore. It does NOT defend against a process running as you
outside the container: the keystore decrypts for any of them, which is exactly
why §49's `/secrets` chose a passphrase instead (batch 103), and the owner chose
the trade the other way here (batch 298) for the unattended run.

THE KEYSTORE CAN HANG, AND IS GIVEN A DEADLINE (KS6). Measured on this
project's WSL Ubuntu (batch 298): `keyring` picks the Secret Service, whose
GNOME Keyring is activatable on the session bus, and `get_password` was still
blocked when killed at 20 s -- an unlock prompt with no desktop to draw it on.
Every keystore call runs on a daemon thread and is abandoned after
KEYSTORE_TIMEOUT_S; a store not yet made then falls back to the passphrase, and
one already keyed in the keystore says it cannot be opened.

NO NETWORK, NO SDK. `keyring` is imported only when a keystore is first asked
for, so a process that never uses the store -- the hosted image, a test with
`AGENT_PROVIDERS_FILE` set -- never loads it.
"""

from __future__ import annotations

import base64
import hashlib
import json
import logging
import os
import secrets as _random
import sqlite3
import threading
from collections.abc import Callable
from contextlib import closing
from typing import Optional

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

logger = logging.getLogger(__name__)

SCHEMA_VERSION = 1
KEY_BYTES = 32
NONCE_BYTES = 12
SALT_BYTES = 16

#: §49's measured scrypt parameters (security/secrets.py), and the same floor.
SCRYPT_N = 1 << 15
SCRYPT_R = 8
SCRYPT_P = 1
MIN_SCRYPT_N = 1 << 14

#: The name the data key is kept under in the OS keystore; the username half
#: is the store's own id, so two stores on one machine never share an entry.
KEYSTORE_SERVICE = "venastine-provider-store"

#: How long a keystore call may take before it is abandoned (KS6). Measured:
#: a Secret Service with no desktop never answers, and a launch must not wait
#: on it.
KEYSTORE_TIMEOUT_S = 5.0

#: Bound into the check blob, so a data key is known right before any row
#: is decrypted with it.
_CHECK = b"venastine provider store"

UNLOCK_KEYSTORE = "keystore"
UNLOCK_PASSPHRASE = "passphrase"

_SECRET_FILE_MODE = 0o600


class StoreError(Exception):
    """Anything about the store a person has to be told, worded for them."""


class StoreLocked(StoreError):
    """The store needs its passphrase and has not been given it."""


class WrongPassphrase(StoreError):
    """The passphrase does not open the store."""


class StoreUnreadable(StoreError):
    """The store, or the keystore entry behind it, cannot be used."""


class KeystoreUnavailable(StoreError):
    """No usable OS keystore answered in time."""


def store_path() -> str:
    """Call time, not import time, so tests redirect it and a moved home is
    picked up without a restart -- `core/model_windows.py`'s rule."""
    return os.path.expanduser("~/.config/venastine/providers.db")


def exists(path: Optional[str] = None) -> bool:
    return os.path.isfile(path or store_path())


# ---------------------------------------------------------------------------
# ---- The OS keystore -------------------------------------------------------
# ---------------------------------------------------------------------------

class Keystore:
    """The two calls this module makes of a keystore, and its name for the
    sentences that mention it. A test supplies its own through
    `keystore_factory`."""

    name = "the OS keystore"

    def get(self, account: str) -> Optional[str]:  # pragma: no cover
        raise NotImplementedError

    def set(self, account: str, value: str) -> None:  # pragma: no cover
        raise NotImplementedError


def _with_deadline(call: Callable, what: str):
    """Run *call* on a daemon thread and wait KEYSTORE_TIMEOUT_S for it.

    A thread that never returns is abandoned, not joined: daemon, so it does
    not hold the process open at exit. KeystoreUnavailable says why.
    """
    box: dict = {}

    def run():
        try:
            box["value"] = call()
        except BaseException as exc:  # handed to the caller below
            box["error"] = exc

    worker = threading.Thread(target=run, name="keystore", daemon=True)
    worker.start()
    worker.join(KEYSTORE_TIMEOUT_S)
    if worker.is_alive():
        raise KeystoreUnavailable(
            f"The OS keystore did not answer within {KEYSTORE_TIMEOUT_S:g} s "
            f"while {what} -- a locked keyring with no desktop to unlock it "
            f"is the usual cause.")
    if "error" in box:
        error = box["error"]
        raise KeystoreUnavailable(
            f"The OS keystore refused while {what}: "
            f"{type(error).__name__}: {error}") from error
    return box.get("value")


class _OsKeystore(Keystore):
    def __init__(self, backend) -> None:
        self._backend = backend
        self.name = _backend_name(backend)

    def get(self, account: str) -> Optional[str]:
        return _with_deadline(
            lambda: self._backend.get_password(KEYSTORE_SERVICE, account),
            "reading the provider store's key")

    def set(self, account: str, value: str) -> None:
        _with_deadline(
            lambda: self._backend.set_password(KEYSTORE_SERVICE, account,
                                               value),
            "saving the provider store's key")


def _backend_name(backend) -> str:
    module = type(backend).__module__
    if "Windows" in module:
        return "Windows Credential Manager"
    if "macOS" in module or "OS_X" in module:
        return "the macOS Keychain"
    if "SecretService" in module or "libsecret" in module:
        return "the Secret Service keyring"
    if "kwallet" in module.lower():
        return "KWallet"
    return f"the OS keystore ({type(backend).__name__})"


def usable_backend(backend) -> bool:
    """Whether *backend* is a keystore worth trusting with the data key.

    NOT `keyrings.alt`: its backends keep the secret in a file of their own,
    plaintext or under a key beside it, which is no better than the file this
    module replaces. NOT the `fail` and `null` backends, and NOT a chainer
    holding nothing -- all three are keyring's ways of saying "none". A
    priority of zero or less is keyring's own "do not use".
    """
    module = type(backend).__module__
    if module.startswith("keyrings.alt"):
        return False
    if module.startswith(("keyring.backends.fail", "keyring.backends.null")):
        return False
    if hasattr(backend, "backends") and not getattr(backend, "backends"):
        return False
    try:
        return float(getattr(backend, "priority", 0)) > 0
    except Exception:  # a backend whose priority raises is not usable
        return False


def os_keystore() -> Optional[Keystore]:
    """The machine's keystore, or None when it has none worth using."""
    try:
        import keyring
    except ImportError:
        return None
    try:
        backend = keyring.get_keyring()
    except Exception as exc:  # keyring's own discovery failing is "none"
        logger.info("No OS keystore: %s", exc)
        return None
    return _OsKeystore(backend) if usable_backend(backend) else None


#: Replaced by tests, so no test ever reaches the real keystore.
keystore_factory: Callable[[], Optional[Keystore]] = os_keystore


# ---------------------------------------------------------------------------
# ---- The file ----------------------------------------------------------------
# ---------------------------------------------------------------------------

_SCHEMA = (
    "CREATE TABLE IF NOT EXISTS meta (name TEXT PRIMARY KEY, value TEXT NOT NULL)",
    "CREATE TABLE IF NOT EXISTS providers ("
    " name TEXT PRIMARY KEY,"
    " fields TEXT NOT NULL,"
    " key_nonce BLOB,"
    " key_ct BLOB)",
)


def _create_file(path: str) -> None:
    """The database file, made 0600 before SQLite writes a byte to it.

    SQLite's unix VFS gives its journal the database file's permissions, so
    making the file first is what keeps every file of the store owner-only.
    On Windows the mode is a no-op and the profile folder's ACL protects it,
    as it does `chatgpt_auth.json` and `secrets.json`.
    """
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, _SECRET_FILE_MODE)
    os.close(fd)


def _connect(path: str) -> sqlite3.Connection:
    conn = sqlite3.connect(path, timeout=5.0, isolation_level=None)
    for statement in _SCHEMA:
        conn.execute(statement)
    return conn


def _meta(conn) -> dict:
    return dict(conn.execute("SELECT name, value FROM meta").fetchall())


def _b64(raw: bytes) -> str:
    return base64.b64encode(raw).decode("ascii")


def _unb64(text: str) -> bytes:
    return base64.b64decode(text.encode("ascii"))


def _derive(passphrase: str, salt: bytes, n: int, r: int, p: int) -> bytes:
    """scrypt with `maxmem` passed, for §49's measured reason: the default
    refuses N=2**15."""
    if n < MIN_SCRYPT_N:
        raise StoreUnreadable(
            f"The provider store asks for a key derivation weaker than this "
            f"build allows (n={n}).")
    return hashlib.scrypt(passphrase.encode("utf-8"), salt=salt, n=n, r=r,
                          p=p, dklen=KEY_BYTES, maxmem=128 * n * r * 2)


#: The wrapped key carries NO associated data, unlike §49's envelope, and
#: the mutation pass is why (batch 298). The KDF parameters and the salt are
#: inputs to the very key that opens the wrap, so an edited one derives
#: another key and fails the tag on its own
#: (`test_an_edited_parameter_fails_the_tag`); and a wrap copied in from
#: another store opens to that store's key, which the check blob -- bound
#: to THIS store's id -- refuses before any row is read. Both bindings were
#: written here first, and neither could ever decide an outcome. The floor
#: (MIN_SCRYPT_N) is what refuses a weakened parameter before anything is
#: derived.
_WRAP_AAD = None


def _row_aad(store_id: str, name: str) -> bytes:
    return f"{store_id}\x00{name}".encode()


# ---------------------------------------------------------------------------
# ---- Making and opening ------------------------------------------------------
# ---------------------------------------------------------------------------

#: The data key of each store this process has opened, by path.
_open_keys: dict = {}
_lock = threading.Lock()


def unlock_method(path: Optional[str] = None) -> Optional[str]:
    """`keystore`, `passphrase`, or None for a store that does not exist."""
    path = path or store_path()
    if not exists(path):
        return None
    with closing(_connect(path)) as conn:
        return _meta(conn).get("unlock")


def keystore_name(path: Optional[str] = None) -> str:
    """What the sentences call where this store's key is kept."""
    if unlock_method(path) == UNLOCK_PASSPHRASE:
        return "a passphrase"
    store = keystore_factory()
    return store.name if store is not None else "the OS keystore"


def is_open(path: Optional[str] = None) -> bool:
    return (path or store_path()) in _open_keys


def close_all() -> None:
    """Forget every data key this process holds (tests, and quit)."""
    with _lock:
        _open_keys.clear()


def create(passphrase: Optional[str] = None, *,
           path: Optional[str] = None) -> str:
    """Make an empty store and open it; return how it is unlocked.

    The keystore when there is one that answers (KS1); otherwise
    *passphrase*, and StoreLocked when there is none to use.
    """
    path = path or store_path()
    if exists(path):
        raise StoreError(f"{path} already exists.")
    data_key = AESGCM.generate_key(bit_length=KEY_BYTES * 8)
    store_id = _random.token_hex(16)
    meta = {"version": str(SCHEMA_VERSION), "store_id": store_id}

    keystore = keystore_factory()
    method = None
    if keystore is not None:
        try:
            keystore.set(store_id, _b64(data_key))
            if keystore.get(store_id) == _b64(data_key):
                method = UNLOCK_KEYSTORE
                meta["keystore"] = keystore.name
        except KeystoreUnavailable as exc:
            logger.warning("%s The provider store will use a passphrase.",
                           exc)
    if method is None:
        if not passphrase:
            raise StoreLocked(
                "This machine has no OS keystore that answers, so the "
                "provider store needs a passphrase to be made.")
        salt = _random.token_bytes(SALT_BYTES)
        kek = _derive(passphrase, salt, SCRYPT_N, SCRYPT_R, SCRYPT_P)
        nonce = _random.token_bytes(NONCE_BYTES)
        wrapped = AESGCM(kek).encrypt(
            nonce, data_key, _WRAP_AAD)
        meta.update({"salt": _b64(salt), "n": str(SCRYPT_N),
                     "r": str(SCRYPT_R), "p": str(SCRYPT_P),
                     "wrap_nonce": _b64(nonce), "wrapped": _b64(wrapped)})
        method = UNLOCK_PASSPHRASE
    meta["unlock"] = method
    check_nonce = _random.token_bytes(NONCE_BYTES)
    meta["check_nonce"] = _b64(check_nonce)
    meta["check"] = _b64(AESGCM(data_key).encrypt(
        check_nonce, _CHECK, store_id.encode("utf-8")))

    _create_file(path)
    with closing(_connect(path)) as conn:
        conn.execute("BEGIN IMMEDIATE")
        conn.executemany("INSERT INTO meta (name, value) VALUES (?, ?)",
                         sorted(meta.items()))
        conn.execute("COMMIT")
    with _lock:
        _open_keys[path] = data_key
    return method


def open_store(passphrase: Optional[str] = None, *,
               path: Optional[str] = None) -> None:
    """Open an existing store for this process.

    Keystore stores open with no argument. A passphrase store raises
    StoreLocked without one and WrongPassphrase with the wrong one.
    """
    path = path or store_path()
    if path in _open_keys:
        return
    if not exists(path):
        raise StoreError(f"There is no provider store at {path}.")
    with closing(_connect(path)) as conn:
        meta = _meta(conn)
    store_id = meta.get("store_id", "")
    method = meta.get("unlock")
    if method == UNLOCK_KEYSTORE:
        keystore = keystore_factory()
        if keystore is None:
            raise StoreUnreadable(
                f"The provider store at {path} keeps its key in "
                f"{meta.get('keystore', 'the OS keystore')}, which this "
                f"session cannot reach.")
        encoded = keystore.get(store_id)
        if not encoded:
            raise StoreUnreadable(
                f"{keystore.name} no longer holds the key of the provider "
                f"store at {path}.")
        data_key = _unb64(encoded)
    elif method == UNLOCK_PASSPHRASE:
        if not passphrase:
            raise StoreLocked("The provider store needs its passphrase.")
        try:
            n, r, p = int(meta["n"]), int(meta["r"]), int(meta["p"])
            kek = _derive(passphrase, _unb64(meta["salt"]), n, r, p)
            data_key = AESGCM(kek).decrypt(
                _unb64(meta["wrap_nonce"]), _unb64(meta["wrapped"]),
                _WRAP_AAD)
        except InvalidTag:
            raise WrongPassphrase(
                "That passphrase does not open the provider store.") from None
        except (KeyError, ValueError) as exc:
            raise StoreUnreadable(
                f"The provider store at {path} is damaged ({exc}).") from None
    else:
        raise StoreUnreadable(
            f"The provider store at {path} does not say how it is unlocked.")
    try:
        AESGCM(data_key).decrypt(_unb64(meta["check_nonce"]),
                                 _unb64(meta["check"]),
                                 store_id.encode("utf-8"))
    except (InvalidTag, KeyError, ValueError):
        raise StoreUnreadable(
            f"The key for the provider store at {path} does not open it.") \
            from None
    with _lock:
        _open_keys[path] = data_key


def _require_open(path: str) -> tuple[bytes, str]:
    data_key = _open_keys.get(path)
    if data_key is None:
        raise StoreLocked("The provider store is not open.")
    with closing(_connect(path)) as conn:
        store_id = _meta(conn).get("store_id", "")
    return data_key, store_id


# ---------------------------------------------------------------------------
# ---- Rows --------------------------------------------------------------------
# ---------------------------------------------------------------------------

def entries(*, path: Optional[str] = None,
            with_keys: bool = True) -> dict:
    """Every provider, `{name: entry}`, in the `providers.json` shape:
    `API_URL`, `API_KEY` and the flags.

    *with_keys* False reads no key at all and needs no open store: each entry
    then carries `API_KEY` only as `""` or the marker `has_key` says is there,
    for a launch that has to list providers before anything is unlocked.
    """
    path = path or store_path()
    if not exists(path):
        return {}
    with closing(_connect(path)) as conn:
        rows = conn.execute(
            "SELECT name, fields, key_nonce, key_ct FROM providers "
            "ORDER BY name").fetchall()
    data_key = store_id = None
    if with_keys and any(row[3] for row in rows):
        data_key, store_id = _require_open(path)
    result = {}
    for name, fields, nonce, ct in rows:
        entry = json.loads(fields)
        if not isinstance(entry, dict):
            entry = {}
        if ct and data_key is not None:
            try:
                entry["API_KEY"] = AESGCM(data_key).decrypt(
                    nonce, ct, _row_aad(store_id, name)).decode("utf-8")
            except InvalidTag:
                raise StoreUnreadable(
                    f"{name}'s key in the provider store does not decrypt -- "
                    f"the row was changed or moved.") from None
        else:
            entry["API_KEY"] = ""
        entry_has_key = bool(ct)
        if not with_keys:
            entry["has_key"] = entry_has_key
        result[name] = entry
    return result


def put(name: str, fields: dict, *, key: Optional[str] = None,
        keep_key: bool = False, path: Optional[str] = None) -> None:
    """Write *name*'s row: its non-secret *fields* and its key.

    *key* None with *keep_key* keeps the stored key as it is; `""` stores
    none. `API_KEY` in *fields* is ignored -- the key goes in *key* or not at
    all, so a caller cannot write it in the clear by accident.
    """
    path = path or store_path()
    data_key, store_id = _require_open(path)
    plain = {k: v for k, v in fields.items() if k not in ("API_KEY", "has_key")}
    text = json.dumps(plain, sort_keys=True)
    with closing(_connect(path)) as conn:
        conn.execute("BEGIN IMMEDIATE")
        try:
            if key is None and keep_key:
                updated = conn.execute(
                    "UPDATE providers SET fields = ? WHERE name = ?",
                    (text, name)).rowcount
                if not updated:
                    conn.execute(
                        "INSERT INTO providers (name, fields) VALUES (?, ?)",
                        (name, text))
            else:
                nonce = ct = None
                if key:
                    nonce = _random.token_bytes(NONCE_BYTES)
                    ct = AESGCM(data_key).encrypt(
                        nonce, key.encode("utf-8"), _row_aad(store_id, name))
                conn.execute(
                    "INSERT INTO providers (name, fields, key_nonce, key_ct) "
                    "VALUES (?, ?, ?, ?) ON CONFLICT(name) DO UPDATE SET "
                    "fields = excluded.fields, key_nonce = excluded.key_nonce, "
                    "key_ct = excluded.key_ct",
                    (name, text, nonce, ct))
            conn.execute("COMMIT")
        except BaseException:
            conn.execute("ROLLBACK")
            raise


def delete(name: str, *, path: Optional[str] = None) -> bool:
    """Remove *name*'s row whole. True if there was one."""
    path = path or store_path()
    if not exists(path):
        return False
    with closing(_connect(path)) as conn:
        conn.execute("BEGIN IMMEDIATE")
        gone = conn.execute("DELETE FROM providers WHERE name = ?",
                            (name,)).rowcount
        conn.execute("COMMIT")
    return bool(gone)
