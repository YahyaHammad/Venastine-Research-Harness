"""ME1 compares stored claims through the configured embeddings path."""

from uuid import UUID

import pytest

from core import client
from core.client import EmbeddingError, EmbeddingResult
from core.reasoning import pipeline_storage, run_settings, run_variance
from core.reasoning.source_scoring import EmbeddingScorer


def _run(number, claims, *, settings=None, status="complete", question="A question"):
    return {"id": UUID(int=number), "user_query": question, "status": status,
            "claims": claims, "settings_history": settings or []}


def _claim(text, *, tier="HIGH", identifier="c001"):
    return {"id": identifier, "text": text, "confidence_tier": tier}


def _stored(monkeypatch, *runs):
    monkeypatch.setattr(run_variance, "stored_run", {str(i + 1): r for i, r in enumerate(runs)}.__getitem__)


def test_reports_overlap_tier_agreement_and_rare_claims(monkeypatch):
    settings = [{"kind": "start", "settings": {"model": "example"}}]
    _stored(monkeypatch, _run(1, [_claim("Claim A"), _claim("Rare claim", identifier="c002")],
                             settings=settings),
            _run(2, [_claim("Paraphrase of A", tier="LOW")], settings=settings),
            _run(3, [_claim("Claim A")], settings=settings))

    seen = []
    def embed(_provider, _model, texts, **_kwargs):
        seen.extend(texts)
        return EmbeddingResult(vectors=[[0, 1] if text == "Rare claim" else [1, 0]
                                        for text in texts])

    monkeypatch.setattr("core.client.embed_texts", embed)
    monkeypatch.setattr(run_variance, "make_scorer", lambda: EmbeddingScorer("OPENAI", "example"))
    report = run_variance.compare(["3", "1", "2"])
    assert seen == ["Claim A", "Rare claim", "Paraphrase of A"]
    assert "Matching settings recorded for every run." in report
    assert "overlap 1/2 (50.0%)  tier agreement 0/1 (0.0%)" in report
    assert "overlap 1/1 (100.0%)" in report
    assert "Run 1 c002 (1/3 runs)  Rare claim" in report


def test_recorded_settings_mismatch_cannot_be_overridden(monkeypatch):
    _stored(monkeypatch, _run(1, [], settings=[
        {"kind": "start", "settings": {"compaction": {"strength": 1}}},
        {"kind": "resume", "settings": {"compaction": {"strength": 2}}},
    ]), _run(2, []))
    with pytest.raises(run_variance.ComparisonError, match=r"Stored settings differ.*compaction"):
        run_variance.compare(["1", "2"], same_config=True)


def test_legacy_settings_confirmation_and_embedder_failure(monkeypatch):
    _stored(monkeypatch, _run(1, [_claim("First")]), _run(2, [_claim("Second")]))
    with pytest.raises(run_variance.ComparisonError, match="--same-config"):
        run_variance.compare(["1", "2"])

    def unavailable(*_args, **_kwargs):
        raise EmbeddingError("testing provider outage")

    monkeypatch.setattr("core.client.embed_texts", unavailable)
    monkeypatch.setattr(run_variance, "make_scorer", lambda: EmbeddingScorer("OPENAI", "example"))
    with pytest.raises(run_variance.ComparisonError, match="testing provider outage"):
        run_variance.compare(["1", "2"], same_config=True)


def test_crossed_matches_count_both_claims():
    assert run_variance._pairs([[0, 1], [0]]) == {0: 1, 1: 0}


def test_cutoff_override_does_not_override_wording_checks(monkeypatch):
    _stored(monkeypatch, _run(1, [_claim("Output increased by 25%.")]),
            _run(2, [_claim("The original output was 20% smaller."),
                     _claim("Output increased by 20%.", identifier="c002"),
                     _claim("Output did not increase by 25%.", identifier="c003")]))

    def embed(_provider, _model, texts, **_kwargs):
        vectors = [[0.8, 0.6] if "original" in text else [1, 0] for text in texts]
        return EmbeddingResult(vectors=vectors)

    monkeypatch.setattr(client, "embed_texts", embed)
    monkeypatch.setattr(run_variance, "make_scorer", lambda: EmbeddingScorer("OPENAI", "example"))
    assert "overlap 0/4" in run_variance.compare(["1", "2"], same_config=True)
    report = run_variance.compare(["1", "2"], same_config=True, min_similarity=0.75)
    assert "Minimum cosine 0.75" in report
    assert "overlap 1/3" in report
    assert run_variance._wording_matches(
        run_variance._wording_checks("Output was reduced by 20%."),
        run_variance._wording_checks("The original output was 25% bigger."),
    )


def test_accepted_provider_adjustments_survive_an_attempt(monkeypatch):
    initial = {"id": "initial", "kind": "start", "settings": {}, "adjustments": []}
    run_id = pipeline_storage.create_pipeline_run("q", settings=initial)
    previous = run_settings.enter_attempt(run_id, initial)
    monkeypatch.setattr(client.provider_errors, "lower_ceiling", lambda *_: (4096, False))
    monkeypatch.setattr(client, "_effort_levels", lambda *_: ([], True))

    def open_request(ceiling):
        if ceiling > 4096:
            raise ValueError("unsupported ceiling")
        return "accepted"

    try:
        assert client._open_lowering(open_request, "OPENAI", "example", 8000) == ("accepted", 4096)
        assert client.effort_for(None, "OPENAI", "example", "high") is None
        assert client.effort_for(None, "OPENAI", "example", "high") is None
    finally:
        run_settings.leave_attempt(previous)

    later = {"id": "later", "kind": "resume", "settings": {}, "adjustments": []}
    history = pipeline_storage.reopen_pipeline_run(run_id, settings=later)
    assert history == [initial, later]
    assert [(a["setting"], a["requested"], a["applied"]) for a in initial["adjustments"]] == [
        ("max_tokens", 8000, 4096), ("effort", "high", None),
    ]
