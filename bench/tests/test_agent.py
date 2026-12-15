"""bench/venastine_bench/agent.py: the harness as a Harbor agent.

These need Harbor, which needs Python 3.12 or newer, so they run in the
bench job of tests.yml (`python -m pytest -c bench/pytest.ini bench/tests`), apart from the repository suite, whose conftest replaces the model SDKs Harbor imports with offline fakes. A fake environment
records every command, upload and environment the adapter sends into the
task container, so the tests can hold what reaches it:

  * the provider key travels only in the one setup step's environment,
    never in a command line (Harbor logs command lines);
  * the run is headless, in the task's own folder, with its token counts
    written for Harbor to read back;
  * uv is fetched by version and checked against its pinned digest.
"""

import asyncio
import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

pytest.importorskip("harbor")

REPO = Path(__file__).resolve().parents[2]
if str(REPO / "bench") not in sys.path:
    sys.path.insert(0, str(REPO / "bench"))

from harbor.models.agent.context import AgentContext  # noqa: E402
from venastine_bench import agent as adapter  # noqa: E402
from venastine_bench import container_setup, source  # noqa: E402

KEY = "sk-test-key-never-in-a-command"


class FakeEnvironment:
    """Records what the adapter asks of a task container."""

    def __init__(self, missing=()):
        self.calls = []
        self.missing = set(missing)

    async def exec(self, command, user=None, env=None, cwd=None, timeout_sec=None):
        self.calls.append(("exec", command, dict(env or {}), user))
        code = 1 if any(name in command for name in self.missing) else 0
        return SimpleNamespace(return_code=code, stdout="", stderr="")

    async def upload_file(self, source_path, target_path):
        self.calls.append(("upload", str(source_path), target_path))

    def commands(self):
        return [call[1] for call in self.calls if call[0] == "exec"]


@pytest.fixture
def packed(tmp_path, monkeypatch):
    archive = tmp_path / "src.tar.gz"
    archive.write_bytes(b"")
    result = source.Packed(repo="r", ref="main", commit="a" * 40, archive=archive)
    monkeypatch.setattr(source, "pack", lambda repo, ref: result)
    return result


def _agent(tmp_path, monkeypatch, model="deepseek/deepseek-flash", **kwargs):
    monkeypatch.setenv("DEEPSEEK_API_KEY", KEY)
    monkeypatch.setenv("OPENAI_API_KEY", KEY)
    return adapter.Venastine(logs_dir=tmp_path / "logs", model_name=model,
                             ref="main", **kwargs)


def _run(coroutine):
    return asyncio.run(coroutine)


class TestTheKey:

    def test_it_is_in_one_environment_and_no_command(self, tmp_path, monkeypatch, packed):
        agent = _agent(tmp_path, monkeypatch)
        env = FakeEnvironment()
        _run(agent.install(env))
        _run(agent.run("do the task", env, AgentContext()))
        assert not any(KEY in command for command in env.commands())
        holders = [call for call in env.calls
                   if call[0] == "exec" and KEY in call[2].values()]
        assert len(holders) == 1
        assert " providers " in holders[0][1]
        assert holders[0][2] == {"VENASTINE_BENCH_API_KEY": KEY}

    def test_the_run_step_carries_no_key(self, tmp_path, monkeypatch, packed):
        agent = _agent(tmp_path, monkeypatch)
        env = FakeEnvironment()
        _run(agent.run("do the task", env, AgentContext()))
        run_step = env.calls[-1]
        assert "main.py" in run_step[1] and run_step[2] == {}

    def test_the_run_step_cleans_up_the_providers_file_on_exit(
            self, tmp_path, monkeypatch, packed):
        agent = _agent(tmp_path, monkeypatch)
        env = FakeEnvironment()
        _run(agent.run("do the task", env, AgentContext()))
        command = env.commands()[-1]
        assert f'trap \'rm -f "{adapter.STATE_DIR}/provider-entry.json"\' EXIT;' in command


class TestTheRun:

    def test_it_is_headless_in_the_task_folder(self, tmp_path, monkeypatch, packed):
        agent = _agent(tmp_path, monkeypatch)
        env = FakeEnvironment()
        _run(agent.run("fix the bug; then stop", env, AgentContext()))
        command = env.commands()[-1]
        assert 'AGENT_WORKSPACE="$WORKDIR"' in command
        assert "</dev/null" in command
        assert "--provider DEEPSEEK --model deepseek-flash" in command
        assert "--usage-json" in command
        assert "-- 'fix the bug; then stop'" in command

    def test_a_failing_harness_is_a_result_not_a_setup_error(
            self, tmp_path, monkeypatch, packed):
        agent = _agent(tmp_path, monkeypatch)
        env = FakeEnvironment()
        _run(agent.run("x", env, AgentContext()))
        assert env.commands()[-1].rstrip().endswith(f'/{adapter.EXIT_FILE}"')

    def test_the_exit_code_kept_is_the_harnesss_own(
            self, tmp_path, monkeypatch, packed):
        """Run the step's command in a real bash, with a stand-in harness
        that writes a line and exits 3: the file must say 3, not the 0 a
        pipe's last command would have given, and the EXIT trap removes
        the providers file."""
        import os
        import shutil
        import subprocess  # nosec B404 - runs the step's own command in bash

        bash = shutil.which("bash")
        if bash is None:
            pytest.skip("no bash")
        logs = tmp_path / "logs"
        logs.mkdir()
        home = tmp_path / "home"
        python = home / ".venastine-bench" / "harness" / ".venv" / "bin" / "python"
        python.parent.mkdir(parents=True)
        python.write_text("#!/bin/sh\necho ran\nexit 3\n", encoding="utf-8")
        python.chmod(0o755)
        providers_file = home / ".venastine-bench" / "state" / "provider-entry.json"
        providers_file.parent.mkdir(parents=True)
        providers_file.write_text('{"DEEPSEEK": {"API_KEY": "temp"}}', encoding="utf-8")
        monkeypatch.setattr(adapter.EnvironmentPaths, "agent_dir", logs)
        agent = _agent(tmp_path, monkeypatch)
        env = FakeEnvironment()
        _run(agent.run("x", env, AgentContext()))
        subprocess.run(  # nosec B603 - the command under test, run in bash
            [bash, "-c", env.commands()[-1]], cwd=tmp_path,
            env={**os.environ, "HOME": str(home)}, check=True)
        assert (logs / adapter.EXIT_FILE).read_text(encoding="utf-8").strip() == "3"
        assert (logs / "venastine.txt").read_text(encoding="utf-8") == "ran\n"
        assert not providers_file.exists()

    def test_an_unmapped_provider_needs_a_name(self, tmp_path, monkeypatch, packed):
        monkeypatch.setenv("TOGETHERAI_API_KEY", KEY)
        agent = _agent(tmp_path, monkeypatch, model="openai/x")
        agent._provider_override = None
        assert agent._connection()[0] == "OPENAI"
        other = _agent(tmp_path, monkeypatch, model="openai/x",
                       venastine_provider="QWEN")
        assert other._connection()[0] == "QWEN"

    def test_a_bad_ref_fails_at_construction(self, tmp_path, monkeypatch):
        monkeypatch.setenv("DEEPSEEK_API_KEY", KEY)
        with pytest.raises(source.SourceError):
            adapter.Venastine(logs_dir=tmp_path, model_name="deepseek/x",
                              ref="--upload-pack=x")

    @pytest.mark.parametrize("repo", [".", "/home/me/harness",
                                      "https://gitlab.com/o/r"])
    def test_a_repository_off_github_fails_at_construction(
            self, tmp_path, monkeypatch, repo):
        monkeypatch.setenv("DEEPSEEK_API_KEY", KEY)
        with pytest.raises(source.SourceError):
            adapter.Venastine(logs_dir=tmp_path, model_name="deepseek/x",
                              repo=repo)


class TestThePathsAgree:

    def test_the_copy_and_state_are_where_the_setup_script_accepts(self):
        """The setup script acts on one folder and writes the key in one
        other; the adapter must unpack and point there, or every trial
        would be refused."""
        assert adapter.SRC_DIR == f"$HOME/{container_setup.COPY_PATH}"
        assert adapter.STATE_DIR == f"$HOME/{container_setup.STATE_PATH}"


class TestTheInstall:

    def test_it_uploads_the_commit_and_records_it(self, tmp_path, monkeypatch, packed):
        agent = _agent(tmp_path, monkeypatch)
        env = FakeEnvironment()
        _run(agent.install(env))
        uploads = [call for call in env.calls if call[0] == "upload"]
        assert (str(packed.archive), adapter.UPLOAD_ARCHIVE) == uploads[0][1:]
        assert agent.version() == packed.commit[:12]

    def test_uv_is_pinned_and_checked(self, tmp_path, monkeypatch, packed):
        script = adapter.install_uv_script()
        assert f"/download/{adapter.UV_VERSION}/" in script
        assert "sha256sum -c" in script
        for digest in adapter.UV_SHA256.values():
            assert len(digest) == 64 and digest in script
        assert "astral.sh" not in script

    def test_uv_matches_the_repository_pin(self):
        workflow = (REPO / ".github" / "workflows" / "tests.yml").read_text(
            encoding="utf-8")
        assert f"uv=={adapter.UV_VERSION}" in workflow

    def test_the_posture_step_names_the_copy(self, tmp_path, monkeypatch, packed):
        agent = _agent(tmp_path, monkeypatch, shell_timeout="300",
                       max_iterations="80")
        env = FakeEnvironment()
        _run(agent.install(env))
        install = env.commands()[-1]
        assert f'posture "{adapter.SRC_DIR}"' in install
        assert "--shell-timeout 300 --max-iterations 80" in install

    def test_no_package_install_when_a_downloader_exists(
            self, tmp_path, monkeypatch, packed):
        agent = _agent(tmp_path, monkeypatch)
        env = FakeEnvironment()
        _run(agent.install(env))
        assert not any("apt-get" in command for command in env.commands())


class TestTheCounts:

    def test_usage_and_exit_code_reach_the_context(self, tmp_path, monkeypatch, packed):
        agent = _agent(tmp_path, monkeypatch)
        agent._packed = packed
        logs = tmp_path / "logs"
        logs.mkdir(exist_ok=True)
        (logs / adapter.USAGE_FILE).write_text(json.dumps({
            "format": "venastine-usage", "version": 1, "sources": {"thread": [{
                "provider": "DEEPSEEK", "model": "deepseek-flash", "calls": 3,
                "totals": {"input_tokens": 900, "output_tokens": 90,
                           "cache_read_tokens": 300}}]}}), encoding="utf-8")
        (logs / adapter.EXIT_FILE).write_text("0\n", encoding="utf-8")
        context = AgentContext()
        agent.populate_context_post_run(context)
        assert (context.n_input_tokens, context.n_cache_tokens,
                context.n_output_tokens) == (900, 300, 90)
        assert context.model_usage["DEEPSEEK/deepseek-flash"].n_input_tokens == 900
        assert context.metadata["venastine_commit"] == packed.commit
        assert context.metadata["venastine_exit_code"] == 0
        assert context.metadata["venastine_model_calls"] == 3

    def test_no_usage_file_leaves_the_counts_unknown(self, tmp_path, monkeypatch, packed):
        agent = _agent(tmp_path, monkeypatch)
        context = AgentContext()
        agent.populate_context_post_run(context)
        assert context.n_input_tokens is None
        assert context.metadata["venastine_exit_code"] is None


class TestTheEffort:
    """ROADMAP_v4 §167 BR11: Harbor's --effort reaches the harness."""

    def test_a_level_becomes_the_harnesss_flag(self, tmp_path, monkeypatch, packed):
        agent = _agent(tmp_path, monkeypatch, reasoning_effort="max")
        env = FakeEnvironment()
        _run(agent.run("x", env, AgentContext()))
        assert "--model deepseek-flash --effort max --usage-json" in env.commands()[-1]

    def test_auto_is_passed_on_so_nothing_is_sent(self, tmp_path, monkeypatch, packed):
        agent = _agent(tmp_path, monkeypatch, reasoning_effort="auto")
        env = FakeEnvironment()
        _run(agent.run("x", env, AgentContext()))
        assert "--effort auto" in env.commands()[-1]

    def test_none_leaves_the_harnesss_default(self, tmp_path, monkeypatch, packed):
        agent = _agent(tmp_path, monkeypatch)
        env = FakeEnvironment()
        _run(agent.run("x", env, AgentContext()))
        assert "--effort" not in env.commands()[-1]

    def test_an_unknown_level_is_refused_before_any_command(
            self, tmp_path, monkeypatch, packed):
        with pytest.raises(ValueError, match="unknown effort"):
            _agent(tmp_path, monkeypatch, reasoning_effort="high; rm -rf ~")

    def test_harbor_accepts_the_option_for_this_agent(self):
        adapter.Venastine.parse_options({"reasoning_effort": "high"})

    def test_the_level_is_kept_with_the_trial(self, tmp_path, monkeypatch, packed):
        agent = _agent(tmp_path, monkeypatch, reasoning_effort="low")
        context = AgentContext()
        agent.populate_context_post_run(context)
        assert context.metadata["venastine_effort"] == "low"


class TestTheSetupTime:

    def test_setup_has_thirty_minutes(self):
        assert adapter.Venastine.DEFAULT_SETUP_TIMEOUT_SEC == 1800.0


class TestFindingGpuTasks:
    """ROADMAP_v4 §167 BR12, against Harbor's own dataset and download
    code: a local dataset goes through the same calls a registry suite
    does, without the network."""

    TEMPLATE = Path(__import__("harbor").__file__).parent / "cli" / "template-task"

    def _task(self, root, name, gpus=None):
        import shutil
        folder = root / name
        shutil.copytree(self.TEMPLATE, folder)
        if gpus is not None:
            text = (folder / "task.toml").read_text(encoding="utf-8")
            if "[environment]" in text:
                text = text.replace("[environment]", f"[environment]\ngpus = {gpus}", 1)
            else:
                text += f"\n[environment]\ngpus = {gpus}\n"
            (folder / "task.toml").write_text(text, encoding="utf-8")
        return folder

    def test_harbors_lookup_names_the_gpu_tasks(self, tmp_path):
        from harbor.models.job.config import DatasetConfig
        from harbor.tasks.client import TaskClient
        from venastine_bench import gpu

        self._task(tmp_path, "plain")
        self._task(tmp_path, "needs-two", gpus=2)
        self._task(tmp_path, "says-zero", gpus=0)
        found = asyncio.run(gpu._config_tasks(DatasetConfig(path=tmp_path),
                                               TaskClient()))
        assert sorted(name for name, _ in found) == ["needs-two", "plain", "says-zero"]
        assert gpu._gpu_names(found) == ["needs-two"]
        assert gpu.find(path=tmp_path) == ["needs-two"]

    def test_harbor_leaves_out_what_the_exclusions_name(self, tmp_path):
        from harbor.models.job.config import DatasetConfig
        from venastine_bench import gpu

        for name in ("a", "b[1]", "c"):
            self._task(tmp_path, name)
        args = gpu.exclude_args(["b[1]"])
        config = DatasetConfig(path=tmp_path, exclude_task_names=args[1::2], n_tasks=2)
        names = [task.path.name for task in asyncio.run(config.get_task_configs())]
        assert names == ["a", "c"]


class TestAMissingKey:
    """The first smoke run started without DEEPSEEK_API_KEY: every trial
    installed the harness and then failed at its key step. Now Harbor's
    preflight stops the run before a trial starts."""

    def _preflight(self, monkeypatch, **config):
        from harbor.agents.factory import AgentFactory
        from harbor.models.trial.config import AgentConfig
        AgentFactory.run_preflight(AgentConfig(
            import_path="venastine_bench.agent:Venastine",
            kwargs={"ref": "main"}, **config))

    def test_a_providers_own_endpoint_needs_its_key(self, monkeypatch):
        monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
        with pytest.raises(Exception, match="DEEPSEEK_API_KEY"):
            self._preflight(monkeypatch, model_name="deepseek/deepseek-flash")

    def test_with_the_key_the_run_goes_ahead(self, monkeypatch):
        monkeypatch.setenv("DEEPSEEK_API_KEY", KEY)
        self._preflight(monkeypatch, model_name="deepseek/deepseek-flash")

    def test_an_endpoint_you_name_may_be_keyless(self, monkeypatch):
        monkeypatch.delenv("OPENAI_API_KEY", raising=False)
        self._preflight(monkeypatch, model_name="openai/mock-model",
                        base_url="http://localhost:9/v1")

    def test_a_trial_with_no_key_stops_before_any_step(
            self, tmp_path, monkeypatch, packed):
        agent = _agent(tmp_path, monkeypatch)
        monkeypatch.setattr(agent, "_connection",
                            lambda: ("DEEPSEEK", "deepseek-flash", "", None))
        env = FakeEnvironment()
        with pytest.raises(RuntimeError, match="DEEPSEEK_API_KEY"):
            _run(agent.run("do the task", env, AgentContext()))
        assert env.calls == []

    def test_a_keyless_custom_endpoint_is_allowed_at_run(
            self, tmp_path, monkeypatch, packed):
        agent = _agent(tmp_path, monkeypatch)
        monkeypatch.setattr(
            agent, "_connection",
            lambda: ("OPENAI", "local-model", None, "http://127.0.0.1:11434/v1"))
        env = FakeEnvironment()
        _run(agent.run("do the task", env, AgentContext()))
        assert len(env.calls) == 2
        assert "--base-url http://127.0.0.1:11434/v1" in env.commands()[0]


class TestTheStepCap:

    def test_shell_timeout_below_one_is_refused(self, tmp_path, monkeypatch):
        with pytest.raises(ValueError, match="at least 1"):
            _agent(tmp_path, monkeypatch, shell_timeout="0")

    def test_a_trial_gets_2500_steps_unless_told(self, tmp_path, monkeypatch, packed):
        agent = _agent(tmp_path, monkeypatch)
        env = FakeEnvironment()
        _run(agent.install(env))
        assert "--max-iterations 2500" in env.commands()[-1]
        assert adapter.DEFAULT_MAX_ITERATIONS == 2500

    def test_a_cap_below_one_is_refused(self, tmp_path, monkeypatch):
        with pytest.raises(ValueError, match="at least 1"):
            _agent(tmp_path, monkeypatch, max_iterations="0")

    def test_the_cap_is_kept_with_the_trial(self, tmp_path, monkeypatch, packed):
        agent = _agent(tmp_path, monkeypatch, max_iterations="700")
        context = AgentContext()
        agent.populate_context_post_run(context)
        assert context.metadata["venastine_max_iterations"] == 700


class TestSlowNetwork:

    def test_every_download_waits_and_retries(self, tmp_path, monkeypatch, packed):
        agent = _agent(tmp_path, monkeypatch)
        env = FakeEnvironment()
        _run(agent.install(env))
        install = env.commands()[-1]
        assert "export UV_HTTP_TIMEOUT=120 UV_HTTP_RETRIES=5;" in install
        assert install.index("UV_HTTP_RETRIES") < install.index("uv python install")
        script = adapter.install_uv_script()
        assert "curl -fsSL --retry 5" in script and "--connect-timeout 30" in script
        assert "wget -q --tries=5 --timeout=60" in script
        assert "timeout=600" in script
