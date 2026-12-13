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

WHAT A RUN WAS. `run` saves the effort and the tasks it left out for
needing a GPU in RECORD beside Harbor's results. The summary names both,
and a comparison of two runs at different efforts says so, because a gap
between them is then not only the code's.
"""

from __future__ import annotations

import json
import random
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


def _changed(a: Summary, b: Summary, task: str) -> bool:
    """Whether the two runs scored different content under one task name.

    A run that recorded no checksum for the task (an older Harbor, or a
    hand-made result) cannot show a change, so it is paired as before."""
    left, right = a.checksums.get(task), b.checksums.get(task)
    return bool(left and right and left != right)


def compare(a: Summary, b: Summary, *, resamples: int = 10000,
            seed: int = 0) -> Comparison:
    """Run b against run a (the baseline), paired by task."""
    both = sorted(set(a.tasks) & set(b.tasks))
    changed = [task for task in both if _changed(a, b, task)]
    shared = [task for task in both if task not in changed]
    diffs = [b.tasks[task] - a.tasks[task] for task in shared]
    interval = None
    if len(diffs) >= 2:
        # Not for security: a seeded generator so the same two runs always
        # give the same interval.
        rng = random.Random(seed)  # nosec B311
        n = len(diffs)
        means = sorted(statistics.fmean(rng.choices(diffs, k=n))
                       for _ in range(resamples))
        interval = (means[int(0.025 * resamples)],
                    means[int(0.975 * resamples) - 1])
    return Comparison(
        tasks=len(shared),
        mean_a=statistics.fmean(a.tasks[t] for t in shared) if shared else None,
        mean_b=statistics.fmean(b.tasks[t] for t in shared) if shared else None,
        delta=statistics.fmean(diffs) if diffs else None,
        interval=interval,
        wins_a=[t for t, d in zip(shared, diffs) if d < 0],
        wins_b=[t for t, d in zip(shared, diffs) if d > 0],
        ties=sum(d == 0 for d in diffs),
        only_a=sorted(set(a.tasks) - set(b.tasks)),
        only_b=sorted(set(b.tasks) - set(a.tasks)),
        changed=changed,
        efforts=(a.effort, b.effort),
        step_caps=(a.step_cap, b.step_cap),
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
    return "\n".join(lines)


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
        low, high = result.interval
        lines.append(f"  95% paired bootstrap interval: {100 * low:+.1f} "
                     f"to {100 * high:+.1f} points"
                     + ("" if low > 0 or high < 0
                        else " (includes no difference)"))
    lines.append(f"  tasks better in {name_b}: {len(result.wins_b)}, "
                 f"in {name_a}: {len(result.wins_a)}, same: {result.ties}")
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
