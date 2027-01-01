"""Scores from Harbor job folders, and a paired comparison of two.

A Harbor job folder holds one folder per trial, each with a result.json
(Harbor's TrialResult). This module reads those files as plain JSON, so
it needs no Harbor install and keeps working if Harbor adds fields.

SCORING. A trial's score is its verifier reward. A trial with no reward
is one of two things:

  * an agent failure, when Harbor stopped the agent for a reason that is
    the agent's own (it ran out of time, or overflowed its context). It
    scores 0: within the task's budget, the task was not done.
  * an infrastructure error, for anything else (the container failed to
    start, the verifier crashed, a network fault). It is left out of the
    score and listed, because it says nothing about the agent. A run
    with many is a broken run, not a bad agent.

A task's score is the mean over its scored trials; the run's score is
the mean over tasks (macro), so a task sampled five times weighs the
same as a task sampled once. This is pass@1 as DeepSWE and Terminal
Bench report it when each reward is 0 or 1.

TOKENS. Token totals add only counts some trial reported. A trial with
no usage leaves the total as "not reported" rather than adding 0, and
the summary says how many trials reported.

COMPARING. Two runs are compared on the tasks both scored, with the same
task content. Harbor records each trial's task checksum; a task whose
checksum differs between the runs (its publisher changed it between them)
is left out of the pairing and listed, because the two scores measured
different tasks. The report gives the difference of the macro means, the tasks each one won, and a
95% interval from a paired bootstrap over tasks, so a 2-point gap on 20
tasks reads as the noise it is.

TESTS PASSED. A reward is often all or nothing: a task scores 1 only
when every one of its tests passes, so a run that passed 59 of 60 tests
reads the same as one that passed none. Beside each task's score the
report gives the tests it passed, read from the trial's
verifier/ctrf.json, the Common Test Report Format file that
`pytest --ctrf` writes. A task whose verifier writes none shows "not
reported". The count is a second number, never the score: the file is
written where the agent worked, so a test script that stops before
rewriting it can leave one the agent wrote. A task sampled more than once
adds its trials' counts. The run's rate is the mean of each task's share
of tests passed, over the tasks that reported, so a task with 166 tests
weighs the same as a task with 7. Infrastructure errors give none.

WHAT A RUN WAS. `run` saves the effort and the tasks it left out for
needing a GPU in RECORD beside Harbor's results. The summary names both,
and a comparison of two runs at different efforts says so, because a gap
between them is then not only the code's.
"""

from __future__ import annotations

import json
import os
import random
import stat
import statistics
from dataclasses import dataclass, field
from pathlib import Path

#: Harbor exception types that are the agent's own failure, not the
#: infrastructure's. Matched on the class name Harbor records.
AGENT_FAILURES = frozenset({
    "AgentTimeoutError",
    "ContextLengthExceededError",
    "ContextWindowExceededError",
    "OutputLengthExceededError",
    "OutputTokenExceededError",
})

TOKEN_FIELDS = ("n_input_tokens", "n_cache_tokens", "n_output_tokens")

#: What `run` saves about a run beside Harbor's results.
RECORD = "venastine-bench.json"

#: A trial's test report, under its folder, and the most of it read.
CTRF = Path("verifier") / "ctrf.json"
CTRF_MAX_BYTES = 16 * 1024 * 1024


@dataclass
class Trial:
    task: str
    name: str
    score: float | None          # None: an infrastructure error
    outcome: str                 # "scored", "agent_failure", "infra_error"
    exception: str | None
    agent: str | None
    agent_version: str | None
    model: str | None
    tokens: dict = field(default_factory=dict)
    cost_usd: float | None = None
    metadata: dict = field(default_factory=dict)
    checksum: str | None = None
    tests: tuple | None = None   # (passed, total) from ctrf.json, if any


def _reward(verifier_result) -> float | None:
    """The trial's reward: the `reward` key, or the only key there is."""
    if not isinstance(verifier_result, dict):
        return None
    rewards = verifier_result.get("rewards")
    if not isinstance(rewards, dict) or not rewards:
        return None
    value = rewards.get("reward")
    if value is None and len(rewards) == 1:
        value = next(iter(rewards.values()))
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value)


def parse_trial(data: dict) -> Trial | None:
    """One trial from a result.json document, or None if it is not one."""
    if not isinstance(data, dict) or "task_name" not in data:
        return None
    exception = (data.get("exception_info") or {}).get("exception_type")
    reward = _reward(data.get("verifier_result"))
    if reward is not None:
        score, outcome = reward, "scored"
    elif exception in AGENT_FAILURES:
        score, outcome = 0.0, "agent_failure"
    else:
        score, outcome = None, "infra_error"
    agent_info = data.get("agent_info") or {}
    model_info = agent_info.get("model_info") or {}
    model = model_info.get("name")
    if model and model_info.get("provider"):
        model = f"{model_info['provider']}/{model}"
    context = data.get("agent_result") or {}
    tokens = {name: context.get(name) for name in TOKEN_FIELDS
              if isinstance(context.get(name), int)}
    cost = context.get("cost_usd")
    return Trial(
        task=str(data["task_name"]),
        name=str(data.get("trial_name", "")),
        score=score, outcome=outcome, exception=exception,
        agent=agent_info.get("name"), agent_version=agent_info.get("version"),
        model=model, tokens=tokens,
        cost_usd=float(cost) if isinstance(cost, (int, float)) else None,
        metadata=context.get("metadata") or {},
        checksum=(data["task_checksum"]
                  if isinstance(data.get("task_checksum"), str) else None),
    )


def _count_of(value) -> int | None:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        return None
    return value


def parse_ctrf(data) -> tuple | None:
    """(passed, total) from a CTRF document, or None if it gives none.

    Only the report's own summary is read. A report with no tests, or
    counts that cannot be true (more passed than run), gives none."""
    results = data.get("results") if isinstance(data, dict) else None
    counts = results.get("summary") if isinstance(results, dict) else None
    if not isinstance(counts, dict):
        return None
    passed, total = _count_of(counts.get("passed")), _count_of(counts.get("tests"))
    if passed is None or not total or passed > total:
        return None
    return passed, total


def read_tests(trial_dir) -> tuple | None:
    """(passed, total) from a trial folder's ctrf.json, or None.

    The file is read only when it and its verifier folder are not links
    and it is no larger than CTRF_MAX_BYTES: a report is a few kilobytes,
    and a link could point anywhere on the machine that reads the job."""
    path = Path(trial_dir) / CTRF
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
    try:
        if not stat.S_ISDIR(os.lstat(path.parent).st_mode):
            return None
        if not stat.S_ISREG(os.lstat(path).st_mode):
            return None
        fd = os.open(path, flags)
    except OSError:
        return None
    with os.fdopen(fd, "rb") as handle:
        if not stat.S_ISREG(os.fstat(handle.fileno()).st_mode):
            return None
        raw = handle.read(CTRF_MAX_BYTES + 1)
    if len(raw) > CTRF_MAX_BYTES:
        return None
    try:
        return parse_ctrf(json.loads(raw.decode("utf-8")))
    except (ValueError, RecursionError):
        # RecursionError: a document nested deeper than the parser goes.
        return None


def load_job(job_dir) -> list[Trial]:
    """Every trial in a Harbor job folder, sorted by task then trial."""
    trials = []
    for path in sorted(Path(job_dir).glob("*/result.json")):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        trial = parse_trial(data)
        if trial is not None:
            if trial.score is not None:
                trial.tests = read_tests(path.parent)
            trials.append(trial)
    if not trials:
        raise FileNotFoundError(f"no trial results under {job_dir}")
    return sorted(trials, key=lambda t: (t.task, t.name))


def _read_json(path: Path):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def load_record(job_dir) -> dict:
    """What `run` saved about a job, as {"effort", "max_iterations",
    "skipped_gpu_tasks"}.

    A job `run` did not start (Harbor run directly) has no record; its
    effort is then read from Harbor's own job config, where Harbor's
    `--effort` lands, and is None when that names none either."""
    job = Path(job_dir)
    record = _read_json(job / RECORD)
    record = record if isinstance(record, dict) else {}
    effort = record.get("effort")
    if not isinstance(effort, str):
        config = _read_json(job / "config.json")
        agents = config.get("agents") if isinstance(config, dict) else None
        kwargs = (agents[0].get("kwargs") if isinstance(agents, list) and agents
                  and isinstance(agents[0], dict) else None)
        found = kwargs.get("reasoning_effort") if isinstance(kwargs, dict) else None
        effort = found if isinstance(found, str) else None
    skipped = record.get("skipped_gpu_tasks")
    skipped = ([str(name) for name in skipped] if isinstance(skipped, list)
               else [])
    steps = record.get("max_iterations")
    steps = (steps if isinstance(steps, int) and not isinstance(steps, bool)
             else None)
    return {"effort": effort, "max_iterations": steps,
            "skipped_gpu_tasks": skipped}


@dataclass
class Summary:
    score: float | None          # macro mean over tasks, None if none scored
    tasks: dict                  # task -> mean score over its scored trials
    trials: int
    scored: int
    agent_failures: int
    infra_errors: list           # (task, trial, exception) for each
    tokens: dict                 # field -> total, or None if none reported
    tokens_reported: int         # trials that reported any count
    cost_usd: float | None
    arms: list                   # distinct (agent, version, model)
    checksums: dict = field(default_factory=dict)  # task -> its checksums
    effort: str | None = None    # the run's effort, None if not known
    skipped: list = field(default_factory=list)   # left out: need a GPU
    step_cap: int | None = None  # the harness's step cap, None if not known
    tests: dict = field(default_factory=dict)  # task -> (passed, total)
    tests_rate: float | None = None  # mean share passed over those tasks


def _rate(counts: tuple) -> float:
    passed, total = counts
    return passed / total


def summarize(trials: list[Trial], record: dict | None = None) -> Summary:
    by_task: dict[str, list[float]] = {}
    for trial in trials:
        if trial.score is not None:
            by_task.setdefault(trial.task, []).append(trial.score)
    tasks = {task: statistics.fmean(scores)
             for task, scores in sorted(by_task.items())}
    tokens: dict = dict.fromkeys(TOKEN_FIELDS)
    for trial in trials:
        for name, value in trial.tokens.items():
            tokens[name] = value if tokens[name] is None else tokens[name] + value
    costs = [t.cost_usd for t in trials if t.cost_usd is not None]
    tests: dict[str, tuple] = {}
    for trial in trials:
        if trial.tests is not None and trial.task in tasks:
            passed, total = tests.get(trial.task, (0, 0))
            tests[trial.task] = (passed + trial.tests[0], total + trial.tests[1])
    tests = dict(sorted(tests.items()))
    return Summary(
        score=statistics.fmean(tasks.values()) if tasks else None,
        tasks=tasks,
        trials=len(trials),
        scored=sum(t.outcome == "scored" for t in trials),
        agent_failures=sum(t.outcome == "agent_failure" for t in trials),
        infra_errors=[(t.task, t.name, t.exception) for t in trials
                      if t.outcome == "infra_error"],
        tokens=tokens,
        tokens_reported=sum(bool(t.tokens) for t in trials),
        cost_usd=sum(costs) if costs else None,
        arms=sorted({(t.agent, t.agent_version, t.model) for t in trials},
                    key=lambda arm: tuple(str(part) for part in arm)),
        checksums={task: frozenset(t.checksum for t in trials
                                   if t.task == task and t.checksum)
                   for task in tasks},
        effort=(record or {}).get("effort"),
        skipped=list((record or {}).get("skipped_gpu_tasks") or []),
        step_cap=(record or {}).get("max_iterations"),
        tests=tests,
        tests_rate=(statistics.fmean(_rate(c) for c in tests.values())
                    if tests else None),
    )


@dataclass
class Comparison:
    tasks: int                   # tasks both runs scored
    mean_a: float | None
    mean_b: float | None
    delta: float | None          # b - a
    interval: tuple | None       # 95% paired bootstrap interval of delta
    wins_a: list
    wins_b: list
    ties: int
    only_a: list                 # tasks only run a scored
    only_b: list
    changed: list = field(default_factory=list)  # same name, other content
    efforts: tuple = (None, None)  # (a's, b's), as the runs recorded them
    step_caps: tuple = (None, None)
    tests_tasks: int = 0         # shared tasks both reported tests for
    tests_a: float | None = None   # a's mean share passed on those tasks
    tests_b: float | None = None
    tests_interval: tuple | None = None


def _changed(a: Summary, b: Summary, task: str) -> bool:
    """Whether the two runs scored different content under one task name.

    A run that recorded no checksum for the task (an older Harbor, or a
    hand-made result) cannot show a change, so it is paired as before."""
    left, right = a.checksums.get(task), b.checksums.get(task)
    return bool(left and right and left != right)


def _interval(diffs: list, resamples: int, seed: int) -> tuple | None:
    """The 95% paired bootstrap interval of the mean of diffs, or None
    with fewer than two."""
    if len(diffs) < 2:
        return None
    # Not for security: a seeded generator so the same two runs always
    # give the same interval.
    rng = random.Random(seed)  # nosec B311
    n = len(diffs)
    means = sorted(statistics.fmean(rng.choices(diffs, k=n))
                   for _ in range(resamples))
    return (means[int(0.025 * resamples)], means[int(0.975 * resamples) - 1])


def compare(a: Summary, b: Summary, *, resamples: int = 10000,
            seed: int = 0) -> Comparison:
    """Run b against run a (the baseline), paired by task."""
    both = sorted(set(a.tasks) & set(b.tasks))
    changed = [task for task in both if _changed(a, b, task)]
    shared = [task for task in both if task not in changed]
    diffs = [b.tasks[task] - a.tasks[task] for task in shared]
    tested = [task for task in shared if task in a.tests and task in b.tests]
    rates_a = [_rate(a.tests[task]) for task in tested]
    rates_b = [_rate(b.tests[task]) for task in tested]
    return Comparison(
        tasks=len(shared),
        mean_a=statistics.fmean(a.tasks[t] for t in shared) if shared else None,
        mean_b=statistics.fmean(b.tasks[t] for t in shared) if shared else None,
        delta=statistics.fmean(diffs) if diffs else None,
        interval=_interval(diffs, resamples, seed),
        wins_a=[t for t, d in zip(shared, diffs) if d < 0],
        wins_b=[t for t, d in zip(shared, diffs) if d > 0],
        ties=sum(d == 0 for d in diffs),
        only_a=sorted(set(a.tasks) - set(b.tasks)),
        only_b=sorted(set(b.tasks) - set(a.tasks)),
        changed=changed,
        efforts=(a.effort, b.effort),
        step_caps=(a.step_cap, b.step_cap),
        tests_tasks=len(tested),
        tests_a=statistics.fmean(rates_a) if tested else None,
        tests_b=statistics.fmean(rates_b) if tested else None,
        tests_interval=_interval([y - x for x, y in zip(rates_a, rates_b)],
                                 resamples, seed),
    )


def _pct(value: float | None) -> str:
    return "n/a" if value is None else f"{100 * value:.1f}%"


def _count(value: int | None) -> str:
    return "not reported" if value is None else f"{value:,}"


def format_summary(name: str, summary: Summary) -> str:
    arms = ", ".join(" ".join(str(part) for part in arm if part)
                     for arm in summary.arms) or "unknown"
    lines = [
        f"{name}: {_pct(summary.score)} over {len(summary.tasks)} tasks",
        f"  arm: {arms}",
        f"  trials: {summary.trials} ({summary.scored} scored, "
        f"{summary.agent_failures} agent failures scored 0, "
        f"{len(summary.infra_errors)} infrastructure errors left out)",
        f"  tokens ({summary.tokens_reported} of {summary.trials} trials "
        f"reported): input {_count(summary.tokens['n_input_tokens'])}, "
        f"cached {_count(summary.tokens['n_cache_tokens'])}, "
        f"output {_count(summary.tokens['n_output_tokens'])}",
    ]
    lines.append(f"  effort: {summary.effort or 'not recorded'}")
    if summary.step_cap is not None:
        lines.append(f"  step cap: {summary.step_cap}")
    if summary.skipped:
        lines.append(f"  left out, need a GPU: {', '.join(summary.skipped)}")
    if summary.cost_usd is not None:
        lines.append(f"  cost: ${summary.cost_usd:.4f}")
    for task, trial, exception in summary.infra_errors:
        lines.append(f"  infra error: {task} ({trial}): {exception}")
    lines.append(f"  tests passed: {_pct(summary.tests_rate)} "
                 f"({len(summary.tests)} of {len(summary.tasks)} tasks "
                 "reported tests)")
    for task, score in summary.tasks.items():
        counts = summary.tests.get(task)
        tests = (f"{counts[0]:,} of {counts[1]:,} tests passed" if counts
                 else "tests not reported")
        lines.append(f"  {task}: {_pct(score)}, {tests}")
    return "\n".join(lines)


def _bounds(interval: tuple) -> str:
    low, high = interval
    return (f"  95% paired bootstrap interval: {100 * low:+.1f} "
            f"to {100 * high:+.1f} points"
            + ("" if low > 0 or high < 0 else " (includes no difference)"))


def format_comparison(name_a: str, name_b: str, result: Comparison) -> str:
    changed = (f"  left out, the task changed between the runs: "
               f"{', '.join(result.changed)}" if result.changed else None)
    effort_a, effort_b = result.efforts
    efforts = (f"  the runs used different efforts ({name_a}: "
               f"{effort_a or 'not recorded'}, {name_b}: "
               f"{effort_b or 'not recorded'}), so the gap is not only "
               "the code's" if effort_a != effort_b else None)
    cap_a, cap_b = result.step_caps
    caps = (f"  the runs had different step caps ({name_a}: "
            f"{cap_a or 'not recorded'}, {name_b}: {cap_b or 'not recorded'}), "
            "so the gap is not only the code's"
            if cap_a != cap_b and None not in (cap_a, cap_b) else None)
    if not result.tasks:
        return "\n".join(filter(None, [
            f"{name_a} and {name_b} share no scored task", changed, efforts,
            caps]))
    sign = "+" if result.delta >= 0 else ""
    lines = [f"{name_b} vs {name_a} on {result.tasks} shared tasks: "
             f"{_pct(result.mean_b)} vs {_pct(result.mean_a)} "
             f"({sign}{100 * result.delta:.1f} points)"]
    if result.interval:
        lines.append(_bounds(result.interval))
    lines.append(f"  tasks better in {name_b}: {len(result.wins_b)}, "
                 f"in {name_a}: {len(result.wins_a)}, same: {result.ties}")
    if result.tests_tasks:
        gap = 100 * (result.tests_b - result.tests_a)
        lines.append(f"  tests passed on the {result.tests_tasks} tasks both "
                     f"reported: {_pct(result.tests_b)} vs "
                     f"{_pct(result.tests_a)} ({gap:+.1f} points)")
        if result.tests_interval:
            lines.append(_bounds(result.tests_interval))
    else:
        lines.append("  tests passed: no shared task reported tests in both")
    for label, tasks in ((name_a, result.only_a), (name_b, result.only_b)):
        if tasks:
            lines.append(f"  scored only in {label}: {', '.join(tasks)}")
    if changed:
        lines.append(changed)
    if efforts:
        lines.append(efforts)
    if caps:
        lines.append(caps)
    return "\n".join(lines)
