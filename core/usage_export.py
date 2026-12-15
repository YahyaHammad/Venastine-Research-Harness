"""
core/usage_export.py

A chat run's token counts, written to a file when the run ends, for a
program that drives the harness from outside (`--usage-json`).

WHY A FILE AND NOT THE DATABASE. The benchmark runner under `bench/`
starts one chat run per task inside a throwaway container and reads what
it cost afterwards. The ledger `/usage` shows (§97, `core/usage_view.py`)
lives only as long as the shell, so the shell writes it out as it leaves,
in the ledger's own shape: by source, then by (provider, model), each with
the provider's own counts and how many calls reported each count.

"NOT REPORTED" STAYS ABSENT. `UsageTally.totals` holds a key only once a
call reported it, and that is written as it is: a reader that wants a
number for a count no call reported gets none, never a zero (§97, UF5).

THE FILE IS NEW OR NOTHING. The path must not exist when the run starts,
its folder must, and it is created with O_EXCL and, where the platform
has it, O_NOFOLLOW, mode 0600. So the flag cannot be used to overwrite a
file, or to write through a link someone planted at that path while the
run was going. A write that fails is logged and the run's exit stands:
the counts are a report on the run, not part of it.
"""

from __future__ import annotations

import json
import logging
import os
from pathlib import Path

from core import usage_view

logger = logging.getLogger(__name__)

#: What the file says it is, so a reader can refuse a file it does not
#: know rather than read a different shape as this one.
FORMAT = "venastine-usage"
VERSION = 1


def check_path(raw: str) -> str | None:
    """Why `raw` cannot be the usage file, or None if it can.

    Checked when the flag is parsed, before anything runs, so a run is
    never spent only to find its report has nowhere to go."""
    if not raw or not raw.strip():
        return "--usage-json needs a file path."
    path = Path(raw)
    if os.path.lexists(path):
        return (f"--usage-json will not replace an existing file: {raw}. "
                "Name a path that does not exist yet.")
    parent = path.parent if str(path.parent) else Path(".")
    if not parent.is_dir():
        return f"--usage-json's folder does not exist: {parent}"
    return None


def document(ledger, provider: str, model: str, thread_id) -> dict:
    """The file's content for `ledger`, a `usage_view.UsageLedger`."""
    sections, runs = (ledger.snapshot()
                      if isinstance(ledger, usage_view.UsageLedger)
                      else ({}, {}))
    sources = {}
    for source, blocks in sections.items():
        sources[source] = [
            {"provider": block_provider,
             "model": block_model,
             "calls": tally.calls,
             "totals": dict(tally.totals),
             "reported": dict(tally.reported)}
            for (block_provider, block_model), tally in blocks
        ]
    return {
        "format": FORMAT,
        "version": VERSION,
        "provider": provider,
        "model": model,
        "thread_id": str(thread_id) if thread_id else None,
        "sources": sources,
        "runs": dict(runs),
    }


def _open_new(path: Path) -> int:
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL
    flags |= getattr(os, "O_NOFOLLOW", 0)
    return os.open(path, flags, 0o600)


def write(path, ledger, provider: str, model: str, thread_id) -> bool:
    """Write the file. True if it was written; a failure is logged."""
    try:
        text = json.dumps(document(ledger, provider, model, thread_id),
                          indent=2, sort_keys=True)
        fd = _open_new(Path(path))
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(text + "\n")
        return True
    except OSError as error:
        logger.warning("usage file %s was not written: %s", path, error)
        return False


class UsageSink:
    """Where `run_chat` hands its session, so `main` can write the
    session's ledger however the chat loop ended."""

    def __init__(self, path: str):
        self.path = path
        self.session = None

    def attach(self, session) -> None:
        self.session = session

    def write(self) -> bool:
        session = self.session
        if session is None:
            # The run ended before its session existed; there is still a
            # report to make, and it is that nothing was counted.
            return write(self.path, None, "", "", None)
        return write(self.path, getattr(session, "usage", None),
                     getattr(session, "provider_name", ""),
                     getattr(session, "model", ""),
                     getattr(session, "thread_id", None))
