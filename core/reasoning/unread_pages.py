"""
core/reasoning/unread_pages.py

ROADMAP_v3 §116 (QA6). The one ask that follows Pass 1's draft while
`read_whole_sources` is on: these are the documents you opened and did not
finish, so read what your answer relies on and write it again.

WHY AN ASK AND NOT MORE WORDS. The setting's prompt already says to read a
source to its end. In a live check the model opened eighteen long documents
under it and finished one, and no wording of five changed what it did next.
Naming the documents, and the pages left of each, did.

WHY AFTER THE DRAFT. The harness cannot know a pass is about to write until it
has written: a reply with no tool call is the draft. So the ask costs a second
draft, and it is made ONCE, by §95's rule: a model that answers it by reading
nothing is not talked round by a second, and every ask is billed.

THE THREAD IS THE RECORD, and everything here is read from its stored rows:
which pages the pass was given, whether it was asked, and which of its two
drafts stands. The run's corpus cannot say the first, because it holds the
whole text of a document a pass was given one page of (§106, SO1). And a
resume reads the draft back from the thread (resume.last_answer), so the rule
that chose it in the live run has to be one the thread can answer.
"""

from __future__ import annotations

import ast
from dataclasses import dataclass
from typing import Optional

from core.reasoning.source_corpus import normalize_url
from tools.builtin.fetch_url import MAX_CONTENT_CHARS

#: The harness record's kind on the ask's row. What makes a row the ask is
#: this and not its wording, so a thread asked in other words is still read.
KIND = "unread_pages"

#: The tools that hand a document over a page at a time, each with the field
#: that says how long the document is.
PAGED = {"fetch_url": "chars_available", "read_source": "total_chars"}

#: How many offsets of one document the ask names one by one.
OFFSETS_NAMED = 6

#: A second reply shorter than this share of the first draft is not the whole
#: draft again: "nothing needed to change" is one, and it must not become the
#: text every later pass checks.
WHOLE_DRAFT = 0.5


@dataclass(frozen=True)
class PartRead:
    """A document the pass was given some pages of and not all. `gaps` are
    the (start, end) stretches of characters no page covered."""

    tool: str
    url: str
    total: int
    gaps: tuple

    @property
    def unread(self) -> int:
        return sum(end - start for start, end in self.gaps)

    @property
    def offsets(self) -> list:
        """The offsets that read what is left, a page at a time."""
        return [at for start, end in self.gaps
                for at in range(start, end, MAX_CONTENT_CHARS)]


@dataclass(frozen=True)
class Standing:
    """The draft a pass's thread stands on, and how it came to. `asked` is
    whether the ask is in the thread, `pages` how many pages were read after
    it, and `why` what kept the first draft, "" when the second replaced it."""

    text: Optional[str]
    asked: bool = False
    pages: int = 0
    why: str = ""


def _pages(rows) -> list:
    """(tool, url, start, end, total) for every page the thread holds. A row
    is `str(result)` of the dict the tool returned (resume.rebuild_corpus);
    one that cannot be read back is a page nobody can say was read."""
    names, found = {}, []
    for row in rows:
        for call in (row.get("tool_calls") or ()) if row.get("role") == "assistant" else ():
            names[call.get("id")] = call.get("name")
        tool = names.get(row.get("tool_call_id")) if row.get("role") == "tool" else None
        if tool not in PAGED:
            continue
        try:
            result = ast.literal_eval(row.get("content") or "")
        except (ValueError, SyntaxError, TypeError, MemoryError, RecursionError):
            continue
        if not isinstance(result, dict):
            continue
        url, text = result.get("url"), result.get("content")
        start, total = result.get("offset"), result.get(PAGED[tool])
        if (isinstance(url, str) and isinstance(text, str) and text
                and type(start) is int and type(total) is int):
            found.append((tool, url, start, start + len(text), total))
    return found


def part_read(rows) -> list:
    """Every document the thread was given a page of and not all, in the
    order it was first opened. The length is part of which document it is:
    an arXiv abstract page and the paper's PDF share one key (normalize_url),
    and reading the one is not reading the other."""
    seen = {}
    for tool, url, start, end, total in _pages(rows):
        _url, spans = seen.setdefault((tool, normalize_url(url), total), (url, []))
        spans.append((start, end))
    found = []
    for (tool, _key, total), (url, spans) in seen.items():
        gaps, reached = [], 0
        for start, end in [*sorted(spans), (total, total)]:
            if start > reached:
                gaps.append((reached, start))
            reached = max(reached, end)
        if gaps:
            found.append(PartRead(tool, url, total, tuple(gaps)))
    return found


def _line(document: PartRead) -> str:
    offsets = document.offsets
    named = ", ".join(map(str, offsets[:OFFSETS_NAMED]))
    if len(offsets) > OFFSETS_NAMED:
        named += (f" and so on to {offsets[-1]}, every {MAX_CONTENT_CHARS}, "
                  f"{len(offsets)} pages in all")
    return (f"- {document.url} (`{document.tool}`): "
            f"{document.total - document.unread:,} of {document.total:,} "
            f"characters read. Unread from offset {named}.")


def ask_text(documents) -> str:
    """What the pass is sent. The words are a prompt file's, with the
    setting's other words (system_prompts.SETTING_ASKS)."""
    from prompts import system_prompts
    return system_prompts.SETTING_ASKS["read_whole_sources"].replace(
        "{documents}", "\n".join(map(_line, documents)))


def _is_ask(row) -> bool:
    record = row.get("harness") if row.get("role") == "user" else None
    return isinstance(record, dict) and record.get("kind") == KIND


def _last_text(rows) -> Optional[str]:
    return next((row.get("text") or "" for row in reversed(rows)
                 if row.get("role") == "assistant"), None)


def standing(rows) -> Standing:
    """Which of the thread's drafts the pass stands on.

    A thread that was never asked stands on its last reply, as every pass
    does. One that was asked stands on its second draft only when that draft
    came of reading something and is a whole one: the reply finished, and it
    is long enough to be the answer again and not a word about it. Otherwise
    the first draft stands, because it was complete before anything was
    asked."""
    from core.client import CONTENT_STOP, OUTPUT_CEILING

    at = next((i for i, row in enumerate(rows) if _is_ask(row)), None)
    if at is None:
        return Standing(_last_text(rows))
    first, after = _last_text(rows[:at]) or "", rows[at + 1:]
    pages = len(_pages(after))
    last = after[-1] if after else {}
    second = (last.get("text") or "") if last.get("role") == "assistant" else ""
    if not second.strip() or last.get("tool_calls"):
        why = "it did not write the answer again"
    elif last.get("finish_reason") == OUTPUT_CEILING:
        why = "the second draft was cut off at the output ceiling"
    elif last.get("finish_reason") == CONTENT_STOP:
        why = "the provider stopped the second draft for its content"
    elif not pages:
        why = "it read nothing more"
    elif len(second.strip()) < WHOLE_DRAFT * len(first.strip()):
        why = (f"its reply of {len(second.strip()):,} characters was not the "
               f"whole answer again, which was {len(first.strip()):,}")
    else:
        return Standing(second, True, pages)
    return Standing(first, True, pages, why)


def asked_line(pass_id: str, documents) -> str:
    unread = sum(document.unread for document in documents)
    pages = sum(len(document.offsets) for document in documents)
    many = len(documents) != 1
    return (f"{pass_id}: the draft is written, and {len(documents)} "
            f"document{'s' if many else ''} it opened "
            f"{'were' if many else 'was'} read only in part ({unread:,} "
            f"characters unread, {pages} page{'s' if pages != 1 else ''}). "
            f"Asking once for the pages the answer relies on.")


def settled_line(pass_id: str, stands: Standing) -> str:
    read = (f"it read {stands.pages} more "
            f"page{'s' if stands.pages != 1 else ''}")
    if not stands.why:
        return f"{pass_id}: {read} and wrote the draft again."
    if not stands.pages:
        return f"{pass_id}: {stands.why}, so the first draft stands."
    return f"{pass_id}: {read}, but {stands.why}, so the first draft stands."


__all__ = ["KIND", "PAGED", "PartRead", "Standing", "ask_text", "asked_line",
           "part_read", "settled_line", "standing"]
