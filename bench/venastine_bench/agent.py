"""Venastine as a Harbor agent.

    harbor run -d terminal-bench/terminal-bench@4.1.0 \\
        --agent-import-path venastine_bench.agent:Venastine \\
        -m deepseek/deepseek-flash --effort high --ak ref=main

Harbor builds the task's container; this adapter installs the harness
into it and runs one chat-mode turn on the task's instruction, headless,
in the task's working folder. The verifier then scores what is left.

WHAT RUNS. `ref` (a branch, tag or commit; default main) in `repo`
(https://github.com/OWNER/NAME; default the project's own repository) is
packed with `git archive` (`source.py`) and uploaded. Only a commit
pushed to GitHub is ever tested, and only its tracked files travel, so a
developer's keys, .env and database never reach a task container.

HOW IT RUNS. Inside the container: uv at the repository's pinned version,
Python 3.12, a venv with requirements.txt, the benchmark posture written
into the copy's config.yaml (`container_setup.py`), and one providers
entry holding the key, mode 0600, outside the task's folder. The key is
passed to that one setup step in its environment, never on a command
line, which Harbor records.

EFFORT. Harbor's `--effort` reaches this adapter as `reasoning_effort`
and becomes the harness's own `--effort` (`effort.py`); `auto` sends none.
With no effort given, the harness's config.yaml default applies, which
`python -m venastine_bench run` never leaves to chance.

SETUP TIME. Setup unpacks uv, Python 3.12 and the requirements in every
trial's container, several trials at a time, and Harbor's default of six
minutes for an agent's setup was too short on the first VPS run. The
limit is 30 minutes (the owner's choice, 2026-12-13); Harbor's
`--agent-setup-timeout-multiplier` still scales it.

WHAT IT REPORTS. The harness's own `--usage-json` file becomes the
trial's token counts; its database and log are kept in the trial's agent
folder for reading afterwards.
"""

from __future__ import annotations

import shlex
from pathlib import Path, PurePosixPath
from typing import Any, override

from harbor.agents.agent_auth_resolution import (
    ModelConnectionSpec,
    require_api_key_for_default_endpoint,
)
from harbor.agents.capabilities import AgentCapabilities
from harbor.agents.installed.base import BaseInstalledAgent, with_prompt_template
from harbor.environments.base import BaseEnvironment
from harbor.models.agent.context import AgentContext, ModelUsage
from harbor.models.model_api_format import ModelApiFormat
from harbor.models.trial.paths import EnvironmentPaths

from venastine_bench import effort, source, usage
from venastine_bench.limits import DEFAULT_MAX_ITERATIONS

#: The repository's uv pin (AGENTS.md, UV1); a docs-consistency test holds
#: every `uv==` spelling to one version, and this URL names the same.
UV_VERSION = "0.13.4"
PYTHON_VERSION = "3.12"

#: Every download in the install step waits and retries rather than
#: failing a trial on one slow moment: trials share the machine's
#: network with Docker's image pulls.
UV_NETWORK = "UV_HTTP_TIMEOUT=120 UV_HTTP_RETRIES=5"

#: uv's release archives for that version, by target, with the sha256 its
#: release lists. The container checks the download against these, so a
#: changed archive stops the install instead of running.
UV_SHA256 = {
    "x86_64-unknown-linux-gnu":
        "2b428396f12572d4429cf210ca234dd599a33b3af0958a4d5ed569d63e3f344f",
    "aarch64-unknown-linux-gnu":
        "1ae72b4718729e2ccc4f1ae2c6d1e531ca8467800e0546e9130b3886023a60ab",
    "x86_64-unknown-linux-musl":
        "28d4385f9f9d1d1c7654d85b3855e0e2615b2f6cc13136a2edff858bbdc16ff1",
    "aarch64-unknown-linux-musl":
        "253a17cadcb659ae77a0fe3b9a2f1c14297528d480c421899e61e64d64f24e8f",
}
UV_URL = ("https://github.com/astral-sh/uv/releases/download/"
          f"{UV_VERSION}/uv-{{target}}.tar.gz")

#: Where things live in the container. The harness goes under the agent
#: user's home, never inside the task's folder, so the verifier sees the
#: task's files and nothing of the harness's.
HOME_DIR = "$HOME/.venastine-bench"
SRC_DIR = f"{HOME_DIR}/harness"
STATE_DIR = f"{HOME_DIR}/state"
UPLOAD_ARCHIVE = "/tmp/venastine-harness.tar.gz"  # nosec B108 - container path
UPLOAD_SETUP = "/tmp/venastine-container-setup.py"  # nosec B108 - container path
SETUP_SCRIPT = Path(__file__).with_name("container_setup.py")

USAGE_FILE = "usage.json"
EXIT_FILE = "exit_code"


_HAS_DOWNLOADER = ("command -v curl >/dev/null 2>&1 || "
                   "command -v wget >/dev/null 2>&1 || "
                   "command -v python3 >/dev/null 2>&1")


def install_uv_script() -> str:
    """Shell that puts uv UV_VERSION in ~/.local/bin unless it is there,
    from the release archive for this machine, checked against UV_SHA256."""
    cases = " ".join(f"{target}) sum={digest};;"
                     for target, digest in UV_SHA256.items())
    return (
        'if [ "$(uv --version 2>/dev/null | cut -d" " -f2)" != '
        f'"{UV_VERSION}" ]; then '
        'arch="$(uname -m)"; '
        'case "$arch" in arm64) arch=aarch64;; esac; '
        'libc=gnu; if ldd --version 2>&1 | grep -qi musl; then libc=musl; fi; '
        'target="$arch-unknown-linux-$libc"; '
        f'case "$target" in {cases} '
        '*) echo "no uv build for $target" >&2; exit 1;; esac; '
        'tmp="$(mktemp -d)"; '
        f'url="{UV_URL.format(target="$target")}"; '
        'if command -v curl >/dev/null 2>&1; then curl -fsSL --retry 5 --retry-delay 5 --connect-timeout 30 '
        '--max-time 600 -o "$tmp/uv.tgz" "$url"; '
        'elif command -v wget >/dev/null 2>&1; then wget -q --tries=5 --timeout=60 -O "$tmp/uv.tgz" "$url"; '
        'else python3 -c "import sys,urllib.request as u; '
        'open(sys.argv[2],\'wb\').write(u.urlopen(sys.argv[1],timeout=600).read())" '
        '"$url" "$tmp/uv.tgz"; fi; '
        'echo "$sum  $tmp/uv.tgz" | sha256sum -c - >/dev/null; '
        'tar -xzf "$tmp/uv.tgz" -C "$tmp"; '
        'mkdir -p "$HOME/.local/bin"; '
        'install -m 0755 "$tmp/uv-$target/uv" "$HOME/.local/bin/uv"; '
        'rm -rf "$tmp"; fi'
    )


class Venastine(BaseInstalledAgent):
    """Harbor's handle on the harness. Options arrive as `--ak name=value`:

    ref                 git ref to test: a branch, a tag or a commit hash
                        (default main)
    repo                https://github.com/OWNER/NAME (default the
                        project's own repository)
    venastine_provider  harness provider entry, when the model's provider
                        prefix maps to none (usage.PROVIDERS)
    shell_timeout       seconds per shell command (default 600)
    max_iterations      the harness's agent-loop cap (default 2500)
    reasoning_effort    set by Harbor's --effort: one of effort.CHOICES
                        (default: config.yaml's default_effort)
    """

    capabilities = AgentCapabilities(base_url=True, reasoning_effort=True)
    DEFAULT_SETUP_TIMEOUT_SEC = 1800.0
    MODEL_CONNECTION = ModelConnectionSpec(
        supported_api_formats=[
            ModelApiFormat.OPENAI_CHAT_COMPLETIONS,
            ModelApiFormat.ANTHROPIC_MESSAGES,
            ModelApiFormat.GOOGLE_GENERATE_CONTENT,
        ],
    )

    def __init__(self, *args: Any, ref: str | None = None, repo: str | None = None,
                 venastine_provider: str | None = None,
                 shell_timeout: int | str = 600,
                 max_iterations: int | str | None = None,
                 reasoning_effort: str | None = None,
                 **kwargs: Any):
        self._effort = effort.check(reasoning_effort or None)
        super().__init__(*args, reasoning_effort=reasoning_effort, **kwargs)
        self._ref = source.check_ref(ref or source.DEFAULT_REF)
        self._repo = source.check_repo(repo or source.DEFAULT_REPO)
        self._provider_override = venastine_provider
        self._shell_timeout = int(shell_timeout)
        if self._shell_timeout < 1:
            raise ValueError("shell_timeout must be at least 1")
        self._max_iterations = (int(max_iterations)
                                if max_iterations not in (None, "")
                                else DEFAULT_MAX_ITERATIONS)
        if self._max_iterations < 1:
            raise ValueError("max_iterations must be at least 1")
        self._packed: source.Packed | None = None

    @staticmethod
    @override
    def name() -> str:
        return "venastine"

    @classmethod
    @override
    def check_model_credentials(cls, connection, *, kwargs, env,
                                explicit_env=None) -> None:
        """Refuse a run, before any trial starts, when a provider's own
        endpoint has no key. The harness has no login of its own: without a
        key every trial would install and then fail at its key step. An
        endpoint you name (a local model) may need none."""
        require_api_key_for_default_endpoint(connection, cls.name())

    def _pack(self) -> source.Packed:
        if self._packed is None:
            self._packed = source.pack(self._repo, self._ref)
        return self._packed

    @override
    async def install(self, environment: BaseEnvironment) -> None:
        packed = self._pack()
        self._version = packed.commit[:12]
        await self.ensure_system_dependencies(
            environment, ("bash", "tar", "coreutils"))
        # A downloader for uv: whichever the image has, so most task images
        # need no package install (and so no package index) at all.
        found = await environment.exec(command=_HAS_DOWNLOADER, user="root")
        if found.return_code != 0:
            await self.ensure_system_dependencies(
                environment, ("curl", "ca_certificates"))
        await environment.upload_file(packed.archive, UPLOAD_ARCHIVE)
        await environment.upload_file(SETUP_SCRIPT, UPLOAD_SETUP)
        posture = (f"--shell-timeout {self._shell_timeout} "
                   f"--max-iterations {self._max_iterations}")
        await self.exec_as_agent(
            environment,
            command=(
                "set -euo pipefail; "
                'export PATH="$HOME/.local/bin:$PATH"; '
                f"export {UV_NETWORK}; "
                f"{install_uv_script()}; "
                f'rm -rf "{SRC_DIR}"; mkdir -p "{SRC_DIR}" "{STATE_DIR}"; '
                f'tar -xzf {UPLOAD_ARCHIVE} -C "{SRC_DIR}"; '
                f"uv python install {PYTHON_VERSION}; "
                f'uv venv -q --python {PYTHON_VERSION} "{SRC_DIR}/.venv"; '
                f'uv pip install -q --link-mode copy --python "{SRC_DIR}/.venv/bin/python" '
                f'-r "{SRC_DIR}/requirements.txt"; '
                f'"{SRC_DIR}/.venv/bin/python" {UPLOAD_SETUP} posture "{SRC_DIR}" {posture}'
            ),
        )

    def _connection(self) -> tuple[str, str, str | None, str | None]:
        """(harness provider, model id, key, endpoint) for this trial."""
        access = self.model_connection
        model_id = access.model_id or (self.model_name or "").split("/", 1)[-1]
        if not model_id:
            raise ValueError("Harbor gave no model: pass -m provider/model")
        provider = usage.harness_provider(access.provider,
                                          self._provider_override)
        endpoint = self._base_url or access.user_supplied_base_url
        return provider, model_id, access.api_key, endpoint

    @override
    @with_prompt_template
    async def run(self, instruction: str, environment: BaseEnvironment,
                  context: AgentContext) -> None:
        provider, model_id, key, endpoint = self._connection()
        if not key and not endpoint:
            raise RuntimeError(
                f"no API key reached the {provider} trial: set the model's "
                "key variable (for deepseek/..., DEEPSEEK_API_KEY) where "
                "you run Harbor")
        providers_file = f"{STATE_DIR}/provider-entry.json"
        base_url = f" --base-url {shlex.quote(endpoint)}" if endpoint else ""
        effort_flag = (f"--effort {shlex.quote(self._effort)} "
                       if self._effort else "")
        # Step 1: the key, in this step's environment only.
        await self.exec_as_agent(
            environment,
            command=(
                f'"{SRC_DIR}/.venv/bin/python" {UPLOAD_SETUP} providers '
                f'"{SRC_DIR}/providers.json.example" "{providers_file}" '
                f"{shlex.quote(provider)}{base_url}"
            ),
            env={"VENASTINE_BENCH_API_KEY": key or ""},
        )
        logs = EnvironmentPaths.agent_dir
        usage_path = PurePosixPath(logs) / USAGE_FILE
        # Step 2: the run. The task's working folder is the workspace;
        # state and logs go to the trial's agent folder, which Harbor
        # copies out. stdin is empty, so the chat loop ends after the
        # first turn (a piped run is headless). An EXIT trap removes the
        # providers file as soon as this step finishes or receives a signal,
        # so the key does not stay on disk for verifiers or post-run reads.
        await self.exec_as_agent(
            environment,
            command=(
                f"trap 'rm -f \"{providers_file}\"' EXIT; "
                'WORKDIR="$(pwd)"; '
                f'rm -f "{usage_path}"; '
                f'AGENT_WORKSPACE="$WORKDIR" '
                f'AGENT_PROVIDERS_FILE="{providers_file}" '
                f'APP_DB_PATH="{logs}/venastine.db" '
                f'AGENT_LOG_FILE="{logs}/venastine.log" '
                f'"{SRC_DIR}/.venv/bin/python" "{SRC_DIR}/main.py" '
                f"--provider {shlex.quote(provider)} "
                f"--model {shlex.quote(model_id)} "
                f"{effort_flag}"
                f'--usage-json "{usage_path}" '
                f"-- {shlex.quote(instruction)} "
                f'</dev/null >"{logs}/venastine.txt" 2>&1; '
                # The harness's exit status is a result, not a setup failure:
                # keep it for the report and let the verifier score the task.
                # A redirect, not a pipe to tee: after a pipe `$?` is tee's.
                f'echo $? > "{logs}/{EXIT_FILE}"'
            ),
        )

    @override
    def populate_context_post_run(self, context: AgentContext) -> None:
        metadata = dict(context.metadata or {})
        metadata.update({"venastine_commit": self._packed.commit
                         if self._packed else None,
                         "venastine_ref": self._ref,
                         "venastine_effort": self._effort,
                         "venastine_max_iterations": self._max_iterations,
                         "venastine_exit_code": _exit_code(
                             self.logs_dir / EXIT_FILE)})
        totals = usage.read(self.logs_dir / USAGE_FILE)
        if totals is not None:
            metadata["venastine_model_calls"] = totals.calls
            _fill_usage(context, totals)
        context.metadata = metadata


def _exit_code(path: Path) -> int | None:
    try:
        return int(path.read_text(encoding="utf-8").strip())
    except (OSError, ValueError):
        return None


def _fill_usage(context: AgentContext, totals: usage.Totals) -> None:
    context.n_input_tokens = totals.input_tokens
    context.n_cache_tokens = totals.cache_tokens
    context.n_output_tokens = totals.output_tokens
    context.model_usage = {
        name: ModelUsage(n_input_tokens=counts["input_tokens"] or 0,
                         n_cache_tokens=counts["cache_tokens"] or 0,
                         n_output_tokens=counts["output_tokens"] or 0)
        for name, counts in totals.by_model.items()
    }
