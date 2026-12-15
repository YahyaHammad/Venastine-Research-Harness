"""ROADMAP_v4 §168 (ROADMAP_v3 §114): the falsification pass, Pass 5b.

What is pinned here is the part that is code: which claims are tested,
the pre-registered rule that decides whether a claim is routed (a found
falsifier with a quote verified verbatim against a source the run read),
that routing deducts nothing (FP2), and that a run with the pass off
shows every pass exactly what it did before (FP4: off until studied).
"""

import json

import pytest

import config
from core.loop import RunAgentLoop
from core.reasoning import falsification
from core.reasoning.base import Claim
from core.reasoning.payload_validation import PayloadShapeError, validate
from core.reasoning.source_corpus import SourceCorpus
from tests.conftest import pass_stream, run_pipeline
from tests.test_orchestrator import (
    _build_pass_mock,
    _clean_pipeline_payloads,
    _trace_line,
)

URL = "https://example.org/trial"
PAGE = ("The trial enrolled 4,000 adults over five years. It found no effect "
        "of the drug on mortality in adults over seventy.")
HELD = "no effect of the drug on mortality in adults over seventy"


def _corpus():
    corpus = SourceCorpus()
    corpus.add("fetch_url", {"url": URL, "content": PAGE, "offset": 0,
                             "chars_available": len(PAGE), "truncated": False})
    return corpus


def _claim(cid="C1", type_="factual", tier="HIGH"):
    return Claim(id=cid, text="The drug lowers mortality in older adults.",
                 type=type_, confidence_tier=tier)


def _falsifier(quote=HELD, url=URL, outcome="found", class_="contrary_observation"):
    return {"observation": "A trial in older adults that found no effect.",
            "class": class_, "outcome": outcome,
            "evidence": [{"url": url, "quote": quote}]}


def _entry(cid="C1", verdict=falsification.DISCONFIRMING, falsifiers=None):
    return {"claim_id": cid, "verdict": verdict,
            "falsifiers": [_falsifier()] if falsifiers is None else falsifiers,
            "reason": ""}


# ---------------------------------------------------------------------------
# ---- Which claims are tested ----------------------------------------------
# ---------------------------------------------------------------------------

class TestWhichClaimsAreTested:

    def test_factual_and_synthesis_claims_d1_would_let_through(self):
        claims = [_claim("C1", "factual", "HIGH"),
                  _claim("C2", "synthesis", "MEDIUM"),
                  _claim("C3", "speculative", "HIGH"),
                  _claim("C4", "factual", "LOW"),
                  _claim("C5", "factual", "UNVERIFIED")]
        assert [c.id for c in falsification.select(claims)] == ["C1", "C2"]

    def test_the_tested_tiers_are_the_ones_d1_does_not_flag(self):
        """LOW and UNVERIFIED already go to 6a; testing them too would
        spend the pass on claims the loop checks anyway."""
        from core.reasoning.confidence_scoring import FLAGGED_TIERS
        assert not falsification.TESTED_TIERS & FLAGGED_TIERS


# ---------------------------------------------------------------------------
# ---- The pre-registered rule ----------------------------------------------
# ---------------------------------------------------------------------------

class TestTheRuleIsCode:

    def _record(self, entry):
        return falsification.apply([_claim()], [entry], _corpus())["C1"]

    def test_a_found_falsifier_with_a_verified_quote_routes(self):
        record = self._record(_entry())
        assert record["routed"] is True
        assert record["falsifiers"][0]["evidence"][0]["quote_verified"] is True

    def test_a_quote_the_page_does_not_hold_routes_nothing(self):
        """False: the run holds the page and the span is not in it. The
        fabricated-objection case, which is why the model's verdict is
        recorded and not obeyed."""
        record = self._record(_entry(falsifiers=[
            _falsifier(quote="a large increase in mortality")]))
        assert record["verdict"] == falsification.DISCONFIRMING
        assert record["falsifiers"][0]["evidence"][0]["quote_verified"] is False
        assert record["routed"] is False

    def test_a_quote_from_a_page_never_read_routes_nothing(self):
        """None: nothing to check it against, so nothing is concluded."""
        record = self._record(_entry(falsifiers=[
            _falsifier(url="https://example.org/never-opened")]))
        assert record["falsifiers"][0]["evidence"][0]["quote_verified"] is None
        assert record["routed"] is False

    def test_a_verified_quote_on_a_falsifier_not_found_routes_nothing(self):
        record = self._record(_entry(verdict=falsification.NONE_FOUND,
                                     falsifiers=[_falsifier(outcome="not found")]))
        assert record["routed"] is False

    def test_the_model_verdict_does_not_decide(self):
        """A found, verified falsifier routes the claim even under a
        verdict that says nothing was found: the rule reads the evidence."""
        record = self._record(_entry(verdict=falsification.NONE_FOUND))
        assert record["verdict"] == falsification.NONE_FOUND
        assert record["routed"] is True

    def test_not_testable_is_recorded_and_routes_nothing(self):
        record = self._record({"claim_id": "C1", "verdict": falsification.NOT_TESTABLE,
                               "falsifiers": [], "reason": "a definition"})
        assert record == {"verdict": falsification.NOT_TESTABLE, "falsifiers": [],
                          "reason": "a definition", "routed": False}

    def test_an_unknown_class_is_kept_as_other_and_an_unknown_outcome_is_not_found(self):
        record = self._record(_entry(falsifiers=[
            _falsifier(class_="vibes", outcome="maybe")]))
        falsifier = record["falsifiers"][0]
        assert falsifier["class"] == falsification.OTHER_CLASS
        assert falsifier["outcome"] == falsification.NOT_FOUND
        assert record["routed"] is False

    def test_what_cannot_be_read_is_dropped_not_fatal(self):
        record = self._record(_entry(falsifiers=[
            {"observation": ""}, {"class": "overreach"},
            {"observation": "x", "outcome": "found", "evidence": "a string"},
            {"observation": "y", "outcome": "found",
             "evidence": [{"url": URL}, {"quote": HELD}, "z"]}]))
        assert [f["observation"] for f in record["falsifiers"]] == ["x", "y"]
        assert all(f["evidence"] == [] for f in record["falsifiers"])
        assert record["routed"] is False

    def test_an_answer_is_bounded(self):
        many = [_falsifier(quote="q" * 5000) for _ in range(20)]
        many[0]["evidence"] = [{"url": URL, "quote": "q"}] * 10
        record = self._record(_entry(falsifiers=many))
        assert len(record["falsifiers"]) == falsification.MAX_FALSIFIERS
        assert len(record["falsifiers"][0]["evidence"]) == falsification.MAX_EVIDENCE
        assert len(record["falsifiers"][1]["evidence"][0]["quote"]) == falsification.MAX_TEXT

    def test_first_answer_wins_and_unasked_claims_land_on_nothing(self):
        records = falsification.apply(
            [_claim()], [_entry(), _entry(verdict=falsification.NOT_TESTABLE,
                                          falsifiers=[]),
                         _entry(cid="C9")], _corpus())
        assert list(records) == ["C1"]
        assert records["C1"]["routed"] is True


# ---------------------------------------------------------------------------
# ---- What Pass 6a is told -------------------------------------------------
# ---------------------------------------------------------------------------

class TestWhat6aIsTold:

    def test_only_found_falsifiers_with_verified_quotes(self):
        records = falsification.apply([_claim()], [_entry(falsifiers=[
            _falsifier(),
            _falsifier(quote="a large increase in mortality"),
            _falsifier(outcome="not found")])], _corpus())
        feedback = falsification.revision_feedback(records, _claim())
        assert feedback == {"disconfirming": [{
            "observation": "A trial in older adults that found no effect.",
            "class": "contrary_observation",
            "evidence": [{"url": URL, "quote": HELD}]}]}

    def test_nothing_for_a_claim_it_did_not_route(self):
        records = falsification.apply([_claim()], [_entry(
            verdict=falsification.NONE_FOUND, falsifiers=[])], _corpus())
        assert falsification.revision_feedback(records, _claim()) is None
        assert falsification.revision_feedback({}, _claim()) is None

    def test_the_revision_request_carries_it_only_when_routed(self):
        from core.reasoning.orchestrator import _revision_request

        claim = _claim()
        records = falsification.apply([claim], [_entry()], _corpus())
        assert "falsification_feedback" in _revision_request(claim, records)
        assert "falsification_feedback" not in _revision_request(claim)
        assert "falsification_feedback" not in _revision_request(claim, {})

    def test_6a_prompt_explains_the_key_only_while_the_pass_is_on(self, monkeypatch):
        from prompts import system_prompts

        off = system_prompts.pass_prompt("Pass 6a")
        assert "falsification_feedback" not in off
        monkeypatch.setattr(config, "FALSIFICATION_PASS", True)
        on = system_prompts.pass_prompt("Pass 6a")
        assert "falsification_feedback" in on
        assert on.startswith(off.split("\n\n## ")[0][:200])
        for pass_id in system_prompts.passes_source_files:
            if pass_id != "Pass 6a":
                monkeypatch.setattr(config, "FALSIFICATION_PASS", False)
                before = system_prompts.pass_prompt(pass_id)
                monkeypatch.setattr(config, "FALSIFICATION_PASS", True)
                assert system_prompts.pass_prompt(pass_id) == before, pass_id


# ---------------------------------------------------------------------------
# ---- The payload's shape ---------------------------------------------------
# ---------------------------------------------------------------------------

class TestThePayloadShape:

    def test_a_well_formed_answer_passes(self):
        validate("Pass 5b", [_entry()], claim_ids=["C1"])

    @pytest.mark.parametrize("payload", [
        {"claim_id": "C1"},
        [{"claim_id": "C1"}],
        [{"claim_id": "C1", "verdict": "probably false"}],
        [{"claim_id": "C1", "verdict": falsification.NONE_FOUND,
          "falsifiers": "none"}],
        [{"claim_id": "C1", "verdict": falsification.NONE_FOUND,
          "falsifiers": ["a string"]}],
        [{"claim_id": "1", "verdict": falsification.NONE_FOUND}],
    ])
    def test_an_answer_the_apply_step_cannot_read_is_sent_back(self, payload):
        with pytest.raises(PayloadShapeError):
            validate("Pass 5b", payload, claim_ids=["C1"])


# ---------------------------------------------------------------------------
# ---- In the pipeline ------------------------------------------------------
# ---------------------------------------------------------------------------

def _run(mocker, payloads, verified=True):
    """The clean pipeline with Pass 5b's answer queued. The mock pipeline
    retrieves nothing, so the quote check is stood in for: the rule itself
    is pinned against a real corpus above."""
    mocker.patch.object(falsification, "verify_quote",
                        lambda quote, url, corpus: verified)
    call_log, inputs = [], {}
    inner = _build_pass_mock(call_log, payloads)

    def side_effect(*, pass_input, model, pass_id, provider_name="ANTHROPIC", **kwargs):
        inputs.setdefault(pass_id, []).append(pass_input)
        return inner(pass_input=pass_input, model=model, pass_id=pass_id,
                     provider_name=provider_name, **kwargs)

    mocker.patch.object(RunAgentLoop, "stream_deep_research_mode",
                        side_effect=pass_stream(side_effect))
    run = run_pipeline(user_query="test", model="m", provider_name="ANTHROPIC")
    return run, call_log, inputs


class TestHowItLooks:
    """FP5, the owner's pick of 2026-12-15: the run's sources first (A) by
    default, the web for every observation (B) as a setting."""

    def test_the_schema_offers_exactly_the_two_modes(self):
        from typing import get_args

        import config_schema
        assert set(get_args(config_schema.FalsificationSearch)) == falsification.SEARCH_MODES

    def test_the_run_s_sources_are_listed_with_their_titles(self):
        text = falsification.pass_input("q", [_claim()], _corpus())
        listed = json.loads(text.split("Sources this run read:\n", 1)[1].split("\n\n", 1)[0])
        assert [s["url"] for s in listed] == [URL]
        assert falsification.HOW_TO_LOOK[falsification.SOURCES_FIRST] in text

    def test_no_corpus_lists_none_and_an_unknown_mode_reads_as_a(self):
        text = falsification.pass_input("q", [_claim()], None, search="nonsense")
        assert "Sources this run read:\n[]" in text
        assert falsification.HOW_TO_LOOK[falsification.SOURCES_FIRST] in text

    def test_the_list_is_bounded(self):
        corpus = SourceCorpus()
        for i in range(falsification.MAX_SOURCES + 5):
            url = f"https://example.org/p{i:03d}"
            corpus.add("fetch_url", {"url": url, "content": PAGE, "offset": 0,
                                     "chars_available": len(PAGE), "truncated": False})
        text = falsification.pass_input("q", [_claim()], corpus)
        listed = json.loads(text.split("Sources this run read:\n", 1)[1].split("\n\n", 1)[0])
        assert len(listed) == falsification.MAX_SOURCES


class TestInThePipeline:

    def test_off_by_default_and_nothing_changes(self, mocker):
        assert config.FALSIFICATION_PASS is False
        run, call_log, inputs = _run(mocker, _clean_pipeline_payloads())
        assert "Pass 5b" not in call_log
        assert run.falsification == {}
        assert not any(line.startswith("Pass 5b") for line in run.trace)
        assert "falsification" not in inputs["Pass 4"][0]
        assert "with disconfirming evidence" not in _trace_line(run, "D1:")

    def test_a_routed_claim_is_revised_once_and_keeps_its_tier(self, mocker, monkeypatch):
        """FP2 end to end: C2 had a found, verified falsifier; it goes to
        6a with the evidence, 6b re-checks it, it stays HIGH and leaves."""
        monkeypatch.setattr(config, "FALSIFICATION_PASS", True)
        payloads = _clean_pipeline_payloads()
        payloads["Pass 5b"] = json.dumps([
            {"claim_id": "C1", "verdict": falsification.NONE_FOUND,
             "falsifiers": [_falsifier(outcome="not found")]},
            _entry("C2"),
            {"claim_id": "C3", "verdict": falsification.NOT_TESTABLE,
             "falsifiers": [], "reason": "too broad"},
        ])
        payloads["Pass 6a"] = [json.dumps(
            [{"claim_id": "C2", "revised_text": "This threatens RSA."}])]
        payloads["Pass 6b"] = [json.dumps({
            "grounding": [{"claim_id": "C2", "status": "grounded",
                           "sources": json.loads(payloads["Pass 3a"])[1]["sources"]}],
            "critic": [{"claim_id": "C2", "fallacies": [], "contradictions": [],
                        "severity": 0.0}]})]
        run, call_log, inputs = _run(mocker, payloads)

        assert call_log.index("Pass 4") < call_log.index("Pass 5b") < call_log.index("Pass 6a")
        assert call_log.count("Pass 6a") == 1
        batch = json.loads(inputs["Pass 6a"][0])
        assert [e["claim"]["id"] for e in batch] == ["C2"]
        assert batch[0]["falsification_feedback"]["disconfirming"][0]["evidence"] == [
            {"url": URL, "quote": HELD}]
        assert "falsification" not in batch[0]["claim"]
        c2 = run.claim_by_id("C2")
        assert c2.confidence_tier == "HIGH" and c2.retry_count == 1
        assert {cid: r["verdict"] for cid, r in run.falsification.items()} == {
            "C1": falsification.NONE_FOUND, "C2": falsification.DISCONFIRMING,
            "C3": falsification.NOT_TESTABLE}
        assert _trace_line(run, "Pass 5b:") == (
            "Pass 5b: tested 3 of 3 claim(s): 1 disconfirming evidence found, "
            "1 searched, none found, 1 not testable as stated; 1 routed to "
            "revision with a verified quote.")
        assert _trace_line(run, "D1:") == (
            "D1: 1 claim(s) flagged for revision (1 with disconfirming "
            "evidence), 2 already clean.")

    def test_an_unverified_objection_costs_the_claim_nothing(self, mocker, monkeypatch):
        """The control: the same answer with no quote verified routes
        nothing, so the mock (which has no 6a answers) is never asked."""
        monkeypatch.setattr(config, "FALSIFICATION_PASS", True)
        payloads = _clean_pipeline_payloads()
        payloads["Pass 5b"] = json.dumps([_entry("C2")])
        run, call_log, _ = _run(mocker, payloads, verified=None)
        assert "Pass 6a" not in call_log
        assert run.falsification["C2"]["routed"] is False
        assert run.claim_by_id("C2").confidence_tier == "HIGH"

    def test_the_pass_runs_on_the_critic_model(self, mocker, monkeypatch):
        monkeypatch.setattr(config, "FALSIFICATION_PASS", True)
        mocker.patch.dict(config.__dict__, {
            "CRITIC_MODEL": {"provider_name": "OPENAI", "model": "critic-m"}})
        payloads = _clean_pipeline_payloads()
        payloads["Pass 5b"] = json.dumps([])
        seen = {}
        inner = _build_pass_mock([], payloads)

        def side_effect(*, pass_input, model, pass_id, provider_name="ANTHROPIC", **kwargs):
            seen[pass_id] = (model, provider_name)
            return inner(pass_input=pass_input, model=model, pass_id=pass_id,
                         provider_name=provider_name, **kwargs)

        mocker.patch.object(RunAgentLoop, "stream_deep_research_mode",
                            side_effect=pass_stream(side_effect))
        run_pipeline(user_query="test", model="m", provider_name="ANTHROPIC")
        assert seen["Pass 5b"] == ("critic-m", "OPENAI")
        assert seen["Pass 4"] == ("m", "ANTHROPIC")

    def test_the_setting_is_recorded_only_when_on(self, mocker, monkeypatch):
        run, _, _ = _run(mocker, _clean_pipeline_payloads())
        assert "passes" not in run.settings_history[0]["settings"]
        monkeypatch.setattr(config, "FALSIFICATION_PASS", True)
        payloads = _clean_pipeline_payloads()
        payloads["Pass 5b"] = json.dumps([])
        run, _, _ = _run(mocker, payloads)
        assert run.settings_history[0]["settings"]["passes"] == {
            "falsification": True,
            "falsification_search": falsification.SOURCES_FIRST}

    def test_the_pass_is_told_how_to_look_and_what_the_run_read(self, mocker, monkeypatch):
        """FP5: A by default, B when set, and the same input otherwise."""
        monkeypatch.setattr(config, "FALSIFICATION_PASS", True)
        assert config.FALSIFICATION_SEARCH == falsification.SOURCES_FIRST
        for mode in (falsification.SOURCES_FIRST, falsification.EVERY_CLAIM):
            monkeypatch.setattr(config, "FALSIFICATION_SEARCH", mode)
            payloads = _clean_pipeline_payloads()
            payloads["Pass 5b"] = json.dumps([])
            _, _, inputs = _run(mocker, payloads)
            text = inputs["Pass 5b"][0]
            assert falsification.HOW_TO_LOOK[mode] in text
            other = ({falsification.SOURCES_FIRST, falsification.EVERY_CLAIM} - {mode}).pop()
            assert falsification.HOW_TO_LOOK[other] not in text
            assert "Sources this run read:" in text

