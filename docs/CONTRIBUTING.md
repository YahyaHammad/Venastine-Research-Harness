# Contributing to Venastine Research Harness

Thanks for considering a contribution. This file makes the inbound license explicit so no one has to guess.

## License of contributions

This project is licensed under the **Apache License 2.0** — see [LICENSE](../LICENSE) (Copyright 2026 Yahya Hammad).

By submitting a pull request, issue, or patch you agree that your contribution will be licensed under the same Apache-2.0 terms, per Apache-2.0 §5:

> Unless you explicitly state otherwise, any Contribution intentionally submitted for inclusion in the Work by you to the Licensor shall be under the terms of the Apache-2.0 License, without additional terms.

If you do *not* want this, mark your communication conspicuously as `Not a Contribution`.

### Developer Certificate of Origin (DCO)

Please sign off your commits with `Signed-off-by`:

```
Signed-off-by: Your Name <your.email@example.com>
```

Add it with `git commit -s -m "…"`. It certifies the [DCO 1.1](https://developercertificate.org/):

> You have the right to submit the contribution under Apache-2.0 and it is your original work or you have permission to submit it.

No CLA to sign, and **no CI check** — CI runs the test suite and nothing else, and the repository's own history predates this file, so sign-off is requested rather than enforced. It is the Apache-2.0 §5 paragraph above that actually establishes the inbound license; the DCO trailer is a clearer per-commit record of the same thing, and a PR without one will not be rejected over it.

## How to contribute

1. **Fork and branch** from `main`.
2. **Setup (Python 3.11+):**
   ```bash
   pip install -r requirements.txt       # runs the harness
   pip install -r requirements-test.txt  # and runs the suite (S18-07)
   cp providers.json.example providers.json  # stays empty for tests
   python -m pytest -q   # runs all tests, fully offline, uses no API keys
   ```
   * **Two files since batch 136.** The suite's packages used to be in
     `requirements.txt`, which `pyproject.toml` reads for its dependency
     list — so `pip install venastine-research-harness` resolved pytest and
     its scheduler, and the npm launcher installed them into every end
     user's venv. `pytest.ini` carries `-n auto`, so without
     `requirements-test.txt` the suite fails at argument parsing rather
     than running serially, which is the intended trade.
   * `providers.json` is gitignored — the suite fakes SDKs via `conftest.py`, but needs the file to exist.
   * Optional extras: `pip install -e ".[documents]"` (markitdown) or `pip install -e ".[pdf]"`.
3. **Make your change** — keep it focused. Read `AGENTS.md` then `ARCHITECTURE.md` plus other relevant markdown project docs before touching any code.
4. **Test:** `python -m pytest -q` must stay green. Add a test if you fix a bug; note the breaking-change table in `tests/BREAKING_CHANGES.md` if you touch a pinned behavior.
5. **Update Project Docs:** if everything works and the tests run green and you have completed the set of changes you want in the code, update the project docs — see the table below for what lives where.
6. **Add your devlog entry:** one small file, `docs/devlog/<your GitHub username>/<short-name>.md`, saying what you decided and why. See [The devlog entry](#the-devlog-entry); it takes a minute.
7. **Commit with sign-off:** `git commit -s -m "area: what changed"`
8. **Open a PR** against `main` — describe *what* and *why*, not just *how*. Link any issue.

## The devlog entry

Every pull request opened after #394 adds one file, whatever its size: `docs/devlog/<username>/<short-name>.md`. The
code shows what changed. The entry says why, which nobody can work out later, and nobody has to judge whether a change
is big enough to need one.

* **`<username>` is your GitHub username, spelled as GitHub spells it.** Not your first name: two people can share one,
  and it leads nobody back to you. It is the account that opens the pull request, because that person answers for the
  change, whichever tools or agents wrote it. An agent has no folder of its own.
* **`<short-name>`** is a few words on the change, such as `page-dates`. Your branch's name will do.

Copy this and fill it in. A sentence or two for each is plenty:

```markdown
# What this pull request does, in a few words

**Decided:** <!-- what you chose, and why -->

**Rejected:** <!-- what else you considered, and why not. "Only one sensible way" is a full answer -->
```

**Nothing to decide?** Many good first issues say exactly what to change. Then one line under the title is the whole
entry: `**No decisions:** the issue said exactly what to change.`

A longer entry is welcome where there is more to say: what was measured, what was found on the way, what was left out.
Name an entry by its path when you refer to it, such as `docs/devlog/YahyaHammad/devlog-per-pr.md`. New entries have no
batch number.

A comment from `github-actions` tells you when an entry looks missing, sits in another folder or looks too thin. It never
blocks a merge, it can be wrong, and it updates when you push. Two kinds of pull request need no entry: Dependabot's,
because it decides nothing and cannot write one, and one that changes only a plugin, because it does not change the
harness. A plugin can keep a record of its own, in a `DEVLOG.md` in its folder (`docs/PLUGINS.md`).

## Changing what a research run sends, or how it scores

A change to a score, a pass, a prompt or the wording a model sees needs more than a green suite: it needs a
comparison, a sweep or a study behind it, or the maintainer's exception (ROADMAP_v3 §115, ME4). The suite tells you
when you have made one. `test_a_default_run_is_what_was_recorded` works out what a default run sends and how it
scores, and names each part that is not what the record has. If you did not mean to move it, that is a bug it found.

If you did mean to:

1. **Write what you expect**, in `docs/changes/<slug>.jsonl`. One line, one JSON object:

   ```json
   {"event": "predicted", "date": "2026-12-24", "change": "Pass 1 is told to ...", "refs": ["ROADMAP_v3 §116"], "alters": ["prompt"], "prediction": "Fewer sources left half read", "measure": "The with-whole-sources arm of a study"}
   ```

   `alters` lists every kind the change moves: `score`, `pass`, `prompt`, `wording`.
2. **Add what was measured**, a line each time. `kind` is `comparison` (`--compare-runs`), `sweep`
   (`--sweep-constants`), `study` (`--study`, see [STUDIES.md](./STUDIES.md)) or `other`. `models` is how many it ran
   on: do not name a provider or a model. A study also says who graded it, `graded_by`: `person`, `model`, or `both`
   when a person graded a sample of what a model did.

   ```json
   {"event": "measured", "date": "2026-12-28", "kind": "study", "what": "12 questions, the arm beside the pipeline", "models": 1, "graded_by": "both", "result": "Graded no worse on any question, and correct on two more"}
   ```
3. **Record what moved:**

   ```
   python scripts/change_ledger.py ship <slug> --behind study --reason "what it showed"
   ```

   **A study only a model graded is not enough** to ship behind: a person must have graded at least a sample
   (`--study packet <case-file> --sample N`; ROADMAP_v3 §115, ME22).

   `--behind exception` is for a change nothing measured, such as a misspelt word. The maintainer gives an exception,
   so ask in the pull request. Do not edit a recorded value by hand.

`python scripts/change_ledger.py list` shows where each change stands and what rests on an exception. If a change is
taken out again, `revert <slug> --reason "why"` closes its file. Lines are added and never edited.

A setting that ships off changes no default run, so it needs none of this until it is turned on for everyone.

## Ways to contribute

Three kinds of contribution help the project most, and the first is open now.

### Run a study in your field

The most useful thing a researcher can give the project is evidence: does the
pipeline beat one agent given the same model, tools and token budget on
questions from your own field? A study measures exactly that, and
[STUDIES.md](./STUDIES.md) is the full guide.

1. **Write a case file** of questions you could grade yourself, each with the
   `criteria` a referee in your field would look for. Copy
   [study-example.yaml](./study-example.yaml) and keep the file outside the
   harness's folder.
2. **Mark some cases `held_out: true`** before anything runs. They stay out
   of packets and results until you pass `--held-out`, and the study records
   each time you do, so keep them for the end.
3. **Run it** with `venastine --study run my-cases.yaml`, then write a grading
   packet with `--study packet`, grade it blind, and read the grades back with
   `--study grades`. A model you name can grade the answers beside you, with
   `--study judge`. Choose questions whose answers came out after the
   model's training, or the study measures its memory rather than its
   research.
4. **Share what you found** by starting a thread in the repository's
   [Discussions](https://github.com/YahyaHammad/Venastine-Research-Harness/discussions).
   Say which model and effort the runs used, give the report from
   `--study results`, and include the case file if you are happy for others
   to rerun it. Leave out each run's `sources/` and `supplied/` folders,
   which hold other people's text (see *Source use and publishing* in the
   README). If you also post about it on LinkedIn, tag
   [Venastine Research](https://www.linkedin.com/company/venastine-research)
   or [Yahya Hammad](https://www.linkedin.com/in/yahya-a-hammad/).

A result where the pipeline lost is as useful as one where it won, and the
project wants both.

### Add a benchmark adapter (coming)

A benchmark runner, for comparing the pipeline on public benchmarks, is being
designed. Once it lands, this section will say how to add an adapter for
another benchmark.

### Add a research suite (coming)

Research suites, packs of agents, skills and tools for one discipline, are
planned as plug-ins. They need a written plug-in specification first, and
this section will link it once it exists. Until then, a skill or an agent for
your field can be written today: see *Agents and skills* in the README.

## Reporting a vulnerability

**Do not open a public issue for a security vulnerability.** Public issues notify watchers, get indexed, and can be exploited before a fix ships. This line is intentionally redundant with `SECURITY.md` — redundancy here is the point.

Instead: email the maintainer at the contact in `SECURITY.md`, or use GitHub's *Report a vulnerability* button on the Security tab where it is enabled. Include: affected file(s) and line(s), the concrete trigger (not just "could be a problem"), and whether you can reproduce it offline. You will get an acknowledgment within **2 business days** and an initial assessment within **7 days**; a fix will ship before public disclosure. `SECURITY.md` carries the full timeline, scope and disclosure policy — those numbers live there, and this paragraph only points at them.

## Proposing a large or design change

For anything that adds a new `§` / `D-number`, changes a file-level contract in `ARCHITECTURE.md`, or touches `core/loop.py` / `core/client.py` / `tools/registry.py` / `security/` boundaries: **open an issue first and get a go-ahead before writing code.**

Small bugfixes and doc typos do not need this — just open the PR. Large/design PRs without a prior issue will be asked to split or re-scope, not because the work is unwelcome but because the decision record (`ROADMAP.md`/`ROADMAP_v2.md`/`ROADMAP_v3.md` D-numbers) is append-only and a deviation needs to be recorded as an explicit owner decision in its devlog entry.

## Issue format — how we file and triage (reproducible)

Standardized titles and bodies are not bureaucracy — they are what let a maintainer triage 100+ audit findings without re-reading the code each time. Follow the pattern the repo already uses (see any closed severity-tagged issue, e.g. `#157`, `#133`, `#4`). `.github/ISSUE_TEMPLATE/` encodes this as a form, so opening an issue on GitHub gives you the shape below pre-filled:

**Title — one line, machine-sortable:**

```
[S<severity>][<area>] concise imperative summary
```

* **Severity** `S1` critical / `S2` high / `S3` medium / `S4` low — the audit-severity namespace, defined by the `#15` tracker. Use the lowest that still describes the impact.
  * ⚠️ `S1`–`S4` is also the id range of a *design-decision* family in `ROADMAP_v2.md` (from the §14–§18 review). They are unrelated. `AGENTS.md`'s namespace table is the arbiter; outside an issue title, always write "severity `S1`" so the reference cannot resolve to the wrong record.
* `<area>` is one of: `security`, `correctness`, `coherence`, `test-quality`, `docs-drift`, `performance`, `ux`, `stability` — pick the closest; don't invent a new one without discussion.
  * Older issues carry an `[S0]` severity and a `complexity` area. Both predate the issue forms (2026-08-27), which are the arbiter: file those as `S1` and `coherence`. `tests/test_docs_consistency.py` holds the form's two lists to the two above.
* Other title shapes in use (don't mix with `S`):
  * `[tracker] <what it indexes> (read this first)` — an index over a set of findings: `#15` (Audit Pass 1) and `#262` (the review marathon's deferred findings), each closed once every finding it lists was
  * `[unit X<n>] <area> — description` — per-unit reviews (`#134`, `#142`), e.g. `[unit X5] Decision coherence`
  * `[enhancement]` / `[docs]` — non-audit polish, no severity

Example: `[S1][security] shell auto-approval is unbounded: inert commands run on the host with unrestricted arguments`

**Labels — set one, at triage.** The *Audit finding* form sets none, on purpose: which of the three below fits depends on the finding, and a form cannot tell. The *Documentation* and *Enhancement* forms each set their own.

* `bug` — an `S1`/`S2` finding, or any severity where behavior is outright wrong today
* `enhancement` — `S3`/`S4` polish, coherence and performance work where nothing misbehaves yet. Most findings have sat here, including `[S3][coherence]` and `[S3][correctness]` ones — see `#12`, `#9`, `#6`
* `documentation` — drift between code and `README`/`ARCHITECTURE`/`ROADMAP`/`AGENTS`, plus the trackers themselves (`#15`, `#262`)

**Body — four sections in this order (copy-paste this template):**

```markdown
Found during #<context> / Unit <n> (<files:lines>).

## What happens

Concrete trigger, not "could be a problem". Show the exact call, file:line, and the file-system / network / model state that reaches it. Include a minimal code block or table of inputs → outputs if it helps.

## Why it's wrong / Severity

Which invariant it breaks (`D14 forbids widening`, a layer boundary from `AGENTS.md` § *The layers…*, etc.) and the real harm. State the severity (`S1`–`S4`) and why. Cite `file:line` for code — that convention is exact and expected in an issue body.

## Suggested shape (not a patch)

Describe the fix in words — the data shape or boundary that would close it structurally, not a diff. Name the files that would change and what a test would assert. If you have a sketch, keep it small.

## Not doing

What is explicitly out of scope for this issue, so a reviewer knows you considered it.

---
*Teams: add footer* `Found while checking … Measured against <commit> on <branch>.` *so a later reader knows what was in force.*
```

What makes this reproducible:
* Title sorts by severity then area, so `gh issue list --search "label:bug"` and `S1` are the triage.
* Body always starts with *trigger* then *invariant* — no issue is filed with "this could be a problem" and no scenario.
* `Suggested shape` is words, not a PR, so a reviewer can accept the shape without bikeshedding the diff.
* `Not doing` prevents scope creep between audit and fix batches.

If you are unsure about severity or area, file it as `S3`/`coherence` and the maintainer will relabel — don't block on taxonomy.

## Project documentation — what lives where

Each row gives the path (batch 89 moved the reference record into `docs/`; `README.md`, `AGENTS.md`, `CONFIG_ARCHITECTURE.md`, `LICENSE` and `NOTICE` stayed at the root, for the reasons `AGENTS.md` § *Documentation map* records). Update the row that matches what you changed — don't duplicate the same fact in two places (`AGENTS.md`: "one copy, several filenames").

> This table cites **section headings**, not line numbers, so it survives edits to the files it points at. The `file:line` convention used everywhere else in the repo is deliberate and stays — it just doesn't belong in a table that outlives every one of those lines.

| Document | What it is for | Where to find instructions for updating it |
|---|---|---|
| **`README.md`** | User-facing overview: setup, running, research pipeline, security model, TUI/CLI reference, config tables. Also the entry point to the policy docs below — it links `SECURITY`, `CONTRIBUTING`, `CODE_OF_CONDUCT`, `PRIVACY` and `THIRD_PARTY_NOTICES` | Update when user-visible behavior, flags, or defaults change. Keep § *CLI flag reference* and § *The TUI* in sync with `main.py`/`tui/commands.py`, and § *Status*'s link to `docs/STATUS.md`. No separate guide — the file is the guide. |
| **`docs/STATUS.md`** | What is built, what is left, and where the audits stand (README's § *Status* until it moved here) | Update when a ROADMAP_v3 section is built or added, or a `TECHNICAL_DEBT.md` item opens or closes; `tests/test_docs_consistency.py` fails until it says the same as the roadmap's index and the register's headings. |
| **`docs/README.md`** | An index of `docs/`, sorted by reader | Add a line when you add a document to `docs/`, under the reader it is for. |
| **`AGENTS.md`** | **Single source of truth** for agent context. `CLAUDE.md`/`QWEN.md` are verbatim pointers to it | `AGENTS.md` § *Documentation map* + per-section invariants. Change here only when a new invariant or command is added — keep it DRY; do not copy `ARCHITECTURE.md` prose. |
| **`docs/ARCHITECTURE.md`** | File-by-file contracts: what each module owns / does not own, known gotchas | `ARCHITECTURE.md`'s file tree + `AGENTS.md` § *The layers, and the boundaries that matter*. Update the owning-file table when you add/move a module; add a gotcha entry when you fix a subtle bug. |
| **`CONFIG_ARCHITECTURE.md`** | Why every value in `config.yaml` is the value it is: `config.py`'s rationale from before the values moved into YAML, keyed by the YAML's own names | Read the entry for a key before changing it. **Hand-maintained** — it was produced once by a migration script that was not kept, so nothing regenerates it. Add an entry when you add a `config.yaml` key, and mark any departure from the carried-over prose the way batch 83 did, so a diff against the pre-migration `config.py` still checks out. |
| **`docs/ROADMAP.md` (§1–§12) / `docs/ROADMAP_v2.md` (§13–§48) / `docs/ROADMAP_v3.md` (§49–)** | Locked design decisions (D1–D31, the §14–§18 review's S1–S4, R1–R16, K1–K7, …) + section specs | These are **append-only specs, not living docs** — never edit a built section's decision record; add a new `§` or record the deviation in the devlog entry instead. Section + D-numbers are stable — see `AGENTS.md` § *Documentation map* and its namespace table. |
| **`docs/devlog/<username>/`** | Why each change was made: what was decided, what was rejected, and any deviation from the roadmaps. One file per pull request, in the folder of whoever opened it | § *The devlog entry* above. Add a file; do not edit an earlier one, which says what was true then. Every deviation from a locked decision was an explicit owner decision — record it. `scripts/devlog_comment.py` repeats the template, and a test holds the two together. |
| **`docs/DEVLOG.md`** | The same record up to pull request #394, in one file, with numbered batches. "DEVLOG batch N" anywhere in the repository means an entry here | **Closed.** Only a pull request opened before #395 still adds to it. |
| **`docs/TECHNICAL_DEBT.md`** | Open debt items from reviews, with what was fixed vs. left by design | The theme list at the top of the file. Add a theme only after a review surfaces it; mark fixes with `RESOLVED (batch N, #issue)` and keep the original text. |
| **`tests/BREAKING_CHANGES.md`** | What breaks each test, the symptom, and the fix — the revert-check oracle | The three-column *Change* / *Test* / *Fix* table at the top of the file. Add a row when you pin a new behavior with a test. Tests read this, not the reverse. |
| **`docs/CONTRIBUTING.md`** *(this file)* | Inbound license (Apache-2.0 + DCO) + contributor workflow, issue/PR format | This file. Keep the license block verbatim; update the *How to contribute* steps only when `AGENTS.md` § *Commands* changes. Keep § *Issue format* in sync with `.github/ISSUE_TEMPLATE/`. The table you are reading is the update guide for the other docs. |
| **`docs/CODE_OF_CONDUCT.md`** | Community behavior (Contributor Covenant 3.0, CC BY-SA 4.0 since batch 308) | Covenant text verbatim. Only the reporting channel under `## Reporting an Issue` and the sentence above the enforcement ladder are ours. Change anything else only by listing it in the file's *Changes from the original* paragraph, which CC BY-SA 4.0 requires; the file stays CC BY-SA 4.0 whatever is changed. |
| **`docs/PRIVACY.md`** | What is stored locally (`app.db`, `logs/`, `output/`) vs. what leaves (`providers.json` → LLM, `fetch_url`/`web_search`/MCP) and how to delete | Update when storage paths (`APP_DB_PATH`, `AGENT_OUTPUT_DIR`, `AGENT_LOG_FILE`) or external-call surfaces change. Keep the deletion commands (`rm app.db`, `--forget <id>`) executable. |
| **`docs/THIRD_PARTY_NOTICES.md`** | Dependency license assessment (declared direct deps; all permissive, Apache-2.0 compatible), plus § *Non-code third-party material* — the third-party **text** the repo reproduces | Regenerate the dependency tables via `pip-licenses --format markdown --with-urls` or edit them by hand. Update the version column when you pin/bump a dep in `requirements.txt`, `requirements-test.txt`, `pyproject.toml`, `deploy/hosted/requirements.txt` or a workflow's tool pin; `tests/test_dependency_notices.py` fails until the row says the same, and fails too when an installed package's declared license no longer matches its row (batch 308). Add a row to § *Non-code third-party material* if you ever copy in prose, a template, an asset or a snippet you did not write — and never assert a licence identifier you have not verified at the source. |
| **`LICENSE`** | Apache License 2.0 + copyright line | Only edit `Copyright 2026 Yahya Hammad` line. Never replace the Apache text. Change requires a major version decision. Travels with `NOTICE` — change the copyright in one and you change it in both. |
| **`NOTICE`** | Apache-style notice: project, copyright, licence pointer, and a line delegating dependency detail to `THIRD_PARTY_NOTICES.md` | **Keep it minimal.** It is voluntary (Apache-2.0 §4(d) obliges propagating a NOTICE you *received*, not authoring one), and everyone who redistributes this project must carry its contents forward — so anything added here is added to their burden too. Dependency and attribution detail belongs in `THIRD_PARTY_NOTICES.md`, not here. If you add a file, add it to `license-files` in `pyproject.toml` or it ships in no sdist or wheel. |
| **`.github/workflows/tests.yml`** | CI: `uv pip install` (ROADMAP_v3 §93) + `cp providers.json.example providers.json` + `python -m pytest -q` | `AGENTS.md` § *Commands* is the source; keep the workflow's steps in sync (Python 3.11 pin, the same two requirement files; uv at the repo's one pin, which a docs-consistency test holds). See the fresh-clone note in that same section. |
| **`.github/ISSUE_TEMPLATE/`, `.github/PULL_REQUEST_TEMPLATE.md`** | The issue and PR forms that encode § *Issue format* below — severity/area dropdowns, the four required body sections, and the security-report contact link | § *Issue format* in this file is the prose source; the templates are its machine-readable copy. Change both together, or the taxonomy drifts. A malformed `.yml` silently disables its form — check *New issue* renders after editing. |
| **`pyproject.toml` / `requirements.txt`** | Project metadata + single dependency list (D22) | `dynamic = ["dependencies"]` reads `requirements.txt` — edit only `requirements.txt` for deps. Edit `pyproject.toml`'s `[project]` block for `license`/`authors`/`classifiers`/`[project.urls]`. Bumping `version` here means bumping it in `package.json` too — the suite fails if they disagree. |
| **`package.json` / `bin/venastine.mjs`** | The npm channel: manifest + the Node launcher that finds Python, builds the dependency environment on first run with consent, and hands off to `main.py` | **`files` is an allowlist, and it is the third copy of "keep local secrets out of a distribution"** (`.gitignore` → `git push`, `.gitattributes export-ignore` → `git archive`, this → npm). Add a new runtime directory here or it ships in no tarball; never add `tests/`, `providers.json`, `.env`, `*.db`, `logs/` or `output/`. **Never vendor wheels** — the package is first-party source with zero npm dependencies, which is what keeps `THIRD_PARTY_NOTICES.md`'s claim true; bundling `openai`, `google-genai` or `pytest-asyncio` would trigger Apache-2.0 §4(d). `LICENSE` and `NOTICE` must stay listed: publishing *is* distribution under §4, and npm auto-includes the first and not the second. The launcher must never set `PYTHONPATH` or `AGENT_WORKSPACE` — see `AGENTS.md` § *Distribution*. |
| **`.github/workflows/publish.yml`** | The npm release job — **armed since 2026-09-04; trusted publishing since batch 237** | See `AGENTS.md` § *Distribution* for the state rather than restating it here. What is true now: a pushed `v*` tag triggers the job and means it; `dry_run` governs `workflow_dispatch` only. There is no npm token: npm publishes through OIDC for this workflow file, as configured on npmjs.com, and the one brake is the repository variable `NPM_TRUSTED_PUBLISHING`, which must be `on` (ROADMAP_v3 §91, A89). **Setting that variable is the act that turns the channel on.** An npm version can never be replaced, only deprecated. `scripts/prepublish-check.mjs` is the gate it runs, beside an inlined secret scan (S18-03); edit those rather than loosening the workflow. |
| **`.github/workflows/release.yml`** | The release after a merge (ROADMAP_v3 §91, A86–A88): the next version committed on `main`, the tag and the GitHub release | `scripts/release_after_merge.py` holds every decision and its tests; keep the workflow to running it and pushing. Never check out the pull request's head: `pull_request_target` holds the deploy key. The labels `release:minor`, `release:major` and `release:skip` are the off switch, per pull request. |
| **`.github/workflows/devlog.yml`** | The comment about a missing or thin devlog entry | `scripts/devlog_comment.py` holds what it looks for and says. It runs on `pull_request_target`, with a token that can write to pull requests: never check out, run or quote anything from the pull request, and never widen its permissions. |
| **`prompts/*.md`, `agents/builtin/*.md`, `skills/builtin/**/*.md`** | System prompts, agent definitions, skill bodies (injected via `with_catalogs()`) | `AGENTS.md` § *Documentation map* + `ARCHITECTURE.md`'s file tree. Agent/skill frontmatter is validated by `core/config_loader.py` — keep `name`/`description` ≤300 chars (`config.MAX_CATALOG_TEXT_CHARS`). |

> **Rule of thumb for step 5:** `README.md` for users, `AGENTS.md`/`ARCHITECTURE.md` for contributors, `docs/devlog/` for the *why behind this PR*, `tests/BREAKING_CHANGES.md` for *how to fix the test if this PR is reverted*. If a fact would live in two of them, pick one (`AGENTS.md`: "one copy, several filenames").

## What to expect

* Maintainer **PR** review is single-threaded — response may take a few days. (Security reports run on the faster clock in [SECURITY.md](./SECURITY.md); this line is about pull requests.)
* Small, reviewable PRs merge faster than large ones.
* This project follows the [Code of Conduct](./CODE_OF_CONDUCT.md) in all community spaces.

## Questions

Open an issue at https://github.com/YahyaHammad/Venastine-Research-Harness/issues.

---
*If you need a different inbound license for a specific contribution, state `Not a Contribution` in the PR description and contact the maintainer before submitting.*
