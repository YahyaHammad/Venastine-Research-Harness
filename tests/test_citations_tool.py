"""
tests/test_citations_tool.py

ROADMAP_v3 §112 (LG1, LG10; batch 351): the `citations` tool -- a paper's
references or its citers, from OpenAlex, as rows, best first.

Offline: the tool's `ScholarLookup` asks `_World` (tests/test_lineage.py),
a scripted OpenAlex, in place of the network. Every work is invented.
"""

import logging

import pytest

import config
from core.reasoning import scholar
from core.reasoning.scholar import ScholarLookup
from tests.test_lineage import _world
from tools.builtin import citations


@pytest.fixture
def world(monkeypatch):
    api = _world()
    monkeypatch.setattr(ScholarLookup, "_http_get",
                        lambda self, path, params: api(path, params))
    return api


def _call(**params):
    return citations.run({"work": "10.1111/a", "direction": "cited_by", **params})


class TestNamingAWork:

    @pytest.mark.parametrize("text, expected", [
        ("10.1038/nature14539", "10.1038/nature14539"),
        ("https://doi.org/10.1038/nature14539", "10.1038/nature14539"),
        ("1706.03762", "10.48550/arxiv.1706.03762"),
        ("arXiv:1706.03762v5", "10.48550/arxiv.1706.03762"),
        ("https://arxiv.org/abs/1706.03762", "10.48550/arxiv.1706.03762"),
        ("hep-th/9901001", "10.48550/arxiv.hep-th/9901001"),
        ("arXiv:hep-th/9901001", "10.48550/arxiv.hep-th/9901001"),
        ("arXiv:math.GT/0309136v2", "10.48550/arxiv.math.gt/0309136"),
        ("https://arxiv.org/abs/hep-th/9901001", "10.48550/arxiv.hep-th/9901001"),
        ("https://openalex.org/works/W123?x=1", "W123"),
        ("W2919115771", "W2919115771"),
        ("https://openalex.org/W2919115771", "W2919115771"),
        ("attention is all you need", None), ("", None)])
    def test_what_it_reads(self, text, expected):
        assert citations.reference_for(text) == expected

    def test_a_name_it_cannot_read_is_said(self, world):
        assert _call(work="the transformer paper") == {"error": citations.NAME_A_WORK}
        assert world.sent == []


class TestTheRows:

    def test_citers_best_first(self, world):
        result = _call()
        assert result["work"]["id"] == "W1"
        assert result["work"]["url"] == "https://doi.org/10.1111/a"
        assert result["direction"] == "cited_by"
        assert [r["id"] for r in result["results"]] == ["W21", "W22", "W23", "W24"]
        assert result["results"][1]["basis"] == "pool_rank"
        assert result["results"][0]["url"] == "https://openalex.org/W21"
        assert result["total"] == 1004 and result["ranked"] == 4
        assert result["ranked_note"] == "The 4 most cited of the 1004 citing works were ranked."
        assert result["order"] == citations.ORDER

    def test_references_by_openalex_id(self, world):
        result = _call(work="W1", direction="references", max_results=1)
        assert [r["id"] for r in result["results"]] == ["W11"]
        assert result["total"] == 2 and result["returned"] == 1
        assert "missing_note" not in result

    def test_references_openalex_did_not_return_are_counted(self, world):
        world.works["W1"]["referenced_works"].append("https://openalex.org/W99")
        result = _call(direction="references")
        assert result["missing_note"] == "OpenAlex returned 2 of the 3 works this paper cites."

    def test_two_requests_for_citers(self, world):
        _call()
        assert [p for p, _ in world.sent] == ["works/doi:10.1111/a", "works"]

    def test_no_record(self, world):
        assert _call(work="10.9999/none") == {
            "error": "OpenAlex has no record of 10.9999/none."}

    def test_no_answer(self, world):
        world.budget_after = 0
        result = _call()
        assert result["error"].startswith("OpenAlex did not answer: ")
        assert "daily budget is spent" in result["error"]

    def test_a_list_cut_short_says_so(self, world):
        world.budget_after = 1
        result = _call(direction="references")
        assert result["results"] == []
        assert "stopped answering part way" in result["note"]

    def test_runs_with_the_lookup_off(self, world, monkeypatch):
        """LG1: scholar_lookup decides whether a RUN looks papers up by
        itself; the model asking is the tool's own switch."""
        monkeypatch.setattr(config, "SCHOLAR_LOOKUP", False)
        assert _call()["results"]

    def test_a_credential_in_a_title_is_redacted_and_said_once(self, world, caplog):
        token = "ghp_" + "a1B2c3D4e5F6g7H8i9J0k1L2m3N4o5P6q7R8"
        for key in ("W21", "W22"):
            world.works[key]["display_name"] = f"Leaked {token}"
        with caplog.at_level(logging.WARNING):
            result = _call()
        assert token not in str(result)
        assert len([r for r in caplog.records
                    if "Output policy altered citations" in r.message]) == 1


class TestItsPlaceInTheHarness:

    def test_allowed_with_no_approval_as_shipped(self):
        assert config.ToolPermissions().citations is True
        assert config.ToolApprovals().citations is False

    def test_registered_grantable_anywhere(self):
        from tools.registry import GRANT_ANYWHERE, registry
        spec = registry._tools["citations"]
        assert spec.grant_policy == GRANT_ANYWHERE
        assert spec.schema["name"] == "citations"

    def test_its_links_can_be_fetched_unasked(self):
        """§148: a row's link came from OpenAlex, not from the model."""
        from tools import url_supply
        assert "citations" in url_supply.SUPPLYING_TOOLS

    def test_dispatched_with_nobody_to_ask(self, world):
        from tools.registry import registry
        result = registry.dispatch(
            "citations", {"work": "10.1111/a", "direction": "cited_by"})
        assert [r["id"] for r in result["results"]][:1] == ["W21"]

    @pytest.mark.parametrize("params", [
        {"work": "W1", "direction": "sideways"},
        {"work": "W1", "direction": "cited_by", "max_results": 51},
        {"work": "", "direction": "cited_by"},
        {"work": "x" * 301, "direction": "cited_by"}])
    def test_a_bad_call_is_an_error_not_a_crash(self, world, params):
        from tools.registry import registry
        assert "error" in registry.dispatch("citations", params)
        assert world.sent == []

    def test_a_list_and_its_record_share_the_lookup_cache(self, world):
        _call()
        _call()
        assert len(world.sent) == 2, "the second call is answered from the cache"
        assert scholar.PAGE_LIMIT == 200
