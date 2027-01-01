"""python -m venastine_bench: run a suite, then score and compare runs.

    python -m venastine_bench suites
    python -m venastine_bench run tb41 -m deepseek/deepseek-flash
    python -m venastine_bench run tb41 -m deepseek/deepseek-flash --ref my-branch
    python -m venastine_bench run tb41 -m deepseek/deepseek-flash --ref my-branch \\
        --repo https://github.com/someone/Venastine-Research-Harness
    python -m venastine_bench run tb41 -m deepseek/deepseek-flash --effort max
    python -m venastine_bench report jobs/<job>
    python -m venastine_bench compare jobs/<main job> jobs/<branch job>

`run` tests a build pushed to GitHub: `main` of the project's repository
unless --ref and --repo name another. It resolves the ref to one commit
first and hands every trial that commit, then builds one `harbor run`
command and runs it; arguments after `--` go to Harbor unchanged. The model's key comes from the environment, the
way Harbor reads it (DEEPSEEK_API_KEY, ANTHROPIC_API_KEY, ...); this
command never takes a key as an argument.

Every trial runs at one reasoning effort, `high` unless --effort names
another (`effort.py`), and tasks that ask for a GPU are left out unless
--gpu is given (`gpu.py`). Both are saved beside the job's results, in
venastine-bench.json, so `report` and `compare` can say what a run was.

Harbor's anonymous usage telemetry is off for these runs unless
HARBOR_TELEMETRY is already set.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess  # nosec B404 - runs Harbor with an argument list
import sys
from datetime import datetime
from pathlib import Path

from venastine_bench import datasets, effort, gpu, report, source
from venastine_bench.limits import DEFAULT_MAX_ITERATIONS

BENCH_DIR = Path(__file__).resolve().parents[1]
AGENT_PATH = "venastine_bench.agent:Venastine"

#: The reference arms: Harbor's built-in agents, run with the same model.
ARMS = {
    "venastine": AGENT_PATH,
    "mini-swe-agent": "mini-swe-agent",
}


def harbor_executable() -> str:
    beside = Path(sys.executable).with_name("harbor")
    if beside.exists():
        return str(beside)
    found = shutil.which("harbor")
    if found is None:
        raise SystemExit("harbor is not installed in this environment: "
                         "pip install -r bench/requirements.txt")
    return found


def run_command(args, skipped=()) -> list[str]:
    """The `harbor run` command for these arguments, leaving out the
    tasks named in `skipped`."""
    command = [harbor_executable(), "run", "-a", ARMS[args.arm],
               "-m", args.model, "-k", str(args.samples),
               "-n", str(args.concurrency), "-o", str(args.jobs_dir)]
    if args.path:
        command += ["-p", str(args.path)]
    else:
        command += ["-d", datasets.get(args.suite).dataset]
    if args.smoke:
        command += ["-l", str(datasets.get(args.suite).smoke
                              if not args.path else args.smoke_tasks)]
    if args.job_name:
        command += ["--job-name", args.job_name]
    command += gpu.exclude_args(skipped)
    if args.effort != effort.AUTO:
        # Harbor's own option: it reaches every agent as reasoning_effort,
        # so the reference arm runs at the same level.
        command += ["--effort", args.effort]
    elif args.arm == "venastine":
        # No effort for the provider, said out loud: without it the
        # harness would fall back to its config.yaml default.
        command += ["--ak", f"reasoning_effort={effort.AUTO}"]
    if args.arm == "venastine":
        command += ["--ak", f"ref={args.ref or source.DEFAULT_REF}"]
        if args.repo:
            command += ["--ak", f"repo={args.repo}"]
        for name in ("venastine_provider", "shell_timeout", "max_iterations"):
            value = getattr(args, name)
            if value is not None:
                command += ["--ak", f"{name}={value}"]
    return command + list(args.harbor_args)


def run_env() -> dict[str, str]:
    env = dict(os.environ)
    env.setdefault("HARBOR_TELEMETRY", "0")
    path = env.get("PYTHONPATH")
    env["PYTHONPATH"] = str(BENCH_DIR) + (os.pathsep + path if path else "")
    return env


def _cmd_suites(_args) -> int:
    for suite in datasets.SUITES.values():
        print(f"{suite.name:10} {suite.tasks:4} tasks  {suite.dataset}\n"
              f"{'':10} {suite.about}")
    return 0


def _positive(text: str) -> int:
    value = int(text)
    if value < 1:
        raise argparse.ArgumentTypeError("must be 1 or more")
    return value


def _job_name(text: str) -> str:
    if (not text or not text.strip() or text.startswith("-")
            or text in (".", "..") or "/" in text or "\\" in text
            or ".." in text
            or any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in text)):
        raise argparse.ArgumentTypeError(
            "must be a single folder name without slashes, '..' or a leading '-'")
    return text


def gpu_tasks(args) -> list[str]:
    """The tasks this run leaves out because they ask for a GPU: none with
    --gpu. A suite that cannot be read stops the run, rather than running
    tasks that may each fail for want of a GPU."""
    if args.gpu:
        return []
    try:
        return gpu.find(dataset=None if args.path else
                        datasets.get(args.suite).dataset, path=args.path)
    except Exception as error:  # noqa: BLE001 -- any failure is a stop, said plainly
        raise SystemExit(
            f"could not read the tasks to find the ones that need a GPU "
            f"({type(error).__name__}: {error}). Pass --gpu to run every "
            "task without this check.") from None


def _record(args, skipped, commit) -> None:
    """What this run was, beside Harbor's results, for `report`."""
    job = args.jobs_dir / args.job_name
    if not job.is_dir():
        return
    record = {"arm": args.arm, "effort": args.effort,
              "max_iterations": (args.max_iterations or DEFAULT_MAX_ITERATIONS
                                 if args.arm == "venastine" else None),
              "commit": commit, "gpu": bool(args.gpu),
              "skipped_gpu_tasks": list(skipped)}
    (job / report.RECORD).write_text(json.dumps(record, indent=2) + "\n",
                                     encoding="utf-8")


def _cmd_run(args) -> int:
    if args.arm != "venastine" and (args.ref or args.repo):
        raise SystemExit("--ref and --repo choose a Venastine build; the "
                         f"{args.arm} arm has none")
    commit = None
    if args.arm == "venastine":
        # Resolve the ref once, here, and hand every trial the commit: a
        # branch that moves during the run cannot split it across builds.
        # Pack it here too: the mirror holds no file contents until a pack
        # asks for them, and a trial that fetched them mid-run failed when
        # the network was busy with image pulls. Trials reuse this archive.
        try:
            commit = source.pack(args.repo, args.ref).commit
        except source.SourceError as error:
            raise SystemExit(str(error)) from None
        print(f"testing {args.repo or source.DEFAULT_REPO} "
              f"{args.ref or source.DEFAULT_REF} = {commit}", flush=True)
        args.ref = commit
    skipped = gpu_tasks(args)
    if skipped:
        print(f"leaving out {len(skipped)} task(s) that need a GPU "
              f"(--gpu runs them): {', '.join(skipped)}", flush=True)
    # A name Harbor would otherwise pick, so the record lands in this job.
    args.job_name = args.job_name or datetime.now().strftime("%Y-%m-%d__%H-%M-%S")
    command = run_command(args, skipped)
    print("+ " + " ".join(command), flush=True)
    code = subprocess.run(command, env=run_env(), check=False).returncode  # nosec B603
    _record(args, skipped, commit)
    return code


def _cmd_report(args) -> int:
    summary = report.summarize(report.load_job(args.job),
                               report.load_record(args.job))
    print(report.format_summary(Path(args.job).name, summary))
    return 0


def _cmd_compare(args) -> int:
    a = report.summarize(report.load_job(args.baseline),
                         report.load_record(args.baseline))
    b = report.summarize(report.load_job(args.candidate),
                         report.load_record(args.candidate))
    name_a, name_b = Path(args.baseline).name, Path(args.candidate).name
    if name_a == name_b:
        name_a, name_b = str(args.baseline), str(args.candidate)
    print(report.format_summary(name_a, a))
    print(report.format_summary(name_b, b))
    print(report.format_comparison(name_a, name_b, report.compare(a, b)))
    return 0


def parser(prog: str = "python -m venastine_bench") -> argparse.ArgumentParser:
    top = argparse.ArgumentParser(prog=prog,
                                  description=__doc__.split("\n\n")[0])
    sub = top.add_subparsers(dest="command", required=True)

    sub.add_parser("suites", help="list the named suites"
                   ).set_defaults(func=_cmd_suites)

    run = sub.add_parser("run", help="run a suite with Harbor")
    run.add_argument("suite", nargs="?", default=None,
                     choices=sorted(datasets.SUITES),
                     help="a named suite (or --path for local tasks)")
    run.add_argument("-m", "--model", required=True,
                     help="provider/model in Harbor's spelling")
    run.add_argument("--arm", choices=sorted(ARMS), default="venastine")
    run.add_argument("--ref", help="branch, tag or commit of the harness "
                     f"to test (default {source.DEFAULT_REF}); it must be "
                     "pushed to GitHub")
    run.add_argument("--repo", help="https://github.com/OWNER/NAME, for a "
                     "fork (default the project's own repository)")
    run.add_argument("--path", type=Path,
                     help="a local task or dataset folder instead of a suite")
    run.add_argument("--smoke", action="store_true",
                     help="only the suite's first few tasks that can run")
    run.add_argument("--effort", choices=effort.CHOICES, default=effort.DEFAULT,
                     help="reasoning effort for every trial, on both arms "
                     f"(default {effort.DEFAULT}; auto sends none)")
    run.add_argument("--gpu", action="store_true",
                     help="also run the tasks that ask for a GPU (left out "
                     "by default, on every machine)")
    run.add_argument("--smoke-tasks", type=_positive, default=5,
                     help=argparse.SUPPRESS)
    run.add_argument("-k", "--samples", type=_positive, default=1,
                     help="trials per task (default 1)")
    run.add_argument("-n", "--concurrency", type=_positive, default=4)
    run.add_argument("-o", "--jobs-dir", type=Path, default=Path("jobs"))
    run.add_argument("--job-name", type=_job_name)
    run.add_argument("--venastine-provider", dest="venastine_provider",
                     help="harness provider entry, when the model's "
                     "provider has no default mapping")
    run.add_argument("--shell-timeout", type=_positive, dest="shell_timeout")
    run.add_argument("--max-iterations", type=_positive, dest="max_iterations",
                     help="the harness's step cap per trial (default "
                     f"{DEFAULT_MAX_ITERATIONS}; venastine arm only)")
    run.epilog = "Arguments after -- are passed to harbor run unchanged."
    run.set_defaults(func=_cmd_run)

    rep = sub.add_parser("report", help="score one job folder")
    rep.add_argument("job", type=Path)
    rep.set_defaults(func=_cmd_report)

    cmp_ = sub.add_parser("compare", help="compare two job folders by task")
    cmp_.add_argument("baseline", type=Path)
    cmp_.add_argument("candidate", type=Path)
    cmp_.set_defaults(func=_cmd_compare)
    return top


def main(argv=None, prog: str = "python -m venastine_bench") -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    # Everything after the first `--` goes to Harbor unchanged.
    harbor_args = []
    if "--" in argv:
        cut = argv.index("--")
        argv, harbor_args = argv[:cut], argv[cut + 1:]
    args = parser(prog).parse_args(argv)
    args.harbor_args = harbor_args
    if args.command == "run":
        if (args.suite is None) == (args.path is None):
            parser(prog).error("run takes a suite or --path, not both or neither")
    elif harbor_args:
        parser(prog).error(f"{args.command} takes no arguments after --")
    try:
        return args.func(args)
    except (FileNotFoundError, ValueError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
