"""
test_source_read_once.py

ROADMAP_v3 §106, batch 324: a source is read once per run, and checked
against all of itself. The owner's answers:

  * SO1 -- a research run's corpus takes the WHOLE text fetch_url fetched
    (up to its HELD_CHARS), at the fetch, whether or not the model pages
    through it.
  * SO3 -- inside a research run, fetch_url serves a page the run already
    holds from the run's copy, offset 0 included, says nothing was sent and
    how old the copy is; `fresh: true` fetches live, says whether the page
    changed, and a changed page is kept BESIDE the earlier version.
  * quote_verified -- False only when the run holds the whole source; a
    quote not found in a snippet, an abstract or a partly held document is
    None.
  * SO2 -- similarity windows are chosen from the whole held text by a
    lexical prefilter against the claim, 24 kept.

Measured before any of it (batch 324): an 80,000-character paper read page
by page to its end was held to 20,000 characters, so genuine quotes at
characters 40,000 and 70,000 read `false`; the 24 windows ended near
character 8,900; and pages read out of order (0, 40,000, 5,000) lost the
third page outright.
"""

import threading
from datetime import UTC, datetime, timedelta

import pytest

from core.approval import RunAuthorization
from core.loop import RunAgentLoop, _authorization_kwargs, run_to_completion
from core.reasoning import source_corpus, source_scoring
from core.reasoning import wanted_sources as ws
from core.reasoning.base import Claim, PipelineRun
from core.reasoning.source_corpus import (
    GAP,
    MAX_DOCUMENT_CHARS,
    MAX_VERSIONS,
    SourceCorpus,
)
from core.reasoning.source_scoring import (
    MAX_WINDOWS,
    _verify_quote,
    choose_windows,
    chunk_text,
    source_passages,
)
from tests.conftest import FakeMemory, make_model_response, make_stream_sequence
from tools.builtin import fetch_url
from tools.context import RunInfo
from tools.registry import registry

URL = "https://example.com/paper"
FINAL = "https://example.com/paper-final"
PAGE = fetch_url.MAX_CONTENT_CHARS

# Every position distinct, so a test cannot pass on the wrong slice.
DOCUMENT = "".join(f"#{i:07d} " for i in range(10_000))[:80_000]


@pytest.fixture(autouse=True)
def _resolver(monkeypatch):
    """The real URL policy, with a deterministic resolver -- the copy is
    served only after it, so it has to be the real one."""
    import safety.policy_enforcement as policy
    monkeypatch.setattr(policy, "BLOCKED_DOMAINS", {"blocked.example"})
    monkeypatch.setattr(
        policy.socket, "getaddrinfo",
        lambda host, port, *a, **kw: [(None, None, None, "",
                                       ("93.184.216.34", 0))])
    # The fake transport serves plain text, which fetch_url reads to 64 KB;
    # the documents here stand for papers, which it reads far further.
    monkeypatch.setattr(fetch_url, "MAX_CONTENT_BYTES", 1_000_000)


def _run(corpus):
    return RunInfo(model="m", provider_name="p", corpus=corpus)


def _quote(at, n=120, text=DOCUMENT):
    return text[at:at + n]


def _page(offset, n=5000, text=DOCUMENT, **extra):
    page = {"url": URL, "content": text[offset:offset + n], "offset": offset,
            "chars_available": len(text),
            "truncated": offset + n < len(text)}
    page.update(extra)
    return page


# ===========================================================================
# ---- SO1: the corpus holds the whole fetch --------------------------------
# ===========================================================================

class TestTheCorpusHoldsTheWholeFetch:

    def test_a_fetch_in_a_research_run_holds_all_of_its_text(self, http):
        http.respond(text=DOCUMENT, url=URL)
        corpus = SourceCorpus()

        result = fetch_url.run({"url": URL}, parent_run=_run(corpus))

        assert result["content"] == DOCUMENT[:PAGE]
        document = corpus.get(URL)
        assert document.text == DOCUMENT
        assert document.complete is True
        assert document.whole() is True

    def test_a_quote_from_a_page_the_model_never_read_is_verified(self, http):
        """The measured defect, from the other side: the model read page 1
        and quoted character 70,000 -- from the paper, which the run did
        fetch. Before batch 324 that read `false`."""
        http.respond(text=DOCUMENT, url=URL)
        corpus = SourceCorpus()
        fetch_url.run({"url": URL}, parent_run=_run(corpus))

        assert _verify_quote(_quote(70_000), URL, corpus) is True
        assert _verify_quote(_quote(40_000), URL, corpus) is True

    def test_a_quote_the_fetched_page_does_not_contain_is_still_false(
            self, http):
        """The signal this exists for survives: the run holds all of the
        page, and the quote is not in it."""
        http.respond(text=DOCUMENT, url=URL)
        corpus = SourceCorpus()
        fetch_url.run({"url": URL}, parent_run=_run(corpus))

        assert _verify_quote("a sentence this paper never wrote", URL,
                             corpus) is False

    def test_a_version_holds_what_one_fetch_holds(self):
        assert MAX_DOCUMENT_CHARS == fetch_url.HELD_CHARS

    def test_a_document_longer_than_one_window_is_not_called_whole(
            self, http):
        """250,000 characters: the first 200,000 are held, and a quote from
        past them is None -- nothing was held to check it against -- not
        the fabrication signal."""
        body = ("word " * 50_000)[:250_000]
        tail = "a sentence that sits only at the very end of the document"
        body = body[:240_000] + tail + body[240_000 + len(tail):]
        http.respond(text=body, url=URL)
        corpus = SourceCorpus()
        fetch_url.run({"url": URL}, parent_run=_run(corpus))

        document = corpus.get(URL)
        assert len(document.text) == MAX_DOCUMENT_CHARS
        assert document.total == 250_000
        assert document.whole() is False
        assert _verify_quote(tail, URL, corpus) is None

    def test_a_body_the_byte_bound_cut_is_not_whole(self):
        corpus = SourceCorpus()
        corpus.hold(URL, DOCUMENT, total=len(DOCUMENT), more=True)

        assert corpus.get(URL).whole() is False
        assert _verify_quote("not in it", URL, corpus) is None

    def test_hold_says_what_the_fetch_was_to_the_run(self):
        corpus = SourceCorpus()
        assert corpus.hold(URL, DOCUMENT, total=len(DOCUMENT),
                           digest="d1") == "first"
        assert corpus.hold(URL, DOCUMENT, total=len(DOCUMENT),
                           digest="d1") == "same"
        assert corpus.hold(URL, DOCUMENT[::-1], total=len(DOCUMENT),
                           digest="d2") == "changed"
        assert corpus.hold(URL, "", total=0) == ""

    def test_the_same_text_under_another_digest_is_another_version(self):
        """A digest is of the WHOLE document, so two windows that agree
        where they overlap can still be two versions: the page changed
        somewhere neither holds."""
        corpus = SourceCorpus()
        corpus.hold(URL, DOCUMENT[:20_000], total=90_000, digest="d1")

        assert corpus.hold(URL, DOCUMENT[:20_000], total=90_000,
                           digest="d2") == "changed"
        assert len(corpus.get(URL).versions) == 2

    def test_a_longer_abstract_is_not_replaced_by_a_shorter_fetch(self):
        """Longest wins between tools, as before §106: a 40-character page
        (a script shell) does not displace the abstract the run read."""
        corpus = SourceCorpus()
        corpus.add("arxiv_search", {"results": [
            {"arxiv_id": "2005.14165", "title": "A paper",
             "summary": "An abstract of some length. " * 10}]})
        arxiv = "https://arxiv.org/abs/2005.14165"

        assert corpus.hold(arxiv, "Please enable JavaScript to continue.",
                           total=37) == ""
        assert corpus.get(arxiv).tool == "arxiv_search"

    def test_a_redirected_fetch_is_found_by_the_spelling_asked_for(self):
        corpus = SourceCorpus()
        corpus.hold(FINAL, DOCUMENT, total=len(DOCUMENT), requested=URL)

        assert corpus.copy_at(URL, 0).text == DOCUMENT
        assert corpus.get(URL) is None, (
            "the alias is for serving the page again, not for scoring a "
            "citation of the spelling asked for")

    def test_pages_read_out_of_order_are_each_held_where_they_sit(self):
        """The defect batch 324 measured: page 1, then 40,000, then page 2.
        Page 2 was dropped and 40,000 spliced on after page 1."""
        corpus = SourceCorpus()
        assert corpus.add("fetch_url", _page(0)) == 1
        assert corpus.add("fetch_url", _page(40_000)) == 1
        assert corpus.add("fetch_url", _page(5000)) == 1

        document = corpus.get(URL)
        assert document.text == DOCUMENT[:10_000] + GAP + DOCUMENT[40_000:45_000]
        assert _verify_quote(_quote(6000), URL, corpus) is True
        assert document.next_offset == 45_000

    def test_a_gap_is_marked_not_spliced(self):
        """A window or a quote across the join must not read 5,000 and
        40,000 as adjacent text."""
        corpus = SourceCorpus()
        corpus.add("fetch_url", _page(0))
        corpus.add("fetch_url", _page(40_000))

        joined = DOCUMENT[4940:5000] + DOCUMENT[40_000:40_060]
        assert _verify_quote(joined, URL, corpus) is None
        assert GAP in corpus.get(URL).text

    def test_the_corpus_bound_stops_text_and_says_the_run_lost_some(
            self, monkeypatch):
        monkeypatch.setattr(source_corpus, "MAX_CORPUS_CHARS", 8000)
        corpus = SourceCorpus()
        corpus.hold(URL, DOCUMENT[:10_000], total=10_000)

        document = corpus.get(URL)
        assert len(document.text) == 8000
        assert document.lost is True
        assert document.whole() is False

    def test_a_later_part_the_bound_cut_is_lost_too(self, monkeypatch):
        """A page that adds to a held document past the corpus bound: the
        run read more of it than it holds."""
        monkeypatch.setattr(source_corpus, "MAX_CORPUS_CHARS", 12_000)
        corpus = SourceCorpus()
        corpus.add("fetch_url", _page(0))
        assert corpus.get(URL).lost is False

        corpus.add("fetch_url", _page(5000, n=10_000))

        assert len(corpus.get(URL).text) == 12_000
        assert corpus.get(URL).lost is True

    def test_the_corpus_bound_counts_every_document(self, monkeypatch):
        monkeypatch.setattr(source_corpus, "MAX_CORPUS_CHARS", 12_000)
        corpus = SourceCorpus()
        corpus.hold(URL, DOCUMENT[:10_000], total=10_000)
        corpus.hold(FINAL, DOCUMENT[:10_000], total=10_000)

        assert len(corpus.get(FINAL).text) == 2000

    def test_a_fourth_version_drops_the_second_and_keeps_the_first(self):
        corpus = SourceCorpus()
        texts = [f"version {n} " * 50 for n in range(MAX_VERSIONS + 1)]
        for n, text in enumerate(texts):
            corpus.hold(URL, text, total=len(text), digest=f"d{n}")

        document = corpus.get(URL)
        assert document.texts() == [texts[0]] + texts[2:]
        assert document.lost is True
        assert document.whole() is False

    def test_a_page_of_an_earlier_version_goes_back_to_that_version(self):
        """One pass fetched the page again and found it changed; another,
        still on the first version, returns a page of it. That page is the
        first version's, not a third."""
        corpus = SourceCorpus()
        first = DOCUMENT[:20_000]
        second = DOCUMENT[20_000:40_000]
        corpus.hold(URL, first, total=len(first), digest="d1")
        corpus.hold(URL, second, total=len(second), digest="d2")

        corpus.add("fetch_url", _page(5000, text=first))

        assert len(corpus.get(URL).versions) == 2
        assert corpus.get(URL).text == second

    def test_holds_from_many_threads_are_all_kept(self):
        corpus = SourceCorpus()
        urls = [f"https://example.com/{n}" for n in range(40)]

        def hold(url):
            corpus.hold(url, DOCUMENT[:20_000], total=20_000)

        threads = [threading.Thread(target=hold, args=(u,)) for u in urls]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()

        assert len(corpus) == 40
        assert all(corpus.get(u).text == DOCUMENT[:20_000] for u in urls)

    def test_a_snippet_is_replaced_by_the_fetch_of_its_page(self):
        corpus = SourceCorpus()
        corpus.add("web_search", {"results": [
            {"url": URL, "title": "t", "snippet": "s" * 300}]})
        corpus.hold(URL, DOCUMENT, total=len(DOCUMENT))

        assert corpus.get(URL).tool == "fetch_url"
        assert corpus.get(URL).text == DOCUMENT


# ===========================================================================
# ---- SO3: the run's copy, and `fresh` --------------------------------------
# ===========================================================================

class TestTheRunsCopy:

    def test_a_second_fetch_in_the_run_sends_nothing(self, http):
        http.respond(text=DOCUMENT, url=URL)
        corpus = SourceCorpus()
        first = fetch_url.run({"url": URL}, parent_run=_run(corpus))

        again = fetch_url.run({"url": URL}, parent_run=_run(corpus))

        assert len(http.requests) == 1
        assert again["content"] == first["content"]
        assert again["from_run_copy"] is True
        assert "nothing was sent" in again["message"]
        assert "fresh: true" in again["message"]
        assert f"Use offset={PAGE}" in again["message"], (
            "the copy is paged exactly as a fetched page is")

    def test_any_page_of_the_copy_is_served_without_a_request(self, http):
        http.respond(text=DOCUMENT, url=URL)
        corpus = SourceCorpus()
        fetch_url.run({"url": URL}, parent_run=_run(corpus))
        fetch_url._body_cache.clear()      # a later pass, minutes on

        page = fetch_url.run({"url": URL, "offset": 40_000},
                             parent_run=_run(corpus))

        assert len(http.requests) == 1
        assert page["content"] == DOCUMENT[40_000:40_000 + PAGE]
        assert page["offset"] == 40_000
        assert page["chars_available"] == len(DOCUMENT)

    def test_the_copy_says_how_old_it_is(self):
        corpus = SourceCorpus()
        corpus.hold(URL, DOCUMENT, total=len(DOCUMENT))
        then = datetime.now(UTC) - timedelta(hours=2, minutes=10, seconds=5)
        corpus.get(URL).versions[-1].retrieved_at = then.isoformat()

        page = fetch_url.run({"url": URL}, parent_run=_run(corpus))

        assert "fetched 2h10m ago" in page["message"]

    @pytest.mark.parametrize("seconds,said", [
        (5, "5s"), (125, "2m"), (3600, "1h00m"), (7860, "2h11m")])
    def test_ages_read_in_the_units_the_shells_use(self, seconds, said):
        then = datetime.now(UTC) - timedelta(seconds=seconds)
        assert fetch_url._age(then.isoformat()) == said

    def test_an_unreadable_time_gives_no_age(self):
        assert fetch_url._age("") == ""
        assert fetch_url._age("yesterday") == ""

    def test_a_time_with_no_zone_reads_as_utc(self):
        then = datetime.now(UTC).replace(tzinfo=None) - timedelta(minutes=3)
        assert fetch_url._age(then.isoformat()) == "3m"

    def test_fresh_fetches_again_and_says_the_page_is_unchanged(self, http):
        http.respond(text=DOCUMENT, url=URL)
        http.respond(text=DOCUMENT, url=URL)
        corpus = SourceCorpus()
        fetch_url.run({"url": URL}, parent_run=_run(corpus))

        page = fetch_url.run({"url": URL, "fresh": True},
                             parent_run=_run(corpus))

        assert len(http.requests) == 2
        assert "unchanged since this run's copy" in page["message"]
        assert "from_run_copy" not in page
        assert len(corpus.get(URL).versions) == 1

    def test_fresh_on_a_changed_page_keeps_both_versions(self, http):
        """The owner's concern: a status page, a leaderboard, an arXiv v2.
        Both versions were read, so both stay, and a quote from either is
        found; the copy a later pass reads is the newer."""
        newer = DOCUMENT.replace("#", "%")
        http.respond(text=DOCUMENT, url=URL)
        http.respond(text=newer, url=URL)
        corpus = SourceCorpus()
        fetch_url.run({"url": URL}, parent_run=_run(corpus))

        page = fetch_url.run({"url": URL, "fresh": True},
                             parent_run=_run(corpus))

        assert "changed since this run's copy" in page["message"]
        assert "Both versions are kept" in page["message"]
        assert page["message"].count("changed") == 1, (
            "a fresh fetch says what it found once, not twice")
        assert corpus.get(URL).texts() == [DOCUMENT, newer]
        assert _verify_quote(_quote(30_000), URL, corpus) is True
        assert _verify_quote(_quote(30_000, text=newer), URL, corpus) is True
        later = fetch_url.run({"url": URL}, parent_run=_run(corpus))
        assert later["content"] == newer[:PAGE]
        assert len(http.requests) == 2

    def test_a_bot_check_first_fetch_can_be_replaced_by_a_fresh_one(
            self, http):
        """The likelier failure the owner asked about: the first fetch got
        a bot-check page. It is a copy like any other until a pass asks
        again, and then the real page is the one served."""
        wall = "Checking your browser before accessing the site. " * 3
        http.respond(text=wall, url=URL)
        http.respond(text=DOCUMENT, url=URL)
        corpus = SourceCorpus()
        fetch_url.run({"url": URL}, parent_run=_run(corpus))
        assert "Checking your browser" in fetch_url.run(
            {"url": URL}, parent_run=_run(corpus))["content"]

        fetch_url.run({"url": URL, "fresh": True}, parent_run=_run(corpus))

        assert fetch_url.run({"url": URL}, parent_run=_run(corpus))[
            "content"] == DOCUMENT[:PAGE]

    def test_the_url_policy_is_asked_before_a_copy_is_served(
            self, http, monkeypatch):
        """THE POLICY CHECK RUNS FIRST AND ALWAYS, cache hit included --
        and a copy is a cache that lasts the run."""
        import safety.policy_enforcement as policy
        http.respond(text=DOCUMENT, url=URL)
        corpus = SourceCorpus()
        fetch_url.run({"url": URL}, parent_run=_run(corpus))
        monkeypatch.setattr(policy, "BLOCKED_DOMAINS", {"example.com"})

        refused = fetch_url.run({"url": URL}, parent_run=_run(corpus))

        assert "error" in refused
        assert len(http.requests) == 1

    def test_outside_a_research_run_offset_zero_still_fetches(self, http):
        http.respond(text="first version", url=URL)
        http.respond(text="second version", url=URL)

        assert fetch_url.run({"url": URL})["content"] == "first version"
        assert fetch_url.run({"url": URL}, parent_run=RunInfo(
            model="m", provider_name="p"))["content"] == "second version"
        assert len(http.requests) == 2

    def test_past_the_end_of_the_copy_is_answered_from_it(self, http):
        http.respond(text=DOCUMENT, url=URL)
        corpus = SourceCorpus()
        fetch_url.run({"url": URL}, parent_run=_run(corpus))
        fetch_url._body_cache.clear()      # a later pass, minutes on

        page = fetch_url.run({"url": URL, "offset": 90_000},
                             parent_run=_run(corpus))

        assert len(http.requests) == 1
        assert page["content"] == ""
        assert "past the end" in page["message"]

    def test_a_redirected_page_is_read_again_by_the_spelling_asked_for(
            self, http):
        http.redirect(FINAL)
        http.respond(text=DOCUMENT, url=FINAL)
        corpus = SourceCorpus()
        fetch_url.run({"url": URL}, parent_run=_run(corpus))

        again = fetch_url.run({"url": URL}, parent_run=_run(corpus))

        assert len(http.requests) == 2, "the redirect hop and the page"
        assert again["from_run_copy"] is True
        assert again["url"] == FINAL

    def test_a_live_fetch_that_finds_the_page_changed_says_so(self, http):
        """Not `fresh`: the copy did not hold the page asked for, so it was
        fetched, and the page is not the one the run read before."""
        corpus = SourceCorpus()
        corpus.add("fetch_url", _page(0))
        http.respond(text=DOCUMENT.replace("#", "%"), url=URL)

        page = fetch_url.run({"url": URL, "offset": 40_000},
                             parent_run=_run(corpus))

        assert "The document changed" in page["message"]
        assert len(corpus.get(URL).versions) == 2

    def test_a_page_the_copy_does_not_hold_is_fetched_and_fills_it(
            self, http):
        """A resumed run's copy is the pages its stored results show. A
        page outside them is fetched, and the fetch completes the version
        it agrees with."""
        corpus = SourceCorpus()
        corpus.add("fetch_url", _page(0))
        http.respond(text=DOCUMENT, url=URL)

        page = fetch_url.run({"url": URL, "offset": 40_000},
                             parent_run=_run(corpus))

        assert len(http.requests) == 1
        assert page["content"] == DOCUMENT[40_000:40_000 + PAGE]
        document = corpus.get(URL)
        assert len(document.versions) == 1
        assert document.text == DOCUMENT
        assert document.whole() is True

    def test_a_snippet_is_not_a_copy_of_the_page(self, http):
        corpus = SourceCorpus()
        corpus.add("web_search", {"results": [
            {"url": URL, "title": "t", "snippet": "s" * 300}]})
        http.respond(text=DOCUMENT, url=URL)

        page = fetch_url.run({"url": URL}, parent_run=_run(corpus))

        assert len(http.requests) == 1
        assert page["content"] == DOCUMENT[:PAGE]

    def test_fresh_skips_the_page_cache_outside_a_run_too(self, http):
        http.respond(text=DOCUMENT, url=URL)
        http.respond(text=DOCUMENT, url=URL)
        fetch_url.run({"url": URL})

        fetch_url.run({"url": URL, "offset": PAGE, "fresh": True})

        assert len(http.requests) == 2

    def test_the_copy_is_served_through_dispatch(self, http):
        """The registry hands fetch_url the run it is called in; a handler
        that stopped declaring `parent_run` would fetch every time."""
        http.respond(text=DOCUMENT, url=URL)
        corpus = SourceCorpus()
        registry.dispatch("fetch_url", {"url": URL}, parent_run=_run(corpus))

        page = registry.dispatch("fetch_url", {"url": URL},
                                 parent_run=_run(corpus))

        assert len(http.requests) == 1
        assert page["from_run_copy"] is True

    def test_the_tool_offers_fresh(self):
        properties = fetch_url.TOOL_SCHEMA["input_schema"]["properties"]
        assert properties["fresh"]["default"] is False
        assert "research run" in properties["fresh"]["description"]

    def test_the_copy_keeps_the_page_s_link_list(self, http):
        html = ("<html><head><title>Paper</title></head><body><p>See "
                "<a href='https://example.com/other'>the other page</a> "
                "for more.</p></body></html>")
        http.respond(text=html, url=URL,
                     headers={"content-type": "text/html"})
        corpus = SourceCorpus()
        first = fetch_url.run({"url": URL}, parent_run=_run(corpus))

        again = fetch_url.run({"url": URL}, parent_run=_run(corpus))

        assert first.get("links")
        assert again["links"] == first["links"]
        assert again["title"] == first["title"] == "Paper"


# ===========================================================================
# ---- quote_verified: false only when the whole source is held -------------
# ===========================================================================

class TestQuoteVerifiedFalseMeansTheWholeSource:

    def test_a_quote_missing_from_a_search_snippet_is_none(self):
        corpus = SourceCorpus()
        corpus.add("web_search", {"results": [
            {"url": URL, "title": "A paper", "snippet": "What it is about."}]})

        assert _verify_quote("a sentence from its results", URL, corpus) is None
        assert _verify_quote("What it is about", URL, corpus) is True

    def test_a_quote_missing_from_an_abstract_is_none(self):
        corpus = SourceCorpus()
        corpus.add("arxiv_search", {"results": [
            {"arxiv_id": "2005.14165", "title": "A paper",
             "summary": "The abstract says this much and no more."}]})

        assert _verify_quote("a sentence from section 4",
                             "https://arxiv.org/abs/2005.14165",
                             corpus) is None

    def test_a_supplied_file_held_whole_can_say_false(self):
        corpus = SourceCorpus()
        corpus.add_supplied("paper.txt", DOCUMENT[:30_000], whole=True)

        assert _verify_quote("never in the file", "supplied/paper.txt",
                             corpus) is False

    def test_a_supplied_file_held_in_part_says_none(self):
        corpus = SourceCorpus()
        corpus.add_supplied("paper.txt", DOCUMENT[:30_000], whole=False)

        assert _verify_quote("never in the held part", "supplied/paper.txt",
                             corpus) is None

    def test_held_whole_reads_the_file_s_own_length(self):
        whole = ws.Supplied(name="a", text="x" * 10, sha256="s", total=10,
                            kind="text")
        cut = ws.Supplied(name="b", text="x" * 10, sha256="s", total=11,
                          kind="text")
        assert ws.held_whole(whole) is True
        assert ws.held_whole(cut) is False

    def test_a_supplied_copy_under_its_address_is_its_own_document(self):
        corpus = SourceCorpus()
        corpus.add("web_search", {"results": [
            {"url": URL, "title": "t", "snippet": "a snippet of it"}]})
        corpus.add_supplied("paper.txt", DOCUMENT[:30_000], url=URL,
                            whole=True)

        assert corpus.get(URL).versions[0] is not corpus.get(
            "supplied/paper.txt").versions[0]
        assert corpus.get(URL).whole() is True

    def test_pages_rebuilt_from_stored_results_answer_by_what_they_cover(
            self):
        """A resumed run (§98, RS6) rebuilds from the pages its results
        show. Pages short of the end: None. Every page to the end: the run
        holds it all, and False means what it says."""
        some = SourceCorpus()
        some.add("fetch_url", _page(0))
        all_of_it = SourceCorpus()
        for offset in range(0, len(DOCUMENT), 5000):
            all_of_it.add("fetch_url", _page(offset))

        assert _verify_quote("not in the paper", URL, some) is None
        assert _verify_quote("not in the paper", URL, all_of_it) is False

    def test_a_page_that_says_the_bound_cut_it_is_not_whole(self):
        corpus = SourceCorpus()
        corpus.add("fetch_url", {"url": URL, "content": DOCUMENT[:5000],
                                 "offset": 0, "chars_available": 5000,
                                 "truncated": True})

        assert corpus.get(URL).whole() is False

    def test_a_truncated_page_with_no_length_is_not_whole(self):
        corpus = SourceCorpus()
        corpus.add("fetch_url", {"url": URL, "content": DOCUMENT[:5000],
                                 "offset": 0, "truncated": True})

        assert corpus.get(URL).whole() is False
        assert corpus.get(URL).total == 0

    def test_every_version_has_to_be_whole(self):
        """The first version was read in part, the second whole: a quote
        in neither may come from the part of the first never held."""
        corpus = SourceCorpus()
        corpus.add("fetch_url", _page(0))
        changed = DOCUMENT.replace("#", "%")[:20_000]
        corpus.hold(URL, changed, total=len(changed), digest="d2")

        assert len(corpus.get(URL).versions) == 2
        assert corpus.get(URL).versions[-1].complete() is True
        assert _verify_quote("in neither", URL, corpus) is None

    def test_an_old_shaped_result_is_a_whole_document(self):
        """No offset, no `truncated`: the pre-§51 shape and every
        hand-built fixture, read as a whole document from its start."""
        corpus = SourceCorpus()
        corpus.add("fetch_url", {"url": URL,
                                 "content": "The whole of a short page."})

        assert _verify_quote("not on it", URL, corpus) is False

    def test_a_quote_found_in_any_version_is_true(self):
        corpus = SourceCorpus()
        corpus.hold(URL, "The page said one thing then.", total=29,
                    digest="d1")
        corpus.hold(URL, "The page says another thing now.", total=32,
                    digest="d2")

        assert _verify_quote("said one thing", URL, corpus) is True
        assert _verify_quote("another thing", URL, corpus) is True
        assert _verify_quote("a third thing", URL, corpus) is False

    def test_the_artifact_says_whether_the_source_is_whole(self):
        corpus = SourceCorpus()
        corpus.hold(URL, DOCUMENT, total=len(DOCUMENT))
        corpus.add("web_search", {"results": [
            {"url": FINAL, "title": "t", "snippet": "s" * 300}]})

        entries = {e["url"]: e for e in corpus.artifact_entries()}
        assert entries[URL]["complete"] is True
        assert entries[URL]["total_chars"] == len(DOCUMENT)
        assert entries[FINAL]["complete"] is False
        assert "total_chars" not in entries[FINAL]


# ===========================================================================
# ---- SO2: windows chosen from the whole text ------------------------------
# ===========================================================================

def _filler(n):
    return (f"The committee met on day {n} and discussed the agenda at some "
            f"length before adjourning. ")


FILLER = "".join(_filler(n) for n in range(1200))
FINDING = ("Zebrafish regenerated the ventricle within 60 days after "
           "cryoinjury in every animal examined.")
CLAIM = "Zebrafish regenerate the ventricle within 60 days of cryoinjury."


def _long_source(finding_at=70_000):
    body = FILLER[:80_000]
    return body[:finding_at] + " " + FINDING + " " + body[finding_at:]


class TestWindowsChosenFromTheWholeText:

    def test_a_short_source_keeps_every_window_in_order(self):
        windows = [f"window {n} about cells" for n in range(MAX_WINDOWS)]
        assert choose_windows(windows, CLAIM, MAX_WINDOWS) == windows

    def test_the_positional_windows_never_reach_the_finding(self):
        """The measurement, kept as a test: the first 24 windows stop well
        short of character 70,000."""
        windows = chunk_text(_long_source())
        assert not any("Zebrafish" in w for w in windows)

    def test_a_long_source_offers_the_window_that_states_the_claim(self):
        corpus = SourceCorpus()
        corpus.hold(URL, _long_source(), total=len(_long_source()))

        passages = source_passages({"url": URL, "quote": ""}, corpus,
                                   query=CLAIM)

        assert len(passages) == MAX_WINDOWS
        assert any(FINDING in p for p in passages)

    def test_the_chosen_windows_keep_document_order(self):
        windows = [f"filler number {n}" for n in range(40)]
        windows[30] = "zebrafish ventricle"
        windows[5] = "zebrafish heart"
        chosen = choose_windows(windows, "zebrafish ventricle", 3)

        assert chosen == [windows[0], windows[5], windows[30]], (
            "the two that share the claim's words, then the earliest "
            "window, in the document's order")

    def test_a_rare_word_outweighs_a_common_one(self):
        """Each shared word counts by how rare it is among the windows, so
        a word every window has decides nothing."""
        windows = [f"the study of cells, part {n}" for n in range(30)]
        windows[20] = "the study of cardiomyocytes"
        chosen = choose_windows(windows, "study of cardiomyocytes", 1)

        assert chosen == [windows[20]]

    def test_one_rare_word_outweighs_three_common_ones(self):
        """Without the weighting, a window sharing three words every window
        has would beat the one window sharing the claim's one rare word."""
        windows = [f"alpha beta gamma, part {n}" for n in range(30)]
        windows[20] = "delta"
        chosen = choose_windows(windows, "alpha beta gamma delta", 1)

        assert chosen == ["delta"]

    def test_ties_go_to_the_earlier_window(self):
        windows = [f"plain text {n}" for n in range(30)]
        assert choose_windows(windows, "unrelated query", 4) == windows[:4]

    def test_no_query_keeps_the_first_windows(self):
        windows = [f"plain text {n}" for n in range(30)]
        assert choose_windows(windows, "", 4) == windows[:4]

    def test_numbers_count_as_words(self):
        windows = [f"growth over the period, part {n}" for n in range(30)]
        windows[25] = "growth of 37 percent"
        assert choose_windows(windows, "37", 1) == [windows[25]]

    def test_short_words_do_not_count(self):
        windows = [f"filler {n}" for n in range(30)]
        windows[12] = "it is of an"
        assert choose_windows(windows, "it is of an", 1) == windows[:1]

    def test_the_quote_is_still_its_own_first_window(self):
        corpus = SourceCorpus()
        corpus.hold(URL, _long_source(), total=len(_long_source()))

        passages = source_passages({"url": URL, "quote": "the quoted span"},
                                   corpus, query=CLAIM)

        assert passages[0] == "the quoted span"
        assert len(passages) == MAX_WINDOWS + 1

    def test_windows_come_from_every_version(self):
        corpus = SourceCorpus()
        corpus.hold(URL, _long_source(), total=len(_long_source()),
                    digest="d1")
        later = FILLER[:80_000]
        corpus.hold(URL, later, total=len(later), digest="d2")

        passages = source_passages({"url": URL, "quote": ""}, corpus,
                                   query=CLAIM)

        assert any(FINDING in p for p in passages), (
            "the finding was in the version a pass read first")

    def test_the_embedding_stage_asks_with_the_claim(self, mocker):
        """End to end through `_apply_embeddings`: the windows the embedder
        is asked about are the ones the claim chose."""
        corpus = SourceCorpus()
        corpus.hold(URL, _long_source(), total=len(_long_source()))
        claim = Claim(id="c1", text=CLAIM, type="factual")
        claim.grounding_sources = [{"url": URL, "quote": ""}]
        asked = []

        class _Scorer:
            usable = True
            provider_name, model, calls, input_tokens = "p", "e", 0, 0

            def prime(self, texts, is_query):
                pass

            def score(self, query, passages):
                asked.append((query, list(passages)))
                return {"cosine": 0.5, "cosine_top_mean": 0.5,
                        "windows_scored": len(passages),
                        "similarity_score": 0.5}

        run = PipelineRun(user_query="q")
        source_scoring._apply_embeddings(
            run, [claim], corpus, _Scorer(), source_scoring.WINDOW_CHARS,
            MAX_WINDOWS, source_scoring.CLAIM_MIN_CHARS)

        ((query, passages),) = asked
        assert query == CLAIM
        assert any(FINDING in p for p in passages)


# ===========================================================================
# ---- The run hands fetch_url its corpus -----------------------------------
# ===========================================================================

class TestTheRunHandsFetchUrlItsCorpus:

    def test_the_bundle_carries_the_corpus(self):
        corpus = SourceCorpus()
        assert _authorization_kwargs(
            RunAuthorization(corpus=corpus))["corpus"] is corpus

    def test_fetch_url_declares_the_run(self):
        assert "parent_run" in registry._injectable["fetch_url"]

    def test_the_loop_builds_its_run_with_the_corpus(self, mocker):
        corpus = SourceCorpus()
        mocker.patch("core.loop.call_model_stream",
                     side_effect=make_stream_sequence(
                         make_model_response(text="", tool_calls=[
                             {"id": "t1", "name": "fetch_url",
                              "input": {"url": URL}}]),
                         make_model_response(text="Done.")))
        seen = []

        def dispatch(name, params, parent_run=None, **_rest):
            seen.append(getattr(parent_run, "corpus", None))
            return {"url": URL, "content": "text"}

        mocker.patch("core.loop.registry.dispatch", side_effect=dispatch)
        # The address is in the thread, as a pass's sources are; one no
        # message holds is refused (ROADMAP_v3 §148).
        memory = FakeMemory()
        memory._next_messages.append({"role": "user",
                                      "content": f"read {URL}"})
        run_to_completion(RunAgentLoop._run(
            memory=memory, system_prompt="s", provider_name="ANTHROPIC",
            model="m", context=None, max_steps=4, max_total_tokens=None,
            **_authorization_kwargs(RunAuthorization(corpus=corpus))))

        assert seen == [corpus]

    def test_every_pass_of_a_run_gets_the_run_s_corpus(self, mocker):
        from tests.test_wanted_sources import _empty_run_payloads, _go, _Passes
        passes = _Passes(_empty_run_payloads())

        _go(mocker, passes)

        corpora = {id(call["authorization"].corpus) for call in passes.calls}
        assert len(corpora) == 1
        assert isinstance(passes.calls[0]["authorization"].corpus,
                          SourceCorpus)

    def test_a_retried_fetch_is_handed_the_corpus(self, mocker):
        from core.reasoning import orchestrator
        corpus = SourceCorpus()
        seen = []

        def dispatch(name, params, *a, parent_run=None, **k):
            seen.append((params, getattr(parent_run, "corpus", None)))
            return {"url": params["url"], "content": "Now it answers. " * 4}

        mocker.patch.object(registry, "dispatch", side_effect=dispatch)
        obtained = orchestrator._retry_fetches(
            [{"url": URL}], corpus, "after Pass 1")

        assert obtained == [URL]
        assert seen == [({"url": URL}, corpus)]


class TestSuppliedFilesHeldWhole:

    def test_a_supplied_file_is_held_whole_through_the_answer(
            self, mocker, tmp_path, monkeypatch):
        import config
        from tests.test_wanted_sources import (
            _Channel,
            _empty_run_payloads,
            _go,
            _Passes,
            _supply,
        )
        monkeypatch.setattr(config, "OUTPUT_DIR", str(tmp_path))
        channel = _Channel(_supply("paper.txt", "The paper's own words."))
        passes = _Passes(_empty_run_payloads(("First.", "Second.")),
                         {"Pass 1": ["https://pub.example/a"]})

        _go(mocker, passes, ask=channel.channel)

        corpus = passes.of("Pass 1")[1]["authorization"].corpus
        assert corpus.get("supplied/paper.txt").whole() is True

    def test_a_resumed_supplied_file_is_held_whole(self, tmp_path,
                                                   monkeypatch):
        import os
        from uuid import uuid4

        import config
        from core.reasoning import orchestrator
        monkeypatch.setattr(config, "OUTPUT_DIR", str(tmp_path))
        run = PipelineRun(user_query="q")
        run.run_id = uuid4()
        folder = ws.prepare_folder(run.run_id)
        with open(os.path.join(folder, "kept.txt"), "w",
                  encoding="utf-8") as handle:
            handle.write("this one is kept as it was")
        found, _ = ws.load_supplied(folder, {})
        run.source_asks = [{"point": "Pass 1",
                            "supplied": [d.artifact() for d in found]}]
        corpus = SourceCorpus()

        orchestrator._restore_supplied(run, corpus, None)

        assert corpus.get("supplied/kept.txt").whole() is True


# ===========================================================================
# ---- The sources folder ---------------------------------------------------
# ===========================================================================

class TestTheSourcesFolder:

    def test_an_earlier_version_is_written_beside_the_newest(self, tmp_path):
        import json

        from core.reasoning import output_writer
        corpus = SourceCorpus()
        corpus.hold(URL, "The page as it was. " * 5, total=100, digest="d1")
        corpus.hold(URL, "The page as it is. " * 5, total=95, digest="d2")
        run = PipelineRun(user_query="q")
        run.source_documents = corpus.artifact_entries()

        output_writer._write_sources(run, str(tmp_path))

        index = json.loads((tmp_path / "sources" / "index.json").read_text(
            encoding="utf-8"))
        (entry,) = index["sources"]
        (earlier,) = entry["earlier_versions"]
        assert "text" not in earlier
        assert (tmp_path / "sources" / f"{earlier['sha256']}.txt").read_text(
            encoding="utf-8") == "The page as it was. " * 5
        assert (tmp_path / "sources" / f"{entry['sha256']}.txt").read_text(
            encoding="utf-8") == "The page as it is. " * 5
