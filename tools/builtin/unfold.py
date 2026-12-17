"""
tools/builtin/unfold.py

ROADMAP_v4 §172 (FD4). Read a folded stretch of THIS conversation back, as
it was written, by the id of the digest that stands for it.

READ-ONLY AND UNASKED. It writes nothing but its own record (below), and it
returns only rows of the thread it runs in, which are rows the model was
shown before they were folded. That is why it needs no approval, as `read`
of the model's own history would not.

THE THREAD IS THE RUN'S OWN, NEVER A PARAMETER. The digest is looked up on
`memory.thread_id`'s latest checkpoint and the rows are read for that same
thread, so no id the model sends can reach another conversation or another
project (the report's security note). A digest id is only a label the
harness made (core/fold_digests.py); it holds no message id.

SAME FRAMING AS ANY TOOL RESULT. What comes back is old conversation,
including old tool output, so it is untrusted content exactly as it was the
first time: dispatch runs it through check_output_policy like every result,
and the system prompt's untrusted-content paragraph covers it as it covers
every tool. Nothing here adds instructions around it.

RECORDED. Each call adds an entry to the thread's `unfolds` record, so how
often a digest is reopened can be measured (the report: reopen rate is the
signal of a bad digest). The record is a thread extra rather than a table
for the reason goal mode's is: it belongs to one thread and is read with it.

PAGED like `read_source`, at the same page size.
"""

from datetime import UTC, datetime

from pydantic import BaseModel, Field

import config
from core import fold_digests

PAGE_CHARS = 5000

# How many unfolds the record keeps. Enough to measure a long thread's
# reopen rate; bounded so the record cannot grow without end.
RECORD_LIMIT = 200
RECORD_KEY = "unfolds"


class UnfoldParams(BaseModel):
    id: str = Field(..., min_length=1, max_length=40, description=(
        "The digest's id, as shown in brackets before it, such as F3 or "
        "F1-F2."))
    offset: int = Field(0, ge=0, description=(
        "Characters to skip before reading (0-based). Use the next_offset a "
        "result names to read the page after it."))


TOOL_SCHEMA = {
    "name": "unfold",
    "description": (
        "Read back a folded stretch of this conversation as it was written. "
        "When a long conversation is folded, older stretches are replaced by "
        "short digests, each under an id such as F3; give that id to get the "
        f"original messages, a page of up to {PAGE_CHARS} characters at a "
        "time. Use it when a digest leaves out a detail you need. It reads "
        "only this conversation's own history and changes nothing."),
    "input_schema": UnfoldParams.model_json_schema(),
}


def available() -> bool:
    """ToolSpec.available_check: offered only while
    `compaction_fold_digests` is on (FD5)."""
    return bool(config.COMPACTION_FOLD_DIGESTS)


def _record(memory, digest: dict, offset: int) -> None:
    trail = list(memory.extra.get(RECORD_KEY) or [])
    trail.append({"id": fold_digests.label(digest),
                  "first": digest["first"], "last": digest["last"],
                  "offset": offset,
                  "at": datetime.now(UTC).isoformat(timespec="seconds")})
    memory.set_extra(RECORD_KEY, trail[-RECORD_LIMIT:])


def run(params: dict, memory=None) -> dict:
    from core.compaction import _as_text
    from storage import history_through, latest_checkpoint

    if not config.COMPACTION_FOLD_DIGESTS:
        return {"error": "unfold is off: `compaction_fold_digests` is not "
                         "set in config.yaml."}
    if memory is None:
        return {"error": "unfold is only available inside a conversation."}
    parsed = UnfoldParams(**params)

    checkpoint = latest_checkpoint(memory.thread_id)
    digests = fold_digests.parsed(checkpoint.get("digests")
                                  if checkpoint else None)
    if not digests:
        return {"error": "Nothing in this conversation has been folded into "
                         "digests, so there is nothing to unfold."}
    digest = fold_digests.find(digests, parsed.id)
    if digest is None:
        have = ", ".join(fold_digests.label(d) for d in digests)
        return {"error": f"No digest has the id {parsed.id!r}. This "
                         f"conversation's digests: {have}."}

    rows = history_through(memory.thread_id,
                           fold_digests.as_uuid(digest["through"]),
                           after_message_id=fold_digests.as_uuid(
                               digest["after"]))
    text = _as_text(rows)
    start = parsed.offset
    if start and start >= len(text):
        return {"error": f"Offset {start:,} is past the end of "
                         f"{fold_digests.label(digest)}, which is "
                         f"{len(text):,} characters."}
    page = text[start:start + PAGE_CHARS]
    end = start + len(page)
    _record(memory, digest, start)
    result = {
        "id": fold_digests.label(digest),
        "offset": start,
        "content": page,
        "total_chars": len(text),
        "truncated": end < len(text),
    }
    if end < len(text):
        result["next_offset"] = end
    if fold_digests.label(digest) != parsed.id.strip().upper().strip("[]"):
        result["note"] = (f"{parsed.id} was merged with its neighbour; this "
                          f"is all of {fold_digests.label(digest)}.")
    if not rows:
        result["note"] = ("Every message in this stretch is pinned, so it is "
                          "already in the conversation as written.")
    return result
