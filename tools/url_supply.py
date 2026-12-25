"""
tools/url_supply.py

ROADMAP_v3 §148 (UP1-UP7). Whether a URL the model asks to fetch already
appeared in the conversation, or was composed.

`fetch_url` runs unasked, and it is the default install's one way out: a
fetched page or a search result can tell the model to put what the
conversation holds -- a project note it read, a pasted draft -- into the
query string of an address it then fetches. The owner's rule: a URL that
appeared, exactly, in what the person wrote, a search or arXiv result, a
fetched page or a file they supplied runs as before, and one the model
composed is asked about, or refused where nobody can answer.

What counts as supplied is read off the thread's own messages at the moment
of the call, so it covers every turn, a resumed thread and a fold alike, and
it needs no ledger that could drift from them:

  * a user message the person wrote -- not a harness message, and not the
    summary a fold put in front of the thread, both of which a model wrote;
  * the result of a tool in SUPPLYING_TOOLS. Not any other tool's: a shell
    command, a todo list or a subagent's answer echo text the model chose,
    so an address it wrote there would count as supplied.

The assistant's own text and its earlier calls are never read.

A URL is matched as its text, with no scheme, fragment or trailing slash
(none of which carries anything to the site that the rest of it does not),
inside one supplied text. Nothing is normalised beyond that: a spelling the
model changed is asked about, which costs a question and never a leak.

One thing about the scheme does count (UP7): an address given only with
https and asked for with http is asked about, because the request and the
page would travel unencrypted. The other way round, and an address given
with no scheme at all, runs as before.

Stdlib only apart from one call-time import, so `tools/registry.py` can
import it without a cycle.
"""

from collections.abc import Iterable, Iterator
from typing import NamedTuple, Optional

#: The tools whose results bring addresses in from outside the model: the
#: two searches, a fetched page with its numbered links, the files the
#: person supplied for a research run, and the works OpenAlex lists as a
#: paper's references or citers (ROADMAP_v3 §112, LG1), each with its link.
SUPPLYING_TOOLS = frozenset({"web_search", "arxiv_search", "fetch_url",
                             "read_source", "citations"})

#: What the approval prompt says above a composed URL (UP3).
NOTICE = ("This address did not appear in your messages, a search result, a "
          "fetched page or a file you supplied: the model composed it. A "
          "composed address can carry text from this conversation to the "
          "site it names.")

#: What a run with nobody to ask tells the model (UP4).
HINT = ("This address did not appear in the question, a search result or a "
        "fetched page, so it was composed, and a composed address needs a "
        "person's approval. Fetch an address exactly as a result or a page "
        "gave it.")


#: The same two sentences for an address given only with https (UP7).
HTTP_NOTICE = ("This address was given with https, and the model asks for it "
               "with http. Without https the address and the page travel "
               "unencrypted.")
HTTP_HINT = ("This address was given with https, and fetching it with http "
             "needs a person's approval. Fetch it with https, exactly as a "
             "result or a page gave it.")


class Question(NamedTuple):
    """Why an address is asked about: what a person reads above it, and
    what the model is told where nobody can answer."""
    notice: str
    hint: str


COMPOSED = Question(NOTICE, HINT)
UNENCRYPTED = Question(HTTP_NOTICE, HTTP_HINT)

#: What ends an address when reading back from its middle: a space, a quote,
#: a bracket or a comma.
_ENDS = frozenset(" \t\r\n\f\v\"'`<>()[]{},|")
#: How far back that reading goes: the longest address fetch_url accepts.
_LOOK_BACK = 400


def needle(url) -> str:
    """The part of *url* that must appear in a supplied text, or "" when
    there is nothing to look for."""
    if not isinstance(url, str):
        return ""
    text = url.strip().split("#", 1)[0]
    lowered = text.lower()
    for scheme in ("https://", "http://"):
        if lowered.startswith(scheme):
            text = text[len(scheme):]
            break
    return text.rstrip("/")


def supplied_texts(messages: Iterable[dict]) -> Iterator[str]:
    """Each text in *messages* that came from outside the model (UP2)."""
    from core.memory import SUMMARY_PREFIX

    messages = list(messages)
    names = {}
    for message in messages:
        if message.get("role") == "assistant":
            for call in message.get("tool_calls") or ():
                if isinstance(call, dict):
                    names[call.get("id")] = call.get("name")
    for message in messages:
        content = message.get("content")
        if not isinstance(content, str):
            continue
        role = message.get("role")
        if role == "user":
            if message.get("harness") or content.startswith(SUMMARY_PREFIX):
                continue
            yield content
        elif role == "tool" and names.get(
                message.get("tool_call_id")) in SUPPLYING_TOOLS:
            yield content


def _given_with_https(text: str, at: int) -> bool:
    """Whether the address that position *at* of *text* is part of was
    written there with https. False for one written with no scheme."""
    before = text[max(0, at - _LOOK_BACK):at]
    for index in range(len(before) - 1, -1, -1):
        if before[index] in _ENDS:
            return False
        if before.startswith("://", index):
            return before[:index].lower().endswith("https")
    return False


def question(url, messages: Iterable[dict]) -> Optional[Question]:
    """Why *url* must be asked about, or None when it may run unasked.

    `COMPOSED` when no supplied text in *messages* holds it (UP1), and
    `UNENCRYPTED` when it asks for http and every place that holds it gave
    it with https (UP7)."""
    wanted = needle(url)
    if not wanted:
        return None
    plain = url.strip().lower().startswith("http://")
    why = COMPOSED
    for text in supplied_texts(messages):
        at = text.find(wanted)
        while at >= 0:
            if not (plain and _given_with_https(text, at)):
                return None
            why = UNENCRYPTED
            at = text.find(wanted, at + 1)
    return why
