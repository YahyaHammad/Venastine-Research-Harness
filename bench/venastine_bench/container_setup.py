"""Runs INSIDE a benchmark task's container, never on your machine.

The adapter (`agent.py`) uploads this file beside the packed harness and
runs it with the harness's own Python, twice:

  posture ROOT [--shell-timeout S] [--max-iterations N]
      edits ROOT/config.yaml -- the copy unpacked in the container, which
      must be ~/.venastine-bench/harness -- to
      the benchmark posture below, then reads it back and checks it.
  providers EXAMPLE OUT NAME [--base-url URL]
      writes the one provider entry the run uses to OUT, in
      ~/.venastine-bench/state, mode 0600, with
      its key read from VENASTINE_BENCH_API_KEY.

THE BENCHMARK POSTURE (the owner's choice, item 5 of the runner's
design): every file and shell tool on and nothing asks, because a
benchmark task has nobody to answer a prompt and is scored on what the
agent did. It is safe there for one reason only: the container is the
task's, throwaway, and holds nothing of yours. Nothing in the harness
itself knows about this posture -- no flag, no environment variable, no
setting name -- it is ordinary config.yaml values, written into a copy
of the file that exists only in that container. The tests in
tests/test_bench_posture.py hold all of that.

STANDARD LIBRARY AND ruamel.yaml ONLY, which the harness's own runtime
already has, so this needs nothing installed beyond requirements.txt.
"""

from __future__ import annotations

import argparse
import json
import os
import stat
import sys
from pathlib import Path

#: The keys the posture sets, in the address space `/config` uses, and
#: their values. The permissive preset's tools, plus what lets them run
#: with nobody to ask: `never`, and the host fallback, which IS the task
#: container (there is no Docker inside it to sandbox further). The
#: fallback runs a command only where host_commands lets it, and under
#: `never` only `allowed` does, since nothing can ask. The host's own
#: environment and limits (host_inherit_environment, host_no_limits) are
#: left as shipped: a command there gets neither.
POSTURE = {
    "shell_approval_mode": "never",
    "host_fallback": True,
    "host_commands": "allowed",
    "allow_git_writes": True,
    # Both answers are `ask` or `refuse`; with nobody to ask, refuse.
    "file_link_escape": "refuse",
    "file_hook_write": "refuse",
    "tools.read": "allowed",
    "tools.view_image": "allowed",
    "tools.write": "allowed",
    "tools.edit": "allowed",
    "tools.shell": "allowed",
    "tools.shell_background": "allowed",
    "tools.shell_monitor": "allowed",
    "tools.shell_interactive": "allowed",
    "tools.shell_input": "allowed",
}

#: Every tool left at `ask` is allowed as well: a tool set to ask is not
#: offered where nothing can ask, and a tool nobody chose to withhold would
#: be scored as the harness's failure. A tool the file ships `disabled`
#: that the posture does not name stays disabled.
TOOLS = "tools"
ASK, ALLOWED = "ask", "allowed"

#: The config keys the two run options write.
SHELL_TIMEOUT_KEY = "shell_timeout_s"
STEP_CAP_KEY = "max_steps"

#: Where, under the home folder, the adapter unpacks the copy and keeps
#: the run's state (agent.py's SRC_DIR and STATE_DIR). The script acts on
#: nothing else: pointed at any other folder -- a user's install, an npm
#: package, a project -- it refuses before reading it.
COPY_PATH = ".venastine-bench/harness"
STATE_PATH = ".venastine-bench/state"

#: The environment variable the provider key arrives in. Read here, in the
#: container, and by nothing in the harness.
KEY_ENV = "VENASTINE_BENCH_API_KEY"


def _yaml():
    from ruamel.yaml import YAML

    yaml = YAML()
    yaml.preserve_quotes = True
    yaml.width = 4096
    return yaml


def _set(doc, dotted: str, value) -> None:
    parts = dotted.split(".")
    node = doc
    for part in parts[:-1]:
        if part not in node:
            raise KeyError(f"config.yaml has no {'.'.join(parts[:-1])}")
        node = node[part]
    if parts[-1] not in node:
        raise KeyError(f"config.yaml has no {dotted}")
    node[parts[-1]] = value


def apply_posture(text: str, *, shell_timeout: int | None = None,
                  max_iterations: int | None = None) -> str:
    """config.yaml's text with the benchmark posture written in.

    A key the file does not have is an error, not an addition: a posture
    that names a setting the harness no longer reads would claim a run
    was set up in a way it was not."""
    import io

    yaml = _yaml()
    doc = yaml.load(text)
    for dotted, value in POSTURE.items():
        _set(doc, dotted, value)
    for name, value in list(doc[TOOLS].items()):
        if value == ASK:
            doc[TOOLS][name] = ALLOWED
    if shell_timeout is not None:
        _set(doc, SHELL_TIMEOUT_KEY, int(shell_timeout))
    if max_iterations is not None:
        _set(doc, STEP_CAP_KEY, int(max_iterations))
    out = io.StringIO()
    yaml.dump(doc, out)
    return out.getvalue()


def check_posture(text: str) -> list:
    """What in `text` differs from the posture; empty when it holds."""
    doc = _yaml().load(text)
    wrong = []
    for dotted, value in POSTURE.items():
        node = doc
        for part in dotted.split("."):
            node = node.get(part) if hasattr(node, "get") else None
        if node != value:
            wrong.append(dotted)
    for name, value in doc[TOOLS].items():
        if value == ASK:
            wrong.append(f"{TOOLS}.{name}")
    return wrong


def provider_entry(example: dict, name: str, key: str,
                   base_url: str | None = None) -> dict:
    """The providers file for one run: `name`'s entry from the shipped
    example, with the key and, if given, the endpoint filled in."""
    if name not in example:
        raise KeyError(f"no provider named {name} in providers.json.example")
    entry = dict(example[name])
    entry["API_KEY"] = key
    if base_url:
        entry["API_URL"] = base_url
    return {name: entry}


def refuse_root(root: Path) -> str | None:
    """Why `root` is not a benchmark copy, or None if it may be one.

    The posture is for the unpacked archive in a task container. A git
    checkout is never that: `git archive` packs no `.git`, and the copy
    the adapter unpacks is not the checkout this file sits in. So a
    command that points this script at a real checkout -- yours, or the
    one an agent is working in -- is refused before anything is read.
    Nor is any folder but ~/COPY_PATH one: an installed harness has no
    `.git` and does have a config.yaml, so the other checks alone would
    let this script set the posture on a user's own install."""
    root = root.resolve()
    # Home resolved, the rest not: a link anywhere under the home folder
    # on the way to the copy makes the two differ, so a link from
    # ~/.venastine-bench/harness to an install is refused too.
    if root != Path.home().resolve() / COPY_PATH:
        return f"{root} is not ~/{COPY_PATH}, where the adapter unpacks the copy"
    if (root / ".git").exists():
        return f"{root} is a git checkout, not a benchmark copy"
    here = Path(__file__).resolve().parents
    if len(here) > 2 and root == here[2]:
        return f"{root} is the checkout this script came from"
    config = root / "config.yaml"
    if config.is_symlink():
        return f"{config} is a symlink, not a benchmark copy"
    if not config.is_file():
        return f"{root} has no config.yaml"
    return None


def _read_regular(path: Path) -> str:
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
    fd = os.open(path, flags)
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise OSError(f"{path} is not a regular file")
        with os.fdopen(fd, "r", encoding="utf-8") as handle:
            fd = -1
            return handle.read()
    finally:
        if fd >= 0:
            os.close(fd)


def _write_regular(path: Path, text: str) -> None:
    flags = os.O_WRONLY | os.O_TRUNC | getattr(os, "O_NOFOLLOW", 0)
    fd = os.open(path, flags)
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise OSError(f"{path} is not a regular file")
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            fd = -1
            handle.write(text)
    finally:
        if fd >= 0:
            os.close(fd)


def _write_private(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    flags = os.O_WRONLY | os.O_CREAT | os.O_TRUNC | getattr(os, "O_NOFOLLOW", 0)
    fd = os.open(path, flags, 0o600)
    # The mode above applies only to a new file; an old one keeps its own.
    if hasattr(os, "fchmod"):
        os.fchmod(fd, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as handle:
        handle.write(text)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="container_setup")
    sub = parser.add_subparsers(dest="command", required=True)
    posture = sub.add_parser("posture")
    posture.add_argument("root")
    posture.add_argument("--shell-timeout", type=int)
    posture.add_argument("--max-iterations", type=int)
    providers = sub.add_parser("providers")
    providers.add_argument("example")
    providers.add_argument("out")
    providers.add_argument("name")
    providers.add_argument("--base-url")
    args = parser.parse_args(argv)

    if args.command == "posture":
        refused = refuse_root(Path(args.root))
        if refused:
            print(f"refused: {refused}", file=sys.stderr)
            return 2
        config = Path(args.root) / "config.yaml"
        text = apply_posture(_read_regular(config),
                             shell_timeout=args.shell_timeout,
                             max_iterations=args.max_iterations)
        _write_regular(config, text)
        wrong = check_posture(_read_regular(config))
        if wrong:
            print(f"posture did not hold: {wrong}", file=sys.stderr)
            return 1
        print("benchmark posture written")
        return 0

    key = os.environ.get(KEY_ENV, "")
    if not key and not args.base_url:
        print(f"{KEY_ENV} is empty: no key for the run", file=sys.stderr)
        return 1
    out = Path(args.out)
    state = Path.home().resolve() / STATE_PATH
    if out.parent.resolve() != state or out.name in ("", ".", ".."):
        print(f"refused: {out} is not in ~/{STATE_PATH}", file=sys.stderr)
        return 2
    example = json.loads(Path(args.example).read_text(encoding="utf-8"))
    entry = provider_entry(example, args.name, key, args.base_url)
    _write_private(out, json.dumps(entry, indent=2))
    print(f"provider {args.name} written")
    return 0


if __name__ == "__main__":
    sys.exit(main())
