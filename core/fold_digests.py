"""
core/fold_digests.py

ROADMAP_v4 §172 (FD1-FD6): a short digest per fold, and the means to read a
folded stretch back.

Without this, every fold ends in ONE running summary: chain folds the last
summary together with the new stretch, so each fold summarises a summary and
the oldest material is the most worn. With `compaction_fold_digests` on, a
fold summarises only the stretch it folds, into two to four sentences, and
keeps that digest beside the earlier ones under an id. The derived view lists
the digests, and `unfold` (tools/builtin/unfold.py) returns the stretch a
digest stands for from the archive, which §21 never edits. The report this
comes from (arXiv 2611.28244) found digests that can be unfolded kept far
more past work in fewer tokens than a rolling summary did.

WHAT A DIGEST HOLDS. Its label numbers (`first`, `last`), the archive range
it stands for (`after`, exclusive, and `through`, inclusive, both message ids
or None), and its text. A fold adds one with `first == last`; when the list
grows past MAX_DIGESTS the oldest two are merged into one that spans both,
so its label reads `F1-F2` (FD3). Labels are made here from those numbers
and never by the model, so two digests cannot share one, and a label the
model saw before a merge still finds the digest that now holds it.

WHERE IT IS STORED. On the checkpoint, beside the `summary_text` it renders
(storage.CompactionCheckpoint.digests), so the view and what `unfold` reads
are written in one row and cannot disagree.

WHAT IT DOES NOT DO. It does not touch a research pass: the pass's hard
backstop folds as before until a second slice (FD6). And it decides nothing
about WHEN to fold; the trigger stays §21's, as the report asked.
"""

import json
import logging
from typing import Optional
from uuid import UUID

import config
from storage import THREAD_KIND_RESEARCH_PASS

logger = logging.getLogger(__name__)

# FD3. How many digests the view lists before the oldest two are merged.
# A constant rather than a key: it bounds the view's size, and a key would
# be one more thing to study before anyone knows whether the feature helps.
MAX_DIGESTS = 12

# FD1. Two to four sentences, in characters. The compactor is asked for
# this and retried as a summary is when it runs over.
DIGEST_TARGET_CHARS = 600

LEGACY_NUMBER = 0


def enabled(memory) -> bool:
    """Whether a fold on this thread makes digests (FD5, FD6)."""
    if not config.COMPACTION_FOLD_DIGESTS:
        return False
    return getattr(memory, "kind", None) != THREAD_KIND_RESEARCH_PASS


def label(digest: dict) -> str:
    """`F3`, or `F1-F2` for a merged digest. Made from the numbers alone."""
    first, last = digest["first"], digest["last"]
    return f"F{first}" if first == last else f"F{first}-F{last}"


def _id(value) -> Optional[str]:
    return None if value is None else str(value)


def entry(first: int, last: int, after, through, text: str) -> dict:
    return {"first": first, "last": last, "after": _id(after),
            "through": _id(through), "text": text}


def _is_id(value) -> bool:
    """A message id as this module writes one. `through` is never None: a
    fold always ends at a watermark, and a None there would make `unfold`
    read to the end of the thread, past what the digest stands for."""
    if not isinstance(value, str):
        return False
    try:
        UUID(value)
    except ValueError:
        return False
    return True


def parsed(raw: Optional[str]) -> list:
    """The digests a checkpoint stored, or [] for none or for anything this
    module did not write. A malformed list is logged and read as empty: the
    fold that follows then starts the list again from the checkpoint's
    summary (see `starting_list`), which loses ids but never the archive."""
    if not raw:
        return []
    try:
        items = json.loads(raw)
    except ValueError:
        logger.warning("A checkpoint's fold digests are not JSON; ignoring "
                       "them.")
        return []
    good = []
    for item in items if isinstance(items, list) else ():
        if (isinstance(item, dict)
                and isinstance(item.get("first"), int)
                and isinstance(item.get("last"), int)
                and not isinstance(item.get("first"), bool)
                and not isinstance(item.get("last"), bool)
                and item["first"] <= item["last"]
                and isinstance(item.get("text"), str)
                and _is_id(item.get("through"))
                and (item.get("after") is None or _is_id(item.get("after")))):
            good.append(entry(item["first"], item["last"], item["after"],
                              item["through"], item["text"]))
        else:
            logger.warning("A checkpoint's fold digests hold an entry this "
                           "harness did not write; ignoring them all.")
            return []
    return good


def serialized(digests: list) -> str:
    return json.dumps(digests, ensure_ascii=False)


def starting_list(previous: Optional[dict]) -> list:
    """The digests a new fold adds to.

    A thread folded before the key was on carries one summary and no
    digests. That summary becomes digest number 0, covering the start of the
    thread through its watermark, so it can still be unfolded and is merged
    like any other once the list grows (FD2)."""
    if previous is None:
        return []
    digests = parsed(previous.get("digests"))
    if digests:
        return digests
    return [entry(LEGACY_NUMBER, LEGACY_NUMBER, None,
                  previous["covers_up_to_message_id"],
                  previous["summary_text"])]


def next_number(digests: list) -> int:
    return max((d["last"] for d in digests), default=LEGACY_NUMBER) + 1


def rendered(digests: list) -> str:
    """The derived view's text: the digests, oldest first, each under its
    label. Fixed wording around the compactor's text, which reaches the
    model as every summary has (§172's security note)."""
    lines = [
        "Earlier parts of this conversation were folded. Each digest below "
        "stands for one folded stretch; the unfold tool, with the digest's "
        "id, returns that stretch as it was written.",
    ]
    for digest in digests:
        lines.append(f"[{label(digest)}] {digest['text']}")
    return "\n\n".join(lines)


def instruction(segment_text: str, target: int) -> str:
    """What the compactor is asked for one fold (FD1)."""
    return (
        "Write a digest of the conversation excerpt below in two to four "
        "sentences: what was asked, what was done or found, and anything "
        "decided that later work depends on. Keep exact names, numbers and "
        f"identifiers. At most {target} characters.\n\n"
        f"--- BEGIN EXCERPT ---\n{segment_text}\n--- END EXCERPT ---"
    )


def merge_instruction(older: dict, newer: dict, target: int) -> str:
    """What the compactor is asked when the two oldest digests merge (FD3)."""
    return (
        "Combine the two digests below, which describe consecutive parts of "
        "one conversation, into one digest of two to four sentences. Keep "
        "exact names, numbers, identifiers and decisions. At most "
        f"{target} characters.\n\n"
        f"--- FIRST ---\n{older['text']}\n--- SECOND ---\n{newer['text']}\n"
        "--- END ---"
    )


def merged(older: dict, newer: dict, text: Optional[str]) -> dict:
    """One digest spanning both. With no text from the compactor the two
    are joined as they were: longer, but nothing is lost from the view."""
    if not text:
        text = f"{older['text']} {newer['text']}"
    return entry(older["first"], newer["last"], older["after"],
                 newer["through"], text)


def find(digests: list, wanted) -> Optional[dict]:
    """The digest a label names, or the one that now holds it.

    A label finds its own digest, and after a merge the merged one, so a
    label the model read before a merge still works. Case and spaces are
    forgiven; anything else that is not a label finds nothing."""
    if not isinstance(wanted, str):
        return None
    text = wanted.strip().upper().strip("[]")
    for digest in digests:
        if label(digest) == text:
            return digest
    if not text.startswith("F"):
        return None
    head = text[1:].split("-F", 1)[0]
    if not head.isdigit():
        return None
    number = int(head)
    for digest in digests:
        if digest["first"] <= number <= digest["last"]:
            return digest
    return None


def as_uuid(value: Optional[str]) -> Optional[UUID]:
    return None if value is None else UUID(value)
