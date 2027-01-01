"""How each research setup has done on this machine (ROADMAP_v3 §116, QA2).

The researcher asked which models suit the harness, from a list of about
forty. The proposal answered with a table built from measured runs only,
"no entry from anecdote". A table committed to the repository would name
providers and models in a tracked file, which the project does not do, so
the table is built where the runs are: from this machine's run store, on
request, by `--model-table` and `/research --models`. Nothing is sent and
nothing is written.

ONE ROW IS ONE RUN SETUP (the owner's choice): the main model and effort a
run started with, plus the critic when it is a different model and the
Pass 1 ensemble when there is one. Every figure is a whole-run figure for
that setup, so nothing is divided between the models of one run.

LEFT OUT, AND COUNTED (the owner's choice). A run whose attempts used
different setups -- resumed on another model or effort -- is in no row,
because its totals are stored for the whole run and cannot be split by
attempt. Neither is a run saved before runs recorded their settings (§115,
ME1), a run still marked running, nor a scout run waiting to be resumed.
A line under the table says how many of each.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field

from core import usage_view
from core.reasoning import pipeline_storage, second_passes, trial_arms
from core.reasoning.json_retry import CORRECTIVE_TAIL

#: How an effort of `auto`, which sends no level, is shown: the level that
#: ran was the provider's own default, which the harness never sees.
AUTO_EFFORT = "auto (no level sent)"


@dataclass(frozen=True)
class Setup:
    """What a run was started with, as far as choosing a model goes."""

    provider: str
    model: str
    effort: str | None
    critic: tuple | None = None
    ensemble: tuple = ()

    def lines(self) -> list[str]:
        effort = (AUTO_EFFORT if self.effort in (None, "", "auto")
                  else self.effort)
        lines = [f"{_label(self.provider, self.model)}, effort {effort}"]
        if self.critic is not None:
            lines.append(f"  critic: {_label(*self.critic)}")
        if self.ensemble:
            lines.append("  ensemble: " + "; ".join(
                _label(*member) for member in self.ensemble))
        return lines


@dataclass
class _Row:
    runs: int = 0
    completed: int = 0
    stopped: Counter = field(default_factory=Counter)
    corrections: int = 0
    with_totals: int = 0
    calls: int = 0
    tokens: dict = field(default_factory=lambda: {"input_tokens": 0,
                                                  "output_tokens": 0})
    reported: dict = field(default_factory=lambda: {"input_tokens": 0,
                                                    "output_tokens": 0})
    effort_adjusted: int = 0


def _label(provider, model) -> str:
    return f"{provider or ''} {model or ''}".strip() or "model not named"


def _pair(entry) -> tuple:
    entry = entry if isinstance(entry, dict) else {}
    return (entry.get("provider"), entry.get("model"))


def setup_of(attempt) -> Setup | None:
    """The setup one recorded attempt names, or None for one that names no
    main model."""
    models = ((attempt or {}).get("settings") or {}).get("models")
    if not isinstance(models, dict) or not isinstance(models.get("primary"), dict):
        return None
    primary = models["primary"]
    main = _pair(primary)
    critic = _pair(models.get("critic"))
    ensemble = tuple(_pair(member) for member in models.get("ensemble") or ()
                     if isinstance(member, dict))
    return Setup(main[0], main[1], primary.get("effort"),
                 critic=None if critic in (main, (None, None)) else critic,
                 ensemble=ensemble)


def corrections(trace) -> int:
    """How many correctives a run's trace records: one line each."""
    return sum(1 for line in trace or ()
               if isinstance(line, str) and line.rstrip().endswith(CORRECTIVE_TAIL))


def stopped_where(resume) -> str:
    """Where a failed run stopped, read off its last resume point: the stage
    it last completed, rounds folded together so a row can count them."""
    stage = (resume or {}).get("stage") if isinstance(resume, dict) else None
    return f"after {stage}" if stage else "in Pass 0"


def _plural(count: int, word: str) -> str:
    return f"{count:,} {word}{'' if count == 1 else 's'}"


def _add_totals(row: _Row, usage) -> None:
    if not usage_view.readable(usage):
        return
    calls, _seconds, blocks = usage_view.run_totals(usage)
    row.with_totals += 1
    row.calls += calls
    for _key, tally in blocks:
        for name in row.tokens:
            seen = tally.reported.get(name, 0)
            if seen:
                row.tokens[name] += tally.totals.get(name, 0)
                row.reported[name] += seen


def _token_clause(row: _Row) -> str:
    if not row.with_totals:
        return "Tokens a run: not recorded"
    parts = []
    for name, word in (("input_tokens", "in"), ("output_tokens", "out")):
        if not row.reported[name]:
            parts.append(f"{word} not reported")
            continue
        text = f"{round(row.tokens[name] / row.with_totals):,} {word}"
        if row.reported[name] < row.calls:
            text += (f" (reported on {row.reported[name]:,} of "
                     f"{row.calls:,} calls)")
        parts.append(text)
    clause = "Tokens a run: " + ", ".join(parts)
    if row.with_totals < row.runs:
        clause += (f", from {row.with_totals:,} of {row.runs:,} runs; the "
                   f"rest recorded no totals")
    return clause


def _row_lines(setup: Setup, row: _Row) -> list[str]:
    lines = setup.lines()
    stopped = sum(row.stopped.values())
    text = f"  {_plural(row.runs, 'run')}: {row.completed:,} completed"
    if stopped:
        where = ", ".join(f"{place}: {count:,}" for place, count
                          in sorted(row.stopped.items(),
                                    key=lambda item: (-item[1], item[0])))
        text += f", {stopped:,} stopped ({where})"
    lines.append(text)
    lines.append(f"  JSON corrections: {row.corrections / row.runs:.1f} a run "
                 f"({row.corrections:,} in all)")
    lines.append("  " + _token_clause(row))
    if row.effort_adjusted:
        lines.append(f"  The provider adjusted the effort in "
                     f"{_plural(row.effort_adjusted, 'run')}; "
                     f"--research-settings <run-id> shows how.")
    return lines


def table(runs=None) -> str:
    """The model table, from `runs` (the stored runs when None)."""
    runs = pipeline_storage.runs_for_model_table() if runs is None else runs
    rows: dict[Setup, _Row] = {}
    left = Counter()
    for run in runs:
        status = run.get("status")
        if status == pipeline_storage.SCOUTED:
            left["scout"] += 1
            continue
        if status not in ("complete", "failed"):
            left["unfinished"] += 1
            continue
        history = run.get("settings_history") or []
        if trial_arms.study_arm(history) is not None:
            # ROADMAP_v3 §115 (ME8, ME10): the pipeline with a pass removed,
            # or a change on trial, is not how that setup runs.
            left["study_arm"] += 1
            continue
        setups = {setup_of(attempt) for attempt in history}
        if not history or None in setups:
            left["unrecorded"] += 1
            continue
        if len(setups) != 1:
            left["changed"] += 1
            continue
        if any(map(second_passes.switched, history)):
            # ROADMAP_v4 §180 (FB8): two models' figures in one run.
            left["switched"] += 1
            continue
        row = rows.setdefault(setups.pop(), _Row())
        row.runs += 1
        if status == "complete":
            row.completed += 1
        else:
            row.stopped[stopped_where(run.get("resume"))] += 1
        row.corrections += corrections(run.get("trace"))
        _add_totals(row, run.get("usage"))
        if any(isinstance(item, dict) and item.get("setting") == "effort"
               for attempt in history for item in attempt.get("adjustments") or ()):
            row.effort_adjusted += 1

    lines = [("Research runs by setup, from this machine's run store. "
              "Nothing was sent."),
             ("Each row is the setup a run started with; every figure is a "
              "whole-run figure.")]
    if not rows:
        lines.append("No stored run can be placed under a setup yet.")
    for setup, row in sorted(rows.items(),
                             key=lambda item: (-item[1].runs,
                                               item[0].lines()[0])):
        lines.append("")
        lines.extend(_row_lines(setup, row))
    reasons = [
        (left["unrecorded"], "saved before runs recorded their settings"),
        (left["changed"], "resumed on a different setup, whose totals cannot "
                          "be split"),
        (left["switched"], "answered in part by the second model"),
        (left["unfinished"], "still marked running: in progress, or ended "
                             "without recording how"),
        (left["scout"], "scouted and waiting to be resumed"),
        (left["study_arm"], "made by a study with one pass removed or one "
                            "change added"),
    ]
    named = [f"{_plural(count, 'run')} {why}" for count, why in reasons if count]
    if named:
        lines.append("")
        lines.append("Left out: " + "; ".join(named) + ".")
    return "\n".join(lines)
