"""
tests/test_lineage.py

ROADMAP_v3 §112 (LG2, LG3, LG5-LG9, batch 351; LG11, LG13 and LG14, batch
355; LG15, batch 356; LG16-LG19, batch 357): the lineage of the papers a
research run read -- seeds, the one order for a list of works, what the
field cites beyond the seeds, whether the seeds are one literature or
several and the work one hangs on, the lines of work around them, the stage
after Pass 1, its record in the resume point, lineage.json and the report's
sections. How works are grouped is test_citation_groups.py's.

NOTHING HERE TOUCHES THE NETWORK. The stage is driven through the REAL
`ScholarLookup` with its transport replaced by `_World`, a scripted
OpenAlex that answers by path and filter, so `_get`'s cache and its 404
rule are the shipped ones. The status rules themselves are driven through
real httpx in test_scholar.py (TestTheLists).

Every work, title and identifier is invented.
"""

import json
import logging
import os
from uuid import uuid4

import pytest

import config
from core.reasoning import lineage, resume, scholar
from core.reasoning.base import PipelineRun
from core.reasoning.scholar import ScholarLookup
from core.reasoning.source_corpus import SourceCorpus

YEAR = 2026


def _w(n):
    return f"https://openalex.org/W{n}"


def _work(n, cites=0, year=2020, pct=None, title=None, refs=None, doi=None,
          **extra):
    work = {"id": _w(n), "display_name": title or f"Work {n}",
            "publication_year": year, "cited_by_count": cites,
            "type": "article", "is_retracted": False,
            "primary_location": {"source": {"display_name": "A Journal"}},
            "citation_normalized_percentile": (
                None if pct is None else {"value": pct})}
    if doi:
        work["doi"] = f"https://doi.org/{doi}"
    if refs is not None:
        work["referenced_works"] = [_w(r) for r in refs]
    work.update(extra)
    return work


class _World:
    """OpenAlex as a table. `works` by short id; `dois` maps a DOI to a
    short id; `citers` maps a short id to the short ids citing it, most
    cited first, as OpenAlex sorts them. Records every request."""

    def __init__(self, works, dois, citers, budget_after=None, refuse=()):
        self.works = {scholar.openalex_id(w["id"]): w for w in works}
        self.dois = dois
        self.citers = citers
        self.sent = []
        self.budget_after = budget_after
        self.refuse = refuse    # a filter holding one of these is HTTP 400

    def __call__(self, path, params):
        self.sent.append((path, dict(params)))
        if self.budget_after is not None and len(self.sent) > self.budget_after:
            raise scholar.OpenAlexStatus(429, path, reason=scholar.DAILY_BUDGET)
        if path.startswith("works/doi:"):
            key = self.dois.get(path[len("works/doi:"):])
            if key is None:
                raise scholar.OpenAlexStatus(404, path)
            return self.works[key]
        if path.startswith("works/W"):
            key = path[len("works/"):]
            if key not in self.works:
                raise scholar.OpenAlexStatus(404, path)
            return self.works[key]
        assert path == "works", path
        filters = params["filter"]
        if any(part in filters for part in self.refuse):
            raise scholar.OpenAlexStatus(400, path)
        if filters.startswith("cites:"):
            ids = self.citers.get(filters[len("cites:"):], [])
            rows = [self.works[i] for i in ids]
            return {"meta": {"count": len(rows) + 1000}, "results": rows}
        assert filters.startswith("openalex_id:"), filters
        ids = filters[len("openalex_id:"):].split("|")
        assert len(ids) <= scholar.OR_LIMIT
        # Only the fields asked for, as OpenAlex answers.
        asked = params["select"].split(",")
        rows = [{field: self.works[key][field] for field in asked
                 if field in self.works[key]} for key in ids if key in self.works]
        return {"meta": {"count": len(rows)}, "results": rows}

    def lists(self):
        return [p for p in self.sent if p[0] == "works"]


def _world(**kwargs):
    """Three seeds: W1 (most cited), W2 (an arXiv preprint) and W3. W1's
    citers W21-W24, W2's W22 and W25. The citers cite W31 four times and
    W32 three, and the seeds' own references W11-W13 and W1 itself."""
    works = [
        _work(1, cites=500, refs=[11, 12], doi="10.1111/a"),
        _work(2, cites=50, refs=[12, 13]),
        _work(3, cites=5, refs=[], doi="10.1111/c"),
        _work(11, cites=900, year=2000, pct=0.99),
        _work(12, cites=40, year=2010),
        _work(13, cites=3, year=2019),
        _work(21, cites=1000, year=2010, pct=0.9, refs=[31, 32, 11]),
        _work(22, cites=100, year=2020, refs=[31, 32]),
        _work(23, cites=30, year=2015, pct=0.5, refs=[31, 1]),
        _work(24, cites=10, year=2024, refs=[32]),
        _work(25, cites=40, year=2022, pct=0.7, refs=[31, 13]),
        _work(31, cites=7000, year=1995, pct=1.0, title="A field's landmark"),
        _work(32, cites=300, year=2007),
    ]
    dois = {"10.1111/a": "W1", "10.48550/arxiv.2005.14165": "W2", "10.1111/c": "W3"}
    citers = {"W1": ["W21", "W22", "W23", "W24"], "W2": ["W22", "W25"], "W3": []}
    return _World(works, dois, citers, **kwargs)


def _lookup(world):
    return ScholarLookup(enabled=True, fetch=world)


CANDIDATES = [{"doi": "10.1111/a", "url": "https://doi.org/10.1111/a", "from": "read"},
              {"doi": "10.48550/arxiv.2005.14165", "url": None, "from": "cited"},
              {"doi": "10.1111/c", "url": None, "from": "question"}]


def _build(world, candidates=CANDIDATES, **caps):
    caps = {"max_seeds": 10, "citers_per_seed": 20, "field_limit": 15,
            "field_min_citers": 3, "group_min_share": 0.02,
            "group_min_works": 5, "nearby_groups": 12, **caps}
    return lineage.build(_lookup(world), candidates, year=YEAR, **caps)


# ---------------------------------------------------------------------------
# ---- Seeds (LG5) -----------------------------------------------------------
# ---------------------------------------------------------------------------

class TestTheSeeds:

    def _corpus(self):
        corpus = SourceCorpus()
        corpus.add("fetch_url", {"url": "https://doi.org/10.1111/a",
                                 "content": "The paper's text. " * 5})
        corpus.add("fetch_url", {"url": "https://example.org/blog",
                                 "content": "A post with no DOI. " * 5})
        corpus.add("arxiv_search", {"results": [{
            "title": "Uncited", "summary": "An abstract. " * 3,
            "arxiv_id": "2101.00001"}]})
        return corpus

    def test_full_reads_then_citations_then_the_question(self):
        found = lineage.seed_candidates(
            self._corpus(), "Is 10.1111/q right?",
            ["As arXiv:2005.14165v2 and <https://doi.org/10.1111/a> show, and "
             "https://arxiv.org/abs/1706.03762 too."])
        assert [(c["doi"], c["from"]) for c in found] == [
            ("10.1111/a", lineage.FROM_READ),
            ("10.48550/arxiv.1706.03762", lineage.FROM_CITED),
            ("10.48550/arxiv.2005.14165", lineage.FROM_CITED),
            ("10.1111/q", lineage.FROM_QUESTION)]
        assert found[0]["url"] == "https://doi.org/10.1111/a"

    def test_an_old_style_arxiv_id_in_text_is_a_seed(self):
        found = lineage.seed_candidates(
            self._corpus(), "", ["See arXiv:hep-th/9901001v2 for the proof."])
        assert "10.48550/arxiv.hep-th/9901001" in [c["doi"] for c in found]

    def test_an_abstract_nobody_cited_is_not_a_seed(self):
        dois = [c["doi"] for c in lineage.seed_candidates(self._corpus())]
        assert dois == ["10.1111/a"]
        assert "10.48550/arxiv.2101.00001" not in dois

    def test_nothing_to_find(self):
        assert lineage.seed_candidates(SourceCorpus(), "", [None, ""]) == []


# ---------------------------------------------------------------------------
# ---- The order (LG8) -------------------------------------------------------
# ---------------------------------------------------------------------------

class TestTheOrder:

    def test_openalex_percentile_where_there_is_one_pool_rank_otherwise(self):
        works = [_work(21, cites=1000, year=2010, pct=0.9),
                 _work(22, cites=100, year=2020),
                 _work(23, cites=30, year=2015, pct=0.5),
                 _work(24, cites=10, year=2024)]
        scores = lineage.standings(works, YEAR)
        assert scores["W21"] == (0.9, lineage.BASIS_OPENALEX)
        assert scores["W23"] == (0.5, lineage.BASIS_OPENALEX)
        # W22: 100/7 a year is above W23's 30/12 and W24's 10/3, of three others.
        assert scores["W22"] == (pytest.approx(2 / 3), lineage.BASIS_POOL)
        assert scores["W24"] == (pytest.approx(1 / 3), lineage.BASIS_POOL)
        assert [w["id"] for w, _, _ in lineage.ranked(works, YEAR)] == [
            _w(21), _w(22), _w(23), _w(24)]

    def test_ties_count_half_and_a_list_of_one_says_nothing(self):
        same = [_work(1, cites=10, year=2020), _work(2, cites=10, year=2020)]
        assert lineage.standings(same, YEAR)["W1"] == (0.5, lineage.BASIS_POOL)
        assert lineage.standings(same[:1], YEAR)["W1"] == (0.5, lineage.BASIS_POOL)

    @pytest.mark.parametrize("held", [
        {"value": float("nan")}, {"value": True}, {"value": 1.5},
        {"value": "0.9"}, "0.9", None])
    def test_a_percentile_that_is_not_one_is_not_used(self, held):
        work = _work(1, cites=5)
        work["citation_normalized_percentile"] = held
        assert lineage.standings([work], YEAR)["W1"][1] == lineage.BASIS_POOL

    def test_ties_on_standing_go_to_the_count_then_the_id(self):
        works = [_work(3, cites=1, pct=0.5), _work(5, cites=9, pct=0.5),
                 _work(4, cites=9, pct=0.5)]
        assert [w["id"] for w, _, _ in lineage.ranked(works, YEAR)] == [
            _w(4), _w(5), _w(3)]

    def test_a_row_without_an_id_is_left_out(self):
        assert lineage.ranked([{"id": "nonsense"}, "x", _work(1)], YEAR)[0][0]["id"] == _w(1)
        assert len(lineage.ranked([{"id": "nonsense"}, "x", _work(1)], YEAR)) == 1


class TestWhatTheFieldCites:

    def test_counted_once_per_citer_seeds_and_their_references_left_out(self):
        refs = {"W21": {"W31", "W32", "W11"}, "W22": {"W31", "W32"},
                "W23": {"W31", "W1"}, "W25": {"W31", "W13"}}
        assert lineage.field_works(refs, {"W1", "W11", "W13"}, 2, 15) == [
            ("W31", 4), ("W32", 2)]
        assert lineage.field_works(refs, {"W1", "W11", "W13"}, 3, 15) == [("W31", 4)]
        assert lineage.field_works(refs, set(), 1, 2) == [("W31", 4), ("W32", 2)]

    def test_a_tie_is_broken_by_id(self):
        refs = {"W1": {"W9", "W8"}, "W2": {"W9", "W8"}}
        assert lineage.field_works(refs, (), 2, 1) == [("W8", 2)]


# ---------------------------------------------------------------------------
# ---- A row: third-party text, bounded -----------------------------------------
# ---------------------------------------------------------------------------

class TestARow:

    def test_the_fields_kept(self):
        row = lineage.row(_work(7, cites=12, year=2001, doi="10.9/z"), 0.25,
                          lineage.BASIS_POOL)
        assert row == {"id": "W7", "doi": "10.9/z", "title": "Work 7",
                       "year": 2001, "venue": "A Journal", "type": "article",
                       "cited_by_count": 12, "retracted": False,
                       "standing": 0.25, "basis": lineage.BASIS_POOL}
        assert lineage.link(row) == "https://doi.org/10.9/z"
        assert lineage.link({**row, "doi": None}) == "https://openalex.org/W7"

    def test_a_long_title_is_cut_and_says_so(self):
        row = lineage.row(_work(7, title="x" * 400))
        assert len(row["title"]) == lineage.MAX_TITLE_CHARS + 3
        assert row["title_cut"] is True

    def test_control_and_format_characters_go(self):
        row = lineage.row(_work(7, title="A\u202etitle\u200b\x1b[2J  on\ntwo"))
        assert row["title"] == "Atitle[2J on two"

    def test_a_credential_is_redacted_before_the_cut_and_said_once(self, caplog):
        from tools.builtin._net_common import ThirdPartyText
        token = "ghp_" + "a1B2c3D4e5F6g7H8i9J0k1L2m3N4o5P6q7R8"
        third = ThirdPartyText("lineage")
        with caplog.at_level(logging.WARNING):
            row = lineage.row(_work(7, title=f"Leaked {token}"), third=third)
            lineage.row(_work(8, title=f"Again {token}"), third=third)
            third.report()
        assert token not in row["title"]
        warnings = [r for r in caplog.records if "Output policy altered" in r.message]
        assert len(warnings) == 1

    def test_wrong_types_are_absent_values(self):
        row = lineage.row({"id": _w(7), "display_name": 5, "publication_year": True,
                           "cited_by_count": "9", "primary_location": [],
                           "type": None, "is_retracted": "yes"})
        assert row["title"] is None and row["year"] is None
        assert row["cited_by_count"] is None and row["venue"] is None
        assert row["retracted"] is False


# ---------------------------------------------------------------------------
# ---- The stage (LG2 in part, LG9) ---------------------------------------------
# ---------------------------------------------------------------------------

class TestTheStage:

    def test_the_whole_record(self):
        world = _world()
        record = _build(world)
        assert record["status"] == lineage.COMPLETE
        assert [s["id"] for s in record["seeds"]] == ["W1", "W2", "W3"]
        first = record["seeds"][0]
        assert first["from"] == "read" and first["url"] == "https://doi.org/10.1111/a"
        # W21 0.9 (OpenAlex), W22 2/3 (pool), W23 0.5 (OpenAlex), W24 1/3.
        assert first["citers"] == ["W21", "W22", "W23", "W24"]
        assert first["citers_total"] == 1004 and first["citers_ranked"] == 4
        # W11 has a percentile, 0.99; W12 is ranked against it in the pool.
        assert first["references"] == ["W11", "W12"]
        # Five citers read; W31 is cited by four, W32 by three (W21, W22,
        # W24); W11, W13 and W1 are the seeds' own, and left out.
        assert record["citers_read"] == 5
        assert record["field"] == [{"id": "W31", "citers": 4},
                                   {"id": "W32", "citers": 3}]
        assert record["works"]["W31"]["title"] == "A field's landmark"
        assert record["works"]["W22"]["basis"] == lineage.BASIS_POOL
        assert record["requests"] == len(world.sent)

    def test_the_requests_it_spends(self):
        """Three seeds by DOI (free), one citer list each, one request for
        the references, one for the citers' references, one to name the
        field's works: three free lookups and six list requests."""
        world = _world()
        _build(world)
        assert len(world.sent) - len(world.lists()) == 3
        assert len(world.lists()) == 6

    def test_the_most_cited_seeds_are_kept(self):
        record = _build(_world(), max_seeds=2)
        assert [s["id"] for s in record["seeds"]] == ["W1", "W2"]

    def test_the_most_cited_whatever_order_they_came_in(self):
        record = _build(_world(), candidates=list(reversed(CANDIDATES)),
                        max_seeds=2)
        assert [s["id"] for s in record["seeds"]] == ["W1", "W2"]

    def test_the_seeds_own_references_are_never_listed(self):
        """W11 and W13 are cited by one kept citer each, and the seeds cite
        them: at a floor of one they are still not the field's news."""
        record = _build(_world(), field_min_citers=1)
        assert record["field"] == [{"id": "W31", "citers": 4},
                                   {"id": "W32", "citers": 3}]

    def test_the_best_citers_are_kept_and_only_theirs_are_read(self):
        record = _build(_world(), citers_per_seed=3)
        assert record["seeds"][0]["citers"] == ["W21", "W22", "W23"]
        # W24 dropped, so W32 is cited by two (W21, W22) and misses the floor.
        assert record["field"] == [{"id": "W31", "citers": 4}]

    def test_the_field_list_is_capped(self):
        record = _build(_world(), field_limit=1, field_min_citers=1)
        assert record["field"] == [{"id": "W31", "citers": 4}]

    def test_one_work_named_twice_is_one_seed(self):
        twice = CANDIDATES[:1] + [{"doi": "10.1111/a", "url": "https://x.example/a",
                                   "from": "read"}]
        record = _build(_world(), candidates=twice)
        assert [s["id"] for s in record["seeds"]] == ["W1"]

    def test_no_seed_openalex_knows(self):
        world = _world()
        record = _build(world, candidates=[{"doi": "10.9/unknown", "url": None,
                                            "from": "cited"}])
        assert record["status"] == lineage.NO_SEEDS
        assert record["seeds"] == [] and record["field"] == []
        assert lineage.trace_line(record) == (
            "Lineage: skipped -- OpenAlex has no record of the 1 paper the run "
            "read or cited.")
        assert lineage.section(record) == ""

    def test_no_candidates_at_all(self):
        world = _world()
        record = _build(world, candidates=[])
        assert world.sent == []
        assert "has a DOI or an arXiv id" in lineage.trace_line(record)

    def test_a_spent_budget_keeps_what_was_had(self):
        world = _world(budget_after=4)
        record = _build(world)
        assert record["status"] == lineage.STOPPED
        assert "daily budget is spent" in record["stopped"]
        assert [s["id"] for s in record["seeds"]] == ["W1", "W2", "W3"]
        assert record["seeds"][0]["citers"] == ["W21", "W22", "W23", "W24"]
        assert record["field"] == []
        assert "stopped answering part way" in lineage.trace_line(record)


# ---------------------------------------------------------------------------
# ---- One literature or several (LG11) -----------------------------------------
# ---------------------------------------------------------------------------

def _set(*parts):
    """{"W<n>"} of ints and ranges."""
    return {f"W{n}" for part in parts
            for n in ([part] if isinstance(part, int) else part)}


def _read(around, share=0.02, works=5, unanswered=()):
    return lineage.literatures(around, share, works, unanswered)


class TestTheGroups:

    def test_a_link_takes_both_the_count_and_the_share(self):
        # 5 of 250 is exactly both floors; one work fewer, or one more
        # around the smaller paper, misses one of them.
        a = _set(range(1000, 1250))
        assert len(_read({"W1": a, "W2": _set(range(1245, 1600))})["groups"]) == 1
        assert len(_read({"W1": a, "W2": _set(range(1246, 1600))})["groups"]) == 2
        assert len(_read({"W1": a | {"W1"},
                          "W2": _set(range(1245, 1600))})["groups"]) == 2

    def test_the_share_is_of_the_smaller_paper(self):
        small, large = _set(range(100)), _set(range(90, 5000))
        held = _read({"W1": large, "W2": small})
        assert held["pairs"] == [{"a": "W1", "b": "W2", "shared": 10,
                                  "share": 0.1, "linked": True}]
        assert held["groups"] == [["W1", "W2"]]

    def test_links_chain(self):
        """W1 and W3 share nothing; W2 overlaps both, so all are one."""
        held = _read({"W1": _set(range(100)), "W3": _set(range(200, 300)),
                      "W2": _set(range(90, 210))})
        assert held["groups"] == [["W1", "W3", "W2"]]
        assert held["between"] == []

    def test_the_largest_group_is_first_then_the_seeds_own_order(self):
        held = _read({"W1": _set(range(60)), "W2": _set(range(100, 160)),
                      "W3": _set(range(200, 260)), "W4": _set(range(200, 270))})
        assert held["groups"] == [["W3", "W4"], ["W1"], ["W2"]]

    def test_too_little_around_a_paper_is_not_standing_apart(self):
        held = _read({"W4": _set(range(10)), "W1": _set(range(100)),
                      "W2": _set(range(200, 249)), "W3": _set(range(300, 350))})
        # W4 is small and first, and linked: being linked is what counts.
        assert held["groups"] == [["W4", "W1"], ["W3"]]
        assert held["not_placed"] == ["W2"]
        assert held["surroundings"] == {"W4": 10, "W1": 100, "W2": 49, "W3": 50}

    def test_a_paper_nobody_answered_for_is_not_standing_apart(self):
        around = {"W1": _set(range(100)), "W2": _set(range(200, 300))}
        assert _read(around)["groups"] == [["W1"], ["W2"]]
        held = _read(around, unanswered={"W2"})
        assert held["groups"] == [["W1"]] and held["not_placed"] == ["W2"]

    def test_what_lies_between_groups(self):
        """Near the most groups first, then the most papers, then by id;
        a paper that was not placed brings nothing."""
        held = _read({"W1": _set(range(100), 901, 902, 903),
                      "W2": _set(range(100), 902),
                      "W6": _set(range(100), 902),
                      "W3": _set(range(200, 300), 901, 902, 903),
                      "W4": _set(range(300, 400), 903),
                      "W5": _set(range(500, 510), 50)})
        assert held["groups"] == [["W1", "W2", "W6"], ["W3"], ["W4"]]
        assert held["not_placed"] == ["W5"]
        assert held["between"] == [
            {"id": "W903", "groups": [1, 2, 3], "papers": 3},
            {"id": "W902", "groups": [1, 2], "papers": 4},
            {"id": "W901", "groups": [1, 2], "papers": 2}]

    def test_the_list_between_is_capped(self):
        shared = range(900, 900 + lineage.MAX_BETWEEN + 2)
        held = _read({"W1": _set(range(100), shared),
                      "W2": _set(range(200, 300), shared)}, works=50)
        assert len(held["groups"]) == 2
        assert [e["id"] for e in held["between"]] == [
            f"W{n}" for n in shared][:lineage.MAX_BETWEEN]


def _two_fields(**kwargs):
    """W1 and W2 in one field, W3 in another. W150 and W151 are cited by
    all three citers, W300 by one of each field: three works between the
    fields, under the five a link takes. W150 is read most a year, then
    W151, then W300."""
    works = [
        _work(1, cites=50, refs=range(100, 130), doi="10.1111/a"),
        _work(2, cites=40, refs=range(100, 130)),
        _work(3, cites=30, refs=range(200, 230), doi="10.1111/c"),
        _work(21, cites=9, refs=[*range(100, 160), 300]),
        _work(22, cites=9, refs=range(100, 160)),
        _work(23, cites=9, refs=[*range(200, 260), 150, 151, 300]),
        *[_work(n, cites=5) for n in [*range(100, 130), *range(200, 230)]],
        _work(150, cites=900), _work(151, cites=90),
        _work(300, cites=9, title="A bridge")]
    dois = {"10.1111/a": "W1", "10.48550/arxiv.2005.14165": "W2", "10.1111/c": "W3"}
    return _World(works, dois, {"W1": ["W21"], "W2": ["W22"], "W3": ["W23"]},
                  **kwargs)


class TestTheComparison:

    def test_two_fields(self):
        held = _build(_two_fields())["literatures"]
        assert held["status"] == lineage.COMPARED and held["reason"] is None
        assert held["groups"] == [["W1", "W2"], ["W3"]]
        assert held["not_placed"] == []
        assert held["between"] == [
            {"id": "W150", "groups": [1, 2], "papers": 3},
            {"id": "W151", "groups": [1, 2], "papers": 3},
            {"id": "W300", "groups": [1, 2], "papers": 2}]
        # The paper, its citer, the 60 works they cite, and W300; W3's
        # citer also cites W150 and W151.
        assert held["surroundings"] == {"W1": 63, "W2": 62, "W3": 65}

    def test_the_thresholds_are_the_ones_given(self):
        assert len(_build(_two_fields(), group_min_works=2)
                   ["literatures"]["groups"]) == 1
        assert len(_build(_two_fields(), group_min_works=2, group_min_share=0.05)
                   ["literatures"]["groups"]) == 2

    def test_a_work_between_groups_is_named_in_the_field_request(self):
        world = _two_fields()
        record = _build(world)
        assert record["works"]["W300"]["title"] == "A bridge"
        naming = [p["filter"] for _, p in world.lists()][-1]
        assert naming == "openalex_id:W150|W151|W300"
        # Three lookups, three citer lists, the references, the citers'
        # references, and that one.
        assert len(world.sent) == 9

    def test_naming_it_moves_no_standing_in_the_field_list(self):
        works = _build(_two_fields())["works"]
        assert [works[w]["standing"] for w in ("W150", "W151")] == [1.0, 0.0]
        assert "standing" not in works["W300"]

    def test_a_stopped_lookup_compares_nothing(self):
        """Without the citers' references half of the measured topics came
        apart, so a missing answer must not read as a separate literature."""
        record = _build(_two_fields(budget_after=7))
        held = record["literatures"]
        assert held["status"] == lineage.NOT_COMPARED and held["groups"] == []
        assert "daily budget is spent" in held["reason"]
        assert "hardly overlap" not in lineage.trace_line(record)
        text = lineage.section(record)
        assert text.startswith(lineage.LITERATURE_HEADING)
        assert "Not compared: OpenAlex stopped answering part way" in text

    def test_a_budget_spent_on_the_names_leaves_the_comparison(self):
        record = _build(_two_fields(budget_after=8))
        assert record["status"] == lineage.STOPPED
        assert record["literatures"]["status"] == lineage.COMPARED
        assert record["literatures"]["groups"] == [["W1", "W2"], ["W3"]]
        assert "OpenAlex work W300" in lineage.section(record)

    @pytest.mark.parametrize("refused", ["cites:W3", "W23"])
    def test_a_paper_whose_citers_went_unanswered_is_not_placed(self, refused):
        """An HTTP 400 is about one request and ends nothing, so the rest
        is still compared: the citer list, or what the citers cite."""
        world = _two_fields(refuse=[refused])
        works = world.works["W3"]
        works["referenced_works"] = [_w(n) for n in range(200, 260)]
        record = _build(world)
        assert record["status"] == lineage.COMPLETE
        held = record["literatures"]
        assert held["surroundings"]["W3"] >= lineage.MIN_SURROUNDINGS
        assert "W3" in held["not_placed"]

    def test_one_paper_has_nothing_to_be_compared_with(self):
        record = _build(_two_fields(), candidates=CANDIDATES[:1])
        assert record["literatures"]["status"] == lineage.ONE_PAPER
        assert "nothing to compare it with" in lineage.section(record)

    def test_no_seed_no_comparison(self):
        record = _build(_two_fields(), candidates=[])
        assert record["literatures"] is None
        assert lineage.section(record) == ""


def _seed(n, *refs, citers=()):
    return {"id": f"W{n}", "references": sorted(_set(*refs)),
            "citers": [f"W{c}" for c in citers], "citers_total": len(citers)}


#: Two subjects of two papers each, which share nothing.
LEFT, RIGHT = range(100, 160), range(200, 260)
#: What a work citing both subjects brings to a paper it cites.
BOTH = [*range(100, 110), *range(200, 210)]


def _hold(seeds, citer_refs=None, groups=None):
    """The bridges among `seeds`, all in one group unless told otherwise."""
    refs = {f"W{key}": _set(value) for key, value in (citer_refs or {}).items()}
    around = {s["id"]: lineage.surroundings(s, refs) for s in seeds}
    found = lineage.literatures(around, 0.02, 5)["groups"]
    assert groups or len(found) == 1, found
    return lineage.bridges(seeds, refs, found, 0.02, 5)


class TestTheWorkAGroupHangsOn:
    """LG15. A live run on fish oil and Raynaud's was one group only through
    the paper that first joined the two."""

    def test_a_work_citing_both_sides(self):
        assert _hold([_seed(1, LEFT, citers=[50]), _seed(3, RIGHT, citers=[50]),
                      _seed(2, LEFT), _seed(4, RIGHT)], {50: BOTH}) == [
            {"id": "W50", "group": 1, "sides": [["W1", "W2"], ["W3", "W4"]],
             "alone": []}]

    def test_one_of_the_runs_own_papers(self):
        assert _hold([_seed(1, LEFT), _seed(2, LEFT), _seed(5, BOTH),
                      _seed(3, RIGHT), _seed(4, RIGHT)]) == [
            {"id": "W5", "group": 1, "sides": [["W1", "W2"], ["W3", "W4"]],
             "alone": []}]

    def test_an_own_paper_is_taken_away_as_a_citer_too(self):
        """W5 cites W1, so what it cites is around W1 as well."""
        held = _hold([_seed(1, LEFT, citers=[5]), _seed(2, LEFT), _seed(5, BOTH),
                      _seed(3, RIGHT), _seed(4, RIGHT)], {5: BOTH})
        assert [b["id"] for b in held] == ["W5"]

    def test_two_works_that_join_the_sides_are_no_bridge(self):
        """Either is enough, so the group hangs on neither."""
        assert _hold([_seed(1, LEFT, citers=[50, 51]), _seed(2, LEFT),
                      _seed(3, RIGHT), _seed(4, RIGHT)],
                     {50: BOTH, 51: BOTH}) == []

    def test_one_paper_cut_loose_is_not_a_side(self):
        assert _hold([_seed(1, LEFT, citers=[50]), _seed(2, LEFT),
                      _seed(3, LEFT), _seed(4, RIGHT)], {50: BOTH}) == []

    def test_a_paper_then_linked_to_nothing_is_said(self):
        held = _hold([_seed(1, LEFT, citers=[50]), _seed(2, LEFT),
                      _seed(6, range(300, 360)), _seed(3, RIGHT), _seed(4, RIGHT)],
                     {50: [*BOTH, *range(300, 310)]})
        assert held == [{"id": "W50", "group": 1, "alone": ["W6"],
                         "sides": [["W1", "W2"], ["W3", "W4"]]}]

    def test_a_work_the_sides_only_cite_counts_as_one_shared_work(self):
        """W50 cites W2 alone, and W1 and W3 both cite it: the fifth of the
        five works they share."""
        held = _hold([_seed(1, LEFT, range(1, 5), 50), _seed(2, LEFT, citers=[50]),
                      _seed(3, RIGHT, range(1, 5), 50), _seed(4, RIGHT)], {50: []})
        assert [b["id"] for b in held] == ["W50"]

    def test_the_larger_side_is_first(self):
        held = _hold([_seed(1, LEFT, citers=[50]), _seed(2, LEFT), _seed(3, RIGHT),
                      _seed(4, RIGHT), _seed(5, RIGHT)], {50: BOTH})
        assert held[0]["sides"] == [["W3", "W4", "W5"], ["W1", "W2"]]

    def test_the_order_is_group_then_the_smaller_side_then_id(self):
        """W80 joins three papers to five and W70 two to six; W60, in the
        other group, was found first."""
        far = range(300, 360)
        seeds = [_seed(11, range(500, 560), citers=[60]), _seed(12, range(500, 560)),
                 _seed(13, range(600, 660)), _seed(14, range(600, 660)),
                 _seed(1, LEFT, citers=[80]), _seed(2, LEFT), _seed(3, LEFT),
                 _seed(4, RIGHT, citers=[80]), _seed(5, RIGHT, citers=[70]),
                 _seed(6, RIGHT, citers=[70]), _seed(7, far), _seed(8, far)]
        held = _hold(seeds, {60: [*range(500, 510), *range(600, 610)], 80: BOTH,
                             70: [*range(200, 210), *range(300, 310)]}, groups=2)
        assert [(b["group"], b["id"], [len(s) for s in b["sides"]])
                for b in held] == [(1, "W80", [5, 3]), (1, "W70", [6, 2]),
                                   (2, "W60", [2, 2])]

    def test_equal_ones_are_in_id_order(self):
        """Three subjects in a chain, the later id joining the first two."""
        far = range(300, 360)
        held = _hold([_seed(1, LEFT, citers=[90]), _seed(2, LEFT, citers=[90]),
                      _seed(3, RIGHT, citers=[80]), _seed(4, RIGHT, citers=[80]),
                      _seed(5, far), _seed(6, far)],
                     {90: BOTH, 80: [*range(200, 210), *range(300, 310)]})
        assert [b["id"] for b in held] == ["W80", "W90"]

    def test_the_thresholds_are_the_ones_given(self):
        seeds = [_seed(1, LEFT, citers=[50]), _seed(2, LEFT), _seed(3, RIGHT),
                 _seed(4, RIGHT)]
        refs = {"W50": _set(BOTH)}
        groups = [["W1", "W2", "W3", "W4"]]
        assert lineage.bridges(seeds, refs, groups, 0.02, 5)
        # W1 now shares one work with W3 and W4, which can be enough.
        seeds[0]["references"] += ["W250"]
        assert lineage.bridges(seeds, refs, groups, 0.0, 1) == []
        assert lineage.bridges(seeds, refs, groups, 0.05, 1)


def _one_bridge(**kwargs):
    """W1 and W2 on one subject, W3 and W4 on another, and W21, which cites
    W1 and W3, joining them."""
    works = [
        _work(1, cites=50, refs=LEFT, doi="10.1111/a"),
        _work(2, cites=40, refs=LEFT, doi="10.1111/b"),
        _work(3, cites=30, refs=RIGHT, doi="10.1111/c"),
        _work(4, cites=20, refs=RIGHT, doi="10.1111/d"),
        _work(21, cites=9, refs=BOTH, title="The paper that joined them"),
        *[_work(n, cites=5) for n in [*LEFT, *RIGHT]]]
    dois = {f"10.1111/{c}": f"W{n}" for n, c in enumerate("abcd", 1)}
    return _World(works, dois, {"W1": ["W21"], "W3": ["W21"]}, **kwargs)


FOUR = [{"doi": f"10.1111/{c}", "url": None, "from": "read"} for c in "abcd"]


class TestTheBridgeInTheRecordAndTheReport:

    def _record(self, *more, **held):
        record = _build(_one_bridge(), candidates=FOUR)
        record["literatures"]["bridges"] += more
        record["literatures"].update(held)
        return record

    def test_the_stage_records_it_and_asks_nothing_for_it(self):
        world = _one_bridge()
        record = _build(world, candidates=FOUR)
        assert record["literatures"]["groups"] == [["W1", "W2", "W3", "W4"]]
        assert record["literatures"]["bridges"] == [
            {"id": "W21", "group": 1, "sides": [["W1", "W2"], ["W3", "W4"]],
             "alone": []}]
        # Four lookups, four citer lists, the 120 references in two requests
        # and the citer's references: none to name the bridge.
        assert len(world.sent) == 4 + 4 + 2 + 1
        assert record["works"]["W21"]["title"] == "The paper that joined them"

    def test_a_stopped_lookup_names_none(self):
        held = _build(_one_bridge(budget_after=10), candidates=FOUR)["literatures"]
        assert held["status"] == lineage.NOT_COMPARED and held["bridges"] == []

    def test_the_report_names_it_and_the_sides(self):
        text = lineage.literature_section(self._record())
        assert ("They are **one connected literature, held together by one "
                "work**:\n\n- *The paper that joined them* (2020, A Journal). "
                "<https://openalex.org/W21> It cites at least 2 of them.\n\n"
                "Without it they fall into 2 sides whose citations hardly "
                "overlap:\n\nSide 1 (2 papers):\n\n- *Work 1*") in text
        assert text.index("Side 1") < text.index("*Work 2*") < \
            text.index("Side 2 (2 papers):\n\n- *Work 3*") < text.index("*Work 4*")
        assert "worth reading closely" in text
        # What a literature nobody questions is told, and what was not found.
        assert "does not cite would not show here" not in text
        assert "Linked to no other" not in text and "any one of these" not in text
        assert "\n\n\n" not in text

    def test_an_own_paper_is_called_one(self):
        record = self._record()
        record["literatures"]["bridges"][0]["id"] = "W2"
        text = lineage.literature_section(record)
        assert "It is one of this run's own papers." in text
        assert "It cites at least" not in text

    def test_a_paper_left_alone_is_listed(self):
        record = self._record()
        record["literatures"]["bridges"][0].update(
            sides=[["W1", "W2"], ["W3"]], alone=["W4"])
        assert ("Linked to no other paper then:\n\n- *Work 4*"
                in lineage.literature_section(record))

    def test_the_others_it_hangs_on_are_named_to_the_cap(self):
        side = {"group": 1, "sides": [["W1", "W2"], ["W3", "W4"]], "alone": []}
        two = [{"id": f"W10{n}", **side} for n in (1, 2)]
        text = lineage.literature_section(self._record(*two))
        assert ("They also fall apart without any one of these:\n\n"
                "- *Work 101*") in text
        assert "- *Work 102*" in text and " more, in" not in text
        assert text.count("Side 1") == 1
        four = [{"id": f"W10{n}", **side} for n in (1, 2, 3, 4)]
        text = lineage.literature_section(self._record(*four))
        assert "*Work 102*" in text and "*Work 103*" not in text
        assert "- And 2 more, in `lineage.json`." in text

    def test_one_group_of_several_can_hang_on_a_work(self):
        record = self._record(groups=[["W1", "W2", "W3"], ["W4"]], between=[])
        record["literatures"]["bridges"][0]["sides"] = [["W1", "W2"], ["W3"]]
        text = lineage.literature_section(record)
        assert "**2 groups whose citations hardly overlap**" in text
        assert text.index("Group 1 (3 papers)") < \
            text.index("One work holds group 1 together:\n\n- *The paper that") \
            < text.index("Group 2 (1 paper)")
        assert "holds group 2" not in text and "\n\n\n" not in text

    def test_the_trace_line(self):
        record = self._record()
        assert lineage.trace_line(record).endswith(
            "The seeds are one connected literature, held together by one work.")
        record["literatures"]["bridges"] = []
        assert lineage.trace_line(record).endswith(
            "The seeds are one connected literature.")

    def test_a_record_without_the_check_reads_as_before(self):
        record = self._record()
        del record["literatures"]["bridges"]
        assert "**one connected literature**" in lineage.literature_section(record)


class TestTheLiteratureSection:

    def _with(self, candidates=None, **held):
        record = _build(_two_fields())
        record["candidates"] = candidates or record["candidates"]
        record["literatures"].update(held)
        return lineage.literature_section(record)

    def test_several(self):
        text = self._with()
        assert text.startswith(lineage.LITERATURE_HEADING + "\n\nThe 3 papers "
                               "this run read or cited were compared")
        assert "**2 groups whose citations hardly overlap**" in text
        assert ("Group 1 (2 papers):\n\n- *Work 1* (2020, A Journal). "
                "<https://doi.org/10.1111/a>\n- *Work 2*") in text
        assert "Group 2 (1 paper):\n\n- *Work 3*" in text
        assert ("- *A bridge* (2020, A Journal). <https://openalex.org/W300> "
                "Near groups 1 and 2.") in text
        assert "not evidence for any claim above" in text
        assert "Not placed" not in text

    def test_three_groups_are_all_named(self):
        text = self._with(between=[{"id": "W300", "groups": [1, 2, 3],
                                    "papers": 3}])
        assert "Near groups 1, 2 and 3." in text

    def test_one_says_what_it_cannot_show(self):
        """LG13: one literature is said too, since a run whose sources all
        cite one another is the circularity §112 is about."""
        text = self._with(groups=[["W1", "W2", "W3"]], between=[])
        assert "They are **one connected literature**" in text
        assert "does not cite would not show here" in text
        assert "Group 1" not in text and "where they may meet" not in text

    def test_not_placed(self):
        text = self._with(groups=[["W1", "W2"]], between=[], not_placed=["W3"])
        assert "Not placed, because OpenAlex holds too few works" in text
        assert text.index("Not placed") < text.index("- *Work 3*")

    def test_too_little_to_say(self):
        text = self._with(groups=[["W1"]], between=[], not_placed=["W2", "W3"])
        assert "too little around them to say" in text
        assert "literature**" not in text and "Not placed" not in text

    def test_the_papers_left_out_are_counted(self):
        assert "3 of the 9 papers this run read or cited were compared" in \
            self._with(candidates=9)

    def test_a_title_cannot_write_markdown(self):
        record = _build(_two_fields())
        record["works"]["W3"]["title"] = "[click](javascript:x)"
        assert r"*\[click\](javascript:x)*" in lineage.literature_section(record)

    def test_a_record_an_older_build_kept_has_none(self):
        record = _build(_two_fields())
        del record["literatures"], record["nearby"]
        assert lineage.literature_section(record) == ""
        assert lineage.section(record).startswith(lineage.HEADING)
        assert "seeds are" not in lineage.trace_line(record)

    def test_it_comes_before_what_the_field_cites(self):
        text = lineage.section(_build(_two_fields()))
        assert 0 == text.index(lineage.LITERATURE_HEADING) < \
            text.index("\n\n" + lineage.HEADING)

    def test_the_trace_line(self):
        record = _build(_two_fields())
        assert lineage.trace_line(record).endswith(
            "The seeds fall into 2 groups whose citations hardly overlap.")
        record["literatures"]["groups"] = [["W1", "W2", "W3"]]
        assert lineage.trace_line(record).endswith(
            "The seeds are one connected literature.")


# ---------------------------------------------------------------------------
# ---- What a person reads ------------------------------------------------------
# ---------------------------------------------------------------------------

def _line(first, topic="A topic", cite_from=1000, size=9, **extra):
    """`size` works numbered from `first` that cite one pool of twelve
    references, each ten of them, and the works before it: one line of work.
    The first is what the others cite most."""
    return [_work(first + i, cites=100 - i,
                  refs=[*(cite_from + (i + j) % 12 for j in range(10)),
                        *range(first, first + i)],
                  primary_topic={"display_name": topic}, **extra)
            for i in range(size)]


def _lines(*, read=(1,), more=(), **kwargs):
    """Two lines of work, W1-W9 and W101-W109, and thirty loose works like
    nothing else. The run read a survey, W600, which cites all of them and is
    in neither line, and the works `read` numbers."""
    near, far = _line(1, "Near topic"), _line(101, "Far topic", cite_from=2000)
    loose = [_work(500 + i, refs=[5000 + 20 * i + j for j in range(12)])
             for i in range(30)]
    survey = _work(600, cites=5000, refs=[
        *range(1, 10), *range(101, 110), *range(500, 530)])
    works = [*near, *far, *loose, survey, *more]
    dois = {f"10.1111/{n}": f"W{n}" for n in (600, *read)}
    return (_World(works, dois, {}, **kwargs),
            [{"doi": doi, "url": None, "from": "read"} for doi in dois])


class TestTheLinesOfWork:
    """LG16-LG19: every work around the run's papers, grouped."""

    def test_the_record(self):
        world, candidates = _lines()
        record = _build(world, candidates)
        held = record["nearby"]
        assert record["version"] == 3
        assert (held["status"], held["reason"]) == (lineage.COMPARED, None)
        assert held["works"] == 49 and held["ungrouped"] == 31
        near, far = held["groups"]
        assert near["works"] == [f"W{n}" for n in range(1, 10)]
        assert far["works"] == [f"W{n}" for n in range(101, 110)]
        assert (near["papers"], far["papers"]) == (["W1"], [])
        assert near["topics"] == [{"name": "Near topic", "works": 9}]

    def test_the_topics_most_works_carry_come_first(self):
        refs = {f"W{n}": [f"W{r}" for r in range(1000, 1012)] for n in range(1, 11)}
        refs.update({f"W{900 + n}": [f"W{3000 + 20 * n + j}" for j in range(12)]
                     for n in range(40)})
        names = ["d", "c", "c", "b", "b", "z", "z", "z", "z", None]
        held = lineage.nearby(refs, dict(zip(refs, names)))
        assert held["groups"][0]["topics"] == [
            {"name": "z", "works": 4}, {"name": "b", "works": 2},
            {"name": "c", "works": 2}]

    def test_the_examples_are_what_the_line_itself_cites_most(self):
        """LG19, against LG8: W104 is the most cited work anywhere, and only
        five of its own line cite it."""
        world, candidates = _lines()
        world.works["W104"]["cited_by_count"] = 99999
        far = _build(world, candidates)["nearby"]["groups"][1]
        assert far["examples"] == [{"id": "W101", "cited_by": 8},
                                   {"id": "W102", "cited_by": 7},
                                   {"id": "W103", "cited_by": 6}]

    def test_equally_cited_examples_go_by_the_count_then_the_id(self):
        refs = {f"W{n}": [f"W{r}" for r in range(1000, 1012)] for n in range(1, 10)}
        for n in range(1, 6):
            refs[f"W{n}"] += ["W7", "W8", "W9"]
        refs.update({f"W{900 + n}": [f"W{3000 + 20 * n + j}" for j in range(12)]
                     for n in range(40)})
        held = lineage.nearby(refs, {}, cited={"W8": 5, "W7": 1, "W9": 1})
        assert [e["id"] for e in held["groups"][0]["examples"]] == ["W8", "W7", "W9"]

    def test_the_counts_that_settle_a_tie_are_openalexs(self):
        """Seven of its line cite W101 and seven cite W102."""
        world, candidates = _lines()
        world.works["W102"]["referenced_works"].remove(_w(101))
        world.works["W102"]["cited_by_count"] = 5000
        far = _build(world, candidates)["nearby"]["groups"][1]
        assert far["examples"][:2] == [{"id": "W102", "cited_by": 7},
                                       {"id": "W101", "cited_by": 7}]

    def test_every_paper_openalex_knows_is_the_runs_not_only_the_seeds(self):
        """The most cited paper alone is a seed; the run read the others too."""
        world, candidates = _lines(read=(1, 101))
        record = _build(world, candidates, max_seeds=1)
        assert [seed["id"] for seed in record["seeds"]] == ["W600"]
        assert [group["papers"] for group in record["nearby"]["groups"]] == \
            [["W1"], ["W101"]]

    def test_a_kept_citer_is_one_of_the_works(self):
        world, candidates = _lines(more=[
            _work(50, cites=9, primary_topic={"display_name": "Near topic"},
                  refs=[1, *range(1000, 1010)])])
        world.citers = {"W1": ["W50"]}
        held = _build(world, candidates)["nearby"]
        assert "W50" in held["groups"][0]["works"] and held["works"] == 50
        assert held["groups"][0]["topics"] == [{"name": "Near topic", "works": 10}]

    def test_it_takes_no_request_of_its_own(self):
        """The same requests with it on and off; on, the references are asked
        for what they cite and their topic too."""
        sent = {}
        for number in (12, 0):
            scholar._cache.clear()
            world, candidates = _lines()
            record = _build(world, candidates, nearby_groups=number)
            sent[number] = world.sent
            assert (record["nearby"] is None) == (number == 0)
        assert [(p, q.get("filter")) for p, q in sent[12]] == \
            [(p, q.get("filter")) for p, q in sent[0]]
        asked = {number: [q["select"] for p, q in sent[number]
                          if lineage.ROW_SELECT in q.get("select", "")
                          and str(q.get("filter", "")).startswith("openalex_id:")]
                 for number in sent}
        assert asked[12][0] == lineage.SEED_SELECT
        assert asked[0] and lineage.SEED_SELECT not in asked[0]

    def test_a_stopped_lookup_groups_nothing(self):
        """The budget goes on the citers, after the references came back."""
        world, candidates = _lines(more=[_work(50, refs=[1])], budget_after=5)
        world.citers = {"W1": ["W50"]}
        record = _build(world, candidates)
        assert record["status"] == lineage.STOPPED
        assert record["nearby"]["status"] == lineage.NOT_COMPARED
        assert record["nearby"]["groups"] == []
        assert "Not looked for: OpenAlex stopped answering part way" in \
            lineage.nearby_section(record)

    def test_the_reason_is_escaped(self):
        record = _nearby(12)
        record["nearby"].update(status=lineage.NOT_COMPARED, reason="a *bold* claim")
        assert "a \\*bold\\* claim" in lineage.nearby_section(record)

    @pytest.mark.parametrize("held, said", [
        ([_w(2), _w(1), _w(2)], ["W2", "W1"]), ([None, 5, _w(1)], ["W1"]),
        (None, []), ("W1", [])])
    def test_what_a_work_cites(self, held, said):
        assert lineage._references({"referenced_works": held}) == said

    def test_no_seed_no_lines(self):
        record = _build(_world(), [])
        assert record["nearby"] is None
        assert lineage.nearby_section(record) == ""

    def test_a_topic_is_bounded_and_redacted(self):
        name = "sk-ant-api03-" + "a" * 95 + " " + "Long " * 60
        held = lineage._topic({"primary_topic": {"display_name": name}})
        assert "sk-ant" not in held and len(held) <= lineage.MAX_TOPIC_CHARS + 3

    def test_a_redacted_topic_is_said(self, caplog):
        world, candidates = _lines()
        world.works["W5"]["primary_topic"]["display_name"] = \
            "ghp_" + "a1B2c3D4e5F6g7H8i9J0k1L2m3N4o5P6q7R8"
        with caplog.at_level(logging.WARNING):
            _build(world, candidates)
        assert len([r for r in caplog.records
                    if "Output policy altered" in r.message]) == 1

    @pytest.mark.parametrize("held", [None, "a topic", {}, {"display_name": 3},
                                      {"display_name": " "}])
    def test_a_work_with_no_topic(self, held):
        assert lineage._topic({"primary_topic": held}) is None


def _nearby(*sizes, cap=12, papers=(), topics=None, works=None, ungrouped=5):
    """A record with one line of work per size, its first work the example."""
    groups, at = [], 1
    for number, size in enumerate(sizes, 1):
        members = [f"W{n}" for n in range(at, at + size)]
        groups.append({"works": members,
                       "papers": [m for m in members if m in papers],
                       "topics": topics if topics is not None else
                       [{"name": f"Topic {number}", "works": size}],
                       "examples": [{"id": members[0], "cited_by": size - 1}]})
        at += size
    return {"status": lineage.COMPLETE, "seeds": [{"id": "W1"}],
            "works": works or {}, "candidates": 1,
            "caps": {"nearby_groups": cap, "nearby_together": 0.9, "nearby_runs": 30,
                     "nearby_min_works": 8},
            "nearby": {"status": lineage.COMPARED, "reason": None,
                       "works": sum(sizes) + ungrouped, "groups": groups,
                       "ungrouped": ungrouped}}


class TestTheLinesInTheReport:

    def test_every_line_is_listed_and_the_unread_ones_are_named(self):
        """LG18, the owner's choice."""
        text = lineage.nearby_section(_nearby(12, 10, 9, 8, papers=("W1", "W23")))
        assert text.startswith(lineage.NEARBY_HEADING + "\n\nThe 44 works around "
                               "this run's papers")
        assert "They hold **4 lines of work**: groups that stayed together in " \
            "at least 90% of 30 tries" in text
        assert "**None of this run's papers are in lines 2 and 4.** The other " \
            "5 works belong to no line." in text
        assert "Line 1: mostly *Topic 1* (12 works, 1 of them this run's):" in text
        assert "Line 4: mostly *Topic 4* (8 works, none of them this run's):" in text
        assert "more, smaller" not in text

    @pytest.mark.parametrize("papers, said", [
        (("W1", "W13", "W23"), "This run read or cited a paper in every one."),
        (("W1", "W13"), "**None of this run's papers are in line 3.**"),
        ((), "**None of this run's papers are in any of them.**"),
    ])
    def test_which_are_unread(self, papers, said):
        assert said in lineage.nearby_section(_nearby(12, 10, 9, papers=papers))

    @pytest.mark.parametrize("papers, said", [
        (("W1",), "This run read or cited a paper in it."),
        ((), "None of this run's papers are in it.")])
    def test_one_line(self, papers, said):
        text = lineage.nearby_section(_nearby(12, papers=papers))
        assert "They hold **1 line of work**" in text and said in text
        assert "The other 1 work belongs to no line." in \
            lineage.nearby_section(_nearby(12, papers=papers, ungrouped=1))

    def test_past_the_cap_the_rest_are_counted_and_still_named_as_unread(self):
        text = lineage.nearby_section(_nearby(12, 10, 9, cap=2, papers=("W1",)))
        assert "Line 2:" in text and "Line 3:" not in text
        assert "1 more, smaller, is in `lineage.json`." in text
        assert "2 more, smaller, are in" in lineage.nearby_section(
            _nearby(12, 10, 9, cap=1))
        assert "in lines 2 and 3.**" in text

    def test_none_hold_together(self):
        text = lineage.nearby_section(_nearby())
        assert "No 8 or more of them stayed together, so no line of work is " \
            "named. That does not mean they share nothing" in text
        assert "Line 1" not in text

    @pytest.mark.parametrize("topics, called", [
        ([], "Line 1: no topic on OpenAlex (12"),
        ([{"name": "A", "works": 2}], "Line 1: mostly *A* (12"),
        ([{"name": "A", "works": 6}, {"name": "B", "works": 4}],
         "Line 1: mostly *A* (12"),
        ([{"name": "A", "works": 5}, {"name": "B", "works": 4}],
         "Line 1: *A* and *B*, among others (12"),
        ([{"name": "A*b", "works": 12}], "Line 1: mostly *A\\*b* (12"),
    ])
    def test_what_a_line_is_called(self, topics, called):
        """LG17: the topic half of its works carry, or else the first two."""
        assert called in lineage.nearby_section(_nearby(12, topics=topics))

    def test_an_example_says_who_cites_it_and_whether_the_run_read_it(self):
        works = {"W1": {"id": "W1", "title": "A [title]", "doi": "10.1/x"},
                 "W13": {"id": "W13", "title": "Another"}}
        text = lineage.nearby_section(_nearby(12, 10, papers=("W1",), works=works))
        assert ("- *A \\[title\\]*. <https://doi.org/10.1/x> Cited by 11 of the "
                "line's works. One of this run's papers.\n") in text
        assert ("- *Another*. <https://openalex.org/W13> Cited by 9 of the "
                "line's works.\n") in text

    def test_a_record_an_older_build_kept_has_none(self):
        record = _nearby(12)
        del record["nearby"]
        assert lineage.nearby_section(record) == ""
        assert "work around them" not in lineage.trace_line(record)

    @pytest.mark.parametrize("sizes, papers, said", [
        ((12, 10), ("W1",), " 2 lines of work around them, 1 without any of the "
                            "run's papers."),
        ((12,), ("W1",), " 1 line of work around them, none without any of the "
                         "run's papers."),
        ((), (), None)])
    def test_the_trace_line(self, sizes, papers, said):
        line = lineage.trace_line(_nearby(*sizes, papers=papers))
        assert line.endswith(said) if said else "around them" not in line

    def test_it_sits_between_the_other_two(self):
        world, candidates = _lines()
        record = _build(world, candidates)
        record["field"] = [{"id": "W500", "citers": 3}]
        text = lineage.section(record)
        places = [text.index(heading) for heading in lineage.HEADINGS]
        assert places == sorted(places) and places[0] == 0


class TestTheWords:

    def test_the_trace_line(self):
        assert lineage.trace_line(_build(_world())) == (
            "Lineage: 3 seeds of the 3 papers the run read or cited; 3 "
            "references and 5 citing works kept; 2 works the field cites "
            "beyond them; 9 OpenAlex requests.")
        assert lineage.trace_line({}) == ""

    def test_the_section(self):
        text = lineage.field_section(_build(_world()))
        assert text.startswith(lineage.HEADING + "\n\n")
        assert ("- *A field's landmark* (1995, A Journal). "
                "<https://openalex.org/W31> Cited by 4 of the 5.") in text
        assert "nothing in it is evidence" in text
        assert f"`{lineage.FILENAME}`" in text

    def test_a_title_cannot_write_markdown(self):
        record = _build(_world())
        record["works"]["W31"]["title"] = "[click](javascript:x) *bold* <b>"
        text = lineage.section(record)
        assert r"*\[click\](javascript:x) \*bold\* \<b\>*" in text

    def test_a_doi_that_is_not_a_link_is_code(self):
        assert lineage.cite({"id": "W1", "doi": "10.1111/a b"}).endswith(
            "`https://doi.org/10.1111/a b`")

    def test_a_retraction_is_said(self):
        assert ", retracted." in lineage.cite(
            {"id": "W1", "title": "T", "retracted": True})

    def test_once_on_a_report(self):
        record = _build(_world())
        once = lineage.with_section("REPORT", record)
        assert lineage.with_section(once, record) == once
        assert lineage.with_section("REPORT", {}) == "REPORT"

    def test_a_partial_list_says_so(self):
        record = _build(_world())
        record["status"] = lineage.STOPPED
        record["stopped"] = "HTTP 401 Unauthorized from OpenAlex for works"
        assert "so the list is partial" in lineage.section(record)


# ---------------------------------------------------------------------------
# ---- What a study's `with-lineage` arm hands to Pass 3c (§115, ME10) ----------
# ---------------------------------------------------------------------------

class TestTheSummary:
    """The report's facts, as data. What the report counts as left out, the
    summary counts too: a pass asked what is missing from a cut list must
    know that it is one."""

    def test_the_papers_and_what_their_field_cites(self):
        told = lineage.summary(_build(_world()))
        assert told["papers"][0] == {"title": "Work 1", "year": 2020,
                                     "venue": "A Journal", "doi": "10.1111/a"}
        assert [p["title"] for p in told["papers"]] == ["Work 1", "Work 2", "Work 3"]
        assert [(w["title"], w["citing_works"]) for w in
                told["cited_by_their_field_and_not_by_them"]] == [
            ("A field's landmark", 4), ("Work 32", 3)]
        assert "partial" not in told
        assert "papers_read_or_cited_and_not_listed" not in told

    def test_no_seed_is_nothing_to_hand_over(self):
        assert lineage.summary({}) == {} and lineage.summary(None) == {}
        assert lineage.summary(_build(_world(), candidates=[])) == {}

    def test_groups_are_named_only_where_there_are_several(self):
        record = _build(_two_fields())
        told = lineage.summary(record)
        assert told["are_they_one_literature"] == \
            "2 groups whose citations hardly overlap"
        assert told["groups"] == [["Work 1", "Work 2"], ["Work 3"]]
        record["literatures"]["groups"] = [["W1", "W2", "W3"]]
        told = lineage.summary(record)
        assert told["are_they_one_literature"] == "one connected literature"
        assert "groups" not in told

    @pytest.mark.parametrize("held, said", [
        ({"status": lineage.ONE_PAPER}, "only one paper"),
        ({"status": lineage.NOT_COMPARED}, "not known"),
        ({"groups": [["W1"]], "not_placed": ["W2", "W3"]}, "not known"),
        ({"groups": [["W1", "W2", "W3"]], "bridges": [{"id": "W300"}]},
         "held together by one work"),
    ])
    def test_what_it_says_of_them_is_what_the_report_would(self, held, said):
        record = _build(_two_fields())
        record["literatures"].update(held)
        assert said in lineage.summary(record)["are_they_one_literature"]

    def test_a_paper_it_could_not_place_is_named(self):
        record = _build(_two_fields())
        record["literatures"].update(groups=[["W1", "W2"]], not_placed=["W3"])
        assert lineage.summary(record)[
            "papers_with_too_little_around_them_to_compare"] == ["Work 3"]

    def test_the_lines_of_work_and_which_hold_none_of_its_papers(self):
        world, candidates = _lines()
        told = lineage.summary(_build(world, candidates))
        assert [(line["topics"], line["works"],
                 line["works_that_are_this_runs_papers"])
                for line in told["lines_of_work"]] == [
            (["Near topic"], 9, 1), (["Far topic"], 9, 0)]
        assert [w["title"] for w in told["lines_of_work"][1]["most_cited_within_it"]] \
            == ["Work 101", "Work 102", "Work 103"]
        assert "smaller_lines_of_work_not_listed" not in told

    def test_what_the_caps_cut_is_counted(self):
        told = lineage.summary(_nearby(12, 10, 9, cap=2))
        assert len(told["lines_of_work"]) == 2
        assert told["smaller_lines_of_work_not_listed"] == 1
        record = _build(_world())
        record["candidates"] = 9
        assert lineage.summary(record)["papers_read_or_cited_and_not_listed"] == 6

    def test_lines_nobody_looked_for_are_not_no_lines(self):
        world, candidates = _lines()
        off = lineage.summary(_build(world, candidates, nearby_groups=0))
        assert "lines_of_work" not in off
        assert lineage.summary(_nearby())["lines_of_work"] == []

    def test_a_lookup_that_stopped_and_a_retraction_are_said(self):
        record = _build(_world())
        record["status"] = lineage.STOPPED
        record["works"]["W3"]["retracted"] = True
        told = lineage.summary(record)
        assert "stopped answering part way" in told["partial"]
        assert [p.get("retracted") for p in told["papers"]] == [None, None, True]


# ---------------------------------------------------------------------------
# ---- The pipeline -----------------------------------------------------------
# ---------------------------------------------------------------------------

def _passes(**kwargs):
    from tests.test_wanted_sources import _empty_run_payloads, _Passes
    return _Passes(_empty_run_payloads(pass1=(
        "As arXiv:2005.14165 shows.",)), answered={
            "Pass 1": [("https://doi.org/10.1111/a", "https://doi.org/10.1111/a")]},
        **kwargs)


def _go(mocker, monkeypatch, world, passes=None, **kwargs):
    from core.loop import RunAgentLoop
    from tests.conftest import run_pipeline
    monkeypatch.setattr(ScholarLookup, "_http_get",
                        lambda self, path, params: world(path, params))
    mocker.patch.object(RunAgentLoop, "stream_deep_research_mode",
                        side_effect=passes or _passes())
    return run_pipeline(user_query="q", model="m", provider_name="ANTHROPIC",
                        **kwargs)


class TestThePipeline:

    def test_after_pass_1_while_the_lookup_is_on(self, mocker, monkeypatch):
        monkeypatch.setattr(config, "SCHOLAR_LOOKUP", True)
        run = _go(mocker, monkeypatch, _world())
        lines = [line for line in run.trace if line.startswith("Lineage:")]
        assert lines == [
            "Lineage: 2 seeds of the 2 papers the run read or cited; 3 "
            "references and 5 citing works kept; 2 works the field cites "
            "beyond them; 7 OpenAlex requests."]
        index = run.trace.index(lines[0])
        assert any(line.startswith("Pass 1") for line in run.trace[:index])
        assert not any(line.startswith("Pass 2") for line in run.trace[:index])
        assert run.lineage["field"] == [{"id": "W31", "citers": 4},
                                        {"id": "W32", "citers": 3}]
        assert run.final_report.rstrip().endswith(
            f"in `{lineage.FILENAME}`.")
        assert lineage.HEADING in run.final_report
        assert run.final_report.index(lineage.LITERATURE_HEADING) < \
            run.final_report.index(lineage.HEADING)

    def test_no_pass_is_handed_it(self, mocker, monkeypatch):
        """LG7: the record is the harness's, and no pass input carries it."""
        monkeypatch.setattr(config, "SCHOLAR_LOOKUP", True)
        passes = _passes()
        _go(mocker, monkeypatch, _world(), passes=passes)
        for call in passes.calls:
            assert "W31" not in str(call["input"])
            assert "landmark" not in str(call["input"])

    def test_nothing_while_the_lookup_is_off(self, mocker, monkeypatch):
        monkeypatch.setattr(config, "SCHOLAR_LOOKUP", False)
        world = _world()
        run = _go(mocker, monkeypatch, world)
        assert world.sent == []
        assert run.lineage == {}
        assert not any(line.startswith("Lineage") for line in run.trace)
        assert lineage.HEADING not in run.final_report

    def test_the_caps_come_from_config(self, mocker, monkeypatch):
        monkeypatch.setattr(config, "SCHOLAR_LOOKUP", True)
        monkeypatch.setattr(config, "LINEAGE_MAX_SEEDS", 1)
        monkeypatch.setattr(config, "LINEAGE_CITERS_PER_SEED", 2)
        monkeypatch.setattr(config, "LINEAGE_FIELD_WORKS", 1)
        monkeypatch.setattr(config, "LINEAGE_FIELD_MIN_CITERS", 1)
        monkeypatch.setattr(config, "LINEAGE_GROUP_MIN_SHARE", 0.5)
        monkeypatch.setattr(config, "LINEAGE_GROUP_MIN_WORKS", 7)
        monkeypatch.setattr(config, "LINEAGE_NEARBY_GROUPS", 4)
        run = _go(mocker, monkeypatch, _world())
        assert [s["id"] for s in run.lineage["seeds"]] == ["W1"]
        assert run.lineage["seeds"][0]["citers"] == ["W21", "W22"]
        assert run.lineage["field"] == [{"id": "W31", "citers": 2}]
        assert run.lineage["caps"] == {"max_seeds": 1, "citers_per_seed": 2,
                                       "field_works": 1, "field_min_citers": 1,
                                       "group_min_share": 0.5,
                                       "group_min_works": 7,
                                       "group_min_surroundings": 50,
                                       "group_min_side": 2,
                                       "nearby_groups": 4, "nearby_runs": 30,
                                       "nearby_left_out": 0.1992,
                                       "nearby_together": 0.9,
                                       "nearby_min_works": 8}

    def test_the_run_settings_record_the_caps(self):
        from core.reasoning import run_settings
        for name in ("LINEAGE_MAX_SEEDS", "LINEAGE_CITERS_PER_SEED",
                     "LINEAGE_FIELD_WORKS", "LINEAGE_FIELD_MIN_CITERS",
                     "LINEAGE_GROUP_MIN_SHARE", "LINEAGE_GROUP_MIN_WORKS",
                     "LINEAGE_NEARBY_GROUPS"):
            assert name in run_settings._SOURCE_POLICY


class TestTheResumePoint:

    def test_lineage_is_between_pass_1_and_pass_2(self):
        assert resume.position("Pass 1") < resume.position("Lineage") < \
            resume.position("Pass 2")

    @pytest.fixture(autouse=True)
    def no_pass_1_text(self, mocker):
        """Pass 1's text is read back from its thread on a resume, which
        these points have none of; what is under test is the record."""
        mocker.patch.object(resume, "_restore_pass1")

    def test_the_record_is_saved_and_restored(self):
        run = PipelineRun(user_query="q")
        run.lineage = {"version": 1, "field": [{"id": "W31", "citers": 4}]}
        point = resume.snapshot(run, "Lineage")
        assert point["lineage"] == run.lineage
        record = {"id": uuid4(), "user_query": "q", "status": "failed"}
        restored = resume._from_point(record, json.loads(json.dumps(point,
                                                                    default=str)))
        assert restored.run.lineage == run.lineage
        assert restored.done("Lineage") and not restored.done("Pass 2")

    @pytest.mark.parametrize("held", [None, [], "x"])
    def test_a_point_an_older_build_saved_has_none(self, held):
        run = PipelineRun(user_query="q")
        point = json.loads(json.dumps(resume.snapshot(run, "Pass 1"), default=str))
        if held is None:
            point.pop("lineage")
        else:
            point["lineage"] = held
        restored = resume._from_point(
            {"id": uuid4(), "user_query": "q", "status": "failed"}, point)
        assert restored.run.lineage == {}

    def test_a_resume_past_it_asks_openalex_nothing(self, mocker, monkeypatch):
        """A run resumed after the stage keeps the record its point saved
        and spends no request on it again; the report still carries it."""
        monkeypatch.setattr(config, "SCHOLAR_LOOKUP", True)
        first = _go(mocker, monkeypatch, _world())
        point = json.loads(json.dumps(resume.snapshot(first, "Lineage"),
                                      default=str))
        record = {"id": first.run_id, "user_query": "q", "status": "failed"}
        prepared = resume._from_point(record, point)
        mocker.patch.object(resume, "prepare", return_value=prepared)
        mocker.patch("core.reasoning.orchestrator.reopen_pipeline_run",
                     return_value=[])
        world = _world()
        run = _go(mocker, monkeypatch, world, resume=first.run_id)
        assert world.sent == []
        assert run.lineage == first.lineage
        assert lineage.HEADING in run.final_report


class TestTheFile:

    def _run(self, record):
        run = PipelineRun(user_query="q")
        run.run_id = uuid4()
        run.final_report = "REPORT"
        run.lineage = record
        return run

    def test_written_when_the_stage_ran(self, tmp_path, monkeypatch):
        from core.reasoning.output_writer import write_run_artifacts
        monkeypatch.setattr(config, "OUTPUT_DIR", str(tmp_path))
        record = _build(_world())
        out = write_run_artifacts(self._run(record))
        with open(os.path.join(out, lineage.FILENAME), encoding="utf-8") as handle:
            assert json.load(handle) == record

    def test_written_for_a_run_that_found_no_seed(self, tmp_path, monkeypatch):
        from core.reasoning.output_writer import write_run_artifacts
        monkeypatch.setattr(config, "OUTPUT_DIR", str(tmp_path))
        record = _build(_world(), candidates=[])
        out = write_run_artifacts(self._run(record))
        assert os.path.exists(os.path.join(out, lineage.FILENAME))

    def test_absent_when_it_did_not_run(self, tmp_path, monkeypatch):
        from core.reasoning.output_writer import write_run_artifacts
        monkeypatch.setattr(config, "OUTPUT_DIR", str(tmp_path))
        out = write_run_artifacts(self._run({}))
        assert not os.path.exists(os.path.join(out, lineage.FILENAME))
