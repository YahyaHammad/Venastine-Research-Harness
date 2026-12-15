"""bench/: scoring Harbor job folders, comparing two, and the run command.

The scoring rules (bench/venastine_bench/report.py): a verifier reward is
the score; an agent stopped for its own reason (time, context) scores 0;
anything else without a reward is an infrastructure error, left out and
listed. Tasks weigh the same however many times each was sampled. Token
totals keep "not reported" apart from 0.
"""

import json
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
if str(REPO / "bench") not in sys.path:
    sys.path.insert(0, str(REPO / "bench"))

from venastine_bench import __main__ as cli  # noqa: E402
from venastine_bench import datasets, effort, gpu, report, usage  # noqa: E402


def _trial(task, n, reward=None, exception=None, tokens=None, version="abc"):
    data = {"task_name": task, "trial_name": f"{task}__{n}",
            "agent_info": {"name": "venastine", "version": version,
                           "model_info": {"name": "m", "provider": "deepseek"}},
            "agent_result": dict(tokens or {}),
            "verifier_result": None if reward is None else {"rewards": {"reward": reward}},
            "exception_info": None if exception is None else {
                "exception_type": exception, "exception_message": "x",
                "exception_traceback": "", "occurred_at": "2026-12-12T00:00:00"}}
    return data


def _job(root, name, trials):
    job = root / name
    for data in trials:
        trial = job / data["trial_name"]
        trial.mkdir(parents=True)
        (trial / "result.json").write_text(json.dumps(data), encoding="utf-8")
    (job / "result.json").write_text(json.dumps({"id": "job"}), encoding="utf-8")
    return job


class TestScoringATrial:

    def test_a_reward_is_the_score(self):
        assert report.parse_trial(_trial("t", 1, reward=1)).score == 1.0

    def test_a_timeout_scores_zero(self):
        trial = report.parse_trial(_trial("t", 1, exception="AgentTimeoutError"))
        assert (trial.score, trial.outcome) == (0.0, "agent_failure")

    def test_a_reward_after_a_timeout_still_counts(self):
        trial = report.parse_trial(_trial("t", 1, reward=1, exception="AgentTimeoutError"))
        assert (trial.score, trial.outcome) == (1.0, "scored")

    @pytest.mark.parametrize("exception", [
        "EnvironmentStartTimeoutError", "RuntimeError", None])
    def test_no_reward_otherwise_is_an_infrastructure_error(self, exception):
        trial = report.parse_trial(_trial("t", 1, exception=exception))
        assert (trial.score, trial.outcome) == (None, "infra_error")

    def test_a_single_named_reward_is_used(self):
        data = _trial("t", 1)
        data["verifier_result"] = {"rewards": {"pass": 1}}
        assert report.parse_trial(data).score == 1.0

    def test_a_bool_reward_is_not_a_number(self):
        data = _trial("t", 1)
        data["verifier_result"] = {"rewards": {"reward": True}}
        assert report.parse_trial(data).outcome == "infra_error"

    def test_a_job_level_result_is_not_a_trial(self):
        assert report.parse_trial({"id": "job"}) is None


class TestSummarizing:

    def test_tasks_weigh_the_same_however_often_sampled(self, tmp_path):
        job = _job(tmp_path, "j", [
            _trial("a", 1, reward=1), _trial("a", 2, reward=1),
            _trial("a", 3, reward=1), _trial("b", 1, reward=0)])
        summary = report.summarize(report.load_job(job))
        assert summary.tasks == {"a": 1.0, "b": 0.0}
        assert summary.score == 0.5

    def test_infrastructure_errors_are_left_out_and_listed(self, tmp_path):
        job = _job(tmp_path, "j", [
            _trial("a", 1, reward=1), _trial("b", 1, exception="RuntimeError"),
            _trial("c", 1, exception="AgentTimeoutError")])
        summary = report.summarize(report.load_job(job))
        assert summary.tasks == {"a": 1.0, "c": 0.0}
        assert summary.infra_errors == [("b", "b__1", "RuntimeError")]
        text = report.format_summary("j", summary)
        assert "1 infrastructure errors left out" in text and "infra error: b" in text

    def test_unreported_tokens_stay_unreported(self, tmp_path):
        job = _job(tmp_path, "j", [
            _trial("a", 1, reward=1, tokens={"n_input_tokens": 100,
                                             "n_output_tokens": 10}),
            _trial("b", 1, reward=1)])
        summary = report.summarize(report.load_job(job))
        assert summary.tokens == {"n_input_tokens": 100, "n_cache_tokens": None,
                                  "n_output_tokens": 10}
        assert summary.tokens_reported == 1
        assert "cached not reported" in report.format_summary("j", summary)

    def test_an_empty_folder_is_an_error(self, tmp_path):
        with pytest.raises(FileNotFoundError):
            report.load_job(tmp_path)


class TestComparing:

    def _summary(self, tmp_path, name, rewards):
        return report.summarize(report.load_job(_job(tmp_path, name, [
            _trial(task, 1, reward=reward) for task, reward in rewards.items()])))

    def test_it_pairs_by_task_and_lists_the_rest(self, tmp_path):
        a = self._summary(tmp_path, "a", {"t1": 1, "t2": 0, "t3": 1, "only_a": 1})
        b = self._summary(tmp_path, "b", {"t1": 1, "t2": 1, "t3": 0, "only_b": 0})
        result = report.compare(a, b)
        assert result.tasks == 3 and result.delta == 0
        assert result.wins_b == ["t2"] and result.wins_a == ["t3"] and result.ties == 1
        assert result.only_a == ["only_a"] and result.only_b == ["only_b"]
        assert "includes no difference" in report.format_comparison("a", "b", result)

    def test_the_interval_is_the_same_every_time(self, tmp_path):
        a = self._summary(tmp_path, "a", {f"t{i}": i % 2 for i in range(20)})
        b = self._summary(tmp_path, "b", {f"t{i}": 1 for i in range(20)})
        first, second = report.compare(a, b), report.compare(a, b)
        assert first.interval == second.interval
        low, high = first.interval
        assert 0 < low <= first.delta <= high

    def test_no_shared_task_says_so(self, tmp_path):
        a = self._summary(tmp_path, "a", {"x": 1})
        b = self._summary(tmp_path, "b", {"y": 1})
        assert "share no scored task" in report.format_comparison(
            "a", "b", report.compare(a, b))

    def _with_checksums(self, tmp_path, name, checksums):
        trials = []
        for task, checksum in checksums.items():
            data = _trial(task, 1, reward=1)
            if checksum is not None:
                data["task_checksum"] = checksum
            trials.append(data)
        return report.summarize(report.load_job(_job(tmp_path, name, trials)))

    def test_a_task_that_changed_between_runs_is_left_out_and_listed(self, tmp_path):
        a = self._with_checksums(tmp_path, "a", {"same": "c1", "moved": "c2"})
        b = self._with_checksums(tmp_path, "b", {"same": "c1", "moved": "c3"})
        result = report.compare(a, b)
        assert result.tasks == 1 and result.changed == ["moved"]
        text = report.format_comparison("a", "b", result)
        assert "the task changed between the runs: moved" in text

    def test_only_changed_tasks_still_says_so(self, tmp_path):
        a = self._with_checksums(tmp_path, "a", {"moved": "c2"})
        b = self._with_checksums(tmp_path, "b", {"moved": "c3"})
        text = report.format_comparison("a", "b", report.compare(a, b))
        assert "share no scored task" in text and "changed between the runs: moved" in text

    def test_a_run_without_checksums_still_pairs(self, tmp_path):
        a = self._with_checksums(tmp_path, "a", {"t": "c1"})
        b = self._with_checksums(tmp_path, "b", {"t": None})
        assert report.compare(a, b).tasks == 1


def _ctrf(passed, total):
    return {"results": {"tool": {"name": "pytest"},
                        "summary": {"tests": total, "passed": passed,
                                    "failed": total - passed}}}


def _tested_job(root, name, runs):
    """A job whose trials each wrote a ctrf.json. runs: [(task, n, reward,
    report)], where report is a document, raw text, or None for no file."""
    job = _job(root, name, [_trial(task, n, reward=reward)
                            for task, n, reward, _ in runs])
    for task, n, _, document in runs:
        if document is None:
            continue
        folder = job / f"{task}__{n}" / "verifier"
        folder.mkdir()
        text = document if isinstance(document, str) else json.dumps(document)
        (folder / "ctrf.json").write_text(text, encoding="utf-8")
    return job


class TestTestsPassed:
    """A reward is all or nothing, so the report adds the tests passed."""

    def test_each_task_shows_its_tests_beside_its_score(self, tmp_path):
        job = _tested_job(tmp_path, "j", [
            ("vf2", 1, 0, _ctrf(59, 60)), ("crypto", 1, 0, _ctrf(10, 19)),
            ("bare", 1, 1, None)])
        summary = report.summarize(report.load_job(job))
        assert summary.tests == {"crypto": (10, 19), "vf2": (59, 60)}
        assert summary.score == pytest.approx(1 / 3)
        text = report.format_summary("j", summary)
        assert "vf2: 0.0%, 59 of 60 tests passed" in text
        assert "bare: 100.0%, tests not reported" in text
        assert "(2 of 3 tasks reported tests)" in text

    def test_the_run_rate_weighs_tasks_the_same(self, tmp_path):
        job = _tested_job(tmp_path, "j", [
            ("big", 1, 0, _ctrf(0, 100)), ("small", 1, 0, _ctrf(1, 1))])
        assert report.summarize(report.load_job(job)).tests_rate == 0.5

    def test_samples_of_a_task_add_their_counts(self, tmp_path):
        job = _tested_job(tmp_path, "j", [
            ("t", 1, 0, _ctrf(3, 4)), ("t", 2, 1, _ctrf(4, 4))])
        assert report.summarize(report.load_job(job)).tests == {"t": (7, 8)}

    def test_the_score_never_comes_from_the_tests(self, tmp_path):
        job = _tested_job(tmp_path, "j", [("t", 1, 0, _ctrf(9, 9))])
        assert report.summarize(report.load_job(job)).tasks == {"t": 0.0}

    def test_an_infrastructure_error_gives_no_tests(self, tmp_path):
        job = _job(tmp_path, "j", [_trial("t", 1, exception="RuntimeError")])
        folder = job / "t__1" / "verifier"
        folder.mkdir()
        (folder / "ctrf.json").write_text(json.dumps(_ctrf(1, 2)), encoding="utf-8")
        trial = report.load_job(job)[0]
        assert trial.tests is None and report.summarize([trial]).tests == {}

    @pytest.mark.parametrize("document", [
        "{", "[]", {"results": {}}, {"results": {"summary": {"tests": 0, "passed": 0}}},
        _ctrf(5, 4), {"results": {"summary": {"tests": 3, "passed": -1}}},
        {"results": {"summary": {"tests": 3, "passed": True}}},
        {"results": {"summary": {"tests": "3", "passed": 1}}}])
    def test_a_report_that_cannot_be_true_is_not_reported(self, tmp_path, document):
        job = _tested_job(tmp_path, "j", [("t", 1, 0, document)])
        assert report.load_job(job)[0].tests is None

    def test_a_linked_report_is_not_read(self, tmp_path):
        outside = tmp_path / "elsewhere.json"
        outside.write_text(json.dumps(_ctrf(1, 1)), encoding="utf-8")
        job = _tested_job(tmp_path, "j", [("t", 1, 0, None)])
        folder = job / "t__1" / "verifier"
        folder.mkdir()
        try:
            (folder / "ctrf.json").symlink_to(outside)
        except OSError:
            pytest.skip("this system cannot make a link")
        assert report.load_job(job)[0].tests is None

    def test_a_linked_verifier_folder_is_not_read(self, tmp_path):
        outside = tmp_path / "elsewhere"
        outside.mkdir()
        (outside / "ctrf.json").write_text(json.dumps(_ctrf(1, 1)), encoding="utf-8")
        job = _tested_job(tmp_path, "j", [("t", 1, 0, None)])
        try:
            (job / "t__1" / "verifier").symlink_to(outside, target_is_directory=True)
        except OSError:
            pytest.skip("this system cannot make a link")
        assert report.load_job(job)[0].tests is None

    def test_a_report_nested_too_deep_is_not_reported(self, tmp_path):
        job = _tested_job(tmp_path, "j", [("t", 1, 0, "[" * 100000 + "]" * 100000)])
        assert report.load_job(job)[0].tests is None

    def test_a_report_too_large_is_not_read(self, tmp_path, monkeypatch):
        monkeypatch.setattr(report, "CTRF_MAX_BYTES", 64)
        job = _tested_job(tmp_path, "j", [("t", 1, 0, _ctrf(1, 2))])
        assert report.load_job(job)[0].tests is None

    def test_a_comparison_gives_the_tests_gap(self, tmp_path):
        a = report.summarize(report.load_job(_tested_job(tmp_path, "a", [
            ("t1", 1, 0, _ctrf(1, 4)), ("t2", 1, 0, _ctrf(2, 4)),
            ("t3", 1, 0, None)])))
        b = report.summarize(report.load_job(_tested_job(tmp_path, "b", [
            ("t1", 1, 0, _ctrf(3, 4)), ("t2", 1, 0, _ctrf(4, 4)),
            ("t3", 1, 0, _ctrf(1, 1))])))
        result = report.compare(a, b)
        assert result.tests_tasks == 2
        assert (result.tests_a, result.tests_b) == (0.375, 0.875)
        assert result.tests_interval == (0.5, 0.5)
        text = report.format_comparison("a", "b", result)
        assert "tests passed on the 2 tasks both reported: 87.5% vs 37.5% (+50.0 points)" in text

    def test_a_comparison_without_tests_says_so(self, tmp_path):
        a = report.summarize(report.load_job(_tested_job(tmp_path, "a", [("t", 1, 0, None)])))
        b = report.summarize(report.load_job(_tested_job(tmp_path, "b", [("t", 1, 1, None)])))
        assert "no shared task reported tests in both" in report.format_comparison(
            "a", "b", report.compare(a, b))


class TestUsage:

    def _write(self, tmp_path, sources):
        path = tmp_path / "usage.json"
        path.write_text(json.dumps({"format": "venastine-usage", "version": 1,
                                    "sources": sources}), encoding="utf-8")
        return path

    def test_sources_add_and_cache_is_read_plus_write(self, tmp_path):
        block = {"provider": "DEEPSEEK", "model": "m", "calls": 2,
                 "totals": {"input_tokens": 100, "output_tokens": 10,
                            "cache_read_tokens": 40, "cache_write_tokens": 5}}
        sub = dict(block, calls=1, totals={"input_tokens": 50, "output_tokens": 5})
        totals = usage.read(self._write(tmp_path, {"thread": [block],
                                                   "subagents": [sub]}))
        assert (totals.input_tokens, totals.cache_tokens,
                totals.output_tokens, totals.calls) == (150, 45, 15, 3)

    def test_nothing_reported_is_none_not_zero(self, tmp_path):
        totals = usage.read(self._write(tmp_path, {"thread": [
            {"provider": "P", "model": "m", "calls": 1, "totals": {}}]}))
        assert totals.input_tokens is None and totals.calls == 1

    @pytest.mark.parametrize("text", ["", "[]", '{"format": "other"}', "{"])
    def test_an_unreadable_file_is_none(self, tmp_path, text):
        path = tmp_path / "usage.json"
        path.write_text(text, encoding="utf-8")
        assert usage.read(path) is None

    def test_a_known_provider_maps_and_an_unknown_one_is_an_error(self):
        assert usage.harness_provider("deepseek") == "DEEPSEEK"
        assert usage.harness_provider("anything", "QWEN") == "QWEN"
        with pytest.raises(ValueError, match="venastine_provider"):
            usage.harness_provider("bedrock")

    def test_every_mapped_entry_is_a_shipped_provider(self):
        example = json.loads((REPO / "providers.json.example").read_text(
            encoding="utf-8"))
        assert set(usage.PROVIDERS.values()) <= set(example)


class TestTheRunCommand:

    @pytest.fixture(autouse=True)
    def _harbor(self, monkeypatch):
        monkeypatch.setattr(cli, "harbor_executable", lambda: "harbor")

    def _command(self, *argv):
        calls = []
        args = cli.parser().parse_args(list(argv))
        args.harbor_args = []
        calls.append(cli.run_command(args))
        return calls[0]

    def test_a_suite_run_names_the_dataset_and_the_ref(self):
        command = self._command("run", "tb41", "-m", "deepseek/deepseek-flash",
                                "--ref", "main", "--repo",
                                "https://github.com/o/r", "--smoke")
        assert command[:4] == ["harbor", "run", "-a", cli.AGENT_PATH]
        joined = " ".join(command)
        assert f"-d {datasets.SUITES['tb41'].dataset}" in joined
        assert "--ak ref=main" in joined and "--ak repo=https://github.com/o/r" in joined
        assert "-l 5" in joined

    def test_the_reference_arm_is_harbors_own_agent(self):
        command = self._command("run", "deepswe", "-m", "deepseek/x",
                                "--arm", "mini-swe-agent")
        assert command[3] == "mini-swe-agent"
        assert not any(part.startswith("ref=") for part in command)

    def test_arguments_after_the_separator_go_to_harbor(self, monkeypatch):
        seen = []
        monkeypatch.setattr(cli, "_cmd_run", lambda args: seen.append(args) or 0)
        assert cli.main(["run", "tb41", "-m", "x/y", "--", "--base-url",
                         "http://h/v1"]) == 0
        assert seen[0].harbor_args == ["--base-url", "http://h/v1"]

    def test_a_suite_and_a_path_together_are_refused(self, capsys):
        with pytest.raises(SystemExit):
            cli.main(["run", "tb41", "--path", "x", "-m", "a/b"])

    def test_a_run_resolves_the_ref_once_and_passes_the_commit(self, monkeypatch, tmp_path):
        commit = "c" * 40
        resolved, ran = [], []
        monkeypatch.setattr(cli.source, "pack",
                            lambda repo, ref: resolved.append((repo, ref))
                            or type("P", (), {"commit": commit}))
        monkeypatch.setattr(cli.subprocess, "run", lambda command, **_:
                            ran.append(command) or type("R", (), {"returncode": 0}))
        monkeypatch.setattr(cli.gpu, "find", lambda **_: [])
        assert cli.main(["run", "tb41", "-m", "x/y", "--ref", "my-branch",
                         "-o", str(tmp_path)]) == 0
        assert resolved == [(None, "my-branch")]
        assert f"ref={commit}" in ran[0] and "ref=my-branch" not in ran[0]

    def test_an_unknown_ref_stops_before_harbor(self, monkeypatch):
        def refuse(repo, ref):
            raise cli.source.SourceError("no such ref")
        monkeypatch.setattr(cli.source, "pack", refuse)
        monkeypatch.setattr(cli.subprocess, "run", lambda *a, **k: pytest.fail("ran"))
        with pytest.raises(SystemExit, match="no such ref"):
            cli.main(["run", "tb41", "-m", "x/y", "--ref", "nope"])

    def test_the_mini_arm_takes_no_ref(self):
        args = cli.parser().parse_args(["run", "tb41", "-m", "a/b", "--arm",
                                        "mini-swe-agent", "--ref", "main"])
        with pytest.raises(SystemExit, match="no ref|choose a Venastine build"):
            cli._cmd_run(args)

    def test_no_key_is_ever_an_argument(self):
        assert not any("key" in action.dest for action in
                       cli.parser()._subparsers._group_actions[0].choices[
                           "run"]._actions)

    def test_telemetry_is_off_unless_already_chosen(self, monkeypatch):
        monkeypatch.delenv("HARBOR_TELEMETRY", raising=False)
        assert cli.run_env()["HARBOR_TELEMETRY"] == "0"
        monkeypatch.setenv("HARBOR_TELEMETRY", "1")
        assert cli.run_env()["HARBOR_TELEMETRY"] == "1"


class TestTheEffort:
    """ROADMAP_v4 §167 BR11: one effort for every trial, high by default,
    through Harbor's own option so both arms get it."""

    @pytest.fixture(autouse=True)
    def _harbor(self, monkeypatch):
        monkeypatch.setattr(cli, "harbor_executable", lambda: "harbor")

    def _command(self, *argv):
        args = cli.parser().parse_args(["run", "tb41", "-m", "a/b", *argv])
        args.harbor_args = []
        return cli.run_command(args)

    def _after(self, command, flag):
        return [command[i + 1] for i, part in enumerate(command) if part == flag]

    def test_high_unless_told_otherwise(self):
        assert self._after(self._command(), "--effort") == ["high"]

    def test_a_named_level_goes_to_harbor(self):
        assert self._after(self._command("--effort", "max"), "--effort") == ["max"]

    def test_the_reference_arm_gets_the_same_level(self):
        command = self._command("--arm", "mini-swe-agent", "--effort", "low")
        assert self._after(command, "--effort") == ["low"]

    def test_auto_sends_none_and_says_so_to_the_harness(self):
        command = self._command("--effort", "auto")
        assert "--effort" not in command
        assert "reasoning_effort=auto" in self._after(command, "--ak")

    def test_auto_on_the_reference_arm_sends_nothing(self):
        command = self._command("--arm", "mini-swe-agent", "--effort", "auto")
        assert "--effort" not in command
        assert not any("reasoning_effort" in part for part in command)

    def test_an_unknown_level_is_refused(self, capsys):
        with pytest.raises(SystemExit):
            self._command("--effort", "extreme")

    def test_the_levels_are_the_harnesss_own(self):
        import yaml
        config = yaml.safe_load((REPO / "config.yaml").read_text(encoding="utf-8"))
        assert list(effort.LEVELS) == config["default_effort_levels"]
        assert effort.DEFAULT in effort.LEVELS


class TestGpuTasks:
    """ROADMAP_v4 §167 BR12: GPU tasks are left out unless --gpu, on any
    machine, and the run says which."""

    def test_a_task_asking_for_a_gpu_is_found(self):
        assert gpu.needs_gpu("[environment]\ngpus = 1\n")
        assert not gpu.needs_gpu("[environment]\ngpus = 0\n")
        assert not gpu.needs_gpu("[environment]\ncpus = 4\n")
        assert not gpu.needs_gpu("[task]\nname = 'x'\n")
        assert not gpu.needs_gpu("[environment]\ngpus = true\n")

    def test_each_exclusion_matches_its_own_name_only(self):
        from fnmatch import fnmatch
        args = gpu.exclude_args(["org/a[1]", "org/b*"])
        assert args[0::2] == ["-x", "-x"]
        assert fnmatch("org/a[1]", args[1]) and not fnmatch("org/a1", args[1])
        assert fnmatch("org/b*", args[3]) and not fnmatch("org/bc", args[3])

    def test_a_local_folder_is_read_without_harbor(self, tmp_path):
        for name, toml in (("cpu", "[environment]\ncpus = 2\n"),
                           ("gpu", "[environment]\ngpus = 1\n")):
            (tmp_path / name).mkdir()
            (tmp_path / name / "task.toml").write_text(toml, encoding="utf-8")
        (tmp_path / "not-a-task").mkdir()
        assert gpu.find(path=tmp_path) == ["gpu"]
        assert gpu.find(path=tmp_path / "gpu") == ["gpu"]

    def _run(self, monkeypatch, tmp_path, *argv, found=("org/gpu-task",)):
        ran, asked = [], []
        monkeypatch.setattr(cli, "harbor_executable", lambda: "harbor")
        monkeypatch.setattr(cli.source, "pack", lambda repo, ref: type("P", (), {"commit": "c" * 40}))

        def find(**kwargs):
            asked.append(kwargs)
            return list(found)
        monkeypatch.setattr(cli.gpu, "find", find)

        def run(command, **_):
            ran.append(command)
            name = command[command.index("--job-name") + 1]
            (tmp_path / name).mkdir()
            return type("R", (), {"returncode": 0})
        monkeypatch.setattr(cli.subprocess, "run", run)
        assert cli.main(["run", "tb41", "-m", "a/b", "-o", str(tmp_path), *argv]) == 0
        return ran[0], asked

    def test_they_are_left_out_and_recorded(self, monkeypatch, tmp_path, capsys):
        command, asked = self._run(monkeypatch, tmp_path, "--smoke")
        assert asked == [{"dataset": datasets.SUITES["tb41"].dataset, "path": None}]
        assert command[command.index("-x") + 1] == "org/gpu-task"
        assert "need a GPU" in capsys.readouterr().out
        record = report.load_record(next(tmp_path.iterdir()))
        assert record == {"effort": "high", "max_iterations": 2500,
                          "skipped_gpu_tasks": ["org/gpu-task"]}

    def test_gpu_runs_them_without_looking(self, monkeypatch, tmp_path):
        command, asked = self._run(monkeypatch, tmp_path, "--gpu")
        assert asked == [] and "-x" not in command

    def test_an_unreadable_suite_stops_the_run(self, monkeypatch, tmp_path):
        monkeypatch.setattr(cli, "harbor_executable", lambda: "harbor")
        monkeypatch.setattr(cli.source, "pack", lambda repo, ref: type("P", (), {"commit": "c" * 40}))

        def find(**_):
            raise OSError("registry unreachable")
        monkeypatch.setattr(cli.gpu, "find", find)
        monkeypatch.setattr(cli.subprocess, "run", lambda *a, **k: pytest.fail("ran"))
        with pytest.raises(SystemExit, match="Pass --gpu"):
            cli.main(["run", "tb41", "-m", "a/b", "-o", str(tmp_path)])


class TestWhatARunWas:

    def test_the_summary_names_the_effort_and_what_was_left_out(self, tmp_path):
        job = _job(tmp_path, "j", [_trial("t", 1, reward=1.0)])
        (job / report.RECORD).write_text(json.dumps(
            {"effort": "max", "skipped_gpu_tasks": ["org/g"]}), encoding="utf-8")
        text = report.format_summary("j", report.summarize(
            report.load_job(job), report.load_record(job)))
        assert "effort: max" in text and "left out, need a GPU: org/g" in text

    def test_a_job_harbor_ran_directly_reads_harbors_config(self, tmp_path):
        job = _job(tmp_path, "j", [_trial("t", 1, reward=1.0)])
        (job / "config.json").write_text(json.dumps(
            {"agents": [{"kwargs": {"reasoning_effort": "low"}}]}), encoding="utf-8")
        assert report.load_record(job) == {"effort": "low", "max_iterations": None,
                                           "skipped_gpu_tasks": []}
        bare = _job(tmp_path, "k", [_trial("t", 1, reward=1.0)])
        assert report.load_record(bare)["effort"] is None

    def test_a_comparison_across_efforts_says_so(self, tmp_path):
        a = report.summarize([], {"effort": "high"})
        b = report.summarize([], {"effort": "max"})
        a.tasks, b.tasks = {"t": 1.0}, {"t": 0.0}
        text = report.format_comparison("a", "b", report.compare(a, b))
        assert "different efforts (a: high, b: max)" in text
        same = report.format_comparison("a", "b", report.compare(a, a))
        assert "different efforts" not in same


class TestTheStepCap:
    """A trial's step cap: 2500 unless --max-iterations says otherwise
    (owner decision), recorded with the run and shown by report and
    compare, because a run cut short scores lower for a reason that is
    not the code's."""

    def test_the_cap_is_recorded_and_reported(self, tmp_path):
        job = _job(tmp_path, "j", [_trial("t", 1, reward=1.0)])
        (job / report.RECORD).write_text(json.dumps(
            {"effort": "high", "max_iterations": 2500}), encoding="utf-8")
        record = report.load_record(job)
        assert record["max_iterations"] == 2500
        text = report.format_summary("j", report.summarize(report.load_job(job), record))
        assert "step cap: 2500" in text

    def test_a_cap_that_is_not_a_number_is_not_recorded(self, tmp_path):
        job = _job(tmp_path, "j", [_trial("t", 1, reward=1.0)])
        (job / report.RECORD).write_text(json.dumps(
            {"max_iterations": True}), encoding="utf-8")
        assert report.load_record(job)["max_iterations"] is None

    def test_a_comparison_across_caps_says_so(self):
        a = report.summarize([], {"max_iterations": 100})
        b = report.summarize([], {"max_iterations": 2500})
        a.tasks, b.tasks = {"t": 0.0}, {"t": 1.0}
        text = report.format_comparison("a", "b", report.compare(a, b))
        assert "different step caps (a: 100, b: 2500)" in text
        unknown = report.summarize([], {})
        unknown.tasks = {"t": 0.0}
        assert "step caps" not in report.format_comparison(
            "u", "b", report.compare(unknown, b))

    def test_a_cap_below_one_is_refused(self, capsys):
        with pytest.raises(SystemExit):
            cli.parser().parse_args(["run", "tb41", "-m", "a/b",
                                     "--max-iterations", "0"])

    def test_the_reference_arm_records_no_cap(self, monkeypatch, tmp_path):
        monkeypatch.setattr(cli, "harbor_executable", lambda: "harbor")
        monkeypatch.setattr(cli.gpu, "find", lambda **_: [])

        def run(command, **_):
            (tmp_path / command[command.index("--job-name") + 1]).mkdir()
            return type("R", (), {"returncode": 0})
        monkeypatch.setattr(cli.subprocess, "run", run)
        assert cli.main(["run", "tb41", "-m", "a/b", "--arm", "mini-swe-agent",
                         "-o", str(tmp_path)]) == 0
        record = json.loads((next(tmp_path.iterdir()) / report.RECORD).read_text())
        assert record["max_iterations"] is None and record["arm"] == "mini-swe-agent"


class TestTheSuites:

    def test_each_suite_is_a_lowercase_name_and_a_registry_id(self):
        for suite in datasets.SUITES.values():
            assert suite.name == suite.name.lower() and "/" in suite.dataset
            assert 0 < suite.smoke <= suite.tasks

    def test_each_suite_is_pinned_never_latest(self):
        """A tag the publisher can move, or none, changes a comparison's
        tasks without a word. Only a release tag or a content digest."""
        import re
        for suite in datasets.SUITES.values():
            name, _, ref = suite.dataset.partition("@")
            assert ref and ref != "latest", suite.name
            assert (re.fullmatch(r"sha256:[0-9a-f]{64}", ref)
                    or re.fullmatch(r"\d+\.\d+\.\d+", ref)), suite.name

    def test_each_suite_states_its_license_and_group(self):
        for suite in datasets.SUITES.values():
            assert suite.license.strip(), suite.name
            assert suite.group in (datasets.TERMINAL, datasets.RESEARCH)

    def test_the_readme_table_is_the_suite_list(self):
        text = (REPO / "bench" / "README.md").read_text(encoding="utf-8")
        rows = [line for line in text.splitlines() if line.startswith("| `")]
        cells = [[cell.strip() for cell in row.strip("|").split("|")] for row in rows]
        expected = [[f"`{s.name}`", s.group, f"`{s.dataset.split('@')[0]}`",
                     str(s.tasks), s.license, s.needs or "-"]
                    for s in datasets.SUITES.values()]
        assert cells == expected, "update bench/README.md's Suites table"

    def test_an_unknown_suite_names_the_known_ones(self):
        with pytest.raises(ValueError, match="tb41"):
            datasets.get("nope")


class TestBenchInputValidation:

    @pytest.mark.parametrize("bad", [
        "", " ", ".", "..", "../escape", "a/b", "a\\b", "--flag", "-x", "a\nb",
    ])
    def test_job_name_rejects_traversal_and_options(self, bad):
        with pytest.raises(SystemExit):
            cli.parser().parse_args(["run", "tb41", "-m", "a/b", "--job-name", bad])

    @pytest.mark.parametrize("flag,value", [
        ("--shell-timeout", "0"),
        ("--shell-timeout", "-5"),
        ("--samples", "0"),
        ("--concurrency", "0"),
    ])
    def test_positive_numeric_flags_refuse_non_positive(self, flag, value):
        with pytest.raises(SystemExit):
            cli.parser().parse_args(["run", "tb41", "-m", "a/b", flag, value])


class TestMockModelHardening:

    def test_expected_token_and_body_size_limits(self, tmp_path):
        import http.client
        import importlib.util
        import threading
        from http.server import ThreadingHTTPServer

        spec = importlib.util.spec_from_file_location(
            "bench_e2e_mock_model", REPO / "bench" / "e2e" / "mock_model.py")
        mock_model = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mock_model)

        log = tmp_path / "requests.jsonl"
        token = "e2e-" + "unit-test-token"

        class TestHandler(mock_model.Handler):
            shell_command = "true"
            log_path = str(log)
            expected_token = token

        server = ThreadingHTTPServer(("127.0.0.1", 0), TestHandler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            host, port = server.server_address
            conn = http.client.HTTPConnection(host, port, timeout=5)
            conn.request("GET", "/v1/models")
            assert conn.getresponse().status == 401
            conn.close()

            conn = http.client.HTTPConnection(host, port, timeout=5)
            conn.request("GET", "/v1/models",
                         headers={"Authorization": f"Bearer {token}"})
            assert conn.getresponse().status == 200
            conn.close()

            conn = http.client.HTTPConnection(host, port, timeout=5)
            conn.request("POST", "/v1/chat/completions", body=b"",
                         headers={"Authorization": f"Bearer {token}",
                                  "Content-Length": "not-a-number"})
            assert conn.getresponse().status == 400
            conn.close()

            conn = http.client.HTTPConnection(host, port, timeout=5)
            conn.request("POST", "/v1/chat/completions", body=b"",
                         headers={"Authorization": f"Bearer {token}",
                                  "Content-Length": str(mock_model.MAX_BODY_BYTES + 1)})
            assert conn.getresponse().status == 413
            conn.close()
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=5)
