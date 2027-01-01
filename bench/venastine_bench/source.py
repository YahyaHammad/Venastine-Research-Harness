"""The harness source a benchmark run tests: one git commit, packed.

A run names a git REF (a branch, a tag, a commit) in a GitHub
REPOSITORY (the project's own by default, or a fork). The ref is resolved
to a commit in a mirror kept under the cache, and `git archive` packs that
commit's tracked files. So two runs can compare a branch with `main`, and
the report names the exact commit each side ran.

WHY ONLY GITHUB. A run tests what anyone can fetch again, so a result can
be reproduced from the commit it names. A local checkout is never read: a
change is tested once it is pushed, and the runner cannot pick up a
developer's working tree by accident.

WHY ONLY COMMITTED FILES. `git archive` packs what the commit holds and
nothing else: no uncommitted edit, which would make a result nobody can
reproduce, and no ignored file -- `providers.json`, `.env`, a local
database -- which is where a developer's keys and history live. A dirty
worktree is not refused, because the run does not read it.

A REF IS DATA, NOT AN OPTION. It is checked against a narrow pattern and
always passed after `--` or in a position git reads as a revision, so a
ref spelled like `--upload-pack=...` cannot reach git as a flag.
"""

from __future__ import annotations

import contextlib
import hashlib
import os
import re
import subprocess  # nosec B404 - fixed git subcommands, no shell
import tempfile
from dataclasses import dataclass
from pathlib import Path

try:
    import fcntl
except ImportError:  # Windows
    fcntl = None  # type: ignore[assignment]

#: The repository a run tests unless it names another.
DEFAULT_REPO = "https://github.com/YahyaHammad/Venastine-Research-Harness"

#: The ref a run tests unless it names another.
DEFAULT_REF = "main"

#: The ref spellings accepted: git's own rules are wider, and nothing
#: here needs more than names, slashes, dots, dashes and a commit hash.
_REF = re.compile(r"[A-Za-z0-9][A-Za-z0-9._/@{}^~-]{0,199}")

#: Repository URLs accepted: https://github.com/OWNER/NAME and nothing
#: else, so no other host, no `ext::` or `file::` transport, no
#: credentials and no command in a URL.
_URL = re.compile(r"https://github\.com/[A-Za-z0-9-]{1,39}/"
                  r"[A-Za-z0-9._-]{1,100}?(\.git)?/?")

#: A full commit hash, which a mirror may have to fetch by name.
_SHA = re.compile(r"[0-9a-f]{40}")


class SourceError(ValueError):
    """The ref or the repository cannot be packed."""


@dataclass(frozen=True)
class Packed:
    """A packed commit: where the archive is and what it holds."""

    repo: str
    ref: str
    commit: str
    archive: Path


def check_ref(ref: str) -> str:
    if not isinstance(ref, str) or not _REF.fullmatch(ref) or ".." in ref:
        raise SourceError(f"not a ref this runner accepts: {ref!r}")
    return ref


def check_repo(url: str) -> str:
    if (not isinstance(url, str) or not _URL.fullmatch(url)
            or "/.." in url or url.rstrip("/").endswith("/.")):
        raise SourceError("a repository must be https://github.com/OWNER/NAME,"
                          f" not {url!r}")
    return url


def _is_windows() -> bool:
    return os.name == "nt"


def _git(args, cwd: Path, *, capture=True) -> str:
    env = {**os.environ, "GIT_TERMINAL_PROMPT": "0"}
    if _is_windows():
        env["NoDefaultCurrentDirectoryInExePath"] = "1"
    result = subprocess.run(  # nosec B603, B607 - argv list, git from PATH
        ["git", *args], cwd=cwd, check=False,
        capture_output=capture, text=True, env=env)
    if result.returncode != 0:
        raise SourceError(f"git {args[0]} failed: "
                          f"{(result.stderr or '').strip()[:400]}")
    return result.stdout


def cache_root() -> Path:
    base = os.environ.get("XDG_CACHE_HOME") or str(Path.home() / ".cache")
    return Path(base) / "venastine-bench"


@contextlib.contextmanager
def _locked(path: Path):
    """Hold `path`'s lock file, so trials that start together do not clone
    or fetch the same mirror at once. Where there is no fcntl (Windows),
    runs are expected to be one at a time."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(f"{path}.lock", "a", encoding="utf-8") as handle:
        if fcntl is not None:
            fcntl.flock(handle, fcntl.LOCK_EX)
        try:
            yield
        finally:
            if fcntl is not None:
                fcntl.flock(handle, fcntl.LOCK_UN)


def _remote_mirror(url: str, *, refresh: bool = True) -> Path:
    """A bare mirror of `url` under the cache, made on first use and
    fetched again when `refresh` is set."""
    check_repo(url)
    # One mirror per repository, however the URL is spelled: GitHub's
    # names are case-blind and take an optional .git and slash.
    name = url.rstrip("/").removesuffix(".git").lower()
    key = hashlib.sha256(name.encode("utf-8")).hexdigest()[:16]
    mirror = cache_root() / "repos" / key
    with _locked(mirror):
        if not mirror.exists():
            _git(["clone", "--bare", "--filter=blob:none", "--", url,
                  str(mirror)], cwd=mirror.parent)
        elif refresh:
            # `+` on both: a branch force-pushed or a tag moved upstream
            # is followed, where `--tags` alone refuses to move a tag.
            _git(["fetch", "--prune", "origin",
                  "+refs/heads/*:refs/heads/*",
                  "+refs/tags/*:refs/tags/*"], cwd=mirror)
    return mirror


def _commit(where: Path, ref: str) -> str:
    return _git(["rev-parse", "--verify", "--end-of-options",
                 f"{ref}^{{commit}}"], cwd=where).strip()


def resolve(repo: str | None, ref: str | None) -> tuple[Path, str]:
    """(the mirror to read, the commit `ref` names there).

    A branch or tag is fetched afresh. A full commit hash is looked up in
    the mirror first, since a commit cannot change, and fetched by its
    hash only when the mirror lacks it: a pull request's merge commit is
    on no branch. So a run that resolves its ref once and hands every
    trial the hash tests one commit throughout, however `main` moves."""
    ref = check_ref(ref or DEFAULT_REF)
    url = check_repo(repo or DEFAULT_REPO)
    is_hash = bool(_SHA.fullmatch(ref))
    where = _remote_mirror(url, refresh=not is_hash)
    try:
        commit = _commit(where, ref)
    except SourceError:
        if not is_hash:
            raise
        with _locked(where):
            _git(["fetch", "origin", ref], cwd=where)
        commit = _commit(where, ref)
    if not re.fullmatch(r"[0-9a-f]{40}([0-9a-f]{24})?", commit):
        raise SourceError(f"git named no commit for {ref!r}")
    return where, commit


def pack(repo: str | None, ref: str | None) -> Packed:
    """Pack `ref`'s commit, once: an archive already made for the same
    commit is reused, since a commit's tree cannot change."""
    where, commit = resolve(repo, ref)
    out_dir = cache_root() / "src"
    out_dir.mkdir(parents=True, exist_ok=True)
    archive = out_dir / f"{commit}.tar.gz"
    if not archive.exists():
        fd, partial = tempfile.mkstemp(dir=out_dir, suffix=".partial")
        os.close(fd)
        try:
            _git(["archive", "--format=tar.gz", f"--output={partial}",
                  commit], cwd=where)
            # A rename is atomic, so concurrent trials see a whole archive
            # or none, never half of one.
            os.replace(partial, archive)
        finally:
            if os.path.exists(partial):
                os.unlink(partial)
    return Packed(repo=repo or DEFAULT_REPO, ref=ref or DEFAULT_REF,
                  commit=commit, archive=archive)
