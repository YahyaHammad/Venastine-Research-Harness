# AGENTS.md

**The agent-context file for this repository.** `CLAUDE.md` and `QWEN.md` are pointers to this
one — there is a single copy of this guidance, and it lives here. `QWEN.md` was once a second
copy, and five of its claims had gone false by the time anyone checked. One copy, several
filenames.

**This file states rules, not their history.** Each rule names the batch or section it came
from; the story of how it was found is that batch's `docs/DEVLOG.md` entry. When you change a
rule, edit the rule here and tell the story there.

## Commands

```bash
# Python 3.11+ (mcp_client/client.py uses asyncio.timeout). pyproject.toml reads its
# dependency list FROM requirements.txt via `dynamic`, so there is one list. markitdown
# and protobuf are in the `documents` extra, not the default install (#144).
pip install -r requirements.txt
# The suite's packages are a separate file (batch 136, S18-07), so an end user's install
# never pulls a test runner. `pip install -e ".[test]"` is the same four packages.
pip install -r requirements-test.txt

python main.py                                    # chat mode, new thread
python main.py --thread <uuid>                    # resume a thread
python main.py --mode research "some query"       # ten-pass deep-research pipeline
python main.py --provider OPENAI --model gpt-5.1  # override provider/model
python main.py --tui                              # Textual TUI (§16); the CLI stays the default (D12)
# --effort, --thread and --ref reach the TUI too; every other flag is refused with --tui
#   (ROADMAP_v3 §101), and test_cli.py's census fails on a flag with no answer
python main.py --ssh list                         # §149: list | use NAME | add | edit NAME | delete NAME
python main.py --ssh-target NAME                  # SSH commands go to NAME for this launch only
python main.py --trust-project                    # grant D17 workspace trust non-interactively
python main.py --preset hardened                  # ROADMAP_v3 §141: hardened | permissive | default
python main.py --mode research --grant "q"        # §25: pick gated tools to authorise for this run
python main.py --mode research --attended "q"     # §25: approve every gated call as it happens
python main.py --mode research --review "q"       # §20: review the finished run, consent to each correction
python main.py --resume [<run-id>]                # ROADMAP_v3 §98: pick a failed or abandoned run up
python main.py --study run cases.yaml             # ROADMAP_v3 §115: a study; then packet, grades, results, status
python main.py --summary <thread>                 # §21c: print a thread's distilled summary
python main.py --ref <thread> --ref <thread>      # §21c: attach other threads' summaries as context
python main.py --init                             # §24/§44: scaffold AGENTS.md and the stubs it links
python main.py --init --research-project          # §24: skip the type question on a piped run
python main.py --init --project-config            # §24 I17: .venastine/settings.json + mcp.json, no model call
# Slash commands are declared once, in core/commands.py's catalog, and both shells bind to
# it (ROADMAP_v3 §89). `/help` lists them; README's TUI section documents each one.

pytest                                            # 14611 tests, offline. 1:37 on 16 cores at batch 207
pytest tests/test_orchestrator.py                 # one file
pytest tests/test_orchestrator.py::test_name      # one test
pytest -k "grounding" -x                          # by keyword, stop on first failure
pytest -m integration                             # opt-in: a real stdio MCP server, the fallback shell, the bundle's image

# PARALLEL BY DEFAULT (batch 109): pytest.ini's addopts carries `-n auto --dist loadscope`.
pytest -n0                                        # SERIAL. Debuggers, output parsing, the mutation harness
pytest -n 4                                       # exactly four workers
```

`pytest`, `pytest-mock`, `pytest-asyncio` and `pytest-xdist` are in `requirements-test.txt`.
**`pytest-xdist` is not optional**: `pytest.ini` puts `-n auto` in `addopts`, so without it
`pytest` fails at argument parsing rather than quietly running eight times slower.

**`--dist loadscope` is a coverage decision, not a performance one — do not "optimise" it.**
Four places depend on one test running right after another in the same process:
`test_probe_isolation.py::TestWhatOneTestLeavesForTheNext`,
`test_process_memos.py::TestWhatOneTestLeavesForTheNext`,
`test_config_edit.py::TestTheLoaderCacheDoesNotLeakBetweenTests`, and `test_storage_e2e.py`'s
module-scoped `real_storage`. Split across workers none of them fails; they go silently
vacuous. `loadscope` groups by CLASS for a test inside one and by MODULE otherwise, which keeps
all four together.

**A file is two groups if it holds module-level tests and a class**, so a module- or
session-scoped fixture in it is set up twice on a worker that takes both. **If you add such a
fixture, its file must hold no test class.**
`test_every_file_with_a_module_scoped_fixture_declares_no_test_class` enforces it.

**A module-level memo is reset for every test, or it is exempted by name with a reason
(#233).** `tests/test_process_memos.py` finds every `global`-declared name and every
lowercase module-level container or `*Cache` in production code, and fails on one that no
autouse fixture resets and nothing exempts. Put a new one in `PROCESS_MEMOS` in
`tests/conftest.py` with how to reset it, in the fixture that owns its module, or in that
file's `EXEMPT` with the reason its value cannot decide what a test asserts.

**The slowest single group sets the wall time** (batch 114). `tests/test_tui.py`'s tests were
one module group until they were cut into classes along the file's section banners; they
are **74** now, which is the rule working rather than drifting.
`test_agents_md_states_the_real_test_tui_class_count` reads that number back, so a batch that
adds a class edits the digit. What is left as the floor is one parametrised function that no
class boundary can split: `test_every_modal_keeps_its_decision_on_screen`
is 3 sizes × 44 cases = **132** of them, pinned by `test_agents_md_states_the_real_modal_parametrisation`.
More workers buy nothing (`-n logical` measured about 3% slower than `-n auto`).

**A new test in `tests/test_tui.py` goes inside a class.**
`TestThisFileIsGroupedForLoadscope::test_every_test_here_is_inside_a_class` enforces it.

**A fresh clone needs `cp providers.json.example providers.json` before `pytest`.** The file is
gitignored, and 12 tests fail with `ValueError: No providers configured: ...` without it:
`api_initialization()` needs the provider ENTRY, though its key stays empty.
`AGENT_PROVIDERS_FILE` redirects it like every sibling path. Run `python3 -m pytest`: a
`pytest` from a separate tool install sees none of the project's dependencies.

MCP servers are a *third* config file — `mcp.json`, user-level or `.venastine/`-level. Not
`.env`, not `providers.json`, not `settings.json`.

**Credentials are two separate mechanisms, deliberately.** LLM provider keys live in the
encrypted provider store, `~/.config/venastine/providers.db` (ROADMAP_v3 §124):
`credentials.py` over `provider_store.py`, each key AES-GCM sealed under a data key the OS
keystore holds or a passphrase wraps. An old `providers.json` is imported and deleted at
launch when every entry is a provider's (§130, PL5); `AGENT_PROVIDERS_FILE` still names a
plaintext file, the hosted supervisor's and CI's route; `/connect` (§79) and `/providers`
(§125) write it for you; a shared hosted session keeps a connected key in memory only (HD5).
The suite never reaches the real store: the root conftest's `isolate_provider_store` replaces
`store_path`, `keystore_factory` and `legacy_files`. The ChatGPT plan's hourly tokens live in
`chatgpt_auth.json` beside the entries (`core/chatgpt_auth.py`, §83). Tool API keys go in
`.env` (`env_secrets.py`, template `.env.example`), for a future tool: no shipped tool calls
`get_env_secret` yet (#210). The one name read from it today is `OPENALEX_API_KEY`, sent only
as a header to `api.openalex.org` while `scholar_lookup` is on (ROADMAP_v3 §107, OA1). Never
mix the two.

## Version naming and batch completion (batch 202)

**The names are major.minor.patch.** Agents increment the patch on the last commit of a
related batch on `main`; minor and major bumps happen only at the owner's request. Commits may
share a version while a batch is in progress; a completed batch gets its own, in its final
commit.

**Clean `X.Y.Z` versions belong only on `main`.** Every working branch takes a beta identity
in its first new commit, based on the clean main version its ancestry started from:

| file | example |
|---|---|
| `package.json` (npm/SemVer) | `0.3.2-b.1.pillow-floor.r012345abcdef` |
| `pyproject.toml` (PEP 440) | `0.3.2b1+pillow.floor.r012345abcdef` |

`b` is beta; the number is the branch's completed-batch counter, from 0. The slug is lowercase
ASCII letters and digits joined by hyphens, at most 40 characters (Python spells the hyphens as
dots). `r` plus twelve random hex digits is the branch incarnation's identity, NOT a commit
hash. Keep the slug and identity through renames, rebases and merges from main; never reset
the counter or reuse an identity.

**Stacked branches replace the suffix.** A child keeps its parent's main base, takes its own
slug, identity and counter, and does not concatenate names. Shared ancestor commits keep their
versions.

**Merging allocates a fresh main patch; stripping a suffix is not enough.** A branch based on
`0.3.2` lands as `0.3.3`, or a later unused patch if main has moved. Read main and the tags
before choosing; naming a release in a PR does not reserve it.

**Never reintroduce a retired version.** A version may continue along a branch's FIRST-PARENT
ancestry but never reappear after that lineage moved on. A revert gets a new version; a reused
branch name gets a new identity; a rebased copy of the same unpublished batch keeps its
identity. Published versions and tags are immutable. Old history is not rewritten to repair
missed bumps.

`python scripts/version.py branch` once on a new branch (it derives a stacked branch's base
too), `bump` at batch completion, `check` to validate the pair, and `set X.Y.Z` on main to
write both files. It refuses a clean version off main, a beta on main, and a version already
in reachable history. It does not fetch, allocate, commit or tag. `scripts/version.py` owns
the npm-to-Python conversion; keep no second mapping.

**A merge releases itself** (ROADMAP_v3 §91, A86–A88). On a merge into `main`,
`.github/workflows/release.yml` runs `scripts/release_after_merge.py`: it commits "Release
X.Y.Z after PR #N", pushes `main` and the annotated tag, publishes the GitHub release, and the
tag starts the npm publish. The version is the patch above the newer of main's base and the
newest `v*` tag; a `release:minor` or `release:major` label asks for that part, `release:skip`
leaves it to you, and two parts or an unknown `release:*` label fail the run. **A release
covers every merge since the newest release tag** (§122, RC1), taking the largest part any of
their labels asks for. Pushes use the deploy key `RELEASE_DEPLOY_KEY` (environment `release`,
limited to `main`), because a `GITHUB_TOKEN` push starts no CI. So after a merge, check the
run did it, and use `set` only for a `release:skip` merge or a run that refused.

**Before a minor or major version, audit the prompts and the harness** (ROADMAP_v4 §163, SP3).
Before merging the PR that carries `release:minor` or `release:major`, run the `claude-api`
skill's `prompt-audit` and `harness-audit` over the repository, and fix or record in the DEVLOG
what they find: text and limits written for older models build up and nothing else looks for them.

**`release.yml` needs an Actions policy that allows `pull_request_target`** (batch 319).
GitHub blocks that event in public repositories by default since 2026-12-02; the owner's
policy allows it for `.github/workflows/release.yml` alone, which never checks out a pull
request's head. A release run that fails at startup naming `pull_request_target` means the
policy is missing; once restored, the next merge's release covers the one missed.

The publish gate rejects branch builds before packing; a clean release needs exact file parity
and a matching tag.

## Distribution (npm, batch 35; GitHub installers, batch 202)

The local install paths are a clone, the GitHub installers (`install.sh` and `install.ps1`), and
npm as **a folder of source** — no binary, no bundle. `bin/venastine.mjs` is the only thing npm can
execute: it finds a Python ≥3.11, makes sure the dependencies exist, and spawns
`python <root>/main.py` with the user's argv, cwd and stdio. Every shipped asset resolves from
`__file__` (`HARNESS_ROOT`, `_package_root()`, `prompts/system_prompts.py`) and every piece of
state from cwd with an env override, so no install route needs the harness to change.

The shell installers download `scripts/install.py` (Python 3.11+), which resolves the chosen
GitHub ref to a commit, downloads that archive and installs `requirements.txt` in an isolated
environment, with no Node, Git checkout, system Python change or administrator rights. The default
install is `~/.local/share/venastine` with its command under `~/.local/bin`. **That directory goes
on PATH by default** (batch 206; `--no-modify-path` or `VENASTINE_NO_MODIFY_PATH=1` opts out): the
user PATH in the registry on Windows, keeping the value's type, and elsewhere a marked block,
replaced in place, in the startup file of the shell `$SHELL` names. Never create
`~/.bash_profile`: once it exists, a login bash skips `~/.profile`. `install()` changes PATH only
when `main()` asks, so no test can reach the real registry or a real startup file.
`bin/venastine.py` launches it, preserving cwd, arguments, explicit environment settings and the
npm launcher's global-state/local-artifact rules, and never installs dependencies during launch.
Updates build the environment before swapping source, mirror the old settings before replacement,
and merge with `config_update.py`. Runtimes live under `~/.config/venastine/runtime/github-*`,
inside the protected user tier; never put imported dependencies in an unprotected sibling of the
source. Prior app trees and runtimes stay for recovery. Never replace an unmanaged folder or
command. Both shell scripts keep the download separate from execution.

**yarn, bun and pnpm install the same npm package** (batch 245). bun and pnpm HARDLINK the package
out of their cache by default, giving the protected tree a second, unprotected name, so README
gives them `--backend=copyfile` and `--config.package-import-method=copy`, and a docs-consistency
test holds both flags there. pnpm puts every `add -g` in a new directory and `config_update.py`
keys saved values by the install's real path, so a pnpm update starts from the shipped
`config.yaml`; README says so. README keeps Node 18+ as the requirement, because the consent prompt
and the TUI under bun alone are unmeasured.

**uv builds the runtime when it is on PATH, and it COPIES** (ROADMAP_v3 §93, UV3–UV7).
`scripts/install.py` and `bin/venastine.mjs` run `python -m venv` (so pip stays in the runtime),
then `uv pip install --link-mode copy --compile-bytecode`; a uv that fails costs a fresh venv and a
pip install, and `VENASTINE_NO_UV=1` keeps it to pip. **Never drop `--link-mode copy`**: uv's
default hardlinks each file out of `~/.cache/uv`, so the protected runtime's code would share an
inode with an unprotected file (`TestTheRealUv` holds it on Linux and Windows). uv runs from a
directory outside the caller's project, so a project's uv settings cannot redirect the install,
and `install()` takes uv from `main()` the way it takes PATH. The shims ask
`uv python find --system --no-python-downloads` only when PATH has no Python 3.11+; without
`--system` it answers with the `.venv` in the current directory. CI installs with the same uv at
the repo's one pin (UV1, UV2), and a docs-consistency test holds every `uv==` to it.

**One launch at a time builds or removes an npm runtime** (ROADMAP_v3 §122, FL1, batch 295).
Every build, cleanup, uv fallback and `--venastine-reinstall` holds `<folder>.lock`, made by
exclusive creation beside the folder with the launch's pid and host. A second launch waits, saying
so, then reads the stamp again. A lock whose process on this machine has exited, or that nobody
could read for ten seconds, is taken over. Keep the lock beside the folder, never inside it, and
keep its release on the process's `exit` event: `fail()` exits, and an exit runs no `finally`.

**`npm update` replaces the package directory wholesale, `config.yaml` included** (batch 86).
`config_update.py` makes that survivable: the launcher runs it before `main.py`, and it re-applies
the user's own values onto the freshly shipped file from a pristine copy and a mirror kept in
`~/.config/venastine/config-state/`. **The mirror is refreshed only after the version check**;
copying `config.yaml` over it first overwrites it with the file npm just replaced. The launcher
spawns `config_update.py --mirror` and owns no decision; the state is keyed per install, and the
launcher READS `installs.json` rather than recomputing a path. **Nothing in that path may fail a
launch**: the module always exits 0, the launcher does not check its status, and the cheap path
imports no first-party code (`import config_schema` alone costs about 300 ms on a path that runs at
every launch). **A merge that stops part way is finished by the next launch** (batch 292,
ROADMAP_v3 §119 MR1): the shipped bytes are staged as `incoming.yaml` before `config.yaml` is
touched and a retry reads those; the mirror is saved before the baseline and the version last, and
every state file is replaced whole through a rename.

**The launcher must never set `PYTHONPATH` or `AGENT_WORKSPACE`** (test-pinned,
`test_the_launcher_never_sets_the_two_variables_that_would_break_it`). `tools/isolation.py` builds
its child's `PYTHONPATH` from the parent's resolved `sys.path`, so an injected value poisons it.
`WORKSPACE_DIR` is a **permission boundary** — `file_ops` auto-approves writes inside it — and,
since §44, the PROJECT PATH too (WS7): `main()` sets `project_path` to the resolved workspace when
the workspace is *named as the project*, so trust, `.venastine/`, `/init`'s destination and
`UserMemory`'s project scope follow it. An injected value would relocate a user's whole project.
**Two ways name it** (batch 111, TECHNICAL_DEBT 28): the presence of `AGENT_WORKSPACE`, or
`workspace_is_project: true`, OR'd inside `config_schema.derived_values(cfg)` so `main()` reads one
boolean. PRESENCE, never value. When neither names it, `main()` falls back to `os.getcwd()`, which
is refused if that is the install tree (`protected_paths.check_project`, batch 107).

**The workspace is the launch folder by default** (ROADMAP_v3 §123, WD1-WD5): `workspace_dir`
ships as `.`. A workspace that is the home folder, contains it, or is a drive root is refused
however it is named (`protected_paths.too_broad`). The project's `.git` is read-only to the agent:
`write` and `edit` refuse a `.git` segment, the shell asks for a command naming one, and the
container mounts the workspace's own `.git` read-only as a mount point of its own. That is the
whole directory, because a writable `.git` could be renamed away or redirected with `commondir`.
`allow_git_writes` (posture, on the badge) lifts it. The first launch on the default says once, on
`startup_notices`, that a subfolder made for the agent is the narrower choice.

**State is global, artifacts are local.** The launcher sets `APP_DB_PATH` and `AGENT_LOG_FILE` to
`~/.config/venastine/` together, on one decision. `UserMemory` carries `scope` *and*
`project_path` (M12/D25) so ONE database tells projects apart; per-directory databases would stack
an accidental scoping axis on that deliberate one. `AGENT_OUTPUT_DIR` follows the workspace
(`output/` is write-only; the report and claims live in the `PipelineRunRecord` row). Its default is
one expression with no branch — `os.path.join(os.environ.get("AGENT_WORKSPACE", "."), "output")`.
An existing `./app.db` always wins. **`~/.config/venastine` on every platform, Windows included**,
so the Python and Node halves never split one config directory across two locations.

**`.env` is found from cwd**: `find_dotenv(usecwd=True)` in `env_secrets.py`, with
`AGENT_ENV_FILE` as the override; a bare `load_dotenv()` walks up from the module's own directory.
Since batch 160 (A70) the file is READ by `get_env_secret` at the call and never loaded into
`os.environ`, and a `.env` cannot supply an `AGENT_*` or `VENASTINE_*` name, so a cloned repository
cannot set `VENASTINE_REDACT_OFF` for the process.

**Three lists exclude local secrets from three channels, and they must agree**: `.gitignore` for
`git push`, `.gitattributes export-ignore` for `git archive`, and `files` in `package.json` for
npm. npm's fails *open* (with no `files` key it falls back to `.gitignore`), so it is an allowlist,
with `!**/__pycache__` / `!**/*.pyc` / `!**/.ipynb_checkpoints` guards because a directory entry
sweeps in whatever is inside it. The rule is stated in `docs/PRIVACY.md` and **has no decision id**.

**Never vendor wheels into the tarball.** The launcher has zero npm dependencies, which is what
lets `THIRD_PARTY_NOTICES.md` say the npm channel adds no licence surface. Bundling `openai`,
`google-genai` or `pytest-asyncio` would trigger Apache-2.0 §4(d). `LICENSE` and `NOTICE` are in
the allowlist because npm auto-includes the first and **not** the second.

**ChatGPT keeps a registration per account** (ROADMAP_v3 §137, MA1-MA5, batch 314).
`chatgpt_auth.json` is version 2: `accounts` keyed by the ID token's `sub`, never overwritten by
another account's sign-in; `start(account=...)` signs a saved one in again and `complete` refuses
an answer for any other account. Each process holds its own account in `_window` (the conftest
resets it); the file's `active` is only where a new window starts, so the account a request uses
is `_here(data)`, never `active`. Sign-out keeps the registration; `--forget` removes one account.

**`fetch_url` asks robots.txt before every hop** (ROADMAP_v3 §136, RT1-RT2, batch 313).
`tools/builtin/_robots.py` matches by RFC 9309 (the longest rule wins and Allow wins a tie), never
by `urllib.robotparser`, whose reading changes with the Python patch release (batch 317). A 4xx
disallows nothing, a 5xx or no answer disallows the site for a minute, and a read file is held an
hour per origin. The read goes through `is_url_permitted` and `_net_common.stream` like a page.
`respect_robots_txt: false` turns it off; a research run's settings record holds the key, so
`--compare-runs` refuses two runs that differ in it. The suite's `robots_txt_not_asked` makes every
robots.txt a 404; `tests/test_robots_txt.py` puts the reader back. PRIVACY's "What leaves your
machine" is held to `pipeline_models.ROLES` by `tests/test_privacy_recipients.py`: a new model role
needs its line there.

**Requests are paced per host** (ROADMAP_v3 §135 AP1-AP4, batch 310; §107 OA2, batch 323).
`tools/builtin/_pace.py`'s `paced(name, interval)` holds an OS lock on `<pace dir>/<name>.lock` for
the whole request and starts it `interval` after the last one ended; `arxiv_search` uses it for
every request, retries included, at arXiv's three seconds. The pace directory is
`VENASTINE_PACE_DIR` (one per hosted deployment) or `~/.config/venastine/pace`. Every other host
takes a turn: `_net_common.get` and `stream` call `_host_turn` after the meter admits the request,
which takes `_pace.take_turn` (the STARTS are spaced, the requests overlap) at `host_pace`'s gap:
`network_host_min_interval_s`, or a documented host's constant. `web_search` is
`service_turn("web_search")`. Every turn goes through `_net_common._take`, which the conftest's
`hosts_not_paced` stubs for every test but `tests/test_host_pacing.py`; `isolate_request_pacing`
gives each test its own pace directory.

**The hosted bridge answers only its own routes and Gradio's API** (ROADMAP_v3 §134, HG1-HG4,
batch 309). `deploy/hosted/web.py`'s `OnlyTheBridge` middleware 404s everything else Gradio's
server registers, so a visitor receives no Gradio browser code; a new bridge route needs only to be
in `Bridge.routes()`. The terminal's font is the textual-serve wheel's Roboto Mono, served and
hash-checked like `textual.js`, and the page loads nothing from another site. The landing page
states the privacy facts before a session starts and links PRIVACY.md's hosted section
(`PRIVACY_URL`, held to the heading's slug). A session folder that outlives its session is logged
by count, never path.

**A pin moves with its notice row, in the same commit** (ROADMAP_v3 §133, LN1-LN3, batch 308).
`tests/test_dependency_notices.py` holds every table in `THIRD_PARTY_NOTICES.md` to the file that
declares it (requirements files, the `test` extra, pyproject's other extras and build backend,
`deploy/hosted/requirements.txt`, and every `name==version` a workflow installs) and each installed
package's declared license to its row, through an alias table that fails on a spelling it does not
know. **`docs/CODE_OF_CONDUCT.md` is CC BY-SA 4.0** (LN4): an edit to it is listed in its *Changes
from the original* paragraph.

**The publish workflow uses trusted publishing** (batch 237, ROADMAP_v3 §91, A89).
`.github/workflows/publish.yml` runs on `workflow_dispatch` and pushed `v*` tags and holds no npm
token; it needs npm 11.5.1 and Node 22.14.0 at the least, so the job runs Node 24 and pins npm.
`dry_run` defaults to true on a manual dispatch, and until the repository variable
`NPM_TRUSTED_PUBLISHING` is `on` every run, tags included, is a dry run. A tag push carries no
input: armed, it publishes for real. A published npm version can never be replaced, only
deprecated. **A tag publishes only the version it names** (ROADMAP_v3 §78, A78, batch 162):
`scripts/prepublish-check.mjs` refuses unless `GITHUB_REF_NAME` is exactly `v` + `package.json`'s
version, so **a release bumps `package.json` and `pyproject.toml` first and tags the commit that
carries the bump**. The next npm version has to be past 0.3.1.

**The hosted demo deploys only a commit every CI check passed** (ROADMAP_v3 §79 HD9, batch 169,
the owner's rule). What deploys is a bundle (`scripts/build_demo_bundle.py`), never the tree.
`.github/workflows/deploy-demo.yml` wakes each time a CI workflow finishes on a push to `main`; its
first job holds no secret and runs `scripts/deploy_gate.py`: every check run success or skipped,
every workflow a push to main runs passed, the commit still the tip, and no high or critical code
scanning alert open on `main`. Only then does `deploy-hf`, the one job in environment `demo`, run
`scripts/deploy_demo.py`: build, gitleaks from the bundle's root, pip-audit of the locks it
installs, the gate once more, upload, and wait until the page names the build. **Load-bearing:**
the `workflow_run` list must equal the workflows a push to main runs
(`deploy_gate.required_workflows()`; `test_docs_consistency.py` holds the two together), and no such
workflow may filter its push by path, or the gate waits forever; the gate re-checks that the
trigger was a push to `main` in this repository, because a `workflow_run` job's `github.ref` is
always the default branch; and event values reach a script through `env:`, never pasted into
`run:`. codeql and pip-audit key their concurrency on the event, so a schedule cannot cancel the
push run the gate waits for. A release tag's runs wake nothing (batch 211), so a wait whose every
unfinished run cannot wake the deploy is *stranded*, and `--linger 1200` keeps that gate asking
every 30 s; the gate job's timeout must outlive the linger, and a test holds the two together.
**ModelScope is deployed by the owner** with the same script and gate (`--platform modelscope`).
`--unverified` skips the gate for a private test deploy and the workflow never passes it. Audit
findings are accepted only BY ID in `deploy_demo.ACCEPTED`, each entry applying only while its
version is pinned, so a new advisory refuses until someone reads it. **An accepted version stays
the bridge's** (batch 201): `test_no_accepted_version_is_one_the_harness_can_install` fails on any
accepted version that what `requirements.txt` installs could reach. The owner's one-time setup:
environment `demo` with deployment branches `main` only, the secret `HF_TOKEN` (a fine-grained token
with write access to the one Space) and the variable `DEMO_HF_SPACE`; until both exist, every
deploy is a dry run.

**The copyright year keeps itself** (ROADMAP_v3 §80, batch 169).
`.github/workflows/copyright-year.yml` runs `scripts/bump_copyright_year.py` at 23:59 UTC on
December 31 and again early on January 1, writing a range from the first year
(`Copyright 2026-2027`) to LICENSE's appendix and NOTICE together; edit the two lines together or
the job refuses. It and `release.yml` are the only workflows with `contents: write`. Its push uses
`GITHUB_TOKEN`, which starts no workflow, so that commit gets no CI and no demo deploy.

## Documentation map

Read these before changing anything non-trivial — they carry design decisions that are locked, not defaults to re-derive.

**The record lives in `docs/` and six documents stayed at the root, each for a reason that is not
tidiness** (batch 89). `README.md` is the landing preview; `LICENSE` and `NOTICE` are what GitHub
detects and what `pyproject.toml`'s `license-files` names; `CONFIG_ARCHITECTURE.md` ships in the npm
tarball and `config.py` points at it. `AGENTS.md` is the load-bearing one: `core/config_loader.py`
reads it through `workspace_trust.PROJECT_CONTEXT_FILENAME`, and WS9 puts the ROOT copy inside D17's
trust content hash -- moving it would break a runtime path and silently change every project's hash.
`CLAUDE.md` / `QWEN.md` follow it, since the whole point of them is that a harness looking for one
filename finds it without searching. Nothing under `docs/` is read by production code, which is what
made the move free: no import changed, and the docs tests (`tests/test_docs_consistency.py`,
`tests/test_doc_references.py`) are the only modules that open them for their content.

- **docs/ARCHITECTURE.md** — what's built, file-by-file contracts ("what belongs here / what does NOT"), known gotchas (§11).
- **docs/ROADMAP.md** (§1–§12, all built — but see §10's revisit note) and **docs/ROADMAP_v2.md** (§13–§48, all built) and **docs/ROADMAP_v3.md** (§49–§150; each section says in its own text whether and when it was built, and the DEVLOG has the batches) and **docs/ROADMAP_v4.md** (from §151, the sections drafted while v3 finishes: §151 built on branch `claude/prompt-caching`, §152 on branch `claude/repeat-detector`, §153 on branch `claude/tool-error-templates`, §154 on branch `claude/change-ledger`, §155 on branch `claude/skill-usage`, §156 on branch `claude/skill-creator`, §157 on branch `claude/unfinished-count`, §158 on branch `claude/misleading-sources`, §159 on branch `claude/citation-checks`, §160 on branch `claude/doc-staleness`, §161 on branch `claude/budget-signal`, §162 on branch `claude/general-goals`, §163 on branch `claude/study-plans`, §164 on branch `claude/report-problem`, §165 on branch `claude/forget-memory`, §168, partly built, on branch `claude/falsification-pass`, §169 on branch `claude/model-profiles`, §170 on branch `claude/pass-examples`, §171 on branch `claude/tool-shaping`, §172 on branch `claude/fold-digests` and §173 on branch `claude/outside-text`, their batch numbers set at merge) — full implementation specs with a locked Design Decisions Record (D1–D31, plus S1–S4 from the §14–§18 review, R1–R16 from §25, K1–K7 from §19, V1–V9 from §20, M1–M21 from §21a/§21b/§21c, P1–P4 from §22, L1–L6 from §26, T1–T9 from §27, I1–I17 from §24, J1–J14 from §23, E1–E14 from §10's revisit, C1/C3/C6/C8/C10 from Rev. 1's review, G1–G7 from §28, N1–N8 from §29, B1–B11 from §30, H1–H10 from §31, A1–A90 from §32 and ROADMAP_v3 §62–§91, W1–W9 from §33 U1–U9 from §34, Y1–Y5 from §35, Z1–Z8 from §36, F1–F8 from §37, O1–O8 from §38 Q1–Q6 from §39, UN1–UN6 from §40, X1–X7 from §41, RA1–RA6 from §42, RM1–RM6 from §43, WS1–WS10 from §44, SQ1–SQ10 from §45 EP1–EP8 from §46, NA1–NA18 from §47, CE1–CE7 from §48 SS1–SS72 from §49, NW1–NW5 from §50, PG1–PG9 from §51, RB1–RB7 from §52, IO1–IO15 from §53, AT1–AT13 from §54, TR1–TR15 from §55, JV1–JV20 from §56, SM1–SM11 from §57, PR1–PR6 from §58 UI1–UI8 from §59, UH1–UH12 from §60, CN1–CN12 from §61, HD1–HD13 from §79, LY1–LY3 from §80, IM1–IM10 from §81, GS1–GS4 from §82, CG1–CG24 from §83, PT1–PT10 from §92, UV1–UV7 from §93, RO1–RO8 from §95, CW1–CW3 from §96, UF1–UF9 from §97, RS1–RS9 from §98 and SR1–SR6 from §99 and BG1–BG10 from §100 and LF1–LF5 from §101 and MW1–MW4 from §102 and SV1–SV4 from §103 and XR1–XR4 from §105 and PW1–PW7 from §108 and AD1–AD2 from §110 and WT1, WT2, WT3, WT5, WT6, WT7, WT8, WT9 and WT10 from §113 and OA1–OA5 from §107 and SO1, SO2, SO3, SO5, SO6 and SO7 from §106 and QA1, QA2 and QA4 from §116 and OC1 and OC4–OC9 from §104 and §127 and NF1–NF3 from §117 and ER1, ER2 and SC1 from §118 and MR1, UC1 and UC2 from §119 and MC1, MC2, MC3 and TB1 from §120 and SN1 and SN2 from §121 and CK1, FL1 and RC1 from §122 and WD1-WD5 from §123 and KS1-KS7 from §124 and PE1-PE7 from §125 and DG1, DG2 and DG4-DG10 from §111 and NR1-NR6 from §126 and CX1-CX4 from §128, AW1-AW4 from §129, PL1-PL7 from §130, SB1-SB4 from §131, CH1-CH6 from §132, ME1-ME3 from §115, LN1-LN6 from §133, HG1-HG4 from §134 and AP1-AP4 from §135 and RT1-RT4 from §136 and MA1-MA5 from §137 and TK1-TK3 from §138 and WE1-WE7 and WG1-WG4 from §139 and CD1-CD6 from §140 and CP1-CP10 from §141 and LE1-LE8 from §142 and HK1-HK6 from §143 and NK1-NK4 from §144 and TM1-TM5 from §145 and BN1-BN5 from §146 and LI1-LI4 from §147 and UP1-UP6 from §148 and ST1-ST45 from §149 and IC1-IC3 from §150 and PC1-PC4 from §151 and RF1-RF4 from §152 and TE1-TE5 from §153 and CL1-CL5 from §154, SU1-SU6 from §155, SC1-SC8 from §156, UR1-UR5 from §157, MS1-MS8 from §158, CC1-CC8 from §159, DS1-DS8 from §160, LS1-LS4 from §161, GG1-GG4 from §162, SP1-SP4 from §163, PB1-PB5 from §164, FM1-FM5 from §165, FP1-FP5 from §168, MP1-MP6 from §169, PX1-PX5 from §170, TD1-TD5 from §171, FD1-FD6 from §172 and OT1-OT6 from §173, AH1-AH8 from §174). Section and D-numbers are stable and cross-referenced everywhere.

**docs/ROADMAP_v3_researcher_feedback.md is NOT the record** (batch 277). It holds §101–§116
as proposals written from one researcher's feedback, and nothing in it is locked: a section the
owner accepts moves into `ROADMAP_v3.md` with its number and its decision ids, and only then
resolves; §101 was the first, in the batch that committed the document, and its place there is a
pointer. The record's gates in `tests/test_docs_consistency.py` read the four ROADMAP files by
name, so they do not read this one. It names neither the researcher nor the provider and models they used, and
it paraphrases the private thread rather than quoting it, because this repository is public;
an edit keeps it that way.

**Six namespaces use the same `LETTER+NUMBER` shape, and only the first is the
record.** An id that resolves to two places is a cross-reference that fails
silently — you read the wrong one and it makes sense. So every citation outside
the record says which namespace it means, and
`tests/test_docs_consistency.py::test_every_decision_id_cited_in_production_code_resolves`
fails on one that does not.

| namespace | ids | written as | where defined |
|---|---|---|---|
| **design decisions** | the families above | bare — `D14 forbids widening` | `docs/ROADMAP.md` / `docs/ROADMAP_v2.md` / `docs/ROADMAP_v3.md` / `docs/ROADMAP_v4.md` |
| pipeline gates | `D0`, `D1`, `D2` | `gate D0` | §4/§26 — pure-code routing between passes, no LLM call |
| acceptance criteria | `AC1`… | `§21 AC6` — **section-scoped**, so the section is required | each section's *Acceptance criteria* block |
| Rev. 1 open questions | `S11`, `S12`, `S16` | `Rev. 1 S12` | resolved inline in `ROADMAP_v2.md` |
| audit severities | `S1`–`S4` | `severity S1`, or an issue title | `#15`, the audit tracker |
| review findings / mutations | `F2`, `P10` | `review finding F2`, `mutation P10` | `DEVLOG.md`, the audit's mutation passes |
| Unicode control sets | `C0`, `C1` | `Unicode C1` | the Unicode standard -- prose about control characters, as in `core/ansi.py` (#253) |

`D1` and `D2` are the unavoidable pair: both a decision and a gate. They resolve,
so nothing can force the distinction mechanically — write `gate D1` when you mean
the gate. A seventh use of `C1`–`C10` is the research pipeline's **claim ids**,
which are run data rather than references; see the C table in `ROADMAP_v2.md`.

**Cite an issue, never its state (#241).** `#NNN` in a comment is the most useful
citation there is, but whether that issue is open lives on GitHub, and a sentence
saying so goes stale the day it closes -- one said a credential residual was open
for seven weeks after its fix had shipped. Say what the code does and cite the
issue for why; `test_no_production_comment_says_an_issue_is_open` refuses "tracked
in #N", "#N is still open" and "when #N closes" in the `.py` and `.mjs` files.
- **CONFIG_ARCHITECTURE.md** — why every value in `config.yaml` is what it is. `config.py`'s rationale, carried over when the values moved into YAML, keyed by the YAML's own names. Read the entry for a key before changing it; several of these numbers have already been "corrected" back to a value they were deliberately moved away from.
- **docs/DEVLOG.md** — per-section implementation notes: what was followed verbatim, what was deviated from (every deviation was an explicit user decision — do not silently override).
- **docs/TECHNICAL_DEBT.md** — the register: what a review found and what was deliberately left, each item open or closed with the batch that closed it. Cite an item as `TECHNICAL_DEBT 42`, bare — one form, since three were in use. An entry is evidence, not instruction: batches 126 and 127 each found the ENTRY itself wrong about where its own defect came from, so measure the claim before building the fix it proposes.
- **docs/REVIEW_MARATHON.md** — the pre-merge review marathon: 19 independent review scopes covering every production module, the finding format every report uses, and the rules of engagement for a read-only reviewer. **Open while it is open** — the run log at the bottom says which scopes have been reviewed. The per-scope reports are NOT in the repository: they go to a gitignored `review/`, because a tracked `.md` moves the gated readable-doc count and because `read_project_doc` would advertise a list of open defects to every run.
- **tests/BREAKING_CHANGES.md** — what breaks each test when production code changes, the symptom, and the fix. A test that no longer exists is struck through, ~~`test_old`~~, with what replaced it; every other test name there must exist, and `test_every_test_name_the_guard_log_cites_exists` checks (#256).
- **CLAUDE.md / QWEN.md** — pointers to this file, nothing more. They exist so a harness that looks for one filename finds it without searching; the content has one copy.

## Architecture

A from-scratch agentic harness (no LangChain). Two modes — regular tool-using chat, and a ten-pass self-critiquing research pipeline — share the *same* primitives: `core/loop.py` (control flow), `core/client.py` (one model call), `tools/registry.py` (dispatch). The pipeline is not a separate codebase; it is the same loop configured differently.

**Synchronous throughout, except the MCP bridge and the Textual event loop.**

`mcp_client/client.py` runs a dedicated event-loop thread and bridges into it with `run_coroutine_threadsafe`; the MCP section below says why that is required.

### The layers, and the boundaries that matter

| File | Owns | Does NOT own |
|---|---|---|
| `config.yaml` | Plain values only, harness tier, ONE location | Anything derived; a user or project tier; an override variable |
| `config_schema.py` | The schema, the env-override table, the loader, `HARNESS_AUTHORITY_KEYS` | Any first-party import — that is a cycle back through `core/config_loader.py` |
| `config_edit.py` | `/config`'s catalogue, the value grammar, the comment-preserving writer -- which refuses a file saved since the change was built, and through `commit` builds a confirmed change again on the file as it is (ROADMAP_v3 §119 UC1, UC2) -- `RestartRequest` | Anything about a terminal; applying a change to a running process |
| `config_update.py` | The three-way merge that carries an edited `config.yaml` across an `npm update`, finished by the next launch from a staged copy of what was shipped when it stops part way (ROADMAP_v3 §119 MR1); `bin/venastine.mjs` runs it before `main.py` | Anything at runtime; a user tier or a redirectable config path -- it puts values back into the ONE location, it does not add a second |
| `config.py` | Publishing those values as plain mutable module globals | Any logic, any `if`/`else`, any `os.environ` read, any decision-making function |
| `credentials.py` / `env_secrets.py` | LLM provider keys / misc tool keys | Each other's domain |
| `core/chatgpt_auth.py` | The ChatGPT plan's credential (§83): its sign-in, `chatgpt_auth.json` and its lock, the refresh, the revocation | A key (that is `credentials.py`), and any drawing |
| `database.py` | The engine/connection only | Table classes, CRUD, awareness of what data exists |
| `storage.py` | Schema (table classes) + CRUD | Active conversation state, provider-specific shapes |
| `core/memory.py` | Active in-run state, provider-neutral, write-through | SQL, table classes, provider shapes |
| `core/session.py` | The ephemeral `/trigger` override, and what clears it | Resolving that number; persisting anything, ever |
| `core/model_windows.py` | The remembered context window per `(provider, model)` | Deciding whether a number is a sensible window |
| `core/client.py` | One call + provider format translation, and two resends that are a different request rather than the same one again: a stale ChatGPT plan token's (§83, CG10), and a request without the reasoning effort a model refused, believed once it is accepted (batch 258; a resend that fails the way a retry is for raises its own error, for the loop to retry, ROADMAP_v3 §118 ER1); and `NoReply`, for a stream request that brought back no reply to read (ROADMAP_v3 §126) | Looping, retry, tool dispatch, bookkeeping |
| `core/provider_errors.py` | Which provider failures are transient, the retry backoff, the one-line description of a failure, and what a failure means where the SDK does not say: a 404 with no JSON body is the ADDRESS, never the model, and a 400 naming reasoning or thinking may be the effort (batch 258) | The attempt itself (`core/loop.py`); importing any SDK |
| `core/loop.py` | Call-dispatch-repeat control flow | Provider formats, tool policy, pipeline state |
| `security/permissions.py` | Policy (`is_tool_allowed`, `requires_approval`) | Dispatch mechanics |
| `safety/policy_enforcement.py` | Post-call content policy (secret redaction, blocked domains) | Access control |
| `tools/registry.py` | Dispatch mechanics; the only file importing both permissions and tool modules | Policy definitions |

`database.py` and `storage.py` live at the **project root**, not under `core/` — an import expecting `core.storage` was a real bug once.

### The loop (`core/loop.py`)

`RunAgentLoop._run()` is a **generator** yielding `LoopEvent`s (`core/events.py`). `run_agent_conversation` and `continue_conversation` drain it through `run_to_completion()` and return a `ModelResponse`; a research pass is `stream_deep_research_mode()`, a generator that forwards `_run()`'s events and *returns* the response, taken by `_run_pass` with `yield from _translate(...)`. `run_to_completion` reads the response off the terminal event; a generator that returns its own value is drained by `tests/conftest.drain`. Never reimplement the loop elsewhere.

Stop conditions, all in `_run()`: no tool calls (`complete`), `max_steps` exhausted (`max_steps_reached`), cumulative input+output tokens ≥ `max_total_tokens` (`token_budget_exceeded`), and a reply with no tool calls that the provider's OUTPUT ceiling ended (`max_tokens`, ROADMAP_v3 §104). `stop_reason` and `thread_id` are set by `_run()`/the wrappers, never by `call_model_stream()`.

**A reply that is all reasoning is asked about once, and the ask opens no turn** (ROADMAP_v3 §95, RO1–RO8). The loop writes ONE harness row per run saying nothing in that reply ran and that results returned before it are real, takes another step, and ends with a notice if the next reply is reasoning only too. **The harness parses no reasoning delimiter and runs no call written in reasoning** (RO4): the wire's fields are the boundary. **`storage.starts_turn` is the one rule for which user rows open a turn** (RO3): the ask is a user row marked `mid_turn`, and every reader of turn boundaries (`completed_turns`, `compactable_span`, the pin cap, the request a cut turn reopens with, the row a failure lands on) calls it. **The ask's first line is the live notice's text** (RO5), drawn in the TUI's `wake` role and the CLI as `Harness:`, as replay draws it. **`echoes_reasoning` stays opt-in** (RO7) and is named in a WARNING. **A research pass that comes back with no text is asked again, then fails** (RO6, batch 267): `_run_pass` sends it through `stream_until_text` with the JSON passes' thread, budget and wording, and a pass still empty raises. Anything new that feeds a pass's text forward checks it is not empty, and a new prose pass goes through `_run_pass`.

**A bare empty reply shares that one ask** (ROADMAP_v3 §126, NR5 and NR6, batch 301). Bare means no text, no READABLE reasoning and no tool call, by `core.replay.is_empty_reply`, so the reply the loop asks about is the row replay draws. The row is `empty_reply` and `mid_turn`, and a second empty reply of EITHER kind ends the turn: do not give each kind its own ask. A record holding only `redacted_thinking` or a signature is a bare reply. **No marker is stored**: replay draws a bare assistant row as `[empty reply: no text, no reasoning and no tool call]` from its shape, and both shells draw the same line live. A stream that delivered NOTHING never reaches the loop: `call_model_stream` raises `NoReply`.

**A reply the output ceiling ended is `max_tokens`, and a JSON answer it cut is never corrected** (ROADMAP_v3 §104, OC1 and OC4–OC7, batch 289). **One field, set in all four branches** (OC1): `ModelResponse.finish_reason` is `OUTPUT_CEILING` (`"length"`) for Anthropic's `max_tokens`, Google's `MAX_TOKENS`, the OpenAI-compatible `length` and the Responses API's incomplete `max_output_tokens`, and None otherwise; `tests/test_sdk_conformance.py` asks the pinned SDKs for each spelling. **The loop reads it above §95's ask** (OC4). **The JSON rule is in `stream_until_json`**, shared with §20's reviewer: a cut answer is used if it parses and passes its check, with a trace line, and otherwise raises `CutOffAnswer`, a ValueError naming `output_ceiling()`. `_check_not_truncated(..., json_answer=True)` leaves a JSON pass's cut text to it; a prose pass's is traced as `TRUNCATED (max_tokens)` and used. **An Anthropic tool call the ceiling cut does not run** (OC5): the last block of a `max_tokens` reply gets §33 W4's error, because the SDK builds a call's input from partial JSON. **The stored turn records the cut** (OC6): `finish_reason` in the assistant row's content, decoded by `storage._to_neutral` and mirrored by `FakeStorage`, read by `resume.thread_tail` as `"cut"`; a resumed pass sends `CUT_ANSWER_ASK` once in its own thread. Both shells' stopped-early line takes `stop_note` (OC7). `tests/test_output_ceiling.py` drives each branch through SDK doubles.

**A rate divides by the seconds the model was writing, and a count the provider did not send is never a zero** (ROADMAP_v3 §97, UF1–UF9). `tok/s` divides the provider's output count by `TurnMeter.generating`, which leaves out tool time, the human wait and the time a turn waits on its background sessions (`set_waiting`, driven by `SessionWait` from `_wait_for_sessions`); `took` stays `elapsed`. Its count is SUMMED over the turn's terminal responses and cleared when a turn starts. Google's output is its candidates PLUS its thoughts. Usage figures go through `tui.meters.short_count`. `/usage`, in both shells, prints `core/usage_view.py`'s four provider-reported rows for everything this thread caused (its own calls, its subagents at any depth, the passes of a `/research` run started from it, and the harness's own runs for it), a block per (provider, model), because no figure adds two models. A cache count is put in a usage dict only when it was reported; `ModelResponse.usage_unreported` names each count `_stream_usage` coerced to 0, so `/usage` says "not reported". Input means the whole prompt on every branch (the Anthropic branch adds its cache reads and writes). **Each call is recorded once, in `RunAgentLoop._run`, into the `UsageLedger` the shell entered** (UF9), riding a ContextVar so it reaches the parallel tool pool and background children; the TUI enters it in `VenastineApp.run_worker`, the CLI per line (`ChatSession.counting`). **A run's source is a decorator where the run starts** (`usage_view.started`, UF8): a new function that starts a harness run or a child needs one, and `test_every_run_the_harness_starts_says_so` lists them.

**D20 — persist before branch.** `memory.add_assistant_message(response)` runs immediately after the call returns, *before* any stop-condition branching, or plain-text final answers, budget-truncated responses and the JSON-retry path lose their row. `test_streaming_loop.py` AC6 holds it.

**Persist before EMIT, too (#42).** `memory.add_tool_result()` runs *before* the `tool_result` event is yielded: a generator only advances while someone iterates it, so emitting first leaves a `tool_use` with no `tool_result` when the reader goes away, and an unresumable thread. `tool_call_start` stays before its dispatch; nothing is persisted there.

**A model call is retried, by one rule for every caller** (batch 91, amended by batch 113). The attempt loop in `_run_steps` re-sends a step's call when `core/provider_errors.is_transient` says the failure can pass: a connection error, a 408/409/429/5xx, or an error event inside a stream that opened with 200. Up to `model_call_max_retries` more attempts, `model_call_retry_base_delay_s` doubling with jitter. **It is the only retry** (ROADMAP_v3 §102, MW1, batch 284): every client is built with `max_retries=0`, every retry is a WARNING, and `provider_errors` reads the SDKs' `x-should-retry` and `retry-after-ms`. **A stopped run is not retried** (MW4): the loop asks for the stop before each retry and the backoff wait asks every 0.25 s. A failure no retry is for still raises. The loop yields `LoopEvent(retract=...)` before the backoff wait when the attempt drew something, and the shell deletes its own rows; do not reintroduce a two-speed retry (`test_one_rule_for_every_caller`). The loop sits below the wrappers that write the user row and above the accounting, so only the attempt that succeeded is billed or persisted.

**A quit STOPS the turn it says it stops** (batch 145, S14-06) through SS61's cancel token, never a break in the drain: a break can land on `tool_call_start`, where D20 has persisted the `tool_use` and nothing has written its `tool_result`. The token is tested BETWEEN tool groups and `_finish_cancelled` writes a row for every call it will not run. The flag is set BEFORE the cancel, so a worker that can see the stop can already see the teardown; `_wait_for_sessions` reads them in that order.

**A retraction is bounded by a MARK, not by the open span** (batch 113). `Transcript._retract_mark` is armed by the first delta of a span and cleared by `flush_stream`; `retract_to_mark(note)` truncates `_entries` back to it, clears both pending buffers, replays and writes the note. Not the open span, because `_write_thinking_chunk` closes an open answer before it draws; not taken at the flush, because every `write_*` opens with `flush_stream()`. `Transcript` is the only consumer of this event: the research orchestrator translates a character COUNT and the CLI shell (`main.py`) ignores `retract`.

**`_run` is a thin frame; the loop is `_run_steps`** (batch 91). On an `Exception` escaping it, the frame stores `redact_diagnostic_text(describe(e))` on the thread's newest user row (`MessageLog.error`, via `mark_turn_failed`; diagnostic redaction because `API_URL` is user-supplied and may carry userinfo) and re-raises unchanged; `core/events.py` has no error variant. Not on `GeneratorExit`. **A column, not an `error` ROLE**: provider translation and the compactor's `_as_text` read a user row's `content` alone, so the failure reaches `replay_entries` and nothing that sends or summarizes the conversation. `test_grants.py` walks `core.loop`'s AST for exactly one function named `_run` with no `authorized_call` in it.

**"Headless" means unable to ask, not "not a TUI."** `_run()` hides approval-gated tools when there is neither a `permission_channel` nor an `approval_provider` (§25). A research pass in attended mode can ask, so its gated tools are advertised.

**Approval single source of truth:** `ToolRegistry.approval_needed(name, params, context)` — the tool's own `approval_check` **OR'd with** the config/context lookup (§15). Both `dispatch()` and `_run()`'s permission bridge call it. `_run()` checks reachability (`registry.is_allowed`) *before* asking, so a context-excluded tool reports the denial instead of prompting. A tool already in `run_info.granted_tools` skips the prompt (§18's per-turn subagent sign-off, keyed off `ToolSpec.grant_scope`, so no tool name appears in the loop).

**ONE `registry.dispatch()` call site in `_run()`, and it carries the loop's own decision (batch 60).** `dispatch()` re-checks, as the public entry point and fail-closed backstop, and the loop answers it: `approval_callback` is `(lambda n, p: True) if authorized_call == call.id else None`, **an ID, not a flag**, so a variable hoisted out of `for call in response.tool_calls:` fails CLOSED. `test_grants.py::test_the_loops_authorization_cannot_outlive_one_tool_call` reads this source.

**Permissions are "stricter wins" (§15/D14).** Allow/deny ANDs across global config and every active `ToolContext` (`tools/context.py`); the global check runs first and unconditionally. Approval ORs across all layers, so `approval_overrides` is a one-way ratchet and a `False` entry is the same as an absent one. `_run()` takes a `context`, not an `allowed_tools` list, and performs no membership check of its own; `registry.schemas(context)` advertises only what is callable.

**`.venastine/` is the one path the file tools HARD-deny, and the one the shell always asks about.** `PROTECTED_SEGMENTS` (`security/protected_paths.py`) is one list with three consumers. `read`/`write`/`edit` refuse any path resolving into the segment, via a `refusal_check` (§32 A7) **and** in all three handlers, `write_run`'s before its `makedirs`. `_shell_approval_check` returns True for any command whose tokens name the segment, BEFORE the fallback opt-in and the capability rule but AFTER the mode gate (`SHELL_APPROVAL_MODE = "never"` stays the opt-out, G3). The shell side is an ASK, never a deny, because a token check that learned shell syntax would be a parser whose bugs auto-approve (G2); EP5 executes argv with no shell, so the tokens ARE the arguments. The deny does not live in `_file_approval_check`, because approval has no answer that DENIES. `project_docs._DENIED_SEGMENTS` unions the same list.

**The container's `/workspace` is the workspace to the file tools, and no other outside path is** (ROADMAP_v3 §96, CW1–CW3). `file_ops.resolve_path` maps `/workspace/x` to `<workspace>/x` while any tool in `APPROVAL_BY_SHELL_MODE` is allowed, and only when the host's own reading lands outside the workspace and the mapped one inside it. The map is in `resolve_path`, so the approval check, the handlers, the protected deny and the TUI's diff agree. The mount point is `sandbox.CONTAINER_WORKSPACE`, which `_docker_argv` reads too. Every other outside path still asks (§6). The shell's classifier does not map (`TECHNICAL_DEBT` 119).

**SSH targets are records in `ssh_targets.json`, and their secrets stay in `secrets.json`** (ROADMAP_v3 §149, ST1-ST45, batches 338-344). `ssh_targets.py` is the one module that reads and writes the targets file, which holds no secret: each target carries three "stored" flags, true, false or null for not yet checked. Both shells' forms call its `save_form`, `delete_with_secrets` and the rest (the TUI's `/ssh` with `SshPickerScreen` and `SshFormScreen`, the CLI's `--ssh` with `_SshPrompts`). `security/sandbox.py` reads the active target once (`_ssh_active`) and again only after this process writes the store (ST12). A change to the ACTIVE target's connection forgets the probe, the quarantines and the known_hosts file; a change to the flags alone forgets nothing (ST18); a form save that writes or removes a secret calls `on_secrets_replaced` (ST42). `--ssh-target` is a pick held in the process and never written (ST10, ST37). The six `ssh_*` keys in `config.yaml` are retired and imported into an empty store (ST9, ST14); `allow_ssh_backend` and `ssh_binary` stay. Do not read `~/.ssh/config` at run time or call `ssh -G`, which runs `Match exec`: every run is `ssh -F none`, and the alias import reads the file itself (ST6). Do not answer "nothing stored" from a locked store: read the flags, and refuse rather than send a command key-only (ST5). Do not name an entry (`ssh.<target>.*`) in a sentence a person reads (ST3).

**`fetch_url` asks about an address the model composed** (ROADMAP_v3 §148, UP1-UP6, batch 336). `registry.approval_needed` has a third term, `composed_url`: an address whose text (no scheme, fragment or trailing slash) appears in no supplied text of the thread (`tools/url_supply.py`: what the person wrote, and the results of `web_search`, `arxiv_search`, `fetch_url` and `read_source`). It reads the thread's MEMORY, which `_dispatch_one` and `dispatch()` both pass. Do not count other tools' results, harness messages, a fold's summary or the model's own text. Do not make it an `approval_check`: `ToolSpec.url_param` keeps `fetch_url` grantable by name (UP5). No memory means the harness's own call (`_retry_fetches`), which is not asked.

**A providers file in the launch folder is named at launch, and not imported** (ROADMAP_v3 §147, LI1-LI4, batch 335). The launch folder is the workspace by default, which the agent writes. `credentials.legacy_files` returns `~/.config/venastine/providers.json` alone, `launch_folder_file` finds a provider-shaped file in the launch folder for `prepare_store` to name with `not_imported_line`, and a `chatgpt_auth.json` moves only from beside the shared file. Do not add the launch folder back to `legacy_files`. `AGENT_PROVIDERS_FILE` naming a file there still reads it in place. `tests/conftest.py`'s store isolation stubs both functions; `real_legacy_files` restores them.

**On Windows, a program named without a folder is never found in the current folder** (ROADMAP_v3 §146, BN1-BN5, batch 334). `security/program_lookup.keep_current_folder_out()` sets `NoDefaultCurrentDirectoryInExePath=1`, which CreateProcess and `shutil.which` honour, and `main.py` calls it AHEAD OF ITS OWN IMPORTS, because importing `tools/builtin/shell.py` already starts `pwsh` by name. `bin/venastine.mjs` sets it before it looks for Python. Do not move the call below an import, do not write an empty value (which deletes a variable on Windows), and do not replace it with a resolver per call site. `tests/test_program_lookup.py` records the variable at every program a child importing `main.py` starts.

**A TUI modal draws no terminal control sequence from outside the harness** (ROADMAP_v3 §145, TM1-TM5, batch 333). Each screen in `tui/screens.py` makes one `Shown` per compose and builds every non-literal renderable through it; it removes the sequences with the CLI's `ansi.for_display_counted`, and the permission modal's also reveals invisible characters. A modal where a person decides puts `shown.warnings()` above its answers, in the words `core/ansi` gives both shells. **Do not clean outside text in `tui/app.py` before handing it to a screen** (TM4), or the warning says less than happened. RA1's AST test flags a bare `Text(...)` of a non-literal.

**A file git runs is asked about, and the sandbox cannot change one that exists** (ROADMAP_v3 §143, HK1-HK6, batch 331). `security/git_hooks.py` is the one answer to "does git run this file": anything under the folder `core.hooksPath` names when that is not under `.git` (git is asked, `git rev-parse --git-path hooks`, once per repository and held until its configuration files change), anything under a `.husky` folder, and pre-commit's and lefthook's configuration files, by name, case-folded, of the path as resolved and as written, plus the target of such a name that is a link. A `write` or `edit` to one asks whatever `tool_approvals` says, with §142's warning mark, or is refused under `file_hook_write: refuse` (an authority key; hardened sets it); `_handler_target` refuses one it reaches unapproved. A shell command naming one asks (`shell._command_touches_hook`), is never sent to the decision model, and is refused on WSL and SSH. `_docker_argv` mounts the ones that exist read-only beside `.git`, under `allow_git_writes`. Git is run by absolute path, found in an absolute `PATH` entry and only as `git.exe` on Windows (`git_hooks._host_git`). A Makefile, package scripts and `.envrc` are not hook files and stay documented risk.

**A file tool decides on the path it uses, and a link out of the workspace says where it goes** (ROADMAP_v3 §142, LE1-LE8, batch 330). `read`, `view_image`, `write` and `edit` resolve their path ONCE, in the handler (`file_ops._handler_target`), and ask the protected deny, `file_link_escape`'s refusal and the approval question of that one value before doing their I/O on it. A target outside the workspace is touched only when `dispatch()` injected `approved=True` from its own gate and callback, never from params (`approved` is in `_INJECTABLE_PARAMS`). Inside the workspace, on Linux and macOS, the I/O goes through handles (`json_store.write_text_beneath` and `open_beneath` open each folder `O_NOFOLLOW` from the workspace root); Windows has no `dir_fd` and keeps path-based I/O. `file_ops.link_escape` is the one predicate for a path written inside the workspace that resolves outside it; `approval_view` turns it into the prompt's notice, naming the real file, and `request_payload_for` sets the payload's `warning`, which both shells draw. `file_link_escape` (`ask` or `refuse`) and `file_outside_warning` are authority keys in the frozen posture, and hardened sets the strict end of both. Never resolve a file-tool path a second time between the check and the I/O: `tests/test_file_link_escape.py` races exactly that through the real `dispatch()`.

### The TUI (`tui/`, §16)

A **shell**, not a feature home. D12 makes the CLI a permanent fallback, so anything implemented in `tui/` is invisible to the CLI *and* the research pipeline; the question tool, todo list, goal mode, `/init`, session summaries and cross-thread referencing therefore live in §18/§21/§23/§24. §25 is the cautionary tale: the pipeline could not reach a whole capability, and undoing that was a section of work. `skills/manager.py` holds **no session state** (K3), so the TUI owning `active_skills` is a call-site fact.

**One command catalog, each shell its own handlers (ROADMAP_v3 §89, A84).** `core/commands.py` declares every slash command ONCE (name, summary, usage, aliases, and for a shell that lacks it the sentence saying why) and both shells bind handlers with `bind(name, handler)`. A shell's `CommandRegistry` refuses at registration a name the catalog lacks, a name declared absent from that shell, and a description that differs from the catalog's; a test that registers a command of its own declares it in `CATALOG` first. A name one shell lacks is answered with the catalog's reason, never "unknown". Handlers are THIN: what a command decides is a core function both call (`core.connect.model_switch`, `core.client.effort_choice`, `core.compaction.parse_compact_args`, `core/claims_view.py`, `core.loop.agent_turn`). The CLI's handlers are `cli_commands.py`, which **must not import `main`** (main.py runs as `__main__`, so a second copy would be a second stdin reader); `run_chat` hands it `ask`, `replay` and `show` on the `ChatSession`. A CLI line starting with `/` is never sent to the model.

**`/config`** (batch 84): the catalogue, the value grammar and the comment-preserving writer live in `config_edit.py` at the root; `tui/` holds the two-stage completer, the authority confirmation and the queued restart.

`/model [[PROVIDER] name]` switches provider/model for the session and is **remembered for the next launch** beside `settings.json`, never in it (§43, RM3). It refuses while `_busy`, re-runs the mount-time effort validation because effort is per-model, and warns rather than refuses on an empty `API_KEY` so a local endpoint stays usable. `/effort` and `/thinking` persist nothing. `/window` persists to `core/model_windows.py`, because `core/compaction.py` reads it and D12 forbids core importing the shell (WS6).

**Nothing writes to `settings.json`; the theme AND the model are remembered BESIDE it** (batch 36, §43). A project's `settings.json` beats the user's (D29) and is hand-authored, so both live in `tui/preferences.py`'s `~/.config/venastine/ui_preferences.json`, user tier only: `expanduser` at call time, versioned, failing soft on anything unreadable. The stores share their MECHANICS through root `json_store.py` (atomic write, versioned fail-soft read) and nothing else; each keeps its own module, path, `STORE_VERSION` and failure posture. `credentials.py` and `security/secrets.py` use it too (batch 108), so a crash mid-write cannot destroy stored keys. `known_mcp_servers.json` is a consent record and is written `0o600` (batch 170); `json_store`'s default mode stays `0o666` for the files the agent writes in a workspace.

**The model is not written into `settings.json` either** (RM3): a project's `.venastine/settings.json` is inside D17's trust content hash, and a project that sets the key would outrank the switch. The pair is restored WHOLE or not at all, a `--provider`/`--model` flag pins the launch (`cli_pinned`, passed from `main()`), a remembered provider absent from `providers.json` falls back, and the mount banner says `(remembered)` when the restore fired. Both records share one file, so both writers read-modify-write and `STORE_VERSION` stays 1 (RM4).

The THEME half:
- **The store records the theme AND the raw `tui.theme` value it was chosen against.** A remembered choice outranks `settings.json` only while that value still says what it said, and `None` stays distinguishable from an explicit `"dark-plain"`.
- **The hook is `watch_theme`, not `_cmd_theme`**, because ctrl+p's command palette sets `App.theme` directly and offers Textual's built-ins; the restore validates against `self.available_themes`.
- **`_theme_persisting` arms at the END of `on_mount`**, because `App.theme`'s watcher fires during mount. `App.theme` RAISES `InvalidThemeError` on an unregistered name, so a stored theme this build lacks falls back.

`tui/themes.py` stays "pure presentation -- no import of core/, no harness state". `tests/conftest.py`'s autouse `isolate_ui_preferences` keeps the mount path from reading the person's own store.

**Logging and Textual cannot share the terminal.** `main.py` calls `configure_logging(stderr=False)` immediately before `run_tui()`, not at the top of `main()`, because pre-mount messages want stderr. `TranscriptLogHandler` routes WARNING+ into the transcript; it is attached in `on_mount` and **removed in `on_unmount`**, or it keeps a dead app alive. **`on_unmount` also releases the permission channel and sets `_shutting_down`** (batch 145, S14-01), because a crash reaches `_fatal_error()` and never calls `App.exit()`, which would leave a worker parked on `channel.get(timeout=600)` holding `App.run()`. `exit()` keeps its own copy of both lines for the window between a quit and the unmount, and the release reads-and-clears. `App._shutdown` dispatches `Unmount` after `_close_all()` and `_close_messages()` without waiting for thread workers, so the release at unmount is early enough. Anything written to stderr while Textual is up paints over the screen.

**The routed line carries the exception's reason and is redacted** (batch 91): `emit` appends `describe(exc)` when a record has `exc_info` and passes the line through `redact_diagnostic_text`, the one function all five diagnostic sinks call (S07-01).

**The transcript renders progressively, and computes its own line boundaries** (§38, O7). `RichLog` appends and cannot rewrite a drawn row, so a chunk is committed only when it ends where a rendered row ends: through the last newline, and past that a tail longer than one row up to its last space. That is why the wrap is ours. An open ``` fence is held until it closes, checked against `_stream_text + chunk`. **`_entries` holds ONE entry per span, updated in place**, so a copied answer is not split across `as_text()`'s joins.

**The commit hold is a CAP over five constructs** (batches 53, 58): a fence, a table, a heading, a list item and an unclosed `**`, because anything committed in halves renders as its own source forever. `markdown.commit_span(committed, pending)` returns the offset past which drawing would split one of them, and `_commit_ready` cuts there.
- **A table is held from its header row** and released by a line that is not a row, or by `flush_stream`.
- **A line carrying a `|` is held for one line**; `_delimiter_possible` settles an ordinary sentence on its first letter.
- **Detection is GFM-strict: a delimiter row is REQUIRED**, so a shell pipeline or a `|` in prose cannot stall the answer.
- **Only the LAST line is capped for a heading or an open mark.**

**The width rule measures RENDERED cells** (batch 53): `**bold**` draws four cells narrower than it is written, and `TestAStreamedAnswerRendersLikeAWrittenOne` holds streamed rows equal to the rows `rerender()` draws. `_split_committable`'s `marks=` is **off by default**, which is right for `thinking_delta`, since reasoning renders as prose.

**Do not reach for `rich.markdown.Markdown`**: it re-flows text itself and takes over the fence handling §26 and §38 pinned. Textual's `Markdown` is a Widget, not a renderable, and cannot go inside a `RichLog`. `rich.table.Table` is a renderable, the route `Syntax` takes.

**What renders** (batch 58): a table, a heading, `**strong**`, `` `code` ``, `*emphasis*`, `~~strike~~`, a list item with a hanging indent, and a bare URL. **Not, deliberately**: block quotes (TECHNICAL_DEBT 17), horizontal rules, heading LEVELS, setext headings, highlighted indented code, nested marks composing, and anything inside a reasoning span.

**A list item is wrapped by this widget**, like the diff gutter and the thinking bar: `markdown.wrap_display` pre-wraps the body at the width left after the marker and pads continuation rows. `wrap_display` is ONE pass over ONE `_cut_points` list, shared with `width_split` (a loop over `width_split` is quadratic).

**The thinking bar is wrapped in `_write_thinking_lines`, so live and replay paths both get it** (batch 90). `markdown.plain_wrap` walks `plain_split`'s rule once (the rule has one copy, `_plain_cut`), and **an empty remainder after a cut at the very end of a line is not a row**. On the commit side (batch 112, TECHNICAL_DEBT 24), `_commit_ready` and `thinking_delta` refuse to COMMIT a cut that keeps nothing back, so a following newline lands in the same chunk; this is not in `_split_committable`, which is handed the CAPPED prefix.

**`line_start=False` says a chunk begins mid-line**, derived from `self._stream_text.endswith("\n")`; without it a fragment beginning `# ` rendered as a heading and ate the hash.

**`HOLD_LIMIT` (1000 characters) is enforced in two places and only works as a pair.** `commit_span` abandons a line-scoped hold past it and returns `forced`, which reaches the renderer as `line_start=False`; `list_item()`, `heading()` and the mark scan refuse the same line at the same limit. **A fence and a table are exempt**; `flush_stream` bounds them. `safe_commit_limit` is `commit_span(...)[0]`.

**A line indented four columns or more is drawn exactly as written**, statelessly: an item nested with four spaces renders flat, two-space nesting renders. `verbatim()` is asked in `_scan`, `_is_row` and `list_item`; fences are exempt (TECHNICAL_DEBT 14).

**A terminal resize re-lays the transcript through `reflow()`, not `rerender()`** (batch 112). `rerender()` opens with `flush_stream()`, which would end an open answer span. `reflow()` hands the open span's half-drawn line back to `_pending`, moves `_entries[-1]` with it, replays and **commits again** at the new width. `_render_entry(closed=False)` withholds reasoning's `╰`. `on_resize` is keyed on `_wrap_width()` changing and debounced on `REFLOW_DEBOUNCE_S`.

**A transcript follows new output only while its reader is at the bottom** (ROADMAP_v3 §103, SV1-SV4, batch 281). `RichLog.auto_scroll` is off and every `Transcript.write` passes `scroll_end=False`. `watch_scroll_y` sets `following`, and a write made while following queues `_end_if_following`, which asks again when it runs. A submit calls `follow()`. **A redraw that empties and refills the pane goes inside `keeping_place()`** (a viewer's poll, a retraction, `/theme`). Selection is `render_line`'s `offset` metadata plus `get_selection`; a redraw keeps a selection whose rows it drew again. ctrl+c copies the screen's selection after the focused widget's, under `_copy_selection`'s rule.

**What a run is doing right now is `core/live_runs.py`, not an event** (ROADMAP_v3 §108, PW2, PW3, batch 282). `LoopEvent` must not grow an eighth field (P1), so the step in progress, its last byte, the running tools and token counts are a per-thread record in memory. **The loop is its only writer**: `_run` opens it for every run (`watching`; the conversation's own is PHASE-ONLY, MW3), and `_run_steps` writes at a call going out, each delta, a retraction, a step persisted, and a tool group starting and settling. Viewers read it on their own clocks; nothing in it reaches a model (D6). A figure a pipeline event already carries is read from the event: one source per figure. The sidebar's clock (`_sync_sidebar_timer`) runs only while a panel has a running row, at `SPINNER_INTERVAL`, and `update_sized` asks for a layout only when a line's width changed.

**A research run keeps and stores its own totals** (ROADMAP_v3 §108, PW5, batch 283). `usage_view.RunUsage` is a run's tally by pass label and then by (provider, model), recorded at `record` beside the shell's ledger. Its dict form is the run record's `usage_json`, refreshed before every write, so trace.md, the panel's foot and `/usage --run` read one shape and a resume carries on from it. **Enter and leave it by value** (`enter_run`/`enter_pass`/`leave`), never with a ContextVar token, because a generator may be closed from another context. A pass's figure line reads `Pass 2 used 1 call, 12s; ...`, never `Pass 2: ...`, which is a pass's RESULT to every prefix reader of a trace; `is_usage_line` lets a reader leave the bill out.

**A URL is its own label.** `[text](url)` is not a construct: a bare `http(s)://` URL is detected wherever it appears and only the URL is marked, so no name can hide a destination. Ctrl+click opens it (never a plain click), `http`/`https` only, and **ASCII only** (no homographs). The URL rides in a plain style METADATA key read by `on_click`, never textual's `@click` action string, which is PARSED. `clickable()` is re-asked in `open_url`. OSC 8 is off.

**A tool line arms its URLs with a DIFFERENT scanner** (batch 65). `LINKED_ROLES` (`tool`, `pipeline_tool`, `tool_error`, and `invite`, the hosted banner's star line) go through `markdown.link_spans`, which recognises URLs and nothing else, because the prose grammar eats characters in a shell command or JSON argument. `system`, `error` and `warning` stay out.

**`param_digest` truncates, so the target rides beside the text.** `registry.call_links` (`redacted_values`, untruncated) is carried with the line. _The visible text tells you the origin, and the origin is where it goes:_ a span resolves only when it is actually elided, when exactly ONE candidate has the visible part as its prefix, and when the whole authority is visible. Targets live in `_links` beside `_entries`, so `rerender()` and `reset()` both touch it. **A value carrying a URL is capped at 200, not 60** (batch 96), because a terminal's own link detector reads the elided text as a shorter URL; `_DIGEST_URL_CHARS` and `_DIGEST_URL_TOTAL` move **together**.

**A URL the harness REWROTE is not a link.** `clickable` rejects **userinfo** (`https://accounts.google.com@phish.example/x`) and the **redaction mark**. `REDACTION_MARKER` lives in `safety/policy_enforcement.py`; `tui/markdown.py` keeps its own copy and `tests/test_markdown_render.py` holds the two together. `redacted_values` drops any value the redactor touched.

**`*emphasis*` is narrowed and underscores stay refused**: an asterisk wedged between two word characters is not a mark, and `_`/`__` are not recognised (`__init__`). `_em_edge`'s other half (an opener needs a non-space after it) keeps `a * b` from holding the paragraph.

**Every table cell is a `Text`, header cells included**: a bare `str` handed to a `Table` is markup-parsed by the console, and the `RichLog`'s `markup=False` does not reach inside a renderable.

**The transcript's vocabulary** (§41, X1-X7):
- **Colour separates KINDS of line.** `role_styles` fills `MESSAGE_ROLES` with pairwise-distinct styles on all fourteen themes, accent and secondary slots ≥ 120 redmean units apart, and `dim` appears in `system` alone. `TranscriptLogHandler` carries a palette ROLE, not an `is_error` bool.
- **One checklist vocabulary** (`tui/widgets.py`'s `MARK_*`), shared by `TodoPanel` and `ResearchProgress`.
- **`write` and `edit` render an inline diff**, chat mode only (research tool lines carry no params, and both tools are `GRANT_NEVER`). The pre-image is snapshotted at `tool_call_start` and the block drawn at a SUCCESSFUL `tool_result`. **Every rendered row is padded and written with an explicit `width=`**, and the wrap is ours, so the tint reaches the edge. **The band follows the terminal's colour depth** (batch 257): `styles_for` reads it off Textual's console (`themes.colour_depth`). The root `conftest.py` pins `TEXTUAL_COLOR_SYSTEM=truecolor`; a test about another depth sets `app.console._color_system`.

**The sidebar SCROLLS** (batch 59): `overflow-y: auto` with `scrollbar-size-vertical: 1` on the container, NOT `VerticalScroll`, which is focusable and binds the arrows. **`Static` + `max-height` + `overflow-y: auto` CLIPS**, because a `Static`'s `virtual_size` follows its clamped box; the widgets' own `ROWS` windows are the bound. **The usable width is 19, and 18 while the scrollbar is up**; `AgentPanel.WIDTH` lays out against 18.

**Three live figures ride the prompt's BORDER SUBTITLE** (batch 61), because a table hold has no upper bound and the raven pauses on every token delta.
- **The subtitle**, because `border_title` is the placeholder and it costs ZERO ROWS. Only the finished figure goes into the transcript, in the `system` role (`META_ROLES`, so `/copy conversation` excludes it).
- **`_busy` is a PROPERTY**, the one funnel for the clock across the four turn exits; `test_the_busy_flag_is_the_only_way_to_move_the_clock` fails if `_busy_state` is assigned outside it.
- **The rate is an ESTIMATE and says so with a tilde.** `StreamToken` carries no incremental usage and only THREE of the fifteen configured providers set `supports_stream_usage`, so an exact live figure would read `0 tok/s` forever on the other twelve -- D21's own failure mode. The completion line carries the exact count from `turn_output_tokens` and makes no token claim where the provider reports none.
- **`turn_output_tokens` is a THIRD instrument.** `turn_billed_tokens` is a spend meter and `turn_new_tokens` a size meter; dividing either by a duration is TECHNICAL_DEBT 9's misreading.
- **Updates are EVENT-DRIVEN first and timed second**, so `tui.animations: false` is cheap: the `set_interval` timer (`ANIMATION_INTERVAL`, paused while idle) covers only a long tool call and pre-first-token latency.
- **The modal pause is read off `len(screen_stack)`.** `_blocking_modal` calls `set_blocked` DIRECTLY, never through `call_from_thread`, because a quitting app has no message pump left (`test_quitting_during_an_attended_research_prompt_releases_the_worker`).
- **`from time import monotonic`, never `import time`**: patching `tui.app.time.monotonic` would freeze textual's event loop too.

**The prompt box is a `TextArea`** (`PromptInput`, `tui/widgets.py`, batch 54): it wraps and grows to four rows, then collapses on submit.
- **`priority=True` on the `enter` binding is load-bearing**, because `TextArea._on_key` turns `enter` into a newline and stops the event (`TestEnterSubmitsAndCtrlJDoesNot`, `TestThePromptBoxGrowsWithWhatIsTyped`).
- **`ctrl+j` carries the newline, and `shift+enter` is not claimed.** Textual's Windows driver asks for the kitty protocol since 6.6.0 and the parser and `PromptInput` handle `\x1b[13;2u`, but a terminal without the protocol still sends a bare CR, and the end-to-end press has not been observed here. `TestShiftEnterIsStillNotTheKey` pins the dependency facts. `alt+enter` is a dead end.
- **`value` is an alias over `.text`**, kept for the many test sites that assign it (`tests/BREAKING_CHANGES.md`).
- **`PromptInput.Submitted` is its own message type**, because `Input.Submitted` bubbles past a modal's handler to the app's.

`tab_behavior` stays `"focus"` (under `"indent"`, `TextArea._on_key` also swallows `escape`). A test that the box wrapped asserts on `max_scroll_x`, not on height, because an unwrapped box grows a horizontal scrollbar.

**Assignment is the API, typing is the user, and `load_text` is where they part** (batch 55). Setting `prompt.value` posts `TextArea.Changed` exactly as a keystroke does, so the suggestion panel keys off `PromptInput.load_text`, the one funnel behind `.text =` and `.value =`; `_replace_via_keyboard` is the wrong seam, because backspace does not go through it. `test_assigning_the_value_does_not_open_it` holds it.

**The suggestion panel owns the highlight because it owns the width** (batch 55). `SlashSuggest` exposes `chosen`, `move()` and `shown`; the budget stops at the first entry that would overflow, so the list stays contiguous, and the title counts what was DRAWN against what MATCHED. **The window is DERIVED from the selection** (batch 56): `_budget()` scrolls the least it can to keep the selection visible (`first = min(self._first, self._selected)`, then advance), and `visible` is the accessor for what is on screen. **A panel that changes SIZE** must `refresh(layout=True)` in `move()`, and `move()` is reached through `app.py` (`_change_suggestions(panel, apply)`, `SuggestionsMoved`) so the transcript's scroll is re-pinned. The title carries a range only when the list can scroll.

**`up`/`down` are ordinary bindings on `TextArea`; `enter` is not.** The panel overrides `action_cursor_up` / `action_cursor_down` and hands them back via `super()` when closed; shift+up stays a selection. `tab` and `escape` are gated by `check_action` returning **`None`, not `False`**, so the press carries on to the focus system.

**Two rendering traps** (batch 55): a `Static` RE-WRAPS a row already wrapped, so both gutters fit inside the wrap width and the outer `Text` carries `no_wrap` / `overflow="crop"`; and `Text.truncate()` on a wrapped line does nothing, so the ellipsis is appended. The pin sweeps every registered command without a pilot. **`matching()` lstrips**, so `"/copy "` closes the panel. **Past the first space, the command answers** (batch 84): `SlashCommand.complete(argument)` returns rows named for the WHOLE line; the split is on a SPACE only, and `_complete` sets `_completing` rather than posting, because the assignment it just made queues a `TextArea.Changed`.

**Prompt recall is on `ctrl+↑`/`ctrl+↓`** (batch 63). **`ctrl+p` is textual's command palette, bound `priority=True`, and must not be taken.** Both movers take the box's current text: a `current` that differs from what `tui/history.py` last handed out ends the old walk with the edit saved as the draft. The walk STOPS at the oldest rather than wrapping. `check_action` returns `None` so the footer greys the entry, and `remember()` is followed by **`refresh_bindings()`** on the empty-to-non-empty transition.

**The bottom border says which keys the panel spends** (batch 62). Not the title (the count holds it) and not the footer (`None`-refused bindings would sit there greyed). The hint shortens by STATE first (no `↑↓ move` with one match) and by width second, dropping whole parts from the LEFT. A border label is truncated at the widget's outer width minus six, and an unstyled border subtitle renders in `$primary`, so `app.tcss` styles it.

**ctrl+c is one key with two bindings, and `check_action` picks which is live** (batch 57): `Quit` at rest, `Press again to quit` while armed. **It must return `False`, never `None`**, or the first-listed binding keeps the footer slot with the wrong label; the footer test asserts on the drawn row. `refresh_bindings()` repaints. **`priority=True` makes `ctrl+c` reachable everywhere**, so the APP does the copy (`_copy_selection()`): ctrl+c copies when there is something to copy and starts a quit when there is not, so no sequence of copies ends the session. `ctrl+q` is textual's own priority quit.

**escape is the second key with two app bindings** (ROADMAP_v3 §61, CN8, batch 124): `close_thread_view` and `cancel_turn`, gated with `False` like ctrl+c, and **no `priority=True`**, so `PromptInput`'s suggestion-panel dismissal goes first. Precedence is suggestion panel, then thread view, then cancel. `cancel_turn` is `show=False`, because greying would need `None`, which keeps the key slot and shadows `close_thread_view`.

**An alias is a field on the command, and the LISTS stay canonical** (batch 57). `SlashCommand.aliases` plus a second index; `get()` falls back to it. `all()` and `names()` are canonical, and `matching()` returns alias rows only once a prefix is typed, so `matching("/") == all()`. An alias row is a synthesized `SlashCommand` carrying the alias as its NAME. Collisions raise at registration in both directions.

**Thinking has two forms and one closing path** (§38, O6/O8). `tui.show_thinking` (default `True`, defaulted in `tui/app.py`) renders reasoning inline as a bar-prefixed block; off, it collapses to `ThinkingIndicator`. Both end through `VenastineApp._end_thinking()`, which every non-thinking event calls. `_write_thinking_chunk` closes an open answer through `_close_answer()`, **not** `flush_stream()`, which would re-enter `end_thinking()` and drop the rest of the chunk. `/thinking [on|off]` persists nothing.

**The `venastine ›` label belongs to the TURN, not to an answer span** (§43, RM1). `_open_label()` draws it once above the turn's first model output (reasoning, text or a tool call); nothing inside the turn re-opens one, and the next `you ›` retires it. Pipeline tool lines carry `pipeline_tool` (styled as `tool`, classified CONVERSATION) so they cannot open one. Placement is a pure function of the role sequence in `_entries`, so `rerender()` re-derives it.

Two things in `tui/app.py` are load-bearing and easy to break silently:
- **`run_worker(..., exit_on_error=False)` + `on_worker_state_changed`.** Textual's default tears the whole app down on a transient worker exception.
- **Every permission dismissal path must put a boolean on the channel.** The worker blocks inside `_run()` on `permission_channel.get()`; a dismissal carrying `None`, or one that puts nothing, hangs it forever. §16's AC2 tests assert on the *dispatched tool*, not on the modal rendering.

**A modal's LAYOUT is part of its contract** (§46, EP1/EP3; batch 49). Asserting on `.visual._renderable.plain` tests what a widget was BUILT from, which a widget of zero height still reports.
- **Bound a scroll box with `height: auto; max-height: N`.** A `1fr` row inside an auto-height container resolves to zero, and `height: N` reports the content height upward anyway, which clipped the buttons.
- **`max-height` on a `Static` truncates without scrolling.** Bound a `ScrollBox` and put the text in an auto-height child.
- **Assert on the rendered REGION.** `test_every_modal_actually_draws_its_body` walks every modal in `_modal_cases()`; `test_every_modal_is_centred_bounded_and_styled` pins the 80×24 floor.
- **And on the BUTTONS.** `test_every_modal_keeps_its_decision_on_screen` requires every decision button inside its dialog and every option reachable, over a case table that includes content long enough to OVERFLOW.
- **The consent surfaces open focused on the DECLINING button.** `GrantPickerScreen` and `ProjectKindScreen` have none (escape declines), so they do not open on an answer. `Button:focus` drops textual's `reverse`.

### Agents (`agents/`, §18/§32)

An agent is a `.md` file with YAML frontmatter: a system prompt body plus a tool policy. `/agent
<name>` makes one active for the rest of the session, `spawn_subagent` delegates one task to one,
and `agents/manager.py` composes the scope for both. Five things a definition may say are
load-bearing, and only one of them can widen anything.

- **`spawnable` is mandatory at the harness tier** (§32 A3). `assert_spawnable_declared` raises at
  discovery, naming every offender, if one of our own files omits it; a user's or a project's file
  that omits it reads as `false`. **It is a REFUSAL since A16** (`docs/ROADMAP_v3.md` §62), not
  only a catalog filter: `agent_catalog_text()` lists only spawnable agents and `refusal_reason`
  refuses a spawn of anything else, so silence buys unreachability rather than invisibility.
  `/agent` still lists them all (it goes through `manager.names()`), and C6 still caps what any of
  them may do.
- **It answers a question about the INPUT, not about trust** (§32 A4, #69). `spawn_subagent` passes
  exactly one thing, `params["task"]`, as the first message of a FRESH thread. An agent whose body
  needs "the thread so far" would return a confident answer about the task description instead.
- **`spawn_targets` names WHICH agents a definition may spawn**, and it is a REFUSAL rather than a
  narrowing, because C6 alone hands back a degraded child (`plan` spawning `build` got a `build`
  without `write`/`edit`). Undeclared means every spawnable agent, `[]` means none, and a declared
  list composes by intersection, so nesting cannot widen it. `refusal_reason` refuses the spawn and
  `agent_catalog_text()` leaves the agent off the list (advertising what will be refused is D24).
- **A child's tools are its own ∩ the parent's, never a union** (C6), and `approval_overrides` union
  the same way (decision S2). Only `True` entries carry, and **BOTH sides are filtered** (A28), so a
  `False` in a child's frontmatter cannot overwrite the parent's `True`; `candidate_approvals` reads
  the same dict and is both the sign-off notice and the grant. `active_context` composes nothing and
  keeps its unfiltered copy deliberately (depth 0 has no parent). The VALUES are validated at parse
  time too, beside `use_memory` and `use_project_context`.
- **`max_steps` is the one frontmatter field that REPLACES rather than narrows.** Both call sites
  are `agent.max_steps or config.MAX_ITERATIONS` (`tui/app.py`, `agents/subagent_tool.py`) with no
  clamp, so a declaration above the ceiling RAISES it. An unusable value is repaired to `None` with
  a warning naming what it read (#45).
- **`max_steps` is also the one field that REPAIRS rather than skips** (A55, locked). Every other
  typed field in `_parse_md_file` warns and skips the whole file, including `model`, `provider` and
  the ELEMENTS of `allowed_tools`. The asymmetry is which way `None` reads: for `model`/`provider`
  `None` means "inherit the session's", so a repair would run the agent on a model nobody chose;
  half a whitelist is worse than no file. `AgentManager.active_context` and `child_context` are the
  single place `Optional[list]` becomes `ToolContext.allowed_tools`'s `Optional[set[str]]`.
- **`use_project_context` opts into the project's root `AGENTS.md`** (§44); **`use_memory` defaults
  to `True`** and is §21b's opt-out. Both are VALIDATED as booleans rather than coerced, because
  `bool("false")` is `True` and these are the fields a restrictive definition uses to opt out.

**Eleven ship, six of them spawnable** (§32 A12).

| agent | reached by | what a spawn would have to carry |
|---|---|---|
| `compactor` | `core/compaction.py` | a stretch of transcript |
| `initializer` | `project_init/generator.py` | a document manifest |
| `pipeline-reviewer` | `core/reasoning/review.py` | a finished `PipelineRun` |
| `grill-me` | `/grill-me`, one shot in the live thread | the thread |
| `plan` | `/agent plan`, shift+tab (`agent_cycle`) | the conversation |
| **`explore`** | **`spawn_subagent`**, `/agent` | — a task string IS its input |
| **`review`** | **`spawn_subagent`**, `/agent` | — a task string IS its input |
| **`build`** | **`spawn_subagent`**, `/agent`, shift+tab | — a task string IS its input |
| **`test`** | **`spawn_subagent`**, `/agent` | — a task string IS its input |
| **`writer`** | **`spawn_subagent`**, `/agent` | — a task string IS its input |
| **`general`** | **`spawn_subagent`**, `/agent` | — a task string IS its input |

`spawn_subagent` is unreachable headless (R16), so `with_catalogs` suppresses `## Available agents`
in all ten research passes; the SKILL catalog rides every pass because `load_skill` is callable
headless.

**Leaves, one branch, and a scoped superset.** `build`, `test`, `writer`, `explore` and `review`
are C6 leaves with no `spawn_subagent`; `general` is the only spawnable branch. `plan` keeps its own
`spawn_subagent` for interactive use and is not spawnable. A13 holds: an agent's whitelist must be a
strict SUPERSET of every agent it may spawn. **`plan` satisfies it by not being able to reach
`build` at all**, because the plan is the deliverable a person reads before anything is built:
`spawn_targets: [explore, review, writer, test]`, with `general` off the list too. `general`
declares no targets and is the superset of every leaf. The invariant is swept over the whole roster,
not asserted of two agents by name. The leaves name `read`/`write`/`edit`/`shell` although
`config.ToolPermissions` denies all four to everything (A15): `registry.schemas(context)` filters by
the same predicate, so nothing uncallable is advertised, and they work where an operator enables
file access.

**AGENTS RUN AS A TREE, AND THE PANEL THAT DRAWS IT CARRIES LIFECYCLE ONLY** (§47 NA9-NA18).
`core/loop.py` PARTITIONS a response: consecutive calls whose `ToolSpec` declares `parallel` run
together in a pool bounded by `SUBAGENT_MAX_PARALLEL` (3), and every other call stays sequential in
its original position. The live set is root + `SUBAGENT_MAX_PARALLEL` peers, each able to nest to
`SUBAGENT_MAX_DEPTH`. **`_busy` is unchanged**: it guards the TUI's TURN, not the spawns inside it.
**A group of one skips the pool and the gate entirely**, so a response with nothing parallel takes
the sequential path.

**SEVEN things were correct only because nothing ran alongside anything else**, and each is now
guarded: `GrantBudget.take()`, §23's sign-off memo, the loop's `authorized_call` (a per-FUNCTION
local), every shell's single pending-answer slot, `TuiActivity`'s stack, the panel's row ORDER, and
`core/compaction.py`'s re-entrancy flag, which is **per thread now and still a flag rather than a
lock**. The bare `_compacting` name is GONE rather than aliased: `if _compacting:` against a
callable is always true, so a stale reader fails at import. SQLite's busy timeout needed nothing;
WAL was added anyway. A comment that names the condition it depends on is what made the flag
findable.

**A batch's results are ordered by POSITION, never by the provider's call id** (NA11).
`_dispatch_parallel` keeps a list of `(call, outcome, failure)` in submission order, because a
provider that streams parallel calls without ids makes ids collide. **The adapter also defaults a
missing id** the way its Google sibling does, since the same id pairs `app._spawn_threads` to a
spawn line and `parent_call_id` to a stored thread.

`core/agent_activity.py` is how a shell sees the tree while it exists:

- **It is not a `LoopEvent`, and that is structural.** `spawn_subagent`'s handler runs inside
  `registry.dispatch()` with no yield point, and `run_agent_conversation` drains its own `_run()`,
  so the channel rides `response_channel`'s out-of-band route.
- **It carries a NAME and a DEPTH, never content** (§18/D6). Anything richer than lifecycle is the
  thing D6 declines to give.
- **`span()` is a context manager, and the `finally` is the point**: the exit runs when the child
  RAISES. Sink failures are contained both ways.
- **`activity=activity` on the child's `run_agent_conversation` is what makes depth 2 visible.**
  Depth comes from `ToolContext.subagent_depth`, never a second count.
- **A span carries `id` and `parent_id`, and an identifier is not content.** What a shell displays
  it reads back out of the ARCHIVE through `core/replay.py`, the same policy `/resume` uses.
- **The parent comes from a `ContextVar`, reset in the SAME `finally` as `exit`.** A token that
  outlived its frame would record the next sibling as a child of a finished run. A run submitted to
  an executor takes `contextvars.copy_context()` with it.
- **`bind()` is a THIRD call**, because the thread does not exist when the span opens.
  `core/loop.py` binds right after `ConversationMemory` is constructed; it is a no-op with no span.

**A panel row is armed with METADATA, never with arithmetic** (§47). `AgentPanel` rows carry their
thread as a Rich style read back through `Static.get_style_at`. `#agent-panel` has `padding-top: 1`,
so **the Nth content line is at y = N+1**; scan `panel.region.height`. The root row is armed too.

**`refresh_agent_panel` reads `self._memory`, never `self.memory`**: the property CREATES a thread,
and painting a panel must not start a conversation (same rule as `refresh_goal_banner` and
`refresh_todo_panel`).

**`TuiActivity.exit` removes by SPAN ID**, because two peer runs of one agent may finish in either
order; the test drives `enter`/`exit` directly. **All three mutators are LOCKED, and the stack is
posted as a SNAPSHOT** (NA16): `exit` and `bind` are read-rebuild-assign, so unlocked they resurrect
rows, and the UI thread must not iterate the list the worker appends to.

**The panel is ordered by LINEAGE, not by arrival** (NA17). `lineage_rows` keys its cycle guard on
row IDENTITY, because `span_id` defaults to `""`. **The INDENT is the walk, not `AgentRow.depth`**:
it returns `(row, level)` pairs where the level is the deeper of the walk's column and the row's own
depth, because a research pass opens its span at `context_depth + 1` without adding a spawn level.

**ctrl+g is the keyboard route to the sidebar's rows** (§47), through the same `lineage_rows` walk.
Below the live rows it lists the stored descendants (muted): the picker answers what can be READ,
the panel what is RUNNING. **The letter was chosen by elimination, and the test MEASURES it** against
`screen.active_bindings` with the prompt focused.

**ctrl+b stops a background session** (ROADMAP_v3 §49, SS2), chosen by the same elimination plus
the terminal's own claims (ctrl+h/i/j/m are backspace, tab, LF and CR; ctrl+s/q are flow control).
It is the one control kept usable while sessions hold the shell's commands, and `check_action`
returns **None** rather than False while nothing is running, so the footer entry greys instead of
vanishing.

**shift+tab steps the active agent, and only in the prompt** (ROADMAP_v3 §59, UI2 and UI8). The
binding is on `PromptInput`, because `Screen` binds shift+tab to `focus_previous`. `check_action`
returns **None** when `agent_cycle` has nothing beside the default, so the press falls through to
reverse focus. The cycle is config.yaml's `agent_cycle` (UI5) with the plain harness first (UI6),
and it switches through the same `_switch_to` as `/agent`; a running turn keeps its agent.
**`/forget` alone opens `MemoryPickerScreen`** (UI1): every row unticked, and a `ConfirmScreen`
focused on No (UI4). `/forget <id>` still does not confirm.

**ctrl+b stops the SESSIONS and escape stops the CONVERSATION** (ROADMAP_v3 §61, CN9). Escape reads
the live `CancelToken`, not `_busy`. A cancel during the session wait ends the WAIT and leaves the
sessions running, with results held for the next message (SS19).

**A message sent during the session wait gets a turn of its own** (ROADMAP_v3 §49, SS2 as amended).
Between replies `_hand_to_wait` takes it and `on_turn_finished` starts its turn; during a wake reply
it is refused. `_wait_phase` and `_handed_message` change under `_wait_lock`, taken before the
manager's lock, and a batch taken in the same instant goes back with `SessionManager.put_back`. The
CLI's `_await_sessions` returns a `_WaitEnd`; the commands the TUI holds are refused there by
`cli_commands.REFUSED_WHILE_WAITING`, which an AST test holds to the TUI's `refuse_if_occupied`
sites.

**The permission modal names the asking run, and the harness fact is written LAST.** It reads the
open span through the ContextVar, says nothing at depth 0, and uses `asking_agent` (not `agent`,
which `spawn_subagent`'s `request_payload` uses for the agent about to be SPAWNED). **It is written
after `payload.update(request_payload)`**, so a tool cannot overwrite it (§42 RA6). All three
surfaces that can be asked from inside a run carry it in BOTH shells: the permission modal, the
sign-off and `ask_user` (`tui/screens.py`'s `asker_label`, `#permission-asker`). `ask_user` writes
the keys itself rather than via `_obtain_approval`, because `core/interaction.py` is a stdlib-only
leaf pinned by `tests/test_interaction.py`.

**A `spawn_subagent` line is armed with its CALL, and resolved at PRESS time** (§47).
`app._spawn_threads` maps call id to thread id from **three sources**: the agent stack while the
child runs, the tool result (`subagent_thread_id`) once it finishes, and `storage.child_threads()`
on a resumed conversation.

**`opens_thread` is declared on the `ToolSpec`, not matched by name**, so `core/replay.py` and the
TUI cannot disagree about which lines are clickable. It defaults to False.

**A SESSION line is armed the same way, and the slot carries WHICH KIND** (ROADMAP_v3 §49, SS14).
`shell_background` and `shell_monitor` declare `opens_session`, and consumers ask
`registry.opens(name)` → `("thread",)`, `("session",)` or `("call",)` (§55 TR7). A `ReplayEntry`'s
fourth slot carries `(kind, call id)`. **`app._session_calls` has ONE source**, the tool result
(D20), and is only an optimisation: the manager answers a live session and
`core/session_view.stored_entries` rebuilds a finished one by call id.

**`registry.opens()` has no empty answer since §55 TR7, and the gate is the call id.** Every call
opens ITSELF: its whole command and the result. **`OPENS_CALL` is answered without a registry
lookup**, because a runtime-registered MCP tool or a removed tool is unknown to the registry and
still has a stored result. **There is no exception list**, including the two `DIFFED_TOOLS`.

**Two side tables on the transcript, one rule.** `_links` and `_opens` are both keyed by entry
index, dropped by `reset()` and replayed by `rerender()`. A link opens a BROWSER and a call opens a
PANE; a thread and a session share `_opens`. **A `reset()` test has to REDRAW before asserting, and
the new lines have to reach the same INDEX the old entry held.**

**The read-only thread view is a SWITCHER in `#main`** (§47). `#sidebar` lives outside `#main`, so
it stays live while a stored run is on screen. Both panes stay mounted; only `current` changes.
**A hidden pane measures 0, so both panes write at the width of the one on screen**:
`Transcript._region_width` borrows the on-screen sibling's width per write, and the `write` funnel
hands RichLog the width RichLog itself would have chosen. Passing the region as `width=` switches
off RichLog's shrink (the pins run under monokai), and a pilot's `app.console` stays 80 wide: set
`app.console.size` in any width pin.

**`_viewing` is the one fact; everything else is derived from it**: the switcher's `current`, the
crumb, the prompt's `disabled` flag and the escape binding. It holds a UUID for a thread or a tuple
for a session (SS14); `_viewing_thread` and `_viewing_live_session` are the accessors, and a session
gets its own pane (`#session-view`).

**A session view polls the BUFFER, by character count** (SS14): the sink fires only when a session
MOVES, and the comparison is the buffer's own `total`, because a tail past its bound stops changing
length. It repaints once more on finish. **A rebuilt view is keyed by CALL id** (SS18), because a
session id is a per-process counter, and takes its command and rationale from the stored call.

**The trail is read from STORAGE, never from where the reader walked.** The walk carries a `seen`
set; a mutation removing it HANGS rather than fails, so a mutation harness needs a subprocess
timeout. **The poll reads the archive, and only while the run is live**; `on_agent_stack_changed`
starts and stops the timer, and redraws are gated on the entry count (count `reset()` calls in
tests). **View-only is enforced by disabling the prompt**, so `_cmd_new` has no close of its own,
while `switch_to_thread` (ctrl+t is an app binding) does; one test pins that ctrl+t stays live.
**Escape means one thing: back to the conversation**, and `check_action` keeps it off otherwise so
it does not shadow `PromptInput`'s slash-panel dismissal.

**The child's thread records its parent; the tool result is not a link** (§47). The edge is stored
on the CHILD's row in three nullable columns, with the call id making it specific. `"call_id"` joins
`_INJECTABLE_PARAMS` rather than riding in params, so a model cannot claim a line it did not make.
**The sign-off is the wrong source for a panel row**: a depth-2 `SUBAGENT_SIGNOFF` has no matching
completion signal.
### Skills (`skills/`, §19)

- **Activation pins the body into the system prompt** (K1). `load_skill` already returns any body on request, so activation is not about *reading* one — a tool result scrolls away and is subject to §21 compaction; an activated skill governs the session.
- **`additional_tools` is a declaration of need, never a grant** (K2). It cannot be a grant: `allowed_tools` is a whitelist that narrows and D14 forbids widening, so there is no configuration in which it adds anything. `SkillManager.missing_tools()` reports, and activation proceeds anyway.
- **Category folders; category is metadata, not identity** (K4). `_discover` recurses for skills and stays flat for agents. The name stays global, so `load_skill`, `/skill` and D18's collision rule are untouched by where a file sits — and two same-named skills in different categories still collide.
- **Active bodies are appended outside `with_catalogs()`** (K6) — see the progressive-disclosure note in ARCHITECTURE §4. This is the one cross-shell leak the design can have.
- **Schemas need no mid-loop refresh** (K7, settling ROADMAP_v2's Rev. 3 verification item). Activation happens between turns, and `_run()` recomputes `registry.schemas()` at the top of every call.

### MCP (`mcp_client/`, §17)

**The package is `mcp_client/`, never `mcp/`.** The project root is on `sys.path`, so a top-level `mcp/` shadows the installed SDK. Every SDK symbol lives inside this package so a version migration touches one directory.

**Pinned to `mcp==2.3.0`, EXACTLY.** Under a range, a minor release went red on main while every local run stayed green; `requirements.txt` carries the reason. config.yaml's `mcp_max_event_bytes` caps one streamed event. Moving the pin is deliberate. v2 is not v1: fields are snake_case (`.content` / `.structured_content` / `.is_error`), `Tool.input_schema`, timeouts are `float`, the exception is `MCPError`, and `Client(server)` replaces `ClientSession` + a separate transport CM. Reading v1 spellings against v2 doesn't crash — `getattr` returns `None` and every failed call silently looks successful.

**The manager task is required.** anyio binds cancel scopes to the **task**, and `run_coroutine_threadsafe()` makes a new task per call, so one long-lived `_manager()` task owns the connections. Since ROADMAP_v3 §120 (MC1) servers connect at once: each has its own long-lived task (`_serve`) that enters, parks and exits its connection; a force-cancel reaching the manager is passed on to every one. The rule: a context unwinds in the task that entered it (`RuntimeError: Attempted to exit cancel scope in a different task` means something broke it). A server that never answers is stopped at the manager's limit and the others are kept (MC2); one whose tool listing fails is closed by its own task (MC3).

**Two timeouts, both needed.** `read_timeout_seconds` cancels the request protocol-side; `future.result(timeout=)` only stops waiting. The margin makes the protocol one fire first.

**§37's edges (F1–F8).**
- SSE only by an explicit `"type": "sse"` (F5); a bare `url` stays streamable, and `_transport_for` returning a string vs a context manager is load-bearing and asserted on type.
- Teardown shares ONE wall-clock budget (`TEARDOWN_BUDGET_S`, F6), never exceeded (§120 TB1); servers that never confirm a clean close are NAMED in a WARNING. `_TrackClose` records only unexceptional exits, so force-cancelled sessions count as stragglers.
- The acknowledgement discloses autoApprove/cwd/disabled/env-key-names/header-key-names; `entry_digest` reads the raw entry. The store is versioned: legacy v1 stores read as unknown-everything once, and `remember_server` starts EMPTY on legacy (F3).
- The auto-approve notice is a WARNING (F4). Registration serves the connect-time catalogue (F8). `teardown_mcp(client, registry)` calls `unregister_all` after disconnecting (F7).

**MCP tools are allowed by default but require approval by default** (D28). The per-server `autoApprove` opt-out is a *base default* (`permissions.set_dynamic_approval_default`), never a `ToolSpec.approval_check` — `approval_needed()` ORs those and OR can only tighten.

**Tier precedence is harness > user > project** (D29) for MCP servers, agents and skills, because "project" means "arrived with a repo you cloned". `settings.json` keeps project-over-user, since the trust prompt shows its values verbatim. Precedence only breaks same-name ties.

**`mcp.json` accepts unknown keys** (unlike `settings.json`) so configs shared with Claude Desktop/Cursor work. Validation is by *connecting*; per-server failures are named and skipped, never fatal.

**A flag that is not a JSON boolean is refused, and the two flags are refused DIFFERENTLY** (A29). `_flag` never coerces (`bool("false")` is True) and reports that it could not parse; `autoApprove` falls to `False`, while an unparseable `disabled` makes the entry **UNUSABLE by name** (transport `unknown`, reason on the acknowledgement screen, server in `failures`).

**A composed tool name is validated and an invalid one is refused** (A30). Both halves of `mcp__<server>__<tool>` come from outside and the SDK constrains neither; `schemas()` is rebuilt every call (K7), so one bad name would make every provider request malformed. Refused rather than mangled: a renamed tool is one the model cannot name back. One warning per SERVER when the server half is at fault, one per TOOL otherwise.

**A tool's description, title and input_schema are bounded at the producer** (A31). Whitespace collapsed and capped at `registration.MAX_TOOL_DESCRIPTION_CHARS` (2000, not `MAX_CATALOG_TEXT_CHARS`), after the `[MCP: ]` prefix and `title` are composed in. The serialised schema is capped at `MAX_TOOL_SCHEMA_CHARS` (16384) and an oversized tool is refused.

**An MCP tool's whole result is bounded at `max_read_chars`, cut and never refused** (ROADMAP_v3 §84, A79). `_normalize` cuts the text and appends a note with the original size; the error path takes the same cut. A structured payload is kept whole if it fits in what is left and otherwise dropped with a note, never cut; the note says when the payload repeated the text (`_repeats`). A split word goes too (`fragment_end`, shared with A72 from `safety/policy_enforcement.py`), because the redactor runs after the cut and cannot match half a credential. One WARNING per cut or drop names the tool. Refusing would hide what an already-run tool's side effects produced.

**Redaction recurses.** `check_output_policy()` scans nested data, so `structured_content` is scanned; the fix is in `safety/policy_enforcement.py`, not at the MCP boundary.

**`_normalize` reports what it drops** (A32). A non-text placeholder is APPENDED to whatever text survived, naming the kinds the join actually skipped, with one WARNING naming the tool (a parameter for that reason). A structured error payload rides in the error STRING, because D23 promises one error shape.

**Nothing an output-policy pass alters is silent, and the redaction has an off switch (#49/#167).** Every altered dispatch result logs ONE WARNING naming the tool and what changed. Credential *shapes* (`password "…"`, `<password>…</password>`, `scheme://user:pass@host`) join the vendor tokens, applied to `param_digest` too. The shapes are OUTPUT-ONLY: `_SECRET_PATTERNS` stay `_input_leaf`'s whole vocabulary, because refusing a write whose content is a build file breaks the call the user asked for. `VENASTINE_REDACT_OFF` / `config.REDACT_TOOL_OUTPUTS` disable pattern substitution — never input refusals, never the depth-cap sentinel, never logging_setup's formatter; deliberately not a settings.json key (G7's reason).

### Reasoning effort

`effort=None` sends nothing, on every provider. `config.DEFAULT_EFFORT` is `"high"` (#139, owner decision), so the research pipeline runs at a stated effort. `MODEL_EFFORT_LEVELS` manages the risk: an entry mapped to an EMPTY list (the gpt-4o/gpt-4.1/gpt-3.5 family) is authoritative "takes no effort parameter", so `effort_for()` drops the default cleanly; an unlisted non-reasoning endpoint still fails loud, like `MODELS_REJECTING_SAMPLING_PARAMS`, and `--effort auto` is the off switch. Precedence: CLI flag > settings.json top-level `effort` > `DEFAULT_EFFORT`, with `tui.effort` winning inside the TUI; a TUI level validates against the mounted model only when a human named it (`_effort_named`), keeping #138's healthy-mount silence.

Anthropic's valid levels are **queried** (`capabilities.effort` on the Models API); everything else falls back to `config.MODEL_EFFORT_LEVELS`, where an unknown model ASSUMES `["low","medium","high"]` — optimistic and cached, which is why the empty-list entries matter. Google takes the table via `ThinkingConfig.thinking_budget`.

The pipeline carries effort like authorization (#139): every pass, every JSON retry, §20's reviewer and its re-synthesis inherit it, and `effort_for` validating per RECEIVING model makes ensemble rosters and critic routing safe by construction. **§47's `activity` sink is threaded along the same hops**, including `json_retry.retry_until_json` and the review consent walk down to `_refine`; both reach the model through `continue_conversation`, so there the sink is the ONLY way a subagent spawned inside them is visible.

`config.MAX_TOKENS` caps thinking **plus** response on current Anthropic models.

### Sampling parameters

Current Anthropic models reject `temperature`/`top_p`/`top_k`, and Gemini 3.6 Flash and 3.5 Flash-Lite ignore them (`config.MODELS_REJECTING_SAMPLING_PARAMS`). On `OPENAI`, a temperature is dropped whenever a reasoning effort other than `none` is sent, which is OpenAI's own rule and keys on the effort `call_model_stream` passes, not on model names (ROADMAP_v3 §87, A82). `_sampling_kwargs()` drops them with a WARNING.

**Nothing in the harness passes a `temperature` any more, and the WARNING is what keeps that safe.** Ensemble mode was the one caller; §10's revisit replaced sampling variation with a roster of different models, so `_sampling_kwargs` is now a **backstop** rather than a guard on a live path — the boundary the next caller wanting sampling variation will meet, and the warning is how that caller learns it cannot have it. The threading through `core/loop.py` stays for the same reason. Do not delete either as dead code: silence here is exactly how §10 came to be built, documented as working, and incapable of running against this harness's own default model.

### Ensemble mode (ROADMAP §10, as revisited)

**Diversity comes from different MODELS, not different sampling** (E1). `config.ENSEMBLE_MODELS` is a roster of `{provider_name, model}`; Pass 1 runs once per entry. N samples of one model agree most confidently on that model's systematic errors; prompt-framing variation was rejected because it turns omissions into systematic bias.

- **No new plumbing.** `_run()` calls `api_initialization(provider_name)` itself and `effort_for` validates against the receiving model, as §11 routes 3a/3b/6b to `critic_provider`/`critic_model`.
- **`config.yaml` only** (E2). `ensemble_models` is rejected from `settings.json` **by name** (R12's rule): a roster chooses providers, and a project's `settings.json` beats the user's.
- **N is `len(ENSEMBLE_MODELS)`** (E3). `ensemble_n` survives as a vestigial key with a WARNING.
- **Fewer than two DISTINCT `(provider, model)` pairs is refused** (E5). Counting entries instead of distinct pairs is a pinned mutation.
- **A failed candidate is named, traced and skipped** (E7). One survivor **degrades to the single-candidate path** (`ensemble_n=0`), the correct formula with nothing to compare against.
- **Candidate labels follow the SURVIVORS, never roster position** (E11).
- **Disagreement ROUTES a claim; it does not score one** (ROADMAP_v3 §90, A85, superseding E8). A factual claim asserted by at most half the candidates that produced text is `contested` in its `score_breakdown`, and D1 sends it to the 6a/6b loop whatever it scored, with `disagreement_feedback` giving 6a the count. **Entry only**: the loop keeps a claim for its tier, never for being contested. The score has no agreement term, so §10's byte-for-byte regression covers both modes. **Do not put a penalty back beside the routing** (#12). Non-factual claims are never contested (E9). `confidence.disagreement_penalty_factor` is a known key that warns and does nothing (E4's rule).
- **`score_claim` rounds ONCE** (E10), so the tier and the stored `raw_score` agree.
- **The record keeps every surviving candidate** (E13, #77). `run.candidates` carries metadata per survivor (`candidates_json` strips the text at persistence); Pass 3b sees all labelled candidates when ≥2 survive; artifacts are `01_candidate_N.md`, numbered to match the trace and `asserted_by_candidates`. A single survivor keeps `01_raw_response.md` byte for byte.
- **A pass failure is `pass_complete(ok=False)`, never a new kind** (E14, #115). The widget's `pass_completed(pass_id, *, ok)` makes the answer REQUIRED.

### Provider translation (`core/client.py`)

Provider wire formats exist in **exactly two functions**: `_tools_for_provider()` and `_messages_for_provider()`. Adding a provider means extending those, plus the branch in `call_model_stream` and the client construction in `api_initialization`, and nothing else. There is **one** call path (`call_model()` was deleted, #38). Tool schemas are always authored in Anthropic's native shape (`TOOL_SCHEMA` per tool file); translation happens at the boundary.

Anthropic, OpenAI-compatible (any `is_v1_compatible` provider), and Google are all fully implemented. The load-bearing differences are enumerated in ARCHITECTURE.md §4.7.

**D21 — streaming must not silently degrade token accounting.** `supports_stream_usage` is read from `providers.json`; all three streaming branches *raise* if the flag is set but the stream ends with zero usage. Do not soften this to a `getattr(..., 0)` default. **The flag has nothing to do with whether text streams.**

**A stream request that brings back no reply raises `NoReply`, and it is never retried** (ROADMAP_v3 §126, NR1-NR4), in all four branches and ABOVE D21. **An answer that says it is not `text/event-stream` and delivers nothing is refused quoting what it said**: `_keep_what_is_read` copies the first 64 KiB of the decoded body through `response.iter_bytes`, and at most 300 characters are quoted, redacted whole before the cut. **It is a copy, not a refusal on the header (the owner's rule)**, so a server that streams real events under the wrong type still works; do not move NR1 back to the header. **A stream that delivered nothing is refused** (on Google: no chunk carrying a candidate), and **a reply withheld with nothing kept is refused naming its word**. `NoReply` has no `status_code`, which keeps `is_transient` from retrying it; do not give it one. A test whose question is the REQUEST uses `pytest.raises(NoReply)`.

**A model that refuses the output ceiling is sent what fits, once** (ROADMAP_v3 §127, OC8). `max_tokens` ships at 32,000 and nothing clamps it to a model. `_open_lowering` opens every branch's request: on a 400/413/422 that `provider_errors.lower_ceiling` reads as the ceiling's, it resends once (a fitted window is not kept; a stated cap is kept for the session in `_output_ceilings`; no number means 16,000, kept), with `_resend_without_effort`'s rules: believed only if accepted, a second refusal raises the FIRST. anthropic's manager is entered through an `ExitStack`; google-genai's generator is `_Primed`, so a refusal lands where it can be resent; do not iterate it raw. `ModelResponse.ceiling` is what was sent, named by `output_ceiling(sent)`. `max_iterations` ships at 100 (OC9), and a test holds RB6's `MAX_ENTRIES` (208) above twice it.

**What the harness writes and reads under `output/<run>/` goes through no link** (ROADMAP_v3 §129, AW1-AW4). Every artifact goes through `output_writer._write_text` (`json_store.write_text_atomic`, `newline=None`) and report.pdf through `json_store.write_bytes_atomic`, so a link at the name is replaced, never written through. Do not add an artifact with a bare `open`. `run_folder` refuses a folder that is not where its name says (`protected_paths.named_in_place`), and `load_supplied` reads nothing from one that fails it. report.pdf is rendered with `url_fetcher=_fetch_nothing`.

**The provider store's launch never raises, and one bad row loses its own key** (ROADMAP_v3 §130, PL1-PL7). `entries()` reads row by row: an undecryptable key comes back empty and marked `provider_store.KEY_UNREADABLE`, unparseable settings come back empty. `NOT_FIELDS` is the one list of what is not a field. `create` publishes with `os.link`, which refuses an existing name; the loser gets `StoreExists` and opens the winner's. `prepare_store` and `migrate_legacy` catch everything and name it. A legacy file is imported and deleted only when `_provider_shaped` says every entry is a provider's.

**The inert tier refuses every whitespace but space and tab, a workspace may not contain the user config, and an MCP tool may not name the metadata service** (ROADMAP_v3 §131, SB1-SB4). `_SHELL_METACHARACTERS` holds `\n` and `\r`, and `_is_inert` refuses other whitespace on the command as given, because `_run_inert` tokenises it unstripped. `check_workspace` refuses a workspace containing `user_config_dir()`. An `mcp__` tool's arguments go through `_mcp_input_leaf` (no `METADATA_HOSTS` or `METADATA_NETWORKS` address); loopback and private addresses stay allowed, and built-in tools keep `_input_leaf`. A `nosec B603` comment on a route that hands the command to a shell names the shell.

**A preset is values in `config.yaml`, written through, and `custom` is a difference, not a preset** (ROADMAP_v3 §141, CP1-CP10). `config_schema.PRESETS` holds `default`, `hardened` and `permissive`, each a complete value for `PRESET_LEAVES`. `--preset NAME` and `/config preset NAME` go through `config_edit.propose`; `preset:` is the BASE and `preset_state` derives `custom (from <base>)`. `main._apply_preset` runs above `posture.apply_cli` and is the only moment a launch changes config under a process that bound it. `config_update.preset_fill` gives a newly added key the base's value. **A new protection that ships off is a decision about hardened**: `tests/test_config_presets.py` fails until it is a preset key or named in `OUTSIDE_PRESETS` or `HARDENED_LEAVES_LOOSE` with a reason. `core/presets.py` decides nothing.

**The container's own flags are posture, and `.venastine/` is hidden in it** (ROADMAP_v3 §132, CH1-CH6). `_docker_argv` adds `_hardening_flags(runtime)`, which reads `posture.current().container_hardening`, never `config`. Only `sandbox_no_new_privileges` ships on; the other three were measured to break ordinary workflows (on by default only what cannot break a setup). `sandbox_run_as_user` is `--user uid:gid` to Docker (`1000:1000` on a Windows host) and `--userns=keep-id` to Podman. `_venastine_hidden_mount` covers a nested `.venastine/` with an empty `--tmpfs ...:ro`, never a bind; its isdir and nesting guards stay.

**What a command may leave behind and how much disk it may use are posture too** (ROADMAP_v3 §140, CD1-CD6). `ContainerHardening.drop_mknod_setfcap` (on) adds `--cap-drop MKNOD --cap-drop SETFCAP`. `_docker_argv` mounts each nested repository's `.git` read-only from `protected_paths.nested_git_readonly_mounts` under `allow_git_writes` (three folders down, 20,000 entries, 32 mounts, no link followed). `posture.DiskBounds` holds the disk keys; `security/disk_guard.py` polls every 0.25 s and stops a command through its route's own stop (`_kill_container`, `_reclaim_tree`, the WSL kill, or a session's `kill`, recording `KILL_DISK` and `kill_detail`). SSH and host reads get no guard. The floor acts only on a disk that lost space since the command started. A poll is not a quota.

**Thinking is captured, persisted, and echoed back to the model that wrote it** (§38 O1–O3, as amended by §44 WS3/WS4). `StreamToken`/`LoopEvent` carry a `thinking_delta` beside `token_delta` for display. The Anthropic branch iterates the `MessageStream` rather than `stream.text_stream`; the OpenAI-compatible branch reads `reasoning_content` **or** `reasoning`.

- **`display: "summarized"` is sent EXPLICITLY**, because from Opus 4.7 onward the default is `"omitted"` and thinking blocks stream empty.
- **What is PERSISTED is the provider's own blocks, not the streamed prose** (WS3). `ModelResponse.thinking` is `{provider, model, blocks}`, read off `get_final_message()` into the nullable `MessageLog.thinking` column, because an Anthropic block carries a `signature`. `_to_neutral` adds the key ONLY when a row carried reasoning. `redacted_thinking` is stored and never rendered.
- **And it goes back on the wire, gated on the `(provider, model)` pair** (WS4). Anthropic's blocks lead the assistant content array. The OpenAI-compatible side is opt-in per provider (`echoes_reasoning` in `providers.json`). Google is unchanged.
- **Two providers show no thinking, by construction** (O2): `OPENAI`'s Chat Completions returns none, and `GOOGLE` deliberately does not set `ThinkingConfig(include_thoughts=True)` (an owner decision). Both SDK shapes are asserted against the REAL packages in `tests/test_sdk_conformance.py`.

**Gemini 3 signs its function calls, and the signature must go back** (ROADMAP_v3 §82, GS1–GS4). The GOOGLE stream records one block per call in `ModelResponse.thinking` (signature or null), and translation hands exactly that back to the same model, or Google's placeholder on the first call of a turn another model wrote. Do not drop the null blocks. **And do not go back to sending every `Schema` field**: `_GOOGLE_SCHEMA_VERIFIED` exists because `additional_properties` is refused and one refused key fails every declaration.

**The ChatGPT plan signs in and holds no key** (ROADMAP_v3 §83, CG1–CG24). Every read-modify-write of `chatgpt_auth.json` holds one OS lock across threads and processes, re-reads after taking it, and writes before returning, because each refresh spends the refresh token. A refresh refused as unusable ends the session; anything else keeps every token. The ID token is checked with RS256 pinned BEFORE a key is chosen. The sign-in returns to 127.0.0.1, so no hosted deployment offers it (CG1). `/model CHATGPT` uses the Responses path: the token function as the key, no SDK retries, reasoning handed back only to its model, dispatch on an event's `type` never its class, and a usage limit never retried. Launch and every switch ask about its sign-in, never its key (`credentials.missing_credential_message`).

**The empty assistant turn is dropped ABOVE the branch split (#13, #36).** `_is_empty_assistant_turn` filters once at the top of `_messages_for_provider`. **Both halves must be empty**: a tool-call-only turn has no text, and dropping it would orphan the `tool_result`.

**An image is a COLUMN, not a content block, and it never rides in a tool result** (ROADMAP_v3 §81, IM1–IM10). `view_image` hands the base64 to `memory.attach_image(call_id, …)`, written into `MessageLog.images` on the tool result's row; the result itself is one sentence. So the bytes never reach the output redactor (#47 holds without an exemption) and `content` stays a string. Only translation and the compactor's `_row_chars` read the column. **The three wires disagree, measured against the pins**: Anthropic puts the image inside the `tool_result`; OpenAI-compatible and Google get ONE harness-labelled user message after the tool batch, derived per request and never persisted (IM9), and a GIF on Google is a note (IM10). A provider not marked `accepts_images` (`is True`, A29) gets IM5's note. `RunInfo.images` is computed once in `_run_steps` and read by `schemas(images=)` and the handler; it defaults False.
### Research pipeline (`core/reasoning/`)

`orchestrator.py` sequences the passes; `base.py` is data only (`Claim`, `PipelineRun`); `confidence_scoring.py` is Pass 5; `pipeline_storage.py` persists runs; `output_writer.py` writes `/output/<run_id>/`. Prompts live as `.md` files in `prompts/`, loaded by `prompts/system_prompts.py`.

Invariants that look like simplification opportunities but are not:

**Passes, scoring and the 6a/6b loop.**

- **Each pass gets its own fresh thread.** Passes share distilled JSON, never raw history.
- **Pass 5, the gates D0, D1 and D2, and Pass 6c make zero LLM calls.** Adding a model call to any of them is a rearchitecture, not a fix.
- **The scoring formula caps before subtracting the assumption penalty**, not after.
- **Pass 6b does not re-run Pass 4.** Assumption-flagged claims exhaust retries and end at the tier they scored, marked `loop_exhausted`. Known design gap, not a bug.
- **D2 keeps the tier Pass 6b scored** (ROADMAP_v3 §105, XR1). Running out of rounds is `loop_exhausted`, not a tier. A flagged claim's reason is `confidence_scoring.limiting_factor`, and the "Where the evidence is thin" section (`core/reasoning/thin_evidence.py`) is added AFTER the §20 review and before the run is stored.
- **The annotated draft is derived when the files are written, and never changes `final_report`** (ROADMAP_v3 §110, AD1/AD2). `report_style` only picks which written file is `report.md`, and every shell reads `annotated_draft.shown_report`. A mark goes at the end of a sentence, never inside code, a fence or a table cell; an unplaced claim is listed under a count, never dropped. AD3 waits on §115.
- **What a claim rests on is recorded by Pass 2 and SHOWN, never scored** (ROADMAP_v3 §111, DG1, DG2, DG4-DG10). `depends_on` is a `Claim` field; `claim_graph.clean_edges` drops bad links and traces them (B5). The premise floor is DERIVED each time a view is drawn (`claim_graph.derive`), because tiers change after Pass 5: do not store it on the claim or let it move a score (DG3 waits on §115). `claim_graph.html` (`claim_graph_page.py`) runs ONE inline script, pinned with its style by SHA-256 in a Content-Security-Policy: edit `_STYLE` or `_SCRIPT` freely, but never add a second script, an inline style attribute, a remote load or an `innerHTML`. It is dark by default (DG10).
- **What a research run could not read is a record in code, and it asks only where someone can answer** (ROADMAP_v3 §113, WT1/WT3/WT5/WT6). The corpus keeps every failed `fetch_url` beside every text it holds (`note_failure`, `note_obtained`), and `wanted_sources.entries` derives the record; it changes no score. The pipeline asks through its `ask=` channel (`interaction.SOURCES`, declining default: proceed) after Pass 1 and after Pass 3a, each ONCE, saved in `run.source_asks`. `ask=None` and `unattended=True` record the question and go on, and neither makes the `supplied/` folder. The harness reads `output/<run_id>/supplied/` (PDFs in the isolated child) onto `RunAuthorization.supplied`; `read_source` reads only that map, offered only where it is non-empty. Do not give it a path or hand a pass `read`. **A scout (WT2) is a new run's mode, never a setting**: status `scouted`, `scout: true` in its resume point; test `point.scout is True`, never its truthiness. **The claims to ground again after Pass 3a are the ones the question listed (`citing`)**. A matched file is held under its address too, never over a fetched page; an ambiguous one matches nothing.
- **The payload boundary declares the type of a container's MEMBERS, not just the container** (§66, A25). `payload_validation.py` types `entities` and `asserted_by_candidates` members and every `per_claim_flags` VALUE, because Pass 3a sorts and Pass 5 hashes them. **A boolean is not a number here**, **nor is a non-finite number or an integer too long for a float** (ROADMAP_v3 §117, NF1, NF3). `payload_validation.finite_number` is the ONE definition: `_of_type` refuses what it rejects and `source_scoring._as_number` is it. `normalize_url` returns an unparseable URL as sent (NF2). Members nothing reads (flag strings, Pass 3c's `gaps`) stay untyped (B4).
- **The 6a/6b loop counts the ROUND, not the revision** (#74). `retry_count` is incremented for every claim still in `flagged` after Pass 6a returns, which REPLACES a per-revision increment; otherwise a claim 6a omits never exhausts. `flagged` only shrinks, so every claim in it exhausts on the same round.
- **The loop's re-tiering is scoped to its own batch** (`run_confidence_tiering(..., claims=flagged)`), or a claim finished at D1/D2 is re-tiered while `_apply_fallback`'s annotation stays.
- **And so is everything else a 6b round does** (§66, A26): the ids, the apply and the RESCORING. An entry outside the batch is dropped and TRACED. **Narrowing `claim_ids` alone does not fix it**, because B5 lets a partial id mismatch through.
- **§20's review runs AFTER final synthesis, and the report it regenerates is NOT re-reviewed.** A transient REVIEWER failure, or a failed re-synthesis after accepted corrections, is contained: traced skip, pre-review claims restored, and **the run still completes**. Only a failure escaping the stage records `status='failed'`. Both halves are test-pinned.
- **`_synthesis_input` is a function, not a string built once**, so a re-synthesis reads the corrected claims.
- **`vars(c)` serializes `Claim` at every site** — find them with `grep -rn 'vars(c' --include='*.py' .`. Adding a nested-dataclass field to `Claim` requires migrating *all* of them to `dataclasses.asdict(c)` in one change.

**Source scoring and the corpus.**

- **§45's source scoring MULTIPLIES the grounding component; it is not a fourth weighted term.** `grounding_component = GROUNDING_WEIGHTS[status] * max(SOURCE_QUALITY_FLOOR, q_max)`, with `q` = `authority × similarity`, which leaves the unscored formula LITERALLY unchanged (E8 is why).
- **`sources_scored` is PASSED to `score_claim`, never inferred**; `weights` defaults to the module's constants for the same reason.
- **`AUTHORITY_FULL_CREDIT` is not redundant, and `SOURCE_QUALITY_FLOOR` is not 0.4.** The domain table is a ranking, not an evidential scale, and `0.5*0.4 + 0.35` IS the MEDIUM threshold. Both are pinned by a sweep in `test_confidence_scoring.py`; check against `TIER_THRESHOLDS` before moving either.
- **`_ground_and_score` is the ONE seam both grounding sites cross**, and the only writer of `run.source_documents`. Its `claims` argument narrows the apply AND the rescoring, and only the 6b caller passes it (A26).
- **The source corpus is a SECOND SINK on `_translate`, not a change to it**; §26's rule that a successful tool result body never reaches the UI holds. Scoring is silent on a clean payload, which `test_pipeline_trace_contains_expected_lines_in_order` depends on.
- **`confidence` and `source_scoring` are TOP-LEVEL settings sections, and an out-of-range value warns rather than raising.** `_NESTED_SETTINGS` supports one level. Unknown KEYS still raise.
- **The corpus holds a fetched document's parts BY POSITION, by version** (ROADMAP_v3 §106, SO7). `_Version.spans` are `[start, text]`, sorted, disjoint and never touching; parts that do not meet are joined by `GAP` (`[...]`). Parts that disagree, or fetches with different digests, are two VERSIONS (SO6), at most `MAX_VERSIONS`, the first always kept. Do not go back to an appended string.
- **A research run's corpus takes each fetch's WHOLE text, and `fetch_url` serves the run's copy** (ROADMAP_v3 §106, SO1/SO3). `fetch_url.run(params, parent_run)` hands `RunInfo.corpus` its held window via `SourceCorpus.hold`, and in a research pass answers any held page from `copy_at` AFTER the URL policy, saying how old the copy is. `fresh: true` is the live page. Outside a research run nothing changed.
- **`quote_verified: false` needs the whole source held** (SO5): `SourceDocument.whole()`, otherwise a quote not found is None.
- **Similarity windows are CHOSEN from the whole held text** (SO2): `choose_windows` keeps `MAX_WINDOWS` ranked by rarity-weighted claim words, in document order.
- **`_store`'s `offset` distinguishes `None` ("this tool does not page") from `0`**, and `SourceDocument.next_offset` is in the SOURCE's positions, never in held characters (§51, PG7). The entry-side redaction STAYS because `arxiv_search` and `web_search` do not redact at the producer.

**Network tools.**

- **`fetch_url` pages from a HELD body, and the policy check runs anyway** (ROADMAP_v3 §51, PG5/PG6). `offset=0` re-fetches and refreshes a 300 s per-URL entry; `offset>0` reads it, so every page comes from one fetch (a re-fetch would splice two documents). `is_url_permitted` runs on EVERY call including a cache hit. `MAX_CONTENT_BYTES` is **not** a tuning knob.
- **`fetch_url` REDACTS BEFORE IT CUTS** (§52, RB1). `redact_output_text` runs once on the decoded body, above `_hold` and the slice. So `offset` and `chars_available` count REDACTED characters (RB3), and the tool logs its own warning (RB2).
- **`TTLCache` sweeps on write and caps its entries at `MAX_ENTRIES = 128`** (§52, RB5/RB6), derived from one pass's reach. Do not tighten it: an eviction inside a pass is PG5's splice. `set` pops before it assigns.
- **All three network tools' caches are cleared by an autouse fixture, and their keys carry the page** (§51, PG9).
- **A truncated abstract or snippet says so, and the caps do not move** (§51, PG8): `MAX_SUMMARY_CHARS` and `MAX_SNIPPET_CHARS` bound third-party text (#131).
- **"The caps do not move" forbids RAISING one, not adding more.** `arxiv_search` bounds authors (`_MAX_AUTHORS = 25`, with the flag, `author_count` and `full_authors_url`), `MAX_TITLE_CHARS = 300` and `MAX_CATEGORIES = 20` (flag only, **no route**: an over-long title is a malformed feed). Do not "complete the pattern".
- **`MAX_FEED_BYTES` is `arxiv_search`'s half of §31 (H7)**: `_call_arxiv_api` streams and drops the read the moment the cap is passed. 2 MiB clears the heaviest real feed by 2.5x; a cap below it is a false refusal. An oversized feed is refused and not retried.
- **Every HTTP byte this process moves goes through `_net_common`'s meter, or is on IO5's list** (ROADMAP_v3 §53, IO1–IO15). OFF at a 0 ceiling means no counting, no ledger file and no different HTTP stack (IO14). A new call site calls `_net_common.stream`/`_net_common.get`, or passes the event hooks, or is listed in `config.yaml`, `NOT_COUNTED` and `docs/SECURITY.md`. `NetworkLimitReached` is RAISED and no retry loop may swallow it (`provider_errors` finds it inside anthropic's `APIConnectionError`). Admission is before a call (IO11). Hooks, not a wrapped transport, because a wrapper breaks `HTTPS_PROXY`. `web_search`'s 21 kB per result is a measurement (IO15). The autouse `isolated_network_ledger` gives every test a timerless ledger.
- **`fetch_url` hands the model a page's TEXT, never its markup, and reads PDFs** (ROADMAP_v3 §92, PT1–PT10). The extractor (`_page_text.py`) is stdlib by the owner's choice. HTML is read to `fetch_max_html_mb`, a PDF to `fetch_max_pdf_mb`, other text 64 KB. A PDF is parsed ONLY in `tools/isolation`'s child, which redacts before it cuts. 200,000 characters are held, and the digest check keeps PG5's splice visible. `web_search` treats ddgs's `DDGSException("No results found.")` as empty and does not retry a rate limit.
- **`scholar.py`'s OpenAlex lookup is OFF by default and is the one network call outside the tool layer**, so it never appears in `granted_calls.json`. Its `fetch` is injectable and its cache is cleared by an autouse fixture.
- **Each answer from OpenAlex has its own rule, read in `_http_get`** (ROADMAP_v3 §107). 404 is no record, cached, lookup stays on; 401, 403 or a `daily_budget` 429 ends the run's lookups; another 429 waits its `Retry-After` (at least the backoff); 408, 409, 5xx and transport failures back off through `provider_errors.backoff_delay`. **A test of a status rule replaces `_net_common.get` with a real httpx response** (`test_scholar.py`'s `openalex` fixture), never an injected `fetch`. `OPENALEX_API_KEY` goes as `Authorization: Bearer`, only to `https://api.openalex.org` (OA1); a cause line quotes no query string (OA5).

**Resume, retries and events.**

- **`update_pipeline_run(status=...)` defaults to `None`, not `"running"`.**
- **A resume point is written at the END of a stage and nowhere else** (ROADMAP_v3 §98, RS2). `pipeline_storage.save_resume_point` is its one writer, through `_Progress.checkpoint(done=...)`. **A new stage owes a `done()` guard and a `done=` on the checkpoint that ENDS it**, after its last change to the run.
- **A pass reports its thread when the thread OPENS** (RS3), through `stream_deep_research_mode(on_thread=...)` and `_Progress.recorder`. `_note_thread` keeps one entry per thread; keep the post-pass `_record_pass_thread` too.
- **The failed pass keeps its thread** (RS4). Its stored answer becomes its first attempt; a thread stopped mid-request is resent by `stream_deep_research_mode(resume_thread=...)`, which answers any unanswered call first (`answer_unanswered_calls`). Do not start fresh, and do not hand it the spent retry budget.
- **`parse_json_response` takes a fence at either end, and nothing else after the value** (RS7).
- **A pass's corrective retry goes through the pass's own entry point** (ROADMAP_v3 §99, SR1-SR6). `_corrections` sends it through `stream_deep_research_mode(resume_thread=..., follow_up=...)`, so its tool calls show and its pages reach the corpus. Never route it through `continue_conversation`. `retry_until_json` drains one for §20's reviewer. A new pass function owes one `_Streamed` across its attempts and `checkpoint=` from `via()`.
- **A background spawn is a session** (ROADMAP_v3 §100, BG1-BG10). `spawn_subagent` with `background: true` hands the run to `shell_sessions.sessions.start_subagent`, which runs `_child_run` on its own thread in a copy of the caller's context and reports as a wake (SS5). It holds a slot of the session cap, its ids are `a<n>`, and it does not get the turn's cancel token (BG4). A new reader of the CLI's stdin takes `_StdinReader._read_lock` as `ask` does.
- **The pipeline is a GENERATOR** (§22). `stream_deep_research_pipeline()` yields `PipelineEvent`s; `run_pipeline_to_completion()` drains (same shape as `_run` / `run_to_completion()`). The test conveniences are `tests/conftest.run_pipeline` and `tests/conftest.run_pass`.
- **`_Progress.checkpoint()` is the only place a trace line is recorded** (§22). It persists, then yields every line appended since it last ran; persist-before-emit is deliberate.
- **An abandoned pipeline generator leaves `status='running'`** (§22): `GeneratorExit` is not an `Exception`.
- **A pass's `LoopEvent`s are TRANSLATED, not propagated** (§22 P2 as amended by §26). `PipelineEvent` is a separate, kind-discriminated type (P1), and `test_pipeline_events.py` fails if `LoopEvent` grows a TENTH field (eight payload fields plus `stop_reason`). `_run_pass` iterates `RunAgentLoop.stream_deep_research_mode()` and converts a chosen subset.
- **A truncated pass is detected AT the pass.** `_check_not_truncated` reads `stop_reason`: truncated with text traces and continues, with no text raises naming the pass. A JSON pass cut by `max_tokens` (ROADMAP_v3 §104) is used by `stream_until_json` only if it parses. The check runs BEFORE the JSON retry.
- **There is no default token budget anywhere.** A cap exists only if settings.json sets `max_token_budget`; explicit `max_total_tokens=None` is uncapped. Size reasoning reads `turn_new_tokens`/`last_input_tokens`, never the spend figure. **`last_input_tokens` is an ESTIMATE where no call has measured it** (ROADMAP_v3 §128, CX1-CX4): a fold or a call with no input count sets it through `record_input_estimate`, marked `input_tokens_estimated` (persisted as `last_input_estimated`) until `record_input_tokens` measures one. Both shells say `estimated`; keep the mark in the sidebar's change-guard.

**Reports, studies and authorization.**

- **The model table is GENERATED from the run store and never committed, and one row is ONE RUN SETUP** (ROADMAP_v3 §116, QA2). `--model-table` and `/research --models` build it on request. Figures are whole-run; a run whose attempts name different setups is left out and counted. Corrections are trace lines ending on `json_retry.CORRECTIVE_TAIL`. `runs_for_model_table` is tested on real SQLite in a child process.
- **`/research --help` and `-h` are help only among the LEADING flags, and the usage line is the registry's** (ROADMAP_v3 §116, QA1). `research_usage()` prints `core/commands.py`'s line. The short guide is `question_guide.short_lines()`, held by a test to `docs/ASKING.md`, the code and `config.yaml`.
- **A study's agent arms are matched to the RUN their case's pipeline made, and blinding is partial on purpose** (ROADMAP_v3 §115, ME3). `core/reasoning/study.py` is the case file and record (`<stem>.study/state.json`, never in the repository), `study_run.py` runs the cells and `study_grading.py` makes the packet. A `pipeline` cell is an unattended run with no grants and no §20 review, RESUMED if stopped. An `agent` cell takes its setup from that run's settings history and its budget from that run's tokens (`study.spent`); its spend is tallied by `usage_view` under `BASELINE_ID`. The baseline has its own entry in `passes_prompts` (`BASELINE_INSTRUCTION_SOURCE`, not the universal preamble, not in `passes_source_files`). `agent-pushed` is off by default. `blind()` removes only what the harness adds. The code-to-arm key stays in state.json. Held-out grades show only on `--held-out`, each showing appended to `held_out_shown`.
- **The orchestrator CARRIES a `RunAuthorization`, it does not interpret one** (§25). Which tools may be granted is `core/reasoning/authorization.py`; enforcement is `core/loop.py`. `authorization=None` means no grants and every gated tool hidden.
- **`run.granted_calls` IS the bundle's list, not a copy**, so the audit trail survives the failure path.
### Authorized tool use in the pipeline (§25)

Authorization is **two independent axes**, not a mode: a grant set (possibly empty) and an `ApprovalProvider` (possibly absent). Both absent is the default and changes nothing.

- **A grant covers only tools with no `approval_check`** (R2, `registry.grantable`). A per-call gate was never consented to by name; a signed-off subagent calling `shell` prompts its parent.
- **`spawn_subagent` is excluded from *every* grant path** (R4, `grant_policy=GRANT_NEVER`): approving a spawn *is* the §18 sign-off (#67).
- **Grant policy is declared on the tool, and both callers read it** (R13). `GRANT_ANYWHERE` / `GRANT_SIGNOFF_ONLY` / `GRANT_NEVER`, required on every static registration and enforced at import by `assert_grant_policy_declared`. The pipeline accepts only `ANYWHERE`; the sign-off accepts anything but `NEVER`. `GRANT_SIGNOFF_ONLY` has one member and no shipped agent declares it (`docs/TECHNICAL_DEBT.md` 83). A denylist defaulted an unknown tool to grantable (#133).
- **`candidates()` is empty on a default install, by design.** The population both grant paths serve is MCP tools, allowed-but-gated by default with no `approval_check`.
- **The SIGN-OFF path is empty for the shipped roster** (`docs/TECHNICAL_DEBT.md` 83). `candidate_approvals` intersects with the CHILD's reachable tools, and every spawnable shipped agent narrows `allowed_tools` to built-ins. **The subset picker is for operator-configured installs**; every shipped spawn shows the "needs no approval-gated tools" branch.
- **The ADVERTISEMENT filter reads the grant too** (R15, `schemas(…, granted=)` / `headless_hidden(…, granted=)` sharing `_answered_by_grant`). The question is "can anything *answer for this tool*?", because a grant is an answer given early (#156). **Three readers of `grant_policy` want different predicates:** `candidates()` and this filter ask *may an unattended run have this?* (`== ANYWHERE`); the loop's grant branch asks *does a name grant apply at all?* (`!= NEVER`). The branch must not apply the policy to a subject-keyed memo; `recall_signoff` returns a subset for a memo and `None` for a name grant.
- **`GrantBudget` exhaustion degrades to *asking*, not to failing.** One instance shared by reference across all ten passes. It is **not** consulted when deciding what to advertise: retracting a tool mid-run reads as the tool ceasing to exist.
- **A headless denial names its CAUSE** (#158): *gated by name, nothing can ask* (stop) versus *gated by these arguments* (vary them), because `callable_only` probes with empty params. No tool name and no notion of a path is in `core/loop.py` — `ToolSpec.grant_scope` and `request_kind` keep it that way.
- **A headless run cannot spawn at all** (R16). `spawn_subagent` never reaches a headless schema list; every run that can spawn has a channel, and `subagent_tool` forwards it (#159).
- **`ApprovalProvider` exists because `run_to_completion()` discards the `permission_request` event.**
- **The grant list is never persistable; the mode is** (R12). A persisted grant list could only remove prompts, and project tier beats user tier in `settings.json`. `research.granted_tools` is rejected *by name*.

The eight JSON-emitting passes go through `_run_pass_with_json_retry()`, which re-enters the *same* pass thread via `continue_conversation()` so the model sees its own malformed output. Passes 1 and final synthesis are plain text and use bare `_run_pass()`.

### Post-pipeline review (§20)

The pipeline can review its own finished output and correct it, one consented change at a time. Off by default (D9: `config.SUBAGENT_REVIEW`, `settings.json` `research.subagent_review`, `--review` / `--no-review`, `/research --review`).

- **The orchestrator invokes it; the shell supplies consent as data** (V3). `core/reasoning/review.py` owns what may be corrected; the pipeline decides when.
- **"Requested" and "can be asked" are two parameters** (`subagent_review` and `review`). `build_review_consent()` returns `None` on a non-tty stdin.
- **No consent route means nothing is applied** (V6). The review still runs and records.
- **The reviewer inherits the run's `RunAuthorization` unchanged** (V7) — same grants, same provider, same `GrantBudget` **instance**.
- **A refinement re-enters the reviewer's own thread** (V5, via `continue_conversation`) and touches only its own finding.
- **The reviewer opens a §47 span, like a pass.** ONE span over the whole call, retries included (`compact()`'s rule); the depth is derived from the context `run_review` builds. A refinement gets none.
- **Four consent outcomes, and only one can ever accept.** `reject_all` exists; an accept-all shortcut must not, since an injected "correction" needs one reflexive yes.
- **Every unclear answer is a rejection** — an unrecognised string, a callback that raises, a timeout, a dismissed modal.

### Compaction and pinning (`core/compaction.py`, §21a)

A long thread is condensed rather than left to hit a wall. Compaction adds a
`CompactionCheckpoint` row and **never edits the archive** — `storage.archive_history()`
returns every message ever written (§21 AC1), which is what makes an early, frequent
trigger safe.

- **The trigger is the window minus a clamped headroom** (WS5, reversing M1; TECHNICAL_DEBT
  39). `compaction.derived_trigger()` is `context_limit()` minus `headroom_for()`: the headroom
  is `COMPACTION_TRIGGER_FRACTION` (0.90) applied to the window, held at or above
  `COMPACTION_MIN_HEADROOM_TOKENS` (16,000) and at or below `COMPACTION_MAX_HEADROOM_FRACTION`
  (0.25) of it, so it is exactly the fraction from ~160k up. **There is no context-overflow
  handler anywhere in `core/`**: this number is the only thing between a thread and a provider
  refusal, which is why it carries the floor. The derived value is a DEFAULT and sits LAST: an
  explicit `/compact` override, a session `/trigger` bound to its `(provider, model)`, and
  settings.json's `trigger_tokens` outrank it through D27's per-invocation slot.
  `COMPACTION_TRIGGER_TOKENS` is the trigger only for a caller with no model in scope.
- **#89's pin cap follows the derived trigger, not the constant** (S11-06). `pin_measurements`
  takes an optional `(model, provider_name)` and resolves the trigger the way `thresholds()`
  does; `tools/builtin/pin.py` declares `parent_run`. The bare read is the FALLBACK (A22).
- **And a THIRD clamp: the dependent floor** (TECHNICAL_DEBT 42). `effective_compaction()`
  requires `warning_margin_tokens` and `keep_recent_tokens` to be STRICTLY below the trigger, so
  `derived_trigger()` floors at `max(margin, keep_recent) + 1`. **The floor is READ, through
  `effective_compaction()` itself; a literal here is a defect.** Below ~10,667 the value is the
  floor, not the share. Do not "fix" this by catching the `ValueError` at the call sites:
  compaction would then silently never run on that model.
- **`context_limit()` decides when every thread folds, so its sources matter** (WS6, WS10).
  Order: a REMEMBERED window (`core/model_windows.py`, written by `/window`, per `(provider,
  model)`) → the provider's own answer (`client.context_window_for`, primed before every send)
  → the normalized `MODEL_CONTEXT_WINDOWS` lookup → `DEFAULT_CONTEXT_WINDOW` (256k), warned. The
  remembered value outranks the query deliberately: a typed number is a statement about the
  deployment. The query falls back from `models.retrieve` to `models.list` for `vendor/model`
  ids. A missing window also sets `_input_budget()`, which gates `summarize_thread()`'s
  truncation.
- **The spend meter is optional; the size instrument is not.** The only cap is the user's
  `max_token_budget`. `ModelResponse.turn_billed_tokens` (running spend) and `.turn_new_tokens`
  (what this turn added to the thread) are unpriced counts; do not read either as a price or the
  spend figure as a size.
- **The fold boundary never splits a step** (M4). A summary that swallows an assistant message
  and leaves its `tool_result` rows is an HTTP 400. A turn start satisfies M4, and so does the
  row before any **assistant** row inside a turn (the archive is `user, (assistant, tool+)*`). A
  turn-aligned boundary is PREFERRED; a sub-turn one is used only when none exists.
- **Three floors bound what may be folded, earliest wins** (M5): the current turn, the last 3
  completed turns, and `keep_recent_tokens`.
- **The turn COUNT is a preference, the other two are absolute** (TECHNICAL_DEBT 39). A count
  cannot tell small turns from enormous ones, so `keep_recent_turns` applies while it still leaves
  something foldable and otherwise yields ALL the way to the size floors (one step at a time
  would fold a few hundred tokens and then answer `no-progress` forever).
- **The current turn's MIDDLE may fold** (TECHNICAL_DEBT 40). The request and
  `keep_recent_tokens` of recent steps stay VERBATIM and the middle folds; the request comes back
  through `pinned_through()` as ONE index in its `keep` list.
- **Chain is the default; rederive survives as the fidelity option** (M2, amended by an owner
  decision). A span that outgrows one call falls back to chain with a WARNING (#90), and one that
  outgrows chain truncates its oldest material with the cut stated in the instruction and the
  stored summary.
- **The summary is a synthesized leading `user` message and is NEVER persisted** (M8).
- **Turn counting is ARCHIVE-space, never view-space** (M11). The summary is a user message that
  is not a turn, so counting from `memory.messages` is off by one and in the wrong space.
  `ConversationMemory.completed_turns()` is the only source.
- **The watermark only ever moves forward, and that is enforced twice** — `compact()` skips
  before spending a model call, `save_checkpoint()` refuses the write. `latest_checkpoint`
  resolves by timestamp, so a backwards watermark would become the live one. The refusal runs
  holding SQLite's write lock (`BEGIN IMMEDIATE`, ROADMAP_v3 §122 CK1); never move the check
  outside that transaction.
- **Pinned rows inside the covered span are re-added verbatim** (M9).
- **M4's rule reaches the PINNED boundary too, and `pinned_through` is where** (#88). The `pin`
  call's own answering row is never pinned, so a watermark past the pinned region would leave an
  unanswered `tool_use`. Fixed at the producer; `_derived_view` must not drop unanswered calls.
- **A research pass compacts only at a hard backstop** (M6), near the real window. The backstop
  is `max(derived_trigger(...) + 1, window - margin)`, so it is structurally later than the
  ordinary trigger at every window (S11-04).
- **`context_limit()` warns once per MODEL, not once per call**, keyed on the model as
  `_headless_notices_shown` keys on the hidden set. `tests/test_compaction.py` clears the set in
  an autouse fixture.
- **The ratio is a character proxy and says so** (M10).
- **Notices travel on the ModelResponse AND as a `LoopEvent`**, because `run_to_completion()`
  discards non-final events. This is a rule (§20, §25).
- **A failed compaction is contained**: the turn completes, a `compaction_failed` notice says
  so, and since #136 it LATCHES once per turn (`_maybe_compact` returns before calling
  `compact()` again). The cheap outcomes (blocked, no-progress, reentrant) are not latched, and a
  test pins them at three evaluations.
- **`pin` is ungated deliberately** (D26): gating it would hide it on the CLI and in every
  research pass. Its interface is ordinal (`last_n` turns), because `MessageLog.id` is absent
  from the neutral message shape.

**`database.ensure_columns()` exists because `create_all()` never `ALTER`s** (M7). Additive
only; it warns rather than raises on a type mismatch. If it ever grows a `DROP`, the project has
outgrown it.

**Nullability rides along where SQLite allows it (#26).** A not-null column with a scalar
default migrates as `NOT NULL DEFAULT x`; a factory-default column lands nullable under a
WARNING. `pinned` and `kind` stay nullable on pre-#26 databases, accepted.

**The three public reads return plain dicts (#31), and `save_message` stamps
`last_activity_at` (#32).** `get_thread` / `latest_checkpoint` / `latest_thread_summary` copy
columns, the rule `_ordered_rows` states. `advances()` checks containment even when no checkpoint
exists yet (#27). The TUI picker caps at 200 and says so; `/resume <thread-id>` reaches older
conversations (#30).
### Durable memory (`memories/`, §21b)

`remember(content, scope)` writes a row that outlives its thread; an opted-in run gets
those rows injected as a context tier beside the project hub.

- **The fragment goes OUTSIDE `with_catalogs()`** (M13, K6), or a memory lands in all ten
  research passes. It is appended through `core.loop.session_tiers` (see §23).
- **Plain chat counts as opted in** (M13), or the feature would be invisible in the
  default shell.
- **An unresolved project means NO memories, not global-only.**
  `config_loader.get_project_path()` is `None` exactly when `initialize()` has not run.
- **`UserMemory.project_path`** (M12): D25 keys project memories to the resolved path.
- **Injection is capped and says so** (M14). `MAX_INJECTED_MEMORIES`, newest first, with
  "showing the 50 most recent of 73" in the fragment the model reads. **A cap of `0` is
  OFF, in both halves, and off is silent** (A51): `remember`'s `available_check` hides the
  tool and `prompt_fragment` announces nothing. One test asserts both halves together.
- **`remember` declares `grant_policy=GRANT_NEVER`** (M17, carried by R13): a durable
  cross-session write is the authority that outlives the turn somebody was watching (D26
  consequence 1, #67), for passes and subagents alike.
- **Removal is by id, never by substring** (M15).
- **CLI chat has an `ApprovalProvider`** (M16), so `spawn_subagent` and every MCP tool are
  advertised and promptable there. `None` on a non-tty, so piped runs stay headless.
  **Not `shell`**: it is globally denied like `read`/`write`/`edit` (`is_tool_allowed`
  reads `config.ToolPermissions()` first; D14 forbids widening; `settings.json` has no
  `permissions` section), so its approval apparatus and `security/sandbox.py` are
  unreachable until someone edits the harness's own `config.yaml` (audit #21).

### §29 — the CLI shell (N1–N8)

`main.py` reads stdin through **one** `_StdinReader`. There is no live `input()` in that module and a
test enforces it: `input()` is a second reader on the descriptor the approval pump already owns
(audit #100).

Two methods, and the difference is a safety property:

- `ask(prompt, timeout=None)` — the gated prompts. **Flushes** a real terminal's own buffer and then
  **drains** the queue first (ROADMAP_v3 §88, A83: `tcflush` on POSIX; `FlushConsoleInputBuffer` and one
  Escape key on Windows; never a pipe), because a line typed after a question timed out was answering
  *that* question.
- `readline(prompt)` — the chat prompt and the one-shot startup prompts. **Keeps** type-ahead, blocks,
  raises `EOFError` on Ctrl+D. Do not add a `drain=` flag.

**THE RULE IS "ONE READER AT A TIME".** Textual reads the same console from its own thread, so a
`_pump` parked in a blocking read before the TUI starts steals every keystroke, and `App.run()` never
returns (`disable_input()` joins a stuck reader; Ctrl+C is just another key event once
`enable_application_mode` clears `ENABLE_PROCESSED_INPUT`). Therefore:

- **`readline()` reads on the CALLING THREAD when no pump exists**; once a pump exists the queue path
  is taken, which keeps #100 fixed.
- **`main.py` hands the terminal over, by name, immediately before `run_tui`.** `_release_terminal()`
  latches the reader closed, so `_start()` refuses afterwards. It returns `False` if a pump is still
  parked, which is reported rather than asserted.
- **`readline_masked()` follows `readline()`** (ROADMAP_v3 §138, TK1-TK2). A new prompt before
  `run_tui` reads through `readline()` or `readline_masked()`, never `ask()`.

`ask()` is untouched: a deadline cannot be imposed on a read that cannot be abandoned.

**"Is someone at a terminal?" is `_stdin_is_terminal()`, never `sys.stdin.isatty()`** (ROADMAP_v3
§150, IC1-IC3). Windows calls NUL a tty, so `< NUL` passed every check. The helper is isatty() on
POSIX, and isatty() plus `GetConsoleMode` on Windows (`_is_console`, the seam tests fake). A stdin with
no descriptor keeps isatty()'s answer (IC2). `tests/test_stdin_is_terminal.py` fails on a
`sys.stdin.isatty()` or `os.isatty()` call anywhere in production code outside it.

The same release covers `replace_process`: on Windows a parked reader of ours would read the
**replacement's** keystrokes.

**Pre-mount notices travel into the app** (`tui.app.run(startup_notices=...)`). Anything printed
before Textual renders is erased, and `TranscriptLogHandler` attaches only at mount. This carries
facts `main()` established that the app cannot rediscover; a recomputable finding (a provider
warning) is computed in the app instead.

**The deadline belongs to the channel, not the kind.** `build_attended_provider(timeout=…)`: run-backed
builders pass `ATTENDED_APPROVAL_TIMEOUT_S`, `--init` passes `None`. The default is a
`_DEFAULT_TIMEOUT` sentinel resolved in the body, because an import-time default defeats
`conftest`'s `shrink_approval_timeout`.

**Every kind in `interaction.SAFE_DEFAULTS` must have a handler in BOTH shells.** The CLI's is the
`handlers` table at the end of `build_attended_provider`, published as `channel.rendered_kinds`; the
TUI's is the dispatch in `VenastineApp._ask_blocking`. `tests/test_cli.py::TestEveryKindIsRendered`
enforces both. A missing branch silently falls through to the kind's declining default (#7).

**Nothing runs before `parse_args()`** except building the parser. `--help` and a typo'd flag must
leave the filesystem untouched (#101). `_classify_legacy_threads()` runs below the early-exit
commands.

**Ctrl+C during a turn takes TWO presses** (ROADMAP_v3 §86, A81, amending §61's CN10).
`main._SecondPress` is the SIGINT handler for the user's turn and a wake turn alike: the first press
prints what a second would do, a second inside `TURN_STOP_CONFIRM_S` (held equal to the TUI's
`QUIT_CONFIRM_S` by a test) acts once, later presses are ignored. At the prompt one press exits, and
while waiting on sessions one press stops them.

**Tests type at the CLI through `cli_stdin`**, not by patching `builtins.input`. `FakeStdinReader`
records `prompts` and `timeouts`.

A mutation that strands a reader **hangs** the suite rather than failing it; the mutation harness
reports HANG as its own outcome.

### The shell gate (`§28`, G1–G7; routing and disclosure amended by `§46`, EP4–EP8; what `tiered` approves amended by `§48`, CE1–CE7; the container runtime amended by ROADMAP_v3 `§49`, SS22–SS24; declared network added by ROADMAP_v3 `§50`, NW1–NW5; a third backend added by ROADMAP_v3 `§49` slice 3, SS35–SS45; a fourth by slice 4, SS46–SS55; the harness-held secret store and SSH credentials by slice 5a, SS56–SS64; root commands by slice 5b, SS65–SS72)

Read §28's record before touching `security/sandbox.py`, `security/capability.py` or
`_shell_approval_check`, and §46's before touching where a command RUNS. The batch-by-batch
measurements behind each rule are in the DEVLOG; this section keeps the rules.

**Routing and disclosure (§46).**

- **INERT runs in the CONTAINER; only HOST_READ takes the host path** (EP5). INERT means every
  argument resolves inside the workspace, which the container mounts. HOST_READ names something the
  container cannot see, so it has one backend, and `auto_approved` never covers it. Docker being
  down falls INERT back to the host, reported as `ran_on: "host"`; the approval answer is unchanged.
- **`containment_for` and `run_sandboxed` are ONE decision written twice** (EP6). Change the routing
  in both in the same commit, or a command is approved as one thing and run as another (#157).
- **Every result says where it ran, and `shell.run()`'s error paths must not** (EP4). `ran_on` and
  `tier` are added at `run_sandboxed`'s routing sites; an `{"error": ...}` never ran anything.
- **On Windows the host path resolves its binary off the user's PATH, and this is disclosed, not
  fixed** (EP8). `_is_inert` rejects a path-qualified binary, and the notice reports the resolved
  absolute path. **Do not "fix" this by resolving from `AGENT_WORKSPACE`**: that directory is
  model-writable.
- **`SANDBOX_DOCKER_IMAGE` is a tag, not an identity** (EP7). The resolved image ID is logged once
  per process and containers carry `--label venastine.sandbox=1`.

**What `tiered` approves (§48, CE1–CE7).**

- **`tiered` asks about anything that may run code, contained or not** (CE1, amending G4). The
  capability is `CommandProfile.runs_code` (CE7), True for every non-INERT profile. **Do not add an
  interpreter list**: `pyth?n`, `echo x | python` and `find -exec` are the same call to a shell.
- **`contained` is the old rule under its own name** (CE2), applied in `_shell_approval_check` below
  the protected-segment check. Its constant is `capability.CONTAINED_MODE`, **never `CONTAINED`**,
  which is a containment value with the same spelling.
- **The fallback opt-in is honoured under `tiered` and `contained`; `always` beats it** (CE5, CE6).
  `unsafe_reasons()` follows the gate, and a test holds the badge against the gate in every mode;
  `contained` itself is on the badge (CE4).

**Container runtime (ROADMAP_v3 §49 slice 0, SS22–SS24).**

- **Two runtimes, one probe** (SS22). `security/sandbox._probe()` asks `docker info` first and Podman
  only when Docker is missing or not answering, once per process under a lock. `is_docker_available`,
  `_run_docker`, `docker_available` and `sandbox_docker_image` keep their names, because renaming the
  key would drop a user's value in `config_update.py`'s merge. **The CLI a route invokes is
  `known_runtime()`, which never probes**, so patched availability keeps Docker's argv under CI.
- **A Podman that cannot enforce the limits is not a runtime** (SS24). `_why_podman_cannot_limit`
  reads `info --format {{json .}}` and fails CLOSED; a `docker` that is really Podman
  (`buildahVersion` in `info`) is checked the same way.
- **The shipped image is fully qualified** (SS23), because Podman resolves short names through
  `registries.conf`.

**Declared network (ROADMAP_v3 §50, NW1–NW5).**

- **`requires_network` is OR'd into the one `network` fact, never an override** (NW2): it can only
  ADD egress, and **nothing new gates it** (NW3).
- **`security.sandbox.declared_network(params)` is THE coercion, and only literal `True` counts.**
  The gate reads the input before Pydantic validates it, and the param models use `StrictBool`, so
  `"true"` is False at the gate and a `ValidationError` at run time. **Do not widen either half.**
- **`contained` is the mode where the flag changes the approval answer**; under `tiered` a
  non-inert command already asks (CE1), so a test through `tiered` proves nothing.
- **The three tools share ONE description string** for the field (NW4, NW5), `shell.ShellParams`'.

**The `classified` mode (§56, JV11-JV20).**

- **It is the one layer that WIDENS, and only for a single contained command `tiered` would ask
  about** (JV11, JV12). **Do not route a compound command, a host read, the fallback, WSL or SSH to
  it.** `shell.classifier_key` is the ONE answer to "is the model asked".
- **A `reject` is enforced by the HANDLER**, because a `refusal_check` does not deny: `shell.run`
  and `shell_sessions._start` refuse through `classifier_refusal`. A verdict no longer held refuses.
- **Every verdict is held for the process, an error included** (JV14), because the loop calls
  `approval_needed` twice for one call. **Do not add a TTL** without solving that first.
- **The model gets the command and the project path; the person gets the numbers** (JV4, JV15).
  `core/decision_classifier.build_state` makes the state. The client lives in `core/` because it
  calls the network through `tools/builtin/_net_common`; its settings are frozen in the posture.
- **What the harness already knows about the network is not the model's to guess** (ROADMAP_v3
  §144, NK1-NK3). A declared `requires_network`, or a command `_needs_network` recognises, is
  networkedness 1 (`decision_classifier.known_network_verdict`, through `verdict_for`'s
  `network_known`), held like the model's verdict. **Do not add the declaration to the state.**

**The interactive shell (slice 2, SS25-SS34).**

- **The pty is made INSIDE the container**, by `script -qfec`, not by `docker run -t`. `-i` keeps
  stdin a pipe, and `_popen_session` takes its stdin: what §29 N1 forbids is inheriting the CONSOLE.
- **The echo is OFF and the pty is sized** (SS33); a 0x0 pty makes readline scroll long commands.
- **The prompt is a token this process minted** (SS34). With the echo off nothing marks a command's
  start, so a send waits for the NEXT prompt and requires it to settle. **Do not optimise the settle
  away.**
- **`send` always returns** (SS26), naming which of `ready`, `matched`, `quiet`, `bound` came first;
  only `ready` says a command finished, and `quiet` never pre-empts a `wait_for`.
- **A line over 4000 bytes is REFUSED, not sent**: a canonical-mode pty silently truncates at 4095.
- **Opening is approved as a SESSION, not as its first line** (SS29, SS32).
  `shell._interactive_approval_check` uses the STATED `interactive_profile` (runs_code, writes,
  measured). `_SHELL_MODE_GATES` holds each exempt tool to ITS gate by identity.
- **Two questions, one list** (SS25): the 4-live cap counts an interactive session and the post-turn
  wait does not. `_live_locked` takes the kinds; both shells' wait loops ask `waited_on`, never
  `live_for`, or an open shell spins the wait.
- **Its end is HELD, never a wake** (SS31).

**Root commands (slice 5b, SS65-SS72).**

* **A root command ALWAYS asks**, above both opt-ins, in every mode but `never` (SS65), because WSL
  is uncontained and the fallback opt-in sits above the capability rule.
* **The step fires on the DECLARATION or on the command TEXT** (SS67). `needs_root` is literal-`True`
  only, OR'd with a raw token check for `sudo`, `doas`, `pkexec`, `su`. It is a token check and never
  a parser (G2); `echo sudo` asks.
* **The token half never ARMS anything.** A password is supplied only for a DECLARED call, and the
  no-secret refusal reads `declared_root`, so a passwordless setup keeps working.
* **`-k` IS NOT WHAT KEEPS THE PASSWORD AWAY FROM THE COMMAND** (SS66 was wrong): under NOPASSWD,
  `sudo -S` reads nothing and the password becomes the command's input. The control is SS72's
  `exec 0</dev/null; ` in front of the command; `-k` makes one approval buy one authentication.
* **Sudo wraps the SHELL, not the first word** (SS69), so `sudo echo x > /etc/f` is root throughout.
  Argv mode is dropped on this path; a root command is never auto-approved anyway.
* **No stored password is a REFUSAL, not a prompt** (SS68), naming `wsl.<distro>.sudo` and the
  `/secrets set` line, or the form in `/ssh` for an SSH target (§149, `ssh.<target>.sudo`). There is
  no `allow_root_commands` key: the store's contents ARE the opt-in. `sudo_refusal()` is the ONE
  copy, read by the gate, `run_sandboxed` and `start_sandboxed`.
* **Every one-shot route has `stdin=DEVNULL`, or a PIPE carrying one line** (SS70, §29 N1).
* **With `needs_root` false, both argvs are byte-identical to `9048427`'s**, WSL and SSH.

**The secret store (slice 5a, SS56-SS64).**

* **`security/secrets.py` is the ONE place a plaintext lives**: scrypt -> AES-256-GCM at
  `~/.config/venastine/secrets.json`, opened by a master passphrase once a session.
  `AGENT_SECRETS_FILE` is the test seam, resolved at call time.
* **`Secret` has no `__str__`** (SS62). `str`, `repr` and `__format__` are `[REDACTED]`; it is
  unhashable, unpicklable, uncopyable and not JSON-serialisable; `reveal()` is the only way to the
  bytes, so `grep -rn 'reveal()'` IS the audit.
* **`maxmem` must be passed to `hashlib.scrypt`**, with the floor in `_scrypt_maxmem`; the default
  limit refuses N=2**15 with an error that reads like a bad parameter.
* **Everything that is not "still working normally" locks** (SS60), through one `lock()`: the
  command, quit, `atexit`, an exception escaping `guarded()` (Ctrl+C counts), any askpass refusal,
  and the store file changing on disk. **A refused AUTHENTICATION does NOT lock**; it quarantines
  that host's credentials (SS63) until `/ssh` replaces them (§149, ST42).
* **Value redaction is UNCONDITIONAL** (SS61), above `redaction_enabled()` in `redact_output_text`
  and first inside `redact_diagnostic_text`, the composition all five diagnostic sinks call. The
  redactor calls `security/secrets.py`; the values never leave it.
* **The order is live values, then vendor tokens, then shapes, in one place** (S07-05):
  `redact_live_values` matches exact substrings, so a pattern pass first would leave a remainder.
* **A new §23 AC1 request kind needs a branch in BOTH shells** (SS59), enforced by the parity test in
  `test_cli.py`. The CLI uses `readline_masked` on the ONE stdin reader (`getpass` reads stdin
  itself). `SAFE_DEFAULTS[SECRET]` is None, not `""`: an empty password is an attempt.
* **The askpass listener is NOT one-shot** (SS64); it bounds serves, because keyboard-interactive and
  password are separate methods.
* **Match prompt PREFIXES**: OpenSSH truncates `Enter passphrase for key '<path>': ` mid-path, and
  the password prompt has two forms (`user@host's password: ` and `(user@host) Password: `).
* **With nothing stored, the SSH argv is slice 4's, option for option**, pinned against `84c886b`.
  `BatchMode=yes` comes off only when this process holds a credential for that host.

**SSH (slice 4, SS46-SS55).**

* `backend: "ssh"` on `shell`, `shell_background` and `shell_monitor` runs on the active SSH target,
  behind `allow_ssh_backend` (frozen posture, ships false); targets are saved with `/ssh` (§149).
* **NOTHING on this route is auto-approved (SS48)**: `_within` resolves against the LOCAL filesystem.
  It is ONE explicit step in `_shell_approval_check`, above both opt-ins.
* The host key is PINNED and a changed key is refused. No trust prompt.
* With nothing stored, `BatchMode=yes` is load-bearing: an encrypted key with no agent would hang.
* There is NO argv mode (SS51): `shlex.quote` owns the one boundary, and `-F none` stops `ssh`
  reading a user config.
* **A kill does not reach the remote command** (SS53); the in-guest `timeout -k` is the bound, and
  `-tt` is not used because it merges stderr and CRLFs every line.
* `uncontained_refusal` is the one funnel for the gate, `run` and the session start handler, for
  both uncontained backends.

**WSL (slice 3, SS35-SS45).**

- **`_within` answers False for a link THIS platform cannot follow** (SS45), on every route. A
  component that `lexists` and does not `exist` counts as outside; "is a reparse point" is not the
  rule, because a OneDrive placeholder is one.
- **The user enables the backend, the agent picks it per call** (SS35). `allow_wsl_backend` is a
  frozen-posture key shipped `false`; `backend: "container" | "wsl"` is a field on `shell`,
  `shell_background` and `shell_monitor`. **`shell_interactive` deliberately has no such field.**
  `security.sandbox.declared_backend` is THE coercion: only the exact string `"wsl"` selects WSL.
- **The WSL branch is FIRST in `_route` and in `containment_for`, above `HOST_READ`** (SS38), so a
  host read asked for on WSL never runs through `_run_inert` on Windows.
- **A call that asked for WSL and cannot have it is REFUSED** (SS37), and `_unavailable_message`
  answers about WSL alone.
- **A protected segment is REFUSED on this route, not asked about** (SS40); here a write would
  succeed, unlike the container's read-only mount of `.venastine/` (§132, CH6).
- **The classifier learns NOTHING about WSL path forms** (SS39): every disagreement measured was the
  safe way round. **It rests on INERT running as a bare argv** (SS43), with `_SHELL_METACHARACTERS`
  rejecting `~` and `$HOME` as the second lock.
- **The scrubbed environment is load-bearing here** (SS42), because `WSLENV` carries named variables
  into the distro.
- **The workspace goes through `wslpath`, never through `wsl.exe --cd`'s own translation** (SS44):
  `--cd` with an untranslatable path exits 0 in the Linux home.
- **No resource limits and no process group, by measurement** (SS44): limits belong to the WSL VM,
  and killing the Windows process kills the Linux children, so `WslSessionProcess` adds nothing.
- **An enabled backend is on the badge** (SS41), through `unsafe_reasons()` (UN3), when it is
  ENABLED rather than when it is used.

**Session foundations (slice 1, SS1-SS21).**

- **A wake is a harness-written USER row, marked by `MessageLog.harness`** (SS5), a column and never
  a role. **It must never carry a `tool_call_id`**: `pinned_through` would read it as an answered
  call (M4's HTTP 400).
- **`re2` is imported by `core/line_pattern.py` and nothing else** (SS8, AST-pinned); `re` holds the
  GIL for a whole backtracking match. The module accepts only google-re2 and keeps RE2's compile
  errors off stderr.
- **`_route` is both `run_sandboxed`'s ladder and `start_sandboxed`'s**, held against
  `containment_for` (EP6). **`_docker_argv` is the one container argv**: a session adds only
  `--sig-proxy=false` and an in-container `timeout -k`, and every container carries
  `venastine.process=<PROCESS_TOKEN>`. A session process gets `stdin=DEVNULL`, merged stderr and its
  own signal group.
- **The manager lives in `core/shell_sessions.py`** (D12) and refuses a start outside `consuming()`
  (SS17). **Every set of rows it posts is numbered, and the newest wins** (ROADMAP_v3 §121, SN1):
  `_snapshot_locked` builds rows, `_post` drops an older set, and the TUI compares numbers again
  where it draws. A failed start is pruned like a finished one (SN2).
- **The wake text is built in `core/session_wake.py` through the real `check_output_policy`, and
  the producer redacts what it STORES, before every cut** (A23). That covers the wake, the rebuilt
  view and `_kill_report`; `OutputBuffer.page` takes `clean` so model-facing paging reads redacted
  text while the monitor still matches raw output. A pattern only matches what it can see whole.
- **What a session's VIEW shows lives in `core/session_view.py`** (SS14, SS18), through
  `check_output_policy` under the originating tool's name. `live_entries` redacts the whole buffer
  and then applies `tail_chars()` (A23).
- **`RunAgentLoop.wake_conversation` is a wrapper, not a second `_run`** (`test_grants.py` walks for
  one), sharing `_conversation_prompt` with `run_agent_conversation`, and it takes the run's
  `authorization`, exclusive with `granted_tools`.
- **The five session tools are `shell` with a lifetime** (SS11, SS16). `shell_background` and
  `shell_monitor` use `shell._shell_approval_check` itself; `APPROVAL_BY_SHELL_MODE` in
  `security/permissions.py` is the set exempt from `tool_approvals`, checked at import by
  `_assert_shell_mode_exemption`. Listing, reading and stopping need no approval.
- **All five are hidden wherever nothing would wake the run** (SS17), through `available_check`.
- **The owning thread is the injected `memory`'s, never a parameter.**
- **A kill the AGENT makes is its own report and wakes nobody**: `SessionManager.kill` returns what
  the wake would have said, and gives the claim back if the session outlives the wait.
- **A subagent SLEEPS INSIDE ITS SPAWN** (SS9) in `_sleep_for_sessions`, each batch a wake turn in
  the child's thread under the same prompt and grant; D6 is untouched. Past the wake limit the rest
  are killed and one final wake carries them (SS20). A child that RAISES has its sessions killed by
  SPAN id.
- **The CLI waits between turns** (`main._await_sessions`) with its prompt open (SS2 as amended).
  Ctrl+C there stops the SESSIONS, with results held for the next message (SS19); during a wake turn
  it stops them only after the turn (A21) and on a second press inside the window (A81). Quitting
  with sessions live confirms (SS6). `main._close_sessions` kills, records a row in each owning
  thread and sweeps this process's containers, before `teardown_mcp`.

**And from §28 itself.**

- **`SHELL_APPROVAL_MODE` is the gate, and the only one** (G3, ratchet removed). `tool_approvals` has no `shell` key, and an agent's `approval_overrides` keeps its one-way tightening through the context layer (D14). **Do not re-add the field.**
- **The argument rule must never parse** (G2). Every token after the first is read as a path.
  `_is_inert` is sound *because* it rejects metacharacters rather than understanding them; false
  positives are the designed error direction, and that is why `&&` is not a hole.
- **`_SHELL_METACHARACTERS` is closed under shlex, and that is the whole point** (Q1, Q5). The
  classifier reads `.split()` tokens and `_run_inert` execs `shlex.split()` tokens; space and tab
  split both the same way, other whitespace is refused (§131, SB1), and `'`, `"` and `\` are
  rejected, so the raw tokens ARE the executed tokens. **Removing a character from that class
  re-opens #157**, and `TestTheTwoTokenisersCannotDisagree` says so.
- **The security posture is bound ONCE, at import, and frozen** (UN1). `security/posture.py` reads
  `config` and the environment exactly once. **Do not reintroduce a call-time read**, and do not
  call `override_for_tests` from anything that ships.
- **No module may read the posture at IMPORT time** (UN2), because `apply_cli()` runs inside
  `main()`. **The guard is LIVE on a `--preset` launch and dormant on every other** (ROADMAP_v3
  §141, CP9), pinned by `TestThePresetFlag` in `test_cli.py`; otherwise the source scan in
  `test_posture.py` is the one pin, so keep `apply_cli()` first among readers.
- **`unsafe_reasons()` is the ONLY description of the posture** (UN3): banner, launch WARNING and
  TUI badge all read it.
- **`_within` fails closed** (Q3). Unresolvable means "outside", which means "ask".
- **`profile.measured` gates every containment branch** (G5): an unmeasured profile answers `False`
  to every capability question.
- **`classify_command` must stay total**, beyond the isinstance guard (Q3): it runs on unvalidated
  model input inside the approval check.
- **A message that names `allow_insecure_sandbox_fallback: true` says FIRST what it does**
  (ROADMAP_v3 §116, QA4): `sandbox.HOST_FALLBACK_ADVICE`, after `CONTAINER_ADVICE`, one sentence for
  all three messages, and a test fails on any other literal in shipped code that names the setting's
  `true`.

`shell_approval_mode` is rejected in `settings.json` **by name** (G7), the way R12 rejects
`research.granted_tools`.
### Thread summaries and cross-thread references (`§21c`)

`compaction.summarize_thread()` distils a whole thread and stores the result; `/summary` shows one,
`/ref` attaches another thread's to the current conversation as a prompt tier. Built from §21a's
parts — the compactor agent, `_summarize`'s length-checked retry, `_as_text`, `advances()`.

- **A `ThreadSummary` is NOT a `CompactionCheckpoint`, hence its own table** (M18). A checkpoint
  *changes what the model sees* (`latest_checkpoint` feeds `_derived_view`); a summary in that table
  would silently compact the thread it describes.
- **`save_thread_summary` has no advance guard, and `save_checkpoint`'s is not cargo.** Do not copy
  the guard, and do not route a summary through `save_checkpoint`.
- **The summary target is ABSOLUTE (`config.SUMMARY_TARGET_CHARS`), not a strength ratio**, because
  a ref is a tier present on every turn of the referencing thread.
- **A thread already shorter than the target is stored verbatim, with no model call.**
- **Summaries read the ARCHIVE** (T3's reasoning); the test needs a REAL compaction.
- **Staleness is detected, not assumed** (stored watermark plus `advances()`).
- **`with_refs` goes OUTSIDE `with_catalogs()`** (M19, K6), or a ref lands in all ten research
  passes.
- **Refs are appended UNCONDITIONALLY, unlike memories.** An active agent must keep its attached
  references; this has its own test because the wrong edit looks right.
- **The cap REFUSES rather than dropping the oldest** (`MAX_INJECTED_REFS`). The fragment states the
  cap when it truncates (M14) and says the summaries are **not** this conversation's history.
- **`/summary` describes; `/compact` folds** (M20).
- **The CLI has flags and slash commands** (M21, amended by ROADMAP_v3 §89/A84): `--summary [thread]`,
  `--ref <thread>` (repeatable), `/summary` and `/ref`, all through the same `attach_ref` /
  `summarize_thread` the TUI uses.

### Live research view (§22)

`tui/app.py` forwards each `PipelineEvent` through `PipelineEventMessage` to `ResearchProgress`
(sidebar: passes as they start, tier tally keyed by claim, retry rounds) and the transcript;
`main.run_research` prints pass lines and trace lines as they arrive.

- **Neither shell may re-print `run.trace` at the end.** Every line already arrived as a
  `trace_line` event.
- **The panel keys tiers by claim id, not by counting events**, because 6c re-tiers a claim
  once per retry round.
- **A widget method named `_render` shadows Textual's `Widget._render()`** and breaks layout.
  `ResearchProgress._redraw` is named that way on purpose.
- **Test doubles patch `stream_deep_research_pipeline` with generator fakes.** A plain-function
  double for `_run_pass` / `_run_pass_with_json_retry` / `_review_stage` is not an error under
  `yield from`: it iterates the string one character at a time and returns `None`.

### Research legibility (§26)

A run is readable while it happens.

- **`stream_deep_research_mode()` is the third generator/drainer pair.** A callback
  parameter was rejected (§23 AC1). `_run_pass` iterates the generator.
- **The response is RETURNED, never read off the terminal event.** `thread_id` is
  attached after the loop finishes, so `_translate` drains with `next()` rather than
  `for`, which swallows a generator's return value.
- **One translation site** (`_translate`), consumed by both pass entry points.
- **The param digest is redacted BEFORE truncation.** Truncating first cuts a credential
  below the length its pattern needs. **Three surfaces hold this rule**: this one,
  `tui/app.py`'s diff block (whole texts), and `fetch_url`'s paging (§52, RB1). A new
  place that CUTS model-facing text owes this check.
- **Streamed pass text never escapes, only its volume.** `pass_activity` carries a
  throttled running character total.
- **There is no step event, deliberately.** `_run()` has no step marker; a consumer
  counts `tool_call` events itself.
- **`D2` emits once per retry ROUND**, outside the per-claim loop.
- **Colour resolves from the `Theme` object** (`themes.role_styles`), because a `RichLog`
  renders Rich `Text` and cannot use `app.tcss`'s variables. Severity uses
  `warning`/`error`/`success`; identity uses the per-variant hues. A tinted theme may
  override a severity slot, with its reason in `themes.py`. Contrast floors (foreground
  ≥ 7:1, severity ≥ 4:1, identity ≥ 3.5 dark / 3.0 light) are pinned in
  `tests/test_themes.py` over **our fourteen**; integrity is checked for all
  thirty-five. A widget with no running app renders **unstyled rather than raising**.
- **A `Theme` slot can be `None`, and `role_styles` must go through `_palette`.** The
  command palette offers **thirty-five** themes (textual registers twenty-one in
  `App.__init__`); some have blank slots and `ansi-dark` / `ansi-light` use `ansi_*`
  names, **textual's vocabulary and not Rich's**. `SELECTABLE_THEMES` is DERIVED. A blank
  slot falls back to `theme.to_color_system().generate()`, **only** where a slot is blank
  (it changes hex case and is slow). `_tint` answers `None` where there is no RGB to blend
  toward, and the diff row then takes the severity colour as its foreground.
- **A bad style string is SILENT, which is why the test parses them.** Rich resolves an
  unparseable style to `Style.null()`; only `Style.parse` sees it. `styles_for` contains
  anything `role_styles` raises and warns **once per theme**.
- **`Transcript._entries` serves the replay and `/copy`.** `/theme` needs `rerender()`.
  Every write path goes through `_emit()`.
- **Nothing the transcript draws keeps a terminal control sequence** (S15-01). Rich and
  textual's `Content` keep ESC and C1. **THREE chokepoints**: `_emit` and the two delta
  entry points `_write_stream_chunk` and `_write_thinking_chunk`. **THREE stripper
  objects**: the delta streams need one held ACROSS calls, and answer and reasoning need
  separate ones because they interleave. The strip also corrects the wrap
  (`display_len`). Nothing is drawn in its place; `tui/app.py` records one INFO line per
  turn at `on_turn_finished` (so `Transcript.write*` never logs), and the first turn in a
  session that strips anything gets ONE system line saying so (#239), which a model
  cannot spoof.
- **`/copy last` is READ from that log, never tracked beside it.** `last_answer()` scans
  `_entries`; `reset()` clears it (§27 AC4, §43 RM2).
- **Two role sets say what `/copy conversation` is.** `CONVERSATION_ROLES`
  (`user`, `assistant`, `thinking`, `tool`, `tool_error`, `diff`) against `META_ROLES`
  (`system`, `warning`, `error`, `pass`, `pass_done`, `success`): an ALLOWLIST, held
  against `MESSAGE_ROLES` in `tests/test_themes.py`. `/copy all` is the superset (#140). A
  failed tool with no known call id writes `tool_error`, not `error`.
- **`/copy`'s clipboard route cannot be confirmed.** OSC 52 is fire-and-forget; `--file`
  is the route that provably worked.
- **The claims view is `ctrl+l`.** `Input` binds `ctrl+k` to `delete_right_all`.
  `ClaimsScreen` takes plain dicts, so every source shares one renderer.

### Thread legibility (§27)

Resuming a thread shows the thread, and a thread records what it is.

- **`core/replay.py` is the only place that decides what a stored thread looks
  like**, and both shells replay through it (T5). Whether tool results are shown is
  policy, not painting.
- **Replay reads the ARCHIVE, never the derived view** (T3). `memory.messages` on a
  compacted thread BEGINS with the synthesized summary, which must never render under a
  `you ›` label (M8). `list_threads`' preview reads the archive too.
- **Tool calls replay as one redacted line; tool RESULTS are skipped** (T4).
- **A live CLI turn prints what its replay prints** (ROADMAP_v3 §86, A81). `main._LiveTurn`
  observes `run_to_completion` and prints each model step when it FINISHES, through
  `core.replay.step_entries`. Never while a step streams, because a `retract` can only
  arrive then. The answer is read off the response, never assembled from deltas. Wake
  turns print the same way. `tests/test_cli_live_turn.py` runs a turn and replays it; the
  two must print the same lines.
- **`ConversationThread.kind` is a column, not an `extra_data` key** (T1), so
  `list_threads()` stays cheap. It is deliberately **not indexed**: `ensure_columns()`
  builds no index and `create_all()` adds none to an existing table, so `index=True`
  would differ between fresh and migrated databases.
- **The fresh thread per pass is the INVARIANT; the missing label was the bug.** Passes
  share distilled JSON, never raw history. Pass threads are hidden and recorded on the run
  (`PipelineRun.pass_threads`, T2), shared by reference like §25's `granted_calls`, so the
  failure path has them too.
- **The compactor is a FIFTH thread source**, labelled `subagent` with `spawn_subagent`
  and §20's reviewer.
- **Classification is separate from `ensure_columns()`, and idempotent** (§27 AC3).
  `pipeline_storage.classify_legacy_pass_threads()` runs at every launch in TWO TIERS
  (#82): every id named in a populated `pass_threads_json` is relabelled outright (the
  run's own record, authoritative over clocks); only runs with an absent, empty or
  corrupted column fall back to the time window. The window tier keeps the
  **finished-run** guard: a run with `finished_at IS NULL` contributes no window, because
  over-classifying hides a real conversation and under-classifying only leaves a
  straggler. Corrupted JSON falls back for that run AND warns naming it.
  **Tier 1 compares UUIDs, not strings** (A50). `pass_threads_json` carries dashed
  `str(thread_id)`; `conversationthread.id` comes out of the raw DBAPI as 32 hex
  characters. `_as_uuid_key` renders each RECORDED id as hex and answers `None` for a
  non-UUID; the column side is pinned by
  `test_a_thread_id_is_stored_in_a_spelling_str_does_not_produce`, not branched on. An
  unreadable recorded id costs that entry only and **must not** drop its run to the window
  tier. `TestTwoTierClassification` uses real UUIDs spelt both ways.
- **`param_digest` lives in `safety/policy_enforcement.py`**, beside `redact_secrets`.
  It redacts BEFORE truncating; a second copy is how that ordering regresses.
- **`/new` redraws, through the same reset** (§43, RM2). `_cmd_new` resets the transcript
  and per-thread state like `switch_to_thread`. The `_busy` refusal stays first, so a
  refused `/new` clears nothing, and the banner is REPRINTED (`_write_session_banner`),
  because a `/model` switch survives `/new`.
- **Resuming resets per-thread state.** `_last_run`, `_live_claims` and
  `_last_response` are reset on a thread switch. `Transcript.reset()` (not `rerender()`'s
  `clear()`) drops `_entries` too, or `/copy all` hands back the old thread.
- **The transcript is HELD, not queried, so a modal is survivable** (amending #104).
  `app.query_one` searches the ACTIVE screen, so a pushed modal shadowed `#transcript` and
  `_transcript` raised `NoMatches` from callers whose occasion IS an open modal
  (`on_log_record_message`, the startup workers' report handlers, `_timed_out_ask`). An
  exception out of a Textual message handler takes the app down. `on_mount` holds the
  widget; the query stays as the never-mounted fallback. A line written under a modal now
  LANDS. `#thinking-indicator` and `#prompt` are still queries, so their `NoMatches`
  guards are still load-bearing.
- **The held set is thirteen now**: `UsageLine`, `RavenPanel`, `GoalBanner`, `TodoPanel`,
  `ResearchProgress`, the read-only `Transcript`, the `ThreadCrumb`, the `#pane` switcher,
  the `#session-view` pane, the `SessionPanel`, the `#call-view` pane and the
  `NetworkLine`, with the transcript. A `permission_request` event is posted BEFORE the
  worker pushes its modal, so the first gated call was handled with a modal already
  active. Each is unconditionally composed, never remounted, with the query kept as the
  never-mounted fallback; a pane is held even with no cross-thread writer, so the rule has
  no asymmetry to check.
- **Narration is best-effort; the ANSWER is not.** `_blocking_modal` returns the raw
  dismissal value, and `None` on timeout is what `interaction.decode` turns into the
  declining default. A failure while SAYING a request timed out must not escape and be
  logged as the cause of the refusal.

### The response channel (`core/interaction.py`, §23)

**One way to ask a human anything.** `permission_channel` (§13), `ApprovalProvider` (§25),
`ReviewConsent` (§20) and §24's confirm prompts each used to re-derive what a dismissal carries,
what a timeout means, how shutdown releases a parked worker, and how a malformed answer decodes.

- **What is shared is `decode`, not the dataclasses** (J2). One function owning the declining
  default per kind makes §25's "the inability to ask is not permission to proceed" a property of
  the module.
- **`decode(request, raw)` takes the REQUEST** (J3): a `CHOICE` is validated only against the
  options offered, a `SUBAGENT_SIGNOFF` subset only against the candidates listed.
- **`decode(Request(kind), None) == SAFE_DEFAULTS[kind]` for every kind** (J4), pinned by a test,
  so `ask()` routes its no-channel and callback-raised paths through `decode`.
- **An unknown KIND raises; an unanswerable question declines** (J5).
- **Review decoding is STRICT** (J6): review is the only kind whose permissive failure *applies* an
  edit.
- **`ToolSpec.request_kind` / `request_payload`** (J7) carry the shape of the question, so no tool
  name appears in `core/loop.py`.
- **The sign-off memo is keyed by (tool, SUBJECT)** (J8): approving agent `a` must not authorise
  agent `b`; the same agent twice is still one prompt.
- **The two parameters stay two.** `review` stays separate from `authorization.provider` because
  `--review` without `--attended` is legitimate.
- **`_obtain_approval` returns (approved, grant).** A sign-off's answer is three-way — `None`
  refuses the spawn, `set()` spawns with nothing granted, a non-empty set grants those — so
  `interaction.decode` tests `isinstance`, never truthiness.
- **`tui/app.py` has one `_blocking_modal`.** The `_permission_channel` field is what
  `_release_permission_channel` reaches for when the app exits with a modal open: this app's
  parked-worker queue, not the loop's channel.

**The tools that ask.**

- **A tool that asks uses the INJECTED `response_channel`, not the approval bridge.**
  `_obtain_approval` coerces the answer to `(bool, grant)`. `response_channel` is injected into any
  handler naming it (`_INJECTABLE_PARAMS`), so `ask_user` calls `interaction.ask` itself.
- **`QUESTION`'s answer is three-way**: `None` is nobody answering; `defer=True` is the "chat about
  this" escape and a REAL answer; anything else is options-plus-text intersected with what was
  offered. A blank submission is someone who was present.
- **Adding a kind needs a branch in BOTH shells** (see §29's `TestEveryKindIsRendered`).
- **Both tools are UNGATED** (J12/J9): §13 stops *advertising* a gated tool where nothing can ask,
  so gated `ask_user` would be invisible rather than deniable (§23's AC2).
- **A tool result's `notice` is forwarded as a `LoopEvent` and STRIPPED** (J10), generically, so
  the loop never recognises `todo_write` by name.
- **The todo panel reads its CONTENT from thread state**, using the event only as a trigger.
- **A conversation prompt's tiers are six, and `core.loop.session_tiers` alone appends them**
  (ROADMAP_v3 §85, A80; K6): goal, memories, refs, todos, file mentions and active skill bodies, in
  `SESSION_TIERS`' order, at a loop turn, a TUI turn and the TUI's one-shot alike. Memories are
  added only when no agent built the prompt (`agent_built`); the other five are the thread's. The
  persona, the catalogs, an agent's body and the project hub are the BASE, not tiers. A new tier
  goes into `session_tiers` and `SESSION_TIERS`, and `test_prompt_tier_boundary.py` fails until it
  has a canary; an AST scan fails if anything else calls a tier function.
- **Whole-list write** (J13): no todo item is ever addressed by name or index.

### Project scaffolding (`project_init/`, §24)

`/init` reads a project and writes its documentation set: a root `AGENTS.md`
as the hub, plus the documents it links. `--init` on the CLI (M21's precedent —
the CLI has no command layer).

**The hub is `AGENTS.md` at the ROOT, and `.venastine/` is configuration only**
(§44 WS8, reversing I9). A project shared without `.venastine/` must still
arrive with its hub, and `AGENTS.md` is the name other harnesses already look
for. `CONTEXT.md` is gone outright, not kept as a fallback. `doc_path()` is one
join.

- **`write` and `read` are globally denied and cannot be re-enabled at runtime.**
  `is_tool_allowed()` reads `config.ToolPermissions()` directly (field defaults
  are `config.yaml`'s `tool_permissions` booleans, read once at import);
  `settings.json` has no `permissions` section and `_KNOWN_SETTINGS` raises on an
  unknown key; D14 forbids a `ToolContext` widening anything. `dispatch("write", …)`
  raises `ToolCallDenied` before the `approval_callback` is consulted.
- **Two narrowly-scoped tools instead of flipping either global** (I1/I2).
  `read_project_doc` is confined by realpath to the project and by an allowlist to
  documentation and manifests; `write_project_doc` takes a document **name** from
  a fixed allowlist and has **no path parameter at all**. The write path RESOLVES
  before deciding (a name that is a link would aim it elsewhere), and replaces the
  name instead of writing through it, because a hardlink is a second name for the
  file (`json_store.write_text_atomic`).
- **The readable set is documentation, not "text files", and that is
  load-bearing.** A registered tool with permission `True` is advertised to EVERY
  run, plain chat and all ten research passes included. `.venastine/`, `.env*` and
  `providers.json` are denied outright and source files are out of scope. The tool
  admits `.md`/`.markdown`/`.rst`/`.txt` plus ten named build files anywhere under
  the project, which on a clean checkout of this repository is **83 files
  and under 16 MB at depths 0-3**, including every agent and skill body and the
  whole of `docs/`. Each new readable document is read before it is counted; it
  must carry no configuration or executable content. A study's case file is the
  user's own and outside the repository. `docs/fabricated-sources/` (ROADMAP_v4
  §158, MS6) is false on purpose, so the tool denies that folder by name at any
  depth (`FABRICATED_SEGMENT`): a readable copy would be a convincing false source
  offered to every run. `prompts/elaborated/` (§170) is invented
  too but stays readable: each file opens by saying its town is made up and
  not to be cited, every source in it is at example.org, and a pass prompt
  can already send the same text. The FILE COUNT is pinned exactly; the SIZE is a ceiling,
  read back by `test_the_documented_doc_read_bound_is_not_understated`, which
  fails only in the understating direction, because understating a security bound
  is the one direction that costs something. Raise the ceiling deliberately when
  the record crosses it; the DEVLOG has the history of each raise.
- **The hub is the map of the documents it links** (I9, as relocated by WS8).
- **The index is generated, and is a pure function of the kind** (I11). Which
  files a run left alone is a fact about that run; it belongs in its report.
- **Stubs are templates; only the hub (`AGENTS.md`) is generated** (I10). A DEVLOG
  written for a project with no history is confident fiction. Stubs carry
  headings, a what-belongs/what-does-not pair, and only facts the manifest
  established deterministically.
- **Discovery is a directory walk** — no model call, no tool call — so two runs on
  an unchanged project produce byte-identical input. The manifest carries
  **sizes** because choosing what to read needs them.
- **The manifest is the TASK, not a system-prompt tier** (as `_summarize` passes
  `segment_text` as `user_goal`). In the system prompt it would reach all ten
  research passes.
- **The agent produces text; the shell writes** (I8). `initializer.md` gets
  `read_project_doc` and nothing else. Diffing, asking and dispatching happen in
  `project_init/generator.py`, because consent belongs to the shell (§20's V3).
- **One consent, covering a named list.** The user sees the diff and the file list
  once, and that answer becomes the `approval_callback` for every dispatch.
- **No confirm route means nothing is written** (I5) — §25's V6.
- **Trust is re-granted only for a project that was ALREADY trusted** (I6), and
  the state is captured **before** the write, since the hash has moved afterwards.
  In an untrusted project `.venastine/` may already hold agents, skills and an
  `mcp.json` that arrived with a cloned repo. The root `AGENTS.md` is never special-cased out of the hash.
  `test_the_file_agents_md_promises_is_inside_the_trust_hash` reads the name out
  of that sentence and checks it against `workspace_trust.content_files()`.
  **Both trust calls are TOTAL** (A46, A47). `_trust_before` wraps the capture
  because it READS every file the grant covers; an unanswerable question reads as
  UNTRUSTED (fail-closed). `_settle_trust` returns `(note, settled_as_intended)`
  because `grant_trust` raises from both halves: a re-grant that could not persist
  is **reported**, exit code unchanged, warning FIRST. `TestTheTrustSettleIsTotal`
  pins both.
- **`/init` runs bounded** (I7). The wrapper resolves the configured spend cap like
  every other path. `INIT_READ_CHARS` (well below `MAX_READ_CHARS`: each read is
  re-billed every following step) and `INIT_MAX_STEPS` bound the number and size
  of reads. `generator._run_initializer` passes `agent.max_steps or
  config.INIT_MAX_STEPS`, and `agents/builtin/initializer.md` declares
  `max_steps: 12`, so the agent file wins: an agent may narrow its own run
  (`compactor.md` relies on it with `max_steps: 1`). Changing
  `config.INIT_MAX_STEPS` alone does nothing.
- **The initializer is a SIXTH thread source**, labelled
  `thread_kind=THREAD_KIND_SUBAGENT` like the compactor.
- **A project-tier config file is not inert because its values are defaults** (I16).
  `settings.json` merges with `merged.update(project)`, so a project key wins by
  PRESENCE, and six keys are read by presence downstream (`_trigger_is_configured()`
  asks `"trigger_tokens" in ...`). `/init --config` omits all six, each with its
  reason in `config_files.OMITTED`, and the test asserts the scaffold is inert over
  the whole observable set, **including the log** (`grounding_weights` carries a
  `None` key that round-trips as `"null"`, which `_apply_grounding_weights` warns
  about).
- **`--config` writes into `.venastine/` directly** (I14), because
  `write_project_doc` denies that directory by path segment and names `mcp.json`
  as the reason. Do not widen the allowlist: `mcp.json` names a local command to
  execute. The single consent replaces the tool's gate.
- **Detect-then-confirm, but ask outright for a blank folder** (I13). With nothing
  to infer from, a proposal would be a guess. The proposal is a Python heuristic,
  not a model call, and the user confirms it either way.

### Config loading and workspace trust (ROADMAP_v2 §14)

`core/config_loader.py` discovers `.md` agents/skills across three tiers — harness (`<root>/{agents,skills}/builtin/`) → project (`.venastine/`, trust-gated) → user (`~/.config/venastine/`) — parses line-anchored YAML frontmatter, and merges `settings.json` (unknown keys **raise**). `core/workspace_trust.py` owns only the D17 trust store (resolved path + sorted-walk content hash); `main.py` owns the prompting UX.

**THE PROJECT DOES NOT DECIDE HOW LONG ITS OWN CONSENT SCREEN IS** (A54). Every section of `describe_project_content()` goes through one `_bounded()` helper with a LINE bound and a CHAR bound, and the marker names what was withheld in both. **A bound on one axis is not a bound** (one 2 MB line). The caps are sized from the largest LEGITIMATE shapes, so ordinary files are never trimmed. **`content_files()` is NOT bounded and must not be**: only what the prompt PRINTS is bounded.

**Trust is keyed to the PROJECT PATH**: the workspace when something names it as the project (`AGENT_WORKSPACE`, or `workspace_is_project` in `config.yaml`), `os.getcwd()` otherwise (§44 WS7, reversing RM6; TECHNICAL_DEBT 28).

**What a grant covers is `content_files()`: the root `AGENTS.md` plus everything under `.venastine/`** (WS9), with PROJECT-relative paths. `is_trusted()` asks that listing whether there is anything to trust, so a cloned repo shipping only an `AGENTS.md` prompts. `_content_hash()` iterates `content_files()` rather than walking a second time (#18).

Load-bearing: untrusted project content is **absent**, not loaded-and-disabled. Trust-store and user-config paths resolve at call time, not import time. Provider/model precedence is CLI > `settings.json` > `config.yaml`, which works because argparse defaults are `None` (`main.resolve_runtime_defaults`). Since §43 the TUI adds a remembered `/model` pair between the first two, applied only when no flag spoke and only while `default_provider`/`default_model` are unchanged since it was chosen. The CLI does not read that store.

**A symlinked PROJECT tier root is treated as absent (#18).** `os.walk` follows `top` but not symlinked subdirectories, and `workspace_trust` and `_md_files` start from different places, so a linked `skills/` loaded as project tier while absent from the listing and the hash. The guard is scoped to the **project** tier (a symlinked user config is legitimate). The invariant: **the loader must read no file the trust listing omits** (`test_workspace_trust.py`).

**A cloned project's content is read only through `json_store.read_regular_text`** (#214). It opens non-blocking (a FIFO would wait forever) and refuses whatever `fstat` does not call a regular file (`/dev/zero` behind a symlink), as an OSError every caller handles. A new reader of the hub, `settings.json`, `mcp.json` or a definition uses it too.

Progressive disclosure: system prompts list skills as name + one-line description only; full bodies enter context solely via the `load_skill` tool result. Assembly lives in `prompts/system_prompts.py`'s `with_skill_catalog()` / `pass_prompt()`, so the catalog can't diverge between an attempt and its JSON retry.

**Chat identity follows the live model** (ROADMAP_v3 §58, PR1–PR6). `core.loop.with_persona` supplies one short paragraph to ordinary chat, active agents and spawned subagents after their overrides resolve. Default CLI turns and wakes compose it in `_conversation_prompt`; the TUI composes it for chat and one-shot turns. Keep it out of `with_catalogs`, research passes, the compactor and the pipeline reviewer, and never freeze the model into an import-time string.

**The ChatGPT header reports access, not just selection** (§83 CG19). `refresh_status` reads `chatgpt_auth.status()` and shows a signed-out or plan-access state until both exist; only then does it offer Using ChatGPT plan and Manage usage.

**File mentions browse the project** (ROADMAP_v3 §54 AT1–AT13). `core/file_mentions.py` owns cached names and parsing. `PromptInput` receives a callback that does no I/O and reuses `SlashSuggest`. Startup and successful `write` creation refresh in a worker; no watcher or per-key scan. `/mentions ignored on|off` changes only this session's view. The project root comes from `config_loader`. `with_file_mentions` states that root and the latest user's names without reading contents; keep it beside the conversation tiers, outside `with_catalogs`.

## Conventions

**Ask before implementing.** Every built ROADMAP section followed the same cycle: read referenced files → verify claims against actual code → surface ambiguities as explicit questions with options and a recommendation *before* writing code → lock decisions → implement. New sections follow it too.

**A change that alters a score, a pass, a prompt or wording the model sees carries a change-ledger entry** (ROADMAP_v4 §154, CL1-CL5). Add `docs/changes/<slug>.jsonl` in the same pull request, its first line the `predicted` event: what changes, the roadmap section, which of `score`, `pass`, `prompt` and `wording` it alters, the effect expected, and how that will be measured. Results are appended as `measured` lines and the outcome as one `decided` line (kept, reverted or abandoned, with the reason); a kept change needs a measurement first. Lines are appended, never edited. `python scripts/change_ledger.py check` validates the files, and `tests/test_change_ledger.py` runs it, but whether a change needed an entry is the author's and the reviewer's call.

**Closing a `docs/TECHNICAL_DEBT.md` item is a DEVLOG entry and NOT a new ROADMAP section.** A section needs a decision family in this file's map, an index row and a `(BUILT)` status marker, all gated (`test_the_map_names_every_family_the_record_defines`, `test_the_roadmap_v3_index_covers_every_section`, `test_an_index_status_marker_agrees_with_its_own_section`), so a closure that adds no config key and moves no documented threshold applies ids that already resolve. **The register entry is evidence and not instruction**: measure its claim before building what it proposes, and correct the entry in the same batch.

**Fix at the producer, not the consumer.** The canonical bug: `add_assistant_message()` persisted a redundant `"role"` key, was fixed with a read-side special case, and the identical bug in `add_tool_result()` survived. When you fix a shared root cause, grep every other call site sharing it. A per-case branch added to a normalizer/dispatcher usually means the fix belongs one layer down.

**Verify against production code, not the test double.** `tests/conftest.py`'s `FakeStorage` is a simplified model of `storage.py`: its `save_checkpoint` has none of the real watermark-advance guard, and `latest_checkpoint` is a dict lookup rather than "newest row wins by timestamp". A passing test proves the fake and the code agree, not that either is right. If you change `storage.py`'s reconstruction, change the fake identically. `test_fake_storage_mirror.py` (#123) compares the reconstruction halves, and `test_storage_e2e.py` drives the fake's re-derived queries beside the real ones (#231).

**Never name a top-level file after a stdlib or installed package.** A root `logging.py` once silently shadowed stdlib `logging`; hence `logging_setup.py`.

**A message names `config.yaml` and the setting's lower-case key, never `config.py` or `config.NAME`.** A log line, an exception, a help text, a transcript line or a tool result says `max_injected_refs in config.yaml`; code, comments and docstrings keep `config.MAX_INJECTED_REFS`. `TestWhatAPersonReadsNamesConfigYaml` in `tests/test_config_edit.py` reads every production string literal that is not a docstring and fails on either spelling (in a literal with no space only the dotted form counts).

**Registering a tool is four steps**: import the module, `registry.register(ToolSpec(...))`, add a boolean to `config.ToolPermissions` and -- with one deliberate exception -- to `config.ToolApprovals`, and `assert_permissions_declared()` at the bottom of `tools/registry.py` enforces the third at import time (D24), raising `RuntimeError`. The exception is `security/permissions.py`'s `APPROVAL_BY_SHELL_MODE` -- `shell` and the three session tools that START one -- whose approval lives solely in `shell_approval_mode`; `_assert_shell_mode_exemption` requires each to carry THE GATE `_SHELL_MODE_GATES` NAMES FOR IT, by identity (§49, SS16). Three carry `shell._shell_approval_check`; `shell_interactive` carries `shell._interactive_approval_check` (SS29/SS32). `mcp__*` names are exempt (they get `_default_for_unknown_tool`'s named default).

**A raising tool must not kill the run.** `dispatch()` wraps the handler call and turns any exception into `{"error": ...}`, logged at ERROR with the traceback. `ToolCallDenied` and the unknown-tool `ValueError` are raised *above* the handler and still propagate. The error result goes through `check_output_policy` like any other, because an exception message can carry a URL with a key in it. This is a backstop: `web_search`, `arxiv_search` and `fetch_url` return their own error dicts after exhausting retries.

A tool that should not always be *offered* (as opposed to not allowed) supplies a `ToolSpec.available_check` predicate — `load_skill` does this so it disappears from `schemas()` when no skills are catalogued. Don't special-case it inside `schemas()`; the registry owns mechanism, not policy.

**Log detail must be in the message, not in `extra={}`.** The default formatter renders `%(message)s` only. Interpolate instead (`logger.info("fetch_url failed for %s: %s", url, e)`).

**A failure a tool RETURNS is logged at INFO** (the owner's choice), because both shells already print the failed result. Use `logger.info(..., exc_info=True)` where a traceback is wanted in `app.log`. `tests/test_tool_failure_lines.py` fails on any block under `tools/` that logs at WARNING or above AND returns `{"error": ...}`, and on a retry loop that does it per attempt; `ALLOWED` names the one exception. **Both screens show WARNING and above**: the TUI's transcript, and the CLI's stderr (`logging_setup._screen_level`) unless `AGENT_LOG_LEVEL` is set or a caller passes a level.

**Debug breadcrumbs name things, never quote them.** `on_loop_event_message` logs event-kind flags plus screen-stack depth, and `_blocking_modal` logs screen type plus outcome class. `logger.isEnabledFor(logging.DEBUG)` guards each site; a test asserts silence at INFO.

**Math tools** all share `_math_common.py`'s `safe_parse()`. Never use raw `eval`/`sympify` in a new one. Their tests assert **symbolic equivalence** (`sympy.simplify(actual - expected) == 0`), not string equality.

**`safe_parse` is an ALLOWLIST at the token boundary, not a blanked namespace (#52).** Blanking cannot work: `_SAFE_GLOBALS` is built from `dir(sympy)`, so SymPy's own parsers are in scope and get real builtins back, and `().__class__.__bases__[0].__subclasses__()` needs no name lookup. A token filter was tried and bypassed (on Python 3.11 an f-string is a single `STRING` token): **a token stream is not the language**.

The guard is `_validate_ast`: `parse_expr` is split into `stringify_expr` → `eval_expr`, and the AST of **exactly the string that will be evaluated** is checked against a closed allowlist of **39** node types out of the ~130 Python defines. **`ast.Attribute` is absent, and that is the load-bearing omission**; `JoinedStr`, `Lambda`, the comprehensions, `NamedExpr`, `Starred` and `Dict`/`Set` are absent by being unlisted. `f(**mapping)` (`ast.keyword(arg=None)`) is refused by name (A68). Names are checked against `_ALLOWED_NAMES` (**229** of the ~926 `sympy` exposes) or the caller's `symbols=`. Widening either list is a decision about a *kind* of thing; anything that parses, evaluates, compiles, renders or executes stays out, and no module object is ever permitted.

**Both figures are gated** (`test_agents_md_states_the_real_sympy_allowlist_sizes`), and the denominator is a tilde because `dir()` on a package moves with import order (`sympy.stats` binds `stats`). That is also how a module object gets into `_SAFE_GLOBALS`; it is inert because `stats` is not in `_ALLOWED_NAMES`. The NAME gate is what makes the globals dict's contents not matter.

**117 of the 213 allowlisted callables evaluate a string handed to them**, measured by blackbox probe (most are C extensions), so the string-licensing rule is load-bearing, and `test_the_licensed_string_constructors_do_not_evaluate_their_argument` is its obligation. `_reject_escaped_value` refuses a result that is a module, a plain function/method, or a non-SymPy class, recursing through containers: a DENY of the escape signature, deliberately not an allowlist of return types.

**String literals are licensed and grammar-checked, not filtered.** `stringify_expr` emits a string argument in exactly two places (`Symbol('x')`, `Float('1.5')`), so `_STRING_ARG_CONSTRUCTORS` licenses only the first positional string argument of those two constructors, validates `Symbol(...)` (and caller `symbols=` / `variable`) against a closed ASCII identifier grammar excluding keywords and dunders, validates `Float(...)` against a strict numeric pattern, and refuses every other string or bytes literal. `nsolve` was removed because it reaches `sympy.lambdify`. That closes the class without knowing which functions sympify.

### Testing

All tests run offline: zero network, zero real API keys. The **root** `conftest.py` stubs 6 SDK packages into `sys.modules` at import time (`openai`, `anthropic`, `google`/`google.genai`, `sqlmodel`, `httpx`, `ddgs`) plus `markitdown` (an optional extra since #144), because fixtures run too late. `pydantic` and `sympy` are deliberately *not* faked. Tests needing real SQLite monkeypatch the fake `sqlmodel` away (pattern in `test_memory_write_through.py`'s docstring). **No test opens a browser**: `tests/conftest.py`'s autouse `browser_opens` stands in for `webbrowser.open`, `open_new` and `open_new_tab` and records the URLs; request it by name to assert what would have opened.

**No test looks up a name, and none writes the home.** The root `conftest.py` points HOME and USERPROFILE at a throwaway folder per process before anything is imported (`config_update.CONFIG_HOME` is computed at import), keeping `PYTHONUSERBASE`, `DOCKER_CONFIG`, `RUSTUP_HOME` and `CARGO_HOME` real. A tool that caches under the home is moved per test: a real uv gets `UV_CACHE_DIR` under `tmp_path` (`test_installers.py`, `test_demo_bundle.py`), and a real pwsh gets HOME there (`TestThePowerShellInstallerAsksUvForAPython`). `tests/conftest.py`'s autouse `nothing_written_to_home` fails a test that leaves anything in that folder (Windows' `AppData` aside), and `no_name_lookups` answers a real lookup with `gaierror` and fails the test at teardown, naming the host. **Request `public_dns`** for a test that needs a name answered. Not covered: a child process's own lookups, and a connection to a literal address.

**Waiting in a Textual pilot test: `settle`, never a pump count** (`tests/conftest.py`, TECHNICAL_DEBT 8). `await settle(pilot, predicate)` waits on a wall-clock deadline; `await pump(pilot, n)` is for *negative* assertions only. Do not hand-roll either; `test_pilot_wait.py` fails on a new copy. `pilot.pause()` is **not** a fixed unit of time, and `isinstance(app.screen, SomeModal)` goes true *before* the worker reaches `channel.get()`.

**A test that mocks `registry.dispatch` cannot see an authorization defect.** The approval gate lives INSIDE `dispatch()`. A test asserting an approval, grant or sign-off is HONOURED drives the real `dispatch` and stubs the tool's HANDLER — `mock.patch.object(registry._tools[name], "handler", ...)`. Two traps: `shell` and `write` are DISABLED in the shipped config and refused by `is_tool_allowed()` first, so such a test must raise `ToolPermissions`; and `subagent_tool.run` builds the child's system prompt, which reaches storage.

**Two CI jobs and one step are not offline, and each fails on a skip.** tests.yml's `integration` and an integration step in compat.yml's Windows job run `-m integration`, each allowing only the skip its platform cannot avoid. tests.yml's `live-ssh` runs `scripts/live-ssh-setup.sh`, which makes the runner a throwaway SSH host (sshd on 127.0.0.1:2222 and on :2223 requiring `publickey,password`) and writes the `VEN_TEST_*` variables to `$GITHUB_ENV`, then runs `test_ssh_backend.py` and `test_sudo.py`. **A new live test gated on a new `VEN_TEST_` name fails `test_the_live_ssh_job_sets_every_variable_the_tests_read` until the script sets it.** Variables naming a file hold its PATH. The three `needs_wsl` tests in `test_wsl_backend.py` run only on a developer's Windows box with a distro.

### Before calling a change done

- Did you run (or `py_compile`) every file you touched, and run `pytest`?
- Did you run `ruff check .`, bandit with the CI job's own flags, and `gitleaks detect --source . --no-git -c .github/gitleaks.toml`? None of the three runs under `pytest` and all three gate every push.
- **The bandit baseline is in LINUX path form**, so on Windows every entry misses. Rewrite a THROWAWAY copy's leading `./`, and **never regenerate the committed file**; the command in `.github/workflows/bandit.yml` is for CI. Do not pipe bandit to `tail`: `$?` becomes tail's exit code.
- **Run gitleaks even when the batch touched no production code**: it fires only `on: push`. **A new fake credential in a tracked test needs its fingerprint in `.gitleaksignore`; a real one needs rotation, never a fingerprint.** Scan a `git archive HEAD` export, and **`cd` into it and scan `.`**: a fingerprint is `file:rule:line`, so an absolute `--source` matches none of them.
- Does the change alter a score, a pass, a prompt or wording the model sees? Then it needs its `docs/changes/` entry (ROADMAP_v4 §154).
- Did you grep for every other call site sharing the root cause of what you just fixed?
- Did you trace the fix against the real module, not the fake?
- Does the new test fail if the fix is reverted, asserting the field/shape that was actually wrong?
- Did anything surface a design decision not already settled in ARCHITECTURE.md / ROADMAP*.md / DEVLOG.md? Ask, don't assume.
