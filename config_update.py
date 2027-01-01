"""config_update.py -- keeping an edited `config.yaml` across an npm update.

THE PROBLEM, STATED PRECISELY. `config.yaml` ships INSIDE the package --
`config_schema.HARNESS_ROOT` resolves from `__file__`, and `package.json`'s
`files` list carries the file into the tarball. npm replaces a package
directory wholesale on update: it does not merge, and it has no notion of a
file the user was meant to edit. So `npm update -g` silently discarded every
value the user had set and handed them the new version's defaults.

WHY THE FIX IS A MERGE AND NOT A MOVE. CONFIG_ARCHITECTURE.md's *One
location, and no override variable* locks one path with no user tier, no
project tier and no redirect variable, and the security argument behind that
lock is untouched by this problem: a `settings.json` key can be set by a
directory you cloned, a file inside the harness cannot. Moving the live file
to the home directory would trade a packaging annoyance for that property.
So the live file stays exactly where it was, and this module puts the user's
values back into it after npm has overwritten it.

WHY NOT A JOURNAL OF `/config` WRITES, which would be half the code. Because
people also edit the file by hand, and a record of what `/config` did would
lose those edits. The merge has to work from the file's whole content, which
is why a pristine copy is kept to diff against.

THE THREE-WAY MERGE. `~/.config/venastine/config-state/` holds `version`,
`shipped.yaml` (the pristine `config.yaml` of that version) and `yours.yaml`
(the user's, mirrored at each launch and each exit); while a merge is under
way it also holds `incoming.yaml` and `incoming.version` (rule 5).
Deviations are `yours` against `shipped`, and they are re-applied onto the
newly shipped file. Keys
the user never touched therefore adopt the new version's defaults, and keys
the new version ADDS are simply already present -- that half needs no code at
all, which is what makes this the right shape.

A SETTING THAT CHANGED ITS NAME IS STILL YOURS (ROADMAP_v4 §177, CV22 to
CV24). Both files are read under the names this version uses before they are
compared, by `config_moves`, so a renamed key is neither dropped nor taken
for one this version adds. The file from before is kept in the same folder
as `before-<version>.yaml` whenever a name moved.

FIVE RULES, all of them load-bearing.

1. THE MIRROR IS REFRESHED ONLY WHEN THE VERSION STILL MATCHES. Copying
   `config.yaml` over `yours.yaml` before the version check would overwrite
   the mirror with the file npm just replaced, destroying the very edits this
   exists to preserve. `_reconcile` checks the version first, always, and the
   launcher's post-session copy runs only after this module has re-recorded
   it.

2. THE LAUNCH NEVER FAILS BECAUSE OF THIS. An unwritable `config.yaml` in a
   root-owned global prefix, a corrupt state directory, a `yours.yaml` that
   no longer parses: `reconcile()` catches everything and reports it.
   `main()` returns 0 whatever happened. A configuration-history feature must
   not be able to stop the harness from starting.

3. THE CHEAP PATH IMPORTS NOTHING FIRST-PARTY. Measured: a bare interpreter
   starts in 79ms on this machine and `import config_schema` takes 373ms,
   because it pulls pydantic and ruamel. This module runs on EVERY launch and
   does nothing on almost all of them, so the version check and the byte
   comparison are stdlib only, and `config_edit` is imported inside the merge
   branch. `LIVE` is derived here rather than read from `config_schema` for
   that reason alone, and `test_the_two_modules_agree_about_where_the_file_is`
   pins the two expressions together.

4. A CHECKOUT IS A NO-OP. A contributor running `node bin/venastine.mjs` to
   test the launcher must not have the tracked `config.yaml` rewritten from a
   mirror of their own edits. A `.git` beside the live file means git is
   already managing this file and nothing here should.

5. A MERGE THAT STOPS PART WAY IS FINISHED BY THE NEXT LAUNCH (ROADMAP_v3
   §119, MR1). Measured on 0.3.31: a merge stopped after the live write --
   at the mirror, the baseline or the version -- was retried, and the retry
   read the merged file as the one npm shipped. It recorded that as the
   baseline, the user's values stopped being deviations, and the update
   after put the defaults back over them. So the shipped bytes are staged
   before `config.yaml` is touched and a retry reads those; the mirror is
   saved before the baseline and the version last, so a retry diffs a
   mirror against the baseline it was taken against; and a state file is
   replaced whole or not at all.
"""

from __future__ import annotations

import dataclasses
import hashlib
import json
import os
import sys
from datetime import datetime
from typing import Any, Optional

import config_moves

# ---------------------------------------------------------------------------
# ---- Where things are -----------------------------------------------------
# ---------------------------------------------------------------------------

#: The live document. The same expression `config_schema` uses, restated here
#: rather than imported -- see rule 3. A test holds the two together.
LIVE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "config.yaml")

#: `~/.config/venastine` ON EVERY PLATFORM, Windows included. Not %APPDATA%:
#: `core/config_loader.py`, `mcp_client/config.py`, `core/workspace_trust.py`
#: and `bin/venastine.mjs` all resolve the user tier this way, and splitting
#: one configuration directory across two locations by platform is the bug
#: that convention exists to avoid.
CONFIG_HOME = os.path.join(os.path.expanduser("~"), ".config", "venastine")

#: The base under `CONFIG_HOME`. Every install gets a SUBDIRECTORY of it.
STATE_DIRNAME = "config-state"

VERSION_FILE = "version"
SHIPPED_FILE = "shipped.yaml"
YOURS_FILE = "yours.yaml"
REPORT_FILE = "last-update.txt"
SEEN_FILE = "last-update.seen"
INSTALLS_FILE = "installs.json"
#: The bytes the version being merged shipped, and that version: saved
#: before `config.yaml` is touched, removed once the merge is recorded.
#: Rule 5.
INCOMING_FILE = "incoming.yaml"
INCOMING_VERSION_FILE = "incoming.version"
#: ROADMAP_v4 §177. The user's file as it was before its names moved.
BEFORE_FILE = "before-{version}.yaml"
#: ROADMAP_v4 §178 (GI16). What the last update changed, as data, for the
#: menu that opens after one. There until the menu has been answered.
CHANGES_FILE = "changes.json"
#: The user's file as it was before a reset (GI17).
RESET_FILE = "before-reset-{stamp}.yaml"
#: The SSH settings an old file held, for the launch that imports them.
SSH_FILE = "ssh-settings.json"


def state_base() -> str:
    """`~/.config/venastine/config-state`, beside `runtime/` and `app.db`."""
    return os.path.join(CONFIG_HOME, STATE_DIRNAME)


def install_slug(live: Optional[str] = None) -> str:
    """A short, stable name for the install the live document belongs to.

    KEYED BY THE INSTALL, the way `runtimePaths()` in the launcher is already
    keyed by version and requirements hash. The state directory is global
    while `config.yaml` is not, so one flat directory made a global npm
    install, a local one and a checkout share a single mirror -- and
    whichever ran last overwrote the others' saved settings with its own
    file.

    Computed HERE AND NOWHERE ELSE. The launcher used to spell these paths
    itself, and two languages agreeing about a hash by inspection is a bug
    waiting for a path separator to change: a mismatch would not raise, it
    would silently write the mirror somewhere the merge never reads.
    `installs.json` is how the launcher finds this without recomputing it.
    """
    root = os.path.realpath(os.path.dirname(live or LIVE))
    return hashlib.sha256(root.encode("utf-8")).hexdigest()[:12]


def state_dir(live: Optional[str] = None) -> str:
    """This install's own state directory."""
    return os.path.join(state_base(), install_slug(live))


def _record_install(live: str) -> None:
    """Note which install a slug belongs to, for the launcher and for humans.

    `--venastine-doctor` returns before `ensureRuntime()`, so there may be no
    interpreter to ask which directory is in force; and a directory of hashes
    is unreadable to whoever opens it wondering what is stored about them.
    """
    base = state_base()
    path = os.path.join(base, INSTALLS_FILE)
    try:
        with open(path, encoding="utf-8") as handle:
            known = json.load(handle)
        if not isinstance(known, dict):
            known = {}
    except (OSError, ValueError):
        known = {}
    known[os.path.realpath(os.path.dirname(live))] = install_slug(live)
    os.makedirs(base, exist_ok=True)
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(known, handle, indent=2, sort_keys=True)


def package_version(live: Optional[str] = None) -> str:
    """The npm version beside the live document, or `""` if there is none.

    Derived from the live file rather than from `__file__` so that a test can
    plant a `package.json` next to a redirected `config.yaml` and drive a
    version bump without touching the repository's own.
    """
    path = os.path.join(os.path.dirname(live or LIVE), "package.json")
    try:
        with open(path, encoding="utf-8") as handle:
            manifest = json.load(handle)
        if not isinstance(manifest, dict):
            return ""
        version = manifest.get("version")
        return version.strip() if isinstance(version, str) else ""
    except (OSError, ValueError):
        return ""


# ---------------------------------------------------------------------------
# ---- What happened --------------------------------------------------------
# ---------------------------------------------------------------------------

#: `action` values. `mirrored` and `skipped` are the silent ones.
ACTIONS = ("adopted", "updated", "reinstalled", "refiled", "mirrored",
           "skipped", "failed")


@dataclasses.dataclass
class Report:
    """What `reconcile()` did, for the console and for `last-update.txt`.

    Carries the KEYS, not a rendered blob, because two consumers want
    different amounts of it: the console gets a summary that must survive a
    cp1252 terminal, and the file gets everything in UTF-8.
    """

    action: str
    detail: str = ""
    #: `(name, value, authority)` for each value put back.
    restored: list = dataclasses.field(default_factory=list)
    #: `(name, value, why)` for each value that could not be.
    dropped: list = dataclasses.field(default_factory=list)
    #: Names whose shipped default ALSO changed in this version.
    overridden: list = dataclasses.field(default_factory=list)
    #: Names this version adds, which arrive at their own defaults.
    added: list = dataclasses.field(default_factory=list)
    note: str = ""
    #: ROADMAP_v3 §141 (CP4). `(name, value)` for each key this version adds
    #: to the presets, set to the value of the preset `preset:` names rather
    #: than the shipped one; and that preset.
    preset_filled: list = dataclasses.field(default_factory=list)
    preset_base: str = ""
    #: `{new name: old name}` for each kept value whose setting was renamed.
    moved: dict = dataclasses.field(default_factory=dict)
    #: What the moves have to say, one sentence each.
    notes: tuple = ()
    #: `(name, entries)` this version adds to a list the user changed.
    not_added: list = dataclasses.field(default_factory=list)
    #: Where the file from before its names moved is.
    before: str = ""

    @property
    def quiet(self) -> bool:
        """True when there is nothing a person needs to be told.

        An update that carried nothing is the ORDINARY case -- most people
        never change a setting -- and announcing "your settings were merged
        back in, 0 of them" at every launch after every update is noise that
        teaches people to ignore the one time it matters.
        """
        if self.action in ("mirrored", "skipped"):
            return True
        if self.action in ("updated", "reinstalled"):
            return not (self.restored or self.dropped or self.preset_filled
                        or self.notes)
        return False

    def lines(self) -> list[str]:
        """The report, one line per fact. ASCII only -- see `_say`."""
        if self.quiet:
            return []
        if self.action == "failed":
            return [f"venastine: could not restore your config.yaml settings "
                    f"({self.note}). config.yaml was left as the update "
                    f"shipped it."]
        if self.action == "adopted":
            return [f"venastine: now tracking your config.yaml so an update "
                    f"cannot overwrite it ({self.note})."] if self.note else []

        head = ("venastine: this update replaced config.yaml; your settings "
                "were merged back in.")
        if self.action == "reinstalled":
            head = ("venastine: config.yaml was back at its shipped defaults; "
                    "your settings were put back.")
        if self.action == "refiled":
            head = ("venastine: config.yaml was from an earlier version; your "
                    "settings were moved to this version's file.")
        out = [head, f"  version : {self.detail}"]
        if self.before:
            out.append(f"  before  : some settings have new names. Your file "
                       f"from before is kept at {self.before}")
        authority = [name for name, _, marked in self.restored if marked]
        out.append(f"  kept    : {len(self.restored)} of your settings"
                   + (f", {len(authority)} of them AUTHORITY"
                      if authority else ""))
        for name, value, marked in self.restored:
            out.append(f"    {name} = {_short(value)}"
                       + (f"   (was {self.moved[name]})"
                          if name in self.moved else "")
                       + ("   [AUTHORITY]" if marked else "")
                       + ("   (this version changed its default too)"
                          if name in self.overridden else ""))
        if self.dropped:
            out.append(f"  dropped : {len(self.dropped)}")
            for name, value, why in self.dropped:
                out.append(f"    {name} = {_short(value)}   ({why})")
        for name, entries in self.not_added:
            out.append(f"  not added: this version adds "
                       f"{', '.join(map(str, entries))} to {name}. You "
                       f"changed that list, so it is as you left it.")
        out.extend(f"  {note}" for note in self.notes)
        # Earlier releases authorized only fallback. Never copy a former
        # auto-approval or environment permission into a broader grant.
        if (any(name in ("auto_approve_sandbox_fallback",
                         "allow_unisolated_sandbox_fallback") for name, _, _ in self.dropped)
                or ("host_commands" in self.added and
                    "host_fallback" in authority)):
            out.append("  Host commands can access your files and network. "
                       "Review host_commands, host_inherit_environment and "
                       "host_no_limits with /config. Old fallback "
                       "permissions do not turn them on. For WSL to run "
                       "without asking, wsl_commands has to be allowed.")
        if self.preset_filled:
            out.append(f"  preset  : {len(self.preset_filled)} new "
                       f"setting(s) set as the {self.preset_base} preset "
                       f"sets them")
            for name, value in self.preset_filled:
                out.append(f"    {name} = {_short(value)}   [AUTHORITY]")
        if self.added:
            out.append(f"  new     : {len(self.added)} setting(s) this "
                       f"version adds, at their shipped defaults"
                       + (" unless the preset set them"
                          if self.preset_filled else "")
                       + f": {_named(self.added)}")
        if self.action == "reinstalled":
            # A re-extracted package and a deliberate revert to the defaults
            # look identical from here -- both leave config.yaml matching the
            # recorded pristine while the mirror still holds the edits. The
            # ambiguity cannot be resolved, so it is named instead of hidden.
            out.append("  If you reset config.yaml on purpose, set the values "
                       "again with /config, or delete the yours.yaml named "
                       "by --venastine-doctor.")
        return out


def _named(names: list, most: int = 6) -> str:
    """The first few of *names*, and how many more there are."""
    more = len(names) - most
    return ", ".join(names[:most]) + (f" and {more} more" if more > 0 else "")


def _short(value: Any) -> str:
    """A value for one report line, never wider than 60 characters.

    `config_edit.shown` is the richer version and is not reachable here: this
    runs on the failure paths too, where importing it may be exactly what
    went wrong.
    """
    if isinstance(value, (list, tuple, set, frozenset, dict)):
        return f"{len(value)} entries"
    text = repr(value) if isinstance(value, str) else str(value)
    return text if len(text) <= 60 else text[:57] + "..."


# ---------------------------------------------------------------------------
# ---- The diff -------------------------------------------------------------
# ---------------------------------------------------------------------------

def leaves(document: dict) -> dict:
    """Every value a merge treats on its own, by its `/config` name.

    The same address space `config_edit.catalogue()` builds and
    `config_edit.file_value()` reads, so a name produced here can be handed
    straight to the writer. `tools` is expanded because its entries are what
    a person sets, and `models` and `sites` because they hold nothing but a
    person's own entries (ROADMAP_v4 §177, CV7): a release ships them empty,
    so an entry that is not there was never this file's to add.

    Every other list or table is ONE value, the two command lists among them:
    a release that adds a command to one says so and does not add it, because
    that would undo a trim (CV11).
    """
    flat = {}
    for name, value in document.items():
        if name == "tools" and isinstance(value, dict):
            for tool, inner in value.items():
                flat[f"{name}.{tool}"] = inner
        elif name in ("models", "sites") and isinstance(value, dict):
            for entry, fields in value.items():
                for leaf, inner in (fields or {}).items():
                    flat[f"{name}.{entry}.{leaf}"] = inner
        else:
            flat[name] = value
    return flat


def deviations(yours: dict, shipped: Optional[dict]) -> dict:
    """What the user changed: `{dotted name: value}`.

    `shipped=None` IS THE ADOPTION FALLBACK, and it is a different question
    rather than a missing answer. An install that was already running before
    this module existed has no pristine copy on record, so nothing can say
    which of its values were chosen and which were shipped. Returning the
    whole file keeps every one of them, which is the right trade against
    losing a setting somebody deliberately made.

    STATE THE COST PROPERLY, because "one update where a changed default
    does not reach you" understates it. Every default that changed during
    that one update is captured here as a deviation, so it is re-applied by
    EVERY later merge too -- the user is pinned to their pre-adoption
    defaults for those keys until they set them again. What self-heals is
    the baseline, not the values: the merge records a real `shipped.yaml` on
    its way out, so no FURTHER keys are captured this way.
    """
    mine = leaves(yours)
    if shipped is None:
        return dict(mine)
    theirs = leaves(shipped)
    return {name: value for name, value in mine.items()
            if name not in theirs or theirs[name] != value}


# ---------------------------------------------------------------------------
# ---- The merge ------------------------------------------------------------
# ---------------------------------------------------------------------------

def _validates(text: str, live: str) -> Optional[str]:
    """None if `text` would start the harness, else why it would not.

    THE BYTES, not the tree, for `config_edit`'s rule 1: the round-trip
    parser hands back its own scalar types and what the next launch reads is
    a file. Validated with no environment overlay, because `load(path=...)`
    is the seam that judges a candidate on its own -- the environment the
    next launch runs under is not knowable now.
    """
    import config_schema

    try:
        config_schema.validate_text(text, beside=live)
        return None
    except Exception as exc:                       # noqa: BLE001 -- reported
        return str(exc).split("\n")[0]


def merge(wanted: dict, live: str,
          onto: Optional[str] = None) -> tuple[str, str, list, list, str]:
    """Apply `wanted` to the live document, or to the text *onto*.

    `(text, newline, kept, dropped, base)`, where `base` is the document the
    merge was worked out on, which the write checks the file still holds.

    BATCHED, THEN WALKED. The common case is that every value still fits the
    new schema, and that costs ONE validation. Only when the batch fails does
    this re-apply them one at a time, keeping what validates and dropping
    what does not -- which is how a single key whose `Literal` lost an option
    costs the user that key rather than every edit they ever made.

    An entry of `models` or `sites` is always a setting: a release ships both
    empty, so there is nothing for it to be missing from.
    """
    import config_edit
    import config_schema

    if os.path.abspath(config_schema.CONFIG_PATH) != os.path.abspath(live):
        # The writer reads `config_schema.CONFIG_PATH`; a test that redirects
        # only one of the two would otherwise merge one file and write
        # another, with nothing raising.
        raise ValueError(
            f"config_schema.CONFIG_PATH ({config_schema.CONFIG_PATH}) and the "
            f"file being merged ({live}) disagree. Redirect both.")

    base, newline = config_edit.read_text()
    text = base if onto is None else onto
    present = leaves(config_schema.parse(text))

    kept, dropped = [], []
    candidates = {}
    for name, value in wanted.items():
        if (name not in present
                and name.partition(".")[0] not in config_schema.OPEN_TABLES):
            dropped.append((name, value, "not a setting in this version"))
        elif name not in present or present[name] != value:
            candidates[name] = value

    if not candidates:
        return text, newline, kept, dropped, base

    candidate_text = _with(text, candidates)
    if candidate_text is None or _validates(candidate_text, live) is not None:
        fits: dict = {}
        for name, value in candidates.items():
            trial = _with(text, {**fits, name: value})
            if trial is None or _validates(trial, live) is not None:
                dropped.append((name, value, "rejected by this version"))
            else:
                fits[name] = value
        candidate_text = config_edit.with_values(text, fits)

    # `tools.shell` is an authority key because `tools` is one: they name
    # whole settings, and a table's leaf carries its table's standing.
    authority = config_schema.HARNESS_AUTHORITY_KEYS
    dropped_names = {name for name, _, _ in dropped}
    for name, value in candidates.items():
        if name not in dropped_names:
            kept.append((name, value, name.split(".")[0] in authority))
    return candidate_text, newline, kept, dropped, base


def _with(text: str, values: dict) -> Optional[str]:
    """*text* with *values* set, or None when one has no place in it: a
    hand-edited entry nothing here can address is dropped by name, like any
    other value this version refuses, rather than failing the merge."""
    import config_edit

    try:
        return config_edit.with_values(text, values)
    except (KeyError, TypeError, ValueError):
        return None


# ---------------------------------------------------------------------------
# ---- The launch-time decision ---------------------------------------------
# ---------------------------------------------------------------------------

def _read(path: str) -> Optional[str]:
    try:
        with open(path, encoding="utf-8") as handle:
            return handle.read()
    except OSError:
        return None


def _write(path: str, text: str) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as handle:
        handle.write(text)


def _save(path: str, data: bytes) -> None:
    """Replace a state file whole, or leave it as it was. Rule 5.

    A truncate-then-write leaves a torn file for the length of the write,
    and a torn `yours.yaml` or `shipped.yaml` is a merge that fails at every
    launch from then on -- rule 1 keeps the mirror from being refreshed
    while the version is stale -- or one that reads half the user's edits as
    all of them. A per-process name rather than `tempfile`, which this path
    does not otherwise import (rule 3).
    """
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = f"{path}.{os.getpid()}.writing"
    try:
        with open(tmp, "wb") as handle:
            handle.write(data)
        os.replace(tmp, path)
    except BaseException:
        _forget(tmp)
        raise


def _copy_whole(source: str, target: str) -> None:
    """Copy `source` over `target`, through `_save`."""
    with open(source, "rb") as handle:
        _save(target, handle.read())


def _stage(state: str, live: str, now: str) -> bytes:
    """The bytes `now` shipped, saved before `config.yaml` is touched.

    ROADMAP_v3 §119 (MR1). npm keeps no copy of the file it wrote, so once
    the merge has written `config.yaml` this is the only place those bytes
    still exist -- and the baseline the next update diffs against has to be
    them, not the merged file. A retry finds them here, tagged with the
    version they belong to. A copy tagged with another version, or with no
    tag beside it, is from something else and is staged again; the tag is
    removed first and written last, so a copy torn part way is never
    trusted.
    """
    staged = os.path.join(state, INCOMING_FILE)
    tag = os.path.join(state, INCOMING_VERSION_FILE)
    if _read(tag) == now:
        try:
            with open(staged, "rb") as handle:
                return handle.read()
        except OSError:
            pass  # a tag with no copy beside it is not a copy; stage again
    _forget(tag)
    with open(live, "rb") as handle:
        pristine = handle.read()
    _save(staged, pristine)
    _save(tag, now.encode("utf-8"))
    return pristine


def _unstage(state: str) -> None:
    """Drop the staged copy once the merge it served is recorded."""
    _forget(os.path.join(state, INCOMING_VERSION_FILE))
    _forget(os.path.join(state, INCOMING_FILE))


def _same_bytes(one: str, two: str) -> bool:
    try:
        if os.path.getsize(one) != os.path.getsize(two):
            return False
        with open(one, "rb") as a, open(two, "rb") as b:
            return a.read() == b.read()
    except OSError:
        return False


def reconcile(state: Optional[str] = None, first_run: bool = False,
              live: Optional[str] = None) -> Report:
    """Decide what the launch needs and do it. Never raises -- see rule 2."""
    live = live or LIVE
    state = state or state_dir(live)
    try:
        return _reconcile(state, first_run, live)
    except Exception as exc:                       # noqa: BLE001 -- rule 2
        return Report(action="failed", note=f"{type(exc).__name__}: {exc}")


def is_checkout() -> bool:
    """Whether the live document is git's to manage."""
    return _is_checkout(LIVE)


def _is_checkout(live: str) -> bool:
    """True when git is already managing the live document.

    `exists`, NOT `isdir`. A linked worktree (`git worktree add`) and a
    submodule both carry a `.git` FILE holding `gitdir: ...`, so the
    directory test read False in exactly the setup a contributor uses to
    test the launcher -- and rule 4 then did not fire, leaving the
    reconciler free to rewrite a tracked file from a mirror.
    """
    return os.path.exists(os.path.join(os.path.dirname(live), ".git"))


def mirror(state: Optional[str] = None,
           live: Optional[str] = None) -> Report:
    """Copy the live document into the mirror. The POST-SESSION half.

    `bin/venastine.mjs` used to do this itself, in four lines that looked
    too small to be wrong, and it was the one writer not subject to rule 1:
    it copied whenever a `version` file existed. So a merge that FAILED --
    which correctly leaves the version and the mirror untouched so the next
    launch can retry -- was followed at session end by the new pristine file
    being copied over the mirror. The user's settings were then gone from
    every copy, and the retry found nothing to restore.

    Here instead, behind the same guards as the launch path, in the language
    that has tests. It costs an interpreter start at session EXIT, where
    nothing is waiting on it.
    """
    live = live or LIVE
    state = state or state_dir(live)
    try:
        if _is_checkout(live) or not os.path.exists(live):
            return Report(action="skipped", note="nothing to mirror")
        recorded = _read(os.path.join(state, VERSION_FILE))
        if recorded is None or recorded != package_version(live):
            # RULE 1. An unrecorded or stale version means the file in front
            # of us may be one npm has just written, and mirroring it would
            # destroy the very edits the mirror exists to carry.
            return Report(action="skipped", note="version is not current")
        _copy_whole(live, os.path.join(state, YOURS_FILE))
        return Report(action="mirrored", detail=recorded)
    except Exception as exc:                       # noqa: BLE001 -- rule 2
        return Report(action="failed", note=f"{type(exc).__name__}: {exc}")


def _reconcile(state: str, first_run: bool, live: str) -> Report:
    if _is_checkout(live):
        return Report(action="skipped", note="a checkout manages its own file")
    if not os.path.exists(live):
        return Report(action="skipped", note="no config.yaml to track")

    version = package_version(live)
    shipped = os.path.join(state, SHIPPED_FILE)
    yours = os.path.join(state, YOURS_FILE)
    recorded = _read(os.path.join(state, VERSION_FILE))

    if recorded is None:
        # FIRST ADOPTION. `shipped.yaml` is only honest when the launcher
        # says this install has never been run -- otherwise the file in front
        # of us may already carry edits, and recording it as pristine would
        # make those edits the baseline and lose them at the next update.
        os.makedirs(state, exist_ok=True)
        _copy_whole(live, yours)
        if first_run:
            _copy_whole(live, shipped)
        elif os.path.exists(shipped):
            os.unlink(shipped)
        _save(os.path.join(state, VERSION_FILE), version.encode("utf-8"))
        _record_install(live)
        return Report(action="adopted", detail=version,
                      note="" if first_run else
                           "existing settings will be kept whole at the next "
                           "update")

    if recorded == version:
        reinstalled = (os.path.exists(shipped) and os.path.exists(yours)
                       and _same_bytes(live, shipped)
                       and not _same_bytes(yours, shipped))
        if (not reinstalled and _is_old_file(live)
                and os.path.exists(shipped) and not _is_old_file(shipped)):
            return _refile(state, live, version)
        if not reinstalled:
            # THE ORDINARY LAUNCH. Mirror and nothing else -- and only here,
            # after the version has been confirmed unchanged. See rule 1.
            _copy_whole(live, yours)
            return Report(action="mirrored", detail=version)
        return _merge_into(state, live, version, version, "reinstalled")

    return _merge_into(state, live, recorded, version, "updated")


def _merge_into(state: str, live: str, was: str, now: str,
                action: str) -> Report:
    """Put the user's values back into the file npm just wrote.

    RESTARTABLE FROM ANY LINE (rule 5): see the order below.
    """
    import config_schema

    yours_path = os.path.join(state, YOURS_FILE)
    shipped_path = os.path.join(state, SHIPPED_FILE)

    # STAGED FIRST, before anything below can touch `config.yaml`.
    pristine = _stage(state, live, now)

    facts = config_schema.read_document(config_schema.FACTS_PATH)
    mine = config_schema.read_document(yours_path)
    theirs = config_schema.read_document(live)
    was_shipped = (config_schema.read_document(shipped_path)
                   if os.path.exists(shipped_path) else None)

    # UNDER ONE SET OF NAMES BEFORE ANYTHING IS COMPARED (CV22, CV23). A
    # moved key is then neither missing from this version nor new in it.
    moves = config_moves.upgrade(mine, facts, was_shipped)
    before = _keep_before(state, yours_path, was) if moves.names else ""
    mine = moves.document
    if was_shipped is not None:
        was_shipped = config_moves.upgrade(was_shipped, facts,
                                           was_shipped).document

    wanted = deviations(mine, was_shipped)
    preset_base, filled = preset_fill(mine, was_shipped, theirs)
    wanted.update(filled)
    text, newline, kept, dropped, base = merge(wanted, live)

    old_leaves = leaves(was_shipped) if was_shipped is not None else {}
    new_leaves = leaves(theirs)
    # A filled key is the preset's value, not one the user chose, so it is
    # reported as such rather than among the settings that were kept.
    preset_filled = [(name, value) for name, value, _ in kept
                     if name in filled]
    kept = [entry for entry in kept if entry[0] not in filled]
    overridden = [name for name, _, _ in kept
                  if name in old_leaves and old_leaves[name] != new_leaves.get(name)]
    added = [name for name in new_leaves if name not in old_leaves] \
        if was_shipped is not None else []

    report = Report(action=action, detail=f"{was} -> {now}" if was != now
                    else now, restored=kept, dropped=dropped,
                    overridden=overridden, added=added,
                    preset_filled=preset_filled, preset_base=preset_base,
                    moved=_was(moves), notes=moves.notes, before=before,
                    not_added=_not_added(kept, old_leaves, new_leaves))

    # THE ORDER IS THE DESIGN (ROADMAP_v3 §119, MR1). A launch can stop at
    # any line below -- a full disk, a read-only file, a closed terminal --
    # and the next launch retries the merge, because `version` is written
    # last and names the old release until then. What the retry reads has
    # to be right wherever this stopped:
    #   * the shipped bytes come from the copy staged above, never from
    #     `config.yaml`, which may already hold the merge. Read from there,
    #     a retry recorded the merged file as the baseline, and the update
    #     after found none of the user's values to put back;
    #   * the mirror is saved BEFORE the baseline, so a retry diffs a mirror
    #     against the baseline it was taken against. The other way round, a
    #     stop between the two diffed the old mirror against the new
    #     baseline, read every default this version changed as a user edit
    #     and pinned the old one;
    #   * `config.yaml` is written only if it still holds the text the merge
    #     was worked out on (UC2) -- a file saved meanwhile fails this launch
    #     and is merged onto at the next -- and every state file is replaced
    #     whole or not at all.
    # Batch 86's rule stands inside this one: nothing is recorded until the
    # write it describes has happened.
    if kept or preset_filled:
        import config_edit
        config_edit.write(text, newline, expected=base)

    if was_shipped is not None:
        _save_changes(state, was, now, moves, old_leaves, new_leaves,
                      added, wanted)
    _carry_ssh(state, moves.ssh)
    _copy_whole(live, yours_path)
    _save(shipped_path, pristine)
    _save(os.path.join(state, VERSION_FILE), now.encode("utf-8"))
    _unstage(state)
    _tell(state, live, report)
    return report


def _tell(state: str, live: str, report: Report) -> None:
    """Keep the report for the session to show, and note the install."""
    if not report.quiet:
        # A quiet report used to leave a file holding one newline, which the
        # launcher's doctor line then read as "last merged at <date>".
        _write(os.path.join(state, REPORT_FILE),
               "\n".join(report.lines()) + "\n")
        _forget(os.path.join(state, SEEN_FILE))
    _record_install(live)


# ---- Settings that changed their names (ROADMAP_v4 §177) ---------------------

def _is_old_file(live: str) -> bool:
    """Whether *live* is a whole file from before the names changed.

    BYTES, NOT A PARSE (rule 3): this runs at every launch. `tool_permissions`
    is in every release before §177 and in none since, and somebody who put a
    saved copy back by hand would otherwise get a file this version cannot
    start from.
    """
    with open(live, "rb") as handle:
        return b"\ntool_permissions:" in handle.read()


def _refile(state: str, live: str, version: str) -> Report:
    """Move an old file's values onto the file this version shipped."""
    import config_edit
    import config_schema

    facts = config_schema.read_document(config_schema.FACTS_PATH)
    with open(os.path.join(state, SHIPPED_FILE), encoding="utf-8") as handle:
        onto = handle.read()
    moves = config_moves.upgrade(config_schema.read_document(live), facts)
    before = _keep_before(state, live, version)
    text, newline, kept, dropped, base = merge(
        deviations(moves.document, config_schema.parse(onto)), live, onto)
    report = Report(action="refiled", detail=version, restored=kept,
                    dropped=dropped, moved=_was(moves), notes=moves.notes,
                    before=before)
    config_edit.write(text, newline, expected=base)
    _carry_ssh(state, moves.ssh)
    _copy_whole(live, os.path.join(state, YOURS_FILE))
    _tell(state, live, report)
    return report


def _keep_before(state: str, path: str, version: str) -> str:
    """Keep the file whose names are about to move, and say where (CV24)."""
    kept = os.path.join(state, BEFORE_FILE.format(
        version="".join(c for c in version if c.isalnum() or c in ".-")
        or "unknown"))
    _copy_whole(path, kept)
    return kept


def _was(moves: config_moves.Moved) -> dict:
    """`{new: old}` for the names a person would not recognize."""
    return {new: old for old, new in moves.names if new and new != old}


def _not_added(kept: list, old: dict, new: dict) -> list:
    """What this version adds to a list the user changed (CV11)."""
    found = []
    for name, mine, _ in kept:
        if (isinstance(mine, list) and isinstance(old.get(name), list)
                and isinstance(new.get(name), list)):
            fresh = [entry for entry in new[name]
                     if entry not in old[name] and entry not in mine]
            if fresh:
                found.append((name, fresh))
    return found


# ---- What an update changed, as data (ROADMAP_v4 §178, GI16) ----------------

def _save_changes(state: str, was: str, now: str, moves: config_moves.Moved,
                  old: dict, new: dict, added: list, yours: dict) -> None:
    """Keep what this update did, for the menu a session shows.

    `defaults` are the settings the user never touched and this release gave
    another value, which the text report does not have: nothing was restored,
    so there was nothing to print. Two updates before anybody looked are told
    as one, from the older version.
    """
    changes = {
        "from": was, "to": now, "added": added,
        "defaults": [[name, old[name], value] for name, value in new.items()
                     if name in old and name not in yours
                     and old[name] != value],
        "moved": [list(pair) for pair in _was(moves).items()],
    }
    before = _changes_in(state)
    if before:
        changes["from"] = before["from"]
        changes["added"] = [name for name in dict.fromkeys(
            (*before["added"], *added)) if name in new]
        first = {name: value for name, value, _ in before["defaults"]}
        changes["defaults"] = [
            row for row in (
                [name, first.pop(name, value), after]
                for name, value, after in changes["defaults"])
            if row[1] != row[2]]
        changes["defaults"] += [
            [name, value, new[name]] for name, value in first.items()
            if name in new and name not in yours and new[name] != value]
        changes["moved"] = [list(pair) for pair in dict.fromkeys(
            tuple(pair) for pair in (*before["moved"], *changes["moved"]))]
    _save(os.path.join(state, CHANGES_FILE),
          json.dumps(changes, indent=2, default=str).encode("utf-8"))


def _changes_in(state: str) -> dict:
    """The saved changes, or {} when there are none that can be read."""
    try:
        found = json.loads(_read(os.path.join(state, CHANGES_FILE)) or "{}")
        return ({**found, "from": str(found["from"]), "to": str(found["to"])}
                if found and all(isinstance(found[part], list) for part in
                                 ("added", "defaults", "moved")) else {})
    except (KeyError, TypeError, ValueError):
        return {}


def last_changes(live: Optional[str] = None) -> dict:
    """What the last update changed and nobody has been shown, or {}."""
    live = live or LIVE
    return {} if _is_checkout(live) else _changes_in(state_dir(live))


def forget_changes(live: Optional[str] = None) -> None:
    """They have been shown."""
    _forget(os.path.join(state_dir(live or LIVE), CHANGES_FILE))


# ---- Starting over, and starting from another install (GI17, GI18) -----------

def shipped_text(live: Optional[str] = None) -> Optional[str]:
    """`config.yaml` as this version shipped it, or None in a checkout, which
    has git for that, and before the first launch has kept a copy."""
    live = live or LIVE
    if _is_checkout(live):
        return None
    return _read(os.path.join(state_dir(live), SHIPPED_FILE))


def reset(live: Optional[str] = None) -> str:
    """Put the shipped `config.yaml` back and say where the old one is kept.

    The file alone: no key, chat or `settings.json` (GI17). Raises ValueError
    when there is no shipped copy, and OSError when it cannot be written.
    """
    import config_edit

    live = live or LIVE
    shipped = shipped_text(live)
    if shipped is None:
        raise ValueError("There is no copy of the shipped config.yaml here "
                         "to go back to.")
    base, newline = config_edit.read_text()
    state = state_dir(live)
    kept = os.path.join(state, RESET_FILE.format(
        stamp=datetime.now().strftime("%Y%m%d-%H%M%S")))
    _copy_whole(live, kept)
    config_edit.write(shipped.replace("\r\n", "\n"), newline, expected=base)
    # The mirror too, or the next launch reads a file at its defaults beside
    # a mirror full of edits as a reinstall, and puts them all back.
    _copy_whole(live, os.path.join(state, YOURS_FILE))
    return kept


def other_installs(live: Optional[str] = None) -> list:
    """`[(folder, version, {name: value})]` for the installs of this harness
    on this computer whose settings somebody changed, newest first.

    From the copies the launches of those installs keep, under this version's
    names, so an install that has been deleted can still be moved from.
    """
    import config_schema

    live = live or LIVE
    here = os.path.realpath(os.path.dirname(live))
    try:
        known = json.loads(_read(os.path.join(
            state_base(), INSTALLS_FILE)) or "{}")
    except ValueError:
        return []
    if not isinstance(known, dict):
        return []
    facts = config_schema.read_document(config_schema.FACTS_PATH)
    found = []
    for folder, slug in known.items():
        # The slug is a folder's name and nothing more.
        if folder == here or not (isinstance(slug, str) and slug.isalnum()):
            continue
        state = os.path.join(state_base(), slug)
        yours, shipped = (os.path.join(state, name)
                          for name in (YOURS_FILE, SHIPPED_FILE))
        try:
            old = config_schema.read_document(shipped)
            changed = deviations(
                config_moves.upgrade(config_schema.read_document(yours),
                                     facts, old).document,
                config_moves.upgrade(old, facts, old).document)
            when = os.path.getmtime(yours)
        except (OSError, ValueError, AttributeError, TypeError):
            continue                        # nothing there to offer
        if changed:
            found.append((when, folder, _read(os.path.join(
                state, VERSION_FILE)) or "", changed))
    return [entry[1:] for entry in sorted(
        found, key=lambda entry: entry[0], reverse=True)]


def _carry_ssh(state: str, values: dict) -> None:
    """Keep the SSH settings an old file held for this launch to import.

    `config.yaml` has no place for them any more (ROADMAP_v3 §149), and the
    import belongs to the launch: it needs the targets store, which rule 3
    keeps out of here.
    """
    if values:
        _save(os.path.join(state, SSH_FILE),
              json.dumps(values, indent=2, sort_keys=True).encode("utf-8"))


def carried_ssh(live: Optional[str] = None) -> dict:
    """The SSH settings an update found in an old file, or {}."""
    live = live or LIVE
    if _is_checkout(live):
        return {}
    try:
        found = json.loads(_read(os.path.join(state_dir(live), SSH_FILE))
                           or "{}")
    except ValueError:
        return {}
    return found if isinstance(found, dict) else {}


def forget_carried_ssh(live: Optional[str] = None) -> None:
    """They are imported, or said to be of no use: not again."""
    _forget(os.path.join(state_dir(live or LIVE), SSH_FILE))


def preset_fill(mine: dict, was_shipped: Optional[dict],
                theirs: dict) -> tuple[str, dict]:
    """`(base, {name: value})`: the keys this version ADDS to the presets,
    at the value of the preset the user's file names (ROADMAP_v3 §141, CP4).

    Every document here is under this version's names already, so a setting
    that only changed its name is not mistaken for one it adds (CV23).

    A preset is written into the file, so after an update every key it
    already covered carries the user's own value across like any other. A
    key the release adds has no value of the user's to carry, and would
    arrive at the shipped one -- which for a hardened install is the
    protection off, the exact gap the drift guard exists to close. So it
    arrives at the base preset's value instead.

    Nothing for the adoption fallback (no record of the old shipped file,
    so nothing can say which keys are new), for a file from before presets
    existed (no `preset:` line), or for `default`, whose values ARE the
    shipped ones.
    """
    import config_schema

    base = mine.get(config_schema.PRESET_KEY)
    if (was_shipped is None or base not in config_schema.PRESETS
            or base == "default"):
        return "", {}
    old, new = leaves(was_shipped), leaves(theirs)
    values = config_schema.PRESETS[base]
    return base, {name: values[name] for name in config_schema.PRESET_LEAVES
                  if name in new and name not in old}


def _forget(path: str) -> None:
    """Drop a marker file. Missing is the state it is being put into."""
    try:
        os.unlink(path)
    except OSError:
        pass  # already missing, which is the state wanted


# ---------------------------------------------------------------------------
# ---- What the launcher runs -----------------------------------------------
# ---------------------------------------------------------------------------

def unseen_report(live: Optional[str] = None,
                  state: Optional[str] = None) -> list:
    """The last merge report, if nothing has shown it to a person yet.

    THE LAUNCHER'S PRINT DOES NOT REACH A TUI USER. `syncConfig` writes to
    stdout immediately before `main.py` is spawned, and main.py's own #138
    note states the rule it falls foul of: anything on stdout before Textual
    takes the screen vanishes the moment it renders. The lines that vanish
    are the ones that matter most -- a setting the user chose was dropped
    because this version no longer accepts it.

    So the report is also a file, and the session shows it where the user is
    actually looking. `_merge_into` clears the seen marker when it writes a
    new one; nothing else creates it, so "unseen" is simply its absence.
    """
    live = live or LIVE
    state = state or state_dir(live)
    try:
        # Rule 4 again, and here it also keeps the SUITE out of the user's
        # real state directory: `on_mount` calls this in every TUI test, and
        # a checkout has no merge reports because the reconciler never ran
        # for it.
        if _is_checkout(live):
            return []
        if os.path.exists(os.path.join(state, SEEN_FILE)):
            return []
        text = _read(os.path.join(state, REPORT_FILE))
        return text.rstrip("\n").split("\n") if text and text.strip() else []
    except OSError:
        return []


def mark_report_seen(live: Optional[str] = None,
                     state: Optional[str] = None) -> None:
    """Record that a person has been shown the last merge report."""
    live = live or LIVE
    state = state or state_dir(live)
    try:
        if not _is_checkout(live) and os.path.isdir(state):
            _write(os.path.join(state, SEEN_FILE), "")
    except OSError:
        # Nothing here may fail a launch -- rule 2. The cost of losing this
        # is one report shown twice.
        pass


def _say(line: str) -> None:
    """Print a report line on a console that may not be UTF-8.

    A Windows console is cp1252 here, and a report names VALUES the user
    wrote -- a URL, a domain, a model name. An unencodable character would
    raise `UnicodeEncodeError` out of `print`, which under rule 2 must not be
    how a launch ends.
    """
    try:
        print(line)
    except UnicodeEncodeError:
        print(line.encode("ascii", "replace").decode("ascii"))


def main(argv: Optional[list] = None) -> int:
    """Always 0. The launcher ignores the status; this says why it may.

    Two modes, both spawned by `bin/venastine.mjs`: the default runs before
    the harness and merges, `--mirror` runs after the session and records
    what it left behind. The launcher owns neither decision -- it used to
    own the second one in four lines of its own, which is how the mirror
    came to be written without the version check rule 1 requires.
    """
    argv = sys.argv[1:] if argv is None else argv
    if "--mirror" in argv:
        report = mirror()
    else:
        report = reconcile(first_run="--first-run" in argv)
    for line in report.lines():
        _say(line)
    return 0


if __name__ == "__main__":                         # pragma: no cover
    sys.exit(main())
