"""ROADMAP_v3 §139 (batch 318): a research claim that cites a workspace file.

Measured on main first, on one of the owner's runs (2026-12-02): every
workspace path a claim cited reached the record of wanted sources as "never
fetched" under "(no host)", and the question after Pass 3a asked the owner
to supply eighteen files from their own workspace. Pass 3a had read all of
them, with `shell`; ten of them its own Pass 1 had written.

The rule is the owner's (2026-12-03): the harness reads a cited file itself,
whatever tool the model used; a file the run wrote or changed is never
evidence; a verified quote from a file that was there before grounds a claim
about the project and is context for a claim about the world.
"""

import json
import os
import time
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

import config
from core.claims_view import render_claims
from core.client import ModelResponse, ToolCallRequest
from core.events import LoopEvent
from core.memory import ConversationMemory
from core.reasoning import (
    annotated_draft,
    claim_graph_page,
    confidence_scoring,
    orchestrator,
    resume,
    review,
    source_scoring,
    thin_evidence,
    wanted_sources,
    workspace_evidence,
)
from core.reasoning.base import Claim, PipelineRun
from core.reasoning.confidence_scoring import run_confidence_tiering
from core.reasoning.source_corpus import SourceCorpus
from tests.test_wanted_sources import (
    _Channel,
    _go,
    _response,
    _stream,
)
from tools.builtin import file_ops

PATH = "src/app/settings.py"
LINE = "CACHE_ENABLED = True  # the service checks the cache before the database"
TEXT = f"import os\n\n{LINE}\nTIMEOUT_S = 30\n"
WEB = "https://example.gov/standard"
WEB_TEXT = "The standard requires a cache in front of every database."


@pytest.fixture
def workspace(monkeypatch, tmp_path):
    folder = tmp_path / "workspace"
    (folder / "src" / "app").mkdir(parents=True)
    (folder / PATH).write_text(TEXT, encoding="utf-8")
    monkeypatch.setattr(file_ops, "WORKSPACE_ROOT", str(folder.resolve()))
    monkeypatch.setattr(config, "WORKSPACE_DIR", str(folder))
    return folder


def _source(url=PATH, quote=LINE, support="supports", **extra):
    return {"url": url, "quote": quote, "similarity_score": 0.9,
            "authority_adjustment": 0.0, "authority_reason": "",
            **({"support": support} if support is not None else {}), **extra}


def _claim(*sources, status="grounded", kind="factual", cid="c001"):
    return Claim(id=cid, text="The service checks its cache before the database.",
                 type=kind, grounding_status=status,
                 grounding_sources=list(sources))


def _scored(*sources, corpus=None, status="grounded"):
    corpus = corpus if corpus is not None else SourceCorpus()
    claim = _claim(*sources, status=status)
    run = PipelineRun("q", claims=[claim])
    source_scoring.score_grounding_sources(run, corpus=corpus)
    run_confidence_tiering(run, sources_scored=True)
    return claim, run


# ---------------------------------------------------------------------------
# Which file a citation names
# ---------------------------------------------------------------------------

class TestWhichFileACitationNames:

    @pytest.mark.parametrize("citation", [
        PATH, f"./{PATH}", f"workspace:{PATH}", f"{PATH}#L3", f"{PATH}:3",
        f"{PATH}:3-4", f"{PATH}#L3-L4", f"  {PATH}  ",
    ])
    def test_the_spellings_a_model_cites_a_file_by(self, workspace, citation):
        found = SourceCorpus().workspace.lookup(citation)
        assert found is not None and found.path == PATH
        assert found.text == TEXT and not found.problem

    def test_a_windows_spelling_names_it_on_any_host(self, workspace):
        windows = PATH.replace("/", "\\") + "#L3"
        assert PATH in workspace_evidence.candidate_paths(windows)
        assert SourceCorpus().workspace.lookup(windows).path == PATH

    def test_the_host_path_and_a_file_url_name_it_too(self, workspace):
        files = SourceCorpus().workspace
        absolute = str(workspace / PATH)
        assert files.lookup(absolute).path == PATH
        url = "file://" + ("/" if not absolute.startswith("/") else "") \
            + absolute.replace(os.sep, "/")
        assert files.lookup(url).path == PATH

    def test_the_containers_spelling_names_it_while_a_shell_is_on(
            self, workspace, monkeypatch):
        monkeypatch.setattr(file_ops, "_shell_starts_commands", lambda: True)
        assert SourceCorpus().workspace.lookup(
            f"/workspace/{PATH}").path == PATH

    @pytest.mark.parametrize("citation", [
        # Codex's shape rule took each of these for a workspace file.
        "arxiv.org/abs/2005.14165", "10.1038/nature12373", "who.int",
        "www.who.int/news/item/1",
        WEB, "doi:10.1/x", "supplied/paper.pdf", "", "docs/missing.md",
    ])
    def test_a_string_that_names_no_file_there_is_not_one(
            self, workspace, citation):
        assert SourceCorpus().workspace.lookup(citation) is None

    def test_a_file_outside_the_workspace_is_not_one(self, workspace):
        (workspace.parent / "outside.txt").write_text(LINE, encoding="utf-8")
        files = SourceCorpus().workspace
        assert files.lookup("../outside.txt") is None
        assert files.lookup(str(workspace.parent / "outside.txt")) is None

    def test_a_folder_a_protected_file_and_a_large_one_are_named_not_read(
            self, workspace, monkeypatch):
        (workspace / ".venastine").mkdir()
        (workspace / ".venastine" / "settings.json").write_text(
            "{}", encoding="utf-8")
        (workspace / "big.txt").write_text("x" * 50, encoding="utf-8")
        monkeypatch.setattr(config, "MAX_FILE_SIZE_BYTES", 10)
        files = SourceCorpus().workspace
        folder = files.lookup("src/app/")
        assert (folder.path, folder.problem, folder.text) == (
            "src/app", "a folder, not a file", "")
        assert files.lookup(".venastine/settings.json").problem == (
            "a protected file the harness does not read")
        assert files.lookup("big.txt").problem.startswith("larger than")

    def test_the_text_is_redacted_as_the_read_tool_s_is(self, workspace):
        secret = "sk-ant-api03-" + "A" * 93 + "AA"
        (workspace / "keys.py").write_text(f"KEY = '{secret}'\n",
                                           encoding="utf-8")
        assert secret not in SourceCorpus().workspace.lookup("keys.py").text

    def test_the_read_tool_s_result_is_what_it_was(self, workspace):
        """Codex's capture added three fields to every `read` result the
        model is shown; the harness reads the file itself now."""
        assert set(file_ops.read_run({"path": PATH})) == {
            "content", "lines_returned", "offset", "truncated"}

    def test_the_supplied_prefix_is_wanted_sources_own(self):
        assert workspace_evidence.SUPPLIED_PREFIX == wanted_sources.SUPPLIED_PREFIX


# ---------------------------------------------------------------------------
# Written during the run
# ---------------------------------------------------------------------------

class TestAFileTheRunWrote:

    def test_a_file_changed_after_the_run_began_is_the_run_s(self, workspace):
        files = SourceCorpus().workspace
        files.started_at = time.time() - 3600
        assert files.lookup(PATH).written is True

    def test_one_changed_before_it_began_is_not(self, workspace):
        files = SourceCorpus().workspace
        files.started_at = time.time() + 3600
        assert files.lookup(PATH).written is False

    def test_the_grace_counts_a_change_moments_before_the_start(self, workspace):
        files = SourceCorpus().workspace
        changed = workspace_evidence._changed_at(os.stat(workspace / PATH))
        files.started_at = changed + workspace_evidence.WRITTEN_GRACE_S - 0.5
        assert files.lookup(PATH).written is True
        files.started_at = changed + workspace_evidence.WRITTEN_GRACE_S + 0.5
        assert files.lookup(PATH).written is False

    @pytest.mark.parametrize("tool", workspace_evidence.WRITING_TOOLS)
    def test_a_writing_call_makes_it_the_run_s_whatever_its_time_says(
            self, workspace, tool):
        files = SourceCorpus().workspace
        files.started_at = time.time() + 3600
        files.note_written(tool, {"path": f"./{PATH}"})
        assert files.lookup(f"workspace:{PATH}").written is True

    def test_a_reading_call_does_not(self, workspace):
        files = SourceCorpus().workspace
        files.started_at = time.time() + 3600
        files.note_written("read", {"path": PATH})
        assert files.lookup(PATH).written is False

    def test_the_writing_tools_are_tools(self):
        from tools.registry import registry
        for name in workspace_evidence.WRITING_TOOLS:
            assert registry.is_registered(name), name

    def test_translate_notes_a_successful_write_and_not_a_failed_one(
            self, workspace):
        def run(result):
            corpus = SourceCorpus()
            corpus.workspace.started_at = time.time() + 3600

            def stream():
                yield LoopEvent(tool_call_start={
                    "id": "w", "name": "write", "input": {"path": PATH}})
                yield LoopEvent(tool_result={"id": "w", "result": result})
                return "response"
            list(orchestrator._translate("Pass 1", stream(), corpus=corpus))
            return corpus.workspace.lookup(PATH).written

        assert run({"ok": True}) is True
        assert run({"error": "Refused"}) is False

    def test_a_resume_rebuild_notes_the_failed_attempt_s_writes(
            self, workspace, fake_storage):
        memory = ConversationMemory()
        memory.add_user_message("Draft it.")
        memory.add_assistant_message(ModelResponse(text="", tool_calls=[
            ToolCallRequest(id="w", name="write", input={"path": PATH}),
            ToolCallRequest(id="x", name="edit", input={"path": "other.py"})]))
        memory.add_tool_result("w", {"ok": True, "path": PATH})
        memory.add_tool_result("x", {"error": "No such file"})
        corpus = SourceCorpus()
        corpus.workspace.started_at = time.time() + 3600
        resume.rebuild_corpus(corpus, [{"thread_id": str(memory.thread_id)}])
        assert corpus.workspace.lookup(PATH).written is True
        assert corpus.workspace._written == {file_ops.resolve_path(PATH)}

    def test_a_resume_keeps_the_time_the_run_first_began(self):
        from datetime import UTC, datetime
        when = datetime(2026, 12, 2, 8, 8, 53)
        assert resume._epoch(when) == when.replace(tzinfo=UTC).timestamp()
        assert resume._epoch(None) is None
        assert orchestrator._workspace_started_at(
            SimpleNamespace(started_at=5.0)) == 5.0
        for fresh in (None, SimpleNamespace(started_at=None)):
            assert abs(orchestrator._workspace_started_at(fresh)
                       - time.time()) < 60

    def test_the_resume_point_carries_the_record_s_start(self):
        from tests.test_research_resume import _bare_run, _record
        run_id = _record(point=resume.snapshot(_bare_run(), "Pass 0"))
        point = resume.prepare(run_id)
        assert point.started_at is not None
        assert abs(point.started_at - time.time()) < 600


# ---------------------------------------------------------------------------
# Whether the quote is in the file
# ---------------------------------------------------------------------------

class TestTheQuote:

    @pytest.mark.parametrize("quote", [
        LINE,
        # A sentence from inside a long line: Codex's whole-line rule said
        # "quote absent" for this one.
        "the service checks the cache before the database",
        "cache_enabled   =   TRUE",
        f"3:{LINE}",                       # grep -n
        f"     3\t{LINE}",                 # cat -n
        f"3:{LINE}\n4:TIMEOUT_S = 30",
        f"\u201c{LINE}\u201d",
        "...the service checks the cache before",
        f"{LINE}\nTIMEOUT_S = 30",
    ])
    def test_a_quote_the_file_holds_is_found(self, quote):
        assert workspace_evidence.quote_in(quote, TEXT) is True

    @pytest.mark.parametrize("quote", [
        "TIMEOUT_S = 3",                   # a prefix of a value
        "IMEOUT_S = 30",                   # the end of a name
        "CACHE_ENABLED = False",
        "the service checks the cache after the database",
    ])
    def test_one_it_does_not_hold_is_not(self, quote):
        assert workspace_evidence.quote_in(quote, TEXT) is False

    @pytest.mark.parametrize("quote", ["", "   ", None, 7])
    def test_no_quote_is_nothing_to_check(self, quote):
        assert workspace_evidence.quote_in(quote, TEXT) is None


# ---------------------------------------------------------------------------
# What a citation is worth: the owner's rule
# ---------------------------------------------------------------------------

class TestWhatACitationIsWorth:

    def test_a_project_file_holding_the_quote_grounds_a_claim_about_it(
            self, workspace):
        claim, _ = _scored(_source())
        source, = claim.grounding_sources
        assert source["url"] == f"workspace:{PATH}"
        assert source["provenance"] == "workspace"
        assert (source["quote_verified"], source["evidence"],
                source["written_during_run"]) == (True, True, False)
        assert source["authority_score"] == workspace_evidence.PROJECT_AUTHORITY
        assert claim.grounding_status == "grounded"
        assert claim.confidence_tier != "UNVERIFIED"
        assert claim.score_breakdown["source_quality"] > 0
        assert "workspace_context_only" not in claim.score_breakdown

    def test_the_project_authority_is_full_credit(self):
        assert (workspace_evidence.PROJECT_AUTHORITY
                == confidence_scoring.AUTHORITY_FULL_CREDIT)

    @pytest.mark.parametrize(("change", "why"), [
        ({"support": "context"}, "context"),
        ({"support": None}, "no support said"),
        ({"support": "contradicts"}, "contradicts"),
        ({"quote": "CACHE_ENABLED = False"}, "quote not in the file"),
        ({"quote": ""}, "no quote"),
    ])
    def test_anything_less_lends_the_claim_nothing(self, workspace, change, why):
        claim, _ = _scored(_source(**change) if "quote" in change
                           else _source(support=change["support"]))
        source, = claim.grounding_sources
        assert source["evidence"] is False, why
        assert source["authority_score"] == 0.0
        assert claim.grounding_status == "ungrounded"
        assert claim.confidence_tier == "UNVERIFIED"
        assert claim.score_breakdown["workspace_context_only"] is True
        assert thin_evidence.reason(claim) == thin_evidence.WORKSPACE_CONTEXT_ONLY

    def test_pass_5_holds_the_rule_on_its_own(self, workspace):
        """A claim whose status reached Pass 5 some other way -- a review's
        correction, a stored claim -- is scored by the same rule."""
        claim, _ = _scored(_source(support="context"))
        claim.grounding_status = "grounded"
        tier, breakdown = confidence_scoring.score_claim(
            claim, sources_scored=True)
        assert tier == "UNVERIFIED"
        assert breakdown["workspace_context_only"] is True
        assert confidence_scoring._scored_status(
            SimpleNamespace(score_breakdown=breakdown,
                            grounding_status="grounded")) == "ungrounded"

    def test_a_file_the_run_wrote_is_never_evidence(self, workspace):
        corpus = SourceCorpus()
        corpus.workspace.note_written("write", {"path": PATH})
        claim, _ = _scored(_source(), corpus=corpus)
        source, = claim.grounding_sources
        assert (source["quote_verified"], source["written_during_run"],
                source["evidence"]) == (True, True, False)
        assert claim.confidence_tier == "UNVERIFIED"

    def test_a_folder_lends_nothing_and_says_why(self, workspace):
        claim, _ = _scored(_source(url="src/app/"))
        source, = claim.grounding_sources
        assert source["unread"] == "a folder, not a file"
        assert source["quote_verified"] is None and source["evidence"] is False
        assert claim.confidence_tier == "UNVERIFIED"

    def test_a_world_claim_stands_on_its_external_source(self, workspace):
        corpus = SourceCorpus()
        corpus.add("fetch_url", {"url": WEB, "content": WEB_TEXT})
        claim, _ = _scored(_source(support="context"),
                           _source(url=WEB, quote=WEB_TEXT), corpus=corpus)
        assert claim.grounding_status == "grounded"
        assert claim.score_breakdown["lending_source_count"] == 1
        assert claim.confidence_tier != "UNVERIFIED"

    def test_an_external_source_that_is_only_context_does_not_carry_it(
            self, workspace):
        corpus = SourceCorpus()
        corpus.add("fetch_url", {"url": WEB, "content": WEB_TEXT})
        claim, _ = _scored(_source(support="context"),
                           _source(url=WEB, quote=WEB_TEXT, support="context"),
                           corpus=corpus)
        assert claim.grounding_status == "ungrounded"
        assert claim.confidence_tier == "UNVERIFIED"

    def test_partial_support_alone_makes_a_grounded_claim_partial(
            self, workspace):
        claim, _ = _scored(_source(support="partial"))
        assert claim.grounding_status == "partial"

    def test_the_model_s_status_is_never_raised(self, workspace):
        claim, _ = _scored(_source(), status="partial")
        assert claim.grounding_status == "partial"

    def test_a_claim_citing_pages_alone_is_graded_as_it_was(self, workspace):
        """No `support` on any source, as every stored run before §139:
        the hold does not touch it, and every source still counts."""
        corpus = SourceCorpus()
        corpus.add("fetch_url", {"url": WEB, "content": WEB_TEXT})
        claim, _ = _scored(_source(url=WEB, quote=WEB_TEXT, support=None),
                           corpus=corpus)
        assert claim.grounding_status == "grounded"
        assert "lending_source_count" not in claim.score_breakdown

    def test_a_page_marked_contradicting_adds_no_quality(self, workspace):
        corpus = SourceCorpus()
        corpus.add("fetch_url", {"url": WEB, "content": WEB_TEXT})
        claim = _claim(_source(url=WEB, quote=WEB_TEXT, support="contradicts"))
        run = PipelineRun("q", claims=[claim])
        source_scoring.score_grounding_sources(run, corpus=corpus)
        assert confidence_scoring.source_quality(claim, True) == 0.0

    def test_scheme_less_addresses_are_scored_as_addresses(self, workspace):
        for url in ("arxiv.org/abs/2005.14165", "10.1038/nature12373",
                    "who.int"):
            claim, _ = _scored(_source(url=url))
            source, = claim.grounding_sources
            assert "provenance" not in source, url
            assert source["authority_method"] == "domain"

    def test_no_workspace_text_leaves_the_machine_or_the_run(self, workspace):
        corpus = SourceCorpus()
        corpus.add("fetch_url", {"url": WEB, "content": WEB_TEXT})
        claim = _claim(_source(), _source(url=WEB, quote=WEB_TEXT))
        run = PipelineRun("q", claims=[claim])
        scorer = SimpleNamespace(usable=True, prime=Mock())
        source_scoring.score_grounding_sources(run, corpus=corpus,
                                               scorer=scorer)
        scorer.prime.assert_not_called()
        assert all(LINE not in json.dumps(entry)
                   for entry in corpus.artifact_entries())
        assert [e["url"] for e in corpus.artifact_entries()] == [WEB]


# ---------------------------------------------------------------------------
# The record of wanted sources, and the question
# ---------------------------------------------------------------------------

class TestTheRecordAndTheQuestion:

    def test_a_file_the_harness_read_is_not_wanted(self, workspace):
        claim, _ = _scored(_source(support="context"))
        assert wanted_sources.entries(SourceCorpus(), [claim]) == []

    def test_an_unscored_citation_of_one_is_not_wanted_either(self, workspace):
        assert wanted_sources.entries(SourceCorpus(), [_claim(_source())]) == []

    def test_a_folder_is_recorded_and_never_asked_about(self, workspace):
        claim = _claim(_source(url="src/app/"))
        entry, = wanted_sources.entries(SourceCorpus(), [claim])
        assert entry == {"url": "workspace:src/app", "reading": "none",
                         "reason": "a folder, not a file", "passes": [],
                         "cited_by": ["c001"], "provenance": "workspace"}
        assert wanted_sources.listed([entry], wanted_sources.AFTER_GROUNDING) == []

    def test_a_string_that_is_neither_says_so_and_is_asked_about(
            self, workspace):
        claim = _claim(_source(url="docs/missing.md"))
        entry, = wanted_sources.entries(SourceCorpus(), [claim])
        assert entry["reason"] == wanted_sources.NOT_AN_ADDRESS
        assert wanted_sources.listed([entry], wanted_sources.AFTER_GROUNDING) == [entry]

    def test_a_page_never_fetched_is_still_said_so(self, workspace):
        entry, = wanted_sources.entries(SourceCorpus(), [_claim(_source(url=WEB))])
        assert entry["reason"] == "never fetched"

    def test_a_failed_fetch_of_a_workspace_file_is_not_wanted(self, workspace):
        corpus = SourceCorpus()
        corpus.note_failure("fetch_url", {"url": PATH},
                            {"error": "URL must start with http"}, "Pass 1")
        assert wanted_sources.entries(corpus, []) == []


# ---------------------------------------------------------------------------
# Where a reader sees it
# ---------------------------------------------------------------------------

class TestWhereAReaderSeesIt:

    def test_the_label_says_what_the_citation_is(self):
        label = workspace_evidence.citation_label
        assert label({"quote_verified": True, "evidence": True}) == (
            "workspace file \u00b7 quote found in the file")
        assert label({"quote_verified": True, "evidence": False}) == (
            "workspace file \u00b7 quote found in the file \u00b7 context, "
            "not evidence")
        assert label({"quote_verified": False}) == (
            "workspace file \u00b7 quote not found in the file \u00b7 "
            "context, not evidence")
        assert label({"written_during_run": True, "quote_verified": True}) == (
            "workspace file \u00b7 written during this run, so not evidence")
        assert label({"unread": "a folder, not a file"}) == (
            "workspace file \u00b7 a folder, not a file")

    def test_the_claims_view_draft_and_graph_name_the_file(self, workspace):
        corpus = SourceCorpus()
        corpus.workspace.note_written("write", {"path": "notes.md"})
        (workspace / "notes.md").write_text(LINE, encoding="utf-8")
        claim, run = _scored(_source(), _source(url="notes.md"),
                             corpus=corpus)
        view = render_claims([vars(claim)])
        assert f"{PATH} (workspace file \u00b7 quote found in the file)" in view
        assert "notes.md (workspace file \u00b7 written during this run" in view
        draft = annotated_draft.render(run)
        assert f"`{PATH}` (workspace file \u00b7 quote found in the file)" in draft
        page = claim_graph_page.render(run)
        assert "workspace file written during this run" in page
        assert "source workspace" in page

    def test_the_review_cannot_lift_a_claim_that_rests_on_context(
            self, workspace):
        claim, run = _scored(_source(support="context"))
        upgrade = {"kind": "tier", "claim_id": "c001", "proposed": "HIGH"}
        assert review._validated([upgrade], run) == []
        assert not review._apply_one(run, upgrade)
        assert claim.confidence_tier == "UNVERIFIED"

    def test_it_can_correct_one_that_rests_on_evidence(self, workspace):
        claim, run = _scored(_source())
        lower = {"kind": "tier", "claim_id": "c001", "proposed": "UNVERIFIED",
                 "reason": "a claim about the law, not the project"}
        assert review._validated([lower], run) != []


# ---------------------------------------------------------------------------
# A whole run
# ---------------------------------------------------------------------------

def _aged(monkeypatch, *paths):
    """Make `paths` read as changed an hour before now: a file that was in
    the project before the run began. POSIX cannot backdate a change time,
    so the test moves the reading, not the file."""
    old = {(os.stat(p).st_dev, os.stat(p).st_ino) for p in paths}
    real = workspace_evidence._changed_at

    def changed_at(info):
        stamp = real(info)
        return stamp - 3600 if (info.st_dev, info.st_ino) in old else stamp
    monkeypatch.setattr(workspace_evidence, "_changed_at", changed_at)


class _Run:
    """stream_deep_research_mode's double for the whole pipeline: canned
    text per pass, Pass 1 writes the draft file the way a shell redirect
    would (no writing tool, so only its time says whose it is), and no
    pass reads anything -- the harness must read the cited files itself."""

    def __init__(self, workspace, grounding):
        self.workspace = workspace
        self.canned = {
            "Pass 0": json.dumps({"key_entities_or_subjects": ["cache"]}),
            "Pass 1": "The service checks its cache. The standard requires it.",
            "Pass 2": json.dumps([
                {"id": "C1", "text": "The service checks its cache before "
                 "the database.", "type": "factual", "entities": [PATH],
                 "source_span": "The service checks its cache."},
                {"id": "C2", "text": "The standard requires that cache.",
                 "type": "factual", "entities": ["cache standard"],
                 "source_span": "The law requires it."}]),
            "Pass 3a": json.dumps(grounding),
            "Pass 3b": json.dumps([
                {"claim_id": c, "fallacies": [], "contradictions": [],
                 "severity": 0.0} for c in ("C1", "C2")]),
            "Pass 3c": json.dumps({"coverage_score": 1, "gaps": []}),
            "Pass 4": json.dumps({"per_claim_flags": {}}),
            "Pass 6a": json.dumps([]),
            "Pass 6b": json.dumps({"grounding": grounding[1:], "critic": [
                {"claim_id": "C2", "severity": 0.0}]}),
            "Final synthesis": "REPORT",
        }

    def __call__(self, *, pass_id=None, **_):
        if pass_id == "Pass 1":
            (self.workspace / "docs").mkdir(exist_ok=True)
            (self.workspace / "docs" / "review.md").write_text(
                "The standard requires a cache in front of every database.\n",
                encoding="utf-8")
        return _stream([], _response(self.canned[pass_id]))


class TestAWholeRun:

    def test_the_owner_s_run_shape(self, workspace, mocker, monkeypatch,
                                   tmp_path):
        """C1 cites a project file for a claim about the project; C2 cites
        the draft Pass 1 wrote for a claim about a standard. Nothing is asked,
        C1 is grounded on its file, and C2 is not grounded on the run's own
        writing."""
        monkeypatch.setattr(config, "OUTPUT_DIR", str(tmp_path / "out"))
        _aged(monkeypatch, workspace / PATH)
        grounding = [
            {"claim_id": "C1", "status": "grounded", "sources": [
                _source()]},
            {"claim_id": "C2", "status": "grounded", "sources": [_source(
                url="docs/review.md",
                quote="The standard requires a cache in front of every database.")]},
        ]
        channel = _Channel()
        run = _go(mocker, _Run(workspace, grounding), ask=channel.channel)
        assert channel.requests == []
        c1, c2 = run.claim_by_id("C1"), run.claim_by_id("C2")
        first, = c1.grounding_sources
        assert (first["evidence"], first["quote_verified"]) == (True, True)
        assert c1.grounding_status == "grounded"
        assert c1.confidence_tier != "UNVERIFIED"
        second, = c2.grounding_sources
        assert (second["written_during_run"], second["evidence"]) == (True, False)
        assert c2.grounding_status == "ungrounded"
        assert c2.confidence_tier == "UNVERIFIED"
        assert run.wanted_sources["sources"] == []
        assert "never fetched" not in run.final_report
        assert all(LINE not in json.dumps(d) for d in run.source_documents)


def test_the_recheck_shows_every_source_field_the_first_grounding_does():
    """Pass 6b's rules are Pass 3a's, and a model copies the example before
    it reads the sentence under it. 6b's example left `support` out, and an
    external source that says nothing is read as one that supports, so a page
    that only gave context could raise a revised claim."""
    import json
    import re

    from prompts.system_prompts import passes_prompts

    def example(pass_id):
        return json.loads(re.search(r"```json\n(.*?)```", passes_prompts[pass_id],
                                    re.DOTALL).group(1))

    first = example("Pass 3a")[0]["sources"][0]
    again = example("Pass 6b")["grounding"][0]["sources"][0]

    assert set(again) == set(first)
    assert again["support"] in workspace_evidence.SUPPORTS
