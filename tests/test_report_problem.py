"""
ROADMAP_v4 §164 (PB1-PB5): a research pass can report what got in its way.

  PB1 -- offered in research passes only, where the run keeps a problem log
  PB2 -- off until `report_problems` is turned on
  PB3 -- each report is one line of the run's trace, which a resume restores
  PB4 -- one line, at most MAX_CHARS, at most MAX_PROBLEMS a run, no repeats
  PB5 -- problems.md, linked from the top of report.md, when there are any
"""

from __future__ import annotations

import json

import pytest

import config
from core import problem_log
from core.approval import RunAuthorization
from core.loop import RunAgentLoop, _pass_problems
from core.problem_log import (
    MAX_CHARS,
    MAX_PROBLEMS,
    PassProblems,
    Problem,
    ProblemLog,
    parse_line,
    problems_from_trace,
    trace_line,
)
from tests.conftest import drain, make_model_response
from tools.builtin import report_problem
from tools.context import RunInfo
from tools.registry import registry


def _allow(monkeypatch):
    monkeypatch.setattr(config, "REPORT_PROBLEMS", True)


def _names(**kwargs):
    return {s["name"] for s in registry.schemas(**kwargs)}


# ---- PB3, PB4: the log ------------------------------------------------------

class TestTheLog:

    def test_a_report_is_kept_and_traced_in_the_shared_list(self):
        trace = ["Pass 0 done."]
        log = ProblemLog(trace)
        assert log.report("Pass 1", "fetch_url fails on every page", True) == "kept"
        assert log.problems == [Problem("Pass 1", "fetch_url fails on every page", True)]
        assert trace == ["Pass 0 done.",
                         "Problem reported by Pass 1 (blocking): "
                         "fetch_url fails on every page"]

    def test_a_repeat_from_the_same_pass_is_not_kept_twice(self):
        log = ProblemLog([])
        log.report("Pass 1", "x fails")
        assert log.report("Pass 1", "x   fails") == "repeat"
        assert log.report("Pass 2", "x fails") == "kept"
        assert len(log.trace) == 2

    def test_the_run_keeps_at_most_max_problems(self):
        log = ProblemLog([])
        for index in range(MAX_PROBLEMS):
            assert log.report("Pass 1", f"problem {index}") == "kept"
        assert log.report("Pass 1", "one more") == "full"
        assert len(log.problems) == len(log.trace) == MAX_PROBLEMS

    def test_a_report_is_one_line_and_cut_at_max_chars(self):
        log = ProblemLog([])
        log.report("Pass 1", "# a heading\n\n- and a list\n" + "y" * 2000)
        (line,) = log.trace
        assert "\n" not in line
        (problem,) = log.problems
        assert problem.text.startswith("# a heading - and a list y")
        assert len(problem.text) == MAX_CHARS and problem.text.endswith("…")

    def test_a_line_reads_back_as_the_report_it_was(self):
        for problem in (Problem("Pass 3a", "no access: a.pdf", True),
                        Problem("Final synthesis", "two rules disagree", False)):
            assert parse_line(trace_line(problem)) == problem

    def test_other_lines_are_not_reports(self):
        for line in ("Pass 1 done.", "Problem reported by", "",
                     "Problem reported by Pass 1 nothing after"):
            assert parse_line(line) is None

    def test_a_resumed_run_starts_with_its_earlier_reports(self):
        earlier = ProblemLog([])
        earlier.report("Pass 1", "a", False)
        resumed = ProblemLog(list(earlier.trace) + ["Resume: from Pass 2."])
        assert resumed.problems == earlier.problems
        assert resumed.report("Pass 1", "a") == "repeat"

    def test_the_pass_view_tags_its_own_pass(self):
        log = ProblemLog([])
        log.for_pass("Pass 2").report("stuck")
        assert log.problems == [Problem("Pass 2", "stuck", False)]


# ---- The tool ---------------------------------------------------------------

class TestTheTool:

    def _run(self, params, log=None):
        problems = log.for_pass("Pass 1") if log is not None else None
        return report_problem.run(params, parent_run=RunInfo(
            model="m", provider_name="p", problems=problems))

    def test_it_keeps_the_report(self):
        log = ProblemLog([])
        result = self._run({"problem": "arxiv_search times out", "blocking": True}, log)
        assert result["recorded"] is True
        assert log.problems == [Problem("Pass 1", "arxiv_search times out", True)]

    def test_blocking_defaults_to_false(self):
        log = ProblemLog([])
        self._run({"problem": "slow"}, log)
        assert log.problems[0].blocking is False

    def test_without_a_log_it_says_where_to_put_it(self):
        assert "answer" in self._run({"problem": "x"})["error"]
        assert "answer" in report_problem.run({"problem": "x"})["error"]

    def test_a_repeat_and_a_full_log_are_not_recorded(self):
        log = ProblemLog([])
        self._run({"problem": "x"}, log)
        assert self._run({"problem": "x"}, log)["recorded"] is False
        for index in range(MAX_PROBLEMS - 1):
            self._run({"problem": f"p{index}"}, log)
        result = self._run({"problem": "one more"}, log)
        assert result["recorded"] is False and str(MAX_PROBLEMS) in result["note"]

    def test_a_cut_report_says_so(self):
        log = ProblemLog([])
        assert "first" in self._run({"problem": "z" * (MAX_CHARS + 50)}, log)["note"]
        assert "first" not in self._run({"problem": "short"}, log)["note"]

    def test_an_empty_report_is_refused_by_its_schema(self):
        with pytest.raises(ValueError):
            report_problem.run({"problem": ""})


# ---- PB1, PB2: where it is offered ------------------------------------------

class TestWhereItIsOffered:

    def test_off_by_default(self):
        assert config.REPORT_PROBLEMS is False
        # The switch is the key, not the permission (PB2): the tool ships
        # allowed, as propose_skill does beside propose_skills.
        assert config.ToolPermissions().report_problem is True
        assert config.ToolApprovals().report_problem is False
        assert "report_problem" not in _names(problems=True)
        assert not registry.is_advertised("report_problem", problems=True)

    def test_on_it_is_offered_only_where_the_run_keeps_a_log(self, monkeypatch):
        _allow(monkeypatch)
        assert "report_problem" not in _names()
        assert "report_problem" in _names(problems=True)
        assert "report_problem" in _names(callable_only=True, problems=True)
        assert registry.is_advertised("report_problem", problems=True)
        assert "report_problem" not in registry.headless_hidden()

    def test_dispatch_reaches_the_passs_log(self, monkeypatch):
        _allow(monkeypatch)
        log = ProblemLog([])
        registry.dispatch("report_problem", {"problem": "no key"},
                          parent_run=RunInfo(model="m", provider_name="p",
                                             problems=log.for_pass("Pass 2")))
        assert log.problems == [Problem("Pass 2", "no key", False)]

    def test_off_a_call_keeps_nothing(self):
        """`available_check` hides the tool; it does not stop a call to it.
        With the key off no run holds a log (PB2), so a call the model makes
        anyway keeps nothing and is told to say it in its answer."""
        result = registry.dispatch("report_problem", {"problem": "x"},
                                   parent_run=RunInfo(model="m", provider_name="p"))
        assert "answer" in result["error"]


class TestOnlyAResearchPassGetsTheLog:

    def test_no_log_on_the_bundle_gives_none(self):
        assert _pass_problems(None, "Pass 1") is None
        assert _pass_problems(RunAuthorization(), "Pass 1") is None

    def test_a_log_gives_this_passs_view(self):
        auth = RunAuthorization()
        auth.problems = ProblemLog([])
        view = _pass_problems(auth, "Pass 3b")
        assert isinstance(view, PassProblems) and view.pass_id == "Pass 3b"
        assert view.log is auth.problems

    def test_a_research_pass_hands_it_to_the_loop(self, mocker):
        seen = {}

        def fake_run(*args, **kwargs):
            seen.update(kwargs)
            final = type("E", (), {"final_response": make_model_response(text="ok")})()
            return iter([final])

        mocker.patch.object(RunAgentLoop, "_run", side_effect=fake_run)
        auth = RunAuthorization()
        auth.problems = ProblemLog([])
        drain(RunAgentLoop.stream_deep_research_mode(
            "input", "m", "Pass 2", authorization=auth))
        assert seen["problems"].pass_id == "Pass 2"
        assert seen["problems"].log is auth.problems

    def test_a_conversation_turn_carries_no_log(self):
        from core.loop import _authorization_kwargs
        auth = RunAuthorization()
        auth.problems = ProblemLog([])
        assert "problems" not in _authorization_kwargs(auth)


# ---- PB3, PB5: through the pipeline and into the output -------------------

class _Reporting:
    """The pipeline's passes, one of which reports through the bundle it was
    handed, as report_problem would from inside the loop."""

    def __init__(self, passes, reports):
        self.passes = passes
        self.reports = dict(reports)

    def __call__(self, **kwargs):
        pass_id = kwargs.get("pass_id")
        for text, blocking in self.reports.pop(pass_id, ()):
            kwargs["authorization"].problems.for_pass(pass_id).report(text, blocking)
        return self.passes(**kwargs)


@pytest.fixture
def out(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "OUTPUT_DIR", str(tmp_path))
    return tmp_path


class TestInThePipeline:

    @pytest.fixture(autouse=True)
    def _on(self, monkeypatch):
        _allow(monkeypatch)

    def _go(self, mocker, reports):
        from tests.test_wanted_sources import _empty_run_payloads, _go, _Passes
        return _go(mocker, _Reporting(_Passes(_empty_run_payloads()), reports))

    @staticmethod
    def _written(run):
        from pathlib import Path

        from core.reasoning import output_writer
        return Path(output_writer.write_run_artifacts(run))

    def test_a_report_is_in_the_trace_and_on_a_linked_page(self, mocker, out):
        run = self._go(mocker, {"Pass 1": [("fetch_url is refused", True)]})
        assert "Problem reported by Pass 1 (blocking): fetch_url is refused" in run.trace
        folder = self._written(run)
        page = (folder / problem_log.FILENAME).read_text(encoding="utf-8")
        assert "- **Pass 1** (blocking): fetch_url is refused" in page
        report = (folder / "report.md").read_text(encoding="utf-8")
        assert report.startswith(
            "> The run reported 1 problem(s) with what it was given or could "
            "reach, 1 of them blocking: see [problems.md](problems.md).")
        assert "fetch_url is refused" in (folder / "trace.md").read_text(encoding="utf-8")

    def test_no_report_no_page_and_the_report_unchanged(self, mocker, out):
        run = self._go(mocker, {})
        folder = self._written(run)
        assert not (folder / problem_log.FILENAME).exists()
        assert "problems.md" not in (folder / "report.md").read_text(encoding="utf-8")

    def test_reports_from_two_passes_are_listed_in_order(self, mocker, out):
        run = self._go(mocker, {"Pass 1": [("a", False)],
                                "Final synthesis": [("b", False)]})
        assert [p.pass_id for p in problems_from_trace(run.trace)] == [
            "Pass 1", "Final synthesis"]

    def test_the_bundle_shares_the_runs_trace(self, mocker, out):
        held = {}

        class Keep(_Reporting):
            def __call__(self, **kwargs):
                held["log"] = kwargs["authorization"].problems
                return super().__call__(**kwargs)

        from tests.test_wanted_sources import _empty_run_payloads, _go, _Passes
        run = _go(mocker, Keep(_Passes(_empty_run_payloads()), {}))
        assert held["log"].trace is run.trace

    def test_off_the_run_keeps_no_log(self, mocker, out, monkeypatch):
        """PB2: with the key off nothing is offered and nothing written."""
        monkeypatch.setattr(config, "REPORT_PROBLEMS", False)
        held = {}

        class Keep(_Reporting):
            def __call__(self, **kwargs):
                held.setdefault("logs", []).append(kwargs["authorization"].problems)
                return self.passes(**kwargs)

        from tests.test_wanted_sources import _empty_run_payloads, _go, _Passes
        run = _go(mocker, Keep(_Passes(_empty_run_payloads()), {}))
        assert held["logs"] and set(held["logs"]) == {None}
        assert not (self._written(run) / problem_log.FILENAME).exists()


class TestThePage:

    def test_it_lists_every_report_and_says_whose_words_they_are(self):
        page = problem_log.problems_page([Problem("Pass 1", "a", True),
                                          Problem("Pass 2", "b", False)])
        assert page.startswith("# Problems the run reported\n")
        assert "2 problem(s)" in page and "1 of them" in page
        assert "model's own words" in page
        assert page.endswith("- **Pass 1** (blocking): a\n- **Pass 2**: b\n")

    def test_the_link_leaves_out_blocking_when_none_is(self):
        line = problem_log.report_link([Problem("Pass 1", "a", False)])
        assert "blocking" not in line and "[problems.md](problems.md)" in line

    def test_a_scout_report_links_it_too(self, tmp_path, monkeypatch):
        from core.reasoning import output_writer
        from core.reasoning.base import PipelineRun
        written = {}
        run = PipelineRun(user_query="q")
        run.trace = [trace_line(Problem("Pass 1", "a", False))]
        run.final_report = "THE LIST"
        output_writer._write_scout(run, lambda name, text: written.__setitem__(name, text))
        assert written["report.md"].endswith("\n\nTHE LIST")
        assert written["report.md"].startswith("> The run reported 1 problem(s)")
        assert problem_log.FILENAME in written

    def test_the_tool_schema_is_valid_json(self):
        assert json.loads(json.dumps(report_problem.TOOL_SCHEMA))["name"] == "report_problem"
