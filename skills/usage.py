"""
skills/usage.py

ROADMAP_v4 §155 (SU1-SU6). Which skills get used: one JSON line each time
the model loads a skill with `load_skill` or a person activates one with
`/skill`, and the summary `/skill usage` prints from those lines.

WHY A LEDGER AND NOT A COUNTER (SU1). A count answers "how often" and
nothing else. A line per use keeps WHEN and WHERE, which is what the two
questions this exists for need: is a skill used at all, and has a skill the
model wrote for itself gone quiet for a month. The second is how the skill
creator's output gets weeded (§155's reason) -- a
skill nobody loads costs a catalog line in every system prompt for nothing.

WHAT A LINE HOLDS, AND WHAT IT NEVER HOLDS (SU2). The skill's name, its
tier, who used it ("model" or "person"), the time and the thread. Never
the tool call's arguments, never the skill's body and never anything the
conversation said: the file sits beside `app.db` and `docs/PRIVACY.md`
lists it, but a file that only names skills is one a person can read
without wincing, and that is the bar it is held to.

BESIDE `app.db`, ROTATED AT 1 MiB (SU3). `config.yaml`'s `db_path` (or
`APP_DB_PATH`) already says where this install keeps its local state, so
the ledger follows it rather than adding a second location to configure.
One old file is kept (`skill_usage.jsonl.1`) and `/skill usage` reads
both, so a rotation never makes a skill look unused the moment after it.
At roughly 150 bytes a line that is several thousand uses per file.

A WRITE NEVER BREAKS A LOAD (SU4). The ledger is bookkeeping about the
work, not the work: a full disk or a read-only directory must not turn a
skill the model asked for into a failed tool call. A failure is logged at
INFO and the caller carries on.

0600 AT CREATION, the rule `logging_setup._OwnerOnlyRotatingFileHandler`
states for `logs/app.log`: the file is created owner-only through
`os.open`, never opened under the umask and chmodded after.

SUGGESTIONS ONLY (SU5). `summary()` flags a skill no line names and a
learned skill (project or user tier, under `learned/`) unused for 30 days. It
removes nothing and recommends nothing beyond saying so: whether a quiet
skill is dead or merely seasonal is the person's call.
"""

import json
import logging
import os
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Optional

logger = logging.getLogger(__name__)

FILE_NAME = "skill_usage.jsonl"
MAX_BYTES = 1024 * 1024
SOURCES = ("model", "person")
LEARNED_CATEGORY = "learned"
QUIET_DAYS = 30


def beside_database() -> str:
    """`skill_usage.jsonl` in the directory that holds `app.db`.

    Read from `config` at call time, not import time, so a test that
    re-imports `config` under a changed `APP_DB_PATH` moves the ledger
    with the database -- the same reason `config.py` gives for
    `force=True`.
    """
    import config
    directory = os.path.dirname(os.path.abspath(config.DB_PATH))
    return os.path.join(directory, FILE_NAME)


def ledger_path() -> str:
    """Where `record` and `read_all` go by default. A separate name from
    `beside_database` so the suite can redirect this one and still test
    that one."""
    return beside_database()


def _now() -> datetime:
    return datetime.now(UTC)


def _rotate_if_full(path: str) -> None:
    try:
        size = os.stat(path).st_size
    except FileNotFoundError:
        return
    if size >= MAX_BYTES:
        # `os.replace` overwrites the old `.1`, which is the "one old
        # file" SU3 keeps, and carries the 0600 mode with the rename.
        os.replace(path, path + ".1")


def _append(path: str, line: str) -> None:
    flags = os.O_WRONLY | os.O_CREAT | os.O_APPEND
    # A link at the ledger's path is refused rather than followed: this
    # file is written by the harness on the model's behalf, and following
    # a link planted there would append to whatever it points at.
    flags |= getattr(os, "O_NOFOLLOW", 0)
    fd = os.open(path, flags, 0o600)
    try:
        os.write(fd, line.encode("utf-8"))
    finally:
        os.close(fd)


def record(name: str, tier: str, source: str,
           thread_id: Optional[object] = None,
           *, path: Optional[str] = None,
           now: Optional[datetime] = None) -> bool:
    """Append one use. True if it was written, False if it was not.

    Never raises for an I/O failure (SU4). An unknown `source` is a bug in
    the caller, not a condition of the disk, so it does raise.
    """
    if source not in SOURCES:
        raise ValueError(f"source must be one of {SOURCES}, not {source!r}")
    entry = {
        "skill": name,
        "tier": tier,
        "source": source,
        "at": (now or _now()).isoformat(timespec="seconds"),
        "thread": str(thread_id) if thread_id is not None else None,
    }
    line = json.dumps(entry, ensure_ascii=False, sort_keys=True) + "\n"
    target = path or ledger_path()
    try:
        _rotate_if_full(target)
        _append(target, line)
    except OSError as error:
        logger.info("Skill usage not recorded for %r: %s", name, error)
        return False
    return True


def record_use(skill, source: str, thread_id: Optional[object] = None,
               **kwargs) -> bool:
    """`record` for a SkillDef. The tier is read leniently, so a skill
    object without one (a test's stand-in, a future loader shape) is
    recorded with an empty tier rather than breaking the use (SU4)."""
    return record(getattr(skill, "name", str(skill)),
                  getattr(skill, "tier", "") or "", source, thread_id,
                  **kwargs)


@dataclass
class Use:
    skill: str
    tier: str
    source: str
    at: datetime
    thread: Optional[str]


def _parse(line: str) -> Optional[Use]:
    try:
        data = json.loads(line)
        at = datetime.fromisoformat(data["at"])
        if at.tzinfo is None:
            at = at.replace(tzinfo=UTC)
        if data["source"] not in SOURCES:
            return None
        return Use(skill=str(data["skill"]), tier=str(data["tier"]),
                   source=data["source"], at=at, thread=data.get("thread"))
    except (ValueError, KeyError, TypeError):
        return None


def read_all(path: Optional[str] = None) -> list:
    """Every readable use, the rotated file's first, oldest first.

    A line that does not parse is skipped, not fatal: a crash halfway
    through an append leaves a torn last line, and one torn line must not
    hide every other use.
    """
    target = path or ledger_path()
    uses = []
    for candidate in (target + ".1", target):
        try:
            if os.path.islink(candidate):
                continue
            with open(candidate, encoding="utf-8", errors="replace") as f:
                for line in f:
                    use = _parse(line)
                    if use is not None:
                        uses.append(use)
        except FileNotFoundError:
            continue
        except OSError as error:
            logger.info("Skill usage not read from %s: %s", candidate, error)
    uses.sort(key=lambda use: use.at)
    return uses


@dataclass
class SkillUsage:
    name: str
    loads: int = 0
    activations: int = 0
    last_used: Optional[datetime] = None
    threads: set = field(default_factory=set)


def is_learned(skill) -> bool:
    """A skill the model wrote for itself: under `learned/` (the skill
    creator's folder) in the project or the user tier.

    The user tier counts too (ROADMAP_v4 §156, the owner's choice): a skill
    saved there reaches every project's catalog, so one that goes unused
    costs more than a project's. The harness tier never does, since the
    skill creator cannot write there."""
    category = getattr(skill, "category", "") or ""
    return (getattr(skill, "tier", "") in ("project", "user")
            and category.split("/")[0] == LEARNED_CATEGORY)


def summary(skills: Iterable, uses: Iterable,
            now: Optional[datetime] = None) -> dict:
    """{"rows": [...], "never_used": [...], "quiet_learned": [...]}.

    `skills` are the discovered SkillDefs; a use naming a skill that is no
    longer discovered still gets a row, so a removed skill's history does
    not vanish from the report.
    """
    now = now or _now()
    by_name = {}
    for use in uses:
        row = by_name.setdefault(use.skill, SkillUsage(use.skill))
        if use.source == "model":
            row.loads += 1
        else:
            row.activations += 1
        if row.last_used is None or use.at > row.last_used:
            row.last_used = use.at
        if use.thread:
            row.threads.add(use.thread)
    skills = list(skills)
    never_used = sorted(s.name for s in skills if s.name not in by_name)
    cutoff = now - timedelta(days=QUIET_DAYS)
    quiet_learned = sorted(
        s.name for s in skills
        if is_learned(s) and s.name in by_name
        and by_name[s.name].last_used < cutoff)
    rows = sorted(by_name.values(),
                  key=lambda r: (-(r.loads + r.activations), r.name))
    return {"rows": rows, "never_used": never_used,
            "quiet_learned": quiet_learned}


def report_lines(skills: Iterable, uses: Iterable,
                 now: Optional[datetime] = None) -> list:
    """What `/skill usage` prints, in both shells."""
    result = summary(skills, uses, now=now)
    if not result["rows"] and not result["never_used"]:
        return ["No skills discovered and no skill use recorded."]
    lines = []
    if result["rows"]:
        lines.append("Skill use (model loads / your activations, last used):")
        for row in result["rows"]:
            when = row.last_used.astimezone().strftime("%Y-%m-%d %H:%M")
            lines.append(f"  {row.name}: {row.loads} / {row.activations}, "
                         f"last {when}, {len(row.threads)} thread(s)")
    else:
        lines.append("No skill use recorded yet.")
    if result["never_used"]:
        lines.append("Never used (a suggestion, nothing is removed): "
                     + ", ".join(result["never_used"]) + ".")
    if result["quiet_learned"]:
        lines.append(f"Learned skills unused for {QUIET_DAYS} days (a "
                     "suggestion, nothing is removed): "
                     + ", ".join(result["quiet_learned"]) + ".")
    return lines
