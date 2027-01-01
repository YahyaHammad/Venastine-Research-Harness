"""ROADMAP_v3 §116 (QA1, QA2, QA4): how to ask it a question.

QA1 is docs/ASKING.md and its short form, which `/research --help` prints
instead of starting a run on "--help" (measured before this batch). QA2 is
the model table, built from this machine's stored runs because a table in
the repository would name providers and models. QA4 is the host fallback
described before the setting that allows it, in every message that names it.

Provider and model names in this file are invented, for the reason the
table is not committed.
"""

import ast
import json
import os
import re
import subprocess  # nosec B404 - the store reader is driven on real SQLite in a child Python
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

import pytest
import yaml

from core.reasoning import model_table, pipeline_storage, question_guide
from core.reasoning.json_retry import CORRECTIVE_TAIL, stream_until_json
from security import sandbox
from security.capability import CommandProfile
from security.sandbox import SANDBOXED, SandboxUnavailable

ROOT = Path(__file__).resolve().parents[1]
GUIDE_TEXT = (ROOT / "docs" / "ASKING.md").read_text(encoding="utf-8")


def _config():
    return yaml.safe_load((ROOT / "config.yaml").read_text(encoding="utf-8"))


# ---------------------------------------------------------------------------
# ---- Stored runs, as runs_for_model_table gives them ---------------------
# ---------------------------------------------------------------------------

def _model(provider, model, effort):
    return {"provider": provider, "model": model, "effort": effort}


def _attempt(provider="acme", model="model-1", effort="high", *, critic=None,
             ensemble=(), adjustments=(), kind="start"):
    primary = _model(provider, model, effort)
    return {"kind": kind, "adjustments": list(adjustments), "settings": {
        "models": {
            "primary": primary,
            "critic": _model(*critic, effort) if critic else dict(primary),
            "ensemble": [_model(p, m, effort) for p, m in ensemble],
        }}}


def _usage(*blocks, calls=None):
    """A stored run total: each block (provider, model, input, output),
    reported on every call unless `calls` says on how many of more."""
    models = []
    for provider, model, tokens_in, tokens_out in blocks:
        made, seen = calls or (1, 1)
        models.append({"provider": provider, "model": model, "calls": made,
                       "totals": {"input_tokens": tokens_in,
                                  "output_tokens": tokens_out},
                       "reported": {"input_tokens": seen,
                                    "output_tokens": seen}})
    return {"version": 1, "seconds": 10.0,
            "passes": [{"pass": "Pass 1", "runs": 1, "seconds": 10.0,
                        "models": models}]}


def _run(status="complete", history=None, *, usage=None, trace=(),
         resume=None):
    return {"status": status,
            "settings_history": [_attempt()] if history is None else history,
            "usage": _usage(("acme", "model-1", 1000, 100))
            if usage is None else usage,
            "trace": list(trace), "resume": resume or {}}


def _correction(label="Pass 2"):
    return (f"{label}: JSON parse failed on attempt 1/3 (Expecting value), "
            f"{CORRECTIVE_TAIL}")


def _rows(report):
    """The report's setup blocks, keyed by their first line."""
    blocks, current = {}, None
    for line in report.splitlines()[2:]:
        if not line or line.startswith("Left out:"):
            current = None
            continue
        if not line.startswith("  "):
            current = blocks.setdefault(line, [])
        elif current is not None:
            current.append(line.strip())
    return blocks


# ===========================================================================
# ---- QA1: /research --help starts no run ----------------------------------
# ===========================================================================

@pytest.fixture
def tui(monkeypatch):
    """`_cmd_research` with a stub app, and `_start_research` recording
    the question a run would have started on."""
    import tui.app as tapp

    started = []
    monkeypatch.setattr(tapp, "_start_research",
                        lambda app, query, auth, resume=None: started.append(query))
    monkeypatch.setattr(tapp, "_authorization_for", lambda app, granted: None)
    app = SimpleNamespace(
        _settings={}, _transcript=Mock(),
        refuse_if_occupied=Mock(return_value=False),
        call_from_thread=lambda fn, *args: fn(*args),
        run_worker=lambda worker, **_kwargs: worker())
    return tapp, app, started


def _written(app):
    return [call.args[0] for call in app._transcript.write_system.call_args_list]


class TestTheHelpStartsNoRun:

    @pytest.mark.parametrize("typed", ["--help", "-h", "--attended -h",
                                       "--grant --scout --help"])
    def test_help_prints_the_guide_and_starts_nothing(self, tui, typed):
        tapp, app, started = tui
        tapp._cmd_research(app, typed)
        assert started == []
        lines = _written(app)
        assert lines[0] == tapp.research_usage()
        assert lines[1:] == question_guide.short_lines()
        app._transcript.write_error.assert_not_called()

    def test_a_flag_inside_the_question_stays_the_question(self, tui):
        tapp, app, started = tui
        tapp._cmd_research(app, "what does -h do")
        tapp._cmd_research(app, "is --help a flag")
        assert started == ["what does -h do", "is --help a flag"]

    def test_the_word_help_alone_is_a_question(self, tui):
        """Only the flag spellings are help; a bare word is what a run on
        the word would be asked."""
        tapp, app, started = tui
        tapp._cmd_research(app, "help")
        assert started == ["help"]

    def test_the_bare_command_says_the_same_usage(self, tui):
        tapp, app, _started = tui
        tapp._cmd_research(app, "")
        app._transcript.write_error.assert_called_once_with(tapp.research_usage())

    def test_the_usage_is_the_registrys_own(self):
        from core.commands import lookup
        from tui.app import research_usage

        assert research_usage() == f"Usage: /research {lookup('research').usage}"

    def test_the_usage_names_every_option_research_takes(self):
        """The registry's line had fallen behind `--unattended` and
        `--scout`; it names everything the command reads now."""
        from core.commands import lookup
        from tui.app import _RESEARCH_FLAGS

        usage = lookup("research").usage
        # --grant-tools is the CLI's spelling of --grant, accepted as an alias.
        for flag in (*_RESEARCH_FLAGS, "--resume", "--compare", "--settings",
                     "--sweep", "--models", "--help"):
            if flag != "--grant-tools":
                assert flag in usage, flag

    def test_the_short_guide_ends_on_the_whole_guide(self):
        assert question_guide.short_lines()[-1] == (
            f"The whole guide: {question_guide.GUIDE}")


# ===========================================================================
# ---- QA1: the guide itself ------------------------------------------------
# ===========================================================================

class TestTheGuide:

    def test_the_path_is_the_guide_in_this_tree(self):
        assert question_guide.GUIDE == ROOT / "docs" / "ASKING.md"
        assert question_guide.GUIDE.is_file()

    def test_each_short_point_is_the_guides_own(self):
        for point in question_guide.POINTS:
            assert point.lower() in GUIDE_TEXT.lower(), point

    def test_the_short_form_has_every_point_the_guide_numbers(self):
        """The guide's numbered points, in order, are the short form's: one
        dropped from either side fails."""
        section = GUIDE_TEXT.split("## A question that works well names three things")[1]
        section = section.split("\n## ")[0]
        numbered = re.findall(r"^\d\. \*\*(.+?)\.\*\*", section, re.MULTILINE)
        assert [point.lower() for point in numbered] == list(question_guide.POINTS)

    def test_the_npm_package_ships_it(self):
        files = json.loads((ROOT / "package.json").read_text(encoding="utf-8"))["files"]
        assert "docs/ASKING.md" in files

    def test_the_readme_links_it(self):
        readme = (ROOT / "README.md").read_text(encoding="utf-8")
        assert "(./docs/ASKING.md)" in readme

    def test_the_clis_mode_help_names_it(self):
        import main

        parser = main.build_parser()
        mode = next(action for action in parser._actions
                    if "--mode" in action.option_strings)
        assert str(question_guide.GUIDE) in mode.help

    def test_the_worked_example_is_weak_then_strong(self):
        assert GUIDE_TEXT.index("**Weak:**") < GUIDE_TEXT.index("**Stronger:**")

    def test_it_names_no_model(self):
        """The table is generated, not written down, so the guide has no
        reason to name one; every model the config names is checked."""
        facts = yaml.safe_load((ROOT / "facts.yaml").read_text(
            encoding="utf-8"))
        names = set(facts["model_context_windows"])
        names |= set(facts["model_effort_levels"])
        assert names
        lowered = GUIDE_TEXT.lower()
        assert not [name for name in names if name.lower() in lowered]

    def test_the_json_passes_it_lists_are_the_pipelines(self):
        source = (ROOT / "core" / "reasoning" / "orchestrator.py").read_text(
            encoding="utf-8")
        # A pass that answers for claims is called through `batched`
        # since batch 350 (ROADMAP_v3 §104, OC2).
        labels = sorted(set(re.findall(
            r'_run_pass_with_json_retry\("Pass (\w+)"', source))
            | set(re.findall(r'\bbatched\(\s*"Pass (\w+)"', source)),
            key=lambda label: (int(label[0]), label))
        assert labels == ["0", "2", "3a", "3b", "3c", "4", "6a", "6b"]
        written = ", ".join(labels[:-1]) + f" and {labels[-1]}"
        assert f"**Eight passes answer in JSON** ({written})" in GUIDE_TEXT

    def test_the_critic_passes_it_names_are_the_pipelines(self):
        source = (ROOT / "core" / "reasoning" / "orchestrator.py").read_text(
            encoding="utf-8")
        critic = sorted(set(re.findall(
            r'_run_pass_with_json_retry\("Pass (\w+)", [^\n]*?critic_model', source))
            | set(re.findall(r'\bbatched\(\s*"Pass (\w+)",[^)]*?'
                             r'model=critic_model', source)))
        assert critic == ["3a", "3b", "6b"]
        assert "runs Passes 3a, 3b and 6b on another model" in GUIDE_TEXT

    def test_the_shipped_values_it_states_are_the_configs(self):
        config = _config()
        assert config["research_format_retries"] == 2
        assert "`research_format_retries` times (shipped 2)" in GUIDE_TEXT
        assert f"(shipped {config['max_output_tokens']:,})" in GUIDE_TEXT
        assert f"`effort` in `config.yaml` (shipped `{config['effort']}`)" in GUIDE_TEXT
        assert config["tools"]["shell"] == "disabled"
        assert "(`tools.shell: disabled`)" in GUIDE_TEXT

    @pytest.mark.parametrize("key", [
        "research_format_retries", "max_output_tokens",
        "critic_model", "effort", "models",
        "network_allowed_commands", "host_fallback",
        "host_commands"])
    def test_every_setting_it_names_exists(self, key):
        assert f"`{key}" in GUIDE_TEXT
        text = (ROOT / "config.yaml").read_text(encoding="utf-8")
        assert re.search(rf"^\s*{key}:", text, re.MULTILINE), key

    def test_the_non_factual_cap_holds_a_claim_below_high(self):
        """The guide says so; the formula's constants are what make it so."""
        from core.reasoning import confidence_scoring

        weights = confidence_scoring.default_weights()
        assert weights["non_factual_score_cap"] < weights["tier_thresholds"]["HIGH"]
        assert "capped below HIGH" in GUIDE_TEXT

    def test_it_says_what_the_fallback_does_before_naming_it(self):
        does = GUIDE_TEXT.index("directly on this machine, as you")
        assert does < GUIDE_TEXT.index("`host_fallback: true`")


# ===========================================================================
# ---- QA2: the model table -------------------------------------------------
# ===========================================================================

class TestOneRowIsOneSetup:

    @staticmethod
    def _captured(**kwargs):
        """An attempt as a run records it: `run_settings.capture` itself,
        so the table reads the shape that ships, not one written here."""
        from core.reasoning import run_settings

        arguments = dict(
            model="model-1", provider="acme", critic=("acme", "model-1"),
            effort="high", roster=[], scorer=None, source_scoring={},
            confidence={}, scholar_enabled=False, authorization=None,
            review_enabled=False, review=None, ask=None, unattended=True,
            scout=False, resume_point=None, max_rounds=2, json_retries=2)
        arguments.update(kwargs)
        return run_settings.capture(**arguments)

    def test_the_setup_is_read_from_what_a_run_records(self):
        attempt = self._captured(
            critic=("bolt", "model-9"),
            roster=[{"provider_name": "acme", "model": "model-1"},
                    {"provider_name": "bolt", "model": "model-9"}])
        assert model_table.setup_of(attempt) == model_table.Setup(
            "acme", "model-1", "high", critic=("bolt", "model-9"),
            ensemble=(("acme", "model-1"), ("bolt", "model-9")))

    def test_a_recorded_auto_run_checked_by_its_own_model(self):
        setup = model_table.setup_of(self._captured(effort=None))
        assert setup == model_table.Setup("acme", "model-1", None)
        assert setup.lines() == [
            f"acme model-1, effort {model_table.AUTO_EFFORT}"]

    def test_a_setup_row_counts_whole_runs(self):
        runs = [
            _run(trace=[_correction(), _correction("Pass 3a")],
                 usage=_usage(("acme", "model-1", 3000, 300))),
            _run(usage=_usage(("acme", "model-1", 1000, 100))),
            _run("failed", resume={"stage": "Pass 3a"},
                 usage=_usage(("acme", "model-1", 2000, 200))),
        ]
        rows = _rows(model_table.table(runs))
        assert rows == {"acme model-1, effort high": [
            "3 runs: 2 completed, 1 stopped (after Pass 3a: 1)",
            "JSON corrections: 0.7 a run (2 in all)",
            "Tokens a run: 2,000 in, 200 out"]}

    def test_a_different_critic_is_a_different_setup(self):
        runs = [_run(), _run(history=[_attempt(critic=("bolt", "model-9"))])]
        rows = _rows(model_table.table(runs))
        assert set(rows) == {"acme model-1, effort high"}
        critic = rows["acme model-1, effort high"]
        assert critic.count("critic: bolt model-9") == 1
        assert sum(line.startswith("1 run:") for line in critic) == 2

    def test_a_critic_that_is_the_main_model_is_not_named(self):
        report = model_table.table([_run()])
        assert "critic" not in report

    def test_an_ensemble_is_part_of_the_setup(self):
        history = [_attempt(ensemble=(("acme", "model-1"), ("bolt", "model-9")))]
        rows = _rows(model_table.table([_run(history=history), _run()]))
        lines = rows["acme model-1, effort high"]
        assert "ensemble: acme model-1; bolt model-9" in lines

    def test_effort_tells_setups_apart(self):
        runs = [_run(), _run(history=[_attempt(effort="low")])]
        assert set(_rows(model_table.table(runs))) == {
            "acme model-1, effort high", "acme model-1, effort low"}

    @pytest.mark.parametrize("effort", [None, "auto"])
    def test_auto_says_no_level_was_sent(self, effort):
        rows = _rows(model_table.table([_run(history=[_attempt(effort=effort)])]))
        assert set(rows) == {f"acme model-1, effort {model_table.AUTO_EFFORT}"}

    def test_the_busiest_setup_comes_first(self):
        runs = [_run(history=[_attempt(model="model-2")]), _run(), _run()]
        report = model_table.table(runs)
        assert report.index("model-1,") < report.index("model-2,")

    def test_stops_are_counted_by_where(self):
        runs = [_run("failed", resume={"stage": "Pass 2"}),
                _run("failed", resume={"stage": "Pass 6a", "round": 2}),
                _run("failed", resume={"stage": "Pass 6a", "round": 1}),
                _run("failed")]
        lines = _rows(model_table.table(runs))["acme model-1, effort high"]
        assert lines[0] == ("4 runs: 0 completed, 4 stopped (after Pass 6a: 2, "
                            "after Pass 2: 1, in Pass 0: 1)")

    def test_tokens_reported_on_some_calls_say_so(self):
        run = _run(usage=_usage(("acme", "model-1", 900, 90), calls=(3, 2)))
        lines = _rows(model_table.table([run]))["acme model-1, effort high"]
        assert lines[2] == ("Tokens a run: 900 in (reported on 2 of 3 calls), "
                            "90 out (reported on 2 of 3 calls)")

    def test_a_run_with_no_totals_is_not_averaged_in(self):
        runs = [_run(usage=_usage(("acme", "model-1", 1000, 100))),
                _run(usage={})]
        lines = _rows(model_table.table(runs))["acme model-1, effort high"]
        assert lines[2] == ("Tokens a run: 1,000 in, 100 out, from 1 of 2 runs; "
                            "the rest recorded no totals")

    def test_no_totals_at_all_says_so(self):
        lines = _rows(model_table.table([_run(usage={})]))["acme model-1, effort high"]
        assert lines[2] == "Tokens a run: not recorded"

    def test_tokens_are_the_whole_runs_across_its_models(self):
        """Whole-run figures: the critic's tokens count in the row too."""
        run = _run(history=[_attempt(critic=("bolt", "model-9"))],
                   usage=_usage(("acme", "model-1", 1000, 100),
                                ("bolt", "model-9", 500, 50)))
        lines = _rows(model_table.table([run]))["acme model-1, effort high"]
        assert "Tokens a run: 1,500 in, 150 out" in lines

    def test_a_provider_adjusted_effort_is_counted(self):
        adjusted = [_attempt(adjustments=[{"setting": "effort", "requested": "high",
                                           "applied": None}])]
        other = [_attempt(adjustments=[{"setting": "max_tokens"}])]
        lines = _rows(model_table.table(
            [_run(history=adjusted), _run(history=adjusted),
             _run(history=other), _run()]))["acme model-1, effort high"]
        assert lines[-1] == ("The provider adjusted the effort in 2 runs; "
                             "--research-settings <run-id> shows how.")


class TestLeftOutAndCounted:

    def test_a_run_resumed_on_another_setup_is_left_out(self):
        history = [_attempt(), _attempt(model="model-2", kind="resume")]
        report = model_table.table([_run(history=history), _run()])
        assert "1 run: 1 completed" in report
        assert report.endswith(
            "Left out: 1 run resumed on a different setup, whose totals "
            "cannot be split.")

    def test_a_run_resumed_on_the_same_setup_is_one_run(self):
        history = [_attempt(), _attempt(kind="resume")]
        report = model_table.table([_run(history=history)])
        assert "1 run: 1 completed" in report
        assert "Left out" not in report

    def test_runs_saved_before_settings_were_recorded(self):
        report = model_table.table([_run(history=[]), _run(history=[]), _run()])
        assert report.endswith(
            "Left out: 2 runs saved before runs recorded their settings.")

    def test_an_attempt_naming_no_model_is_unrecorded(self):
        report = model_table.table([_run(history=[{"kind": "start", "settings": {}}])])
        assert report.endswith("Left out: 1 run saved before runs recorded their settings.")

    def test_running_and_scouted_runs_are_left_out(self):
        report = model_table.table([
            _run("running"), _run(pipeline_storage.SCOUTED),
            _run(pipeline_storage.SCOUTED)])
        assert "No stored run can be placed under a setup yet." in report
        assert report.endswith(
            "Left out: 1 run still marked running: in progress, or ended "
            "without recording how; 2 runs scouted and waiting to be resumed.")

    def test_an_empty_store_says_so_and_nothing_more(self):
        assert model_table.table([]).splitlines()[-1] == (
            "No stored run can be placed under a setup yet.")

    def test_it_reads_the_store_when_given_nothing(self, monkeypatch):
        monkeypatch.setattr(pipeline_storage, "runs_for_model_table",
                            lambda: [_run()])
        assert "1 run: 1 completed" in model_table.table()


class TestJsonCorrections:

    def test_the_retry_loops_lines_are_what_it_counts(self):
        """Driven, not restated: a real corrective's trace line ends on the
        tail the table counts by."""
        trace = []

        def turn(_corrective):
            return SimpleNamespace(text='{"ok": true}', stop_reason="complete")
            yield  # pragma: no cover - makes this a generator

        gen = stream_until_json(SimpleNamespace(text="not json",
                                                stop_reason="complete"),
                                "Pass 2", turn, trace=trace)
        with pytest.raises(StopIteration):
            next(gen)
        assert model_table.corrections(trace) == 1

    def test_other_lines_are_not_corrections(self):
        trace = [_correction(), "Pass 2: extracted 4 claims.",
                 {"not": "a line"}, f"{CORRECTIVE_TAIL} is quoted here, not ended on"]
        assert model_table.corrections(trace) == 1

    def test_both_retry_lines_take_the_tail_from_one_copy(self):
        source = (ROOT / "core" / "reasoning" / "json_retry.py").read_text(
            encoding="utf-8")
        assert source.count("{CORRECTIVE_TAIL}") == 2
        assert source.count("retrying with corrective message.") == 1


class TestBothShells:

    @pytest.fixture
    def launch(self, monkeypatch, tmp_path, tmp_path_factory):
        """tests/test_constant_sweep.py's launch: main() in an empty folder
        with a home of its own, and nothing that touches a database."""
        import main

        home = tmp_path_factory.mktemp("home")
        monkeypatch.setenv("HOME", str(home))
        monkeypatch.setenv("USERPROFILE", str(home))
        monkeypatch.chdir(tmp_path)
        monkeypatch.setattr(main.config, "WORKSPACE_DIR_EXPLICIT", False)
        monkeypatch.setattr(main, "configure_logging", lambda *a, **k: None)
        monkeypatch.setattr(main, "create_db_and_tables", lambda *a, **k: None)
        monkeypatch.setattr(main, "load_project_config", lambda *a, **k: {})
        return main

    def test_the_cli_prints_the_table(self, launch, monkeypatch, capsys):
        monkeypatch.setattr(model_table, "table", lambda: "the table")
        assert launch.main(["--model-table"]) == 0
        assert capsys.readouterr().out.splitlines() == ["the table"]

    def test_it_is_research_run_inspection(self):
        import main

        with pytest.raises(SystemExit):
            main.main(["--model-table", "--sweep-constants"])
        with pytest.raises(SystemExit):
            main.main(["--model-table", "a question"])
        assert main.build_parser().parse_args([]).model_table is False

    def test_the_tui_refusal_names_the_tuis_spelling(self, capsys):
        import main

        with pytest.raises(SystemExit):
            main.main(["--model-table", "--tui"])
        assert "use /research --models inside the TUI" in capsys.readouterr().err

    def test_the_tui_writes_the_table(self, tui, monkeypatch):
        tapp, app, started = tui
        monkeypatch.setattr(model_table, "table", lambda: "the table")
        tapp._cmd_research(app, "--models")
        assert _written(app) == ["the table"]
        assert started == []
        app.refuse_if_occupied.assert_not_called()

    def test_the_tui_takes_no_run_id(self, tui, monkeypatch):
        tapp, app, _started = tui
        monkeypatch.setattr(model_table, "table", Mock())
        tapp._cmd_research(app, "--models abc")
        app._transcript.write_error.assert_called_once_with(
            "Usage: /research --models")
        model_table.table.assert_not_called()


class TestTheStoreReader:

    def test_it_reads_five_columns_from_a_real_database(self, tmp_path):
        """Real SQLite, in a child process: the suite's sqlmodel is a fake
        with no multi-column select, and this is the query that ships."""
        home = tmp_path / "home"
        home.mkdir()
        script = """
import json
import database
import storage
from core.reasoning import model_table, pipeline_storage as ps
from core.reasoning.base import PipelineRun
database.create_db_and_tables()
attempt = {"kind": "start", "adjustments": [], "settings": {"models": {
    "primary": {"provider": "acme", "model": "model-1", "effort": "high"},
    "critic": {"provider": "acme", "model": "model-1", "effort": "high"},
    "ensemble": []}}}
first = ps.create_pipeline_run("first", settings=attempt)
run = PipelineRun(user_query="first")
run.log("Pass 2: JSON parse failed on attempt 1/3 (x), retrying with corrective message.")
run.usage = {"version": 1, "seconds": 1.0, "passes": [{"pass": "Pass 1", "runs": 1,
    "seconds": 1.0, "models": [{"provider": "acme", "model": "model-1", "calls": 1,
    "totals": {"input_tokens": 10, "output_tokens": 2},
    "reported": {"input_tokens": 1, "output_tokens": 1}}]}]}
ps.update_pipeline_run(first, run, status="failed")
ps.save_resume_point(first, {"version": 1, "stage": "Pass 2"})
second = ps.create_pipeline_run("second")
ps.update_pipeline_run(second, PipelineRun(user_query="second"), status="complete")
print(json.dumps(ps.runs_for_model_table()))
print(model_table.table())
"""
        env = {key: value for key, value in os.environ.items()
               if key != "AGENT_WORKSPACE"}
        env.update(APP_DB_PATH=str(tmp_path / "runs.db"), HOME=str(home),
                   USERPROFILE=str(home), PYTHONDONTWRITEBYTECODE="1")
        done = subprocess.run([sys.executable, "-c", script], cwd=ROOT, env=env,  # nosec B603 - this interpreter and a fixed script
                              capture_output=True, text=True, timeout=120)
        assert done.returncode == 0, done.stderr
        stored, *report = done.stdout.splitlines()
        runs = json.loads(stored)
        assert [set(run) for run in runs] == [
            {"status", "settings_history", "usage", "trace", "resume"}] * 2
        assert [run["status"] for run in runs] == ["failed", "complete"]
        assert runs[0]["resume"]["stage"] == "Pass 2"
        assert "\n".join(report).endswith(
            "  1 run: 0 completed, 1 stopped (after Pass 2: 1)\n"
            "  JSON corrections: 1.0 a run (1 in all)\n"
            "  Tokens a run: 10 in, 2 out\n"
            "\n"
            "Left out: 1 run saved before runs recorded their settings.")


# ===========================================================================
# ---- QA4: what the host fallback does, before the setting -----------------
# ===========================================================================

def _says_what_it_does_first(message):
    assert sandbox.HOST_FALLBACK_ADVICE in message
    does = message.index("directly on this machine, as you")
    assert does < message.index("host_fallback")
    assert message.index(sandbox.CONTAINER_ADVICE) < does


#: How a sentence says to turn the fallback on, in either spelling.
_ADVICE = re.compile(r"host_fallback(: true| to true)")


class TestTheFallbackIsDescribedFirst:

    @pytest.mark.parametrize("reason", ["", "the daemon is not running"])
    def test_the_unavailable_message(self, monkeypatch, reason):
        monkeypatch.setattr(sandbox, "_known_unavailable_reason", lambda: reason)
        message = sandbox._unavailable_message()
        assert message.startswith("No container runtime can run the sandbox")
        _says_what_it_does_first(message)

    def test_a_one_shot_with_no_container_cli(self, monkeypatch, tmp_path):
        def missing(*_args, **_kwargs):
            raise FileNotFoundError("docker")

        monkeypatch.setattr(sandbox.subprocess, "Popen", missing)
        with pytest.raises(SandboxUnavailable) as caught:
            sandbox._run_docker("echo hi", str(tmp_path))
        assert str(caught.value).startswith("The docker CLI was not found.")
        _says_what_it_does_first(str(caught.value))

    def test_a_session_with_no_container_cli(self, tmp_path):
        profile = CommandProfile(tier=SANDBOXED, measured=True,
                                 escapes_workspace=False, writes=True,
                                 runs_code=True, network=False, reason="test")
        with patch("security.sandbox.subprocess.Popen",
                   side_effect=FileNotFoundError("docker")), \
             patch("security.sandbox._log_image_identity"):
            with pytest.raises(SandboxUnavailable) as caught:
                sandbox.start_sandboxed("pytest", str(tmp_path), profile=profile,
                                        docker_available=True, timeout_s=60)
        assert "CLI was not found." in str(caught.value)
        _says_what_it_does_first(str(caught.value))

    def test_no_other_string_tells_a_user_to_turn_it_on(self):
        """Every string in shipped code that says to turn it on is the one
        sentence, so a new message cannot say it bare."""
        found = []
        for folder in ("core", "tools", "security", "tui", "deploy"):
            for path in (ROOT / folder).rglob("*.py"):
                tree = ast.parse(path.read_text(encoding="utf-8"))
                for node in ast.walk(tree):
                    if (isinstance(node, ast.Constant) and isinstance(node.value, str)
                            and _ADVICE.search(node.value)):
                        found.append((path.relative_to(ROOT).as_posix(), node.lineno))
        for name in ("main.py", "cli_commands.py"):
            tree = ast.parse((ROOT / name).read_text(encoding="utf-8"))
            for node in ast.walk(tree):
                if (isinstance(node, ast.Constant) and isinstance(node.value, str)
                        and _ADVICE.search(node.value)):
                    found.append((name, node.lineno))
        assert [path for path, _line in found] == ["security/sandbox.py"]
