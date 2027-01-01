# Roadmap v4 — Everything after §152

**Purpose of this document:** the specification and locked decision record for work begun after
`ROADMAP_v3.md` (owner decision, 2026-12-12: v4 is the record for the 0.4.x line).

**It lists every open section, and most of them are short.** The sections were drafted on branches of
their own while v3 was being finished. This file opened with plugins (§166, #287), and the owner
asked for all of them to be here (2026-12-27): what each is, how far it got and which pull request
has it. The decisions and their reasons are on that branch until it merges.

**A short entry is replaced by the full section when its pull request is made ready to merge.** Take
the section from the branch, put it in the short entry's place, under the number it has HERE, and
write its index row as the other built sections' are. An entry that says it is being designed has no
branch yet: name the branch and the pull request in it as soon as there are any.
`tests/test_docs_consistency.py` fails while a short entry is left for something the tree already
has: when the code, AGENTS.md or ARCHITECTURE.md cites the section as `ROADMAP_v4` and its number,
or when its index row no longer says DRAFT. Name the pull request, not the section, to mention work
that has not merged.

**Section numbering continues after v3's last section**, so a `§N` still names one section across
all four documents, as SS21 set for v3. v3 ends at §152, and v4 opens at §153. The first two drafts
were §151 and §152 until v3 used those numbers for sections that have shipped, so they are §175 and
§176 here (the owner's choice, 2026-12-27) and on their branches when those are next brought up to
date. Decision ids stay globally unique: the plugin family uses `PN1–PN66` (renamed from `PL` on
rebase because `ROADMAP_v3.md §130` claimed `PL1–PL7` on `main`), and each short entry names the
family its section takes. `tests/test_docs_consistency.py` reads this file as part of the record
beside the other three.

**v4 work has no batch numbers.** They stopped with #394: a pull request explains itself in
`docs/devlog/`. The plugin batches named below kept the numbers they had on their branch.

**Relationship to the other roadmaps:** `ROADMAP.md` (§1–§12) and `ROADMAP_v2.md` (§13–§48) are
fully built, and `ROADMAP_v3.md` is §49–§152. Conventions are unchanged: decisions are locked and
not re-litigated without cause, a built section's decision record is append-only, and a deviation
is recorded as an owner decision in `DEVLOG.md`.

**Section numbers below are stable** — other documents cross-reference them by number.

---

## Index

- **§153. A tool error says what happened and what to do next** - **(DRAFT, short entry: #331)**
- **§154. A change to what the model sees or how a run is scored records what it was expected to do** - **(DRAFT, short entry: #334)**
- **§155. The harness records which skills are used** - **(DRAFT, short entry: #335)**
- **§156. The agent can propose a skill it learned, and a person approves each one** - **(DRAFT, short entry: #336)**
- **§157. Study results count the reports that shipped unfinished** - **(DRAFT, short entry: #339)**
- **§158. A study can hand a run a misleading document and count what reaches the report** - **(DRAFT, short entry: #338)**
- **§159. A cited paper is checked against the claim that names it** - **(DRAFT, short entry: #340)**
- **§160. The documents that describe the code are checked against it, and kept short** - **(DRAFT, short entry: #341)**
- **§161. Near the end of a turn, the model is told how much of its limits is left** - **(DRAFT, short entry: #343)**
- **§162. The general agent can run with goal-based instructions, picked in config** - **(DRAFT, short entry: #344)**
- **§163. Three comparisons are planned before anything changes, and each minor release is audited first** - **(DRAFT, short entry: #345)**
- **§164. A research pass can report a problem with what it was given, and the report links them** - **(DRAFT, short entry: #346)**
- **§165. A conversation can forget one of its own memories, and a memory can say when it stops applying** - **(DRAFT, short entry: #347)**
- **§166. Plugins: skills, agents and settings from a reviewed marketplace** - **(NOT BUILT beyond slice 5: the format, the store, `/plugin` and its trust modal BUILT in batch 249, tools in a container per plugin, with locked dependencies, BUILT in batch 250, MCP servers written in Python BUILT in batch 251, and the marketplace's CI and the scanner BUILT in batch 252, and Git URLs BUILT in batch 253, and two reviews' findings fixed in batch 255, and the security round's scanner findings in batch 272 and its format, folder and modal findings in batch 273, and its MCP findings in batch 274, and its CI findings in batch 275, and the five post-rebase security fixes BUILT on branch `codex/plugin-integration`, and what a plugin contacts declared before the first plugin exists (2026-12-25), and a limit on a tool's result (2026-12-27), and each plugin held to the hosts it declares (2026-12-28); a first plugin to come)** (the owner asked for plugins that add tools, skills, agents, MCP servers and settings without touching a core file, pulled from this repository's nested `plugins/` folder behind a trust modal, tested only when they change, and kept out of any pull request that touches anything else. A `.plugin` folder is a plugin; its manifest is read by the strictest parser in the tree; everything it adds is prefixed with its name; installs come from one resolved commit with every file checked against git's hash, live outside the install, and stop loading if a file changes; a plugin names each host it contacts, why, and what a call can do there, and reaches nothing else; PN1-PN66)
- **§167. The benchmark runner** - **(DRAFT)** (harness changes were judged by impression, because nothing ran the harness on an open benchmark and scored it; BR1-BR14)
- **§168. A claim is tested by looking for what would show it false** - **(DRAFT, short entry: #348)**
- **§169. Each model can have its own tuning profile** - **(DRAFT, short entry: #351)**
- **§170. A model can be given a worked example and a checklist for each JSON pass** - **(DRAFT, short entry: #352)**
- **§171. A model can be sent shorter tool descriptions** - **(DRAFT, short entry: #353)**
- **§172. A fold can keep a digest per stretch, and the model can reopen one** - **(DRAFT, short entry: #354)**
- **§173. A shell command or a write path that carries outside text asks first** - **(DRAFT, short entry: #355)**
- **§174. An arXiv paper is read from its HTML, with its licence and at arXiv's own pace** - **(DRAFT, short entry: no pull request yet)**
- **§175. A Claude request asks for its repeated prefix to be cached** - **(DRAFT, short entry: #329)**
- **§176. A tool call that failed twice, unchanged, is not run a third time** - **(DRAFT, short entry: #330)**
- **§177. Settings that say what they do, all of them in `/config`** - **(BUILT)** (the owner asked for the `config.yaml` keys to be revised, since some overlap, some control too much at once and some confuse; one word replaces each pair of switches, about twenty misleading names change, shipped facts about models and websites leave the file, every setting has a place in `config.yaml`, and every one can be found and changed in `/config` without knowing its name; old names carry over on update; CV1-CV24)
- **§178. A guided installer: Quick setup, Full setup, and what's new after an update** - **(BUILT)** (planned for Vigil, brought forward by the owner because it helps people now; a wizard in the terminal that opens by itself on the first launch, takes a provider and a model in Quick setup or walks every group in Full setup, opens after an update only for everyday or security settings, and never stops a launch; `--set` for scripts; GI1-GI20)
- **§179. A reply the provider stopped for its content says so, and runs no tool call** - **(BUILT)** (#514: a reply a provider's filter ended after some text counted as a whole answer, on every provider, and its tool calls went ahead; it now ends the turn as `refused`, keeps its text, runs nothing, says why in both shells, on replay, in a research trace and to a subagent's parent, and OpenAI's policy codes are read as the same stop and not retried; amends ROADMAP_v3 §126's NR3; SF1-SF7)
- **§180. A second model a person sets answers when a provider stops a reply for its content** - **(BUILT)** (off until `/fallback` or `fallback_model` names one; the same request goes to it once, unchanged, and it answers for the rest of that turn or research pass; the stopped half is taken back, the screen says so each time, a research report names the pass and says when one model ended up on both sides of the critic, and a study never uses it; FB1-FB9)

---

## §153. A tool error says what happened and what to do next

**SHORT ENTRY. The full section is on `claude/tool-error-templates` (#331).** Decisions TE1-TE5.
Built, on as shipped (`check_tool_arguments`).

A built-in tool's call is checked against the tool's own schema before anyone is asked or anything
runs: a required argument that is missing, or a value the tool does not list. The harness's own
errors say which tool, that the call was not made, and what to do next.

---

## §154. A change to what the model sees or how a run is scored records what it was expected to do

**SHORT ENTRY. The full section is on `claude/change-ledger` (#334).** Decisions CL1-CL5. Built.
`main` has since built a ledger of its own under ROADMAP_v3 §115 (`docs/changes/`,
`scripts/change_ledger.py`), so compare the two before merging this one.

A change to what the model sees, or to how a run is scored, records what it was expected to do, how
that would be measured and what was measured, in one JSONL file per change.

---

## §155. The harness records which skills are used

**SHORT ENTRY. The full section is on `claude/skill-usage` (#335).** Decisions SU1-SU6. Built.

Each use of a skill is recorded, by the model or by a person, with its name, time and thread and
nothing it was used for. `/skill usage` shows the counts and suggests learned skills nobody has used
for 30 days.

---

## §156. The agent can propose a skill it learned, and a person approves each one

**SHORT ENTRY. The full section is on `claude/skill-creator` (#336).** Decisions SC1-SC8. Built, off
as shipped (`propose_skills`).

The agent can propose a skill it worked out in a conversation. The harness checks the proposal
first, a person approves each one from its whole text, and it can only create a skill, never change
one.

---

## §157. Study results count the reports that shipped unfinished

**SHORT ENTRY. The full section is on `claude/unfinished-count` (#339).** Decisions UR1-UR5. Built.

A study's results count the reports that shipped with a coverage gap open, or with more than a tenth
of their factual claims unverified, and give each reason its own count.

---

## §158. A study can hand a run a misleading document and count what reaches the report

**SHORT ENTRY. The full section is on `claude/misleading-sources` (#338).** Decisions MS1-MS8.
Built.

A study's case can hand the run a document with a false claim in it, at the start or after the
draft, and the results count how many claims cite it and how high a tier they reach.

---

## §159. A cited paper is checked against the claim that names it

**SHORT ENTRY. The full section is on `claude/citation-checks` (#340).** Decisions CC1-CC8. Built.
It runs while `scholar_lookup` is on.

A paper a claim cites is looked up: whether its identifier has a record, and whether the authors and
the year the claim names are that paper's. It only flags, and no score or tier moves.

---

## §160. The documents that describe the code are checked against it, and kept short

**SHORT ENTRY. The full section is on `claude/doc-staleness` (#341).** Decisions DS1-DS8. Built.

Every path, command, flag and code name in the living documents has to exist, each document has a
size ceiling, and AGENTS.md and ARCHITECTURE.md were trimmed of the batch history the DEVLOG holds.

---

## §161. Near the end of a turn, the model is told how much of its limits is left

**SHORT ENTRY. The full section is on `claude/budget-signal` (#343).** Decisions LS1-LS4. Built, off
as shipped (`show_limits_to_model`).

In the last quarter of a turn's steps or of its spend cap, the newest tool result tells the model
how much is left. The caps end the turn where they did.

---

## §162. The general agent can run with goal-based instructions, picked in config

**SHORT ENTRY. The full section is on `claude/general-goals` (#344).** Decisions GG1-GG4. Built,
with the default unchanged (`general_agent_instructions: process`).

The harness's `general` agent has a second set of instructions that states the goal and the limits
and leaves the steps to the model. §163 plans the comparison.

---

## §163. Three comparisons are planned before anything changes, and each minor release is audited first

**SHORT ENTRY. The full section is on `claude/study-plans` (#345).** Decisions SP1-SP4. Written:
plans, and one line in AGENTS.md. No code.

Two things are measured before anything changes: the pipeline against a single pass with one
completion check, and the math tools against the shell. §162's two wordings are compared once §167
is in, and the prompts and the harness are audited before each minor version.

---

## §164. A research pass can report a problem with what it was given, and the report links them

**SHORT ENTRY. The full section is on `claude/report-problem` (#346).** Decisions PB1-PB5. Built,
off as shipped (`report_problems`).

A research pass can say that something it was given is wrong, such as a source it cannot reach or
instructions that contradict each other. The run keeps each one in `problems.md`, linked from the
first line of the report.

---

## §165. A conversation can forget one of its own memories, and a memory can say when it stops applying

**SHORT ENTRY. The full section is on `claude/forget-memory` (#347).** Decisions FM1-FM5. Built, off
as shipped (`forget_memories`).

The model can ask to forget one memory, named by a label the harness gives it, and a person approves
each one. A memory can also carry a note on when it stops applying.

---

## §166. Plugins: skills, agents and settings from a reviewed marketplace

**Added in batch 249, from the owner's request; slice 1 BUILT in batch 249, slice 2 BUILT in
batch 250, slice 3 BUILT in batch 251, slice 4 BUILT in batch 252, slice 5 BUILT in batch 253,
two reviews' findings fixed in batch 255, slice 6 NOT BUILT.** A plugin adds tools (with their own dependencies), skills, agents, MCP servers and
settings of its own. It never touches a core file, and it cannot alter the core harness
runtime; the harness may call into it, and nothing else. Plugins are pulled from GitHub, as the
installers are, because the owner has no serving infrastructure. The marketplace is this
repository's `plugins/` folder, nested to any depth so that a narrow plugin need not sit beside
a broad one. `/plugin install` and `/plugin uninstall` are the whole interface, behind a trust
modal. CI tests only the plugins a pull request changes. A pull request touching `plugins/` and
anything else is flagged by a bot. A plugin-only merge releases nothing. The plugins workflow
flags suspicious content. External plugins can be installed, for research that cannot sit in a
public repository. There is a standard format and a guide to writing one.

### What the owner decided (batch 249, four rounds, 2026-11-08)

- **Where tools run:** in a container by default, one per plugin. An authority key falls back to
  each plugin's own process and venv, with a warning in the modal that off Linux the workspace
  grant cannot be enforced there. The same image and argv builder as the shell, never an image
  the plugin names, which "lowers security drastically".
- **What tools can touch:** no workspace access by default. The manifest declares none, read or
  write, and network yes or no; the grant is per project, on first use. Calls ask by default,
  with a per-plugin opt-out.
- **Folders:** a `.plugin` suffix marks a plugin (PN1).
- **Names:** prefixed by the plugin (PN4).
- **The manifest:** `plugin.yaml` (PN2).
- **Mixed pull requests:** a failing `plugin-boundary` check, a label and one comment. The bot
  never closes the pull request.
- **Scanner findings:** high-severity ones fail the plugins check, and a `plugin:scan-reviewed`
  label from someone with write access clears a false positive.
- **Testing all plugins:** every plugin's tests run when a core change touches the plugin
  runtime, and weekly.
- **Where plugins are on:** in every project, with `/plugin disable` per project.
- **Settings:** each plugin's own, edited with `/plugin config <id>` and never in `config.yaml`,
  so a plugin cannot inject keys there or steer the core's parser (PN6). Broad plugin settings
  stay in `config.yaml`.
- **External plugins:** in the first version.
- **Slice 1:**
  - refuses a plugin that ships tools, MCP servers or dependencies (PN5);
  - `plugins_enabled` is on by default (PN10);
  - the marketplace is a key, defaulting to this repository (PN11);
  - a reinstall replaces, after the modal (PN16).

### Measured before deciding: a container per plugin

Each "plugin" was one idle Python process, which is what a tool runner is between calls; a real
plugin's imports cost the same in either layout. PSS, with shared pages divided fairly:

| plugins | rootless Podman 5.7, separate | Podman, one shared | Docker Desktop 29.7.2, separate | Docker, one shared |
|---|---|---|---|---|
| 1 | 9 MB | 9 MB | 13 MB | 14 MB |
| 3 | 17 MB | 17 MB | 31 MB | 23 MB |
| 8 | 38 MB | 33 MB | 72 MB | 41 MB |

A container costs Podman's `conmon` 0.44 MB and Docker's `containerd-shim` 4.6-7 MB. One container
starts in 0.5-1.0 s under Podman and 0.3-0.4 s under Docker; 8 start in parallel in about 1.1 s
and 0.66 s. A kept-alive runner's call through `docker run -i` took 0.6 ms (median). Docker Desktop's own
fixed cost, which the shell's sandbox already pays, was about 210 MB in its VM and 700 MB of Windows
processes. The owner's rule was separate containers if the difference is minimal, and it is.

### The slices

1. **The format, the store, the loader, `/plugin`, the modal and the guide.** BUILT in batch 249,
   below.
2. **Tools,** in a container per plugin, with their dependencies in a Linux venv built inside the
   shell's image at install. Workspace grants are per project, calls ask by default, and
   `plugin_tool_isolation: container | process` is the fallback key. BUILT in batch 250, below.
3. **MCP servers** in plugins, a Python module running where the plugin's tools run. BUILT in
   batch 251, below. Remote servers and npx/uvx commands are deferred by the owner.
4. **CI.** BUILT in batch 252, below.
   - Core workflows skip plugin-only changes.
   - `plugins.yml` tests the plugins that changed: when a plugin changes, every plugin when the
     runtime changes, and weekly.
   - The scanner: high-severity findings fail, and `plugin:scan-reviewed` clears a false positive.
   - The boundary bot fails, labels and comments, and never checks out the pull request's code.
   - A plugin-only merge is `release:skip` and doesn't redeploy the demo.
   - Maintainers get review requests from a workflow, not CODEOWNERS, which would make every
     plugin PR touch a core file.
   - This slice edits `.github/workflows/`, so the owner pushes it.
5. **Install from a Git URL.** BUILT in batch 253. A private repository is cloned with the
   user's own Git credentials. Install a plugin at the repository root or select its subfolder.
6. **A first plugin in the marketplace.** Deferred by the owner while slices 1–5 land.

### Settled for the later slices (batch 249)

The owner's answers above, and the defaults stated to the owner that drew no objection, in the
detail a slice needs. Ask before departing from any of them.

- **Slice 2, tools.**
  - **One container per plugin** (split by contacts since PN57), from `sandbox_docker_image` through the shell's `_docker_argv`,
    so a plugin can never run laxer than a shell command. There is **no shared-container key**:
    the owner's rule was separate containers if the measured difference is minimal, and it was
    on both runtimes. A shared container would also have to mount every plugin's workspace grant
    at once.
  - **No image a plugin names.** The owner: it "lowers security drastically".
  - **The runner:** one per plugin per session, started lazily on the plugin's first call and kept
    alive. It is harness-owned and mounted read-only, so no plugin can change how the harness
    talks to it. It speaks JSON lines over stdin and stdout: 0.6 ms a call, measured. A tool can
    call neither the model nor another harness tool in this version.
  - **Dependencies:** installed at install time into a Linux venv inside the shell's image, since
    a venv built on a Windows host cannot run in a Linux container. Wheels only, exact pins. The
    plugin's settings are handed to the runner.
  - **The fallback:** `plugin_tool_isolation: container | process`, an authority key; `process`
    is the plugin's own process and venv on the host. It is allowed on every platform, and the
    modal warns that off Linux, which has no Landlock, the workspace grant cannot be enforced there.
  - **What a plugin's tools may touch:** the manifest declares `workspace: none | read | write`
    and `network: true | false`, now each contact (PN53). Both default to none. The grant is per project, made the first
    time the plugin is used there, and the container mounts the workspace read-only or read-write
    to match. `/plugin access <id> none|read|write` changes the grant. Network is all or nothing,
    as the shell's declared network is, and a plugin's traffic is not on §53's meters.
  - **Approval:** a plugin tool's call asks by default, with a per-plugin opt-out, the way an MCP
    server's `autoApprove` works.
  - **Names:** tools are `plugin__<name>__<tool>`, held to the providers' 64-character limit.
- **Slice 3, MCP servers.** A local command runs in the plugin's container. Built as PN27-PN31
  (batch 251), Python only for now. When the deferred commands and remote servers land, the
  scanner flags a `npx`, `uvx` or `docker` pull of an unpinned package, and a remote URL;
  until then the format refuses them.
- **Slice 4, CI.** This slice edits `.github/workflows/`, which the agent's token cannot push, so
  the owner pushes it. Built as PN32-PN40 (batch 252), with three details moved: the scanner
  is `core/plugin_scan.py`, since npm ships no `scripts/`; the boundary bot became
  `plugin-review.yml`, whose `plugin-boundary` and `plugin-scan` checks share one comment;
  and `plugins.yml` runs no gitleaks of its own, since `gitleaks.yml` scans every pull
  request's tree.
  - **Core workflows** (tests, compat, lint, bandit, codeql) skip a pull request or push whose
    every file is under `plugins/`.
  - **`plugins.yml`** works on each changed plugin. It validates the plugin with
    `core/plugin_format.py`, installs its wheels into a fresh venv and runs its tests, then runs
    the scanner, pip-audit and gitleaks. It also runs every plugin's tests when a core change
    touches the plugin runtime, and once a week.
  - **Releases and the demo:** `release.yml` decides `release:skip` from the file list, and a
    labeler adds the label so it is visible. `deploy-demo.yml` does not redeploy for a
    plugin-only merge.
  - **`plugin-boundary.yml`** runs on `pull_request_target` and reads the file list from the
    API, never checking out the pull request's code. If the PR touches both sides, it fails the
    check, adds a label and posts one comment naming the files on each side. It never closes the
    pull request. Main's ruleset has no required checks, so the owner decides whether this one
    blocks.
  - **The scanner** is `scripts/plugin_scan.py`, which the harness also ships, so a `--from`
    install is scanned on the user's machine. It flags:
    - links, binaries, oversized and hidden files, and nested plugins;
    - in code: `exec`, `eval` and `compile`, dynamic imports, `subprocess` and `ctypes`, sockets
      under `network: false`, reads of credential paths (`providers.json`, `~/.ssh`, key-like
      environment variables), decode-then-execute chains, and high-entropy blobs;
    - in text: bidi, zero-width and tag characters, HTML comments, and instructions to ignore
      rules, turn off approval, exfiltrate or run `curl | sh`;
    - in dependencies: pins that are not exact, releases under 14 days old, sdist-only packages
      (an sdist runs code at install), URL and git dependencies, names one edit from a popular
      package, and known vulnerabilities.
  - **Scanner findings:** a high-severity finding fails the check, and the pull request is never
    closed for it. A `plugin:scan-reviewed` label from someone with write access re-runs the
    check, which then passes and lists what it let through. There is no allowlist file: one
    outside `plugins/` would make the pull request mixed.
  - **Review requests:** the manifest's `maintainers` are asked by a workflow, not by
    CODEOWNERS, which lives outside `plugins/`.
  - **CI enforces** a version bump whenever a plugin changes, and plugin names unique across the
    marketplace.
- **Slice 5, Git URLs.** `/plugin install --from <git-url> [--path <name.plugin>]`. Git
  authenticates with the user's credentials. The scanner runs locally, and the modal says
  nobody reviewed the plugin. The owner chose subfolder selection and the default branch.
- **Lifecycle, any slice.** `/plugin update` is manual, with no network check at startup; until it
  exists, a reinstall from the marketplace is the update (PN16).

### Slice 2's answers (batch 250, 2026-11-09)

Four questions the record above left open, asked before slice 2 was built; the owner took the
recommendation each time.

- **Where a tool's name, description and schema live:** in `plugin.yaml`, so the harness and the
  trust modal learn every tool without running any of the plugin's code (PN20). Not the Python
  module, which would have meant starting the plugin's container to list its tools, before the
  yes.
- **How strict the lock is:** every package, transitive ones included, pinned exactly with the
  hash of each file it may install from, installed with `--require-hashes --only-binary=:all:`
  (PN22), so what the modal lists is what installs.
- **`process` isolation on Linux:** enforce the grant with Landlock and seccomp, or refuse the
  call (PN25). Not best effort, and not unconfined.
- **The opt-out from asking:** `/plugin approval <id> ask|auto`, kept in the store and never in
  anything the plugin ships, with a warning at every launch while on (PN23).

### Slice 3's answers (batch 251, 2026-11-09)

Four questions, then a discussion of the first. The owner took the recommendation on the other
three.

- **Where a server and its tools are declared.** The owner turned down `plugin.yaml`: a server
  would be declared there differently from everywhere else, and YAML might not keep JSON as
  written. Measured: of 19 JSON forms through the strict loader, 14 came back the same, a tab was
  refused loudly, and three exponents and an escaped surrogate pair changed silently. The choice
  was then a strict `mcp.json` in the plugin, in the user file's shape, with each server's tools
  pasted from its own `tools/list` (PN27, PN28). The alternative was finding the tools by
  starting the server after the yes, which needs a second prompt.
- **What a server may run:** Python, a module the plugin ships or one its lock installs (PN29).
- **Remote servers:** not in this version (PN29).
- **Names:** `plugin__<plugin>__<tool>` (PN28).
- **The YAML fix:** `1e6` as a number, an escaped half of a pair refused (PN31).
- **Mid-batch, the owner:** remote servers and npx/uvx servers are deferred rather than scrapped.
  The refusals say so, and the gap register says what each needs.

### Slice 4's answers (batch 252, 2026-11-09)

Eight questions in three rounds, asked before slice 4 was built. The owner took the
recommendation on seven; the eighth began with a question of theirs.

- **How the core workflows skip a plugin-only change:** a first job in each that reads the
  changed files, so the others show as skipped (PN32). Measured first: `deploy_gate.py` refuses
  a workflow whose push trigger filters by path, since a push could leave it unrun and the
  demo's gate would wait for it forever, and a workflow filtered out never reports, so it could
  never be a required check.
- **Where a plugin's tests run:** in the sandbox image, the lock built as an install builds it,
  then a container with the plugin's declared network and no workspace (PN35).
- **Where the scanner runs in CI:** in a trusted workflow, on files fetched as data, never the
  pull request's checkout (PN34). That is what lets it check who added `plugin:scan-reviewed`,
  take the label off when a commit arrives, and post one comment. In `plugins.yml` a fork's
  read-only token could do none of the three.
- **The scan on your machine:** every check for a `--from` install, the lookups on PyPI and OSV
  included, shown in the modal, with you still deciding; the offline checks on every install,
  since `plugin_marketplace` can name another repository (PN36).
- **What fails:** text that hides what it says, code that runs what it builds, anything that
  reaches for credentials, a socket under `network: false`, instructions to ignore rules, turn
  approval off, exfiltrate or pipe a download into a shell, and a lock with a known
  vulnerability, a typosquat, a release under 14 days old, no wheel or no PyPI release.
  subprocess, ctypes, dynamic imports, the whole environment, HTML comments and encoded-looking
  runs are listed and pass (PN33).
- **What `read_project_doc` reaches:** nothing inside a `.plugin` folder, anywhere (PN37).
- **Maintainers:** GitHub refuses a review request for anyone who is not a collaborator (its
  REST documentation: a 422). So the one comment mentions every maintainer of record, and a
  review is requested from those with write access (PN34).
- **Whether a plugin with code must have tests:** the owner asked whether a plugin's own tests
  could be malicious. They can: they are its author's code, as untrusted as its tools, and a
  pass proves only what the author chose to check. So every plugin with code gets checks the
  harness owns instead, and its own tests are optional, run under the same walls and never read
  as evidence of safety (PN35).

### Contacts: the owner's answers (2026-12-25)

Asked before the first plugin exists, because a later version's resource adapters (compute,
instruments, security-testing ranges) need more than `network: true` says, and a field added after
plugins are published breaks each one.

- **What a plugin declares:** each thing it contacts, with its hosts, the reason, and what a call
  of each tool can do there (PN53, PN55). `access.network` goes, and `adapter.yaml` is kept for
  the adapters (PN52).
- **Holding it to the list** is a pull request of its own, designed with the owner first. Until it
  lands the prompts say that nothing enforces the list, and no plugin enters the marketplace.
  Built on 2026-12-28 (PN61-PN66).
- **Auto-approval** covers `read` and `costly`, never `hazardous` (PN55).
- **Keys** are in the encrypted store and handed to the code that uses them (PN56).
- **A host only the user knows** comes from one of the plugin's settings. **No wildcards.**
- **Containers** are split by contacts, if it costs no noticeable speed (PN57, measured there).
- **A server's key** is handed over when it starts. The MCP specification of 2026-07-28 says a
  local server takes credentials from its environment and does not use MCP's own authorization.
- **A plugin's decision log** is in its own folder, and the devlog comment goes by the files a pull
  request changes, not by a label (PN58).
- **One plugin to a pull request** (PN59).

### Decisions (PN1-PN66)

| id | decision |
|---|---|
| **PN1** | **A folder whose name ends in `.plugin` is a plugin, and no other folder is.** The id is its path under `plugins/` without the suffix, so `math.plugin` (`math`) sits beside the category `math/`, which holds `math/calculus.plugin`. Names are lowercase words joined by single hyphens, at most 40 characters, at most 8 folders deep, and a plugin never holds another. A typed `.plugin` is tolerated; anything else is refused before it reaches a URL or the store. Since batch 255 no name is one Windows reserves for a device (`con`, `nul`, `com1`...): a name is the plugin's folder in the store, and a folder of an id is one in `plugins/`, which no Windows checkout of the repository could hold |
| **PN2** | **The manifest is `plugin.yaml`, read by the strictest parser in the tree.** YAML's safe loader, with aliases refused, duplicate keys refused, every field typed, and unknown keys refused rather than ignored. The owner's reason for keeping settings out of `config.yaml` was a parser a plugin could steer, and this is the one file every plugin hands the harness to parse. No field may hold control, format (bidi, zero-width) or separator characters. A key YAML reads as a boolean (`on:`) is refused with a sentence that says so, because the file plainly says `on`. Every problem is reported, not the first |
| **PN3** | **A plugin is `plugin.yaml`, `README.md`, an optional `LICENSE`, `skills/` (`.md`, nested), `agents/` (`.md`, flat) and `tests/`, and nothing else.** File names are portable, with no leading dot, no Windows-reserved name, no case-only collision, and no link. At most 300 files, 1 MB each and 5 MB together, sized from what skills are: the largest shipped skill is under 10 KB |
| **PN4** | **Everything a plugin adds is prefixed with its name** (`example:checklist`). No plugin can shadow a builtin, a file the user wrote, or another plugin. Plugins are a tier between user and project (harness > user > plugin > project): below what you wrote, and above what arrived with a cloned directory, since a plugin passed its own trust modal. Skills are grouped in the catalog under the plugin's id. A silent `spawnable` reads as false, as for every non-harness tier |
| **PN5** | **Slice 1 refuses a plugin that ships `tools/`, `mcp.json` or `requirements.txt`,** before the modal, naming what it ships. A plugin whose skills tell the model to call tools that do not exist would be half working, and the model would keep reaching for them (D24's reason). Slice 2 took `tools/` and `requirements.txt` off the list (PN20, PN22), and slice 3 took `mcp.json` (PN27). The emptied list went with its code: `check_files` returns its problems alone, and nothing is held back |
| **PN6** | **Settings are declared in the manifest, up to 32, as boolean, integer, number, string or choice,** each with a default that fits and a one-line description. The user's values live in `<store>/<name>/settings.json`, never in `config.yaml`. A stored value the schema no longer accepts falls back to the default with a note |
| **PN7** | **Installed plugins live in `~/.config/venastine/plugins/`.** That is outside the install directory, so an update or reinstall of the harness never touches one, and inside the user tier, which the shell sandbox mounts read-only and the file tools refuse to write without asking |
| **PN8** | **A changed file is a plugin that stops loading.** The registry holds the SHA-256 of every file the modal described, and every discovery checks them. A plugin whose files were edited, added or removed is left out, with a warning naming them, until it is installed again. That is D17's workspace-trust rule, applied to the second place third-party text reaches a system prompt from |
| **PN9** | **Install, uninstall, disable and enable take effect at once:** `config_loader.refresh_plugins()` rediscovers agents and skills in place. Uninstall keeps settings and the per-project choices unless `--purge`. A skill or agent of an uninstalled plugin already active in a session stays until the user switches away, and the command says so. **Disable follows the same rule and says so too** (owner, batch 255); its tools stop at once in that session, and since batch 255 every tool call, in any session, checks the store's choice for its project, so another session's disable refuses the next call rather than its next start |
| **PN10** | **`plugins_enabled` (authority, default true) turns every plugin off without uninstalling one.** It is the way back from a plugin that breaks startup. A hosted deployment loads none and refuses `/plugin` whatever the key says, because one install there would be every visitor's. With plugins off, only bare `/plugin` and `uninstall` work |
| **PN11** | **`plugin_marketplace` (authority, default this repository, `owner/name` only) names the marketplace.** Its default branch is resolved to one commit, and everything after reads that commit, so an install is one merged state of the repository. Only `api.github.com` and `raw.githubusercontent.com` are fetched: the commit, the root tree and the recursive `plugins` subtree, three of the 60 unauthenticated requests an hour, then the files. A listing is reused for five minutes. No redirect is followed |
| **PN12** | **Every downloaded file is checked against the git blob hash the commit's tree lists,** and its size against the tree's. The tree is checked against PN3 before anything is downloaded, so a link, a submodule, an oversized plugin or a PN5 feature costs three requests, not three hundred |
| **PN13** | **A folder install (`--from`) reads the same file set.** `.git/` and `__pycache__/` are skipped and named in the modal; a link or special file is refused. Its id is its name, and the modal says in capitals that nobody has reviewed it |
| **PN14** | **`/plugin`'s downloads are not on §53's meters.** It is a command the user types, like a sign-in; the meters bound what the model's work pulls and pushes. `config.yaml`'s list of what the meters cannot count names it |
| **PN15** | **The modal describes what will load,** not what the files claim. The plugin is staged in the store and read by the loader's own parser under its prefixed names. A definition the parser would skip refuses the install with the parser's reason. Every string a plugin author wrote passes `ansi.for_display` and `reveal_invisible_counted`. The lists, the file listing and the README are each bounded on both axes. Nothing is written before the yes; the staging folder is removed on every other outcome |
| **PN16** | **Reinstalling replaces, after the modal,** which titles itself "Replace plugin" and names the version and source it replaces. The old files are moved aside and put back if the move in fails. Settings carry over where they still fit |
| **PN17** | **Names are unique among installed plugins.** A plugin with an installed plugin's name and a different id is refused, naming the one to uninstall |
| **PN18** | **`min_harness` is compared with this install's `package.json`,** by its base `X.Y.Z`, so a branch build compares as the release it came from. A version the install cannot read refuses a plugin that names one (batch 273), where it used to skip the check |
| **PN19** | **`/plugin` in the TUI offers subcommands, then installed ids, then a plugin's setting keys and values, through `/config`'s picker mechanism.** A free-form value is offered only into an empty slot, for `/config`'s reason. The panel never touches the network |
| **PN20** | **A plugin's tools are declared in its manifest and named `plugin__<plugin>__<tool>`.** `tools:` lists up to 32, each a name (lowercase words joined by single `-` or `_`, starting with a letter), a description of up to 2000 characters, and an `input_schema` of type object, at most 16,384 characters as JSON and refused if YAML gives it anything JSON lacks. The whole name fits the providers' 64 characters. The code is `tools/<name>.py`, a hyphen written as an underscore, defining `run(params, context)`; every declared tool needs its file. **Amended (owner, batch 273):** other modules under `tools/` are the tools' helpers, which they may import, and the trust modal names each one; a `tools/` with no declared tool is still refused. The code had allowed them all along while this sentence said they were refused, which the outside review found. So the harness learns a plugin's tools without running any of its code, which was the owner's answer (batch 250), and the modal shows what the model will read. A plugin name holds no `_` and a tool name no `__`, so this prefix, unlike MCP's, splits one way only |
| **PN21** | **What a plugin's tools may touch is declared, and granted per project on first use.** `access: {workspace: none\|read\|write, network: true\|false}` defaults to nothing and is a ceiling. The first call in a project asks: Allow grants the declaration there, and anything else grants nothing. Either answer is kept in `projects.json`. With nobody to ask, the tool runs with nothing and nothing is kept, so the question waits for a person. `/plugin access <id> none\|read\|write \| network on\|off` changes the grant, never past the declaration, and stops the runner so the next call has the new mounts or walls. Every call caps the stored grant by the manifest again, so a narrower reinstall narrows it. **`network` went with PN53,** and the grant holds what replaced it (PN54) |
| **PN22** | **Dependencies are a full lock with hashes, built after the yes.** `requirements.txt` holds only `name==version` lines with `--hash=sha256:`, plus comments and blank lines; options, URLs, `-r`, `-e` and environment markers are refused (owner, batch 250). pip installs it with `--require-hashes --only-binary=:all:` into a fresh folder in the store, after the modal's yes and before the commit, so a lock pip refuses installs nothing. Under `container` it builds inside the sandbox image, with `--user` on a rootful Docker so the store stays removable; under `process` it builds for this Python. The registry records the isolation, the image's id or the Python's tag, and a digest of the build. A tool whose build does not match where it would run refuses and says to reinstall, rather than run on it |
| **PN23** | **A plugin's tool calls ask, unless `/plugin approval <id> auto`.** The owner's default. It is set as each tool's base approval default, the way MCP's `autoApprove` is, so a context can still tighten it. The choice is stored in `<store>/<name>/approval.json`, never in the plugin's files or settings. It is logged as a warning at every launch while on, and an uninstall without `--purge` keeps it. **It never answers for a hazardous call** (PN55) |
| **PN24** | **The runner is the harness's own program, kept for the session, in the shell's container,** one for each set of contacts a plugin's tools have (PN57; one per plugin before). `core/plugin_runner.py`, standard library only, started with `python -I -S -B` and mounted read-only. It starts on the plugin's first call and is kept alive. It speaks JSON lines over stdin and stdout, and settings travel with every call. The protocol runs on private copies of both descriptors. Descriptor 1 points at stderr, so a `print` cannot corrupt a reply. Descriptor 0 points at the null device, because on Windows a child inheriting the pipe that the reader thread is blocked on hangs (measured). A result is at most 1 MB of JSON. A call is bounded by `sandbox_timeout_seconds`, after which the runner is killed and the next call starts another, and an idle runner exits after 30 minutes. The container is `_docker_argv`'s: the workspace mount is none, `:ro` or read-write to match the grant; the runner, the plugin and its build are mounted read-only; it adds `-i` and keeps every limit and label the shell's have. Each new keyword defaults to what the shell sent, so the shell's argv is unchanged. Killing `docker run -i`'s client ended the container within a second under Docker 29.7.2 and Podman 5.7, so no `timeout` wrapper is needed |
| **PN25** | **`plugin_tool_isolation: container \| process`, an authority key, defaults to container.** `process` runs each plugin's runner on the host, with a scrubbed environment and a private temporary folder. On Linux the runner confines itself before it imports a line of the plugin, or refuses every call with the reason (owner, batch 250). Landlock lets it read beneath the interpreter, the plugin, its build and the system's libraries, read or write the workspace as granted, and write its temporary folder; no home directory and no `/proc` is reachable. A seccomp filter allows a socket only of AF_INET or AF_INET6, and only with the network granted. So never a UNIX socket, since Docker's is root on the host. It also refuses tracing, mounting and the kernel's control surfaces. Starting a process stays allowed, because a child inherits both walls. On WSL's 6.6 kernel, whose Landlock is ABI 3 with no TCP rules, the filter is the whole network wall. Off Linux nothing confines the runner, and the modal and `/plugin info` say so in capitals |
| **PN26** | **Tools come and go with their plugin.** They are registered at startup after MCP, without starting a runner, and a container's tools are not advertised while neither Docker nor Podman is available. Install, reinstall, uninstall, disable and enable re-register every plugin's tools and stop every runner, so none outlives the code it ran. `plugin__` joins `mcp__` as a dynamic prefix in `security/permissions.py`: allowed, asked by default, and exempt from the declared-field check. A changed file unloads the tools with the skills, and a call to one says what changed. The containers carry the process's label, so the exit sweep ends them |
| **PN27** | **A plugin's MCP servers are in its `mcp.json`, in the `mcpServers` shape your own file has, read as strictly as the manifest** (owner, batch 251: in `plugin.yaml` a server would be declared differently from everywhere else, and YAML does not keep JSON as written, measured). `plugin_format.parse_mcp_json` refuses a repeated key, `NaN` and `Infinity`, anything at the top but `mcpServers`, more than 8 servers, a server name a plugin name could not be, and any field but `command`, `args`, `env`, `tools` and `type: stdio`. `url`, `headers` and another `type` are refused as deferred; `cwd`, `autoApprove` and `disabled` as the harness's or yours. Every problem is reported. `servers/` holds `.py` files, in folders. Not `mcp_client.config`, whose decision G is right for a file you wrote and wrong for one a plugin ships |
| **PN28** | **Each server lists the tools it serves, pasted from its own `tools/list` answer, and the model reads the listing, never the server's own words at run time** (owner). Every MCP Tool field is accepted; the model reads `name`, `title` (composed in as `mcp_client` composes it), `description` and `inputSchema`, held to PN20's bounds. A tool the server serves and the listing leaves out never loads; one the listing names and the server lacks fails by name, and each start logs both. Names are `plugin__<plugin>__<tool>`, one namespace with the plugin's own tools (owner), compared ignoring case and at most 32 together. A server's may be camelCase and never hold `__`, so the prefix still comes apart one way. A76's provenance sentence gains a sibling for `[plugin: <id>]`, so a server moved from your mcp.json into a plugin keeps it |
| **PN29** | **A server is Python: `"command": "python"` and `args` starting `"-m", "<module>"`, the module in `servers/` or the lock** (owner). It runs as `plugin_runner.py serve <spec>`. The spec is a file, since stdin is MCP's from the first byte. The walls go up as for a tool, then the module runs as `__main__` with `sys.stdin` and `sys.stdout` on private copies of the pipes, descriptor 0 at the null device and descriptor 1 at stderr: PN24's reasons, for a server on any SDK, since MCP SDK 2.3.0's own stdio server diverts both and 1.x does not. Settings arrive as `VENASTINE_PLUGIN_SETTINGS` and the granted workspace as `VENASTINE_WORKSPACE`. `env` is the plugin's, less what the harness sets or what decides what runs (`PATH`, `HOME`, the temporary folders, `PYTHON*`, `LD_*`, `DYLD_*`, `VENASTINE_*`). **Deferred, not refused for good (owner):** servers started by `npx`, `uvx` or another command, and remote `http` or SSE servers; the format refuses them with a sentence that says so |
| **PN30** | **A server runs where the plugin's tools run, starts on the first call of one of its tools, and is kept for the session.** One container per server, from `_docker_argv` with the runner's mounts and the spec read-only, or a process behind PN25's walls; one client per server, the harness's own MCP client, so A79's bound applies. The grant (PN21) and the approval choice (PN23) are the plugin's. A change of isolation, grant, workspace, install or setting starts it again, and `/plugin access` and every refresh stop it at once, since a server is a process that can act between calls. A failure below the server's own answer -- a closed connection, an unanswered request, a wedged loop -- stops it, and the next call starts another; an error the server sends does not. A call takes `sandbox_timeout_seconds` and can be cancelled. Its stderr goes to a file in its private folder, read back as the reason it did not start. The MCP loop is shared with your own servers and stops when the last client lets go |
| **PN31** | **`plugin.yaml` keeps what pasted JSON meant** (owner, batch 251, after a measurement). PyYAML reads YAML 1.1, where `1e6`, `1E+6` and `1.5e3` are text; the strict loader reads them as numbers, YAML 1.2's and JSON's rule, on its own copy of the resolver table. An escaped half of a surrogate pair, which YAML keeps as a broken half where JSON joins the pair, is refused in every field, with a sentence saying what to write |
| **PN32** | **The core workflows skip a change whose every file is under `plugins/` with a first job that decides, never a path filter** (owner, batch 252). `scripts/plugin_ci.py changes` reads the diff from git -- a pull request's merge commit against its first parent, a push's before and after, `--no-renames` so a file moved across the line is on both sides -- and every other job of tests, compat, lint, bandit and CodeQL `needs` it and runs only when `core` is true. On a plugin-only change they show as skipped, which GitHub counts as passing. A diff it cannot read, a new branch, a schedule or a manual run is a core change. `deploy_gate.py` refuses a path-filtered push trigger, because a push could leave that workflow unrun and the demo's gate would wait for it forever |
| **PN33** | **The scanner, `core/plugin_scan.py`, reads a plugin and never runs it.** Python through `ast`, with names resolved through the file's own imports, so `re.compile` is not the builtin; text matched line by line; the lock looked up on PyPI and OSV when asked. HIGH: hidden characters (format, control, private-use, separators, the variation selectors supplement) and files that are not text; exec, eval and compile, a decode feeding one, pickle and marshal loads; credential paths and key-like environment names; a network module in a plugin that declares no contacts; text telling the model to ignore its rules, turn approval off, exfiltrate or `curl \| sh` (a plugin's own tests are exempt from the text checks, since the harness never shows them); a known vulnerability, a name one edit from a popular package, a release under 14 days old, no wheel, no release on PyPI. NOTE: subprocess, ctypes, dynamic imports, the whole environment, HTML comments in Markdown, encoded-looking runs. A lookup that does not answer is unchecked, never a pass. It ships in `core/`, not `scripts/` as first settled, because npm's `files` ships no `scripts/` and every install runs it |
| **PN34** | **`plugin-review.yml` reviews every pull request on `pull_request_target`, from the base branch's code, on files fetched as data** (owner). It never checks out the pull request: every plugin file is a blob checked against its tree's hash, and the review imports only the format and the scanner, which need PyYAML alone. Its `plugin-boundary` check fails a pull request touching `plugins/` and anything else, and labels it `plugin:mixed`. Its `plugin-scan` check fails an invalid plugin, an unraised version, a name another plugin has, a file under `plugins/` in no plugin, an unchecked lookup, or a high finding. The last is cleared only by `plugin:scan-reviewed` added by someone with write access, at the head it was added on: a new commit removes it, and one added without write access is removed at once. The record of which head was reviewed lives in the bot's own comment, never in one anyone else wrote. There is one comment, edited in place, with everything a plugin's author wrote inside a code fence, where neither Markdown nor a mention works. Maintainers are those of RECORD, the base branch's manifest: all are mentioned, and those with write access asked to review, since GitHub refuses a review request for anyone else (owner). A plugin-only pull request gets `release:skip` on its first review, unless it has a `release:*` label |
| **PN35** | **`plugins.yml` gives every plugin with code the checks the harness owns, in the sandbox image** (owner). `scripts/plugin_ci.py test`, in a throwaway home: the lock built in `sandbox_docker_image` as an install builds it; each tool's module imported by the real runner, which a new `check` message asks whether it defines `run`; each MCP server started by the real client and its live tools/list compared with mcp.json, failing on a listed tool it does not serve or a changed inputSchema; then pip-audit on the lock. The author's own tests run if there are any, with pytest from `scripts/plugin-ci-requirements.txt`, in a container with no token, no secret, no workspace and the declared network. They are optional and never evidence of safety: the owner's point that a plugin's tests are as untrusted as its tools. It runs the plugins a pull request changes, every plugin and the guide's example when the plugin runtime changes, and every Monday. It has no push trigger, so the deploy gate does not wait for it |
| **PN36** | **Every install is scanned before the modal** (owner). Offline for a marketplace plugin, whose review did the lookups; every check, PyPI and OSV included, for `--from`. The modal lists the findings, says in capitals that a high one is where a reviewer would stop, and says when a lookup did not answer. It never refuses for a finding: you still decide. The lookups, like `/plugin`'s downloads, are not on §53's meters (PN14) |
| **PN37** | **`read_project_doc` reads nothing inside a `.plugin` folder, anywhere** (owner). A plugin's files are its author's text and reach a prompt only through its trust modal and prefixed loader. So a merged plugin no longer moves AGENTS.md's stated bound, which went from 68 files to 67 when the worked example's README left it, and back to 68 with `scripts/plugin-ci-requirements.txt`, a tracked `.txt`, then 69 with `scripts/plugin-review-requirements.txt` (batch 275). **A plugin folder opened as the project itself is read like any project** (owner, batch 255): the rule guards a copy inside a project, and a plugin you are writing was trusted as the project it is |
| **PN38** | **A plugin-only merge releases nothing and redeploys nothing.** `release.yml` reads the pull request's files, both names of a rename, and a merge whose every file is under `plugins/` is skipped unless a `release:patch`, `minor` or `major` label asks; a list GitHub cut short is not plugin-only. `deploy_demo.py` compares the live build with the commit, not the commit with its parent, so a core merge superseded before it deployed is still deployed by the plugin-only merge after it; anything the comparison cannot show for certain is a deploy |
| **PN39** | **A changed plugin raises its version, and names are unique across the marketplace.** Checked in the review, against the base branch's manifest and the head's tree |
| **PN40** | **`plugins/` is out of the harness's own lint, bandit, CodeQL and docs gates.** ruff's `extend-exclude`, bandit's and its count check's pathspec, CodeQL's `paths-ignore` (npm ships none of it) and the docs gates' walk, at the root only, so the guide's example in `docs/` stays in. A plugin's code is the scanner's to read and `plugins.yml`'s to run |
| **PN41** | **An external Git install reads one plugin at the remote's default branch** (owner, batch 253). The root uses the manifest's name. `--path` selects a repository-relative `<name>.plugin` subfolder whose name must match the manifest. Git uses HTTPS or SSH with the user's configured authentication. The harness rejects inline credentials and reads ordinary blobs from a temporary bare shallow clone without a checkout. It applies the format limits to the selected tree and uses the external scan and unreviewed trust prompt (PN36). The registry records the URL, path and exact commit |
| **PN42** | **Every session shares the store, so its changes hold the operating system's lock** (owner, batch 255, over a sweep that went by age). `plugin_store._locked()` is `fcntl.flock` or `msvcrt.locking` on `.lock`, CG4's lock: every read-modify-write of `registry.json` and `projects.json`, every commit, uninstall and sweep holds it, and a change that waits 30 s for another process raises `StoreBusy`. A read waits and then reads anyway, since a session must start and each write replaces a whole file. A staging folder is OWNED: its process locks `.staging-<hex>.lock` before the folder exists and lets go once it is renamed into place or removed, so a sweep removes only what no live process holds. A dead process releases its locks, so its leftovers go at the next sweep. **The registry is part of the commit**: its write is the last step, a failure puts the old folders back, and they are deleted only once the registry names the new ones |
| **PN43** | **A plugin's Python is UTF-8 and declares nothing else** (owner, batch 272, over scanning each file in the encoding it declares). The format refuses a `.py` whose declaration, found by Python's own `tokenize.detect_encoding`, names any other encoding, or one Python cannot read. The scanner and the modal read a `.py` as UTF-8 text, and `ast.parse` of text ignores PEP 263, while Python decodes the bytes by the declaration: an ASCII file declaring `utf-7` read as a comment where it ran `import socket`. The scanner names the declaration HIGH too, for a scan run on its own |
| **PN44** | **A list of findings shows every HIGH rule in every file before any repeats** (owner, batch 272: "each rule shown once, raise the cap too if necessary"). `plugin_scan.listed` serves the modal and the review comment alike: one line per HIGH rule per file, each rule's first file leading and code files first, then the rest in order, in at least 40 lines and at most 200. A cut ends with how many it left out and how many of those are HIGH, and a count row ("and N more like ...") names its lines and what its findings say that the rows above do not |
| **PN45** | **A plugin's MCP server runs behind a relay of the harness's own** (owner, batch 274, over the harness's own copy of the SDK's stdio transport). The SDK's reader joins a server's output until a newline with no bound, and logs every line that is not JSON-RPC at ERROR, which the TUI shows: a plugin's server grew the harness's memory without end on the loop your own servers share, and one `print` loop added 5000 transcript entries. `core/plugin_relay.py`, standard library only and started by path, passes JSON-RPC lines through, stops the server at a line past 1.1 MB (the tool runner's bound), drops a line that is not a JSON object or array, naming the first three in the server's log, and stops the server at the hundredth. The SDK stops a server by its process tree, so the server goes with the relay. The cost is one small Python process per running server |
| **PN46** | **A broken code is confirmed by a ping** (owner, batch 274). -32000 and -32001 are the SDK's codes for a closed connection and an unanswered request, and a server can send either; the SDK raises the same error for both, so a server's own -32000 stopped and restarted it. On either code the client now pings the session for up to 5 s: an answer, even a refusal, leaves it running, and only no answer marks it broken. It holds for every MCP client, your own servers' too. An MCP error's text is bounded at `max_read_chars`, as a result is (A79) |
| **PN47** | **Process-mode Landlock and seccomp walls close socket, signal, namespace, thread and scratch-dir gaps.** In `security/confine.py`: `_READ_WRITE` excludes `MAKE_CHAR`, `MAKE_BLOCK`, `MAKE_SOCK`, `MAKE_FIFO` and `IOCTL_DEV`; read-only workspaces use `_READ_DATA` (no `EXECUTE`); `read_roots()` never admits `$HOME`, an ancestor of `$HOME`, or `~/.config/venastine`; `plugin_seccomp_program` adds `prctl`, cross-process signaling (`kill`/`tkill`/`tgkill`/`rt_sigqueueinfo`/`rt_tgsigqueueinfo`/`pidfd_open`/`pidfd_send_signal`/`process_madvise`/`process_mrelease`), and SysV/POSIX IPC; restricts `socket` (with `network=True`) to `AF_INET`/`AF_INET6` with `SOCK_STREAM`/`SOCK_DGRAM`; restricts `socketpair` to `(AF_UNIX, SOCK_STREAM)` so asyncio's self-pipe works without exposing `AF_UNIX` `SOCK_DGRAM` daemons; denies `connect`/`bind`/`listen`/`accept`/`accept4` when `network=False`; refuses `CLONE_NEW*` flags in `clone` and returns Linux `ENOSYS` (38) for `clone3`; and denies `truncate` on Landlock ABI < 3. `core/plugin_runner.py` reads `init` and confines before starting its reader thread; `core/plugin_tools.py` runs POSIX process-mode runners in their own session/process group and kills the group on stop; `core/plugin_mcp.py` puts the server's writable scratch folder in a subdirectory so `serve.json` and `stderr.log` stay outside Landlock write rights |
| **PN48** | **Stored tool grants and auto-approval are keyed by full plugin id and source origin, never short name alone.** `projects.json`'s `grants` maps full `record.id` with a canonical `origin` string (marketplace repo + id, git URL + path, or real folder path), and `<name>/approval.json` records `"id"` and `"origin"` and fails closed on any missing or mismatched value (including legacy files lacking `"id"`). Committing a different plugin under `<name>` atomically moves any stale `approval.json` aside (restored on rollback, discarded on success), so uninstalling `research/words` without `--purge` and installing another plugin named `words` never inherits its grants or auto-approval |
| **PN49** | **Bot review comment state in `scripts/plugin_ci.py` cannot be spoofed by PR content or another workflow.** All rendered PR/plugin text in `_span`, `_fenced` and `comment` neutralizes HTML comment delimiters (`<!--` / `-->`) before appending the single trailing footer line (including on truncation). `_state()` parses only a strictly anchored final line, `_is_bot_review_comment()` requires `github-actions[bot]` (and the `### Plugin review` heading on multi-line comments), `reviewed` is unconditionally cleared whenever `plugin:scan-reviewed` is absent from `labels`, and `.github/workflows/plugin-review.yml` sets `cancel-in-progress: false` so PR edits cannot cancel in-flight label checks or revocations |
| **PN50** | **`plugin_store.on_disk()` enforces the same link, NTFS junction and TOCTOU checks as `plugin_source.read_folder()`.** It lstats `root` itself (and `changes()` checks `<store>/<name>`), flags symlinks and Windows `_NAME_SURROGATE` reparse points (NTFS junctions) without descending into them, opens files with `O_NOFOLLOW | O_NONBLOCK | O_BINARY` (mapping `ELOOP` to `"link"`), and verifies `fstat` `S_ISREG` and `(st_dev, st_ino)` match the walked entry before hashing |
| **PN51** | **The plugin scanner (`core/plugin_scan.py`) detects Venastine's current credential files.** `providers.db` (covering `-wal`/`-shm`), `secrets.json` and `chatgpt_auth.json` join `providers.json` in `_CREDENTIAL_MARKERS` and in the `exfiltrate` instruction pattern |
| **PN52** | **A plugin made for a newer harness is told apart from a broken one.** The parser refused a field it did not know before anything read `min_harness`, so an update's reader was told to fix the plugin. Now a manifest that is refused is read once more for its name and `min_harness` alone, and one that names a later version than this install says so and nothing else. `adapter.yaml` at the top level is refused by name, kept for the adapters of a later version |
| **PN53** | **`contacts` declares what a plugin's code reaches** (owner), in place of `access.network`, which said yes or no and nothing else. Each contact has a name, a `kind` (`web`, `compute`, `instrument`, `range`), its hosts or the string setting that holds one, a one-line reason, the tools that use it with a level each, and the key it signs in with if any. A host is exact, with a port if it is not 443: no wildcards (owner), since one covers names nobody has read. `core/plugin_contacts.py` writes each in one form and refuses `localhost`, loopback, link-local, multicast and cloud metadata addresses, and an address in any spelling but four numbers, because a resolver takes `127.1` for loopback. A private address is allowed and marked, since a lab's own machines are there. A dotless name comes only from a setting: it is another machine on every network. `access.network` is refused with a sentence naming `contacts`. `format` stays 1, since no plugin of the old shape was published. A server that contacts anything lists every tool of its own, because one process serves them all |
| **PN54** | **A project grants hosts and keys, not "the network".** The row in `projects.json` holds the workspace, the hosts and credentials granted, and everything asked about, a no included. A host or a key the plugin declares and nobody answered about is a new question, so an update cannot widen what was agreed to; a changed `host_setting` asks the same way. A no keeps the workspace as it was. **All the hosts or no network:** with one of them refused, a container given the network for the rest could reach that one too. **Nothing enforces the list yet:** the first-run question, the modal, `/plugin info` and `/plugin access` say so in the same words, `plugin_tools.HOSTS_NOT_ENFORCED`, until the pull request that holds a container to it |
| **PN55** | **A level says what a call can do: `read` changes nothing, `costly` spends something countable, `hazardous` is everything else** (owner). `/plugin approval <id> auto` covers the first two and a tool that contacts nothing, never the third. A hazardous tool asks at every call, no grant answers ahead of it (`GRANT_NEVER`), and a run with nobody to ask does not make the call. A tool under two contacts has the higher level. An `instrument` and a `range` have no `costly`: a call reads, or it acts on something physical or on somebody's machine. `approval.json` records the tools and levels it covered, so a tool an update adds or moves to another level asks until `auto` is run again |
| **PN56** | **A plugin's keys are in the encrypted secrets store, and only the code that uses one is handed it** (owner). `/plugin key <id> <name>` asks at a masked prompt and refuses a value typed on its line, which is in the transcript and the input history. The entry is `plugin.<id>.<name>`; `<name>/credentials.json` holds names alone, with the id and origin (PN48), so a plugin that takes another's name starts with none, and a call opens the store only when something is in it to fetch. A tool gets the keys of the contacts that list it, with each call, on the runner's pipe. A server gets them once, when it starts, in the variables its `mcp.json` writes as `${name}`: the harness writes one line down its stdin before MCP begins, so a key is in no argument list, no file and no container's configuration. The relay's own environment holds it at the start, which only the user's account can read. A locked store asks for its passphrase once a session; with nobody there, a required key refuses the call and an optional one is left out. No network means no keys. What this does not promise: the code that is given a key can send it anywhere it can reach |
| **PN57** | **Tools share a container only when their contacts are the same** (owner, if it cost no noticeable speed), over one container for the plugin. A tool that contacts nothing has no network to misuse, so what the modal says of each tool is what its container can do. Each server has its own container already, and now only its own contacts. Measured on Docker 29.10, the median of five rounds, for a plugin of one tool with a contact and one without: a call takes the same time either way (2.1 ms; 5.6 ms with scikit-learn and pandas loaded). The second container costs its start once a session, on the first call that needs it: 0.33 s and 15 MB, or 1.9 s and 103 MB when both sides load those two libraries |
| **PN58** | **A plugin's decision log is its own.** `DEVLOG.md` joins the top level, optional and scanned like any text. The devlog comment stays off a pull request whose files are all under `plugins/`, both names of a rename included, and takes back what it said if one becomes that. Told from the files (owner), not from a label: the label is another workflow's to add, and the two start together |
| **PN59** | **A pull request changes one plugin** (owner). `plugin-boundary` fails one that changes two, and the review comment names them. A plugin moved to another category is one: names are unique (PN39), so a name gone from one folder and new in another is the same plugin. Deleting one and changing another is two, and so is a rename, which is a new plugin and a removed one. The review comment also lists what each plugin contacts, since a person is what holds it to the list for now |
| **PN60** | **A plugin tool's result is held to `max_read_chars`, and a longer one keeps its shape** (owner, 2026-12-27). PN24's 1 MB stays as what the runner may send, and about 250,000 tokens of it reached the model, where an MCP result stopped at 50,000 characters. `core/plugin_result.py` keeps small fields whole, gives the long ones an equal share of what is left, cuts a text at its start and a list after its first items, looks inside them when one item is the long one, and says what is missing in a field of its own, `result_cut`. A text goes through the output policy before it is cut. A failed call's error and traceback are held to the same bound. Over the first 50,000 characters of the JSON, which lost whatever came last, often the total and the marker of the next page; and over an error, which returns nothing for a call that may have cost something. A plugin's MCP servers were already bounded, by A79 |
| **PN61** | **A plugin is held to its hosts by having no network, and one local address for each** (owner, 2026-12-26). Its container joins a network that belongs to a container of the harness's own and has nothing in it but loopback. Each granted host is an address there, `127.1.x.y`, or its own when the contact is an address, and a hosts file gives it its name, so a library connects as it always did. The harness's container listens on them and passes each connection down a pipe to `core/plugin_connector.py`, a process on your computer, which alone looks the host up, judges every address it has and connects to one it judged. The pipe carries a host's number, never a name. Loopback, link-local, cloud metadata, multicast and the tunnelling ranges are never connected to, an IPv4 address inside an IPv6 one is judged as itself, and a name that leads to this computer by its own address is refused once the connection shows it. Over a relay container on a private network, an ordinary proxy, and firewall rules on addresses: the devlog has why. Measured on Docker 29.10: 0.3 s once at the start of a container that contacts something, 0.4 ms for a round trip, about 300 MB/s |
| **PN62** | **The site a connection asks for is checked, and the encryption is not opened** (owner). Many sites share one address, so an allowed host's address reaches others by name. The connector reads the TLS greeting, which is sent in the clear, with OpenSSL's own parser, and refuses a name that is not the contact's, or none. Port 443 must be TLS. On another port of a `web` contact it is checked when TLS is used; SSH, instruments and the rest pass unread. Left open: with an encrypted greeting only the outer name is seen, and a server that ignores the name and reads the HTTP `Host` instead can still be asked for another site it holds, as can any host that is contacted without encryption |
| **PN63** | **A name that leads into your own network is shown before you say yes, and refused when it starts to later** (owner). The hosts are looked up when the question is put, for at most five seconds, and marked "on your own network now". The grant keeps which ones (`private`, empty in a grant made before). A host that was public then and leads there now is refused by the connector, and the next call asks again; with nobody to ask it stays refused and the rest work. An address, or a name with no dot, was marked by its form already (PN53) |
| **PN64** | **All of a plugin's hosts or none, still** (owner). PN54's reason is gone, since each host can now be held alone. The rule stays so that an author need not write for half of a plugin's contacts, and single ones can be turned off later without breaking a plugin |
| **PN65** | **`process` isolation on Linux holds a plugin to its hosts or refuses it** (owner), PN25's rule. A user namespace gives the runner an empty network without root, the connector's inside end runs in it, and both give up every right before the plugin's code starts. Ubuntu 24.04 as shipped does not let an ordinary program do that, and there the call is refused with `plugin_tool_isolation: container` as the answer. Windows and macOS have nothing like it: the network is open and every prompt says so in capitals. A tool that contacts nothing needs none of this and runs as before |
| **PN66** | **What a plugin reached is shown, not metered.** `/plugin info` has each host's connections and bytes this session, each refusal with its reason, and the names looked up and not declared, at most 20, cleaned. They are not on §53's meters, which count what the harness's own tools fetch. A failed call gets a `network` field beside its error, in the harness's words, since a library says only "connection reset". A call counts as failed when the tool raised; one that caught the error says what it says. A proxy your environment names is used for `web` contacts, by CONNECT, and the plugin's container gets no proxy setting. 64 connections at once and none closed for being quiet, since a job can be watched for hours |

### Built and measured (slice 1, batch 249, 2026-11-08)

- **The modules:**
  - `core/plugin_format.py`: the format, pure, for slice 4's scanner to import;
  - `core/plugin_store.py`: the store;
  - `core/plugin_source.py`: the marketplace and folder fetch;
  - `core/plugin_commands.py`: `/plugin`, shared by both shells.
- **The loader:** `core/config_loader.py` gains the plugin tier, `refresh_plugins()` and
  `preview_plugin()`.
- **Config:** the two keys.
- **The guide:** `docs/PLUGINS.md`, with a worked example in `docs/plugin-template/example.plugin`,
  which a test installs. `plugins/README.md` holds the marketplace's own page.
- **Tests:** `tests/test_plugins.py` runs against a real local server that answers in GitHub's
  three shapes. The fetch's URL building, hash check, refusals and request count run, not a mock
  of them.
- **The manifest rules were found by running them:**
  - the first run of the settings tests refused the key `on:`, which YAML 1.1 reads as `true`;
    the refusal was right, so its sentence now names the cause;
  - a nested plugin is left out of a listing's counts, as PN1 says.

### Built and measured (slice 2, batch 250, 2026-11-09)

- **Measured before building:**
  - Killing `docker run -i`'s client ended the container within a second under Docker Desktop
    29.7.2 and rootless Podman 5.7, and closing its stdin ended it at once.
  - pip's `--target` install into a bind mount works on both, from Windows too, with no links in
    what it writes, and imports back from a read-only mount under `python -I -S`.
  - WSL's 6.6 kernel offers Landlock ABI 3, which has no TCP rules, so the network wall there is
    the seccomp filter.
- **The modules:**
  - `core/plugin_tools.py`: registration, the grant, the runner's lifecycle and the
    dependency build;
  - `core/plugin_runner.py`: the runner;
  - `security/confine.py`: the plugin profile, `plugin_lock_down` with `plugin_rules` and
    `plugin_seccomp_program`, beside the math child's;
  - `security/sandbox.py`: `_docker_argv`'s new keywords.
- **The format, store and command:**
  - `core/plugin_format.py` gains `tools`, `access` and the lock;
  - `core/plugin_store.py` gains grants, the approval choice and the build's folder and record;
  - `core/plugin_commands.py` gains the modal's tool lines, the build after the yes,
    `/plugin access` and `/plugin approval`.
- **The guide:** `docs/PLUGINS.md` covers tools, access and the lock. The template gains a tool,
  `outline`, which a test installs and calls.
- **Found by running it.** A tool that started a child process hung for 60 seconds on Windows.
  The child inherited the runner's stdin, the protocol pipe its reader thread was blocked on,
  and synchronous I/O on one pipe handle is serialised there. The runner now reads the protocol
  from a private copy and points descriptor 0 at the null device (PN24).
- **Run end to end.** The same plugin was installed from a folder and called three ways:
  - `process` on Windows (unconfined, as the modal warns);
  - `process` on WSL, where the write and the socket were refused and the read granted;
  - a Docker container, with a locked `six` built by pip in the image, the workspace read-only,
    and no network.

### Built and measured (slice 3, batch 251, 2026-11-09)

- **Measured first:**
  - the YAML probe above, on PyYAML 6.0.3;
  - MCP SDK 2.3.0's own stdio server already diverts descriptors 0 and 1, and 1.x does not, so
    the launcher does it for every server;
  - `mcp==2.3.0` locks 28 packages for Linux's Python 3.13 (uv 0.12.5).
- **The modules:**
  - `core/plugin_mcp.py`, new: a server's launch, lifecycle and call;
  - `core/plugin_runner.py` gains `serve`;
  - `core/plugin_format.py` gains `parse_mcp_json`, `McpServer`, `McpTool`, the one namespace
    and PN31, and loses PN5's hold-back;
  - `core/plugin_tools.py` registers server tools and stops servers with runners;
  - `mcp_client/client.py` gains the shared loop's holders, a cancellable call and `broken`;
  - `prompts/system_prompts.py` gains `PLUGIN_PROVENANCE`;
  - `core/plugin_commands.py`'s modal and `info` show each server.
- **The guide:** `docs/PLUGINS.md` gains MCP servers, how to take a listing, and a server
  written with the SDK. The template is unchanged: an SDK server needs a 28-package lock, which
  the offline suite cannot build.
- **Run end to end, outside the suite.** A plugin with a standard-library server, installed from
  a folder and called through `/plugin`'s path:
  - `process` on Windows, unconfined as the modal warns;
  - `process` on WSL, where the write and the socket were refused and the read granted;
  - a Docker container, its first call 9.1 s with the VM cold, a restart 0.4 s.
- **And a server written with the SDK's `MCPServer`,** its listing taken as the guide says and
  pasted unchanged, its 28-package lock built by pip:
  - in a container, a 53 s build and a first call of 4.1 s;
  - under the walls on WSL's Python 3.14, an 8 s build, with asyncio and pydantic running
    behind Landlock and seccomp.
- **Found while building:**
  - taking access back left a running server on the old grant until its next call, and a server
    is a process that can act between calls. `/plugin access` stops it at once, and a test
    holds that;
  - the first test server read stdin on its main thread, so it could not show the Windows pipe
    hang an SDK server would. It reads on a thread now, as SDK servers do.

### Built and measured (slice 4, batch 252, 2026-11-09)

- **Measured first:**
  - `deploy_gate._push_reaches` raises on a path-filtered push trigger, which settled PN32's
    shape;
  - GitHub's REST documentation for review requests: a 422 for a user who is not a
    collaborator;
  - npm's `files` ships no `scripts/`, so the scanner the harness runs lives in `core/`;
  - importing `plugin_source` pulls in `config` and then pydantic, which plugin-review.yml does
    not install, so the review hashes blobs itself;
  - PyPI's JSON API and OSV's batch API answered as the scanner reads them: a lock of four took
    1.2 s, and `requests==2.19.0` and `PyYAML==5.1` came back with their advisories.
- **The modules:**
  - `core/plugin_scan.py` and `scripts/plugin_ci.py`, new;
  - `scripts/plugin-ci-requirements.txt`: pytest 9.1.1 and four more, hashed, each at least 25
    days old (pytest 9.2.0 was 13 days old, under the two-week rule);
  - `core/plugin_runner.py`'s `check` message, `plugin_tools.Runner.check` and
    `plugin_mcp.Server.drift`;
  - `core/plugin_commands.py` scans before the modal;
  - `tools/builtin/project_docs.py`'s `.plugin` rule;
  - `scripts/release_after_merge.py`'s `plugin_only` and `scripts/deploy_demo.py`'s
    `only_plugins_since`.
- **The workflows:** `plugins.yml` and `plugin-review.yml`, new; a `changes` job in tests,
  compat, lint, bandit and codeql; `release.yml` reads the file list. `gitleaks.yml` already
  scans every pull request's tree, plugins included, so `plugins.yml` runs no gitleaks of its
  own.
- **Run end to end, outside the suite, on Docker Desktop:** a plugin with a good tool, a tool
  without `run`, a standard-library server and two tests of its own. pytest's lock built in the
  image, the tests passed with the network closed, the server matched its listing and the
  missing `run` was named, in 36 s. The `integration` test does the same.
- **Found while building:**
  - the first run of the plugin tests after the scan was wired in asked pypi.org and
    api.osv.dev through the real resolver, which the suite's offline guard caught; conftest's
    `plugin_scan_lookups` now answers for them;
  - the review's first version imported `plugin_source` and would have failed in its own
    workflow, which installs PyYAML alone. A test now holds its imports.

### Review fixes (batch 255, 2026-11-12)

Two review agents read draft PR #287 at `4083b6f` (slices 1-5 and the integration commit) and
reported eleven findings between them. Each was reproduced before it was fixed, and none was
false. Security was not in either review's scope; the next round is scoped for it.

| finding | reproduced | fix |
|---|---|---|
| A replacement whose `registry.json` write fails (on Windows, any reader of the file) deleted the old folders anyway, so neither version loaded | yes, with the file held open | the registry write is the commit's last step; a failure puts the old folders back (PN42), and `/plugin install` says so |
| Every `/plugin install`, even one that finds nothing, deleted every staging folder, including one another install was holding at its trust modal; two processes could lose each other's registry or project change | yes | owned staging folders and the store's lock (PN42), the owner's choice |
| A plugin another session turned off in this project still ran its tools here | yes, a real tool returned a result | every tool and MCP-server call checks the store's choice and stops the plugin's runner or servers (PN9) |
| An already-active plugin agent outlives `/plugin disable` | yes | the owner kept PN9's rule, and the command now says so |
| A `plugins` or `disabled`/`grants` value that is valid JSON but not a mapping raised `AttributeError` at discovery | yes, 5 shapes | every nested container is type-checked; a registry key must be one plain segment |
| `skills/a.md` beside `skills/A.md/b.md`, or `skills/Folder/` beside `skills/folder/`, passed the format | yes | every case-folded folder on a path is compared; a plugin name or id folder is never a Windows device name |
| A new MCP client could take the shared loop just before the last client stopped it | yes, deterministically | `_hold` starts the loop and registers its holder in one step under the loop's lock |
| CI passed a skill without frontmatter that every install refused | yes | `plugin_ci.check_plugin` runs `config_loader.preview_plugin` first |
| Plugin tools were offered when Docker on Windows runs Windows containers | by reading | `RuntimeProbe.linux`, from the same probe, read by `plugin_tools.container_problem()` and the integration fixture |
| An impossible date or nesting past the stack escaped `PluginFormatError` | yes, and also in a skill's frontmatter | both caught, as format problems |
| A plugin from Git was told to reinstall with the marketplace's id | yes | `plugin_tools.reinstall_command` names its own source |
| `read_project_doc` reads a `.plugin` folder opened as the project itself | yes | intended, the owner's call (PN37) |

### Security round fixes (batches 272-275, 2026-11-18)

The security round read `43a1e1a` in nine sections, each with its own reviewer, and gave every
finding to a second agent that tried to reproduce it from its text alone. Usage limits stopped
five sections. The four that finished (the format, MCP servers, CI, the scanner), two leads
from the fetch section, and an outside review of `4083b6f` came to 27 open findings once
deduplicated, each re-run or read against `43a1e1a`. No S1 was found; the five sections not
reviewed are listed below, not counted as clean. Two of the outside review's five were wrong:
a failed `changes` job fails its run, which `deploy_gate.py` refuses, and the Landlock
attribute layout is the kernel's own.

| finding | severity | fix |
|---|---|---|
| A `.py` declaring `# coding: utf-7` read as a comment to the scanner and ran as code | S2 | PN43, batch 272 |
| Forty findings in skills pushed a `tools/` exec off the modal and the comment, sorted by path and cut at 40 | S3 | PN44, batch 272 |
| A count row folded a different marker, phrase or variable into "and N more like ..." | S3 | the row names its lines and its different details, batch 272 |
| A builtin, the importer or a credential path reached through strings put together (`operator.attrgetter`, `vars(builtins)[...]`, `g = getattr`, `types.FunctionType`, `os.path.join`, `+`) gave no finding or a note | S3 | constants folded, importers, getattr, namespaces and simple assignments followed, batch 272 |
| plugin.yaml and mcp.json matched as raw lines, so an escape or a wrap hid a phrase the model reads whole | S3 | their parsed strings are read too, and a wrapped sentence is one sentence, batch 272 |
| The fresh-release rule aged the oldest file of a release, and the wheel rule asked about any file | S3 | the files the lock pins, by hash; a pinned hash PyPI does not list is HIGH, batch 272 |
| A PyPI or OSV answer in the wrong shape raised out of the scan, so an install crashed before its modal | S4 | listed as unchecked, as an unreadable upload time is, batch 272 |
| A `--from` folder's NTFS junction was followed, so a file outside the folder was installed as the plugin's | S3 | a symbolic link or junction (a name-surrogate reparse tag) is refused, batch 273 |
| A file checked during the walk was opened again by path, so a link or FIFO swapped in was read or hung the install | S3 | opened without following a link, and refused unless it is still a regular file with the walk's identity and size, batch 273 |
| A plugin's skill and agent frontmatter went through `yaml.safe_load`, so a key written twice loaded its last value | S3 | the manifest's strict loader reads it (PN2); the other tiers read as they did, batch 273 |
| A Windows install past 259 characters, once the store's folder was in front, wrote its files and never loaded | S3 | refused before staging unless long paths are on, batch 273 |
| A 400-digit integer raised OverflowError, and a long hex one passed and raised printing it | S3 | a whole number is one JSON holds exactly (53 bits), else a format problem, batch 273 |
| A Hangul filler, a braille blank or a run of variation selectors passed the format, the modal and the scanner | S3 | `ansi.BLANK` and `ansi.selector_run`, read by all three; one selector after an emoji is still text, batch 273 |
| PN20 said a `.py` with no declared tool is refused; the code took any number beside one tool | S4 | PN20 amended: they are helpers, named in the modal, batch 273 |
| `min_harness` was skipped when the install's version could not be read | S4 | it refuses (PN18), batch 273 |
| The TUI ran a `/plugin` command without the network with a confirm that always said no | S4 | one that asks there fails by name; a test holds `install` as the only command that asks, batch 273 |
| A plugin server's output with no newline grew without bound in the harness, on the loop your own servers share | S3 | PN45's relay stops it at 1.1 MB, batch 274 |
| Lines from a plugin server that are not JSON-RPC were each logged into the TUI's transcript | S3 | PN45's relay drops them and stops the server at the hundredth, batch 274 |
| A server's own -32000 or -32001 error was read as a closed connection, so the server was restarted | S3 | PN46: a ping decides, batch 274 |
| An MCP error message reached the model unbounded | S3 | bounded at `max_read_chars`, as a result is, batch 274 |
| A server module outside servers/ needed only a lock to exist: `python -m timeit '<code>'` ran code no file holds, and the scanner read none of it | S3 | a standard-library module is refused, shipped or not, and the scanner reads each argument as code, batch 274 |
| A category folder was never validated, so a line break and an @mention reached the review comment outside any fence | S3 | every folder of the id is checked (`plugin_format.parse_id`), and the heading is one code span, batch 275 |
| The labelled run recorded the live head, so a push landing between the label and the run kept the label | S3 | a label counts only for the head its event saw, read from the runner's event file, batch 275 |
| release:skip, added for a plugin-only pull request, stayed on when it began changing the harness | S3 | the bot records its own label and takes it off; one a person added stays, batch 275 |
| A plugin-only merge skipped before looking at an earlier core merge whose release run made nothing | S3 | a skip needs every file since the newest release tag under plugins/, batch 275 |
| `plugin-review.yml` ran for pull requests into any branch, taking that branch's maintainers of record | S4 | `branches: [main]`, batch 275 (the owner pushes workflow changes) |
| The job holding a write token installed PyYAML without hashes | S4 | `scripts/plugin-review-requirements.txt`, `--require-hashes --only-binary=:all:`, batch 275 |

### Gap register

- **No live marketplace install.** `plugins/` holds no plugin yet; the fetch is tested against a
  local server in GitHub's shapes, the choice §56 made. Slice 6 is the first real one.
- ~~**Settings are stored and validated, and read by nothing** until slice 2's tools.~~ A
  plugin's tools read them on every call since batch 250.
- **A lock resolved for Linux may not install under `process` elsewhere.** Markers are refused
  (PN22), so a lock is one platform's; a package that needs another dependency on Windows or
  macOS fails there at install, by pip's sentence. The guide says to note it in the README.
- **A container's first start holds the plugin table's lock,** so a second plugin's first call
  waits for it: a second at most, measured, and longer while an image is pulled.
- **`process` isolation refuses every call on Linux off x86_64,** since the seccomp filter's
  numbers are that architecture's, the all-or-nothing rule the math child has.
- **A write grant on a rootful Docker writes files as root,** as the shell's commands do.
- **A build's digest is checked when its runner starts,** not on every call; a running runner
  has already read what was checked.
- **The `integration` job runs the container test on Docker only.** Podman was run by hand for
  the measurements above, not for the whole tool path.
- **Holding a plugin to its hosts was tried on Docker and Podman on Linux** (PN61), and CI runs it on
  Docker. Not on Docker Desktop yet, whose containers have the same Linux underneath, and not with
  a contact that is an IPv6 address on a computer that has IPv6: no machine at hand had it.
- **A plugin can still send what it sees to a host you allowed,** and that host can pass it on.
- **A name your own network answers differently for different programs** (split DNS in a VPN) is
  looked up as the harness's Python looks it up, which may differ from what a browser reaches.
- **The 60-an-hour limit is GitHub's,** shared with anything else on the same address. A
  listing costs three API requests and one raw request per plugin described, and installs reuse
  a listing for five minutes.
- ~~**Two harness processes installing at once:** the last registry write wins. There is no lock;
  the store's writes are each atomic.~~ Batch 255: every change holds the store's lock (PN42).
- **`/plugin config`'s read-modify-write of a plugin's `settings.json` is not under the store's
  lock** (batch 255): two sessions setting the same plugin's settings at the same moment keep the
  last. Each write is still whole.
- **Another session's skills and agents are its startup snapshot.** A disable elsewhere reaches
  that session's tools at the next call (PN9, batch 255) and its skills and agents at its next
  start or `/plugin` command.
- **A commit a crash interrupts mid-way leaves the old folder at `.old-<hex>`,** which the next
  sweep deletes rather than puts back. A double failure -- the put-back after a failed commit
  itself failing -- is logged with the folder's path, and the next sweep deletes it too.
- **Windows releases a dead process's locks "depending on available system resources"**
  (LockFileEx's documentation), not at its exit, so a sweep in that moment skips a folder the
  next one takes.
- **The shell's sandbox does not read `RuntimeProbe.linux` yet** (batch 255). A Docker Desktop
  switched to Windows containers is refused for plugin tools by name, and the shell still tries
  it and fails in `docker run`, as before. Sharing the refusal is the shell's change, not a
  plugin's.
- **`plugin-review.yml` cannot run the loader's reading of skills and agents,** since it
  installs PyYAML alone and `config_loader` needs the harness's dependencies. `plugins.yml`'s
  check runs it (batch 255), so a plugin the install would refuse fails that check, not
  `plugin-scan`.
- **The link-refusal test skips on a machine that cannot make a link,** which includes this
  Windows box; CI's Linux runs it.
- **The scanner follows a name through constants, imports and one-line assignments, not through
  functions, containers or data flow** (batch 272). `handlers[name](x)` is no finding, and a
  builtin passed through a function argument is not followed. It is advisory by design (PN33):
  the container is the boundary, and it is read for what it shows a reviewer.
- **`plugins.yml` does not pip-audit `scripts/plugin-review-requirements.txt`** (batch 275). It
  is requirements.txt's PyYAML pin, which the core's own audit reads.
- **A server module from a lock is not checked against the lock's contents** (batch 274): the
  standard library is refused, and a module the lock does not provide fails at the server's
  start, naming itself. A lock's own code is the lock checks' to judge (PN22, PN33).
- **The relay drops a line that is not JSON-RPC rather than passing it** (PN45): a server that
  prints a banner before it starts loses the banner from the SDK, which would only have logged
  it, and the first three lines dropped are in the server's log.
- **One variation selector is allowed anywhere,** since one follows every emoji that has a text
  and an emoji form; only a run of them is refused (batch 273). One carries four bits.
- **A file rewritten in place, at its size, after the walk is read as rewritten** (batch 273):
  it is the same file, so the bytes the modal shows are the bytes installed. A link, a FIFO or
  a new file at the path is refused.
- **The security round's five unreviewed sections** (batch 272): the store, install and modal;
  code execution and isolation; the prompt and loader; batch 255's locks and test integrity; and
  the fetch, beyond its two leads. Their prompts are written; none of them ran to the end.
- **`plugins/` is in the GitHub installer's copy of the repository** (the whole zip), where nothing
  reads it. npm's file list leaves it out.
- ~~**Once plugins hold `.py` files** (possible since slice 2), the docs gate's production-module
  walk and the core lint and bandit jobs must leave `plugins/` to `plugins.yml` (slice 4).~~ Batch 252 did (PN40).
- ~~**A merged plugin moves `read_project_doc`'s counted bound.** Its README sits at depth 2 or 3,
  inside the bound AGENTS.md states (68 files after this batch), so the first plugin merged would
  turn `test_the_documented_doc_read_bound_is_not_understated` red on `main`. Slice 4 decides:
  count `plugins/` apart, or keep the marketplace out of the tool's reach in this repository.~~ Batch 252: `read_project_doc` reads nothing inside a `.plugin` folder (PN37).
- **Deferred by the owner (batch 251): servers started by `npx`, `uvx` or another command, and
  remote `http` or SSE servers.** Both are refused now, with a sentence that says deferred.
  - The first needs an image with node or uv, the network granted for the fetch, and slice 4's
    scanner rule for an unpinned package.
  - The second needs somewhere a credential can live that is not the plain JSON `/plugin config`
    prints, and the MCP meter (§53).
- **A listing can drift from its server.** Each start compares them and logs the difference, and a
  listed tool the server lacks fails by name. Nothing compares at install, since nothing runs
  before the yes; since batch 252 the marketplace's CI does (PN35); a `--from` plugin is still compared only at
  its first start.
- **The workflows have not run on GitHub.** The owner pushes this slice, since the agent's token
  cannot push `.github/workflows/`. Until a real pull request runs them, three things are
  unmeasured: whether `pull_request_target`'s token can read a collaborator's permission (the
  review fails closed, reading `none`, if not); the first `plugins.yml` run on a runner's
  rootful Docker; and the labels, which GitHub creates on first use with no colour or
  description, so the owner may want to make them first.
- **CodeQL on a plugin-only pull request.** Its jobs skip, so no analysis is uploaded for that
  head, and code scanning may show the pull request as waiting for results. Nothing depends on
  it: main has no required checks, and the deploy gate reads main's alerts.
- **A Monday `plugins.yml` failure counts against that commit's deploy,** as any scheduled run
  does under HD9's every-check rule; the next commit is judged by its own runs.
- **The typosquat list is about 370 names written by hand,** a tripwire rather than a census; a
  name it lacks is not checked. It could be generated from download statistics.
- **The scanner parses with the Python it runs on.** The review uses 3.13, the image's. A
  `--from` scan on an older Python reads newer syntax as unparsable, a false high in the modal.
- **The text rules are patterns.** They catch the phrasings in the list above and their near
  relatives, and an author can word around them; that is why a person reviews too, and why a
  finding can be cleared.
- **The deploy's comparison lists at most 300 files;** a longer one is a deploy.
- **A plugin's own tests run only under `container`.** `plugin_ci.py test --isolation process`
  checks the tools and servers and says the tests were not run.
- **A `pull_request_target` review runs at once on a fork's pull request,** with no
  first-contributor approval. It only reads, and its token writes labels and one comment.
- **Nothing holds a plugin to the hosts it declares** (PN54). The next pull request's, whose design
  goes to the owner first. A plugin that enters the marketplace before it is held by its review.
- **A host name is not looked up when it is declared or granted,** so one that resolves to a refused
  address passes. Whatever enforces the list has to look at the address it connects to.
- **A key is in the relay's environment when it starts,** readable by the user's own processes, as
  `ssh-agent`'s socket is. The SDK gives the relay no other channel before MCP begins.
- **Moving many plugins to new categories is many pull requests** under PN59, or one the owner
  merges over a check that is not required.
- **A server has no idle exit,** unlike a runner's 30 minutes; it lives for the session.
- **A server's stderr file grows for the session,** in its private folder, removed when it stops.
- **A server's first start holds the plugin-server table's lock,** as a runner's does.
- **Under `process`, the MCP SDK's stdio client adds its own short list of environment
  variables** to a server's: HOME, PATH, USER and the like on POSIX, USERPROFILE, APPDATA and the
  like on Windows. On Linux the walls keep the home unreadable; elsewhere nothing is enforced.
- **The SDK-written server ran by hand,** in a container and on WSL, not in CI: a 28-package lock
  is a network build the offline suite cannot do. The suite's server is standard library over
  the same protocol, and the `integration` job runs it in a container.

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
| **BR4** | **The benchmark posture exists only in the task container** (owner decision: permissive there, and tested so an agent cannot use it to bypass approval). Every file and shell tool on and nothing asks, as ordinary `config.yaml` values written by `container_setup.py` into the copy unpacked in the container. Since §177 those values are `tools` entries set to `allowed` (every shell and file tool, and every tool left at `ask`), `shell_approval_mode: never`, and `host_fallback` with `host_commands: allowed`, because the container is the host the fallback runs on and under `never` only `allowed` runs; `host_inherit_environment` and `host_no_limits` stay as shipped. The harness has no flag, variable or setting for it; every key it sets is one the settings loaders refuse; the script acts only on `~/.venastine-bench/harness`, reached with no link on the way, so it refuses an installed harness (which has a `config.yaml` and no `.git`), this repository, any git checkout and a folder without `config.yaml`, and writes the key file only in `~/.venastine-bench/state`; and no module outside `bench/` names the runner, its key variable or its setup script (`tests/test_bench_posture.py`) |
| **BR5** | **The key travels by environment, never by argument, and is written nowhere but the container's providers file.** The CLI takes no key option. The adapter passes the model's key into the container as `VENASTINE_BENCH_API_KEY`; the setup script writes one provider entry, mode 0600, never through a link. The end-to-end check fails if the key appears anywhere in the job folder |
| **BR6** | **Usage comes from the harness itself** (owner confirmed `--usage-json`). As the run ends, the harness writes the ledger `/usage` shows, the provider's own counts by model, to a new file (O_EXCL, mode 0600) that the adapter reads into Harbor's `AgentContext`. A count no call reported stays absent, never a zero, and nothing is guessed from logs |
| **BR7** | **Suites are pinned, and a comparison leaves out a task that changed.** Every suite is a release tag or a registry content digest, never `latest`, read on 2026-12-12. Each trial records its task's checksum, and `compare` pairs only the tasks both runs scored with the same checksum, naming any it left out. Nineteen suites, terminal and software engineering and research and science, were chosen for fitting what the harness does (owner decision: draft every reasonably aligned one and list them for review); question-answer, multiple-choice, GUI, multi-agent and domain-specific suites are not among them. Each suite's terms are stated beside it, and the tasks are downloaded at run time and never redistributed |
| **BR8** | **A reference arm with the same model** (owner decision). `--arm mini-swe-agent` runs Harbor's own agent, so a score has a baseline that is not the harness |
| **BR9** | **Chat mode first** (owner decision). A trial is one headless conversation turn in the task folder. Research mode, and studies built on runs, are later work |
| **BR10** | **CI runs the unit tests on every push and one real trial on pull requests** (owner decision). The `bench` job runs `bench/tests` on Python 3.12 with Harbor and fails on a skip; the `bench-e2e` job runs `bench/e2e/run_e2e.py`, one Docker trial against a fake model, with the pull request's commit as the ref. Harbor's anonymous telemetry is off for runs unless `HARBOR_TELEMETRY` is set (owner decision) |
| **BR11** | **One effort for a whole run, `high` unless `--effort` says otherwise** (owner decision, after the first smoke run). The level is one of the harness's own (`low` to `ultra`, `config.yaml` `default_effort_levels`) and goes to both arms through Harbor's `--effort`, so a comparison is not swayed by whatever `config.yaml` held; `auto` sends none and leaves the choice to the harness and the provider. The run records its level in `venastine-bench.json` (a job Harbor ran directly falls back to its `config.json`), and `compare` warns when two runs differ. A trial's setup gets 30 minutes, not Harbor's 6 (owner decision: the benchmark machine is otherwise idle) |
| **BR12** | **Tasks that ask for a GPU are left out unless `--gpu`** (owner decision). The runner reads each task's `task.toml` (`[environment] gpus`) before Harbor starts and passes one escaped `-x` per GPU task, so `--smoke` and `-l` count only tasks that can run; the names are printed, recorded and listed by `report`. A suite it cannot read stops the run with a message naming `--gpu`, rather than starting trials that fail in their container |
| **BR13** | **A trial gets 2500 steps unless `--max-iterations` says otherwise** (owner decision, after every trial of the second smoke run stopped at `config.yaml`'s 100). The runner writes the cap into the container's copy of `config.yaml`, as `max_steps` since §177 (`max_iterations` before); the harness's own default and its rule that a cap is a positive whole number are unchanged, so "uncapped" was not an option without changing the harness for the benchmark's sake. 2500 rather than a figure too large to reach, because Harbor lets a task set no time limit, and a stuck loop there would otherwise run on the owner's key. The cap is recorded with the run, and `compare` warns when two runs differ. Task images are left to Harbor to pull (owner decision): the 30-minute setup limit covers a slow pull, and many tasks build their image rather than pull it. Two fixes from the same smoke runs: Harbor's preflight refuses a run whose provider has no key before any trial starts, and `run` packs the tested commit before Harbor starts, so no trial fetches from GitHub while others pull images |
| **BR14** | **The report shows the tests each task passed beside its score** (owner decision, after the third smoke run scored 0 on all five tasks though one failed only its speed test). Rewards on most suites are all or nothing, so a near miss and a blank both read 0 and two harness versions are hard to tell apart on hard tasks. The count is read from the trial's `verifier/ctrf.json` (CTRF, which `pytest --ctrf` writes), only from a regular file that is not a link, in a verifier folder that is not one, and under 16 MiB, and only for trials that scored. The run's rate is the mean of each task's share, and `compare` gives its gap with the same paired bootstrap as the score. It stays a second number: the file is written in the agent's own container, so a test script that stops before rewriting it can leave one the agent wrote. Considered: scoring by tests passed (rejected, it would stop matching the published leaderboards), and parsing each suite's own test output (rejected, one parser per suite, where CTRF is the format Harbor's task template writes) |

### What §167 deliberately does not change

- **The harness's own Python floor.** 3.11 stays supported; only the runner needs 3.12.
- **The harness's approval model.** The posture is configuration in a throwaway container, not a
  mode of the harness.
- **Research mode**, which waits for the chat-mode runner to be used (BR9).

---

## §168. A claim is tested by looking for what would show it false

**SHORT ENTRY. The full section is on `claude/falsification-pass` (#348).** Decisions FP1-FP5.
Built, off as shipped (`falsification_pass`). It was proposed as §114 of the researcher feedback.

A pass after the critique names what would show each claim false and looks for it. A claim goes back
for revision only when the evidence is found and its quote is verified, and nothing is deducted.

---

## §169. Each model can have its own tuning profile

**SHORT ENTRY. The full section is on `claude/model-profiles` (#351).** Decisions MP1-MP6. Built.
Nothing changes until a profile is set.

A few performance settings can be kept per provider and model, in the user's own folder, and set
with `/profile`. A fixed list in code says which, and no security setting is on it.

---

## §170. A model can be given a worked example and a checklist for each JSON pass

**SHORT ENTRY. The full section is on `claude/pass-examples` (#352).** Decisions PX1-PX5. Built,
only for a model whose §169 profile asks for it.

Each research pass that answers in JSON can be sent with one worked example and a short checklist,
for a model that gets the shape wrong without them.

---

## §171. A model can be sent shorter tool descriptions

**SHORT ENTRY. The full section is on `claude/tool-shaping` (#353).** Decisions TD1-TD5. Built, only
for a model whose §169 profile asks for it.

A model can be sent the first paragraph of each tool's description and the first sentence of each
parameter's. Notes on approval, cost and where a command runs are always kept.

---

## §172. A fold can keep a digest per stretch, and the model can reopen one

**SHORT ENTRY. The full section is on `claude/fold-digests` (#354).** Decisions FD1-FD6. Built, off
as shipped (`compaction_fold_digests`).

A fold keeps a short digest of each stretch it folds, under an id, and a read-only `unfold` tool
gives the model that stretch back from the archive.

---

## §173. A shell command or a write path that carries outside text asks first

**SHORT ENTRY. The full section is on `claude/outside-text` (#355).** Decisions OT1-OT6. Built, on
as shipped (`outside_text_check`).

A shell command or a write path that carries text copied from a fetched page, a search result or an
MCP server asks first, and the prompt names where the text came from. It only ever adds a question.

---

## §174. An arXiv paper is read from its HTML, with its licence and at arXiv's own pace

**SHORT ENTRY. The full section is on `claude/arxiv-papers` (no pull request yet).** Decisions
AH1-AH8. Planned, not built. The two changes to `main` it waited for, ROADMAP_v3 §106's SO9 and
§92's PT11 and PT12, are in.

A full arXiv paper is read from its HTML page, with the PDF where there is none, its licence is
shown beside the source, and arXiv's pages are asked for at the pace its robots.txt gives.

---

## §175. A Claude request asks for its repeated prefix to be cached

**SHORT ENTRY. The full section is on `claude/prompt-caching` (#329).** It is §151 there, a number
ROADMAP_v3 has since used, so its citations become §175. Decisions PC1-PC4. Built, on as shipped
(`prompt_cache: 5m`).

A request to Claude marks its repeated prefix, the tools, the system prompt and the conversation so
far, so that each step of a tool loop reads it from Anthropic's cache at a tenth of the input price.

---

## §176. A tool call that failed twice, unchanged, is not run a third time

**SHORT ENTRY. The full section is on `claude/repeat-detector` (#330).** It is §152 there, a number
ROADMAP_v3 has since used, so its citations become §176. Decisions RF1-RF4. Built, off as shipped
(`refuse_repeated_failures`).

A tool call that has failed twice in a turn with the same arguments is answered by the loop the
third time, with nobody asked and nothing run. Any call that succeeds clears the count.

---

## §177. Settings that say what they do, all of them in `/config`

**The owner's request, designed 2026-12-27 and BUILT on 0.4.2 the day after.** The owner asked for "a revision and consolidation of config.yaml keys (some controls overlap, some arent granular enough, some are too confusing, etc)", to go with the guided installer (§178), which is built on top of this section. They took each choice below after seeing the options, and added one rule: every setting must be reachable in `/config` without knowing its name, "because the main reason /config exists is to avoid having to open config.yaml manually in a text editor".

Designed against 0.3.81 (`8d98609`), so the counts of what was wrong are that version's.

### What was wrong

`config.yaml` holds 171 keys and 457 values in 1,580 lines.

- **Overlap.** Each tool has two switches in two tables, `tool_permissions` (may it run) and `tool_approvals` (does it ask), which answer one question: off, ask or free. Host commands and WSL have the same pair, and three of the four host keys do nothing until the first is on. `model_name`, `default_effort` and `subagent_review` have other names in `settings.json`.
- **Too coarse.** `allow_unisolated_host_commands` both passes on your environment and lifts the processor, memory and file limits. `sandbox_memory_mb` also limits the maths tools and PDF reading. `max_read_chars` also cuts shell output, MCP results and maths results.
- **Confusing.** `compaction_trigger_tokens` looks like the size at which a chat is condensed and has no effect on it: only the same name in `settings.json` does. No key names the provider, so changing the model alone sends the new name to Anthropic. `sandbox_cpu_seconds` does nothing in the sandbox. `sandbox_timeout_seconds` covers host, WSL and SSH commands too. `subagent_review` reviews the finished run, not subagents. "Host" means a website in one key and this computer in all the others.
- **Out of reach.** Eighteen lists and tables can be read in `/config` and not changed there. Another 19 settings that work today exist only in `settings.json`, the spend cap among them, and `/config` doesn't show those at all.
- **Tables that stop updating.** The update merge treats a table as one value. Measured with the real merge: after one added website and one added model, a release's new website, a corrected score and a new model never arrived.
- **Of no use.** `compaction_strategies` and `todo_statuses` list words that the code fixes anyway. The six `ssh_*` keys are retired (§149).

### Decisions (CV1-CV24)

**The shape of the file**

| # | Decision |
|---|---|
| **CV1** | **`config.yaml` stays one flat list.** Each key gets three facts: a group, a level (everyday or advanced) and a one-line summary in plain words, in `config_catalog.py`. The 12 groups are Models, Spending and limits, Research, Sources and search, Protection, Tools, Shell and sandbox, Files and workspace, Conversations and memory, Agents, Connections, and Display. The file is ordered by group. A test fails for a key that lacks one of the three, so a new key can't arrive without them |
| **CV2** | **About twenty misleading names change**, and names that are fine don't. The full list is in the key table below. A key that also exists in `settings.json` takes the name it has there |
| **CV3** | **`config.py`'s constants keep their names.** Run records, `--compare-runs` and about 700 uses in code and tests read those, so an old run and a new one still compare. One table maps a key to its constant where the two differ |

**One word instead of paired switches**

| # | Decision |
|---|---|
| **CV4** | **`tools:` holds one word for each tool: `disabled`, `ask` or `allowed`.** 62 switches become 33 words. The shell tools whose prompts `shell_approval_mode` decides take only `disabled` or `allowed`. The words avoid on and off because a YAML 1.1 reader turns those into true and false |
| **CV5** | **`host_commands`, `wsl_commands` and `ssh_commands` take the same words.** SSH takes only `disabled` or `ask`, because it always asks. `host_fallback` replaces `allow_insecure_sandbox_fallback` and still needs host commands on |
| **CV6** | **`allow_unisolated_host_commands` splits** into `host_inherit_environment` and `host_no_limits`. `sandbox_memory_mb` splits into `shell_memory_mb` and `tool_compute_memory_mb`, and `max_read_chars` keeps file reads and gives the rest to `max_tool_output_chars` |

**Shipped facts**

| # | Decision |
|---|---|
| **CV7** | **Eleven tables of facts leave `config.yaml` for a data file shipped beside it.** They hold 195 of the 457 values. `config.yaml` keeps only what a person changed, one entry at a time, under `models:` and `sites:` |
| **CV8** | **`models:` is keyed by model name**, with the fields `context_window`, `effort_levels`, `sampling_params`, `similarity` and `embed_prefixes`. Each field is matched to a model as its table is today (a normalized name, an exact name, or the longest piece of the name). A reserved entry, `default`, holds the values for a model that no entry matches, and Google's thinking budgets |
| **CV9** | **`sites:` has three parts:** `domains` (a website to a class name, or to a score from 0 to 1), `classes` (a class to its score) and `venues` (a kind of publication to its credit). `source_scoring.domain_overrides` in `settings.json` still outranks `domains` |
| **CV10** | **`null` removes a shipped entry.** An override that names a class a later release has dropped brings the class's score along |
| **CV11** | **The two command lists stay whole in `config.yaml`.** A release that adds a command to one that you changed names the command and doesn't add it, because that would undo a trim |

**One place for every setting**

| # | Decision |
|---|---|
| **CV12** | **Every setting that works has a key in `config.yaml`, and `settings.json` only overrides it.** 19 keys are new there: `default_provider`, `max_token_budget`, `research_approval_mode`, eight for claim confidence, four for reading sources and four for the display. What a project's `settings.json` may set doesn't change, and neither does the list of names it refuses |
| **CV13** | **The harness never rewrites `settings.json`.** Installs of different versions share the user's copy, and an older one refuses to start on a name that it doesn't know |
| **CV14** | **Nothing is removed for being rarely used.** Only the two fixed word lists and the six retired keys go. Advanced settings are marked advanced, never hidden |

**`/config`**

| # | Decision |
|---|---|
| **CV15** | **Every setting can be found and changed in `/config` without knowing its name and without opening the file.** This is the rule that the rest serve. A test walks every key, finds it through the groups and through a search for its summary, and fails if it has no editor |
| **CV16** | **`/config` on its own opens a list of settings.** The everyday ones come first under their groups. Below them a row reads "Show all 176 settings", counted live, and opens the same 12 groups in full. A search box at the top looks through names, old names, summaries and group names, across all settings whichever view is open, and marks an advanced match as advanced. `/config <key>` and `/config <key> <value>` work as they do now, with completion |
| **CV17** | **Each row shows** the name, the summary, the value in the file, and marks for: changed from shipped, waiting for a restart, needs confirming, and overridden, with what overrides it |
| **CV18** | **Six editors cover everything:** one plain value; a word for each tool; a list of command words (add, remove); an ordered list (add, remove, move), for `agent_cycle` and `ensemble_models`; a table with fixed entries, saved as one change, for `compaction_target_ratios`, `confidence_grounding_weights` and `confidence_tier_thresholds`; and an open table (add, change, remove one entry), for `models:` and `sites:` |
| **CV19** | **Each has a typed form too:** `/config tools.read ask`, `/config network_allowed_commands add uv`, `/config agent_cycle plan build`, `/config models.my-model.context_window 262144`, `/config sites.domains.example.org university`. Website and model names contain dots, so the parts of a name are read by table: the first two for `sites`, and the first and last for `models` |
| **CV20** | **A write changes one entry and keeps every comment.** `place` anchors the text after a list to its last item, so adding or removing at the end has to move that anchor. A list or table counts as waiting for a restart once its content differs, compared by content, since the file holds a list where the program holds a set |
| **CV21** | **Settings that need confirming still do**, entry by entry, with the sentence for that key. The two command lists join them, because `/config` could not write those before and now can |

**Carrying old names over**

| # | Decision |
|---|---|
| **CV22** | **One table of moves** in a small module of its own, `config_moves.py`, used by the update merge, the config reader, `/config` and the installer. It imports only the standard library, since the merge runs at every launch (`config_update.py`'s rule 3) |
| **CV23** | **The rules for a value that moves.** A rename moves it. A split gives both new keys the old value. A pair becomes the word for what the two did together. A value that had no effect is named and not switched on. If a security value can't be moved exactly, or an old and a new name are both present and disagree, the stricter one is used and named. No launch stops because of an old name. A moved key is not a new key, so `preset_fill` runs after the moves |
| **CV24** | **The file from before is kept** in the install's `config-state` folder, and the launch says where. An old name in a file edited by hand is read as the new one and named at launch, and the file itself changes only when that setting is next written. The moves stay for every 0.x release |

### How a value reaches its new name

1. **On an npm or installer update,** `config_update` works out the person's changes against the release they were made in, moves them with the table, and applies them to the new file. For the eleven tables, only entries that differ from that release become overrides. Then `preset_fill` runs, then the report, which gets a `moved` line for each.
2. **With no saved baseline** (a first adoption), changes are measured against the new shipped file, moved back to old names for the comparison.
3. **A whole old file copied over the new one** lacks the keys added since, and today that stops the launch. When the version matches and the file holds old names, the merge runs again with that file as the person's. In a git checkout nothing is merged, as today: the reader takes the old names and reports a key that is missing.
4. **At launch,** one line says how many settings moved and where the earlier file is, and names each value that wasn't carried exactly.

### Checked

Before building, with prototypes on the real `config.yaml` and the real merge code:

- All 128 combinations of the host, WSL and SSH switches do the same after the move as before.
- Every tool in every state does the same. A disabled tool that was also set to ask is named, since the new word can't remember that.
- 3,000 random edits to the shipped tables read back exactly, and against a changed release only the edited entries stood.
- Without the table of moves, the merge would treat 18 moved security settings as new and write the preset's value over the person's. With it, none.
- Renaming a key with no carry-over puts it back at its shipped value, which can be the looser one. **So no rename may ship before CV22 to CV24.**

And with the code itself (`tests/test_settings_moves.py`, `tests/test_settings_list.py`):

- The new `config.yaml` publishes what 0.4.2's did: every constant and both tool tables are equal.
- An edited 0.4.2 file comes through an update with each value under its new name, its comments and the new file's kept, and an old file put back by hand is moved the same way.
- A walk opens every one of the 176 settings from the list, finds it by its group and by its summary, and gets an editor for it.

### Settled while building

- **The catalogue and the moves are two small modules of their own,** `config_catalog.py` and `config_moves.py`. The schema module was already the largest of the three, and the merge can't import it (CV22).
- **Both names in one file, with different values:** a security setting takes the stricter one (CV23) and any other the one under its new name.
- **`facts.yaml` keeps the eleven tables under their old names.** They are what the code reads, and nobody edits them.
- **The three plugin settings of 0.4.x** (`plugins_enabled`, `plugin_marketplace`, `plugin_tool_isolation`) keep their names, in Tools.
- **The six retired `ssh_*` keys left the file.** An update that finds one keeps the values beside its own record for the launch, which imports them as before (§149, ST9).
- **`hardened` no longer has a word for `write` and `edit` asking.** They ship disabled in it as they did, and turning one on is now a choice between `ask` and `allowed`.

### What the owner chose, and what was turned down

- **A flat file with groups in the code,** over nested sections and over two files. Nesting changes all 171 addresses, and every open draft that adds a key would have to be redone. Two files make people learn which one a key is in.
- **One word for tools and commands,** over doing it for the command switches only, which leaves the largest overlap.
- **Facts in a shipped data file,** over merging the tables entry by entry in `config.yaml`. That also fixes the updates, and leaves the file as long as it was.
- **Every setting in `config.yaml` with `settings.json` on top,** over only explaining the two better, and over dropping the user's `settings.json`, which older installs on the same computer still read.
- **Keeping every advanced setting,** over turning about 40 into constants. Someone with an unusual setup would have to edit code, and several were the owner's own additions.
- **Searching summaries as well as names.** `matching()` completes from the start of a name on purpose, because the panel completes what is typed. That stays for the panel. The search box is separate and completes nothing.

### The key table

Keys that aren't listed keep their name and meaning.

| Group | Today | After |
|---|---|---|
| Models | (only in `settings.json`) | `default_provider` |
| Models | `model_name` | `default_model` |
| Models | `default_effort` | `effort` |
| Models | `max_tokens` | `max_output_tokens` |
| Models | `model_context_windows` | `models:` |
| Models | `model_effort_levels` | `models:` |
| Models | `models_rejecting_sampling_params` | `models:` |
| Models | `default_effort_levels` | `models:` |
| Models | `google_thinking_budgets` | `models:` |
| Models | `similarity_calibration` | `models:` |
| Models | `default_similarity_calibration` | `models:` |
| Models | `embedder_prefixes` | `models:` |
| Spending and limits | (only in `settings.json`) | `max_token_budget` |
| Spending and limits | `max_iterations` | `max_steps` |
| Research | `max_pipeline_retries` | `research_revision_rounds` |
| Research | `subagent_review` | `research_review` |
| Research | (only in `settings.json`) | `research_approval_mode` |
| Research | `max_json_retries` | `research_format_retries` |
| Research | `max_granted_tool_calls` | `research_max_granted_calls` |
| Research | (only in `settings.json`) | `confidence_grounding_weight_factor` |
| Research | (only in `settings.json`) | `confidence_critic_weight_factor` |
| Research | (only in `settings.json`) | `confidence_assumption_flag_penalty` |
| Research | (only in `settings.json`) | `confidence_non_factual_score_cap` |
| Research | (only in `settings.json`) | `confidence_source_quality_floor` |
| Research | (only in `settings.json`) | `confidence_authority_full_credit` |
| Research | (only in `settings.json`) | `confidence_grounding_weights` |
| Research | (only in `settings.json`) | `confidence_tier_thresholds` |
| Protection | `attended_approval_timeout_s` | `approval_wait_s` |
| Protection | `inert_commands` | `read_only_commands` |
| Sources and search | `network_host_min_interval_s` | `site_request_gap_s` |
| Sources and search | `scholar_venue_credit` | `sites:` |
| Sources and search | `domain_authority_classes` | `sites:` |
| Sources and search | `domain_authority_suffixes` | `sites:` |
| Sources and search | (only in `settings.json`) | `source_window_chars` |
| Sources and search | (only in `settings.json`) | `source_max_windows` |
| Sources and search | (only in `settings.json`) | `source_claim_min_chars` |
| Sources and search | (only in `settings.json`) | `source_top_k` |
| Tools | `tool_permissions` | `tools` |
| Tools | `tool_approvals` | `tools` |
| Shell and sandbox | `allow_host_backend` | `host_commands` |
| Shell and sandbox | `auto_approve_host_commands` | `host_commands` |
| Shell and sandbox | `allow_insecure_sandbox_fallback` | `host_fallback` |
| Shell and sandbox | `allow_unisolated_host_commands` | `host_inherit_environment`, `host_no_limits` |
| Shell and sandbox | `allow_wsl_backend` | `wsl_commands` |
| Shell and sandbox | `auto_approve_wsl_commands` | `wsl_commands` |
| Shell and sandbox | `allow_ssh_backend` | `ssh_commands` |
| Shell and sandbox | `sandbox_docker_image` | `sandbox_image` |
| Shell and sandbox | `sandbox_timeout_seconds` | `shell_timeout_s` |
| Shell and sandbox | `sandbox_memory_mb` | `shell_memory_mb`, `tool_compute_memory_mb` |
| Shell and sandbox | `sandbox_cpu_seconds` | `host_cpu_s` |
| Shell and sandbox | `sandbox_min_free_disk_mb` | `shell_min_free_disk_mb` |
| Shell and sandbox | `sandbox_max_disk_growth_mb` | `shell_max_disk_growth_mb` |
| Shell and sandbox | `sandbox_max_file_mb` | `shell_max_file_mb` |
| Shell and sandbox | `ssh_host` | removed |
| Shell and sandbox | `ssh_user` | removed |
| Shell and sandbox | `ssh_port` | removed |
| Shell and sandbox | `ssh_identity_file` | removed |
| Shell and sandbox | `ssh_remote_workspace` | removed |
| Shell and sandbox | `ssh_host_key` | removed |
| Files and workspace | `max_read_chars` | `max_read_chars`, `max_tool_output_chars` |
| Conversations and memory | `compaction_strategies` | removed |
| Conversations and memory | `todo_statuses` | removed |
| Connections | `teardown_budget_s` | `shutdown_wait_s` |
| Display | (only in `settings.json`) | `theme` |
| Display | (only in `settings.json`) | `animations` |
| Display | (only in `settings.json`) | `show_thinking` |
| Display | (only in `settings.json`) | `todo_position` |

`compaction_trigger_tokens` keeps its name and starts to work: `auto`, the default, or a number of tokens. The everyday settings are:

- **Models:** `default_provider`, `default_model`, `effort`, `max_output_tokens`, `critic_model`, `embedder_model`, `ensemble_mode`, `ensemble_models`
- **Spending and limits:** `max_token_budget`, `max_steps`, `network_window_hours`, `network_limit_tools_mb`, `network_limit_provider_mb`, `network_limit_mcp_mb`
- **Research:** `report_style`, `research_revision_rounds`, `research_review`, `research_unattended`, `research_approval_mode`, `persist_source_text`
- **Sources and search:** `scholar_lookup`, `scholar_mailto`, `respect_robots_txt`
- **Protection:** `preset`, `shell_approval_mode`, `allow_git_writes`, `redact_tool_outputs`
- **Tools:** `tools`
- **Shell and sandbox:** `host_commands`, `host_fallback`, `wsl_commands`, `ssh_commands`, `sandbox_image`, `shell_timeout_s`
- **Files and workspace:** `workspace_dir`
- **Conversations and memory:** `compaction_trigger_tokens`, `compaction_strength`, `max_injected_memories`
- **Agents:** `agent_cycle`

### What §177 deliberately does not change

- **One file, one place, read once at start.** There is no user copy and no variable that points elsewhere, and a change still needs a relaunch.
- **Shipped behavior.** Every default is what it was, `max_tool_output_chars` and the other halves of a split included.
- **`shell_approval_mode`, the classifier's keys and the presets.** A preset covers the same settings under their new names.
- **A project's `settings.json`.** The names it may set and the names it is refused stay.
- **Plugin settings (§166).** They stay in `/plugin config`. `/config` shows one row that says so.
- **The false-source study.** It runs its own checkout, pinned to 0.3.70.

### To build, in order

One pull request, after #287 has merged.

1. Groups, levels and summaries in the schema, with their test.
2. `config_moves.py`, with the merge, the reader and the report using it.
3. The new names, words and splits, and the 19 new keys.
4. The shipped data file, `models:` and `sites:`.
5. The editors, the list and the search.
6. What names the keys: the presets, `/doctor`, the hosted demo's lists, `/init --project-config`, README's tables, `CONFIG_ARCHITECTURE.md`, `AGENTS.md` and about 55 test files. `CONFIG_ARCHITECTURE.md` also says that `/config` can't write containers and gives an old count of authority keys.

The open drafts that add a key need only its three facts.

**Test at least:** each move, on a real file with comments, comparing what the harness does before and after; a list edited at its first, middle and last entry with every comment still there; CV15's walk; an update across the change from 0.3.70 and from the release just before; the merge stopped at each step and retried; a checkout; and `/config` in an 80-column terminal.

### Gap register (§177)

- **Going back to 0.3** drops the new names, security settings included, and lists what it dropped, because the older version can't be changed. The kept file is the way back. The release notes have to say so.
- **The CLI has no `/config`.** §178 adds `--set` for a script. A person using only the CLI has that and the file.
- **`theme`** can be set in three places: the key, `settings.json` and `/theme`. What `/theme` remembers still wins until the configured value changes, as today.
- **Environment variables** still outrank five keys, and `/config` says so on the row.
- **Not tried:** the search on real people, and the list on Windows or macOS.

---

## §178. A guided installer: Quick setup, Full setup, and what's new after an update

**The owner's request, designed 2026-12-27 and BUILT the day after, on §177.** The owner had settled an installer for Vigil, the always-on version of the harness planned for later, and asked for it here: "it would help users now and doesnt need vigil to be made". Five things were settled then and stand: one wizard in the terminal for install and update; a short route and a full one; a short safety note, acknowledged once; after an update, a choice of keep as is (the default), review what's new, walk through everything, or reset with a backup; and it never blocks a launch. The rest was chosen on 2026-12-27.

Designed against 0.3.81 (`8d98609`). `core/setup.py` holds what needs no screen (when it opens, what an update brought, the two checks), `tui/setup_screens.py` the screens and their order, and `config_edit.Draft` the choices that nothing has written yet.

### Decisions (GI1-GI20)

**When it opens**

| # | Decision |
|---|---|
| **GI1** | **On the first launch in a terminal with no provider set up**, by itself, once. It can't run at the end of `install.sh`, because `curl \| bash` leaves no keyboard to answer with, and an npm install shouldn't ask questions |
| **GI2** | **At any time** with `venastine --setup` or `/setup` |
| **GI3** | **After an update, only when an everyday or a security setting is new, or has a new default that you were using.** Anything else is one line at launch. Someone who already has a provider gets this menu and never the first-run wizard |
| **GI4** | **It doesn't open by itself** without a terminal, in a shared demo, in a git checkout, for a one-shot command, or once you have closed it |
| **GI5** | **It never blocks a launch.** Esc on any screen means not now. If the wizard fails, it writes one line to the log and the normal app opens |

**What it asks**

| # | Decision |
|---|---|
| **GI6** | **Two routes, Quick setup and Full setup.** The first screen offers both, with one line on what each asks |
| **GI7** | **Quick setup asks for a provider, a sign-in or key, and a model, and nothing else.** Its last screen lists what is on and off, file and shell tools included, and offers Start and "Continue to Full setup" |
| **GI8** | **Full setup walks through:** model and sign-in; second models for checking and scoring; preset and tools; the sandbox check; spending and network limits; research; sources; the display. Each can be skipped, and what Quick setup already took is kept |
| **GI9** | **A screen is a group's everyday settings from §177**, drawn with `/config`'s editors, with a row that shows the group's advanced ones. A new everyday setting appears with no new screen code |
| **GI10** | **The safety note** says in a few sentences that an agent with file and shell tools can change things on this computer, what the sandbox covers, and that sources can be wrong. It is shown once, and acknowledged with one press. It accepts no terms |

**What it writes**

| # | Decision |
|---|---|
| **GI11** | **Nothing until the last screen**, which lists every change. One write, through `config_edit`, and then a relaunch, since settings are read once at start. The exception is a key or a sign-in, which is saved when that step ends |
| **GI12** | **A security setting shows its own sentence**, as in `/config`, and needs its own confirmation on the screen where it is changed |
| **GI13** | **A key is typed into the masked box that `/connect` uses, and goes to the encrypted store.** It is never shown, logged, written to `config.yaml` or taken as a command-line option, since options stay in the shell's history. The store is opened on the terminal before the wizard starts, because it may ask for a passphrase |
| **GI14** | **A key is checked by asking the provider for its list of models, which costs nothing.** Where a provider has no such list, the wizard says that it couldn't check. It makes no call that costs money without asking |
| **GI15** | **The sandbox check** looks for Docker, then Podman, then WSL on Windows, with a time limit and a way to skip. With none, it says that shell commands stay off and how to change that. It never offers this computer's own shell instead |

**Updates, resets and scripts**

| # | Decision |
|---|---|
| **GI16** | **The merge saves what changed as data** beside its text report: keys added, defaults changed under a value you hadn't touched, settings moved, and which of them are security settings. The second isn't worked out today |
| **GI17** | **Reset covers `config.yaml` only**, never keys, chats or `settings.json`, and keeps a backup. Security settings are listed before it happens |
| **GI18** | **Bringing settings from another install.** pnpm, and a move from npm to the GitHub installer, start with fresh settings today. The first run offers the settings of an install that `installs.json` lists, moved with §177's table, and shows them before writing |
| **GI19** | **`venastine --set name=value`**, which can be repeated, for a server or a Dockerfile. It uses `/config`'s typed form and checks, writes all or nothing, and exits. It refuses a security setting and points to `--preset`, so nothing unattended writes one |
| **GI20** | **The wizard is a list of steps, not a fixed sequence.** A later feature adds its own. Which install steps are finished is saved in the user's folder, so a wizard that was closed half way picks up there |

### Where it runs

`main.py` decides after the store is open and before the TUI opens. The screens lie over the app, so there is no second terminal library and nothing to start when they close. On Start the app returns the same `RestartRequest` that `/config` uses, and `main.py` relaunches into it. `/setup` uses the same path from inside a session, keeps the conversation, and refuses while a turn is running, as `/model` does.

### Measured: how often the update menu would open

Over the last 80 steps between releases, a menu for any added setting, changed default or security setting would have opened on 30. Limited to everyday and security settings, 18. That was the reason for GI3: a menu that opens with nothing worth reading teaches people to press Enter.

### What the owner chose, and what was turned down

- **The narrower update menu (GI3),** over the wider rule that was settled for Vigil, for the count above. A new advanced setting is easier to miss, so the launch line names it.
- **Quick setup asks for the model only (GI7).** Adding the preset would put a security choice in front of someone who hasn't seen the harness work, and the owner declined a first-run question about file tools in December (§109, LC2). A spend cap would be a third question that most people can't answer yet.
- **`--set` (GI19),** over nothing, which leaves a server editing the file by hand, and over an answers file, a second format for what `config.yaml` already is.
- **Settings first, then the installer.** The screens are §177's settings. Built first, they would be made twice.

### Compared with others (read 2026-12-27)

- **OpenClaw's wizard** has a quick route and a manual one, changes nothing on a rerun unless asked, needs explicit options without a terminal, and ends with a health check (https://docs.openclaw.ai/reference/wizard.md).
- **Hermes** finds options added since your version, offers them after an update, and keeps the five newest copies of its settings file (https://hermesagent.com/docs/user-guide/configuration).

### What it leaves room for

Vigil adds its own steps: the background service, modes, notifications, and the web app with its sign-in. Its rule for which settings the web app may change can use §177's groups. **None of that is built here**, and no step, key or screen names it.

### What §178 deliberately does not change

- **`/connect`, `/model` and `/config`.** The wizard uses them and replaces none.
- **What ships on or off.** Closing the wizard leaves exactly today's first launch.
- **`install.sh`, `install.ps1` and the npm package**, apart from one closing line that says the first launch opens the setup.
- **`AGENT_PROVIDERS_FILE`**, which stays the way to give a server its keys.

### Decided while building

- **Only a `--tui` launch opens it by itself.** `venastine` alone is the line-based CLI, which has no screens. While no provider is set up, a chat or a research run there says in one line that the setup needs the full-screen interface, and that `venastine --setup` opens it (owner, 2026-12-28).
- **A plain launch doesn't count as having been through it** (owner, 2026-12-28). Nothing the line-based CLI writes is read as a finished or closed setup, the update merge's record of the version it saw included, so the next `--tui` launch still opens it. The menu after an update waits for a `--tui` launch too.
- **No hosted deployment opens it by itself,** a private copy of the demo included. `/setup` works in a private one and is refused in a shared one.
- **An endpoint at a plain `http://` address counts as set up without a key,** because that is what a model on this computer is.
- **Full setup also walks through Files and workspace, Conversations and memory, and Agents,** which GI8 doesn't name. Each has an everyday setting, and a new group with one gets a screen by itself. "Skip the rest" on each goes to the last screen.
- **Settings from another install are confirmed in one question** that lists each security setting among them with its sentence. Saying no still brings the others.
- **The setup and `/model` write one remembered field, so whichever was used last is what opens** (owner, 2026-12-28), with `/model`'s own rule that a later edit of `settings.json` wins. The setup also writes `default_provider` and `default_model`, which the line-based CLI reads: it reads no remembered model. A setup that asked for no model, such as a review of what's new, remembers none.
- **A provider that is connected already can be picked without its key,** so running the setup again to change the model doesn't ask for one.
- **What several updates changed is told together** when nobody looked at the menu in between: the oldest value, and the newest.

### Gap register (§178)

- **Windows** needs a run on a real Windows computer before release, the WSL check included. It has been driven on Linux only.
- **macOS** can't be tried by the owner. CI covers the tests and not the look of it.
- **A person who uses only the CLI** gets `--setup`, which opens the TUI once.
- **A provider whose list of models needs no key** would pass a wrong one. The wizard says that it couldn't check for the four that are known (OpenRouter, Hugging Face and ModelScope's two sites), and which providers belong there was not measured against each one.
- **How long the steps take people** hasn't been measured.

---

## §179. A reply the provider stopped for its content says so, and runs no tool call

**Asked by the owner on 2026-12-31 and built the same day (#514).** The owner asked how the harness handles a provider's refusal, and chose two parts: this one, which is honest about a reply that was stopped part way, and a second model to try, which is a section of its own.

### What the code did (main `f8dd33f`, 0.4.12)

ROADMAP_v3 §126's NR3 made a reply the provider withheld WHOLE a clear error, and kept one with text or a call in it, because what a filter cut short is the person's to read. Its gap register says that such a reply is not flagged. Driven through the real SDKs, branches, loop and storage, with a local server in the providers' place:

| How the stream ended, after half an answer | `stop_reason` | Stored with the turn |
|---|---|---|
| Anthropic, `stop_reason: "refusal"` | `complete` | nothing |
| OpenAI-compatible, `finish_reason: "content_filter"` | `complete` | nothing |
| Google, `finishReason: "SAFETY"` | `complete` | nothing |
| The ChatGPT plan, incomplete for `content_filter` | `complete` | nothing |

- **A tool call in such a reply was run**, with its usual approval. Anthropic's page on streaming refusals says to wait for the stop reason before running a tool, because a refusal can come after a whole call and then stands in the place of `tool_use`.
- **Anthropic's `stop_details` was never read**: the category and the sentence that say why.
- **A policy code in an open stream was retried.** OpenAI documents `cyber_policy` and no error type for it, and an error with no known type inside an open stream is read as weather (§126 did not change that). So the declined request was sent twice more.

### Decisions (SF1-SF7)

| # | Decision |
|---|---|
| **SF1** | **A reply the provider stopped for its content after some of it had arrived ends the turn as `refused`** (owner). `ModelResponse.finish_reason` is `CONTENT_STOP` in all four branches, the second value of the field §104 added, and `stop_reason` gets its sixth. Read above the spend cap: raising a cap does not bring back the rest. **NR3 amended:** the text is still kept, and now says what it is |
| **SF2** | **What the provider said is kept in one shape**, `{reason, category, said}`, each part only where it was sent: Anthropic's `stop_details`, Google's `finish_message`, an error's code and message. It goes through §126's excerpt rule, so it is redacted, on one line and at most 300 characters. Both shells print it on the stopped-early line, and NR3's error names the category |
| **SF3** | **No tool call in such a reply runs** (owner), whole ones included. Each is answered with an error, written before anything is announced, because a call with no result leaves a thread that can't be continued (#42) |
| **SF4** | **The stored turn says it was stopped, and why**, only when it was, so every other row is written as before. Replay draws the live turn's own line under it, and `resume.thread_tail` reads it as `refused`. Nothing sends it to a provider |
| **SF5** | **An error code that declines content is the same stop, and is not retried.** `cyber_policy` (owner), and by the same reasoning `bio_policy` and `misalignment_policy_violation`, which are in the pinned SDK's list of codes, `content_filter` (Azure), `content_policy_violation`, and OpenRouter's `error_type` of `refusal` or `content_policy_violation`. By code, never by the sentence. In an open stream with text it ends the reply as SF1 does; with none, or on the request itself, it is NR3's error. `invalid_prompt` is left out, because it names a malformed request too |
| **SF6** | **Everything that asked "did it finish?" is told.** A prose pass with text is traced as `STOPPED (refused)` and used, the locked rule for a pass that ended early; one with none fails. A JSON answer is used if it parses and passes its check, and otherwise fails with `RefusedAnswer`, never sent a corrective. It is not a `CutOffAnswer`, so a batch is not asked again in halves: smaller questions are no answer to a provider that declined the content. A resumed pass asks once for the whole answer. A subagent's parent, a study's cell and its judge say the provider stopped it |
| **SF7** | **A stopped summary never replaces a conversation.** The compactor's reply is not asked for again; a whole one from an earlier try is used, and with none the fold is skipped |

SF1 and SF3 are the owner's, from the plan's part 1. SF5's `cyber_policy` is too. The rest follows from them, and the devlog entry has what was turned down.

### What §179 deliberately does not change

- **A reply withheld whole** is NR3's error, with the category added.
- **What the thread holds.** The question that was declined and the half answer stay in it, so later turns can be declined too, and NR3's error already says so. Anthropic's page advises taking the turn out of the history; NR3 chose to keep it.
- **A model that declines in its own words.** No provider marks that reply, so nothing here can tell it from an answer.
- **The spend cap and the output ceiling**, for every reply a provider did not stop.

### Gap register (§179)

- **No live refusal has been through this code.** The spellings are the pinned SDKs' own and the providers' documentation, driven offline.
- **`cyber_policy` is documented without its error type or its HTTP status**, and is missing from the pinned SDK's list, which has `bio_policy`. The code alone is read, wherever it stands.
- **The SDKs' `refusal` text field is not read.** An OpenAI model can put its own refusal there instead of in the answer. Such a reply holds no text and is asked about as an empty one (NR5).
- **The usage of a stream that an error ended is not known**, so `/usage` shows it as not reported.
- **A stopped reply's tool calls are drawn on replay** as every call is, with the stopped-early line under them.

## §180. A second model a person sets answers when a provider stops a reply for its content

**Asked by the owner on 2026-12-31 and built the same day.** It is the second part of the plan §179 came from. The owner's question was whether the harness handles a refusal by going on with another model; it did not, for any provider. The four choices in FB1 to FB3 and FB7 are the owner's picks from that plan.

### What there was to work with

- **Anthropic can switch models itself**, on its own servers, for a request that names the models to try. It covers Claude only, is a beta, and does not list every Claude model. Its page says which stops it retries: `cyber`, `bio`, `cryptanalysis`, `frontier_llm` and a stop with no category. It says that `reasoning_extraction` needs a different prompt rather than another model, and that `general_harms` is never retried there.
- **OpenRouter can too**, with a `models` list it tries in order, also after a moderation refusal. It covers what OpenRouter routes and nothing else. No other provider in the roster documents one.
- **A run could already change models between turns** (`/model`), so a conversation one provider wrote is readable by another: every branch translates the neutral history, and a reasoning block goes back only to the model that wrote it (§44).

### Decisions (FB1-FB9)

| # | Decision |
|---|---|
| **FB1** | **The harness switches, for every provider, once, with the same request** (owner). In `RunAgentLoop._run_steps`, so chat, a wake, a subagent, a research pass, the reviewer and the compactor all get it from one place. On both kinds of stop: withheld whole (`NoReply`, NR3) and stopped part way (§179). Nothing in the request is reworded, shortened or explained to the second model. Two things are its own: its name in the sentence `with_persona` ends on, and an effort level checked against it from what was asked for. The switch is not a retry, so the second model has the ordinary retries for a dropped connection |
| **FB2** | **Off until a person names a model, and then by itself** (owner). A fourth role in `core/pipeline_models.py`, `fallback`, set by `/fallback` in both shells and remembered, over `fallback_model` in `config.yaml`, which `/config` reaches behind its authority question. `settings.json` refuses the key by name: it is sent the whole conversation, and a cloned repository's file outranks the user's. Each shell names a set pair as it opens |
| **FB3** | **It answers until the turn, or the research pass, ends** (owner). A pass's corrective runs and its resume are further runs on its thread, so they read the switch off the thread and start on the second model. Only while the run is asked for the model that stopped, and the second model is still the one set: a person who resumes on another model gets that one |
| **FB4** | **Three stops are not tried again, and the turn says so:** `reasoning_extraction` (owner), and by the providers' own accounts `general_harms` and OpenAI's `misalignment_policy_violation`, which is about what the model was doing. Nor when the second model is the one that stopped, when the turn has reached its spend cap, or when a person has pressed stop |
| **FB5** | **If it stops too, the turn ends with both reasons** (owner). The second refusal carries the first under `before`, so every line that reports a stop reports both |
| **FB6** | **Each reply it gives says who gave it, and in place of whom**, stored with the row on §104's terms and sent to no provider. Replay draws the live line from it, once a turn. A subagent's result tells its parent, and its line goes to the log, because a drained run's events reach no screen |
| **FB7** | **The stopped half is taken back, counted, and never stored** (owner, the first part). `retract` from batch 113, then the line. It was paid for, so it is billed under the model that wrote it. Whether the second model can be used is settled first: if it cannot, the turn ends as §179 ends it, with the text still there |
| **FB8** | **A research run names the pass and the model** (owner), in a report section, in the trace and in the settings record, written as the switch happens so a run that fails later keeps it. **And it says when one model ended up both writing and checking**, which a second model can cause from either side of the critic. A run with no critic of its own had that from the start and is told nothing new. `--model-table` leaves such a run out and counts it, because its figures are two models' |
| **FB9** | **A study never uses it.** Its cells and its judge measure the models they name |

### What §180 deliberately does not do

- **Use Anthropic's or OpenRouter's own fallback.** Each would be a second way, for one provider only. Either can be added under this one.
- **Tell a model's own polite no from an answer.** No provider marks one, and guessing from the words would switch on answers that are fine.
- **Pick a second model for anyone**, or suggest one when a reply is stopped.
- **Ask before each switch.** Naming the model is the answer, and a question would hold up a run nobody is watching.

### Gap register (§180)

- **No live refusal has been through this code.** Driven through the real SDKs, branches, loop and storage for each pair of providers, with a local server answering.
- **A stopped pass that was already past its critic keeps its earlier checks.** The run says one model was on both sides; it does not run the checks again.
- **A helper run is recorded without its name.** The loop knows a run is a subagent, the reviewer or the compactor, and not which.
- **A background subagent's result does not carry the line.** The log has it.
- **A thread longer than the second model's window** is folded first, by the ordinary trigger, on the second model.
