import json
import logging
import os
import shutil
from typing import Optional

# Root modules importing root modules: no new edge, and json_store.py's
# docstring names `credentials` among the things already imported from
# everywhere for that reason. `provider_store` is a root module beside it.
import provider_store
from json_store import write_json_atomic

logger = logging.getLogger(__name__)

# #24. Resolved at IMPORT time, exactly like its four siblings --
# config.DB_PATH / OUTPUT_DIR / WORKSPACE_DIR and logging_setup's log
# file are all `os.environ.get(NAME, default)` evaluated once -- so a
# test can still redirect it by monkeypatching the attribute, and a
# user can point it anywhere with AGENT_PROVIDERS_FILE before launch.
# The default stays CWD-relative on purpose: for a repo-local tool,
# per-checkout state is what you want, and repo-relative would share
# one key file across every clone on the machine.
#
# ROADMAP_v3 §124 (KS3). NONE BY DEFAULT since batch 298: unnamed, provider
# entries live in the encrypted store (`provider_store.py`), one per user,
# and an old `providers.json` is imported into it and deleted at launch
# (KS4). NAMED, the file is read and written exactly as before, in the
# clear -- the route for a deployment that hands the harness its keys (the
# hosted supervisor writes one per session), for CI, and for a run that
# must start where no keystore answers and no one can type a passphrase.
# Every reader asks `using_store()` rather than testing this for a path.
LLM_PROVIDERS_FILE = os.environ.get("AGENT_PROVIDERS_FILE") or None

#: The file an unnamed launch imports from (KS4): the shared one in
#: `~/.config/venastine`, which the launchers used to point at. The old
#: cwd-relative default by this name is named at launch and not imported
#: since ROADMAP_v3 §147 (LI1).
LEGACY_FILE_NAME = "providers.json"


def using_store() -> bool:
    """Whether provider entries live in the encrypted store (KS3).

    The ATTRIBUTE, not the environment, so a test's monkeypatch of
    LLM_PROVIDERS_FILE chooses the file route the way a user's variable does.
    """
    return LLM_PROVIDERS_FILE is None


def storage_path() -> str:
    """The file that holds provider entries, whichever route is in use."""
    return provider_store.store_path() if using_store() else LLM_PROVIDERS_FILE


def location() -> str:
    """Where provider entries are, for a sentence."""
    if using_store():
        return f"the encrypted provider store ({provider_store.store_path()})"
    return LLM_PROVIDERS_FILE


def source_exists() -> bool:
    """Whether anything is there to hold providers -- the file, or the store."""
    if using_store():
        return provider_store.exists()
    return os.path.exists(LLM_PROVIDERS_FILE)


#: Why the store is not open this session, when it is not (KS5): said at
#: launch, and by the check that a provider has a credential.
_store_problem = None


def store_problem():
    return _store_problem


def no_providers_message() -> str:
    """The error for "the file itself is not there" (#24).

    ONE wording, used by both raisers -- api_initialization (the one
    every user actually meets) and load_credentials below -- so the two
    cannot drift apart the way their old messages already had.

    Batch 35: the LOCATION clause is conditional now, because the path is
    no longer always cwd-relative. AGENT_PROVIDERS_FILE has always accepted
    an absolute path, and the npm launcher sets one when the working
    directory has no providers.json of its own. Naming os.getcwd()
    unconditionally then reported a directory the code never looked in and
    sent the user to create the file in the wrong place -- the exact class
    of defect #24 was filed about, reintroduced by a path it did not
    anticipate. An absolute path is already the whole answer and needs no
    second location.
    """
    if using_store():
        return ("No providers configured yet. /providers adds one in the "
                "TUI, and /connect signs in or takes a pasted key; their keys "
                "are kept in the encrypted provider store "
                f"({provider_store.store_path()}). Or name a plaintext file "
                "with AGENT_PROVIDERS_FILE -- copy providers.json.example.")
    if os.path.isabs(LLM_PROVIDERS_FILE):
        found = f"No providers configured: {LLM_PROVIDERS_FILE} was not found."
    else:
        found = (
            f"No providers configured: {LLM_PROVIDERS_FILE} was not found in "
            f"{os.getcwd()!r}."
        )
    return (
        f"{found} Copy providers.json.example to "
        f"{LLM_PROVIDERS_FILE} and add your API key."
    )


def unknown_provider_message(provider_name: str, providers: dict) -> str:
    """The error for "the file is there, this provider is not in it" (#24).

    Names the configured set exactly like /model's refusal does, so the
    typo is answered where it was made rather than two layers later.
    """
    configured = ", ".join(sorted(providers)) or "none"
    return (
        f"Unknown provider: {provider_name}. Configured: {configured} "
        f"({'store' if using_store() else 'file'}: {storage_path()})."
    )


# ROADMAP_v3 §79 (HD5). Providers connected for THIS PROCESS ONLY, never
# written anywhere. A shared hosted demo runs every visitor in one container
# as one Unix user, so a key in a file is a key one bug away from the next
# visitor; a key in this dict lives as long as the session's process does.
# Entries here win over the file's, and the file is never told about them.
_SESSION_PROVIDERS: dict = {}


def set_session_provider(provider_name: str, entry: dict) -> None:
    """Connect a provider for this process without writing it to disk (HD5).

    A COPY is stored, so the caller's dict cannot change it afterwards.
    """
    _SESSION_PROVIDERS[provider_name] = dict(entry)


def clear_session_providers() -> None:
    _SESSION_PROVIDERS.clear()


def session_provider_names() -> frozenset:
    """The providers connected for this process only (HD5): listed, never
    written, so /providers shows them and edits none."""
    return frozenset(_SESSION_PROVIDERS)


def _load_file_data() -> dict:
    """The persisted entries: the store's, or the named file's.

    A store that is not open this session (KS5) still lists its providers,
    keys left out and `has_key` saying which had one, so launch can name
    them and say why their keys are missing rather than calling them absent.
    """
    if using_store():
        try:
            return provider_store.entries(
                with_keys=provider_store.is_open())
        except provider_store.StoreError as exc:
            logger.warning("%s", exc)
            return provider_store.entries(with_keys=False)
    if not os.path.exists(LLM_PROVIDERS_FILE):
        return {}
    # utf-8-sig: a file a Windows editor saved with a BOM (§130, PL5).
    with open(LLM_PROVIDERS_FILE, encoding="utf-8-sig") as file:
        return json.load(file)


def load_provider_data() -> dict:
    """Every configured provider: the file's entries, with any connected for
    this session only laid over them (HD5).

    Callers get fresh dicts each time, so mutating the answer changes
    neither the file nor the session's entries. `save_credentials` reads the
    FILE alone, which is what keeps a session-only key from being written
    back by the next save of some other provider.
    """
    data = _load_file_data()
    for name, entry in _SESSION_PROVIDERS.items():
        data[name] = dict(entry)
    return data


# 0600 -- owner read/write, nobody else. This file holds every LLM
# provider's API key in cleartext, and a bare open(path, "w") left its
# protection to the process umask: 0644 under the common default, i.e.
# readable by every other account on the machine (#19).
#
# The blast radius of a credential file is not the file; it is the paid
# API account behind it. Every comparable tool treats one as 0600
# (~/.aws/credentials, ~/.docker/config.json, ~/.ssh/id_*), and OpenSSH
# goes further and REFUSES a group-readable private key.
_SECRET_FILE_MODE = 0o600


def _write_secret_json(path: str, data: dict) -> None:
    """Write JSON to a file created 0600, never world-readable even briefly,
    and never half-written.

    0600 AT CREATION, NOT open() followed by os.chmod. A post-write chmod
    leaves a window in which the key is on disk with the umask's
    permissions -- short, but it is exactly the window an attacker with
    local read access is waiting for, and closing it costs one line.
    `write_json_atomic` applies the mode to the TEMP file, which is the
    same property: `os.replace` carries it across, and the key is never on
    disk under the umask's permissions at any point.

    WINDOWS: POSIX mode bits do not apply, and the mode argument only
    controls the read-only flag there. This is a no-op on Windows rather
    than a wrong-op; the file's protection comes from the ACL on the user
    profile directory instead. The tests skip accordingly, and the CI
    container is where the assertion actually runs.

    ATOMIC SINCE BATCH 108, and this was the older half of the same defect.
    It wrote `O_TRUNC` straight over the live file, so a crash, a full disk
    or a kill between the truncate and the flush destroyed every stored
    provider key at once -- and unlike the secrets store, this file ships
    in use for every user who has ever saved a credential. `json_store.py`
    was extracted to delete exactly this pattern and says so; the two files
    holding credentials were the last two stores in the project still
    carrying a private copy of it.
    """
    write_json_atomic(path, data, mode=_SECRET_FILE_MODE, indent=2)


def _write_provider_data(provider_data: dict) -> None:
    _write_secret_json(LLM_PROVIDERS_FILE, provider_data)


def save_credentials(
    provider_name: str,
    api_key: str,
    api_url: str = "",
    is_v1_compatible: bool = True,
    supports_stream_usage: bool = False,
) -> None:
    # The FILE, never the merged view: a session-only entry (HD5) read here
    # would be written to disk by this save.
    if using_store():
        _store_save(provider_name, api_key, api_url, is_v1_compatible,
                    supports_stream_usage)
        return
    provider_data = _load_file_data()

    if provider_name in provider_data:
        provider_data[provider_name]["API_KEY"] = api_key
        if api_url:
            provider_data[provider_name]["API_URL"] = api_url
        provider_data[provider_name]["is_v1_compatible"] = is_v1_compatible
        provider_data[provider_name]["supports_stream_usage"] = supports_stream_usage
    else:
        provider_data[provider_name] = {
            "API_KEY": api_key,
            "API_URL": api_url,
            "is_v1_compatible": is_v1_compatible,
            "supports_stream_usage": supports_stream_usage,
        }

    _write_provider_data(provider_data)


def forget_key(provider_name: str) -> "str | None":
    """Remove `provider_name`'s key; say where it was (ROADMAP_v3 §83, CG13).

    `/disconnect`'s one writer. A session-only entry (HD5) is dropped whole,
    since it exists only to carry the key, and the file is not touched --
    a shared deployment never writes it. Otherwise the file entry's
    `API_KEY` is blanked and EVERY OTHER FIELD STAYS: the URL, the two
    flags, `echoes_reasoning`, `accepts_images` -- exactly what
    `save_credentials` keeps when a key is replaced, so a later `/connect`
    comes back to the same entry. Returns "session", "file", or None when
    there was no key to forget.
    """
    if _SESSION_PROVIDERS.pop(provider_name, None) is not None:
        return "session"
    if using_store():
        entry = provider_store.entries(with_keys=False).get(provider_name)
        if not entry or not entry.get("has_key"):
            return None
        _require_store()
        provider_store.put(provider_name, entry, key="")
        return "file"
    provider_data = _load_file_data()
    entry = provider_data.get(provider_name)
    if not entry or not entry.get("API_KEY"):
        return None
    entry["API_KEY"] = ""
    _write_provider_data(provider_data)
    return "file"


def load_credentials(provider_name: str) -> tuple[str, str]:
    provider_data = load_provider_data()
    # #24. The two failure modes say different things now -- "the file is
    # not there" is a setup problem with a one-line remedy; "the provider
    # is not in it" is a typo. Same builders api_initialization uses.
    if not provider_data and not source_exists():
        raise ValueError(no_providers_message())
    if provider_name not in provider_data:
        raise ValueError(unknown_provider_message(provider_name, provider_data))

    entry = provider_data[provider_name]
    return entry["API_KEY"], entry.get("API_URL", "")


def turn_on(flag: str, provider_name: str) -> str:
    """How a person turns *flag* on for one provider, for the middle of a
    sentence.

    One wording for the two messages that ask for it, §95's hint and §152's
    error, and it names where the entry IS (batch 329): in the store, the
    command that edits it, because the store is not a file anyone opens.
    """
    if using_store():
        return (f"turn on {flag} for {provider_name} in {location()} with "
                f"/providers in the TUI")
    return f"set \"{flag}\": true for {provider_name} in {location()}"


def missing_key_message(provider_name: str) -> str:
    """The one wording for "configured, but with an empty API_KEY".

    Extracted in batch 44 for the reason no_providers_message() was: /model
    carried its own copy, naming providers.json literally where this file
    names LLM_PROVIDERS_FILE, so the same fact read differently at launch
    and at a switch -- while tui/app.py's comment beside the launch render
    already claimed they were "the same fact at both moments". WARN-only at
    both call sites: a local OpenAI-compatible endpoint legitimately takes
    no key, and refusing would block a real configuration.
    """
    return (f"{provider_name} has no API_KEY in {location()} "
            f"— calls will fail unless it is a local endpoint that "
            f"needs none.")


def empty_key_refusal(provider_name: str) -> str:
    """What a SEND says when a provider that cannot go keyless has no key.

    missing_key_message is the launch and /model WARNING, and its "unless it
    is a local endpoint" is true there. This is the refusal at the moment a
    client would be built, for a provider with no local-endpoint case at all
    (batch 234: ANTHROPIC). anthropic 0.116.0 refused an empty key itself
    with a TypeError naming the problem; 2.x builds `Authorization: Bearer `,
    httpx2 refuses that header before anything is sent, and the SDK reports
    it as "Connection error." -- which core/provider_errors.py rightly
    treats as transient, so it was retried as a network blip.
    """
    where = ("Add it with /providers or "
             if using_store() else "Add the key there, or with ")
    return (f"{provider_name} has no API_KEY in {location()}, and its "
            f"SDK cannot send a request without one. {where}"
            f"/connect {provider_name.lower()} in the TUI.")


def missing_credential_message(provider_name: str,
                               entry: dict) -> "str | None":
    """What to say when `provider_name` has nothing to authenticate with, or
    None when it has something. The ONE test, for launch and for every
    command that switches a provider.

    A key for every provider but one. The ChatGPT plan's entry holds no key
    BY DESIGN (ROADMAP_v3 §83, CG20) and its credential is the sign-in in
    `chatgpt_auth.json`, so testing the key said "calls will fail" -- in
    red, at launch and after each `/model CHATGPT` -- about a plan that was
    signed in and answering (batch 189, the owner's live check). Three call
    sites each tested the key on their own, which is why one fix here rather
    than three there.

    On a hosted deployment the plan has no credential at all (CG1): the
    answer there is why, never "/connect chatgpt signs in", which that
    deployment refuses (batch 195). Signed in or not -- a token file
    carried onto one still cannot reach the plan (core/client.py).
    """
    if provider_name == "CHATGPT":
        # Imported here: core.chatgpt_auth imports this module.
        from core import chatgpt_auth
        from security import hosted

        if hosted.is_hosted():
            return chatgpt_auth.LOCAL_ONLY
        if chatgpt_auth.status().signed_in:
            return None
        return ("The ChatGPT plan is not signed in, so CHATGPT cannot answer. "
                "/connect chatgpt signs in.")
    if entry.get("API_KEY"):
        return None
    if entry.get(provider_store.KEY_UNREADABLE):
        # ROADMAP_v3 §130 (PL1). The store is open; this row is not.
        return (f"{provider_name}'s key in {location()} does not decrypt -- "
                f"its row was changed or moved -- so it is not used. Enter "
                f"the key again with /providers.")
    if entry.get("has_key"):
        # KS5: the key is there, in a store this session could not open.
        return (f"{provider_name}'s key is in {location()}, which is not open "
                f"this session: {_store_problem or 'it was not unlocked'}")
    return missing_key_message(provider_name)


def provider_startup_issues(provider_name: str) -> list:
    """What launch should say about the provider setup, before either
    shell starts (#138).

    The same three checks /model performs on a switch -- file present,
    provider configured, a credential present (a key, or for the ChatGPT
    plan its sign-in: `missing_credential_message`) -- applied at the moment the user
    chose the provider, instead of at the first model call, which is a
    dead end away from the mistake that caused it. WARN-ONLY, never a
    refusal: an OpenAI-compatible endpoint running locally legitimately
    takes no key (the reason /model warns there too), and refusing would
    block a real configuration.

    Empty list means healthy and says NOTHING -- silence is the healthy
    case's whole UX. Plain sentences, no prefix: rendering is the
    shell's (CLI prints, TUI write_error), so one wording reaches both.
    """
    providers = load_provider_data()
    if not providers and not source_exists():
        return ([_store_problem] if using_store() and _store_problem
                else [no_providers_message()])
    if provider_name not in providers:
        return [unknown_provider_message(provider_name, providers)]
    message = missing_credential_message(provider_name,
                                         providers[provider_name])
    return [message] if message else []


# ===========================================================================
# ---- The encrypted store (ROADMAP_v3 §124) --------------------------------
# ===========================================================================

def _require_store() -> None:
    """Open, or make, the store for a write, or raise a StoreError saying
    why it cannot be (KS5).

    Launch has already tried (`prepare_store`), so this is the path for a
    write that arrives after a launch that could not -- or, with a keystore,
    for the first write ever, which makes the store with no question.
    """
    if provider_store.is_open():
        return
    if provider_store.exists():
        provider_store.open_store()
        return
    provider_store.create()


def _plain_fields(entry: dict) -> dict:
    return {k: v for k, v in entry.items()
            if k not in provider_store.NOT_FIELDS}


def _store_save(provider_name: str, api_key: str, api_url: str,
                is_v1_compatible: bool, supports_stream_usage: bool) -> None:
    """`save_credentials` for the store: the same fields, kept the same way.

    An existing entry keeps every field it has -- `echoes_reasoning`,
    `accepts_images` and any other -- and takes a new URL only when one is
    given, exactly as the file route does.
    """
    _require_store()
    existing = provider_store.entries(with_keys=False).get(provider_name)
    if existing is not None:
        fields = _plain_fields(existing)
        if api_url:
            fields["API_URL"] = api_url
        fields["is_v1_compatible"] = is_v1_compatible
        fields["supports_stream_usage"] = supports_stream_usage
    else:
        fields = {"API_URL": api_url, "is_v1_compatible": is_v1_compatible,
                  "supports_stream_usage": supports_stream_usage}
    provider_store.put(provider_name, fields, key=api_key)


def _shared_file() -> str:
    """The shared plaintext file in `~/.config/venastine`, read at call time
    so a test's HOME is honoured."""
    return os.path.expanduser(
        os.path.join("~", ".config", "venastine", LEGACY_FILE_NAME))


def legacy_files() -> list:
    """The plaintext file an unnamed launch imports (KS4), if it exists.

    Only the shared one in `~/.config/venastine`, which the launchers used
    to point AGENT_PROVIDERS_FILE at. NOT THE LAUNCH FOLDER'S (ROADMAP_v3
    §147, LI1, the owner's choice): since §123 the launch folder is the
    workspace by default, which the agent writes, and an entry imported
    from it would stay in the store after the session, under a name the
    user may later pick. `launch_folder_file` names one instead.
    """
    real = os.path.realpath(_shared_file())
    return [real] if os.path.isfile(real) else []


def launch_folder_file() -> Optional[str]:
    """A providers file in the launch folder, which is not imported, or None
    (ROADMAP_v3 §147, LI2).

    None also when the launch folder IS `~/.config/venastine`, where the
    file is the shared one and imported, and when the file is empty or not
    provider-shaped: another program's file of that name is not this
    harness's to mention (§130, PL5).
    """
    real = os.path.realpath(os.path.abspath(LEGACY_FILE_NAME))
    if (not os.path.isfile(real)
            or real == os.path.realpath(_shared_file())):
        return None
    try:
        with open(real, encoding="utf-8-sig") as handle:
            data = json.load(handle)
    except (OSError, ValueError):
        return None
    return real if data and _provider_shaped(data) else None


def not_imported_line(path: str) -> str:
    """What a launch says about the launch folder's file (LI2): that it was
    left alone, why, and how the user imports it if it is theirs."""
    return (f"[providers] {path} is not imported: the launch folder is "
            f"where the agent works, so a file there may not be yours. If it "
            f"is, move it to {os.path.dirname(_shared_file())} and launch "
            f"again to import it.")


def _same(entry: dict, other: dict) -> bool:
    return (_plain_fields(entry) == _plain_fields(other)
            and (entry.get("API_KEY") or "") == (other.get("API_KEY") or ""))


def migrate_legacy(files=None) -> list:
    """Import each plaintext file into the open store, read it back, delete
    it, and say so (KS4). Returns the lines a launch shows.

    AN ENTRY THE STORE ALREADY HAS is not overwritten. Where the two agree,
    or the file's copy only lacks the store's key, nothing is lost and the
    file goes. Where the file holds something the store does not -- a
    different key, a different URL -- the file is KEPT and named, so a key
    is never deleted unread: deleting it is the point of the migration,
    and doing it to a key nobody has seen would be the one way it could
    lose one.

    THE ChatGPT SIGN-IN MOVES TOO. `chatgpt_auth.json` lives beside the
    provider entries (`core/chatgpt_auth.auth_path`), so one left beside the
    imported file is moved beside the store when none is there yet -- else
    the import would sign the plan out. Only ever from beside a file
    `legacy_files` returned, so never from the launch folder (ROADMAP_v3
    §147, LI3): a sign-in planted there would sign the harness into someone
    else's account.

    ONLY A FILE THIS HARNESS WROTE (ROADMAP_v3 §130, PL5). `providers.json`
    in the launch folder may be another program's, and the import ends by
    deleting it: every entry must look like a provider's
    (`_provider_shaped`), and an empty file is left alone.

    NEVER RAISES (PL4). Each file is imported on its own, and one that fails
    part way -- a full disk, a read-only store, a sign-in that will not move
    -- is named and KEPT, so the next launch tries again; it used to escape
    `prepare_store` and end the launch with a traceback.
    """
    files = legacy_files() if files is None else files
    lines = []
    for path in files:
        try:
            lines.extend(_migrate_one(path))
        except Exception as exc:  # noqa: BLE001 -- PL4, above
            lines.append(f"[providers] could not import {path} "
                         f"({type(exc).__name__}: {exc}); it is left where "
                         f"it is, and the next launch tries again.")
    return lines


#: The keys an entry of a providers file carries, one at least (PL5): an
#: entry with none of them is another program's.
_PROVIDER_KEYS = frozenset({"API_KEY", "API_URL", "is_v1_compatible",
                            "supports_stream_usage"})


def _provider_shaped(data) -> bool:
    """Whether *data* is a providers file: a JSON object whose every entry
    is an object naming a key, a URL or a flag (ROADMAP_v3 §130, PL5). One
    that parsed as an object of objects -- another tool's settings -- was
    imported as rows and deleted."""
    return (isinstance(data, dict)
            and all(isinstance(entry, dict)
                    and not _PROVIDER_KEYS.isdisjoint(entry)
                    for entry in data.values()))


def _migrate_one(path: str) -> list:
    """`migrate_legacy` for one file; may raise, which the caller names."""
    try:
        # utf-8-sig: a file a Windows editor saved with a BOM never
        # imported, and the store was made empty beside it (PL5).
        with open(path, encoding="utf-8-sig") as handle:
            data = json.load(handle)
    except (OSError, ValueError) as exc:
        return [f"[providers] could not read {path} to import it "
                f"({exc}); it is left where it is."]
    if data == {}:
        return []
    if not _provider_shaped(data):
        return [f"[providers] {path} is not a providers file this harness "
                f"wrote -- not every entry names an API_KEY, an API_URL or "
                f"a flag -- so nothing in it is imported and it is left "
                f"where it is."]
    stored = provider_store.entries()
    # PL1, the owner's rule: a row whose key does not decrypt is not
    # written over from the file, and the file is KEPT and named while one
    # is in the store -- deleting plaintext keys while the store is damaged
    # is the one way this import could lose one. The rest is imported.
    unreadable = sorted(name for name, entry in stored.items()
                        if entry.get(provider_store.KEY_UNREADABLE))
    kept, imported = [], []
    for name, entry in data.items():
        have = stored.get(name)
        key = entry.get("API_KEY") or ""
        if have is None:
            provider_store.put(name, _plain_fields(entry), key=key)
            imported.append((name, entry))
        elif have.get(provider_store.KEY_UNREADABLE):
            continue
        elif _same(entry, have):
            continue
        elif (_plain_fields(entry) == _plain_fields(have) and not key):
            continue
        elif (_plain_fields(entry) == _plain_fields(have)
              and not have.get("API_KEY")):
            provider_store.put(name, _plain_fields(entry), key=key)
            imported.append((name, entry))
        else:
            kept.append(name)
    after = provider_store.entries()
    lost = [name for name, entry in imported
            if not _same(entry, after.get(name, {}))]
    if lost:
        return [f"[providers] {', '.join(lost)} did not read back from the "
                f"store as {path} has it; the file is left where it is."]
    if unreadable:
        differ = (f"{', '.join(sorted(kept))} differ from what the store "
                  f"already holds, and " if kept else "")
        return [f"[providers] imported {len(imported)} of {len(data)} from "
                f"{path}. {differ}the stored key of {', '.join(unreadable)} "
                f"does not decrypt, so the file is kept: enter that key "
                f"again with /providers, then delete it."]
    if kept:
        return [f"[providers] imported {len(imported)} of {len(data)} from "
                f"{path}. {', '.join(sorted(kept))} differ from what the "
                f"store already holds, so the file is kept: compare them "
                f"with /providers, then delete it."]
    _move_chatgpt_sign_in(path)
    os.remove(path)
    return [f"[providers] moved {len(imported)} provider"
            f"{'' if len(imported) == 1 else 's'} from {path} into "
            f"{location()}, unlocked by {provider_store.keystore_name()}; "
            f"the plaintext file is deleted."]


def _move_chatgpt_sign_in(legacy_path: str) -> None:
    source = os.path.join(os.path.dirname(legacy_path), "chatgpt_auth.json")
    target = os.path.join(os.path.dirname(provider_store.store_path()),
                          "chatgpt_auth.json")
    if (os.path.realpath(source) == os.path.realpath(target)
            or not os.path.isfile(source) or os.path.exists(target)):
        return
    os.makedirs(os.path.dirname(target), exist_ok=True)
    shutil.move(source, target)


#: How many wrong passphrases a launch takes before it goes on locked.
PASSPHRASE_TRIES = 3
#: The shortest passphrase a store is made with.
MIN_PASSPHRASE = 8


def prepare_store(ask=None) -> list:
    """Open (or make) the store at launch and import any old file (KS4, KS5).

    *ask* is the shell's masked prompt, `ask(prompt) -> str | None`, or None
    where no one can type. Returns the lines the launch shows. Never raises:
    a store that cannot open leaves `store_problem()` saying why, and the
    launch goes on, as it does for a missing key.
    """
    global _store_problem
    _store_problem = None
    if not using_store():
        return []
    legacy = legacy_files()
    stray = launch_folder_file()
    notes = [not_imported_line(stray)] if stray else []
    try:
        if provider_store.exists() and provider_store.is_partial():
            # ROADMAP_v3 §130 (PL3): a store an interrupted create left
            # before this batch -- nothing in it -- is made again.
            provider_store.discard_partial()
        if provider_store.exists():
            _open_existing(ask)
        else:
            _make_new(ask)
    except Exception as exc:  # noqa: BLE001 -- KS5: never fail a launch
        # PL4. A StoreError says what is wrong in its own words. Anything
        # else -- a keystore entry that is not base64, a database that will
        # not open -- escaped the launch with a traceback.
        said = (str(exc) if isinstance(exc, provider_store.StoreError)
                else f"The provider store could not be opened "
                     f"({type(exc).__name__}: {exc}).")
        _store_problem = (
            f"{said} Provider keys are not available this session; name a "
            f"plaintext file with AGENT_PROVIDERS_FILE to run without the "
            f"store.")
        lines = [f"[providers] {_store_problem}"]
        if legacy:
            lines.append(f"[providers] {', '.join(legacy)} not imported, and "
                         f"left where it is.")
        return lines + notes
    return (migrate_legacy(legacy) if legacy else []) + notes


def _open_existing(ask) -> None:
    if provider_store.unlock_method() != provider_store.UNLOCK_PASSPHRASE:
        provider_store.open_store()
        return
    if ask is None:
        raise provider_store.StoreLocked(
            "The provider store needs its passphrase, and there is no "
            "terminal to ask it on.")
    for _attempt in range(PASSPHRASE_TRIES):
        passphrase = ask("Provider store passphrase: ")
        if not passphrase:
            raise provider_store.StoreLocked(
                "No passphrase was given for the provider store.")
        try:
            provider_store.open_store(passphrase)
            return
        except provider_store.WrongPassphrase:
            continue
    raise provider_store.WrongPassphrase(
        f"{PASSPHRASE_TRIES} passphrases did not open the provider store.")


def _make_new(ask) -> None:
    try:
        provider_store.create()
        return
    except provider_store.StoreExists:
        # ROADMAP_v3 §130 (PL2): another launch made it in the same instant.
        _open_existing(ask)
        return
    except provider_store.StoreLocked:
        if ask is None:
            raise provider_store.StoreLocked(
                "This machine has no OS keystore that answers, so the "
                "provider store needs a passphrase to be made, and there is "
                "no terminal to ask for one.") from None
    for _attempt in range(PASSPHRASE_TRIES):
        first = ask(f"No OS keystore answers here, so provider keys are "
                    f"kept under a passphrase you will type at each launch. "
                    f"Choose one ({MIN_PASSPHRASE}+ characters): ")
        if not first:
            raise provider_store.StoreLocked(
                "No passphrase was chosen for the provider store.")
        if len(first) < MIN_PASSPHRASE:
            continue
        if ask("Type it again: ") != first:
            continue
        try:
            # PL6: the keystore just failed to answer, and asking it again
            # cost a second deadline before the store was made.
            provider_store.create(first, use_keystore=False)
        except provider_store.StoreExists:
            _open_existing(ask)
        return
    raise provider_store.StoreLocked(
        "No passphrase was chosen for the provider store.")


# ===========================================================================
# ---- /providers' writes (ROADMAP_v3 §125) ---------------------------------
# ===========================================================================

def update_provider(provider_name: str, fields: dict, *,
                    key: "str | None" = None) -> None:
    """Write *provider_name*'s entry whole: *fields*, and its key (PE3).

    *key* None keeps the stored key, `""` removes it, anything else replaces
    it. Where entries are kept -- the store or the named file -- is
    `using_store()`'s answer, as for every other write here. `API_KEY` in
    *fields* is ignored: the key goes in *key* or not at all.
    """
    plain = _plain_fields(fields)
    if using_store():
        _require_store()
        provider_store.put(provider_name, plain, key=key,
                           keep_key=key is None)
        return
    provider_data = _load_file_data()
    old = provider_data.get(provider_name, {})
    entry = {"API_URL": plain.pop("API_URL", old.get("API_URL", "")),
             "API_KEY": old.get("API_KEY", "") if key is None else key}
    entry.update(plain)
    provider_data[provider_name] = entry
    _write_provider_data(provider_data)


def delete_provider(provider_name: str) -> bool:
    """Remove *provider_name*'s entry whole (PE4). True if there was one.

    A session-only entry (HD5) is not touched: it is not written anywhere,
    and /disconnect is what drops it.
    """
    if using_store():
        return provider_store.delete(provider_name)
    provider_data = _load_file_data()
    if provider_name not in provider_data:
        return False
    del provider_data[provider_name]
    _write_provider_data(provider_data)
    return True
