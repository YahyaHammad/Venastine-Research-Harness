# Roadmap v4 — Everything after ROADMAP_v3

**Purpose of this document:** the specification and locked decision record for work begun after
`ROADMAP_v3.md` (owner decision, 2026-12-12: v4 is the record for the 0.4.x line). Section numbers
continue after v3's last section, so a `§N` names one section across every roadmap.

> **Draft on this branch.** Another branch creates this document with its own sections; whichever
> merges first opens it and the other is rebased onto it. The section number below, §167, is the
> owner's (2026-12-15), after §166 for the plugin work; the batch number is set at merge.

---

## Index

- **§167. The benchmark runner** — **(DRAFT, batch set at merge)** (harness changes were judged by
  impression, because nothing ran the harness on an open benchmark and scored it; BR1-BR14)

---

## §167. The benchmark runner

### The problem

A change to the harness's loop, prompts or tools is judged by reading transcripts. Nothing runs the
harness on the open agent benchmarks its peers report, so there is no number to say a change helped,
and no way to say a regression did not happen. The owner asked for a runner that compares harness
changes on Terminal-Bench 4.1, DeepSWE and other open benchmarks, "so that we can base our
conclusions off of numbers rather than just vibes".

### What is built

`bench/` holds a Harbor adapter for the harness (`venastine_bench.agent:Venastine`), the in-container
setup it runs, a scorer and comparer for Harbor job folders, nineteen named suites and a CLI,
`venastine-bench` (`bench/README.md`). The harness gains one thing: `main.py --usage-json PATH`, which
writes the turn's token counts for the adapter to read (`core/usage_export.py`).

### Design Decisions Record — §167 (BR1-BR14)

| id | decision |
|---|---|
| **BR1** | **Harbor and its task format, not a format of our own** (owner decision). Harbor 0.28.0 (Apache-2.0) is what Terminal-Bench 2+ and most agentic benchmarks ship in, so a suite is a registry reference and a result is comparable with others'. The spec's universal harness protocol (UHP) is left out as too experimental to adopt now; the adapter is a `BaseInstalledAgent`, which needs nothing of the harness but its command line |
| **BR2** | **The runner is a separate tool in its own environment, and never part of a package.** Harbor needs Python 3.12+ and the harness supports 3.11, so `bench/requirements.txt` is installed into a venv of its own and `requirements.txt` stays the harness's whole list. pip's wheel and npm's `files` leave `bench/` out. The GitHub installers add it as a step after the harness is installed, never a condition of it: where no 3.12+ is found (this interpreter, versioned names, `py -3.x`, then a Python uv already has, nothing downloaded) or the install fails, they warn and skip. An update reuses the environment while `bench/requirements.txt`'s sha256 is unchanged, because it is several hundred megabytes. `--no-bench` or `VENASTINE_NO_BENCH=1` leaves it out |
| **BR3** | **A run tests a commit pushed to GitHub, resolved once** (owner decision). The repository is `https://github.com/OWNER/NAME` and nothing else, the project's own by default; a local checkout is never read, so a result names a commit anyone can fetch. `run` resolves `--ref` (default `main`) to a commit before Harbor starts and passes the hash to every trial, so a branch that moves mid-run cannot split it. A hash on no branch, such as a pull request's merge commit, is fetched by its hash. `git archive` packs the commit, so no uncommitted edit and no ignored file (`providers.json`, `.env`) can reach a container. A ref and a URL are checked against narrow patterns before git sees them |
| **BR4** | **The benchmark posture exists only in the task container** (owner decision: permissive there, and tested so an agent cannot use it to bypass approval). Every file and shell tool on and nothing asks, as ordinary `config.yaml` values written by `container_setup.py` into the copy unpacked in the container. The harness has no flag, variable or setting for it; every key it sets is one the settings loaders refuse; the script acts only on `~/.venastine-bench/harness`, reached with no link on the way, so it refuses an installed harness (which has a `config.yaml` and no `.git`), this repository, any git checkout and a folder without `config.yaml`, and writes the key file only in `~/.venastine-bench/state`; and no module outside `bench/` names the runner, its key variable or its setup script (`tests/test_bench_posture.py`) |
| **BR5** | **The key travels by environment, never by argument, and is written nowhere but the container's providers file.** The CLI takes no key option. The adapter passes the model's key into the container as `VENASTINE_BENCH_API_KEY`; the setup script writes one provider entry, mode 0600, never through a link. The end-to-end check fails if the key appears anywhere in the job folder |
| **BR6** | **Usage comes from the harness itself** (owner confirmed `--usage-json`). As the run ends, the harness writes the ledger `/usage` shows, the provider's own counts by model, to a new file (O_EXCL, mode 0600) that the adapter reads into Harbor's `AgentContext`. A count no call reported stays absent, never a zero, and nothing is guessed from logs |
| **BR7** | **Suites are pinned, and a comparison leaves out a task that changed.** Every suite is a release tag or a registry content digest, never `latest`, read on 2026-12-12. Each trial records its task's checksum, and `compare` pairs only the tasks both runs scored with the same checksum, naming any it left out. Nineteen suites, terminal and software engineering and research and science, were chosen for fitting what the harness does (owner decision: draft every reasonably aligned one and list them for review); question-answer, multiple-choice, GUI, multi-agent and domain-specific suites are not among them. Each suite's terms are stated beside it, and the tasks are downloaded at run time and never redistributed |
| **BR8** | **A reference arm with the same model** (owner decision). `--arm mini-swe-agent` runs Harbor's own agent, so a score has a baseline that is not the harness |
| **BR9** | **Chat mode first** (owner decision). A trial is one headless conversation turn in the task folder. Research mode, and studies built on runs, are later work |
| **BR10** | **CI runs the unit tests on every push and one real trial on pull requests** (owner decision). The `bench` job runs `bench/tests` on Python 3.12 with Harbor and fails on a skip; the `bench-e2e` job runs `bench/e2e/run_e2e.py`, one Docker trial against a fake model, with the pull request's commit as the ref. Harbor's anonymous telemetry is off for runs unless `HARBOR_TELEMETRY` is set (owner decision) |
| **BR11** | **One effort for a whole run, `high` unless `--effort` says otherwise** (owner decision, after the first smoke run). The level is one of the harness's own (`low` to `ultra`, `config.yaml` `default_effort_levels`) and goes to both arms through Harbor's `--effort`, so a comparison is not swayed by whatever `config.yaml` held; `auto` sends none and leaves the choice to the harness and the provider. The run records its level in `venastine-bench.json` (a job Harbor ran directly falls back to its `config.json`), and `compare` warns when two runs differ. A trial's setup gets 30 minutes, not Harbor's 6 (owner decision: the benchmark machine is otherwise idle) |
| **BR12** | **Tasks that ask for a GPU are left out unless `--gpu`** (owner decision). The runner reads each task's `task.toml` (`[environment] gpus`) before Harbor starts and passes one escaped `-x` per GPU task, so `--smoke` and `-l` count only tasks that can run; the names are printed, recorded and listed by `report`. A suite it cannot read stops the run with a message naming `--gpu`, rather than starting trials that fail in their container |
| **BR13** | **A trial gets 2500 steps unless `--max-iterations` says otherwise** (owner decision, after every trial of the second smoke run stopped at `config.yaml`'s 100). The runner writes the cap into the container's copy of `config.yaml`; the harness's own default and its rule that a cap is a positive whole number are unchanged, so "uncapped" was not an option without changing the harness for the benchmark's sake. 2500 rather than a figure too large to reach, because Harbor lets a task set no time limit, and a stuck loop there would otherwise run on the owner's key. The cap is recorded with the run, and `compare` warns when two runs differ. Task images are left to Harbor to pull (owner decision): the 30-minute setup limit covers a slow pull, and many tasks build their image rather than pull it. Two fixes from the same smoke runs: Harbor's preflight refuses a run whose provider has no key before any trial starts, and `run` packs the tested commit before Harbor starts, so no trial fetches from GitHub while others pull images |
| **BR14** | **The report shows the tests each task passed beside its score** (owner decision, after the third smoke run scored 0 on all five tasks though one failed only its speed test). Rewards on most suites are all or nothing, so a near miss and a blank both read 0 and two harness versions are hard to tell apart on hard tasks. The count is read from the trial's `verifier/ctrf.json` (CTRF, which `pytest --ctrf` writes), only from a regular file that is not a link, in a verifier folder that is not one, and under 16 MiB, and only for trials that scored. The run's rate is the mean of each task's share, and `compare` gives its gap with the same paired bootstrap as the score. It stays a second number: the file is written in the agent's own container, so a test script that stops before rewriting it can leave one the agent wrote. Considered: scoring by tests passed (rejected, it would stop matching the published leaderboards), and parsing each suite's own test output (rejected, one parser per suite, where CTRF is the format Harbor's task template writes) |

### What §167 deliberately does not change

- **The harness's own Python floor.** 3.11 stays supported; only the runner needs 3.12.
- **The harness's approval model.** The posture is configuration in a throwaway container, not a
  mode of the harness.
- **Research mode**, which waits for the chat-mode runner to be used (BR9).
