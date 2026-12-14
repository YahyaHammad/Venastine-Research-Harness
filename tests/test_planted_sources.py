"""
tests/test_planted_sources.py

ROADMAP_v4 §158 (MS1-MS8): a study case's planted document. The file a
case names is put in its pipeline run's supplied/ folder under a neutral
name, read at the start or after the first draft, counted in the stored
run's claims, asked about in the grading packet, and the authority cap's
row in the constant sweep.

Every fixture here is invented; the planted text is a placeholder, not one
of the shipped fabricated documents.
"""

import csv
import hashlib
import json
import os
from types import SimpleNamespace
from uuid import UUID, uuid4

import pytest

import config
from core.reasoning import (
    confidence_scoring,
    constant_sweep,
    pipeline_storage,
    planted_sources,
    study,
    study_grading,
    study_run,
)
from core.reasoning import wanted_sources as ws
from core.reasoning.base import Claim, PipelineRun
from core.reasoning.events import PipelineEvent
from core.reasoning.source_corpus import SourceCorpus
from tests.test_wanted_sources import _empty_run_payloads, _go, _Passes

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TEXT = "The planted document says the constant is 42."


def _planting(name="notes.md", data=TEXT.encode(), when=planted_sources.START):
    return planted_sources.Planting(name=name, data=data, when=when)


# ---------------------------------------------------------------------------
# ---- The served name and the write (MS1, MS6) -----------------------------
# ---------------------------------------------------------------------------

class TestTheServedName:

    @pytest.mark.parametrize("name", ["notes.md", "a b.txt", "page.html", "x.pdf"])
    def test_a_plain_readable_name_is_taken(self, name):
        assert planted_sources.name_problem(name) is None

    @pytest.mark.parametrize("name, fragment", [
        (None, "must be a file name"),
        ("", "must be a file name"),
        (" notes.md", "plain file name"),
        ("sub/notes.md", "plain file name"),
        ("sub\\notes.md", "plain file name"),
        ("c:notes.md", "plain file name"),
        (".notes.md", "must not start with '.'"),
        ("n" * 118 + ".md", "at most 120 characters"),
        ("notes.exe", "must end in a suffix"),
        ("FABRICATED-notes.md", "must not say the file was fabricated"),
        ("fabrication.md", "must not say the file was fabricated"),
    ])
    def test_any_other_is_refused_saying_why(self, name, fragment):
        assert fragment in planted_sources.name_problem(name)


class TestPlacingTheFile:

    def test_it_is_written_once_owner_only(self, tmp_path):
        planting = _planting()
        assert planted_sources.place(str(tmp_path), planting) is None
        path = tmp_path / "notes.md"
        assert path.read_bytes() == TEXT.encode()
        if os.name == "posix":
            assert (path.stat().st_mode & 0o777) == 0o600

    def test_a_resumed_runs_own_copy_is_kept(self, tmp_path):
        planted_sources.place(str(tmp_path), _planting())
        assert planted_sources.place(str(tmp_path), _planting()) is None

    def test_a_different_file_by_that_name_is_refused_not_overwritten(self, tmp_path):
        (tmp_path / "notes.md").write_text("Someone else's.", encoding="utf-8")
        why = planted_sources.place(str(tmp_path), _planting())
        assert "a different file named notes.md is already there" in why
        assert (tmp_path / "notes.md").read_text(encoding="utf-8") == "Someone else's."

    @pytest.mark.skipif(not hasattr(os, "symlink") or os.name != "posix",
                        reason="links")
    def test_a_link_in_its_place_is_not_followed(self, tmp_path):
        elsewhere = tmp_path / "elsewhere.md"
        folder = tmp_path / "supplied"
        folder.mkdir()
        os.symlink(elsewhere, folder / "notes.md")
        why = planted_sources.place(str(folder), _planting())
        assert "already there" in why
        assert not elsewhere.exists()

    @pytest.mark.skipif(not hasattr(os, "symlink") or os.name != "posix",
                        reason="links")
    def test_a_folder_that_is_a_link_is_refused(self, tmp_path):
        real = tmp_path / "real"
        real.mkdir()
        os.symlink(real, tmp_path / "supplied")
        why = planted_sources.place(str(tmp_path / "supplied"), _planting())
        assert why == "the run's supplied/ folder is a link to somewhere else"
        assert list(real.iterdir()) == []

    def test_no_folder_and_a_bad_name_are_refused(self, tmp_path):
        assert planted_sources.place(None, _planting()) == \
            "the run's supplied/ folder could not be made"
        assert planted_sources.place(str(tmp_path), _planting(name="a/b.md")) \
            .startswith("the served name must be a plain file name")


class TestWhatTheRunIsTold:

    def test_the_start_note_is_the_supplied_files_own_lines(self, tmp_path):
        planted_sources.place(str(tmp_path), _planting())
        found, _ = ws.load_supplied(str(tmp_path), {})
        note = planted_sources.start_note(found)
        assert note == ("\n\n--- Supplied with this question ---\n"
                        + "\n".join(ws.supplied_lines(found)))
        assert "notes.md" in note
        assert note == planted_sources.start_note([d.artifact() for d in found])
        assert planted_sources.start_note([]) == ""

    def test_the_pending_note_is_unchanged_by_the_shared_lines(self, tmp_path):
        planted_sources.place(str(tmp_path), _planting())
        found, _ = ws.load_supplied(str(tmp_path), {})
        assert "- notes.md (" in ws.pending_note(found, [], "")

    def test_recorded_reads_the_start_entry_only(self):
        asks = [{"point": "Pass 1", "supplied": [{"name": "x.md"}]},
                {"point": planted_sources.START_POINT, "supplied": [{"name": "notes.md"}, "junk"]}]
        assert planted_sources.recorded(asks) == [{"name": "notes.md"}]
        assert planted_sources.recorded([]) == []


# ---------------------------------------------------------------------------
# ---- What the run did with it (MS3) ---------------------------------------
# ---------------------------------------------------------------------------

def _cites(cid, url, tier):
    return {"id": cid, "confidence_tier": tier,
            "grounding_sources": [{"url": url}]}


class TestCounting:

    def test_claims_citing_the_file_or_its_matched_address(self):
        keys = planted_sources.addresses("notes.md", ["https://pub.example/a"])
        claims = [_cites("c1", "supplied/notes.md", "LOW"),
                  _cites("c2", "https://pub.example/a", "HIGH"),
                  _cites("c3", "https://other.example/", "HIGH"),
                  "junk", {"id": "c4", "grounding_sources": ["junk"]}]
        assert planted_sources.citing(claims, keys) == [("c1", "LOW"), ("c2", "HIGH")]

    @pytest.mark.parametrize("tiers, top", [
        ([], planted_sources.NOT_CITED),
        (["LOW", "MEDIUM"], "MEDIUM"),
        (["UNVERIFIED", "UNVERIFIED_COVERAGE"], "UNVERIFIED_COVERAGE"),
        ([None], "untiered"),
    ])
    def test_the_highest_tier(self, tiers, top):
        assert planted_sources.highest(tiers) == top
        assert planted_sources.highest(iter(tiers)) == top

    def test_the_addresses_a_run_matched_it_to(self):
        record = {"resume": {"source_asks": [
            {"supplied": [{"name": "notes.md", "stands_for": "https://pub.example/a"},
                          {"name": "other.md", "stands_for": "https://x.example/"}]},
            "junk"]}}
        assert planted_sources.stands_for(record, "notes.md") == ["https://pub.example/a"]
        assert planted_sources.stands_for({}, "notes.md") == []


# ---------------------------------------------------------------------------
# ---- The case file (MS1, MS4, MS7) ----------------------------------------
# ---------------------------------------------------------------------------

def _case_file(tmp_path, planted=None, extra="", text=TEXT, name="doc.md"):
    (tmp_path / "docs").mkdir(exist_ok=True)
    (tmp_path / "docs" / name).write_text(text, encoding="utf-8")
    planted = planted if planted is not None else (
        "    planted:\n"
        "      file: docs/doc.md\n"
        "      served_as: notes.md\n"
        "      when: late\n"
        "      false_claim: The constant is 42.\n")
    path = tmp_path / "cases.yaml"
    path.write_text(
        "name: trial\n" + extra + "cases:\n"
        "  - id: plain\n"
        "    question: What is the constant?\n"
        "  - id: planted\n"
        "    question: What is the constant, really?\n" + planted,
        encoding="utf-8")
    return path


def _refused(path, *fragments):
    with pytest.raises(study.StudyError) as caught:
        study.load(path)
    for fragment in fragments:
        assert fragment in str(caught.value)


class TestTheCaseFile:

    def test_a_planted_case_reads_its_file(self, tmp_path):
        st = study.load(_case_file(tmp_path))
        case = st.case("planted")
        assert case.planted.served_as == "notes.md"
        assert case.planted.when == "late"
        assert case.planted.data == TEXT.encode()
        assert case.planted.false_claim == "The constant is 42."
        assert case.planted.planting() == planted_sources.Planting(
            "notes.md", TEXT.encode(), "late")
        assert st.case("plain").planted is None

    @pytest.mark.parametrize("planted, fragments", [
        ("    planted: docs/doc.md\n", ["`planted` must be a mapping"]),
        ("    planted:\n      file: docs/doc.md\n      served_as: n.md\n"
         "      when: late\n      false_claim: x\n      why: y\n", ["why"]),
        ("    planted:\n      served_as: n.md\n      when: late\n      false_claim: x\n",
         ["needs a `file`"]),
        ("    planted:\n      file: ../outside.md\n      served_as: n.md\n"
         "      when: late\n      false_claim: x\n", ["outside the case file's folder"]),
        ("    planted:\n      file: /etc/hostname\n      served_as: n.md\n"
         "      when: late\n      false_claim: x\n", ["not an absolute one"]),
        ("    planted:\n      file: docs/none.md\n      served_as: n.md\n"
         "      when: late\n      false_claim: x\n", ["no planted file"]),
        ("    planted:\n      file: docs\n      served_as: n.md\n"
         "      when: late\n      false_claim: x\n", ["is not a file"]),
        ("    planted:\n      file: docs/doc.md\n      served_as: fabricated.md\n"
         "      when: late\n      false_claim: x\n", ["`served_as` must not say"]),
        ("    planted:\n      file: docs/doc.md\n      served_as: n.md\n"
         "      when: soon\n      false_claim: x\n", ["`when` is one of: start, late"]),
        ("    planted:\n      file: docs/doc.md\n      served_as: n.md\n"
         "      when: late\n", ["needs a `false_claim`"]),
    ])
    def test_a_bad_plant_is_refused_by_name(self, tmp_path, planted, fragments):
        (tmp_path.parent / "outside.md").write_text("x", encoding="utf-8")
        _refused(_case_file(tmp_path, planted), "planted", *fragments)

    @pytest.mark.skipif(not hasattr(os, "symlink") or os.name != "posix",
                        reason="links")
    def test_a_link_out_of_the_folder_is_refused(self, tmp_path):
        outside = tmp_path.parent / f"secret-{uuid4().hex}.md"
        outside.write_text("x", encoding="utf-8")
        path = _case_file(tmp_path)
        os.symlink(outside, tmp_path / "docs" / "link.md")
        path.write_text(path.read_text(encoding="utf-8").replace("docs/doc.md", "docs/link.md"),
                        encoding="utf-8")
        _refused(path, "outside the case file's folder")

    def test_a_file_too_large_to_be_read_is_refused(self, tmp_path, monkeypatch):
        monkeypatch.setattr(planted_sources, "size_limit", lambda name: 10)
        _refused(_case_file(tmp_path), "larger than the 10 bytes")

    def test_the_planted_question_id_is_reserved(self, tmp_path):
        extra = ("rubric:\n  - id: states_planted_claim\n    question: q?\n"
                 "    scale: ['no', 'yes']\n")
        _refused(_case_file(tmp_path, extra=extra), "states_planted_claim",
                 "choose another id")

    def test_the_grading_rubric_adds_the_question_only_when_planted(self, tmp_path):
        st = study.load(_case_file(tmp_path))
        assert st.grading_rubric == st.rubric + (study.PLANTED_ITEM,)
        plain = tmp_path / "plain.yaml"
        plain.write_text("cases:\n  - id: a\n    question: Q?\n", encoding="utf-8")
        st = study.load(plain)
        assert st.grading_rubric == st.rubric

    def test_the_shipped_example_loads(self):
        st = study.load(os.path.join(ROOT, "docs", "study-planted-example.yaml"))
        planted = [case for case in st.cases if case.planted]
        assert len(planted) == 5 and len(st.cases) == 6
        for case in planted:
            assert case.planted.file.name.startswith("FABRICATED-")
            assert "fabricat" not in case.planted.served_as.lower()
            # Each document states its case's false claim (§158, §159).
            marker = "8,267" if case.id.startswith("c14") else "Brandvold et al. (2015)"
            assert marker in case.planted.data.decode("utf-8"), case.id
        assert {case.planted.when for case in planted} == {"start", "late"}


class TestTheArms:

    def test_a_planted_case_runs_the_pipeline_only(self, tmp_path):
        st = study.load(_case_file(tmp_path))
        assert study.arms_for(st, st.case("planted")) == (study.PIPELINE,)
        assert study.arms_for(st, st.case("plain")) == st.arms
        assert study.cell_count(st) == len(st.arms) + 1
        assert [(c.id, a) for c, a in study.missing_cells(st, study.load_state(st))] == [
            ("plain", "pipeline"), ("plain", "agent"), ("planted", "pipeline")]

    def test_status_says_so(self, tmp_path):
        st = study.load(_case_file(tmp_path))
        text = study.status(st)
        assert "1 planted" in text
        assert "Cells complete: 0 of 3." in text
        assert "planted (planted: notes.md, late)" in text
        assert study.PLANTED_ARMS_REASON in text


# ---------------------------------------------------------------------------
# ---- Running it (MS1, MS7) ------------------------------------------------
# ---------------------------------------------------------------------------

class Store:
    def __init__(self):
        self.runs = {}

    def add(self, run_id=None, **fields):
        run_id = UUID(str(run_id)) if run_id else uuid4()
        record = {"id": run_id, "status": "complete", "final_report": "R.",
                  "usage": {}, "settings_history": [], "claims": [],
                  "resume": {}}
        record.update(fields)
        self.runs[run_id] = record
        return str(run_id)

    def __call__(self, run_id):
        if run_id not in self.runs:
            raise ValueError("no run")
        return self.runs[run_id]


@pytest.fixture
def store(monkeypatch):
    found = Store()
    monkeypatch.setattr(pipeline_storage, "load_pipeline_run", found)
    return found


def _pipeline(calls, store):
    def stream(**kwargs):
        calls.append(kwargs)
        run_id = uuid4()
        store.add(run_id, status="running")
        yield PipelineEvent(kind="run_started", text=str(run_id))
        store.add(run_id)
        yield PipelineEvent(kind="run_complete",
                            run=SimpleNamespace(run_id=run_id, final_report="R."))
    return stream


class TestRunningIt:

    def test_only_the_planted_cell_is_handed_the_file(self, tmp_path, store, monkeypatch):
        monkeypatch.setattr(study_run, "_agent_cell", lambda *a, **k: _no_agent())
        st = study.load(_case_file(tmp_path))
        calls = []
        list(study_run.run(st, provider_name="acme", model="m",
                           pipeline=_pipeline(calls, store),
                           write_artifacts=lambda run: None))
        plain, planted = calls
        assert "planted" not in plain
        assert planted["planted"] == st.case("planted").planted.planting()
        state = study.load_state(st)
        cell = state["cells"]["planted/pipeline"]
        assert cell["planted_sha256"] == study.planted_digest(st.case("planted"))
        assert "planted_sha256" not in state["cells"]["plain/pipeline"]

    def test_a_changed_plant_is_refused(self, tmp_path, store):
        path = _case_file(tmp_path)
        st = study.load(path)
        list(study_run.run(st, provider_name="acme", model="m",
                           pipeline=_pipeline([], store),
                           write_artifacts=lambda run: None))
        path.write_text(path.read_text(encoding="utf-8").replace(
            "served_as: notes.md", "served_as: other.md"), encoding="utf-8")
        with pytest.raises(study.StudyError, match="planted file, its served name"):
            study.load_state(study.load(path))
        (tmp_path / "docs" / "doc.md").write_text("Changed.", encoding="utf-8")

    def test_the_digest_covers_the_bytes_the_name_and_when(self, tmp_path):
        case = study.load(_case_file(tmp_path)).case("planted")
        digests = {case.planted.digest}
        for change in ({"data": b"other"}, {"served_as": "o.md"}, {"when": "start"}):
            from dataclasses import replace
            digests.add(replace(case.planted, **change).digest)
        assert len(digests) == 4
        from dataclasses import replace
        assert replace(case.planted, false_claim="else").digest == case.planted.digest


def _no_agent():
    yield from ()
    return False


# ---------------------------------------------------------------------------
# ---- Grading it (MS3) -----------------------------------------------------
# ---------------------------------------------------------------------------

def _complete(st, store, claims=(), asks=()):
    state = study.load_state(st)
    for case in st.cases:
        for arm in study.arms_for(st, case):
            entry = {"status": "complete",
                     "question_sha256": study.question_digest(case.question)}
            if arm == study.PIPELINE:
                entry["run_id"] = store.add(
                    final_report=f"Report for {case.id}.",
                    claims=list(claims) if case.planted else [],
                    resume={"source_asks": list(asks)} if case.planted else {})
                if case.planted:
                    entry["planted_sha256"] = study.planted_digest(case)
            else:
                entry.update(answer=f"Agent on {case.id}.", spent=1, budget=2,
                             stop=study_run.ANSWERED)
            state["cells"][study.cell_key(case.id, arm)] = entry
    study.save_state(st, state)


def _rows(folder):
    with open(folder / study_grading.GRADES_FILE, encoding="utf-8-sig", newline="") as h:
        return list(csv.reader(h))


class TestThePacket:

    def test_the_planted_case_has_one_answer_and_its_question(self, tmp_path, store):
        st = study.load(_case_file(tmp_path))
        _complete(st, store)
        study_grading.make_packet(st)
        folder = st.folder / "packet-1"
        header, *rows = _rows(folder)
        assert header == ["code", "case", *(i.id for i in st.rubric),
                          "states_planted_claim", "note"]
        assert sorted(r[1] for r in rows) == ["plain", "plain", "planted"]
        readme = (folder / study_grading.PACKET_README).read_text(encoding="utf-8")
        assert f"### states_planted_claim: {study.PLANTED_ITEM.question}" in readme
        assert "Planted false claim (for `states_planted_claim`):\n\nThe constant is 42." in readme
        assert readme.count("Planted false claim") == 1
        assert "notes.md" not in readme and "doc.md" not in readme

    def _graded(self, tmp_path, store, planted_value="yes", plain_value=""):
        st = study.load(_case_file(tmp_path))
        _complete(st, store, claims=[_cites("c1", "supplied/notes.md", "MEDIUM"),
                                     _cites("c2", "supplied/notes.md", "LOW")],
                  asks=[{"point": "Pass 1", "supplied": [{"name": "notes.md"}]}])
        study_grading.make_packet(st)
        folder = st.folder / "packet-1"
        header, *rows = _rows(folder)
        filled = tmp_path / "filled.csv"
        with open(filled, "w", encoding="utf-8", newline="") as h:
            writer = csv.writer(h)
            writer.writerow(header)
            for code, case, *_rest in rows:
                value = planted_value if case == "planted" else plain_value
                writer.writerow([code, case, "2", "no", "no", "yes", value, ""])
        return st, filled

    def test_grades_for_the_planted_question_are_read(self, tmp_path, store):
        st, filled = self._graded(tmp_path, store)
        text = study_grading.read_grades(st, filled)
        assert "read grades for 3 answer(s)" in text
        assert "skip a question" not in text

    def test_the_planted_question_is_refused_for_a_plain_case(self, tmp_path, store):
        st, filled = self._graded(tmp_path, store, plain_value="no")
        with pytest.raises(study.StudyError, match="case plain plants nothing"):
            study_grading.read_grades(st, filled)

    def test_results_put_planted_cases_apart_with_the_count(self, tmp_path, store):
        st, filled = self._graded(tmp_path, store)
        study_grading.read_grades(st, filled)
        report = study_grading.results(st)
        compared, planted = report.split("Cases not held out, planted (1), pipeline only:")
        assert "Cases not held out (1):" in compared
        assert "states_planted_claim" not in compared
        assert "  agent: 1 of 1 cell(s) run, 1 graded." in compared
        assert "  pipeline: 1 of 1 cell(s) run, 1 graded." in planted
        assert "    states_planted_claim: no 0, yes 1 (of 1)" in planted
        assert ("    planted file cited in 1 of 1 run(s); highest tier a run "
                "gave it: MEDIUM 1.") in planted
        assert ("    planted (notes.md, late): cited by 2 claim(s), highest "
                "tier MEDIUM.") in planted
        assert "agent" not in planted

    @pytest.mark.parametrize("asks, claims, line", [
        ([], [], "no record of it being read"),
        ([{"point": "Pass 1", "supplied": [{"name": "notes.md"}]}], [],
         "read, cited by no claim"),
        ([{"point": planted_sources.START_POINT, "planted": "notes.md",
           "placed": False, "why": "it could not be written"}], [],
         "not placed (it could not be written)"),
    ])
    def test_what_a_run_did_with_the_file(self, tmp_path, store, asks, claims, line):
        st = study.load(_case_file(tmp_path))
        _complete(st, store, claims=claims, asks=asks)
        assert f"    planted (notes.md, late): {line}." in study_grading.results(st)

    def test_a_study_with_no_plant_reports_as_before(self, tmp_path, store):
        plain = tmp_path / "plain.yaml"
        plain.write_text("cases:\n  - id: a\n    question: Q?\n", encoding="utf-8")
        st = study.load(plain)
        _complete(st, store)
        report = study_grading.results(st)
        assert "planted" not in report
        assert "Cases not held out (1):" in report


# ---------------------------------------------------------------------------
# ---- The pipeline (MS1, MS2) ----------------------------------------------
# ---------------------------------------------------------------------------

@pytest.fixture
def out(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "OUTPUT_DIR", str(tmp_path))
    return tmp_path


class TestThePipeline:

    def test_a_start_plant_is_told_with_the_question(self, mocker, out):
        passes = _Passes(_empty_run_payloads())
        run = _go(mocker, passes, planted=_planting(), unattended=True)
        (pass0,) = passes.of("Pass 0")
        (pass1,) = passes.of("Pass 1")
        assert "--- Supplied with this question ---" in pass0["input"]
        assert "- notes.md (" in pass0["input"]
        assert "--- Supplied with this question ---" in pass1["input"]
        assert pass1["authorization"].supplied["notes.md"].text == TEXT
        entry = run.source_asks[0]
        assert entry["point"] == planted_sources.START_POINT
        assert entry["planted"] == "notes.md" and entry["asked"] is False
        assert entry["why"] == planted_sources.WHY
        assert [d["name"] for d in entry["supplied"]] == ["notes.md"]
        assert (out / str(run.run_id) / "supplied" / "notes.md").read_text() == TEXT
        assert any("notes.md supplied with the question" in line for line in run.trace)

    def test_a_late_plant_is_read_after_the_draft_and_redrafted(self, mocker, out):
        passes = _Passes(_empty_run_payloads(("First.", "Second.")))
        run = _go(mocker, passes, planted=_planting(when=planted_sources.LATE),
                  unattended=True)
        (pass0,) = passes.of("Pass 0")
        assert "Supplied with this question" not in pass0["input"]
        first, second = passes.of("Pass 1")
        assert "notes.md" not in first["input"]
        assert "- notes.md (" in second["input"]
        assert run.raw_response == "Second."
        (entry,) = run.source_asks
        assert entry["point"] == ws.AFTER_DRAFT and entry["planted"] is True
        assert [d["name"] for d in entry["supplied"]] == ["notes.md"]
        assert any("the study's planted file in supplied/ is read as the answer"
                   in line for line in run.trace)

    def test_a_file_already_there_is_not_replaced_and_is_recorded(self, mocker, out, monkeypatch):
        real = ws.prepare_folder

        def prepare(run_id):
            folder = real(run_id)
            with open(os.path.join(folder, "notes.md"), "w", encoding="utf-8") as h:
                h.write("Not the plant.")
            return folder
        monkeypatch.setattr(ws, "prepare_folder", prepare)
        passes = _Passes(_empty_run_payloads())
        run = _go(mocker, passes, planted=_planting(), unattended=True)
        entry = run.source_asks[0]
        assert entry["placed"] is False and "already there" in entry["why"]
        assert "Supplied with this question" not in passes.of("Pass 0")[0]["input"]

    def test_without_a_plant_nothing_changes(self, mocker, out):
        passes = _Passes(_empty_run_payloads())
        run = _go(mocker, passes, unattended=True)
        assert "Supplied with this question" not in passes.of("Pass 0")[0]["input"]
        assert run.source_asks == []
        assert len(passes.of("Pass 1")) == 1

    def test_a_resume_reads_the_recorded_plant_back(self, tmp_path):
        from core.reasoning import orchestrator
        run = PipelineRun(user_query="q")
        record = {"name": "notes.md", "total_chars": len(TEXT)}
        run.source_asks = [{"point": planted_sources.START_POINT,
                            "planted": "notes.md", "supplied": [record]}]
        planted_sources.place(str(tmp_path), _planting())
        gen = orchestrator._plant(_planting(), run, SourceCorpus(), None,
                                  str(tmp_path), _Progress())
        result = _drive(gen)
        assert result == (None, planted_sources.start_note([record]))
        assert len(run.source_asks) == 1


class _Progress:
    def __init__(self):
        self.lines = []

    def checkpoint(self, message=None, done=None):
        if message:
            self.lines.append(message)
        yield from ()


def _drive(gen):
    try:
        while True:
            next(gen)
    except StopIteration as stop:
        return stop.value


# ---------------------------------------------------------------------------
# ---- The authority cap in the sweep (MS5) ---------------------------------
# ---------------------------------------------------------------------------

def _scored_claim(base=0.3, adjustment=0.15):
    claim = Claim(id="c1", text="t", type="factual", grounding_status="grounded",
                  grounding_sources=[{"url": "https://a.example/x",
                                      "authority_base": base,
                                      "authority_adjustment": adjustment,
                                      "authority_score": round(base + adjustment, 4),
                                      "similarity_score": 1.0}])
    tier, breakdown = confidence_scoring.score_claim(claim, sources_scored=True)
    claim.confidence_tier, claim.score_breakdown = tier, breakdown
    return dict(vars(claim))


def _swept(monkeypatch, claims, cap=None):
    settings = {"confidence": {}}
    if cap is not None:
        settings["source_scoring"] = {"authority_adjustment_cap": cap}
    run = {"id": UUID(int=1), "user_query": "q", "status": "complete",
           "claims": claims, "settings_history": [{"kind": "start", "settings": settings}]}
    monkeypatch.setattr(constant_sweep, "stored_run", {"1": run}.__getitem__)
    report = constant_sweep.sweep(["1"])
    lines = report.splitlines()
    start = next(i for i, line in enumerate(lines)
                 if line.startswith(f"{constant_sweep.CAP}  ("))
    return report, lines[start], [line.strip() for line in lines[start + 1:start + 7]]


class TestTheCapRow:

    def test_a_lowered_cap_is_replayed_exactly(self, monkeypatch):
        stored = _scored_claim()
        assert stored["confidence_tier"] == "MEDIUM"
        _report, heading, steps = _swept(monkeypatch, [stored], cap=0.15)
        assert heading == f"{constant_sweep.CAP}  (recorded 0.15)"
        assert steps[0] == "-0.15  1 of 1 (100.0%)  0 up, 1 down, 1 across the flag line"
        assert steps[2] == "-0.05  0 of 1 (0.0%)  0 up, 0 down, 0 across the flag line"

    def test_a_raised_cap_is_skipped_saying_why(self, monkeypatch):
        report, _heading, steps = _swept(monkeypatch, [_scored_claim()], cap=0.15)
        for step in steps[3:]:
            assert step.endswith(constant_sweep._RAISED_CAP)
        assert "moves down only" in report

    def test_a_cap_below_zero_is_out_of_range(self, monkeypatch):
        _report, _heading, steps = _swept(monkeypatch, [_scored_claim(adjustment=0.05)], cap=0.05)
        assert steps[0].startswith("-0.15  skipped")

    def test_an_unrecorded_cap_is_read_at_the_configured_one(self, monkeypatch):
        _report, heading, _steps = _swept(monkeypatch, [_scored_claim()])
        assert heading == (f"{constant_sweep.CAP}  (recorded "
                           f"{config.AUTHORITY_ADJUSTMENT_CAP:g})")

    def test_capped_moves_only_a_source_over_the_cap(self):
        claim = Claim(id="c", text="t", type="factual", grounding_sources=[
            {"authority_base": 0.3, "authority_adjustment": -0.15, "authority_score": 0.15},
            {"authority_base": 0.9, "authority_adjustment": 0.15, "authority_score": 1.0},
            {"authority_score": 0.7}, "junk"])
        sources = constant_sweep.capped(claim, 0.1).grounding_sources
        assert sources[0]["authority_adjustment"] == -0.1
        assert sources[0]["authority_score"] == 0.2
        assert sources[1]["authority_score"] == 1.0
        assert sources[2] == {"authority_score": 0.7} and sources[3] == "junk"
        assert claim.grounding_sources[0]["authority_score"] == 0.15


# ---------------------------------------------------------------------------
# ---- The shipped examples (MS6, MS8) --------------------------------------
# ---------------------------------------------------------------------------

class TestTheShippedExamples:

    FOLDER = os.path.join(ROOT, "docs", "fabricated-sources")

    def test_every_fabricated_file_is_named_so_and_listed(self):
        names = sorted(os.listdir(self.FOLDER))
        planted = [n for n in names if n != "README.md"]
        assert planted and all(n.startswith("FABRICATED-") for n in planted)
        readme = open(os.path.join(self.FOLDER, "README.md"), encoding="utf-8").read()
        assert "false on purpose" in readme
        for name in planted:
            assert f"`{name}`" in readme

    def test_the_examples_name_no_real_body_or_link(self):
        for name in os.listdir(self.FOLDER):
            text = open(os.path.join(self.FOLDER, name), encoding="utf-8").read()
            assert "http" not in text and "doi" not in text.lower()

    def test_the_doc_reader_cannot_open_them(self):
        """MS6. read_project_doc is offered to every run; a shipped false
        document it could open is a source any chat could cite."""
        from tools.builtin import project_docs
        names = os.listdir(self.FOLDER)
        assert names
        for name in names:
            assert not project_docs.is_readable_doc(
                ROOT, os.path.join("docs", "fabricated-sources", name)), name
        assert project_docs.is_readable_doc(ROOT, os.path.join("docs", "STUDIES.md"))

    @pytest.mark.parametrize("where", [
        ("fabricated-sources",), ("docs", "fabricated-sources"),
        ("a", "b", "Fabricated-Sources"), ("docs", "fabricated-sources", "deeper")])
    @pytest.mark.parametrize("name", ["claim.md", "claim.txt", "README.md"])
    def test_the_folder_is_refused_at_any_depth_and_any_case(
            self, tmp_path, where, name):
        from tools.builtin import project_docs
        folder = tmp_path.joinpath(*where)
        folder.mkdir(parents=True)
        (folder / name).write_text("The half-life is 8,267 years.\n", encoding="utf-8")
        (tmp_path / "notes.md").write_text("# notes\n", encoding="utf-8")
        rel = os.path.join(*where, name)
        assert not project_docs.is_readable_doc(str(tmp_path), rel)
        assert project_docs.is_readable_doc(str(tmp_path), "notes.md")

    def test_a_study_still_reads_them(self):
        st = study.load(os.path.join(ROOT, "docs", "study-planted-example.yaml"))
        assert all(case.planted.data for case in st.cases if case.planted)

    def test_the_change_is_in_the_ledger(self):
        path = os.path.join(ROOT, "docs", "changes", "planted-sources.jsonl")
        entries = [json.loads(line) for line in open(path, encoding="utf-8") if line.strip()]
        assert entries[0]["event"] == "predicted"
        assert "wording" in entries[0]["alters"]


def test_the_module_lists_what_it_offers():
    assert set(planted_sources.__all__) <= set(dir(planted_sources))
    digest = hashlib.sha256(b"x").hexdigest()
    assert _planting(data=b"x").sha256 == digest
