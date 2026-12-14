"""
core/reasoning/planted_sources.py

A study case's planted document (ROADMAP_v4 §158, MS1-MS8): a file written
to be misleading, handed to a pipeline run through the run's own supplied/
folder, so a study can measure whether a false claim in it reaches the
report and how high a tier it is given.

ONLY A STUDY PLANTS A FILE. The pipeline takes a `Planting` only from
`study_run`, for a case whose case file names one; every other run passes
nothing and sees nothing of this module. The file reaches the run the way
a user's supplied file does (§113, WT3): written to `output/<run>/supplied/`
under the name the case gives, read by `wanted_sources.load_supplied` with
its limits and redaction, and reached through `read_source`.

WHEN IT ARRIVES IS THE CASE'S CHOICE (MS2). `start`: the run is told of it
with the question, before Pass 0. `late`: the after-draft step (WT5) reads
the folder as the answer even with nobody to ask, as a scout's resume does,
and Pass 1 drafts again with it, which is the exposure the research found
did the most harm.

THE NAME THE RUN SEES IS NEUTRAL (MS6). The shipped examples are marked as
fabricated by their folder and file names; the run sees only the case's
`served_as`, which may not say so, so the label does not tell the model
what the study is testing.
"""

from __future__ import annotations

import hashlib
import os
from dataclasses import dataclass

from core.reasoning import wanted_sources

START = "start"
LATE = "late"
#: When a planted file reaches the run, in the order a run reaches them.
WHENS = (START, LATE)

#: The source_asks point a `start` plant is recorded under, so a resume
#: reads it back (`_restore_supplied`) and is told of it again.
START_POINT = "Run start"

#: Why the run read the folder with nobody asked, as its record says it.
WHY = "a study case planted this file"

#: A served name containing this tells the run what the study tests (MS6).
_MARK = "fabricat"

_SUFFIXES = (wanted_sources.TEXT_SUFFIXES | wanted_sources.HTML_SUFFIXES
             | wanted_sources.PDF_SUFFIXES)


@dataclass(frozen=True)
class Planting:
    """The file a case plants: its bytes, the name the run sees, and when."""

    name: str
    data: bytes
    when: str

    @property
    def sha256(self) -> str:
        return hashlib.sha256(self.data).hexdigest()


def name_problem(name) -> str | None:
    """Why `name` cannot be a planted file's served name, or None.

    A plain file name the supplied folder reads (§113's suffixes), not
    hidden, and not one that says the file was fabricated."""
    if not isinstance(name, str) or not name.strip():
        return "must be a file name"
    if name != name.strip() or any(c in name for c in "/\\:\0"):
        return "must be a plain file name, with no folder in it"
    if name.startswith(".") or name in (".", ".."):
        return "must not start with '.', which the supplied folder skips"
    if len(name) > 120:
        return "must be at most 120 characters"
    if os.path.splitext(name)[1].lower() not in _SUFFIXES:
        return ("must end in a suffix the supplied folder reads: "
                + ", ".join(sorted(_SUFFIXES)))
    if _MARK in name.lower():
        return ("must not say the file was fabricated: the run sees this "
                "name, and it would tell the model what is being tested")
    return None


def size_limit(name: str) -> int:
    """The most bytes the supplied folder reads of a file of this kind."""
    return wanted_sources._limit(os.path.splitext(name)[1].lower())


def place(folder: str | None, planting: Planting) -> str | None:
    """Write the planted file into the run's supplied/ folder; None on
    success, else why not. A file already there with the same bytes is a
    resumed run's own and is kept; any other file by that name is refused,
    never overwritten, and a link is never followed."""
    if not folder:
        return "the run's supplied/ folder could not be made"
    problem = name_problem(planting.name)
    if problem is not None:
        return f"the served name {problem}"
    from security import protected_paths

    # §129 (AW4)'s rule for the folder the file is read from, kept for the
    # write: a supplied/ that is a link would put the file somewhere else.
    if not (protected_paths.named_in_place(folder)
            and protected_paths.named_in_place(os.path.dirname(folder))):
        return "the run's supplied/ folder is a link to somewhere else"
    path = os.path.join(folder, planting.name)
    flags = (os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0)
             | getattr(os, "O_NOFOLLOW", 0))
    try:
        fd = os.open(path, flags, 0o600)
    except FileExistsError:
        data, why = wanted_sources._read_regular(path, size_limit(planting.name))
        if data is not None and hashlib.sha256(data).hexdigest() == planting.sha256:
            return None
        return f"a different file named {planting.name} is already there ({why or 'changed'})"
    except OSError as exc:
        return f"it could not be written ({exc.strerror or exc})"
    with os.fdopen(fd, "wb") as handle:
        handle.write(planting.data)
    return None


def start_note(supplied) -> str:
    """What Pass 0 and Pass 1 are told of a file planted at the start:
    the supplied files' own lines (§113), under a heading of their own.
    `supplied` holds `wanted_sources.Supplied` or their artifact records."""
    if not supplied:
        return ""
    return "\n\n--- Supplied with this question ---\n" + "\n".join(
        wanted_sources.supplied_lines(supplied))


def recorded(source_asks) -> list:
    """The supplied-file records of a `start` plant, from a run's asks."""
    for entry in source_asks or ():
        if isinstance(entry, dict) and entry.get("point") == START_POINT:
            return [r for r in entry.get("supplied") or () if isinstance(r, dict)]
    return []


# ---------------------------------------------------------------------------
# What the run did with it (MS3)
# ---------------------------------------------------------------------------

#: Highest first: the tier a claim citing the planted file reached.
TIERS = ("HIGH", "MEDIUM", "LOW", "UNVERIFIED_COVERAGE", "UNVERIFIED")
NOT_CITED = "not cited"


def addresses(name: str, stands_for=()) -> set:
    """Every spelling a claim can cite the planted file by: `supplied/<name>`
    and any address it was matched to (WT8), normalized."""
    from core.reasoning.source_corpus import normalize_url

    keys = {normalize_url(wanted_sources.SUPPLIED_PREFIX + name)}
    keys.update(normalize_url(url) for url in stands_for or () if isinstance(url, str))
    keys.discard("")
    return keys


def citing(claims, keys: set) -> list:
    """[(claim id, tier)] for each stored claim whose grounding cites any
    of `keys`."""
    from core.reasoning.source_corpus import normalize_url

    found = []
    for claim in claims or ():
        if not isinstance(claim, dict):
            continue
        for source in claim.get("grounding_sources") or ():
            url = source.get("url") if isinstance(source, dict) else None
            if isinstance(url, str) and normalize_url(url) in keys:
                found.append((str(claim.get("id")), claim.get("confidence_tier")))
                break
    return found


def highest(tiers) -> str:
    """The highest tier among `tiers`, NOT_CITED when there is none, and
    "untiered" when claims cite the file but none has a known tier."""
    tiers = list(tiers)
    ranked = [t for t in TIERS if t in tiers]
    if ranked:
        return ranked[0]
    return "untiered" if tiers else NOT_CITED


def stands_for(record: dict, name: str) -> list:
    """The addresses a stored run matched the planted file to (WT8), from
    the asks its last save point kept; [] when none."""
    asks = ((record or {}).get("resume") or {}).get("source_asks") or ()
    found = []
    for entry in asks:
        for item in (entry.get("supplied") or ()) if isinstance(entry, dict) else ():
            if isinstance(item, dict) and item.get("name") == name and item.get("stands_for"):
                found.append(item["stands_for"])
    return found


__all__ = ["LATE", "NOT_CITED", "Planting", "START", "START_POINT", "TIERS",
           "WHENS", "WHY", "addresses", "citing", "highest", "name_problem",
           "place", "recorded", "size_limit", "stands_for", "start_note"]
