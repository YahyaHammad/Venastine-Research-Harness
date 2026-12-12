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
from venastine_bench import datasets, report, usage  # noqa: E402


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
        command = self._command("run", "tb41", "-m", "deepseek/deepseek-chat",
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

    def test_a_run_resolves_the_ref_once_and_passes_the_commit(self, monkeypatch):
        commit = "c" * 40
        resolved, ran = [], []
        monkeypatch.setattr(cli.source, "resolve",
                            lambda repo, ref: resolved.append((repo, ref))
                            or (Path("."), commit))
        monkeypatch.setattr(cli.subprocess, "run", lambda command, **_:
                            ran.append(command) or type("R", (), {"returncode": 0}))
        assert cli.main(["run", "tb41", "-m", "x/y", "--ref", "my-branch"]) == 0
        assert resolved == [(None, "my-branch")]
        assert f"ref={commit}" in ran[0] and "ref=my-branch" not in ran[0]

    def test_an_unknown_ref_stops_before_harbor(self, monkeypatch):
        def refuse(repo, ref):
            raise cli.source.SourceError("no such ref")
        monkeypatch.setattr(cli.source, "resolve", refuse)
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
