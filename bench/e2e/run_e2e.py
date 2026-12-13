"""End-to-end check: one Harbor trial of the harness against a fake model.

Builds a one-task Harbor dataset in a temporary folder (write hello.txt),
starts `mock_model.py` on this machine, and runs

    python -m venastine_bench run --path <task> -m openai/mock-model ...

with Docker. It passes when:

  * the trial's reward is 1 (the harness ran the model's shell command in
    the task container, under the benchmark posture, without asking);
  * the trial's token counts are the ones the fake model reported;
  * the fake model saw the key this check made up, so the key reached the
    harness's providers file;
  * that key appears nowhere in the job folder (Harbor's logs, the
    harness's log and database, the trial's result).

It needs Docker and the bench venv (bench/requirements.txt), and network
access from containers to PyPI and GitHub (uv's archive and Python 3.12).
The harness it tests is a commit pushed to GitHub (--ref, default main;
--repo for a fork), the same as any run. Behind a TLS-intercepting proxy,
pass its CA with --ca so the task image trusts it. CI runs it on pull
requests, with the pull request's commit as --ref.

    python bench/e2e/run_e2e.py [--ref main] [--repo URL] [--ca ca.pem] [--keep]
"""

from __future__ import annotations

import argparse
import json
import os
import secrets
import shutil
import socket
import subprocess  # nosec B404 - runs the bench CLI and the mock
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
BENCH = HERE.parent
TASK_TOML = """\
schema_version = "1.4"
artifacts = []

[task]
name = "local/venastine-e2e-hello"
version = "1.0.0"
description = "Write hello.txt"
authors = []
keywords = []

[metadata]

[verifier]
timeout_sec = 120.0
environment_mode = "shared"

[agent]
timeout_sec = 900.0

[environment]
network_mode = "public"
build_timeout_sec = 600.0
os = "linux"
"""
INSTRUCTION = "Create the file hello.txt in the current folder containing the line: Hello, world!\n"
TEST_SH = """\
#!/bin/bash
if [ "$(cat /app/hello.txt 2>/dev/null)" = "Hello, world!" ]; then
  echo 1 > /logs/verifier/reward.txt
else
  echo 0 > /logs/verifier/reward.txt
fi
"""
COMPOSE = """\
services:
  main:
    extra_hosts:
      - "host.docker.internal:host-gateway"
"""
COMMAND = "printf 'Hello, world!\\n' > hello.txt"


def dockerfile(with_ca: bool) -> str:
    lines = ["FROM python:3.12-slim"]
    if with_ca:
        lines += ["COPY extra-ca.crt /tmp/extra-ca.crt",
                  "RUN cat /tmp/extra-ca.crt >> /etc/ssl/certs/ca-certificates.crt",
                  "ENV SSL_CERT_FILE=/etc/ssl/certs/ca-certificates.crt",
                  "ENV UV_NATIVE_TLS=1"]
    return "\n".join(lines + ["WORKDIR /app", ""])


def make_task(root: Path, ca: Path | None) -> Path:
    task = root / "tasks" / "hello"
    (task / "environment").mkdir(parents=True)
    (task / "tests").mkdir()
    (task / "task.toml").write_text(TASK_TOML)
    (task / "instruction.md").write_text(INSTRUCTION)
    (task / "environment" / "Dockerfile").write_text(dockerfile(ca is not None))
    if ca is not None:
        shutil.copyfile(ca, task / "environment" / "extra-ca.crt")
    test = task / "tests" / "test.sh"
    test.write_text(TEST_SH)
    test.chmod(0o755)
    return task


def free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


def check(job: Path, key: str, log: Path) -> list[str]:
    """What failed, as sentences; empty when everything passed."""
    failures = []
    results = [json.loads(p.read_text()) for p in job.glob("*/result.json")]
    trials = [r for r in results if "task_name" in r]
    if len(trials) != 1:
        return [f"expected one trial, found {len(trials)}"]
    trial = trials[0]
    if trial.get("exception_info"):
        failures.append("trial raised "
                        f"{trial['exception_info'].get('exception_type')}: "
                        f"{trial['exception_info'].get('exception_message')}")
    rewards = (trial.get("verifier_result") or {}).get("rewards") or {}
    if rewards.get("reward") != 1:
        failures.append(f"reward was {rewards!r}, not 1")
    context = trial.get("agent_result") or {}
    if context.get("n_input_tokens") != 240 or context.get("n_output_tokens") != 60:
        failures.append("token counts were "
                        f"{context.get('n_input_tokens')}/"
                        f"{context.get('n_output_tokens')}, not 240/60")
    seen = [json.loads(line) for line in log.read_text().splitlines()]
    if not any(entry["auth"] == key for entry in seen):
        failures.append("the fake model never saw the key")
    for path in job.rglob("*"):
        if path.is_file() and key.encode() in path.read_bytes():
            failures.append(f"the key is written in {path.relative_to(job)}")
    return failures


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--ref", default="main",
                        help="branch, tag or commit pushed to GitHub")
    parser.add_argument("--repo", help="https://github.com/OWNER/NAME")
    parser.add_argument("--ca", type=Path,
                        help="a CA certificate for the task image to trust")
    parser.add_argument("--keep", action="store_true",
                        help="keep the temporary folder")
    args = parser.parse_args(argv)
    root = Path(tempfile.mkdtemp(prefix="venastine-e2e-"))
    task = make_task(root, args.ca)
    compose = root / "extra-compose.yaml"
    compose.write_text(COMPOSE)
    port = free_port()
    log = root / "requests.jsonl"
    log.touch()
    key = "sk-e2e-" + secrets.token_hex(16)
    mock = subprocess.Popen(  # nosec B603
        [sys.executable, str(HERE / "mock_model.py"), "--host", "0.0.0.0",  # nosec B104
         "--port", str(port), "--log", str(log), "--command", COMMAND],
        env={**os.environ, "MOCK_MODEL_TOKEN": key})
    try:
        time.sleep(1)
        jobs = root / "jobs"
        env = {"OPENAI_API_KEY": key, "PATH": "/usr/bin:/bin:/usr/local/bin",
               "HOME": str(Path.home())}
        # git fetches the harness from GitHub, so a proxy and its CA pass
        # through; nothing else of this shell's environment does.
        for name in ("DOCKER_HOST", "XDG_CACHE_HOME", "HTTPS_PROXY",
                     "https_proxy", "NO_PROXY", "no_proxy", "SSL_CERT_FILE",
                     "GIT_SSL_CAINFO"):
            if name in os.environ:
                env[name] = os.environ[name]
        code = subprocess.run(  # nosec B603
            [sys.executable, "-m", "venastine_bench", "run", "--path", str(task),
             "-m", "openai/mock-model", "--ref", args.ref,
             *(["--repo", args.repo] if args.repo else []), "-n", "1",
             "-o", str(jobs), "--job-name", "e2e", "--shell-timeout", "60",
             "--", "--base-url", f"http://host.docker.internal:{port}/v1",
             "--extra-docker-compose", str(compose)],
            cwd=BENCH, env=env, check=False).returncode
        failures = ([f"harbor exited {code}"] if code else []) + check(
            jobs / "e2e", key, log)
    finally:
        mock.terminate()
        mock.wait(timeout=10)
    if failures:
        print("E2E FAILED:\n  " + "\n  ".join(failures))
        print(f"folder kept: {root}")
        return 1
    print("E2E PASSED: reward 1, tokens 240/60, key reached the model and "
          "is nowhere in the job folder")
    if args.keep:
        print(f"folder: {root}")
    else:
        shutil.rmtree(root, ignore_errors=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
