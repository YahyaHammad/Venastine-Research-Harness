"""
test_paper_pages.py

ROADMAP_v3 §106, SO9: an arXiv paper is one source with several pages, and
each page is a text of its own.

The defect: `normalize_url` gives a paper's abstract page and its PDF one
key, which is right for a citation, and `copy_at` served whatever was held
under that key. So in a research run that had opened the abstract page,
asking for the PDF answered with the abstract page again, "nothing was
sent", and the run counted the paper as read in full. An `/html/` address
was not known as an arXiv paper at all.

What each class holds:
  * which paper and which page an address names;
  * the run's copy is the page asked for;
  * what the run read of a paper, and what a missing quote then means;
  * the paper is still ONE source for citing, lineage and the lists;
  * a retry and a supplied file get the paper past its abstract page;
  * a resumed run, from rows an older build stored.
"""

import pytest

from core.reasoning import lineage, orchestrator, source_corpus
from core.reasoning import wanted_sources as ws
from core.reasoning.base import Claim
from core.reasoning.scholar import doi_for
from core.reasoning.source_corpus import (
    MAX_VERSIONS,
    SourceCorpus,
    arxiv_id_from_url,
    arxiv_page,
    normalize_url,
    paper_url,
)
from core.reasoning.source_scoring import _verify_quote, source_passages
from tools.builtin import fetch_url
from tools.context import RunInfo
from tools.registry import registry

ABS = "https://arxiv.org/abs/2005.14165"
PDF = "https://arxiv.org/pdf/2005.14165"
HTML = "https://arxiv.org/html/2005.14165"
OLD = "https://arxiv.org/abs/math.GT/0309136"

ABSTRACT = "The abstract page says what the paper is about. " * 20
PAPER = "".join(f"#{i:07d} " for i in range(6_000))
WEB = "".join(f"<{i:07d} " for i in range(6_000))


def _hold(corpus, url, text, digest="", requested=None):
    return corpus.hold(url, text, total=len(text), digest=digest,
                       meta={"url": url, "kind": "text"}, requested=requested)


def _claim(*urls):
    return Claim(id="c001", type="factual", text="A claim.",
                 grounding_sources=[{"url": url} for url in urls])


# ===========================================================================
# ---- Which paper, and which page ------------------------------------------
# ===========================================================================

class TestWhatAnAddressNames:

    @pytest.mark.parametrize("url, page", [
        (ABS, "abs"), (ABS + "v3", "absv3"),
        (PDF, "pdf"), (PDF + "v11.pdf", "pdfv11"), (PDF + ".pdf", "pdf"),
        (HTML, "html"), (HTML + "v1", "htmlv1"),
        ("http://www.arxiv.org/HTML/2005.14165V2", "htmlv2"),
        ("https://export.arxiv.org/pdf/2005.14165v1", "pdfv1"),
        (OLD, "abs"),
        ("https://arxiv.org/pdf/math.GT/0309136v2", "pdfv2"),
        ("https://arxiv.org/html/hep-th/0609169", "html"),
    ])
    def test_the_page(self, url, page):
        assert arxiv_page(url) == page

    @pytest.mark.parametrize("url", [
        "https://example.com/abs/2005.14165",
        "https://arxiv.org/list/cs.AI/recent",
        "https://arxiv.org/html/2005.14165v1/x1.png",
        "https://arxiv.org/html/2005.14165v1/__stdout.txt",
        "supplied/paper.pdf", "", None, "http://[bad",
    ])
    def test_what_is_not_a_paper_has_none(self, url):
        assert arxiv_page(url) == ""

    @pytest.mark.parametrize("url", [
        HTML, HTML + "v3", "http://export.arxiv.org/html/2005.14165v1"])
    def test_an_html_address_is_the_same_paper(self, url):
        assert arxiv_id_from_url(url) == "2005.14165"
        assert normalize_url(url) == ABS
        assert doi_for(url) == "10.48550/arxiv.2005.14165"
        assert ws.identifiers(url)["arxiv"] == "2005.14165"

    @pytest.mark.parametrize("url, paper", [
        (ABS, PDF), (ABS + "v3", PDF + "v3"),
        (OLD + "v2", "https://arxiv.org/pdf/math.GT/0309136v2"),
        (PDF, PDF), (HTML, HTML), ("https://example.com/a", "https://example.com/a"),
    ])
    def test_where_the_paper_itself_is(self, url, paper):
        assert paper_url(url) == paper

    def test_surrounding_whitespace_does_not_corrupt_id_page_or_paper_url(self):
        padded = f" {ABS}v2 "
        assert arxiv_id_from_url(padded) == "2005.14165"
        assert arxiv_page(padded) == "absv2"
        assert paper_url(padded) == PDF + "v2"

    def test_a_trailing_slash_on_a_paper_url_is_still_the_paper(self):
        assert (arxiv_id_from_url(HTML + "v1/"), arxiv_page(HTML + "v1/"),
                normalize_url(HTML + "v1/")) == ("2005.14165", "htmlv1", ABS)
        assert (arxiv_id_from_url(ABS + "/"), arxiv_page(ABS + "/"),
                normalize_url(ABS + "/")) == ("2005.14165", "abs", ABS)
        old_html = "https://arxiv.org/html/hep-th/0609169/"
        assert (arxiv_id_from_url(old_html), arxiv_page(old_html)
                ) == ("hep-th/0609169", "html")
        for bad in (PDF + ".pdf/", "https://arxiv.org/abs/",
                    HTML + "v1//"):
            assert arxiv_id_from_url(bad) is None
            assert arxiv_page(bad) == ""


# ===========================================================================
# ---- The run's copy is the page asked for ----------------------------------
# ===========================================================================

class TestTheCopyIsThePageAskedFor:

    @pytest.mark.parametrize("first, second", [
        (ABS, PDF), (PDF, ABS), (ABS, HTML), (HTML, PDF), (PDF, HTML),
        (PDF + "v1", PDF + "v2"), (PDF + "v1", PDF),
        (OLD, "https://arxiv.org/pdf/math.GT/0309136"),
    ])
    def test_another_page_is_not_held(self, first, second):
        corpus = SourceCorpus()
        _hold(corpus, first, ABSTRACT)

        assert corpus.copy_at(first, 0).text == ABSTRACT
        assert corpus.copy_at(second, 0) is None
        assert corpus.copy_at(second, 40_000) is None

    @pytest.mark.parametrize("order", [(0, 1, 2), (2, 1, 0), (1, 0, 2)])
    def test_each_page_held_is_served_as_itself(self, order):
        held = [(ABS, ABSTRACT), (PDF, PAPER), (HTML, WEB)]
        corpus = SourceCorpus()
        for at in order:
            assert _hold(corpus, *held[at], digest=f"d{at}") == "first"

        for url, text in held:
            copy = corpus.copy_at(url, 0)
            assert (copy.text, copy.url) == (text, url)
        assert len(corpus) == 1

    def test_the_spellings_of_one_page_share_it(self):
        corpus = SourceCorpus()
        _hold(corpus, PDF + "v3", PAPER)

        for spelling in ("http://export.arxiv.org/pdf/2005.14165v3",
                         "https://www.arxiv.org/pdf/2005.14165v3.pdf"):
            assert corpus.copy_at(spelling, 0).text == PAPER

    def test_the_newest_version_and_its_own_address_are_one_text(self):
        """The same digest under two addresses is one version, found by
        both, and is not a change."""
        corpus = SourceCorpus()
        _hold(corpus, PDF, PAPER, digest="d1")

        assert _hold(corpus, PDF + "v3", PAPER, digest="d1") == "same"
        assert len(corpus.get(ABS).versions) == 1
        assert corpus.copy_at(PDF, 0).text == PAPER
        assert corpus.copy_at(PDF + "v3", 0).text == PAPER

    def test_a_page_that_changed_is_a_change_of_that_page(self):
        corpus = SourceCorpus()
        _hold(corpus, ABS, ABSTRACT, digest="a1")
        _hold(corpus, PDF, PAPER, digest="p1")

        assert _hold(corpus, PDF, PAPER[::-1], digest="p2") == "changed"
        assert corpus.copy_at(PDF, 0).text == PAPER[::-1]
        assert corpus.copy_at(ABS, 0).text == ABSTRACT

    def test_the_version_bound_counts_one_page_s_versions(self):
        corpus = SourceCorpus()
        _hold(corpus, ABS, ABSTRACT, digest="a")
        texts = [f"version {n} " * 50 for n in range(MAX_VERSIONS + 1)]
        for n, text in enumerate(texts[:-1]):
            _hold(corpus, PDF, text, digest=f"d{n}")
        assert corpus.get(ABS).lost is False

        _hold(corpus, PDF, texts[-1], digest="last")

        assert corpus.get(ABS).texts() == [ABSTRACT, texts[0], *texts[2:]]
        assert corpus.get(ABS).lost is True

    def test_a_redirect_to_the_abstract_page_is_found_by_what_was_asked(self):
        doi = "https://doi.org/10.48550/arXiv.2005.14165"
        corpus = SourceCorpus()
        _hold(corpus, ABS, ABSTRACT, requested=doi)
        _hold(corpus, PDF, PAPER)

        assert corpus.copy_at(doi, 0).text == ABSTRACT

    def test_a_redirect_to_the_paper_is_too(self):
        """What the DOI led to is the PDF, whatever else is held, and an
        abstract address that answered with the paper is the paper."""
        doi = "https://doi.org/10.48550/arXiv.2005.14165"
        corpus = SourceCorpus()
        _hold(corpus, PDF, PAPER, requested=doi)
        assert corpus.copy_at(doi, 0).text == PAPER
        _hold(corpus, ABS, ABSTRACT)
        assert corpus.copy_at(doi, 0).text == PAPER

        other = SourceCorpus()
        _hold(other, PDF, PAPER, requested=ABS)
        assert other.copy_at(ABS, 0).text == PAPER
        assert other.reading(ABS) == "full"

    def test_an_address_that_answered_with_the_abstract_page(self):
        """Asked for the HTML and sent to the abstract page: found by both,
        and still not the paper."""
        corpus = SourceCorpus()
        _hold(corpus, ABS, ABSTRACT, requested=HTML)

        assert corpus.copy_at(HTML, 0).text == ABSTRACT
        assert corpus.reading(HTML) == "abstract"

    def test_a_page_the_model_is_handed_goes_to_its_own_page(self):
        """The loop adds every page fetch_url returns, after `hold` took the
        whole text: it must add nothing, whichever page it is of."""
        corpus = SourceCorpus()
        _hold(corpus, ABS, ABSTRACT, digest="a")
        _hold(corpus, PDF, PAPER, digest="p")
        for url, text in ((ABS, ABSTRACT), (PDF, PAPER)):
            page = {"url": url, "content": text[:500], "offset": 0,
                    "chars_available": len(text), "truncated": True}
            assert corpus.add("fetch_url", page) == 0

        assert corpus.get(ABS).texts() == [ABSTRACT, PAPER]


class TestThroughFetchUrl:
    """The real tool, with the suite's fake transport."""

    @pytest.fixture(autouse=True)
    def _resolver(self, monkeypatch):
        import safety.policy_enforcement as policy
        monkeypatch.setattr(
            policy.socket, "getaddrinfo",
            lambda host, port, *a, **kw: [(None, None, None, "",
                                           ("93.184.216.34", 0))])

    def test_the_pdf_is_fetched_after_the_abstract_page(self, http):
        run = RunInfo(model="m", provider_name="p", corpus=SourceCorpus())
        http.respond(text=ABSTRACT, url=ABS)
        http.respond(text=PAPER, url=PDF)
        fetch_url.run({"url": ABS}, parent_run=run)

        result = fetch_url.run({"url": PDF}, parent_run=run)

        assert result["url"] == PDF
        assert result["content"].startswith("#0000000")
        assert "from_run_copy" not in result
        assert "changed" not in result.get("message", "")

        again = fetch_url.run({"url": PDF, "offset": 10_000}, parent_run=run)
        assert again["from_run_copy"] is True
        assert again["content"] == PAPER[10_000:10_000 + len(again["content"])]
        assert len(http.requests) == 2


# ===========================================================================
# ---- What the run read of it -----------------------------------------------
# ===========================================================================

class TestWhatTheRunRead:

    def test_the_abstract_page_alone_is_an_abstract(self):
        corpus = SourceCorpus()
        _hold(corpus, ABS, ABSTRACT)
        corpus.note_obtained("fetch_url", {"url": ABS})

        for url in (ABS, PDF, HTML, ABS + "v2"):
            assert corpus.reading(url) == "abstract"
        assert corpus.get(ABS).whole() is False
        assert corpus.artifact_entries()[0]["complete"] is False

    @pytest.mark.parametrize("url", [PDF, HTML, PDF + "v2"])
    def test_the_paper_is_full_whatever_order_it_came_in(self, url):
        for order in ((ABS, url), (url, ABS)):
            corpus = SourceCorpus()
            for each in order:
                _hold(corpus, each, ABSTRACT if each == ABS else PAPER)
            assert corpus.reading(ABS) == "full"
            assert corpus.get(ABS).whole() is True
            assert corpus.text_for(ABS) == PAPER

    def test_an_abstract_page_answering_does_not_settle_a_failed_pdf(self):
        corpus = SourceCorpus()
        corpus.note_failure("fetch_url", {"url": PDF},
                            {"error": "Could not fetch URL: Client error '403 "
                                      "Forbidden' for url 'x'"}, "Pass 1")
        _hold(corpus, ABS, ABSTRACT)
        corpus.note_obtained("fetch_url", {"url": ABS})

        (entry,) = ws.entries(corpus, [_claim(ABS)])
        assert (entry["reading"], entry["cited_by"]) == ("abstract", ["c001"])
        assert "403" in entry["reason"]

    def test_a_page_with_no_text_to_hold_settles_nothing_either(self):
        corpus = SourceCorpus()
        corpus.note_obtained("fetch_url", {"url": ABS})
        assert corpus.reading(PDF) == "none"
        corpus.note_obtained("fetch_url", {"url": PDF})
        assert corpus.reading(PDF) == "full"

    def test_a_doi_that_led_to_the_abstract_page(self):
        doi = "https://doi.org/10.48550/arXiv.2005.14165"
        corpus = SourceCorpus()
        _hold(corpus, ABS, ABSTRACT, requested=doi)
        corpus.note_obtained("fetch_url", {"url": doi})
        assert corpus.reading(doi) == "abstract"

        _hold(corpus, PDF, PAPER)
        assert corpus.reading(doi) == "full"

    def test_reading_follows_an_alias_to_the_paper_without_resolved(self):
        doi = "https://doi.org/10.48550/arXiv.2005.14165"
        corpus = SourceCorpus()
        _hold(corpus, ABS, ABSTRACT, requested=doi)
        assert corpus.reading(doi) == "abstract"

        _hold(corpus, PDF, PAPER)
        assert corpus.reading(doi) == "full"

    def test_a_quote_the_abstract_page_lacks_is_unchecked(self):
        corpus = SourceCorpus()
        _hold(corpus, ABS, ABSTRACT)
        assert _verify_quote("#0000040 #0000041", ABS, corpus) is None
        assert _verify_quote("what the paper is about", PDF, corpus) is True

    def test_a_quote_neither_page_has_is_false(self):
        corpus = SourceCorpus()
        _hold(corpus, ABS, ABSTRACT)
        _hold(corpus, PDF, PAPER)
        assert _verify_quote("#0000040 #0000041", ABS, corpus) is True
        assert _verify_quote("what the paper is about", PDF, corpus) is True
        assert _verify_quote("a sentence nobody wrote", ABS, corpus) is False


# ===========================================================================
# ---- Still one source ------------------------------------------------------
# ===========================================================================

class TestItIsStillOneSource:

    def test_every_page_is_one_entry_with_every_text(self):
        corpus = SourceCorpus()
        _hold(corpus, PDF, PAPER)
        _hold(corpus, ABS, ABSTRACT)

        (entry,) = corpus.artifact_entries()
        assert (entry["url"], entry["text"]) == (ABS, PAPER)
        assert [v["text"] for v in entry["earlier_versions"]] == [ABSTRACT]

    def test_a_claim_citing_two_pages_waits_on_one_paper(self):
        corpus = SourceCorpus()
        (entry,) = ws.entries(corpus, [_claim(ABS, HTML + "v2", PDF)])
        assert entry["cited_by"] == ["c001"]

    def test_scoring_reads_every_page_held(self):
        corpus = SourceCorpus()
        _hold(corpus, ABS, ABSTRACT)
        _hold(corpus, HTML, WEB)
        passages = source_passages({"url": PDF, "quote": None}, corpus)
        assert any("abstract page" in p for p in passages)
        assert any("<0000001" in p for p in passages)

    def test_a_paper_is_a_seed_once_it_is_read_and_not_before(self):
        corpus = SourceCorpus()
        _hold(corpus, ABS, ABSTRACT)
        assert lineage.seed_candidates(corpus) == []

        _hold(corpus, HTML, WEB)
        (seed,) = lineage.seed_candidates(corpus)
        assert (seed["doi"], seed["from"]) == (
            "10.48550/arxiv.2005.14165", lineage.FROM_READ)


# ===========================================================================
# ---- Getting past the abstract page ----------------------------------------
# ===========================================================================

class TestGettingThePaper:

    def test_a_retry_of_an_abstract_asks_for_the_pdf(self, mocker):
        asked = []

        def dispatch(name, params, *a, **k):
            asked.append(params["url"])
            return {"url": params["url"], "content": PAPER[:500]}

        mocker.patch.object(registry, "dispatch", side_effect=dispatch)
        corpus = SourceCorpus()
        _hold(corpus, ABS, ABSTRACT)

        obtained = orchestrator._retry_fetches(
            [{"url": ABS + "v2"}, {"url": "https://pub.example/1"}],
            corpus, "Pass 1")

        assert sorted(asked) == [PDF + "v2", "https://pub.example/1"]
        assert obtained == [ABS + "v2", "https://pub.example/1"]
        assert corpus.reading(ABS) == "full"

    @pytest.mark.parametrize("cited", [
        HTML,
        "https://doi.org/10.48550/arXiv.2005.14165",
    ])
    def test_a_retry_of_a_redirect_to_the_abstract_fetches_the_pdf(
            self, cited, http, mocker, monkeypatch):
        import safety.policy_enforcement as policy
        monkeypatch.setattr(
            policy.socket, "getaddrinfo",
            lambda host, port, *a, **kw: [(None, None, None, "",
                                           ("93.184.216.34", 0))])
        corpus = SourceCorpus()
        _hold(corpus, ABS, ABSTRACT, requested=cited)
        corpus.note_obtained("fetch_url", {"url": cited})
        assert corpus.reading(cited) == "abstract"

        http.respond(text=PAPER, url=PDF)
        mocker.patch.object(
            registry, "dispatch",
            side_effect=lambda name, params, parent_run=None, **k: (
                fetch_url.run(params, parent_run=parent_run)))

        obtained = orchestrator._retry_fetches(
            [{"url": cited}], corpus, "Pass 1")

        assert len(http.requests) == 1
        assert http.requests[0][0] == PDF
        assert obtained == [cited]
        assert corpus.reading(cited) == "full"

    def test_a_retry_that_still_answers_with_the_abstract_is_not_obtained(
            self, mocker):
        mocker.patch.object(
            registry, "dispatch",
            return_value={"url": ABS, "content": ABSTRACT})
        corpus = SourceCorpus()
        _hold(corpus, ABS, ABSTRACT)

        obtained = orchestrator._retry_fetches(
            [{"url": ABS}], corpus, "Pass 1")

        assert obtained == []
        assert corpus.reading(ABS) == "abstract"

    def test_a_supplied_paper_replaces_the_abstract_page(self):
        corpus = SourceCorpus()
        _hold(corpus, ABS, ABSTRACT)
        corpus.add_supplied("2005.14165.pdf", PAPER, url=ABS, whole=True)
        assert corpus.text_for(ABS) == PAPER.strip()
        assert corpus.reading(ABS) == "full"

    def test_and_never_the_paper_a_fetch_read(self):
        corpus = SourceCorpus()
        _hold(corpus, PDF, PAPER)
        corpus.add_supplied("2005.14165.pdf", WEB, url=ABS, whole=True)
        assert corpus.text_for(ABS) == PAPER


# ===========================================================================
# ---- A resumed run ----------------------------------------------------------
# ===========================================================================

class TestAResumedRun:
    """The corpus is rebuilt from the pages the stored results show, and a
    result names the address that answered. So a run an older build stored
    is read right too."""

    @staticmethod
    def _row(url, text, offset=0, n=5000):
        return {"url": url, "content": text[offset:offset + n],
                "offset": offset, "chars_available": len(text),
                "truncated": offset + n < len(text)}

    def test_the_pages_go_back_where_they_came_from(self):
        corpus = SourceCorpus()
        corpus.add("fetch_url", self._row(ABS, ABSTRACT))
        corpus.add("fetch_url", self._row(PDF, PAPER))
        corpus.add("fetch_url", self._row(PDF, PAPER, 5000))

        assert corpus.get(ABS).texts() == [ABSTRACT[:5000], PAPER[:10_000]]
        copy = corpus.copy_at(PDF, 5000)
        assert (copy.url, copy.text) == (PDF, PAPER[:10_000])
        assert corpus.copy_at(PDF, 20_000) is None

    def test_a_pdf_the_old_build_answered_with_the_abstract_page(self):
        """Its row holds the abstract page, under the abstract page's
        address, for a call that asked for the PDF."""
        corpus = SourceCorpus()
        corpus.add("fetch_url", self._row(ABS, ABSTRACT))
        corpus.note_obtained("fetch_url", {"url": PDF})

        assert corpus.reading(PDF) == "abstract"
        assert corpus.copy_at(PDF, 0) is None


def test_other_sites_have_no_pages():
    corpus = SourceCorpus()
    url = "https://example.com/paper"
    _hold(corpus, url, PAPER, digest="d1")
    assert _hold(corpus, url, WEB, digest="d2") == "changed"
    assert [v.pages for v in corpus.get(url).versions] == [set(), set()]
    assert corpus.copy_at(url, 0).text == WEB
    assert source_corpus.arxiv_page(url) == ""
