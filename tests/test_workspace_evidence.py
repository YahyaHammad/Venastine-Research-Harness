"""Workspace reads corroborate file observations only."""

import json
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

import config
from core.claims_view import render_claims
from core.client import ModelResponse, StreamToken, ToolCallRequest
from core.memory import ConversationMemory
from core.reasoning import (
    annotated_draft,
    claim_graph,
    claim_graph_page,
    orchestrator,
    resume,
    review,
    source_scoring,
    wanted_sources,
)
from core.reasoning.base import Claim, PipelineRun
from core.reasoning.confidence_scoring import run_confidence_tiering
from core.reasoning.source_corpus import SourceCorpus
from prompts import system_prompts
from tests.test_wanted_sources import _Channel, _one_claim_payloads
from tools.builtin import file_ops

PATH = "docs/rules.yaml"
QUOTE = "timeout: 30"
LOCAL = {"url": PATH, "quote": QUOTE, "similarity_score": 1.0, "support": "supports"}
WEB_URL = "https://example.gov/standard"
WEB_QUOTE = "The standard requires a thirty-second timeout."


@pytest.fixture
def workspace(monkeypatch, tmp_path):
    folder = tmp_path / "workspace"
    (folder / "docs").mkdir(parents=True)
    (folder / PATH).write_text(QUOTE + "\n", encoding="utf-8")
    monkeypatch.setattr(file_ops, "WORKSPACE_ROOT", str(folder.resolve()))
    monkeypatch.setattr(config, "WORKSPACE_DIR", str(folder))
    monkeypatch.setattr(config, "OUTPUT_DIR", str(tmp_path / "output"))
    return folder


@pytest.mark.parametrize("allow_read", [True, False])
def test_real_pass_3a_and_revalidation_treat_local_as_context(
        monkeypatch, workspace, fake_storage, allow_read):
    permissions = config.ToolPermissions()
    permissions.read = allow_read
    monkeypatch.setattr(config, "ToolPermissions", lambda: permissions)
    monkeypatch.setattr("core.loop.api_initialization", lambda *_: object())
    monkeypatch.setattr(system_prompts, "pass_prompt", lambda pass_id, **_: pass_id)
    monkeypatch.setattr(orchestrator, "MAX_RETRIES", 1)
    payloads = _one_claim_payloads()
    extracted = json.loads(payloads["Pass 2"])
    extracted[0]["text"] = "The general requirement is 30 seconds."
    payloads["Pass 2"] = json.dumps(extracted)
    grounding = {"claim_id": "C1", "status": "grounded", "sources": [LOCAL]}
    payloads["Pass 3a"] = json.dumps([grounding])
    payloads["Pass 6a"] = json.dumps([{"claim_id": "C1", "revised_text": extracted[0]["text"]}])
    payloads["Pass 6b"] = json.dumps({
        "grounding": [grounding],
        "critic": [{"claim_id": "C1", "severity": 0.0}],
    })

    def model(_client, _provider, _model, messages, prompt, schemas, *_):
        text = payloads[prompt]
        calls = []
        if prompt == "Pass 3a" and not any(m.get("role") == "tool" for m in messages):
            assert any(schema["name"] == "read" for schema in schemas) == allow_read
            if allow_read:
                calls = [ToolCallRequest(id="file", name="read", input={"path": PATH})]
                text = ""
        yield StreamToken(final_response=ModelResponse(
            text=text, usage={"input_tokens": 1, "output_tokens": 1}, tool_calls=calls))

    monkeypatch.setattr("core.loop.call_model_stream", model)
    channel = _Channel()
    events = list(orchestrator.stream_deep_research_pipeline(
        user_query="Trace the timeout", model="m", provider_name="TESTV1", ask=channel.channel))
    run = next(event.run for event in events if event.kind == "run_complete")
    assert any(e.pass_id == "Pass 6b" and e.kind == "pass_complete" for e in events)
    assert any(e.tool == "read" and e.ok for e in events if e.kind == "tool_result") == allow_read
    assert not channel.requests
    claim = run.claim_by_id("C1")
    source, = claim.grounding_sources
    assert source["quote_verified"] is (True if allow_read else None)
    assert source["support"] == "context"
    assert source["authority_score"] == 0.0
    assert claim.grounding_status == "ungrounded"
    assert claim.confidence_tier == "UNVERIFIED"
    assert not run.source_documents
    assert "Workspace file · origin unverified" in annotated_draft.render(run)
    assert "Workspace file · origin unverified" in claim_graph_page.render(run)
    assert "workspace evidence without independent corroboration" in run.final_report
    if allow_read:
        assert "quote verified in workspace" in annotated_draft.render(run)
        assert not run.wanted_sources["sources"]
    else:
        missing, = run.wanted_sources["sources"]
        assert missing["reason"] == "no successful workspace read captured"


@pytest.mark.parametrize(("role", "quote", "status", "tier"), [
    ("supports", WEB_QUOTE, "grounded", "HIGH"),
    ("partial", WEB_QUOTE, "partial", "MEDIUM"),
    ("context", WEB_QUOTE, "ungrounded", "UNVERIFIED"),
    ("contradicts", WEB_QUOTE, "ungrounded", "UNVERIFIED"),
    ("supports", "A quote the external page did not say.", "ungrounded", "UNVERIFIED"),
])
def test_mixed_citations_need_checked_independent_support(workspace, role, quote, status, tier):
    corpus = SourceCorpus()
    params = {"path": PATH}
    corpus.add("read", file_ops.read_run(params), params=params)
    corpus.add("fetch_url", {"url": WEB_URL, "content": WEB_QUOTE})
    claim = Claim(id="c001", text="The requirement is 30 seconds.", type="factual",
                  grounding_status="grounded", grounding_sources=[LOCAL, {
                      "url": WEB_URL, "quote": quote, "support": role, "similarity_score": 1.0,
                  }])
    run = PipelineRun("q", claims=[claim])
    scorer = SimpleNamespace(usable=True, prime=Mock())
    source_scoring.score_grounding_sources(run, corpus=corpus, scorer=scorer)
    run_confidence_tiering(run, sources_scored=True)
    assert claim.grounding_status == status
    assert claim.confidence_tier == tier
    assert claim.score_breakdown["independent_source_count"] == int(status != "ungrounded")
    assert claim.grounding_sources[0]["quote_verified"] is True
    scorer.prime.assert_not_called()


def test_resume_verifies_the_original_file_text_from_tool_rows(workspace, fake_storage):
    memory = ConversationMemory()
    params = {"path": str(workspace / PATH)}
    memory.add_user_message("Use the project file.")
    memory.add_assistant_message(ModelResponse(text="", tool_calls=[
        ToolCallRequest(id="file", name="read", input=params)]))
    memory.add_tool_result("file", file_ops.read_run(params))
    (workspace / PATH).write_text("timeout: 300\n", encoding="utf-8")
    corpus = SourceCorpus()
    added, skipped = resume.rebuild_corpus(corpus, [{"thread_id": str(memory.thread_id)}])
    assert (added, skipped) == (1, 0)
    assert corpus.workspace_read(PATH).verify(QUOTE) is True
    assert corpus.workspace_read(PATH).verify("timeout: 300") is False
    assert corpus.workspace_read(params["path"]).verify(QUOTE) is True
    assert not corpus.artifact_entries()


def test_quote_verification_rejects_a_value_prefix_and_does_not_join_pages(workspace):
    (workspace / PATH).write_text("timeout: 300\nnoise\nretries: 3\n", encoding="utf-8")
    corpus = SourceCorpus()
    for offset in (0, 2):
        params = {"path": PATH, "offset": offset, "count": 1}
        corpus.add("read", file_ops.read_run(params), params=params)
    document = corpus.workspace_read(PATH)
    assert document.verify("timeout: 300") is True
    assert document.verify(QUOTE) is None
    assert document.verify("timeout: 300\nretries: 3") is None


def test_workspace_premise_is_visible_without_capping_or_review_promotion():
    premise = Claim(id="c001", text="The workspace says it.", type="factual",
                    grounding_status="ungrounded", grounding_sources=[LOCAL],
                    confidence_tier="UNVERIFIED")
    conclusion = Claim(id="c002", text="This also has its own support.", type="factual",
                       depends_on=["c001"], confidence_tier="HIGH")
    downstream = Claim(id="c003", text="A further conclusion.", type="factual",
                       depends_on=["c002"], confidence_tier="HIGH")
    run = PipelineRun("q", claims=[premise, conclusion, downstream])
    page = claim_graph_page.render(run)
    floor = claim_graph.derive(run.claims)["c003"].floor
    assert floor.tier == "UNVERIFIED"
    assert floor.path == ("c002", "c001")
    assert 'class="edge premise weaker"' in page
    assert "workspace context" in page
    assert "source workspace" in page
    assert conclusion.confidence_tier == "HIGH"
    assert downstream.confidence_tier == "HIGH"
    upgrade = {"kind": "tier", "claim_id": "c001", "proposed": "HIGH"}
    assert review._validated([upgrade], run) == []
    assert not review._apply_one(run, upgrade)
    assert premise.confidence_tier == "UNVERIFIED"


def test_workspace_directories_and_shell_output_stay_out_of_the_web_retry():
    corpus = SourceCorpus()
    assert corpus.add("shell", {"stdout": QUOTE}, params={"command": f"cat {PATH}"}) == 0
    assert not corpus.note_failure("fetch_url", {"url": f"file:///{PATH}"}, {"error": "refused"})
    claim = Claim(id="c001", text="Anything.", type="factual",
                  grounding_sources=[LOCAL, {"url": "docs/"}])
    notes = wanted_sources.entries(corpus, [claim])
    assert {note["reason"] for note in notes} == {
        "no successful workspace read captured", "cite a specific workspace file"}
    assert not wanted_sources.listed(notes, wanted_sources.AFTER_GROUNDING)


@pytest.mark.parametrize("path", ["Makefile", "supplied/notes.md", "file:///docs/rules.yaml"])
def test_unread_local_citations_cannot_gain_fallback_authority(path):
    claim = Claim(id="c001", text="An external requirement.", type="factual",
                  grounding_status="grounded", grounding_sources=[dict(LOCAL, url=path)])
    run = PipelineRun("q", claims=[claim])
    source_scoring.score_grounding_sources(run, corpus=SourceCorpus())
    run_confidence_tiering(run, sources_scored=True)
    assert claim.confidence_tier == "UNVERIFIED"
    assert "Workspace file · origin unverified" in render_claims([vars(claim)])
