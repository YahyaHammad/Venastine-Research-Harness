"""ROADMAP_v4 §159 (CC1-CC8): whether a claim's cited papers are the papers
it names, and whether a paper link the run never opened has a record --
flagged on the source, in the annotated draft, the trace and a study's
results, and never shown to a model or let near a score."""
from __future__ import annotations

import copy
import json

import pytest

import config
from core.reasoning import (
    annotated_draft,
    citation_check,
    scholar,
    study,
    study_grading,
)
from core.reasoning.base import Claim, PipelineRun
from core.reasoning.citation_check import (
    FOUND,
    KEY,
    MATCHES,
    NONE,
    NOT_AN_AUTHOR,
    UNCHECKED,
    YEAR_DIFFERS,
)
from core.reasoning.scholar import ScholarLookup
from core.reasoning.source_corpus import SourceCorpus
from tests import test_scholar
from tests.test_planted_sources import store  # noqa: F401  (fixture)
from tests.test_scholar import GPT3, _not_found
from tests.test_unfinished import _arm_block, _study

# The OpenAlex fixtures: the real `_http_get`, with the network replaced.
openalex = test_scholar.openalex
real_httpx = test_scholar.real_httpx

ARXIV = "https://arxiv.org/abs/1706.03762"
DOI = "https://doi.org/10.1234/paper"
PAGE = "https://blog.example/transformers"

ATTENTION = {
    "id": "https://openalex.org/W2963403868",
    "title": "Attention Is All You Need",
    "publication_year": 2017,
    "publication_date": "2017-06-12",
    "authorships": [{"author": {"display_name": name}} for name in (
        "Ashish Vaswani", "Noam Shazeer", "Niki Parmar", "Jakob Uszkoreit",
        "Llion Jones", "Aidan N. Gomez", "Łukasz Kaiser", "Illia Polosukhin")],
}


class _Lookup:
    """ScholarLookup's double: `record` answers from a map of url ->
    (state, work), and every url it was asked about is kept."""

    def __init__(self, answers=None, enabled=True, failed_reason=None):
        self.answers = dict(answers or {})
        self.enabled = enabled
        self.failed_reason = failed_reason
        self.asked = []

    def record(self, url):
        self.asked.append(url)
        return self.answers.get(url, (UNCHECKED, None))


def _source(url, **extra):
    return {"url": url, "quote": "q", "support": "supports", **extra}


def _claim(text, *urls, cid="c1", **fields):
    return Claim(id=cid, text=text, type="factual",
                 grounding_sources=[_source(u) for u in urls], **fields)


def _corpus(*urls):
    corpus = SourceCorpus()
    for url in urls:
        text = "The page's text. " * 8
        corpus.hold(url, text, total=len(text))
    return corpus


# ---------------------------------------------------------------------------
# ---- Reading a citation in a claim (CC6) ----------------------------------
# ---------------------------------------------------------------------------

class TestReadingACitation:

    @pytest.mark.parametrize("text, expected", [
        ("Vaswani et al. (2017) introduced it.", [("Vaswani", 2017)]),
        ("Vaswani et al., 2017, introduced it.", [("Vaswani", 2017)]),
        ("Vaswani et al. 2017 introduced it.", [("Vaswani", 2017)]),
        ("Hinton and Salakhutdinov (2006) did.", [("Hinton", 2006)]),
        ("Hinton & Salakhutdinov (2006) did.", [("Hinton", 2006)]),
        ("It was shown (Smith, 2020).", [("Smith", 2020)]),
        ("It was shown (Smith 2020).", [("Smith", 2020)]),
        ("It was shown (Smith and Lee, 2020).", [("Smith", 2020)]),
        ("It was shown (e.g., Smith, 2020).", [("Smith", 2020)]),
        ("It was shown (Smith, 2020; Lee et al., 2021a).",
         [("Smith", 2020), ("Lee", 2021)]),
        ("van der Maaten et al. (2008) proposed it.", [("van der Maaten", 2008)]),
        ("Müller et al. (2019) measured it.", [("Müller", 2019)]),
        ("O'Neil et al. (2019) measured it.", [("O'Neil", 2019)]),
        ("Lee et al. (2021) and later Smith et al. (2023) agree.",
         [("Lee", 2021), ("Smith", 2023)]),
    ])
    def test_the_forms_a_citation_takes(self, text, expected):
        assert citation_check.attributions(text) == expected

    @pytest.mark.parametrize("text", [
        "The Transformer (2017) changed the field.",      # "Name (year)" alone
        "Guidance (WHO, 2020) says so.",                  # an organisation
        "The treaty was signed in 1947 (see Article 3).",
        "the authors et al. (2021) found it.",            # not a name
        "the work and Smith (2021) found it.",            # a name it cannot place
        "It held (Smith, 1850).",                         # not a paper's year
        "",
    ])
    def test_what_is_not_read_as_one(self, text):
        assert citation_check.attributions(text) == []

    def test_each_once_in_the_order_written(self):
        text = "(Lee, 2021) and again (Smith 2019; Lee, 2021), then Smith et al. 2019."
        assert citation_check.attributions(text) == [("Lee", 2021), ("Smith", 2019)]

    def test_not_text_reads_as_none(self):
        assert citation_check.attributions(None) == []


class TestComparing:

    AUTHORS = ATTENTION["authorships"]

    def _authors(self):
        return [a["author"]["display_name"] for a in self.AUTHORS]

    @pytest.mark.parametrize("name, year, result", [
        ("Vaswani", 2017, MATCHES),
        ("Shazeer", 2017, MATCHES),               # any author, not only the first
        ("Vaswani", 2018, MATCHES),               # a preprint a year earlier
        ("Vaswani", 2016, MATCHES),
        ("Vaswani", 2019, YEAR_DIFFERS),
        ("Vaswani", 2015, YEAR_DIFFERS),
        ("Okonkwo", 2017, NOT_AN_AUTHOR),
        ("Kaiser", 2017, MATCHES),                # "Łukasz Kaiser"
        ("Lukasz", 2017, MATCHES),                # a word of the name
        ("vaswani", 2017, MATCHES),
        ("Vas", 2017, NOT_AN_AUTHOR),             # words, not letters
    ])
    def test_one_name_against_one_record(self, name, year, result):
        assert citation_check.compare(name, year, self._authors(), 2017) == result

    def test_accents_and_particles(self):
        assert citation_check.compare("Muller", 2019, ["Jörg Müller"], 2019) == MATCHES
        assert citation_check.compare("van der Maaten", 2008,
                                      ["Laurens van der Maaten"], 2008) == MATCHES
        assert citation_check.compare("van der Maaten", 2008,
                                      ["Laurens Maaten"], 2008) == NOT_AN_AUTHOR

    def test_a_record_with_no_year_is_judged_on_the_name(self):
        assert citation_check.compare("Vaswani", 1990, self._authors(), None) == MATCHES

    def test_an_author_list_cut_short_cannot_say_a_name_is_missing(self):
        assert citation_check.compare("Okonkwo", 2017, self._authors(), 2017,
                                      whole=False) is None
        assert citation_check.compare("Vaswani", 2019, self._authors(), 2017,
                                      whole=False) == YEAR_DIFFERS

    def test_the_slack_is_one_year(self):
        assert citation_check.YEAR_SLACK == 1


# ---------------------------------------------------------------------------
# ---- The check (CC1, CC4, CC5) --------------------------------------------
# ---------------------------------------------------------------------------

class TestTheCheck:

    def test_only_paper_sources_are_checked(self):
        claim = _claim("Vaswani et al. (2017) introduced it.", ARXIV, PAGE)
        claim.grounding_sources.append(
            {"url": "workspace://notes/10.1234/x.md", "provenance": "workspace"})
        lookup = _Lookup({ARXIV: (FOUND, ATTENTION)})
        citation_check.check([claim], lookup)
        paper, page, workspace = claim.grounding_sources
        assert KEY in paper
        assert KEY not in page and KEY not in workspace
        assert lookup.asked == [ARXIV]

    def test_what_a_found_record_leaves_on_its_source(self):
        claim = _claim("Okonkwo et al. (2015) introduced it.", ARXIV)
        citation_check.check([claim], _Lookup({ARXIV: (FOUND, ATTENTION)}),
                             _corpus(ARXIV))
        assert claim.grounding_sources[0][KEY] == {
            "record": FOUND, "seen": True,
            "title": "Attention Is All You Need", "year": 2017,
            "authors": ["Ashish Vaswani", "Noam Shazeer", "Niki Parmar"],
            "more_authors": 5,
            "named": [{"name": "Okonkwo", "year": 2015, "result": NOT_AN_AUTHOR}],
        }

    def test_a_claim_naming_nothing_carries_no_names(self):
        claim = _claim("Self-attention replaced recurrence.", ARXIV)
        citation_check.check([claim], _Lookup({ARXIV: (FOUND, ATTENTION)}))
        assert "named" not in claim.grounding_sources[0][KEY]

    def test_the_published_text_is_the_one_read(self):
        claim = _claim("Okonkwo et al. (2015) introduced it.", ARXIV,
                       revision_text="Vaswani et al. (2017) introduced it.")
        citation_check.check([claim], _Lookup({ARXIV: (FOUND, ATTENTION)}))
        (named,) = claim.grounding_sources[0][KEY]["named"]
        assert named == {"name": "Vaswani", "year": 2017, "result": MATCHES}

    def test_a_long_title_is_cut(self):
        work = {**ATTENTION, "title": "word " * 200}
        claim = _claim("It holds.", ARXIV)
        citation_check.check([claim], _Lookup({ARXIV: (FOUND, work)}))
        title = claim.grounding_sources[0][KEY]["title"]
        assert len(title) == citation_check.TITLE_CHARS and title.endswith("…")

    def test_the_year_from_the_date_when_there_is_no_year(self):
        work = {k: v for k, v in ATTENTION.items() if k != "publication_year"}
        claim = _claim("Vaswani et al. (2019) said so.", ARXIV)
        citation_check.check([claim], _Lookup({ARXIV: (FOUND, work)}))
        entry = claim.grounding_sources[0][KEY]
        assert entry["year"] == 2017
        assert entry["named"][0]["result"] == YEAR_DIFFERS

    def test_a_truncated_author_list_does_not_flag_a_missing_name(self):
        work = {**ATTENTION, "is_authors_truncated": True}
        claim = _claim("Okonkwo et al. (2017) said so.", ARXIV)
        citation_check.check([claim], _Lookup({ARXIV: (FOUND, work)}))
        assert "named" not in claim.grounding_sources[0][KEY]

    @pytest.mark.parametrize("state", [NONE, UNCHECKED])
    def test_no_record_is_said_and_nothing_compared(self, state):
        claim = _claim("Okonkwo et al. (2015) said so.", DOI)
        citation_check.check([claim], _Lookup({DOI: (state, None)}))
        assert claim.grounding_sources[0][KEY] == {"record": state, "seen": False}

    def test_a_malformed_record_is_read_as_far_as_it_goes(self):
        work = {"id": "W1", "title": None, "publication_year": "2017",
                "authorships": [None, {"author": None}, {"author": {"display_name": 3}}]}
        claim = _claim("Vaswani et al. (2017) said so.", ARXIV)
        citation_check.check([claim], _Lookup({ARXIV: (FOUND, work)}))
        entry = claim.grounding_sources[0][KEY]
        assert entry["title"] == "" and entry["year"] is None and entry["authors"] == []
        assert entry["named"][0]["result"] == NOT_AN_AUTHOR

    def test_with_the_lookup_off_nothing_is_written_or_asked(self):
        claim = _claim("Okonkwo et al. (2015) said so.", ARXIV)
        lookup = _Lookup({ARXIV: (FOUND, ATTENTION)}, enabled=False)
        citation_check.check([claim], lookup)
        assert KEY not in claim.grounding_sources[0]
        assert lookup.asked == []
        citation_check.check([claim], None)
        assert KEY not in claim.grounding_sources[0]

    def test_an_earlier_result_is_taken_off_first(self):
        claim = _claim("It holds.", ARXIV, PAGE)
        for source in claim.grounding_sources:
            source[KEY] = {"record": NONE, "seen": False}
        citation_check.check([claim], _Lookup(enabled=False))
        assert all(KEY not in s for s in claim.grounding_sources)

    def test_nothing_but_its_key_is_changed(self):
        claim = _claim("Okonkwo et al. (2015) said so.", ARXIV, PAGE,
                       grounding_status="grounded", confidence_tier="HIGH",
                       score_breakdown={"raw_score": 0.9})
        before = copy.deepcopy(vars(claim))
        citation_check.check([claim], _Lookup({ARXIV: (FOUND, ATTENTION)}))
        after = vars(claim)
        assert after["grounding_sources"][1] == before["grounding_sources"][1]
        after["grounding_sources"][0].pop(KEY)
        assert after == before

    def test_a_stored_claim_is_checked_the_same(self):
        live = _claim("Okonkwo et al. (2015) said so.", ARXIV)
        stored = json.loads(json.dumps(vars(_claim("Okonkwo et al. (2015) said so.", ARXIV))))
        lookup = _Lookup({ARXIV: (FOUND, ATTENTION)})
        citation_check.check([live, stored], lookup)
        assert stored["grounding_sources"][0][KEY] == live.grounding_sources[0][KEY]


# ---------------------------------------------------------------------------
# ---- What it found (CC2, CC6) ---------------------------------------------
# ---------------------------------------------------------------------------

def _checked(text, answers, corpus=None, *urls):
    claim = _claim(text, *(urls or tuple(answers)))
    citation_check.check([claim], _Lookup(answers), corpus)
    return claim


class TestProblems:

    def test_a_name_no_cited_paper_has(self):
        claim = _checked("Okonkwo et al. (2015) introduced it.",
                         {ARXIV: (FOUND, ATTENTION)})
        (problem,) = citation_check.problems(claim)
        assert problem.kind == NOT_AN_AUTHOR
        assert citation_check.describe(problem) == (
            "names Okonkwo (2015), and no cited paper has an author named Okonkwo")

    def test_a_year_no_cited_paper_has(self):
        claim = _checked("Vaswani et al. (2020) introduced it.",
                         {ARXIV: (FOUND, ATTENTION)})
        (problem,) = citation_check.problems(claim)
        assert problem.kind == YEAR_DIFFERS and problem.paper_years == (2017,)
        assert citation_check.describe(problem) == (
            "names Vaswani (2020), and the cited paper by Vaswani is from 2017")

    def test_one_paper_that_matches_is_enough(self):
        review = {**ATTENTION, "title": "A review", "publication_year": 2021,
                  "authorships": [{"author": {"display_name": "Ada Lovelace"}}]}
        claim = _checked("Vaswani et al. (2017) introduced it.",
                         {DOI: (FOUND, review), ARXIV: (FOUND, ATTENTION)})
        assert citation_check.problems(claim) == []

    def test_a_link_never_opened_with_no_record(self):
        claim = _checked("It holds.", {DOI: (NONE, None)})
        (problem,) = citation_check.problems(claim)
        assert problem.kind == "unresolved"
        assert citation_check.describe(problem) == (
            f"{DOI} has no OpenAlex record, and the run never opened it")

    def test_a_link_the_run_read_is_known_to_exist(self):
        claim = _checked("It holds.", {DOI: (NONE, None)}, _corpus(DOI))
        assert claim.grounding_sources[0][KEY]["seen"] is True
        assert citation_check.problems(claim) == []

    def test_unchecked_is_no_problem(self):
        claim = _checked("Okonkwo et al. (2015) said it.", {DOI: (UNCHECKED, None)})
        assert citation_check.problems(claim) == []

    def test_no_paper_to_compare_is_no_problem(self):
        claim = _claim("Okonkwo et al. (2015) said it.", PAGE)
        citation_check.check([claim], _Lookup())
        assert citation_check.problems(claim) == []

    def test_a_claim_never_checked_has_none(self):
        assert citation_check.problems(_claim("Okonkwo et al. (2015).", ARXIV)) == []
        assert citation_check.problems({"id": "c1"}) == []

    def test_a_stored_claim_reads_the_same(self):
        claim = _checked("Okonkwo et al. (2015) introduced it.",
                         {ARXIV: (FOUND, ATTENTION), DOI: (NONE, None)})
        stored = json.loads(json.dumps(vars(claim)))
        assert citation_check.problems(stored) == citation_check.problems(claim)
        assert len(citation_check.problems(stored)) == 2


class TestCounting:

    def _run(self):
        bad = _checked("Okonkwo et al. (2015) introduced it.",
                       {ARXIV: (FOUND, ATTENTION)})
        bad.id = "c1"
        lost = _claim("It holds.", DOI, cid="c2")
        good = _claim("Vaswani et al. (2017) did.", ARXIV, cid="c3")
        skipped = _claim("It holds.", "https://doi.org/10.9999/z", cid="c4")
        citation_check.check([lost, good, skipped], _Lookup(
            {DOI: (NONE, None), ARXIV: (FOUND, ATTENTION)}))
        return [bad, lost, good, skipped]

    def test_the_tally(self):
        counted = citation_check.tally(self._run())
        assert counted.papers == 4
        assert counted.unchecked == 1
        assert counted.mismatched == ["c1"]
        assert counted.unresolved == 1
        assert counted.checked

    def test_the_trace_line(self):
        counted = citation_check.tally(self._run())
        assert citation_check.trace_line(counted) == (
            "Citation check: 4 paper source(s); 1 claim(s) name a paper their "
            "cited papers do not match (c1); 1 link(s) the run never opened "
            "have no OpenAlex record. 1 not checked.")
        why = _Lookup(failed_reason="HTTP 503")
        assert citation_check.trace_line(counted, why).endswith(
            "1 not checked: the lookup ended (HTTP 503).")

    def test_no_line_without_a_paper(self):
        assert citation_check.trace_line(citation_check.tally([_claim("x", PAGE)])) is None
        assert citation_check.trace_line(citation_check.tally([])) is None

    def test_a_stored_run_counts_the_same(self):
        live = self._run()
        stored = json.loads(json.dumps([vars(c) for c in live]))
        assert citation_check.tally(stored) == citation_check.tally(live)

    def test_what_is_not_a_claim_is_passed_over(self):
        assert citation_check.tally([None, 3, "c1"]).papers == 0

    def test_the_summary(self):
        one = citation_check.tally(self._run())
        clean = citation_check.tally([_checked("It holds.", {ARXIV: (FOUND, ATTENTION)})])
        unchecked = citation_check.tally([_checked("It holds.", {ARXIV: (UNCHECKED, None)})])
        nothing = citation_check.tally([])
        assert citation_check.summary([one, clean, unchecked, nothing]) == (
            "citation check: 1 of 2 run(s) with a claim naming a paper its cited "
            "papers do not match (1 claim(s) in all); never-opened links with no "
            "record: 1.")
        assert citation_check.summary([unchecked, nothing]) is None
        assert citation_check.summary([]) is None


# ---------------------------------------------------------------------------
# ---- Never shown to a model (CC2) -----------------------------------------
# ---------------------------------------------------------------------------

class TestForAModel:

    def test_the_same_dict_when_nothing_was_checked(self):
        claim = vars(_claim("It holds.", ARXIV))
        assert citation_check.for_a_model(claim) is claim
        assert citation_check.for_a_model({"id": "c1"}) == {"id": "c1"}

    def test_the_results_come_off_and_the_claim_is_left_alone(self):
        claim = _checked("Okonkwo et al. (2015) did.", {ARXIV: (FOUND, ATTENTION)},
                         None, ARXIV, PAGE)
        shown = citation_check.for_a_model(vars(claim))
        assert KEY not in json.dumps(shown)
        assert KEY in claim.grounding_sources[0]
        assert shown["grounding_sources"][1] == claim.grounding_sources[1]

    def test_final_synthesis_is_not_shown_them(self):
        from core.reasoning import orchestrator
        run = PipelineRun(user_query="q", claims=[
            _checked("Okonkwo et al. (2015) did.", {ARXIV: (FOUND, ATTENTION)})])
        assert KEY not in orchestrator._synthesis_input(run)
        unchecked = PipelineRun(user_query="q", claims=[_claim("Okonkwo et al. (2015) did.", ARXIV)])
        assert json.dumps([vars(c) for c in unchecked.claims]) in \
            orchestrator._synthesis_input(unchecked)


# ---------------------------------------------------------------------------
# ---- The lookup it uses (CC3, CC4, CC5) -----------------------------------
# ---------------------------------------------------------------------------

class TestTheLookup:

    def test_the_request_asks_for_the_title_and_the_year(self):
        assert {"title", "publication_year", "authorships"} <= set(
            scholar._WORK_SELECT.split(","))

    def test_a_record(self, openalex):
        openalex.answer("2005.14165", (200, {}, GPT3))
        state, work = ScholarLookup(enabled=True).record(
            "https://arxiv.org/abs/2005.14165")
        assert state == FOUND and work["id"] == GPT3["id"]

    def test_a_404_is_none(self, openalex):
        openalex.answer("10.1234/paper", _not_found())
        lookup = ScholarLookup(enabled=True)
        assert lookup.record(DOI) == (NONE, None)
        assert lookup.record(DOI) == (NONE, None)
        assert len(openalex.sent) == 1

    @pytest.mark.parametrize("status", [400, 422])
    def test_any_other_answer_is_unchecked(self, openalex, status):
        openalex.answer("10.1234/paper", (status, {}, {"error": "bad"}))
        assert ScholarLookup(enabled=True).record(DOI) == (UNCHECKED, None)

    def test_an_ended_lookup_is_unchecked(self, openalex):
        openalex.answer("10.1234/paper", (403, {}, {"error": "no"}))
        lookup = ScholarLookup(enabled=True)
        assert lookup.record(DOI) == (UNCHECKED, None)
        assert lookup.failed_reason

    def test_off_it_asks_nothing(self, openalex):
        assert ScholarLookup(enabled=False).record(DOI) == (UNCHECKED, None)
        assert openalex.sent == []

    def test_not_a_paper_is_unchecked_and_asks_nothing(self, openalex):
        assert ScholarLookup(enabled=True).record(PAGE) == (UNCHECKED, None)
        assert openalex.sent == []

    def test_a_paper_authority_scoring_asked_for_is_not_asked_again(self, openalex):
        openalex.answer("2005.14165", (200, {}, GPT3))
        lookup = ScholarLookup(enabled=True)
        lookup.work("https://arxiv.org/abs/2005.14165")
        lookup.record("https://arxiv.org/abs/2005.14165")
        assert len(openalex.sent) == 1

    def test_it_sends_the_identifier_and_nothing_of_the_claim(self, openalex):
        openalex.answer("2005.14165", (200, {}, GPT3))
        claim = _claim("Okonkwo et al. (2015) proved a secret thing.",
                       "https://arxiv.org/abs/2005.14165")
        citation_check.check([claim], ScholarLookup(enabled=True))
        ((url, params, _),) = openalex.sent
        assert url.endswith("works/doi:10.48550/arxiv.2005.14165")
        sent = url + json.dumps(params)
        assert "Okonkwo" not in sent and "secret" not in sent


# ---------------------------------------------------------------------------
# ---- In the pipeline, the draft and the study results (CC2, CC7) ----------
# ---------------------------------------------------------------------------

class _Fetch:
    """OpenAlex for the whole pipeline: the paper, and empty cohorts and
    author lists for authority scoring."""

    def __init__(self, work):
        self.work = work
        self.requests = []

    def __call__(self, path, params):
        self.requests.append(path)
        if path.startswith("works/doi:"):
            return self.work
        if path == "works":
            return {"meta": {"count": 0}}
        return {"results": []}


def _payloads(text):
    from tests.test_wanted_sources import _grounding, _one_claim_payloads
    payloads = _one_claim_payloads()
    payloads["Pass 1"] = text
    payloads["Pass 2"] = json.dumps([{"id": "C1", "text": text, "type": "factual",
                                      "entities": ["X"], "source_span": text}])
    payloads["Pass 3a"] = [_grounding("C1", ARXIV)]
    return payloads


class TestInThePipeline:

    def _run(self, mocker, out, enabled, text="Okonkwo et al. (2015) introduced X."):
        from core.reasoning import orchestrator
        from tests.test_wanted_sources import _go, _Passes
        fetch = _Fetch(ATTENTION)
        mocker.patch.object(orchestrator, "ScholarLookup",
                            lambda **kw: ScholarLookup(enabled=enabled, fetch=fetch, **kw))
        passes = _Passes(_payloads(text))
        return _go(mocker, passes), passes, fetch

    @pytest.fixture
    def out(self, tmp_path, monkeypatch):
        monkeypatch.setattr(config, "OUTPUT_DIR", str(tmp_path))
        return tmp_path

    def test_a_misnamed_paper_is_flagged_and_traced(self, mocker, out):
        run, _, fetch = self._run(mocker, out, enabled=True)
        source = run.claim_by_id("C1").grounding_sources[0]
        assert source[KEY]["named"] == [
            {"name": "Okonkwo", "year": 2015, "result": NOT_AN_AUTHOR}]
        assert any(line.startswith("Citation check: 1 paper source(s); 1 claim(s)")
                   for line in run.trace)
        assert fetch.requests.count("works/doi:10.48550/arxiv.1706.03762") == 1, (
            "the check reads authority scoring's request, not one of its own")

    def test_no_pass_is_shown_it_and_no_score_moves(self, mocker, out):
        flagged, passes, _ = self._run(mocker, out, enabled=True)
        assert all(KEY not in json.dumps(call["input"], default=str)
                   for call in passes.calls)
        plain, _, _ = self._run(mocker, out, enabled=True,
                                text="Vaswani et al. (2017) introduced X.")
        a, b = flagged.claim_by_id("C1"), plain.claim_by_id("C1")
        assert (a.confidence_tier, a.grounding_status, a.score_breakdown) == \
               (b.confidence_tier, b.grounding_status, b.score_breakdown)

    def test_off_nothing_is_written(self, mocker, out):
        run, _, fetch = self._run(mocker, out, enabled=False)
        assert KEY not in run.claim_by_id("C1").grounding_sources[0]
        assert not any(line.startswith("Citation check") for line in run.trace)
        assert fetch.requests == []

    def test_the_annotated_draft_says_it(self, mocker, out):
        run, _, _ = self._run(mocker, out, enabled=True)
        draft = annotated_draft.render(run)
        assert ("    - citation check: names Okonkwo (2015), and no cited paper "
                "has an author named Okonkwo") in draft
        plain, _, _ = self._run(mocker, out, enabled=True,
                                text="Vaswani et al. (2017) introduced X.")
        assert "citation check" not in annotated_draft.render(plain)

    def test_claims_json_carries_it(self, mocker, out):
        from core.reasoning import output_writer
        run, _, _ = self._run(mocker, out, enabled=True)
        folder = output_writer.write_run_artifacts(run)
        with open(f"{folder}/02_claims.json", encoding="utf-8") as handle:
            (claim,) = json.load(handle)
        assert claim["grounding_sources"][0][KEY]["record"] == FOUND


class TestInTheStudyResults:

    def _stored(self, text, answers):
        claim = _checked(text, answers)
        return {"claims": [json.loads(json.dumps(vars(claim)))]}

    def test_one_line_under_the_pipeline_arm(self, tmp_path, store):  # noqa: F811
        st = _study(tmp_path, store, {
            "a": self._stored("Okonkwo et al. (2015) did.", {ARXIV: (FOUND, ATTENTION)}),
            "b": self._stored("Vaswani et al. (2017) did.", {ARXIV: (FOUND, ATTENTION)}),
            "c": self._stored("It holds.", {DOI: (NONE, None)})})
        report = study_grading.results(st)
        assert ("    citation check: 1 of 3 run(s) with a claim naming a paper its "
                "cited papers do not match (1 claim(s) in all); never-opened links "
                "with no record: 1.") in _arm_block(report, study.PIPELINE)
        assert not any("citation check" in line
                       for line in _arm_block(report, study.AGENT))

    def test_no_line_when_no_run_was_checked(self, tmp_path, store):  # noqa: F811
        st = _study(tmp_path, store, {"a": {"claims": [vars(_claim("x", ARXIV))]}})
        assert "citation check" not in study_grading.results(st)

    def test_a_record_with_no_claims_list_counts_nothing(self, tmp_path, store):  # noqa: F811
        st = _study(tmp_path, store, {"a": {"claims": None}})
        assert "citation check" not in study_grading.results(st)


def test_the_module_says_what_it_exports():
    assert sorted(citation_check.__all__) == sorted(
        name for name in vars(citation_check)
        if not name.startswith("_") and name not in {
            "annotations", "dataclass", "field", "re", "unicodedata",
            "workspace_evidence", "doi_for"})
