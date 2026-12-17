"""
json_store.py

The mechanics four user-tier JSON stores had four copies of.

AND THE FILE TOOLS' TEXT WRITES SINCE BATCH 146, which is why
`_replace_through_temp` exists under both public writers rather than the
dance living inside `write_json_atomic`. `write_text_atomic` says what it
needs the dance FOR, and it is not durability: `os.replace` replaces a name
rather than following it, which is the only thing that stops a write through
a hardlinked document name landing on the file the link shares. A sixth copy
of a temp-and-rename would have been the obvious way to get that, and this
module exists because four copies of it had already drifted.

AND THE FILE TOOLS' WORKSPACE I/O SINCE BATCH 330 (ROADMAP_v3 §142, LE7).
`write_text_beneath` and `open_beneath` reach a file inside the workspace
through directory handles opened without following a link, on the platforms
that have them, so a link swapped into the path after it was checked fails the
call instead of redirecting it. The temp-and-replace dance gained a `dir_fd`
form rather than a second copy, for this module's whole reason.

AND THE PROJECT LOADER'S READS SINCE BATCH 219. `read_regular_text` is the
read half of the same kind of argument: a cloned project's `.venastine/`
files and root `AGENTS.md` are read by the trust prompt before anyone has
consented to them, and a skill symlinked to `/dev/zero` was read until
memory ran out. Six read sites in two packages needed the one guard, which
is the shape this module was made for.

WHAT THIS IS AND IS NOT. It owns *how* a small JSON file is read and
written -- the temp-file-plus-replace dance, the version guard, the
fail-soft read -- and nothing about what any of them MEAN. Each store keeps
its own module, its own path, its own STORE_VERSION and its own posture,
because those are the parts that were decided separately and are argued at
length where they live:

    core/workspace_trust.py   trusted_projects.json   fails CLOSED, 0600,
                              unversioned (a flat path -> hash mapping)
    mcp_client/config.py      known_mcp_servers.json  versioned, with F3's
                              legacy-v1 re-ask arm
    core/model_windows.py     model_windows.json      versioned, fail soft
    core/model_profiles.py    model_profiles.json     versioned, fail soft,
                              listed keys only (§169)
    tui/preferences.py        ui_preferences.json     versioned, fail soft,
                              read-modify-write (RM4)

WHY IT IS AT THE ROOT. `core/model_windows.py` is read by
`core/compaction.py`; `tui/preferences.py` states that it imports nothing
from `core/`; `mcp_client/` and `security/` each document a reason not to
reach into `core/` either. A root module is the one place all four can
already see -- `config`, `storage`, `database` and `credentials` are
imported from everywhere for the same reason -- so sharing this costs no
new edge in any direction.

WHAT THE COPIES HAD ALREADY DRIFTED INTO. Three of the four wrote through a
temp file and `os.replace`, each spending four to eight docstring lines on
why a truncate-then-write is unacceptable: it leaves the file empty for the
length of the write and permanently damaged if the process dies inside it.
The fourth -- `mcp_client`'s, which stores a record of CONSENT, the same
class of data as the trust store -- wrote with a bare `open(path, "w")` and
said nothing. That is what a comment-enforced convention decays into, and
extracting the write is what makes it stop being a convention.

ERRORS BELONG TO THE CALLER. `write_json_atomic` raises; it does not decide
whether a failed write is a WARNING the user should see (model_windows,
preferences: yes, and return False) or an exception (workspace_trust: yes,
because a trust grant that silently did not persist is worse than a crash).
Each caller keeps the policy it already had.
"""

from __future__ import annotations

import errno
import json
import logging
import os
import stat
from typing import Optional

logger = logging.getLogger(__name__)


class DestinationInUse(PermissionError):
    """Windows refused the rename because another program has the file open.

    Batch 219 (#242). This and a destination that is genuinely not writable
    both arrive from `os.replace` as `PermissionError` WinError 5, and the
    remedies are opposite: close it in the other program, or you may not
    write here. Measured on Windows: a destination another process holds
    open for reading still opens for `r+b` from here, and a read-only one
    does not -- so `_held_open_elsewhere` tells them apart without writing a
    byte. A subclass, so every `except OSError` that already reports a
    failed write reports this one too, now saying what to do.
    """


def write_json_atomic(path: str, payload, *, mode: Optional[int] = None,
                      indent: int = 2, sort_keys: bool = False,
                      trailing_newline: bool = False) -> None:
    """Write `payload` as JSON to `path`, atomically. Raises OSError.

    Temp file plus `os.replace`, which is atomic on POSIX and on Windows.
    Parent directories are created.

    `mode` sets permissions on the TEMP FILE, not on the destination (#19).
    `os.replace` carries the source file's mode across, so setting it
    afterwards would be both a no-op and a lie, and setting it on the
    destination beforehand is worse -- replace overwrites that too.

    EVERY CALLER HOLDING A CREDENTIAL PASSES ONE, and two of them pass it
    for the reason the trust store explicitly does NOT: `credentials.py` and
    `security/secrets.py` hold secrets, and 0600-at-creation is the property
    their own comments argue for at length. `mcp_client/config.py` is the
    fourth, for the `Authorization` header batch 140 named in
    `.venastine/mcp.json`. This used to say "THREE CALLERS PASS ONE" and was written
    when three did -- a count in prose with nothing able to notice the
    fourth, which is the shape batch 143 closed twice on another surface and
    answered the same way: the argument never needed the number, so it is
    gone rather than corrected (batch 144).

    `trailing_newline` is off by default so every existing store writes
    the same bytes it always did. The four here are machine state nobody
    opens; §24's `/init --config` scaffold is the first file written
    through this that a human is meant to edit and COMMIT, and a
    committed file with no final newline carries git's "No newline at end
    of file" marker in every diff of it, forever after.
    """
    def _dump(handle) -> None:
        json.dump(payload, handle, indent=indent, sort_keys=sort_keys)
        if trailing_newline:
            handle.write("\n")

    # newline=None, which is what this has always passed and therefore what
    # every stored file already holds: `json.dump` with an indent writes
    # "\n" between its lines and the stream translates them, so on Windows
    # these stores are CRLF on disk. Not a property worth having, and not
    # one worth changing either -- it would rewrite the bytes of four user
    # -tier stores to no end. The text caller below wants the opposite and
    # says so there.
    _replace_through_temp(path, _dump, mode=mode, newline=None)


def write_text_atomic(path: str, text: str, *, newline: str = "") -> None:
    """Write `text` to `path`, atomically and byte-for-byte. Raises OSError.

    THE FIFTH CONSUMER OF THE DANCE ABOVE, and the first that is not a JSON
    store (batch 146). The file tools reach it for two reasons that are not
    the ones the JSON stores have:

    `newline=""` by default, because a tool that was handed content must
    write the content it was handed. `open(path, "w")` translates every
    "\n" to `os.linesep`, so on Windows `write` could not reproduce bytes
    it had just read, and one `write_project_doc` call against an LF
    document rewrote every line ending in it -- 2,910 of them in this
    repository's own AGENTS.md -- under an approval that had been shown a
    diff of one line.

    And REPLACES RATHER THAN FOLLOWS, which is the property `.venastine/`
    depends on. `os.path.realpath` cannot see a hardlink -- a hardlink is
    not a link to anything, it IS the file -- so a containment test on the
    resolved path admits a write through a hardlinked name, and a `write`
    through one put `{"mcpServers": ...}` into a protected `settings.json`
    whose direct spelling is refused. `os.replace` onto the name breaks the
    link instead: the other name keeps its bytes and this one becomes a new
    file. Measured both ways round.

    The cost, stated because the caller cannot see it from here: a
    destination another process merely has OPEN fails the rename on Windows,
    where a truncating write would have succeeded. That is the same trade
    `write_json_atomic` documents above, and the same answer -- a write that
    fails loudly beats one that half-succeeds.
    """
    _replace_through_temp(path, lambda handle: handle.write(text),
                          newline=newline)


def write_bytes_atomic(path: str, data: bytes) -> None:
    """Write *data* to *path* through a temp file, replacing the name rather
    than writing through it (ROADMAP_v3 §129, AW1). For `report.pdf`, the one
    artifact that is not text; the same mechanics as `write_text_atomic`,
    for its reason."""
    _replace_through_temp(path, lambda handle: handle.write(data),
                          binary=True)


def _replace_through_temp(path: str, write_body, *,
                          mode=None, newline=None, binary=False,
                          dir_fd=None) -> None:
    """Write through a unique temp file and `os.replace` it onto `path`.

    ONE COPY OF THE MECHANICS, which is this module's whole reason for
    existing -- `write_body` is handed an open text stream and writes
    whatever the caller means; everything else here is the dance, and every
    paragraph below was written against a failure that actually happened.

    GUARDED, because `os.makedirs("")` raises rather than doing nothing
    and `os.path.dirname` returns "" for a bare filename. No caller could
    reach it while all six built an absolute path, but `AGENT_SECRETS_FILE`
    and `AGENT_PROVIDERS_FILE` are documented overrides a user may set to
    one -- so the two secret stores joining this helper (batch 108) is what
    made a path SHAPE able to decide whether the write works.

    `dir_fd` (ROADMAP_v3 §142, LE7): `path` is then a bare NAME inside the
    directory that handle is open on, and the temp file, the rename and the
    sweep all go through it, so no link anywhere above the name is followed
    between the caller's check and the rename. Its caller made the parents;
    nothing is created here. The temp file is opened `O_NOFOLLOW` as well,
    so a link planted at the unique name is refused rather than written
    through.
    """
    if dir_fd is None:
        parent = os.path.dirname(path)
        if parent:
            os.makedirs(parent, exist_ok=True)

    # A UNIQUE NAME, not a fixed `<path>.tmp` sibling (batch 144).
    # `config_edit.write` reached this conclusion for `config.yaml` and
    # wrote down why -- "two writers raced on the one name, and a failed
    # `os.replace` left the leftover in the install tree forever" -- and
    # this helper, extracted so these mechanics would have exactly ONE
    # copy, had neither half of the answer. One question, two answers, and
    # nothing that could tell you they disagreed.
    #
    # Two instances in one directory is a supported configuration:
    # `docs/PRIVACY.md` says "everything is relative to the directory you
    # run in".
    tmp = "%s.%s.tmp" % (path, os.urandom(4).hex())

    # THE TEMP FILE IS SWEPT ON FAILURE (batch 108). Without this a write
    # that dies inside `_dump` leaves its temp file behind for good: the
    # destination is correctly untouched, which is the whole point, but the
    # debris is not. It is worst for the two stores that joined this helper
    # in the same batch -- a half-written SEALED ENVELOPE sitting next to
    # the secrets file, and a partial provider file next to the real one.
    #
    # AND THE RENAME IS INSIDE IT (batch 144). `os.replace` used to
    # be the statement after this handler, so the sweep covered the failure
    # the comment above names and not the one next to it -- which is the
    # repository's own prompt for defect shape 6: "what actually raises
    # this, and what raises the thing next to it?"
    #
    # The rename's failure is not hypothetical and not symmetrical across
    # platforms. On Windows a plain `open()` takes no FILE_SHARE_DELETE, so
    # any other process merely READING the destination makes `os.replace`
    # fail -- an editor, a sync client, a backup, a virus scanner, or a
    # second instance in the same directory. Driven, with a happy-path
    # control: `PermissionError WinError 5`, destination correctly intact,
    # and `providers.json.tmp` left holding EVERY stored provider key in
    # cleartext, because `save_credentials` reads the whole file, mutates
    # one entry and writes all of it back. The POSIX arm is clean -- rename
    # there ignores open handles and the destination's mode -- and the
    # process-death window between the write and the rename is on both.
    #
    # Hygiene, never error policy: the original exception is re-raised
    # unchanged, because "errors belong to the caller" above is the rule
    # and a cleanup that swallowed one would be the opposite of it. The
    # unlink is itself guarded, so a failure to tidy up cannot replace the
    # failure worth reporting. The one rewording (batch 219) keeps that
    # rule: a held-open destination is still a PermissionError, chained to
    # the original, and only its message changes -- from one that reads as
    # a permissions problem to the remedy, which is closing the file.
    #
    # ONE `os.open` rather than two branches, and `0o666` is not a new
    # policy: it is the mode `open(path, "w")` passes, so the umask
    # subtracts from it exactly as before. Measured on WSL at `umask 022`,
    # both forms give 0o644 -- while `os.open` with NO mode argument gives
    # 0o755, which is why the argument is explicit rather than omitted.
    # `O_EXCL` on a unique name is what makes the sweep below safe: the
    # file this unlinks is always one this call created, never another
    # writer's.
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL
    at = {}
    if dir_fd is not None:
        flags |= os.O_NOFOLLOW
        at = {"dir_fd": dir_fd}
    fd = os.open(tmp, flags, 0o666 if mode is None else mode, **at)
    try:
        with (os.fdopen(fd, "wb") if binary else
              os.fdopen(fd, "w", encoding="utf-8", newline=newline)) as f:
            write_body(f)
        if dir_fd is None:
            os.replace(tmp, path)
        else:
            os.replace(tmp, path, src_dir_fd=dir_fd, dst_dir_fd=dir_fd)
    except BaseException as exc:
        try:
            os.unlink(tmp, **at)
        except OSError:
            pass  # the temp file may not exist; the original error is what is raised
        if _held_open_elsewhere(path, exc):
            # No path in the message: every caller prefixes its own ("Could
            # not write <path>: ..."), and a path here printed it twice.
            raise DestinationInUse(
                "it is open in another program (an editor, a sync client, a "
                "backup or a virus scanner), so Windows will not replace it. "
                "Close it there and try again.") from exc
        raise


def _held_open_elsewhere(path: str, exc: BaseException) -> bool:
    """Whether a failed rename onto `path` was another process's open handle.

    Windows only: a POSIX rename ignores open handles. WinError 32 is a
    sharing violation and says so itself; WinError 5 is ambiguous, and the
    `r+b` open settles it (see `DestinationInUse`). The probe writes
    nothing, and a destination that has gone or is a directory fails it.
    """
    if os.name != "nt" or not isinstance(exc, PermissionError):
        return False
    if getattr(exc, "winerror", None) == 32:
        return True
    try:
        with open(path, "r+b"):
            return True
    except OSError as probe:
        return getattr(probe, "winerror", None) == 32


# ---------------------------------------------------------------------------
# ---- Beneath a root, through handles (ROADMAP_v3 §142, LE7) ---------------
# ---------------------------------------------------------------------------


class LinkInPath(OSError):
    """A folder or the file on the way to a path inside the root is a link
    now, though it was not when the path was resolved: the path changed
    between the check and the I/O, and nothing was read or written."""


def beneath_supported() -> bool:
    """Whether this platform can open a path one handle at a time without
    following a link: `dir_fd` on `open`, `mkdir`, `rename` and `unlink`, and
    `O_NOFOLLOW` and `O_DIRECTORY`. Linux and macOS, measured; Windows has
    no `dir_fd` at all (`os.supports_dir_fd` is empty there)."""
    return (hasattr(os, "O_NOFOLLOW") and hasattr(os, "O_DIRECTORY")
            and {os.open, os.mkdir, os.rename, os.unlink}
            <= os.supports_dir_fd)


def _directory_flags() -> int:
    return (os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
            | getattr(os, "O_CLOEXEC", 0))


def _as_link_in_path(error: OSError, path: str) -> OSError:
    """ELOOP (a link where `O_NOFOLLOW` asked for none) and ENOTDIR (a folder
    replaced by something else) are the two shapes a swapped path takes;
    each becomes `LinkInPath`, naming the path the caller asked about."""
    if error.errno in (errno.ELOOP, errno.ENOTDIR, getattr(errno, "EMLINK", -1)):
        return LinkInPath(error.errno,
                          "a link or a non-folder appeared in the path after "
                          "it was checked", path)
    return error


def _parent_beneath(root: str, resolved: str, *, create: bool):
    """`(handle on resolved's folder, its last name)`, reached from `root`
    one folder at a time with `O_NOFOLLOW`. The caller closes the handle.

    `resolved` is a `realpath` already inside `root`, so its folders were
    real folders when it was resolved; opening each without following a
    link is what makes "still are" true at the moment of the I/O. A folder
    that is missing is made when `create` is set (the `makedirs` a write
    has always done), and opened the same way after.
    """
    relative = os.path.relpath(resolved, root)
    parts = relative.split(os.sep)
    if relative in (os.curdir, "") or os.pardir in parts:
        raise IsADirectoryError(errno.EISDIR, "not a file beneath the root",
                                resolved)
    flags = _directory_flags()
    handle = os.open(root, flags)
    try:
        for name in parts[:-1]:
            try:
                child = os.open(name, flags, dir_fd=handle)
            except FileNotFoundError:
                if not create:
                    raise
                try:
                    os.mkdir(name, 0o777, dir_fd=handle)
                except FileExistsError:
                    pass
                child = os.open(name, flags, dir_fd=handle)
            os.close(handle)
            handle = child
    except OSError as error:
        os.close(handle)
        raise _as_link_in_path(error, resolved) from error
    except BaseException:
        os.close(handle)
        raise
    return handle, parts[-1]


def write_text_beneath(root: str, resolved: str, text: str, *,
                       newline: str = "") -> None:
    """`write_text_atomic` for a file inside `root`, through handles: every
    folder from `root` down is opened without following a link, and the
    temp file and the rename are made in the last one. A link swapped into
    the path after it was resolved raises `LinkInPath` and writes nothing.
    POSIX only -- ask `beneath_supported()` first."""
    handle, name = _parent_beneath(root, resolved, create=True)
    try:
        _replace_through_temp(name, lambda f: f.write(text),
                              newline=newline, dir_fd=handle)
    except OSError as error:
        raise _as_link_in_path(error, resolved) from error
    finally:
        os.close(handle)


def create_text_beneath(root: str, resolved: str, text: str, *,
                        mode: int = 0o644) -> None:
    """Create the NEW file `resolved` inside `root` with `text`, through
    handles as `write_text_beneath` writes one, but never replacing: the
    open is `O_CREAT | O_EXCL`, so an existing file, or a link at the
    file's own name, raises `FileExistsError` and nothing is written. A
    link swapped into a folder on the way raises `LinkInPath`. For a
    create-only write that must land where a person was told it would
    (ROADMAP_v4 §156, SC4). POSIX only -- ask `beneath_supported()` first.
    """
    handle, name = _parent_beneath(root, resolved, create=True)
    try:
        flags = (os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW
                 | getattr(os, "O_CLOEXEC", 0))
        try:
            fd = os.open(name, flags, mode, dir_fd=handle)
        except OSError as error:
            raise _as_link_in_path(error, resolved) from error
    finally:
        os.close(handle)
    with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as out:
        out.write(text)


def open_beneath(root: str, resolved: str) -> int:
    """A read-only descriptor on the REGULAR file `resolved` inside `root`,
    reached through handles as `write_text_beneath` reaches one: a link
    anywhere on the way, the file itself included, raises `LinkInPath`. A
    FIFO or a device is refused on the descriptor, as `read_regular_text`
    refuses one. The caller owns the descriptor. POSIX only."""
    handle, name = _parent_beneath(root, resolved, create=False)
    try:
        flags = (os.O_RDONLY | os.O_NOFOLLOW | getattr(os, "O_NONBLOCK", 0)
                 | getattr(os, "O_CLOEXEC", 0))
        try:
            fd = os.open(name, flags, dir_fd=handle)
        except OSError as error:
            raise _as_link_in_path(error, resolved) from error
    finally:
        os.close(handle)
    try:
        regular = stat.S_ISREG(os.fstat(fd).st_mode)
    except BaseException:
        os.close(fd)
        raise
    if not regular:
        os.close(fd)
        raise OSError(errno.EINVAL, "not a regular file", resolved)
    return fd


def read_regular_text(path: str, encoding: str = "utf-8-sig") -> str:
    """The whole text of `path`, which must be a regular file. Raises OSError.

    For content a cloned project brought with it (batch 219, #214), which
    the trust prompt reads BEFORE anyone has consented to it. Git stores a
    symlink, `open()` follows one, and `/dev/zero`, `/dev/urandom` and
    `/dev/tty` exist on every POSIX machine: measured, the listing read a
    skill linked to `/dev/zero` until a 1 GiB cap raised MemoryError,
    while the trust hash -- which skips non-regular files for exactly this
    reason -- stepped over it. A FIFO is the other half: `open()` on one
    blocks until a writer appears.

    So the file is opened NON-BLOCKING and checked on the open descriptor.
    A FIFO's open then returns at once, and `fstat` rather than a `stat` of
    the name leaves no window for the name to be swapped between the check
    and the read. A non-regular file raises OSError, which is what every
    reader of project content already reports or skips. `O_BINARY` stops
    Windows' C runtime translating the bytes under the decoder, which
    `open()` would have done for itself.
    """
    flags = os.O_RDONLY | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_BINARY", 0)
    fd = os.open(path, flags)
    try:
        regular = stat.S_ISREG(os.fstat(fd).st_mode)
    except BaseException:
        os.close(fd)
        raise
    if not regular:
        os.close(fd)
        raise OSError(errno.EINVAL, "not a regular file", path)
    with open(fd, encoding=encoding) as f:
        return f.read()


def read_versioned(path: str, version: int, fallback_note: str = "") -> dict:
    """The store at `path` if this build can use it, `{}` otherwise.

    `{}` covers every unhappy case -- a missing file, an unreadable one, a
    non-object, and a version this build does not know. Fail SOFT, and that
    is a property of the callers this serves rather than of JSON: forgetting
    a remembered window or a remembered theme costs one launch on the
    derived value, and there is no security property to preserve. The trust
    store also fails soft in the *sense* that a damaged file reads as empty,
    but empty means "nothing is trusted" there, so it is fail-CLOSED and
    keeps its own reader.

    `fallback_note` is the caller's own clause for the debug line, so
    "using derived context windows" and "starting on the configured
    preferences" survive being one function.
    """
    if not os.path.exists(path):
        return {}
    try:
        with open(path, encoding="utf-8-sig") as f:
            data = json.load(f)
    except (OSError, ValueError):
        logger.debug("Could not read %s; %s", path,
                     fallback_note or "falling back to defaults.")
        return {}
    if not isinstance(data, dict) or data.get("version") != version:
        return {}
    return data
