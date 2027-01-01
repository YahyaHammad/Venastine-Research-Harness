"""
test_finite_numbers.py

ROADMAP_v3 §117 (batch 290): a number a model sends is a number only if the
pipeline can do arithmetic with it, and a cited URL the normalizer cannot
parse is a key that matches nothing, not a failed run.

`json.loads` reads `NaN`, `Infinity` and `1e400` as floats with no finite
value, and a long run of digits as an integer no float can hold, all from a
reply that parsed. Before this batch:

  - a NaN similarity, authority adjustment or critic severity was FULL
    credit, because NaN compares false with everything and
    `max(0.0, min(1.0, nan))` is 1.0; a NaN severity tiered a claim HIGH
    where 0.9 tiered it LOW, and a NaN adjustment wrote `NaN` into
    03_grounding.json, which is not JSON;
  - `float()` of the long integer raised OverflowError out of Pass 3a's
    scoring and out of Pass 5, which make no model call and have nothing to
    retry;
  - a citation whose port was `:abc` or `:99999` raised ValueError out of
    `normalize_url`, and an IPv6 host lost its brackets, so the key raised
    when normalized again.

What this file holds, by decision:

  NF1  one definition of a usable number, `finite_number`, read by the
       payload boundary (a typed field that fails it is refused and asked
       again), by the source scorer (a source's number that fails it is
       unusable: similarity 0, no adjustment, a trace line) and by Pass 5
  NF2  a URL the normalizer cannot parse, a bad port included, is kept as
       it was sent and matches nothing; an IPv6 host keeps its brackets
  NF3  the rule covers every number a model sends, the critic's severity
       in Pass 3b and Pass 6b included

The pipeline tests at the bottom drive raw reply TEXT through the real
parser, payload check, apply, scorer, Pass 5 and artifact writer, with only
the model's answers canned.

`finite_number` is looked up when a test runs rather than imported, so the
file collects against the code before the batch and every test there fails
on an assertion.
"""

import json
from types import SimpleNamespace

import pytest

import config
from core.loop import RunAgentLoop
from core.reasoning import (
    confidence_scoring,
    orchestrator,
    payload_validation,
    source_scoring,
)
from core.reasoning.base import Claim, PipelineRun
from core.reasoning.confidence_scoring import score_claim, source_quality
from core.reasoning.json_retry import parse_json_response
from core.reasoning.output_writer import write_run_artifacts
from core.reasoning.payload_validation import PayloadShapeError, validate
from core.reasoning.source_corpus import SourceCorpus, normalize_url
from core.reasoning.source_scoring import score_grounding_sources
from tests.conftest import make_model_response, pass_stream, well_shaped

LONG = "1" * 400          # a JSON integer no float can hold
UNUSABLE = ["NaN", "Infinity", "-Infinity", "1e400", "-1e400", LONG]


def finite_number(value):
    """The batch's one definition, found at call time (see the docstring)."""
    found = getattr(payload_validation, "finite_number", None)
    assert found is not None, "payload_validation has no finite_number"
    return found(value)


def _parsed(token: str):
    """What the pipeline's own parser makes of `token` as a JSON value."""
    return parse_json_response('{"v": ' + token + "}")["v"]


def _strict(text: str):
    """JSON as RFC 8259 has it: no NaN, no Infinity."""
    def refuse(name):
        raise AssertionError(f"{name} is not JSON")
    return json.loads(text, parse_constant=refuse)


# ===========================================================================
# ---- NF1: the one definition ----------------------------------------------
# ===========================================================================

class TestTheDefinition:

    @pytest.mark.parametrize("token", UNUSABLE)
    def test_what_the_parser_hands_back_is_not_a_number(self, token):
        assert finite_number(_parsed(token)) is None

    @pytest.mark.parametrize("value", [True, False, "0.5", None, [0.5],
                                       {"v": 1}])
    def test_nor_is_anything_that_was_never_one(self, value):
        assert finite_number(value) is None

    @pytest.mark.parametrize("token,expected", [
        ("0.5", 0.5), ("0", 0.0), ("1", 1.0), ("-0.15", -0.15),
        ("1e300", 1e300), ("1" * 300, float("1" * 300))])
    def test_a_finite_number_comes_back_as_a_float(self, token, expected):
        number = finite_number(_parsed(token))
        assert number == expected
        assert type(number) is float

    def test_every_reader_reads_this_one(self):
        """Three places ask "is this a number", and the boundary is the
        one the other two stand behind; one function means they cannot
        come to disagree."""
        defined = getattr(payload_validation, "finite_number", None)
        assert defined is not None
        assert getattr(source_scoring, "finite_number", None) is defined
        assert getattr(confidence_scoring, "finite_number", None) is defined
        assert source_scoring._as_number(_parsed("NaN")) is None


# ===========================================================================
# ---- NF1, NF3: the payload boundary ---------------------------------------
# ===========================================================================

class TestTheBoundaryRefusesIt:

    @pytest.mark.parametrize("token", UNUSABLE)
    def test_a_pass_3b_severity(self, token):
        payload = parse_json_response(
            '[{"claim_id": "c1", "severity": ' + token + "}]")
        with pytest.raises(PayloadShapeError, match="severity"):
            validate("Pass 3b", payload, claim_ids=["c1"])

    def test_a_pass_6b_severity(self):
        payload = parse_json_response(
            '{"grounding": [], "critic": [{"claim_id": "c1", '
            '"severity": NaN}]}')
        with pytest.raises(PayloadShapeError, match="not a finite number"):
            validate("Pass 6b", payload, claim_ids=["c1"])

    @pytest.mark.parametrize("token,why", [
        ("NaN", "which is not a finite number; expected number"),
        ("1e400", "which is not a finite number; expected number"),
        (LONG, "which is too large a number; expected number")])
    def test_the_message_says_why(self, token, why):
        """"which is number; expected number" would tell a model nothing."""
        payload = parse_json_response(
            '[{"claim_id": "c1", "severity": ' + token + "}]")
        with pytest.raises(PayloadShapeError) as caught:
            validate("Pass 3b", payload, claim_ids=["c1"])
        assert why in str(caught.value)

    def test_a_member_is_checked_too(self):
        """Pass 2's `asserted_by_candidates` members are declared ints."""
        payload = parse_json_response(
            '[{"id": "c1", "text": "t", "type": "factual", '
            '"asserted_by_candidates": [1, ' + LONG + "]}]")
        with pytest.raises(PayloadShapeError, match="too large a number"):
            validate("Pass 2", payload)

    @pytest.mark.parametrize("token", ["0", "0.9", "1"])
    def test_a_finite_severity_still_passes(self, token):
        validate("Pass 3b", parse_json_response(
            '[{"claim_id": "c1", "severity": ' + token + "}]"),
            claim_ids=["c1"])


class TestWhatTheBoundaryIsFor:
    """The consequence the refusal prevents, at the code that reads it."""

    def _scored(self, severity):
        claim = Claim(id="c1", text="t", type="factual")
        claim.grounding_status = "grounded"
        claim.critic_severity = severity
        return score_claim(claim)

    @pytest.mark.parametrize("severity", ["NaN", LONG], ids=["nan", "long"])
    def test_a_severity_that_is_no_number_scores_as_the_harshest(self, severity):
        """It was the best score there is, and a crash. The boundary still
        asks again; this is what a value that came another way gets."""
        tier, breakdown = self._scored(_parsed(severity))
        assert (tier, breakdown["raw_score"]) == (
            self._scored(1.0)[0], self._scored(1.0)[1]["raw_score"])
        assert breakdown["out_of_range_critic_severity"] == "not a number"


# ===========================================================================
# ---- NF1: the source scorer -----------------------------------------------
# ===========================================================================

def _run(*sources):
    run = PipelineRun(user_query="q")
    claim = Claim(id="c001", text="A factual claim.", type="factual")
    claim.grounding_status = "grounded"
    claim.grounding_sources = list(sources)
    run.claims = [claim]
    return run


def _source(**fields):
    """A source as Pass 3a sends it, parsed from TEXT so a NaN arrives the
    way the parser hands it over."""
    body = {"url": '"https://example.com/p"', "quote": '"a passage"',
            "similarity_score": "0.8", "authority_reason": '""'}
    body.update(fields)
    return parse_json_response(
        "{" + ", ".join(f'"{k}": {v}' for k, v in body.items()) + "}")


def _scored(run):
    score_grounding_sources(run)
    return run.claims[0].grounding_sources[0]


def _trace(run):
    return "\n".join(run.trace)


class TestTheScorerReadsItAsUnusable:

    @pytest.mark.parametrize("token", UNUSABLE)
    def test_a_similarity(self, token):
        run = _run(_source(similarity_score=token))
        scored = _scored(run)
        assert scored["similarity_score"] == 0.0
        assert scored["similarity_score_llm"] is None
        assert "gave no usable similarity_score" in _trace(run)

    @pytest.mark.parametrize("token", UNUSABLE)
    def test_an_authority_adjustment_with_a_reason(self, token):
        run = _run(_source(authority_adjustment=token,
                           authority_reason='"primary source"'))
        scored = _scored(run)
        assert scored["authority_adjustment"] == 0.0
        assert scored["authority_reason"] == ""
        assert scored["authority_score"] == scored["authority_base"]
        assert ("adjusted authority by something that is not a number, so "
                "it was dropped") in _trace(run)

    def test_a_string_adjustment_is_said_too(self):
        run = _run(_source(authority_adjustment='"lots"',
                           authority_reason='"because"'))
        assert _scored(run)["authority_adjustment"] == 0.0
        assert "adjusted authority by something that is not a number" \
            in _trace(run)

    def test_an_absent_adjustment_is_not_a_coercion(self):
        run = _run(_source())
        assert _scored(run)["authority_adjustment"] == 0.0
        assert "adjusted authority" not in _trace(run)

    def test_a_finite_number_outside_the_range_is_still_clamped(self):
        """The clamp is unchanged for the numbers it was written for."""
        run = _run(_source(similarity_score="1.5"))
        assert _scored(run)["similarity_score"] == 1.0
        assert "gave a similarity_score outside 0-1" in _trace(run)

    def test_what_it_writes_is_json(self):
        run = _run(_source(similarity_score="NaN",
                           authority_adjustment="NaN",
                           authority_reason='"why"'))
        score_grounding_sources(run)
        _strict(json.dumps(run.claims[0].grounding_sources))


class TestPass5ReadsTheSameRule:

    def test_a_nan_source_still_earns_nothing(self):
        """A control: `max(0.0, nan)` was 0.0 here before, by argument
        order. Now it is skipped, which gives the same answer for a reason
        that does not depend on the order."""
        claim = Claim(id="c1", text="t", type="factual")
        claim.grounding_sources = [
            {"authority_score": _parsed("NaN"),
             "similarity_score": _parsed("NaN")}]
        assert source_quality(claim, scored=True) == 0.0

    def test_a_long_integer_is_skipped_not_raised(self):
        claim = Claim(id="c1", text="t", type="factual")
        claim.grounding_sources = [
            {"authority_score": _parsed(LONG), "similarity_score": 0.5},
            {"authority_score": 0.9, "similarity_score": 0.5}]
        assert source_quality(claim, scored=True) > 0.0

    @pytest.mark.parametrize("token", ["NaN", "1e400", LONG])
    def test_an_unusable_similarity_beside_a_usable_authority(self, token):
        """Each of the two is checked: a source whose similarity alone is
        unusable is skipped, so the claim is worth what its other source
        is worth. Before, `1e400` was full relevance and the long integer
        raised."""
        claim = Claim(id="c1", text="t", type="factual")
        claim.grounding_sources = [
            {"authority_score": 0.9, "similarity_score": _parsed(token)},
            {"authority_score": 0.9, "similarity_score": 0.5}]
        alone = Claim(id="c2", text="t", type="factual")
        alone.grounding_sources = [claim.grounding_sources[1]]
        assert source_quality(claim, scored=True) == \
            source_quality(alone, scored=True)


# ===========================================================================
# ---- NF2: a URL the normalizer cannot parse -------------------------------
# ===========================================================================

class TestAUrlItCannotParse:

    @pytest.mark.parametrize("url", [
        "http://example.com:abc/x", "http://example.com:99999/x",
        "https://example.com:-1/x", "http://[::1/x"])
    def test_is_kept_as_it_was_sent(self, url):
        assert normalize_url(f"  {url} ") == url

    @pytest.mark.parametrize("url,key", [
        ("http://[::1]:8080/a", "http://[::1]:8080/a"),
        ("http://[2001:DB8::1]/a", "http://[2001:db8::1]/a"),
        ("https://[2001:db8::1]:443/", "https://[2001:db8::1]"),
        ("HTTP://Example.COM:80/", "http://example.com"),
        ("https://example.com:8443/p?q=1#f", "https://example.com:8443/p?q=1")])
    def test_a_key_is_its_own_normalization(self, url, key):
        assert normalize_url(url) == key
        assert normalize_url(key) == key

    def test_the_corpus_matches_nothing_for_it_and_does_not_raise(self):
        corpus = SourceCorpus()
        assert corpus.get("http://example.com:abc/x") is None

    def test_the_scorer_keeps_the_source(self):
        """Kept, with its host's authority and nothing to check its quote
        against, like any URL the run never fetched."""
        run = _run(_source(url='"http://example.com:abc/x"'))
        score_grounding_sources(run, corpus=SourceCorpus())
        scored = run.claims[0].grounding_sources[0]
        assert scored["url"] == "http://example.com:abc/x"
        assert scored["quote_verified"] is None
        assert scored["authority_class"] == "unknown"
        assert "dropped" not in _trace(run)


# ===========================================================================
# ---- The pipeline, from reply text ----------------------------------------
# ===========================================================================

_CLAIM = '[{"id": "c001", "text": "The sky is blue.", "type": "factual"}]'
_GROUNDING = (
    '[{"claim_id": "c001", "status": "grounded", "sources": ['
    '{"url": "https://example.com:abc/page", "quote": "blue", '
    '"similarity_score": NaN, "authority_adjustment": NaN, '
    '"authority_reason": "primary"}, '
    '{"url": "http://[2001:db8::1]/a", "quote": "q", '
    '"similarity_score": 1e400, "authority_adjustment": ' + LONG + ', '
    '"authority_reason": "big"}]}]')


@pytest.fixture
def pipeline(mocker, fake_storage, tmp_path):
    """The real orchestrator with each pass's REPLY TEXT canned, so every
    number is read by the parser, the payload check and the readers the
    way a model's would be. `answers` maps a pass to its replies in order;
    a pass not named gets its smallest well-shaped answer."""
    mocker.patch.object(config, "OUTPUT_DIR", str(tmp_path))
    statuses = []
    real_update = orchestrator.update_pipeline_run

    def spy(run_id, run, status=None):
        if status is not None:
            statuses.append((status, run))
        return real_update(run_id, run, status=status)

    mocker.patch.object(orchestrator, "update_pipeline_run", side_effect=spy)

    def drive(answers):
        queues = {pid: list(texts) for pid, texts in answers.items()}
        inputs = {}

        def route(**kw):
            pid = kw["pass_id"]
            # A corrective arrives as `follow_up`, in the pass's own thread
            # (ROADMAP_v3 §99, SR1); the first attempt as `pass_input`.
            inputs.setdefault(pid, []).append(
                kw.get("follow_up") or kw.get("pass_input"))
            queue = queues.get(pid)
            if queue:
                text = queue.pop(0) if len(queue) > 1 else queue[0]
            elif pid in ("Pass 1", "Final synthesis"):
                text = "Prose."
            else:
                text = well_shaped(pid)
            return pass_stream(make_model_response(text=text))(**kw)

        mocker.patch.object(RunAgentLoop, "stream_deep_research_mode",
                            side_effect=route)
        events, error = [], None
        try:
            for event in orchestrator.stream_deep_research_pipeline(
                    user_query="q?", model="m", provider_name="TESTV1"):
                events.append(event)
        except Exception as exc:  # noqa: BLE001 -- the test reads it
            error = exc
        run = statuses[-1][1] if statuses else None
        return SimpleNamespace(error=error, statuses=statuses, inputs=inputs,
                               run=run, out=tmp_path)
    return drive


class TestThePipeline:

    def test_a_run_whose_grounding_carries_them_completes(self, pipeline):
        result = pipeline({"Pass 2": [_CLAIM], "Pass 3a": [_GROUNDING]})
        assert result.error is None, result.error
        assert [s for s, _ in result.statuses] == ["complete"]
        sources = result.run.claims[0].grounding_sources
        assert [s["url"] for s in sources] == [
            "https://example.com:abc/page", "http://[2001:db8::1]/a"]
        for scored in sources:
            assert scored["similarity_score"] == 0.0
            assert scored["authority_adjustment"] == 0.0
            assert scored["authority_score"] == scored["authority_base"]
        trace = "\n".join(result.run.trace)
        assert "2 source(s) gave no usable similarity_score" in trace
        assert "2 source(s) adjusted authority by something that is not a " \
               "number" in trace

    def test_every_artifact_it_writes_is_json(self, pipeline):
        """Written by the writer both shells call once a run completes."""
        result = pipeline({"Pass 2": [_CLAIM], "Pass 3a": [_GROUNDING]})
        assert result.error is None, result.error
        write_run_artifacts(result.run)
        written = list(result.out.rglob("*.json"))
        assert any(p.name == "03_grounding.json" for p in written)
        for path in written:
            _strict(path.read_text(encoding="utf-8"))

    def test_a_nan_severity_is_asked_again_not_scored_high(self, pipeline):
        result = pipeline({
            "Pass 2": [_CLAIM],
            "Pass 3a": ['[{"claim_id": "c001", "status": "grounded", '
                        '"sources": []}]'],
            "Pass 3b": ['[{"claim_id": "c001", "severity": NaN}]',
                        '[{"claim_id": "c001", "severity": 0.9}]'],
        })
        assert result.error is None, result.error
        assert len(result.inputs["Pass 3b"]) == 2
        assert "not a finite number" in result.inputs["Pass 3b"][1]
        claim = result.run.claims[0]
        assert claim.critic_severity == 0.9
        assert claim.confidence_tier != "HIGH"

    def test_a_long_severity_is_asked_again_not_raised(self, pipeline):
        result = pipeline({
            "Pass 2": [_CLAIM],
            "Pass 3b": ['[{"claim_id": "c001", "severity": ' + LONG + "}]",
                        '[{"claim_id": "c001", "severity": 0.2}]'],
        })
        assert result.error is None, result.error
        assert "too large a number" in result.inputs["Pass 3b"][1]
        assert result.run.claims[0].critic_severity == 0.2
