"""
tools/url_supply.py

ROADMAP_v3 §148 (UP1-UP6). Whether a URL the model asks to fetch already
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

Stdlib only apart from one call-time import, so `tools/registry.py` can
import it without a cycle.
"""

from collections.abc import Iterable, Iterator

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


def composed(url, messages: Iterable[dict]) -> bool:
    """Whether *url* is an address the model composed (UP1): it names one,
    and no supplied text in *messages* holds it."""
    wanted = needle(url)
    if not wanted:
        return False
    return not any(wanted in text for text in supplied_texts(messages))
