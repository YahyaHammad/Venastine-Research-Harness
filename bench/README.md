# The benchmark runner (`bench/`)

Numbers for harness changes, instead of impressions. `venastine-bench` runs
the harness on open agent benchmarks with [Harbor](https://github.com/laude-institute/harbor)
(Apache-2.0), the framework Terminal-Bench and most agentic benchmarks now
ship in, then scores a run and compares two. The design record is
`docs/ROADMAP_v4.md`, the benchmark runner's section (BR1-BR13).

It is a separate tool beside the harness, not part of it: its own Python
environment (3.12+, which Harbor needs), never in the pip or npm package,
and nothing in the harness knows it exists.

## Installing

The GitHub installers add `venastine-bench` wherever they find Python 3.12
or newer, and warn and skip it where they do not (README, "From GitHub").
`VENASTINE_NO_BENCH=1` or `--no-bench` leaves it out. From a checkout:

```bash
python3.12 -m venv .bench-venv
.bench-venv/bin/pip install -r bench/requirements.txt
.bench-venv/bin/python bench/cli.py suites
```

Runs need Docker: each task runs in its own container.

## Running

```bash
export DEEPSEEK_API_KEY=...        # the model's key, read the way Harbor reads it
venastine-bench run tb41 -m deepseek/deepseek-flash --smoke             # main, first 5 tasks
venastine-bench run tb41 -m deepseek/deepseek-flash --ref my-branch     # a pushed branch
venastine-bench run tb41 -m deepseek/deepseek-flash --effort max        # one effort for every trial
venastine-bench run tb41 -m deepseek/deepseek-flash --arm mini-swe-agent
venastine-bench compare jobs/<main job> jobs/<branch job>
```

**What is tested is a commit on GitHub**: `main` of the project's
repository unless `--ref` names a branch, tag or commit and `--repo` a fork
(`https://github.com/OWNER/NAME`). The runner resolves the ref to one commit
before the run starts and hands every trial that commit, so a branch that
moves mid-run cannot split a run across two builds; the report names the
commit. A local checkout is never read, so push a change to benchmark it.

**The key** comes from the environment and never from an argument. The
adapter passes it into the task container as an environment variable, and
`container_setup.py` writes it to a providers file there, mode 0600; an
`EXIT` trap deletes that file as soon as the trial step ends. Because the
harness runs tools inside the task container as the same container user
while a trial is active, use a dedicated, spend-capped API key for
benchmark runs (especially on web-enabled suites).

**The benchmark posture.** In the task container, and only there, every
file and shell tool is on and nothing asks: a benchmark task has nobody to
answer a prompt. It is ordinary `config.yaml` values written into the copy
of the harness unpacked in that container. The harness has no flag,
variable or setting for it, no settings file can carry it, and the setup
script acts on no folder but `~/.venastine-bench/harness`, so it refuses
your own install, a checkout or a project (`tests/test_bench_posture.py`).

**Effort** is `high` unless `--effort` names another level (`low`,
`medium`, `high`, `xhigh`, `max`, `ultra`, the harness's own). The runner
fixes it for the whole run rather than leaving it to `config.yaml`, so two
runs compare like with like; `--effort auto` sends none and lets the
harness and the provider decide. Both arms get the same level through
Harbor's own `--effort`, and `report` and `compare` show it, with a warning
when two runs used different levels.

**Tasks that need a GPU** are left out unless you pass `--gpu`: the runner
reads each task's `task.toml` before the run, passes Harbor one `-x` per GPU
task, and prints and records the names. `--smoke` takes its first five
tasks from what is left. The run's settings (arm, effort, commit, the tasks
left out) go in `venastine-bench.json` in the job folder.

**A trial gets 2500 steps** unless `--max-iterations` names another
number. The harness's own `config.yaml` stops a turn at 100, which suits a
person at a terminal who can tell it to go on; a benchmark task has nobody
to do that. 2500 lets a long task finish and still ends a loop on a task
that sets no time limit. The run records the cap, and `compare` warns when
two runs had different ones.

**A missing key stops the run before any trial starts**, naming the
variable (`DEEPSEEK_API_KEY` for `deepseek/...`). An endpoint you name with
`--base-url`, such as a local model, may need none.

**Setup gets 30 minutes** per trial, because each container installs uv,
Python and the harness's requirements, and a busy machine running several
trials at once is slower at it than Harbor's 6-minute default allows.

**The reference arm** (`--arm mini-swe-agent`) is Harbor's own agent run
with the same model, so a score has something to stand beside.

**Chat mode only, for now**: each task is one conversation turn of the
harness, headless. Research mode is later work.

Harbor's anonymous usage telemetry is off for these runs unless
`HARBOR_TELEMETRY` is already set.

## Comparing

`compare` pairs the tasks both runs scored, and leaves out, by name, any task
whose checksum changed between them: a comparison is of the harness, not of
two versions of a task. Every suite is pinned by a release tag or a content
digest, never `latest`, so this should not happen within one suite.

## Tests passed

Most suites score a task 1 only when every one of its tests passes, so a run
that passed 59 of 60 tests scores the same 0 as one that passed none. `report`
lists each task's score with the tests it passed beside it, read from the
trial's `verifier/ctrf.json` (the report `pytest --ctrf` writes), and `compare`
gives the gap in tests passed on the tasks both runs reported. A task whose
verifier writes no such file shows "tests not reported". The score stays the
headline: the file is written where the agent worked, so it is a hint about
how close a run came, never a result.

## Suites

`venastine-bench suites` lists them. Task counts and terms were read on
2026-12-12; `bench/venastine_bench/datasets.py` holds the pinned references,
and `tests/test_bench_report.py` checks this table against it.

| Suite | Group | Harbor dataset | Tasks | Terms the publisher states | Needs beyond Docker |
|---|---|---|---|---|---|
| `tb41` | Terminal and software engineering | `terminal-bench/terminal-bench` | 66 | Apache-2.0 | - |
| `tb21` | Terminal and software engineering | `terminal-bench/terminal-bench-2-1` | 89 | Apache-2.0 | - |
| `tb21-hv` | Terminal and software engineering | `hack-verifiable-environments/hv-terminal-bench-2-1` | 89 | Tasks Apache-2.0 (Terminal-Bench 2.1); the variant states none | - |
| `fhe` | Terminal and software engineering | `frontier-harness-eval/frontier-harness-eval` | 62 | Tasks Apache-2.0 (Terminal-Bench); the selection states none | up to 8 hours a task |
| `lhtb` | Terminal and software engineering | `silrlab/long-horizon-terminal-bench-2.0` | 77 | Apache-2.0 | hours a task |
| `deepswe` | Terminal and software engineering | `datacurve/deep-swe-1-1` | 113 | None stated; held out and gated by its publisher | - |
| `swe-verified` | Terminal and software engineering | `swe-bench/swe-bench-verified` | 500 | Harness MIT; tasks under each repository's own license | - |
| `swe-pro` | Terminal and software engineering | `scale-ai/swe-bench-pro` | 731 | Harness MIT; tasks under each repository's own license | - |
| `swe-rebench` | Terminal and software engineering | `swe-rebench/swe-rebench-leaderboard` | 860 | CC-BY-4.0; tasks under each repository's own license | - |
| `harbor-index` | Terminal and software engineering | `harbor-index/harbor-index-1.0` | 82 | None stated; asks that tasks never enter training data | - |
| `tb-science` | Research and science | `terminal-bench-science/terminal-bench-science` | 70 | Apache-2.0; asks that tasks never enter training data | - |
| `scienceagent` | Research and science | `scienceagentbench/scienceagentbench` | 102 | Code MIT; most tasks CC-BY-4.0; asks that the data not be reposted | - |
| `replication` | Research and science | `replicationbench/replicationbench` | 90 | None stated | up to 6 hours a task |
| `mlgym` | Research and science | `meta/mlgym-bench` | 12 | Mostly CC-BY-NC-4.0: non-commercial use only | a GPU for some tasks |
| `bixbench` | Research and science | `futurehouse/bixbench-cli` | 205 | Apache-2.0; asks that tasks never enter training data | - |
| `sldbench` | Research and science | `sldbench/sldbench` | 8 | None stated | - |
| `autoresearch` | Research and science | `bespokelabs/autoresearch-exam` | 29 | Apache-2.0 (the publisher's repository) | a GPU for some tasks |
| `gaia` | Research and science | `gaia/gaia` | 165 | None stated; gated; asks that questions not be reposted where crawlers can read them | the web |
| `deepsearchqa` | Research and science | `kgmon/deepsearchqa` | 900 | Apache-2.0 (Google's DeepSearchQA; the adaptation states none) | the web |

## Datasets

Harbor downloads each suite's tasks at run time; this repository holds none
of them and redistributes none. Each keeps its publisher's terms, summarised
in the table above. Read them before you use a suite, and note three kinds:

- **Non-commercial** (`mlgym`): most of MLGym's tasks are CC-BY-NC-4.0.
- **Never in training data** (`harbor-index`, `tb-science`, `bixbench`): the
  tasks carry a canary string and ask not to be trained on. Do not commit
  task files or trajectories to a repository that may be crawled.
- **Gated or not to be reposted** (`deepswe`, `gaia`, `scienceagent`):
  their publishers ask that the data stay behind their gate. Job folders
  hold task text in the agent's trajectory, so keep them private.

## Tests

- `tests/test_bench_*.py` run in the main suite, Python 3.11, no Harbor.
- `bench/tests` need Harbor: `python -m pytest -c bench/pytest.ini bench/tests`
  on Python 3.12, the `bench` job in `tests.yml`, on every push.
- `bench/e2e/run_e2e.py` runs one real trial in Docker against a fake model
  and checks the reward, the token counts and that the key is written
  nowhere in the job folder. The `bench-e2e` job runs it on pull requests.
