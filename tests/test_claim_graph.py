"""
test_claim_graph.py

ROADMAP_v3 §111 (DG1, DG2, DG4-DG7): the premises Pass 2 records on each
claim, and the floor derived from them -- the lowest tier anywhere beneath a
claim, along the whole chain, never through a cycle -- shown in `/claims` and
the annotated draft and changing no score.

Pure code, so the claims are built by hand; the pipeline tests at the end
drive Pass 2 through the mocked loop the way test_orchestrator.py does.
"""

import json

import pytest

from core.claims_view import render_claims
from core.loop import RunAgentLoop
from core.reasoning import annotated_draft, claim_graph, resume
from core.reasoning.base import Claim, PipelineRun
from core.reasoning.payload_validation import PayloadShapeError, validate
from tests.conftest import make_model_response, pass_stream, run_pipeline


def _c(cid, tier=None, on=(), kind="factual", **fields):
    return Claim(id=cid, text=f"claim {cid}", type=kind, confidence_tier=tier,
                 depends_on=list(on), **fields)


def _floor(claims, cid):
    return claim_graph.derive(claims)[cid].floor


# ===========================================================================
# ---- DG4: links that name nothing are dropped and said ---------------------
# ===========================================================================

class TestCleanEdges:
    def test_a_link_to_no_claim_and_a_link_to_itself_are_dropped_and_said(self):
        claims = [_c("c001"), _c("c002", on=["c001", "c009", "c002"])]
        dropped = claim_graph.clean_edges(claims)
        assert claims[1].depends_on == ["c001"]
        assert dropped == ["'c002' -> 'c009', no such claim",
                           "'c002' -> itself"]

    def test_a_repeated_link_is_kept_once_without_a_word(self):
        claims = [_c("c001"), _c("c002", on=["c001", "c001"])]
        assert claim_graph.clean_edges(claims) == []
        assert claims[1].depends_on == ["c001"]

    def test_good_links_keep_their_order(self):
        claims = [_c("c001"), _c("c002"), _c("c003", on=["c002", "c001"])]
        claim_graph.clean_edges(claims)
        assert claims[2].depends_on == ["c002", "c001"]

    def test_a_link_to_a_later_claim_is_a_link(self):
        claims = [_c("c001", on=["c002"]), _c("c002")]
        assert claim_graph.clean_edges(claims) == []
        assert claims[0].depends_on == ["c002"]

    def test_the_trace_line_names_three_and_counts_the_rest(self):
        line = claim_graph.dropped_line([f"'c1' -> 'x{i}', no such claim"
                                         for i in range(5)])
        assert line == (
            "Pass 2: 5 premise link(s) name no other claim of this run "
            "('c1' -> 'x0', no such claim; 'c1' -> 'x1', no such claim; "
            "'c1' -> 'x2', no such claim; and 2 more) -- dropped; the "
            "claims stand.")

    def test_nothing_dropped_is_no_line(self):
        assert claim_graph.dropped_line([]) is None


# ===========================================================================
# ---- DG2 and DG7: the floor, along the whole chain -------------------------
# ===========================================================================

class TestTheFloor:
    def test_a_direct_premise_sets_the_floor(self):
        claims = [_c("c001", "LOW"), _c("c002", "MEDIUM", ["c001"])]
        floor = _floor(claims, "c002")
        assert (floor.tier, floor.path, floor.above) == ("LOW", ("c001",), True)

    def test_the_floor_follows_the_whole_chain(self):
        claims = [_c("c001", "LOW"), _c("c002", "HIGH", ["c001"]),
                  _c("c003", "HIGH", ["c002"])]
        floor = _floor(claims, "c003")
        assert floor.tier == "LOW"
        assert floor.path == ("c002", "c001")
        assert floor.above is True

    def test_the_lower_tier_wins_over_the_shorter_path(self):
        claims = [_c("c001", "UNVERIFIED"), _c("c002", "HIGH", ["c001"]),
                  _c("c003", "LOW"), _c("c004", "HIGH", ["c003", "c002"])]
        floor = _floor(claims, "c004")
        assert (floor.tier, floor.path) == ("UNVERIFIED", ("c002", "c001"))

    def test_between_equal_tiers_the_shorter_path_wins(self):
        claims = [_c("c001", "LOW"), _c("c002", "HIGH", ["c001"]),
                  _c("c003", "LOW"), _c("c004", "HIGH", ["c002", "c003"])]
        assert _floor(claims, "c004").path == ("c003",)

    def test_between_equal_paths_the_first_listed_premise_wins(self):
        claims = [_c("c001", "LOW"), _c("c002", "LOW"),
                  _c("c003", "HIGH", ["c002", "c001"])]
        assert _floor(claims, "c003").path == ("c002",)

    def test_a_premise_s_own_tier_beats_its_equal_floor(self):
        claims = [_c("c001", "LOW"), _c("c002", "LOW", ["c001"]),
                  _c("c003", "HIGH", ["c002"])]
        assert _floor(claims, "c003").path == ("c002",)

    def test_a_claim_at_its_floor_is_not_above_it(self):
        claims = [_c("c001", "MEDIUM"), _c("c002", "MEDIUM", ["c001"])]
        assert _floor(claims, "c002").above is False

    def test_a_claim_below_its_floor_is_not_above_it(self):
        claims = [_c("c001", "HIGH"), _c("c002", "LOW", ["c001"])]
        floor = _floor(claims, "c002")
        assert (floor.tier, floor.above) == ("HIGH", False)

    def test_an_untiered_claim_is_never_above(self):
        claims = [_c("c001", "LOW"), _c("c002", None, ["c001"])]
        assert _floor(claims, "c002").above is False

    def test_an_untiered_premise_sets_nothing_but_passes_on_what_is_beneath(self):
        claims = [_c("c001", "LOW"), _c("c002", None, ["c001"]),
                  _c("c003", "HIGH", ["c002"])]
        floor = _floor(claims, "c003")
        assert (floor.tier, floor.path) == ("LOW", ("c002", "c001"))

    @pytest.mark.parametrize("tier", ["UNVERIFIED_COVERAGE", "bogus", 3, None])
    def test_a_tier_outside_the_claim_tiers_is_no_tier(self, tier):
        claims = [_c("c001"), _c("c002", "HIGH", ["c001"])]
        claims[0].confidence_tier = tier
        assert _floor(claims, "c002") is None

    def test_a_claim_with_no_premises_has_no_floor(self):
        assert _floor([_c("c001", "LOW")], "c001") is None

    def test_unverified_is_the_lowest_floor(self):
        claims = [_c("c001", "UNVERIFIED"), _c("c002", "LOW", ["c001"])]
        floor = _floor(claims, "c002")
        assert (floor.tier, floor.above) == ("UNVERIFIED", True)

    def test_a_long_chain_reaches_its_bottom_without_recursion(self):
        claims = [_c("c0", "UNVERIFIED")] + [
            _c(f"c{i}", "HIGH", [f"c{i - 1}"]) for i in range(1, 3000)]
        floor = _floor(claims, "c2999")
        assert floor.tier == "UNVERIFIED"
        assert len(floor.path) == 2999
        assert claim_graph.derive(claims)["c2999"].depth == 3000


# ===========================================================================
# ---- DG7: a cycle is reported, and no floor is taken through it ------------
# ===========================================================================

class TestCycles:
    def test_two_claims_resting_on_each_other_are_one_cycle(self):
        claims = [_c("c001", "LOW", ["c002"]), _c("c002", "HIGH", ["c001"])]
        assert claim_graph.cycles(claims) == [("c001", "c002")]

    def test_no_floor_is_taken_along_a_link_inside_the_cycle(self):
        claims = [_c("c001", "LOW", ["c002"]), _c("c002", "HIGH", ["c001"])]
        assert _floor(claims, "c001") is None
        assert _floor(claims, "c002") is None

    def test_a_link_leaving_the_cycle_still_counts(self):
        claims = [_c("c001", "UNVERIFIED"), _c("c002", "HIGH", ["c003", "c001"]),
                  _c("c003", "HIGH", ["c002"])]
        floor = _floor(claims, "c002")
        assert (floor.tier, floor.path) == ("UNVERIFIED", ("c001",))
        assert _floor(claims, "c003") is None

    def test_a_claim_resting_on_a_cycle_member_takes_its_tier_and_floor(self):
        claims = [_c("c001", "LOW"), _c("c002", "HIGH", ["c003", "c001"]),
                  _c("c003", "HIGH", ["c002"]), _c("c004", "HIGH", ["c003"])]
        floor = _floor(claims, "c004")
        assert floor.tier == "HIGH"
        assert floor.path == ("c003",)

    def test_cycles_are_listed_by_their_first_member_in_claim_order(self):
        claims = [_c("c001", on=["c004"]), _c("c002", on=["c003"]),
                  _c("c003", on=["c002"]), _c("c004", on=["c005"]),
                  _c("c005", on=["c001"])]
        assert claim_graph.cycles(claims) == [("c001", "c004", "c005"),
                                              ("c002", "c003")]

    def test_every_member_knows_its_cycle(self):
        claims = [_c("c001", on=["c002"]), _c("c002", on=["c001"]), _c("c003")]
        graph = claim_graph.derive(claims)
        assert graph["c001"].cycle == graph["c002"].cycle == ("c001", "c002")
        assert graph["c003"].cycle == ()

    def test_a_cycle_line_names_its_members(self):
        claims = [_c("c001", on=["c002"]), _c("c002", on=["c001"])]
        assert claim_graph.cycle_lines(claims) == [
            "Pass 2: claims 'c001', 'c002' rest on each other in a cycle; it "
            "is reported, not resolved, and no premise floor is taken "
            "through it."]

    def test_no_cycle_is_no_line(self):
        assert claim_graph.cycle_lines([_c("c001"), _c("c002", on=["c001"])]) == []


# ===========================================================================
# ---- What else the graph says ----------------------------------------------
# ===========================================================================

class TestTheGraph:
    def test_dependents_are_the_claims_resting_on_one_in_claim_order(self):
        claims = [_c("c001"), _c("c002", on=["c001"]), _c("c003", on=["c001"])]
        assert claim_graph.derive(claims)["c001"].dependents == ("c002", "c003")

    def test_depth_is_one_more_than_the_deepest_premise(self):
        claims = [_c("c001"), _c("c002", on=["c001"]),
                  _c("c003", on=["c002", "c001"]), _c("c004")]
        graph = claim_graph.derive(claims)
        assert [graph[c].depth for c in ("c001", "c002", "c003", "c004")] \
            == [1, 2, 3, 1]

    @pytest.mark.parametrize("mine, theirs, other", [
        ([1], [2], True), ([1, 2], [2, 3], False), ([], [2], False),
        ([1], [], False)])
    def test_a_link_between_candidates_is_marked_only_when_none_asserted_both(
            self, mine, theirs, other):
        claims = [_c("c001", asserted_by_candidates=theirs),
                  _c("c002", on=["c001"], asserted_by_candidates=mine)]
        premise = claim_graph.derive(claims)["c002"].premises[0]
        assert premise.other_candidates is other

    def test_dicts_and_claims_derive_the_same_graph(self):
        claims = [_c("c001", "LOW"), _c("c002", "HIGH", ["c001"]),
                  _c("c003", "MEDIUM", ["c002"])]
        assert (claim_graph.derive([vars(c) for c in claims])
                == claim_graph.derive(claims))

    def test_the_first_of_two_claims_sharing_an_id_is_the_one(self):
        claims = [_c("c001", "LOW"), _c("c001", "HIGH"),
                  _c("c002", "HIGH", ["c001"])]
        assert _floor(claims, "c002").tier == "LOW"

    @pytest.mark.parametrize("stored", ["c001", 7, None, [1, None], {"c001": 1}])
    def test_a_stored_value_pass_2_never_admits_is_ignored(self, stored):
        claims = [{"id": "c001", "confidence_tier": "LOW"},
                  {"id": "c002", "confidence_tier": "HIGH", "depends_on": stored}]
        node = claim_graph.derive(claims)["c002"]
        assert node.premises == () and node.floor is None

    def test_a_stored_self_link_and_unknown_link_are_ignored(self):
        claims = [{"id": "c001", "depends_on": ["c001", "c404"],
                   "confidence_tier": "HIGH"}]
        node = claim_graph.derive(claims)["c001"]
        assert node.premises == () and node.cycle == ()

    def test_deriving_changes_no_claim(self):
        claims = [_c("c001", "LOW"), _c("c002", "HIGH", ["c001"])]
        before = [dict(vars(c)) for c in claims]
        claim_graph.derive(claims)
        assert [vars(c) for c in claims] == before


# ===========================================================================
# ---- DG2: what the two text views show -------------------------------------
# ===========================================================================

class TestDescribe:
    def test_a_claim_above_its_floor_says_so_with_the_way_down(self):
        claims = [_c("c001", "LOW"), _c("c002", "HIGH", ["c001"]),
                  _c("c003", "MEDIUM", ["c002"])]
        lines = claim_graph.describe(claim_graph.derive(claims)["c003"])
        assert lines == [
            ("premises", "c002 HIGH"),
            ("premise floor",
             "LOW at c001, through c002; this claim is MEDIUM, above it")]

    def test_an_untiered_premise_and_another_candidate_s_are_said(self):
        claims = [_c("c001", asserted_by_candidates=[2]),
                  _c("c002", "LOW", ["c001"], asserted_by_candidates=[1])]
        assert claim_graph.describe(claim_graph.derive(claims)["c002"]) == [
            ("premises", "c001 untiered (asserted by other candidates)")]

    def test_a_cycle_member_says_its_cycle(self):
        claims = [_c("c001", "LOW", ["c002"]), _c("c002", "LOW", ["c001"])]
        assert claim_graph.describe(claim_graph.derive(claims)["c001"]) == [
            ("premises", "c002 LOW"),
            ("in a cycle of premises",
             "c001, c002; no floor is taken through it")]

    def test_a_claim_on_its_own_says_nothing(self):
        assert claim_graph.describe(claim_graph.derive([_c("c001")])["c001"]) == []
        assert claim_graph.describe(None) == []

    def test_an_id_cannot_break_its_line(self):
        claims = [_c("c\n001", "LOW"), _c("c002", "HIGH", ["c\n001"])]
        lines = claim_graph.describe(claim_graph.derive(claims)["c002"])
        assert all("\n" not in value for _, value in lines)

    def test_the_claims_view_shows_the_lines_under_the_claim(self):
        claims = [vars(_c("c001", "LOW")), vars(_c("c002", "HIGH", ["c001"]))]
        out = render_claims(claims)
        block = out[out.index("HIGH                 c002"):]
        assert "  premises: c001 LOW" in block
        assert "  premise floor: LOW at c001; this claim is HIGH, above it" \
            in block

    def test_the_claims_view_reads_a_stored_run_with_bad_links(self):
        out = render_claims([{"id": "c001", "depends_on": "c002",
                              "confidence_tier": "LOW", "text": "t"}])
        assert "premise" not in out

    def test_the_annotated_draft_shows_the_same_lines(self):
        run = PipelineRun(user_query="q")
        run.raw_response = "One fact. A conclusion."
        run.claims = [
            Claim(id="c001", text="One fact.", type="factual",
                  source_span="One fact.", confidence_tier="LOW"),
            Claim(id="c002", text="A conclusion.", type="synthesis",
                  source_span="A conclusion.", confidence_tier="MEDIUM",
                  depends_on=["c001"])]
        out = annotated_draft.render(run, "synthesis")
        entry = out[out.index("- **c002 MEDIUM**"):]
        assert "    - premises: c001 LOW\n" in entry
        assert ("    - premise floor: LOW at c001; this claim is MEDIUM, "
                "above it") in entry


# ===========================================================================
# ---- DG1: the field, the boundary, the allowlist and a resume --------------
# ===========================================================================

class TestTheField:
    def test_a_claim_rests_on_nothing_by_default(self):
        assert Claim(id="c1", text="t", type="factual").depends_on == []

    def test_pass_2_may_leave_it_out(self):
        validate("Pass 2", [{"id": "c001", "text": "t", "type": "factual"}])

    def test_a_link_naming_no_claim_passes_the_boundary(self):
        """DG4: what a link names is cleaned after, not refused here."""
        validate("Pass 2", [{"id": "c001", "text": "t", "type": "factual",
                             "depends_on": ["c404", "c001"]}])

    @pytest.mark.parametrize("value", ["c001", {"c001": 1}, 7, None])
    def test_a_value_that_is_not_a_list_is_refused(self, value):
        with pytest.raises(PayloadShapeError, match="depends_on"):
            validate("Pass 2", [{"id": "c001", "text": "t", "type": "factual",
                                 "depends_on": value}])

    @pytest.mark.parametrize("member", [1, None, ["c001"], True])
    def test_a_member_that_is_not_a_string_is_refused(self, member):
        with pytest.raises(PayloadShapeError, match="depends_on"):
            validate("Pass 2", [{"id": "c001", "text": "t", "type": "factual",
                                 "depends_on": [member]}])

    def test_a_resume_point_keeps_the_links(self):
        claims = resume._claims_from([vars(_c("c001")),
                                      vars(_c("c002", on=["c001"]))])
        assert claims[1].depends_on == ["c001"]

    def test_a_resume_point_written_before_the_field_reads_as_no_links(self):
        stored = vars(_c("c001"))
        del stored["depends_on"]
        assert resume._claims_from([stored])[0].depends_on == []

    def test_the_prompt_asks_for_the_links_on_every_claim(self):
        """DG1: what a link is, and the two it must not be, in Pass 2's own
        words -- the example alone shows the shape, not the rule."""
        from prompts.system_prompts import passes_prompts
        text = " ".join(passes_prompts["Pass 2"].split("\n\n---\n\n", 1)[1]
                        .split())
        assert ("For each claim, also list in `depends_on` the ids of the "
                "other claims in your list that it uses as premises") in text
        assert "rests on no other claim in the list gets an empty list" in text
        assert "never the claim's own id" in text
        assert "merely because it is about the same subject" in text

    def test_the_prompt_s_example_passes_the_boundary_with_nothing_dropped(self):
        """claim_extraction.md's own example is a payload Pass 2 accepts and
        whose links all resolve: a prompt that drifted from the spec would
        teach the model a shape the boundary refuses."""
        from prompts.system_prompts import passes_prompts
        # The pass's own text, after the shared preamble, which has a
        # ```json of its own.
        text = passes_prompts["Pass 2"].split("\n\n---\n\n", 1)[1]
        example = json.loads(text.split("```json", 1)[1].split("```", 1)[0])
        validate("Pass 2", example)
        claims = [Claim(**entry) for entry in example]
        assert claim_graph.clean_edges(claims) == []
        assert claims[1].depends_on == ["c001"]


# ===========================================================================
# ---- Through the pipeline ---------------------------------------------------
# ===========================================================================

def _payloads(pass_2):
    source = {"url": "https://www.nature.com/articles/x", "quote": "q",
              "similarity_score": 1.0, "authority_adjustment": 0.0,
              "authority_reason": ""}
    return {
        "Pass 0": json.dumps({"key_entities_or_subjects": ["x"],
                              "outline": ["o"]}),
        "Pass 1": "A holds. B holds. So C.",
        "Pass 2": json.dumps(pass_2),
        "Pass 3a": json.dumps([{"claim_id": c["id"], "sources": [source],
                                "status": "grounded"}
                               for c in pass_2 if c["type"] == "factual"]),
        "Pass 3b": json.dumps([{"claim_id": c["id"], "fallacies": [],
                                "contradictions": [], "severity": 0.0}
                               for c in pass_2 if c["type"] == "factual"]),
        "Pass 3c": json.dumps({"coverage_score": 0.9, "gaps": []}),
        "Pass 4": json.dumps({"per_claim_flags": {}}),
        "Final synthesis": "The report.",
    }


def _drive(mocker, pass_2):
    payloads = _payloads(pass_2)
    inputs = {}

    def answer(*, pass_input, pass_id, **_):
        inputs[pass_id] = pass_input
        return make_model_response(text=payloads[pass_id],
                                   usage={"input_tokens": 1,
                                          "output_tokens": 1})
    mocker.patch.object(RunAgentLoop, "stream_deep_research_mode",
                        side_effect=pass_stream(answer))
    run = run_pipeline(user_query="q", model="claude-test",
                       provider_name="ANTHROPIC")
    return run, inputs


_A = {"id": "C1", "text": "A holds.", "type": "factual", "entities": ["A"],
      "source_span": "A holds."}
_B = {"id": "C2", "text": "B holds.", "type": "factual", "entities": ["B"],
      "source_span": "B holds."}


class TestThroughThePipeline:
    def test_pass_2_s_links_reach_the_claims(self, mocker):
        run, _ = _drive(mocker, [_A, _B, {
            "id": "C3", "text": "So C.", "type": "synthesis", "entities": [],
            "source_span": "So C.", "depends_on": ["C1", "C2"]}])
        assert run.claims[2].depends_on == ["C1", "C2"]
        assert not any("premise link" in line for line in run.trace)

    def test_a_bad_link_is_dropped_and_traced_after_the_extraction_line(
            self, mocker):
        run, _ = _drive(mocker, [_A, {**_B, "depends_on": ["C9", "C2", "C1"]}])
        assert run.claims[1].depends_on == ["C1"]
        at = run.trace.index("Pass 2: extracted 2 claim(s).")
        assert run.trace[at + 1] == (
            "Pass 2: 2 premise link(s) name no other claim of this run "
            "('C2' -> 'C9', no such claim; 'C2' -> itself) -- dropped; the "
            "claims stand.")

    def test_a_cycle_is_traced_and_the_run_finishes(self, mocker):
        run, _ = _drive(mocker, [{**_A, "depends_on": ["C2"]},
                                 {**_B, "depends_on": ["C1"]}])
        assert ("Pass 2: claims 'C1', 'C2' rest on each other in a cycle; it "
                "is reported, not resolved, and no premise floor is taken "
                "through it.") in run.trace
        assert run.final_report

    def test_later_passes_are_shown_the_links(self, mocker):
        """DG5, the owner's choice: they ride with the rest of the claim."""
        _, inputs = _drive(mocker, [_A, {**_B, "depends_on": ["C1"]}])
        for pass_id in ("Pass 3a", "Pass 3b", "Pass 4", "Final synthesis"):
            assert '"depends_on": ["C1"]' in inputs[pass_id], pass_id

    def test_a_link_changes_no_tier(self, mocker):
        """DG2: display only. The same claims with and without links end on
        the same tiers and the same scores."""
        plain, _ = _drive(mocker, [_A, _B])
        linked, _ = _drive(mocker, [_A, {**_B, "depends_on": ["C1"]}])
        assert ([(c.confidence_tier, c.score_breakdown) for c in plain.claims]
                == [(c.confidence_tier, c.score_breakdown)
                    for c in linked.claims])
