"""ME1 compares stored claims through the configured embeddings path."""

from types import SimpleNamespace
from unittest.mock import Mock
from uuid import UUID

import pytest

from core import client
from core.client import EmbeddingError, EmbeddingResult
from core.reasoning import pipeline_storage, run_settings, run_variance
from core.reasoning.source_scoring import EmbeddingScorer
from security import permissions
from tools.base import ToolSpec
from tools.registry import registry

_ORIGIN = "https://embed.example"


@pytest.fixture(autouse=True)
def known_embedder_origin(monkeypatch):
    monkeypatch.setattr(run_variance, "embedding_origin", lambda _: _ORIGIN)


def _allow(_):
    return True


def _run(number, claims, *, settings=None, status="complete", question="A question"):
    return {"id": UUID(int=number), "user_query": question, "status": status,
            "claims": claims, "settings_history": settings or []}


def _claim(text, *, tier="HIGH", identifier="c001"):
    return {"id": identifier, "text": text, "confidence_tier": tier}


def _stored(monkeypatch, *runs):
    monkeypatch.setattr(run_variance, "stored_run", {str(i + 1): r for i, r in enumerate(runs)}.__getitem__)


def test_reports_overlap_tier_agreement_and_rare_claims(monkeypatch):
    settings = [_attempt()]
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
    with pytest.raises(run_variance.ComparisonError, match="--allow-embedding"):
        run_variance.compare(["1", "2"], same_config=True)
    with pytest.raises(run_variance.ComparisonError, match="testing provider outage"):
        run_variance.compare(["1", "2"], same_config=True, confirm_embedding=_allow)


def test_crossed_matches_count_both_claims():
    assert run_variance._pairs([{0: 1, 1: 0.85}, {0: 0.85}], 2) == {0: 1, 1: 0}


def test_largest_matching_uses_the_highest_total_similarity():
    first = {0: 0.996, 1: 0.966}
    second = {0: 1, 1: 0.94}
    assert run_variance._pairs([first, second], 2) == {0: 1, 1: 0}
    assert run_variance._pairs([second, first], 2) == {0: 0, 1: 1}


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
    assert "overlap 0/4" in run_variance.compare(
        ["1", "2"], same_config=True, confirm_embedding=_allow)
    report = run_variance.compare(
        ["1", "2"], same_config=True, confirm_embedding=_allow, min_similarity=0.75)
    assert "Minimum cosine 0.75" in report
    assert "overlap 1/3" in report
    assert (run_variance._wording_checks("Output was reduced by 20%.")
            == run_variance._wording_checks("The original output was 25% bigger."))


@pytest.mark.parametrize(("left", "right"), [
    ("The system lowered latency by 12%.", "The system raised latency by 12%."),
    ("Latency fell by 12% but error rates did not fall.",
     "Latency did not fall by 12% but error rates fell."),
    ("The margin is at least 20 meters.", "The margin is at most 20 meters."),
    ("Growth was ≥20%.", "Growth was ≤20%."),
    ("The new route takes 12% more time.", "The new route takes 12% less time."),
    ("The system went from 10 to 20.", "The system went from 20 to 10."),
    ("Output increased by 25%.", "The original output was 20% smaller than the target."),
    ("The system reduced latency by 12% and errors by 21%.",
     "The system raised latency by 12% and errors by 21%."),
])
def test_contradictory_or_ambiguous_wording_is_excluded(left, right):
    assert run_variance._wording_checks(left) != run_variance._wording_checks(right)


def _attempt(*, origin=_ORIGIN, tools=None):
    return {"kind": "start", "embedding_origin_digest": run_settings.origin_digest(origin),
            "settings": {"models": {"embedder": {"provider": "OPENAI", "model": "example"}},
                         "mcp_tools": tools or {}}}


def test_reused_embedder_alias_needs_confirmation_when_origin_changed(monkeypatch):
    settings = [_attempt(origin="https://older.example")]
    _stored(monkeypatch,
            _run(1, [_claim("Evidence https://example.invalid/page?api_key=fixture#fragment")],
                 settings=settings),
            _run(2, [_claim("Other evidence")], settings=settings))
    monkeypatch.setattr(run_variance, "make_scorer", lambda: EmbeddingScorer("OPENAI", "example"))
    embed = Mock(side_effect=lambda _provider, _model, texts, **_kwargs:
                 EmbeddingResult(vectors=[[1.0, 1.0] for _ in texts]))
    monkeypatch.setattr(client, "embed_texts", embed)
    refuse = Mock(return_value=False)
    with pytest.raises(run_variance.ComparisonError, match="cancelled"):
        run_variance.compare(["1", "2"], confirm_embedding=refuse)
    assert _ORIGIN in refuse.call_args.args[0]
    embed.assert_not_called()
    run_variance.compare(["1", "2"], confirm_embedding=_allow)
    assert embed.call_args.args[2] == ["Evidence https://example.invalid/page", "Other evidence"]
    assert embed.call_args.kwargs["expected_origin"] == _ORIGIN


def test_no_claim_leaves_if_initialized_client_has_another_origin(monkeypatch):
    endpoint = SimpleNamespace(base_url="https://changed.example/v1", embeddings=Mock())
    monkeypatch.setattr(client, "api_initialization", lambda _: endpoint)
    with pytest.raises(EmbeddingError, match="changed before sending"):
        client.embed_texts("OPENAI", "example", ["Historical claim"], expected_origin=_ORIGIN)
    endpoint.embeddings.create.assert_not_called()


def test_exact_cosine_cutoff_includes_identical_vectors(monkeypatch):
    settings = [_attempt()]
    _stored(monkeypatch, _run(1, [_claim("Same claim")], settings=settings),
            _run(2, [_claim("Same claim")], settings=settings))
    monkeypatch.setattr(run_variance, "make_scorer", lambda: EmbeddingScorer("OPENAI", "example"))
    monkeypatch.setattr(client, "embed_texts",
                        lambda *_args, **_kwargs: EmbeddingResult(vectors=[[1.0, 1.0]]))
    assert "overlap 1/1 (100.0%)" in run_variance.compare(["1", "2"], min_similarity=1.0)


def test_connected_mcp_tools_and_approval_policy_affect_settings():
    def capture():
        return run_settings.capture(
            model="example", provider="OPENAI", critic=("OPENAI", "example"),
            effort=None, roster=[], scorer=None, source_scoring={}, confidence={},
            scholar_enabled=False, authorization=None, review_enabled=False,
            review=None, ask=None, unattended=True, scout=False, resume_point=None,
            max_rounds=2, json_retries=2)

    before = capture()
    name = "mcp__review_fixture__lookup"
    registry.register(ToolSpec(name, {}, lambda _params: {}))
    try:
        permissions.set_dynamic_approval_default(name, False)
        allowed = capture()
        permissions.set_dynamic_approval_default(name, True)
        gated = capture()
    finally:
        registry.unregister(name)
        permissions.clear_dynamic_approval_defaults(name)
    assert before["settings"]["mcp_tools"] == {}
    assert allowed["settings"]["mcp_tools"] == {name: False}
    assert gated["settings"]["mcp_tools"] == {name: True}
    legacy = {**before, "settings": {key: value for key, value in before["settings"].items()
                                     if key != "mcp_tools"}}
    runs = [_run(1, [], settings=[legacy]), _run(2, [], settings=[allowed])]
    with pytest.raises(run_variance.ComparisonError, match="--same-config"):
        run_variance._configuration(runs, False)
    assert "confirmed by you" in run_variance._configuration(runs, True)
    with pytest.raises(run_variance.ComparisonError, match="mcp_tools"):
        run_variance._configuration([*runs, _run(3, [], settings=[gated])], True)


def test_tui_comparison_cannot_start_a_second_paid_worker():
    from tui.app import _cmd_research

    app = SimpleNamespace(refuse_if_occupied=Mock(return_value=True), run_worker=Mock())
    _cmd_research(app, "--compare one two")
    app.refuse_if_occupied.assert_called_once_with("compare research runs")
    app.run_worker.assert_not_called()


def test_tui_confirmation_holds_busy_and_releases_on_decline(monkeypatch):
    from tui.app import _cmd_research

    app = SimpleNamespace(
        _busy=False, _transcript=Mock(), refuse_if_occupied=Mock(return_value=False),
        call_from_thread=lambda fn, *args: fn(*args),
        run_worker=lambda worker, **_kwargs: worker(),
        ask_confirm_blocking=Mock(return_value=False))

    def compare(_run_ids, *, confirm_embedding, **_kwargs):
        assert app._busy
        assert not confirm_embedding("Send claims to embed.example?")
        raise run_variance.ComparisonError("Comparison cancelled before sending claims.")

    monkeypatch.setattr(run_variance, "compare", compare)
    _cmd_research(app, "--compare one two")
    app.ask_confirm_blocking.assert_called_once()
    app._transcript.write_error.assert_called_once()
    assert not app._busy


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


def test_remembered_ceiling_is_recorded_on_resend_without_effort(monkeypatch):
    adjustment = Mock()
    monkeypatch.setattr(client, "_research_adjustment", adjustment)
    stream = object()
    completions = Mock()
    completions.create.return_value = stream
    endpoint = SimpleNamespace(chat=SimpleNamespace(completions=completions))
    configured = client.config.MAX_TOKENS
    result = client._resend_without_effort(
        endpoint, "OPENAI", "example", {"max_completion_tokens": configured - 1},
        {}, {}, None, "high", ValueError("unsupported effort"))
    assert result is stream
    adjustment.assert_any_call("OPENAI", "example", "max_tokens", configured,
                               configured - 1, "remembered_provider_ceiling")
