# Venastine Research Harness

**Venastine Research Harness is an open-source, security-first agentic harness for large language models. Its research pipeline answers a question, then breaks the answer into claims, checks each one against the sources it cites, critiques it, and tiers it by a formula in code rather than by the model's own word, and it leaves every step on disk for you to check.**

<p align="center">
<a href="https://huggingface.co/spaces/SolenopsisCampo/VenastineHarnessDemo"><img alt="Try the demo on a Hugging Face Space" src="https://img.shields.io/badge/Demo-Hugging%20Face%20Space-1783FF?logo=huggingface&amp;logoColor=white"></a>
<a href="https://www.modelscope.ai/studios/Venastine-Research/VenastineHarnessDemo"><img alt="Try the demo on a ModelScope Studio" src="https://img.shields.io/badge/Demo-ModelScope%20Studio-1783FF?logo=modelscope&amp;logoColor=white"></a>
<a href="https://huggingface.co/Venastine-Research"><img alt="Venastine-Research on Hugging Face" src="https://img.shields.io/badge/Hugging%20Face-Venastine--Research-FFC107?logo=huggingface&amp;logoColor=white"></a>
<a href="https://www.modelscope.ai/organization/Venastine-Research"><img alt="Venastine-Research on ModelScope" src="https://img.shields.io/badge/ModelScope-Venastine--Research-624AFF?logo=modelscope&amp;logoColor=white"></a>
<br>
<a href="https://github.com/YahyaHammad/Venastine-Research-Harness/releases/latest"><img alt="Latest GitHub release" src="https://img.shields.io/github/v/release/YahyaHammad/Venastine-Research-Harness?logo=github&amp;label=release"></a>
<a href="https://www.npmjs.com/package/@yahyahammad/venastine"><img alt="npm package @yahyahammad/venastine" src="https://img.shields.io/npm/v/%40yahyahammad%2Fvenastine?logo=npm&amp;label=npm"></a>
<a href="https://github.com/YahyaHammad/Venastine-Research-Harness/actions/workflows/tests.yml"><img alt="Tests on main" src="https://img.shields.io/github/actions/workflow/status/YahyaHammad/Venastine-Research-Harness/tests.yml?branch=main&amp;label=tests&amp;logo=githubactions&amp;logoColor=white"></a>
<a href="#setup"><img alt="Python 3.11, 3.12, 3.13 and 3.14" src="https://img.shields.io/badge/python-3.11%20%7C%203.12%20%7C%203.13%20%7C%203.14-3776AB?logo=python&amp;logoColor=white"></a>
<a href="./LICENSE"><img alt="License: Apache-2.0" src="https://img.shields.io/badge/license-Apache--2.0-F5DE53"></a>
<br>
<a href="https://www.linkedin.com/company/venastine-research"><img alt="Venastine Research on LinkedIn" src="https://img.shields.io/badge/LinkedIn-Venastine%20Research-0A66C2?logo=linkedin&amp;logoColor=white"></a>
<a href="https://www.linkedin.com/in/yahya-a-hammad/"><img alt="Yahya Hammad on LinkedIn" src="https://img.shields.io/badge/LinkedIn-Yahya%20Hammad-0A66C2?logo=linkedin&amp;logoColor=white"></a>
</p>

![The Venastine Research Harness terminal interface: a chat turn showing the model's reasoning and a rendered Markdown table](docs/assets/Venastine_Research_Harness_Demo_Photo.png)

<p align="center">
<a href="https://getaiatlas.com/projects/YahyaHammad/Venastine-Research-Harness"><img alt="Mapped by AI-Atlas" src="https://getaiatlas.com/api/badge/YahyaHammad/Venastine-Research-Harness" width="300"></a>
</p>

An agentic harness built from scratch — no LangChain, no agent framework — with two modes that share the same machinery:

- **Chat** — a normal tool-using assistant loop.
- **Research** — a ten-pass pipeline that writes an answer, then independently fact-checks and critiques its own claims, audits the assumptions hiding underneath them, scores every claim by a fixed formula rather than by asking the model how sure it is, and revises only what came back flagged.

Works with Anthropic, any OpenAI-compatible provider (OpenAI, DeepSeek, Groq, Mistral, local endpoints), and Google Gemini.

The design premise is that a model's own confidence is not evidence. Everything in the research pipeline exists to replace "the model said it was sure" with something you can audit: which claims were checked against sources, which critique survived, which assumptions were never stated, and which numbers produced the final tier. The harness does not make a model a better scientist; it makes the model's work checkable.

## What it gives a researcher

- **Confidence is a formula you can read.** Six of the pipeline's stages make no model call. Pass 5 tiers every claim from its grounding, the critic's severity and the assumptions flagged against it, with weights in [`confidence_scoring.py`](core/reasoning/confidence_scoring.py), not from the model's opinion of its own work.
- **Quotes are checked against the page.** The grounding pass is asked for the verbatim span it relied on, and the harness looks for that span against the text of the page the run actually fetched.
- **Every run leaves a record.** `output/<run_id>/` keeps each pass's JSON, the text and hash of every source page, a trace, the draft with each claim's tier marked where it was made, and `claim_graph.html`, which draws what each claim rests on.
- **You can test it on your own questions.** A [study](docs/STUDIES.md) answers each of your questions with the pipeline and with one agent given the same model, tools and token budget, and can run the pipeline with one pass removed. It makes a packet for blind grading, can have a model you name grade the answers beside you, and reports the grades by arm.
- **It is secure by default.** Every tool declares what a call may cost, the file tools and the shell are off until you turn them on, every MCP tool asks before each call, shell commands are classified and only a read-only one runs without asking, a cloned project is untrusted until you say otherwise, and provider keys live in an encrypted store. See [Security model](#security-model).

<!--
  EXAMPLE OUTPUT GOES HERE, once a real run exists: one command, a trimmed
  excerpt of that run's report.md and 01_annotated_draft.md, and a screenshot
  of its claim_graph.html. Never an invented run, and never the run's
  sources/ or supplied/ folders (see "Source use and publishing" below).
-->

## Quickstart

```bash
npm install -g @yahyahammad/venastine   # or the one-line installers under Setup
cd ~/my-project && venastine --tui      # launch from the folder it may work in
```

The first launch opens a short setup: pick a provider, sign in or paste a key, and choose a model. In the interface, `/connect` adds another provider, and `/research <your question>` starts a research run. [ASKING.md](docs/ASKING.md) says what makes a question work well. To try it with nothing installed, use the [hosted demo](#try-it-online).

If Venastine is useful to you, a star helps others find it.

## The research pipeline at a glance

```mermaid
%% Venastine research mode — bird's eye view of the CURRENT pipeline.
%% Companion to the detailed set in claude/research-mode/ (files 00-05).
%% Dashed = off by default. Stages that make no model call say so.
%% NOTE on labels: bold and line-break tags render everywhere tested. The small
%% tag does not — some viewers escape it into visible text, others ignore it —
%% so hierarchy here comes from bold headers, never from font size.
%%{init: {"flowchart": {"wrappingWidth": 420, "nodeSpacing": 35, "rankSpacing": 45}}}%%
flowchart TD
    ORIGQ["<b>Original query</b>"]
    P0["<b>Pass 0 · Preliminary plan</b><br/>reads the query alone · what needs establishing,<br/>which entities matter"]
    P1["<b>Pass 1 · Initial generation</b><br/>query + plan as LOOSE context<br/>prose only — no self-hedging, no self-tagging"]
    ENS["<b>Ensemble mode</b><br/>one candidate per entry in ENSEMBLE_MODELS —<br/>DIFFERENT MODELS, not resampling<br/>a failed candidate is traced and skipped"]
    P2["<b>Pass 2 · Claim extraction</b><br/>reads the raw response ONLY<br/>JSON list of atomic claims, INDEPENDENTLY classified<br/>factual · synthesis · speculative<br/>ensemble: union of claims + asserted_by_candidates"]
    D0{"<b>Claim type?</b><br/>pure code"}
    P3a["<b>3a · Source grounding</b><br/>critic model · entities deduplicated IN CODE<br/>one search per unique ENTITY, not per claim<br/>query re-derived from the entity, not the phrasing<br/>into grounded · partial · ungrounded"]
    P3b["<b>3b · Critic pass</b><br/>critic model · reads the raw response and the<br/>grounded claims, returns fallacies, contradictions,<br/>severity"]
    P3c["<b>3c · Completeness</b><br/>reads the ORIGINAL QUERY AND PLAN ONLY,<br/>never Pass 1's answer, returns gaps + coverage_score"]
    P4["<b>Pass 4 · Assumption audit</b><br/>ALL claims + grounding + critic + completeness<br/>hidden premises · framing · domain gaps<br/>runs BEFORE Pass 5, by design"]
    P5["<b>Pass 5 · Confidence tiers</b><br/>PURE CODE, ZERO MODEL CALLS<br/>0.5 x grounding + 0.35 x (1 - severity) - 0.15 per flag<br/>ensemble: a claim at most half the candidates asserted<br/>is marked contested, not deducted<br/>non-factual capped at 0.65 · thresholds .8 / .55 / .3<br/>ungrounded factual is UNVERIFIED whatever the score<br/>gaps become UNVERIFIED_COVERAGE, not claims"]
    D1{"<b>Tier in LOW or UNVERIFIED,<br/>or contested?</b><br/>pure code"}
    P6a["<b>Pass 6a · Revise</b><br/>the flagged claims, up to 20 a call<br/>each paired with the feedback that flagged it<br/>retry_count increments for the ROUND, not per reply"]
    P6b["<b>Pass 6b · Re-validate</b><br/>critic model · the revised subset only<br/>re-runs 3a + 3b, then Pass 5 re-scores THAT batch<br/>does NOT re-run Pass 4 — assumption flags never clear"]
    D1b{"<b>Still flagged?</b><br/>pure code"}
    D2{"<b>Retry cap reached?</b><br/>pure code · MAX_PIPELINE_RETRIES = 2"}
    FB["<b>Fallback</b><br/>templated · keeps the tier 6b gave<br/>marked exhausted, with a note"]
    P6c["<b>Pass 6c · Annotate</b><br/>templated, no model call<br/>final_text and a [TIER] tag on every claim"]
    MRG["<b>Merge</b><br/>pure code · claim set + coverage gaps"]
    FIN["<b>Final synthesis</b><br/>writes the report FROM the tiered claims,<br/>so it cannot assert what the claim set does not carry"]
    REV["<b>Post-pipeline review</b><br/>off by default · a subagent reads the DISTILLED<br/>artifacts and proposes corrections<br/>every change needs consent; no consent route means<br/>nothing applied · an accepted fix re-runs synthesis"]
    OUT["<b>PipelineRun</b><br/>final_report · claims (tier + score_breakdown) ·<br/>assumptions · coverage_gaps · trace · granted_calls ·<br/>pass_threads, plus the /output/RUN_ID/ directory"]

    ORIGQ --> P0 --> P1
    ORIGQ -. "query + plan, never Pass 1's answer" .-> P3c
    P0 -.-> P3c
    P1 -. optional .-> ENS
    ENS -. "candidates concatenated as labelled input" .-> P2
    P1 --> P2
    P2 -. "asserted_by_candidates" .-> P5
    P2 --> D0
    D0 -- "factual" --> P3a --> P3b --> P3c
    D0 -- "synthesis / speculative<br/>(never grounded)" --> P3c
    P3c --> P4 --> P5 --> D1
    D1 -- "flagged" --> P6a --> P6b --> D1b
    D1b -- "still flagged" --> D2
    D2 -- "no · loop" --> P6a
    D2 -- "yes · exhausted" --> FB --> P6c
    D1b -- "now clean" --> P6c
    D1 -- "clean" --> P6c
    P6c --> MRG --> FIN --> REV --> OUT

    classDef teal fill:#0d5c4e,stroke:#0d5c4e,color:#a7e8d4
    classDef purple fill:#463a8f,stroke:#463a8f,color:#c9c0f0
    classDef blue fill:#1f5f8b,stroke:#1f5f8b,color:#bcdcf0
    classDef brown fill:#8a3f10,stroke:#8a3f10,color:#f2c396
    classDef maroon fill:#7a1f4b,stroke:#7a1f4b,color:#f0b8d4
    classDef olive fill:#4a6b1f,stroke:#4a6b1f,color:#d4e8b0
    classDef gray fill:#4a4a4a,stroke:#4a4a4a,color:#e0e0e0
    classDef dashed fill:#2e2e2e,stroke:#888,stroke-dasharray: 4 3,color:#cfcfcf

    class P0,P1,FIN,MRG,OUT teal
    class P2,P4 purple
    class P3a,P6b blue
    class P3b,P6a brown
    class P3c maroon
    class P5 olive
    class D0,D1,D1b,D2,FB,P6c gray
    class ORIGQ,ENS,REV dashed
```

[How the research pipeline works](#how-the-research-pipeline-works) below goes through each pass. The diagram's source is [`docs/assets/research-mode-birds-eye.mermaid`](docs/assets/research-mode-birds-eye.mermaid), and a test keeps this copy identical to it.

## For researchers

- **Using it:** start with [ASKING.md](docs/ASKING.md), then run a [study](docs/STUDIES.md) on questions from your own field before you rely on it.
- **Sharing a study:** post it in [Discussions](https://github.com/YahyaHammad/Venastine-Research-Harness/discussions), and tag [Venastine Research](https://www.linkedin.com/company/venastine-research) if you post it on LinkedIn too.
- **Contributing:** [CONTRIBUTING.md](docs/CONTRIBUTING.md#ways-to-contribute) lists the kinds of contribution the project is set up for.
- **Finding your way around the docs:** [docs/README.md](docs/README.md) sorts them by who they are for.
- **Citing it:** see [Citing](#citing).

Planned, and not built yet: research suites for particular disciplines, added as plug-in packs of agents, skills and tools; research mode in the benchmark runner (`bench/`), which compares chat mode on public benchmarks today; and handing a whole experiment to the harness from design to write-up. Nothing above depends on them.

---

## Try it online

The same harness runs in your browser, nothing to install, on a [Hugging Face Space](https://huggingface.co/spaces/SolenopsisCampo/VenastineHarnessDemo) and a [ModelScope Studio](https://www.modelscope.ai/studios/Venastine-Research/VenastineHarnessDemo). Each tab gets its own session, deleted when the tab closes.

- **Connect a model with a sign-in.** `/connect huggingface` and `/connect openrouter` work on both, and `/connect modelscope` (modelscope.ai) or `/connect modelscope-cn` (modelscope.cn) wherever the deployment can complete that site's sign-in. Requests use your own account's allowance, and the landing page links each provider's page for revoking access.
- **The shared demo takes no pasted key**, and it does not offer the file and shell tools. A private duplicate of the Space in single-user mode takes both (set `VENASTINE_SINGLE_USER=1` in Hugging Face's duplicate dialog), and so does an install.
- **It runs a commit of `main` that passed every CI check**, named in each page's footer: the Space is redeployed automatically once all of them pass, and the Studio by hand with the same checks. [PRIVACY.md](docs/PRIVACY.md#the-hosted-demo-roadmap_v3-79) says what a hosted session changes.

---

## Setup

**Python 3.11 or newer**, for every local install. `mcp_client/client.py` uses `asyncio.timeout`, which is 3.11+, and 27 sites use runtime `X | Y` annotations (3.10+). `pyproject.toml` declares the floor, so an install refuses an older interpreter rather than failing later from inside the MCP connect path.

### Install directly from GitHub

Requires **Python 3.11+**, including its `venv` module. Node, npm, Git, and
administrator access are not needed. On Linux/macOS (Bash and curl):

```bash
curl -fsSL https://raw.githubusercontent.com/YahyaHammad/Venastine-Research-Harness/main/install.sh | bash
```

On Windows (PowerShell):

```powershell
irm https://raw.githubusercontent.com/YahyaHammad/Venastine-Research-Harness/main/install.ps1 | iex
```

You can also download and inspect the scripts before running them. They
download the shared Python installer completely, then execute it. It resolves
`main` to a full commit ID, downloads that source archive, and installs the
runtime dependencies in an isolated environment. It does not install Python.
When `uv` is on your PATH, it installs them — copying files rather than linking
them out of its cache — and pip does otherwise, or if uv fails. With no Python
3.11+ on your PATH, the scripts also ask uv for one it already has, and never
download one.

The source lives under `~/.local/share/venastine/app`, with a `venastine`
command in `~/.local/bin` (`venastine.cmd` on Windows). When that directory is
not on your PATH yet, the installer puts it there for the terminals you open
afterwards, the way npm's global commands already are. On Windows it appends
it to your user PATH, and to the PowerShell window that ran the installer. On
macOS and Linux it adds a marked block to your own shell's startup file —
`~/.zshrc`, `~/.bashrc`, fish's `conf.d/venastine.fish`, or `~/.profile` for
other shells, plus the bash login file you already have on macOS. Running it
again adds nothing twice. To leave PATH alone, set
`VENASTINE_NO_MODIFY_PATH=1` or pass `--no-modify-path`. If another
`venastine` — an npm install, say — comes first on your PATH, the installer
names it and prints this command's full path instead.
Then, from your project directory, run `venastine --tui`. With no model connected
yet, it opens [the setup](#the-setup).
`venastine --venastine-doctor` shows the installed version, commit, interpreter,
and state paths. Credentials and conversation state follow the same rules
as the npm installation below.

Where it finds Python 3.12 or newer, the installer also adds
`venastine-bench`, the optional benchmark runner (`bench/README.md`), in an
environment of its own beside the harness's. It looks at the Python running
the installer, then `python3.14`, `python3.13` and `python3.12` on your PATH
(the `py` launcher's on Windows), then a Python uv already has, and never
downloads one. With none, it says so and skips the runner; the harness is
installed either way, and so it is when the runner's own install fails.
An update keeps the runner's environment while `bench/requirements.txt` is
unchanged. `VENASTINE_NO_BENCH=1` or `--no-bench` leaves the runner out.

Rerun the installer to update, after closing running Venastine sessions. It
builds a fresh environment before replacing the active source and carries
your `config.yaml` edits forward through the existing settings merger.
Previous source trees (`previous-*`) stay under the install directory for
recovery. Python environments stay in `~/.config/venastine/runtime/github-*`,
inside the user tier the harness already protects from tool writes. Updates
therefore use more disk space. An unrelated existing directory or command is
never replaced.

Choose a branch, tag, or full commit ID with `VENASTINE_REF`; choose locations
with `VENASTINE_INSTALL_DIR` and `VENASTINE_BIN_DIR`, or a Python executable
with `VENASTINE_PYTHON`; `VENASTINE_NO_MODIFY_PATH=1` leaves PATH alone, and
`VENASTINE_NO_UV=1` installs with pip even when uv is on your PATH, and
`VENASTINE_NO_BENCH=1` leaves out the benchmark runner. Set
these before running either command. The default
ref is `main`; older refs without `bin/venastine.py` cannot use this installer.
The installer itself is downloaded from `main`, even when selecting another
source ref. Bash also forwards options to the helper:

```bash
curl -fsSL https://raw.githubusercontent.com/YahyaHammad/Venastine-Research-Harness/main/install.sh | bash -s -- --ref main
```

From a checkout, `python scripts/install.py --help` lists the same options
without downloading or installing anything. To remove a GitHub installation,
remove its commands (`venastine`, and `venastine-bench` if it added one), its
install directory, the `github-*` and `bench-*` runtime directories it
created, and the PATH entry it added — from your user PATH on Windows, or the
block between the `venastine GitHub installer` markers in your shell's startup
file; other state in `~/.config/venastine` and artifacts in your projects
remain separate.

### From npm

```bash
npm install -g @yahyahammad/venastine
venastine
```

For the full TUI experience you can use:
```bash
venastine --tui 
```


**npm handles the setup for you.** It delivers the harness as a folder of source — there is no bundled binary — and Python still runs it, so the only prerequisite you provide is an interpreter on PATH. Everything after that happens on first launch: the launcher finds a suitable Python, tells you which one and what it is about to install, and builds an isolated environment with the pinned dependencies once you agree — with uv when it is on your PATH, as the GitHub installers do. It asks every time it would install something, never installs during `npm install` itself, and refuses rather than proceeding when there is no terminal to ask in.

Two things differ from a clone, both to make a command you run from anywhere behave sensibly:

* **Credentials** are in one encrypted store for your user, `~/.config/venastine/providers.db`, whatever directory you launch from (ROADMAP_v3 §124). A `providers.json` in `~/.config/venastine` is moved into it at the next launch. One in the launch folder is not, because the agent works there: the launch names it and says where to move it (§147).
* **Conversation state** — `app.db` and the log — lives in `~/.config/venastine/`, so threads and memories follow you between directories instead of each folder getting its own silo. Research reports still land in `./output` beside the work that produced them, and the file-ops workspace stays in the current directory because it is a permission boundary. An existing `./app.db` always wins, so running the command inside a clone uses that clone's data.

**Updating keeps your settings.** `npm update` replaces the package directory wholesale, `config.yaml` with it, so the launcher merges your own values back in before the harness starts and prints what it kept. Settings you never touched pick up the new version's defaults, and keys the new version adds arrive at theirs; a value the new version no longer accepts is dropped on its own and named, rather than costing you the rest. It works for values set with `/config` and for ones you edited in the file by hand, a list like `ensemble_models` included. The one case it cannot help with is an edit made after your last session and never launched before you updated -- npm has already replaced the file by the time anything of ours runs.

`venastine --venastine-doctor` prints every one of those resolved paths, plus the interpreter and environment it found.

#### With yarn, bun or pnpm

The same package installs from the npm registry with the other package
managers, and everything above about the launcher applies to each. The
launcher still needs Node.js 18 or newer, and the harness Python 3.11 or newer.

```bash
yarn global add @yahyahammad/venastine
```

```bash
bun add -g --backend=copyfile @yahyahammad/venastine
```

```bash
pnpm add -g --config.package-import-method=copy @yahyahammad/venastine
```

To update, run the same command with `@latest` after the package name.

* **yarn means Yarn 1 (classic).** Yarn 2 and later have no global install.
* **bun and pnpm need the copy flag, on updates too.** By default both
  hardlink the package's files out of a shared cache or store, so the
  harness's own source, which it protects from tool writes, would have a
  second name in a folder it does not protect. The flag makes them copy,
  as npm and yarn do.
* **pnpm does not carry `config.yaml` edits across an update.** It puts
  every install in a new directory, and the harness keys your saved
  `config.yaml` values by the install's directory, so after an update the
  values you set with `/config` or by editing that file are back at the
  shipped defaults. What lives in `~/.config/venastine` (`settings.json`,
  keys, conversations and memories) is unaffected. `/setup` offers to
  bring them over from the install before.

### The setup

The first `venastine --tui` with no provider set up opens a guided setup, once. **Quick
setup** takes a provider, a sign-in or a key, and a model. **Full setup** takes the same and
then walks through the settings by group, with a check for Docker or Podman; Quick setup's
last screen leads into it. Esc on any screen closes it, and the app opens as it would have.
Nothing is written to `config.yaml` until the last screen, which lists every change. A key is
saved when you give it, in the encrypted store.

- **At any time:** `venastine --setup`, or `/setup` in the interface. It can also start over
  with the shipped settings after an update, and bring your settings from another install on
  this computer.
- **After an update,** it opens only when an everyday or a security setting is new, or has a
  new default that you were using, and "Keep as is" is the first choice.
- **It doesn't open by itself** without a terminal, in a hosted copy, in a git checkout, with
  the line-based CLI, or once you have closed it. The line-based CLI has no screens to show it
  on, so it says in one line how to open it while no provider is set up, and a launch there
  doesn't count as having been through it.
- **The model you pick** is remembered as `/model` remembers one: whichever you used last is
  what the interface opens on. The line-based CLI uses the one the setup wrote.
- **For a script or a Dockerfile,** `venastine --set max_steps=100 --set effort=medium`
  writes settings and exits, all of them or none. It refuses a setting that decides what may
  run without asking: `--preset` sets those.

### From a clone

```bash
pip install -r requirements.txt
```

This is the contributor path and what the rest of this document assumes.

`markitdown` is an optional extra (`pip install -e ".[documents]"`) — its only consumer is behind `read`/`write`/`edit`, which are denied by default and cannot be enabled at runtime. The PDF export path is likewise optional: `pip install -e ".[pdf]"`.

<a id="two-credential-stores-deliberately-separate"></a>

### Three credential stores, deliberately separate

| What | Where | Managed by |
|---|---|---|
| **LLM provider keys** (Anthropic, OpenAI, Google, …) | the encrypted store, `~/.config/venastine/providers.db` (or the `providers.json` that `AGENT_PROVIDERS_FILE` names) | `credentials.py` over `provider_store.py`; template at `providers.json.example` |
| **Tool API keys** (GitHub token, NVD key, …) and the OpenAlex key | `.env` | `env_secrets.py`, template at `.env.example` |
| **Shell backend secrets**: an SSH target's key passphrase, login password and sudo password, and a WSL sudo password | `~/.config/venastine/secrets.json`, sealed under a master passphrase you type once a session (or the file `AGENT_SECRETS_FILE` names) | `security/secrets.py`; written by `/ssh` (`--ssh`) and `/secrets` (`--secrets`). See [SSH targets](#ssh-targets) |

```bash
cp .env.example .env     # fill in only the keys your tools actually need
```

**Provider keys need no file.** `/connect` (and `/providers`, §125) save them to an encrypted store, one per user. Each key is sealed with AES-256-GCM under a data key that your OS keystore holds: Windows Credential Manager, the macOS Keychain or a Linux Secret Service. Nothing asks, and an unattended run starts. Where no keystore answers (a headless Linux box, some WSL setups), the store is made under a passphrase you choose at the first launch and type at each one after. A `providers.json` you already have is moved into the store at the next launch and deleted. To keep using a plaintext file, which is how a deployment or a CI job hands the harness its keys, name it with `AGENT_PROVIDERS_FILE` (`cp providers.json.example providers.json`, then add your key).

Without a provider configured every model call fails — both shells say so at launch (#138). **In the TUI, `/connect` configures one for you**: `/connect` lists the providers it knows, `/connect <name>` asks for the key in a masked prompt and saves it (0600), and `/connect custom <NAME> <url>` adds any OpenAI-compatible endpoint. Three providers let you **sign in instead of pasting a key**, because their own documentation invites a third-party app to: `/connect huggingface` uses Hugging Face's device code flow (its [OAuth guide](https://huggingface.co/docs/hub/oauth) — a code to confirm on huggingface.co, with the `inference-api` scope only) through the project's own app, named by `hf_oauth_client_id` in `config.yaml`, and `/connect openrouter` uses [OpenRouter's PKCE flow](https://openrouter.ai/docs/guides/overview/auth/oauth), which shows a code to paste back and makes a key you can delete at openrouter.ai/keys. And `/connect chatgpt` signs in to a ChatGPT Plus or Pro plan through [OpenAI's Sign in with ChatGPT](https://developers.openai.com/siwc), which offers it to open-source apps running on your own machine: the page comes back to a one-shot listener on 127.0.0.1, so it works in a local install and never on a hosted one. Once you are signed in, `/model CHATGPT <model>` chats on the plan: the header says "Using ChatGPT plan" with a Manage usage link, and a usage limit stops and points there rather than retrying. Everything else is a pasted key. Either way the next turn uses the new key without a restart. **`/disconnect <name>` undoes it**: it asks first, then blanks the key (the entry's other settings stay for a later `/connect`) and says where to revoke the key itself, or signs out of the ChatGPT plan, revoking it at OpenAI; Several ChatGPT accounts can be saved: `/connect chatgpt` lists them by email and can add another, each window keeps the account it chose, signing out keeps an account's registration as OpenAI asks, and `--forget` removes that account from this install. The selected model stays remembered, but the header says "Signed out | use /connect or add API key", including after a restart, so you can reconnect or choose another provider through OAuth or an API key.

**`/providers` edits what is configured.** It lists every provider with its base URL and whether a key is held, never the key. Choose one to change its base URL (on an OpenAI-compatible entry), its key, or its flags, or to delete it after a yes. The last row makes a new OpenAI-compatible entry from a name, a base URL and, optionally, a key. The key field is masked, and left empty it keeps the stored key; a box removes it. A name, URL or key the harness would refuse is refused while the form is still open, with what you typed kept. A save goes where your entries are kept, the store or the file `AGENT_PROVIDERS_FILE` names, and the next request uses it without a restart. The provider the session is using cannot be deleted until `/model` switches away, and a key connected for this session only on a shared demo is not editable.

`providers.json` and `.env` are gitignored. They are kept apart on purpose: provider keys are read by one module at model-call time, while tool keys are handed to code that talks to third parties. Mixing them would put every tool's secrets in reach of the credential path and vice versa. The third store holds what a shell backend needs to log in or run as root. It opens only under its own master passphrase, typed once a session and never written to disk, so a command the agent runs reads ciphertext, and a stored value is stripped from every tool result. If it is ever unclear which file a new secret belongs in, it belongs in `.env` unless a model provider is going to authenticate with it.

---

## Running it

**Run it from the directory you want to work in, not from the harness's own.** The directory you
launch from is the *project* — workspace trust, `.venastine/`, `/init`'s destination and
project-scoped memories all follow it — so launching from the install tree would make the harness
its own project, and that is refused at startup (exit 2). Either of these is the answer:

```bash
cd ~/my-project && python /path/to/venastine/main.py   # the project is where you are
AGENT_WORKSPACE=~/my-project python main.py            # or name it, from anywhere
```

```yaml
# or, in config.yaml, for a setup with no variable to set
workspace_dir: ~/my-project
workspace_is_project: true
```

Working on the harness itself is `AGENT_WORKSPACE=./workspace`, the harness's own `workspace/`
folder, which is exempt. `workspace_dir` alone is *not* a substitute for either route: it moves the workspace and
leaves the project where it was, which is what `workspace_is_project` beside it is for.

**The workspace is the folder you launch from** (`workspace_dir: .`, since ROADMAP_v3 §123), so an existing project needs no special layout. Once the file tools or the shell are on, the agent can change files anywhere in it without asking, so a subfolder made for the agent (`workspace_dir: ./workspace`) is the narrower choice, and the first launch says so once. Your home folder, a folder that contains it, a folder that contains `~/.config/venastine` (`~/.config`, say) and a drive root are refused as a workspace. The project's `.git` is read-only to the agent, because git runs hooks from it on your machine at your next commit; `allow_git_writes: true` lifts that, and shows on the badge while it does.

```bash
python main.py                                    # chat, new thread
python main.py --thread <uuid>                    # resume a thread
python main.py --mode research "some query"       # the ten-pass pipeline
python main.py --provider OPENAI --model gpt-5.1  # override provider/model
python main.py --tui                              # the full-screen interface
```

The line-based CLI is the default and is never going away. The TUI is a nicer shell over the same code, and most of it is reachable from the CLI too: the CLI's `/help` lists its slash commands, then each TUI command it does not have yet and where to find it instead.

Every launch flag is tabulated in the [CLI flag reference](#cli-flag-reference) below; every slash command under [The TUI](#the-tui), and the CLI's just below.

A turn prints as it runs, one step at a time: the model's reasoning, what it said, and a line for each tool call as it starts. During a turn, Ctrl+C twice within two seconds stops it at the next safe point; the first press only says so, so a stray one costs nothing. At the prompt, Ctrl+C or Ctrl+D exits. The thread id is printed after the first response so you can resume later — and resuming **replays the conversation**, so you can see what you are picking up. Tool calls replay as one line each; their results do not, since a single research turn can carry hundreds of kilobytes of fetched pages.

A line that starts with `/` is a command, as in the TUI, and never reaches the model; an unknown one is an error rather than a chat turn. The CLI has twenty-five: `/help`, `/quit`, `/threads`, `/resume`, `/new`, `/goal`, `/agent`, `/skill`, `/grill-me`, `/doctor`, `/effort`, `/model`, `/submodel`, `/fallback`, `/compact`, `/summary`, `/ref`, `/memories`, `/forget`, `/claims`, `/call`, `/network`, `/classifier`, `/plugin` and `/usage`. They mean what the TUI's do: both shells read one catalog of commands, so a name, its arguments and its description cannot differ between them. `/threads` and `/ref` print a numbered list and ask for a number, or a thread id for one the list does not show. `/call` lists this conversation's tool calls, numbered, and `/call 3` shows the third in full: the whole command and what it returned, or a background session's output, or the run a subagent made. It is the CLI's version of ctrl+clicking a tool line in the TUI. `/model` here lasts for the session, since the CLI starts from `--model` or settings.json.

---

## How the research pipeline works

One query goes in. Ten passes run, each in **its own fresh conversation** — they hand each other distilled JSON, never raw history, so a later pass cannot be talked into agreeing with an earlier one by reading how it argued.

```
Pass 0   Plan            what needs establishing, and what entities matter
Pass 1   Generate        the first full answer
Pass 2   Extract         break that answer into individually checkable claims
  D0     Route           are there factual claims? (pure code)
Pass 3a  Ground          check each factual claim against real sources
  Score  Rate sources   what each cited source is worth (pure code + embeddings)
Pass 3b  Critique        attack each factual claim on its merits
Pass 3c  Completeness    what did the answer never address at all?
Pass 4   Assumptions     what is being taken for granted and never stated?
  Pass 5 Tier            score and tier every claim (pure code, no model)
  D1     Route           which claims are flagged? (pure code)
Pass 6a  Revise          rewrite only the flagged claims
Pass 6b  Re-validate     re-ground and re-critique them
  D2     Route           retries exhausted → keep the tier, mark it exhausted (pure code)
Pass 6c  Annotate        attach tier labels to claim text (templated, no model)
  Merge  Assemble        final claim set (pure code)
Final    Synthesise      the report, written from the tiered claims
```

**Six of those stages make no model call at all.** Pass 5, Pass 6c, D0, D1, D2 and the merge are ordinary Python. That is the point: the step that decides how confident to be is a formula you can read, not a judgement call the model gets to make about its own work.

**How to ask it a question has a page of its own: [ASKING.md](./docs/ASKING.md)** (ROADMAP_v3 §116). It says what the harness is good at and what it is not, the three things a question that works well names (the decision the answer will serve, where the literature it should read begins and ends, and what kind of answer would count), a worked example, and what to know about choosing a model, effort and context window. `/research --help` in the TUI prints it in brief, and starts no run.

### Confidence tiers

Every claim comes out with a tier, a score, and the breakdown that produced it.

| Tier | Meaning |
|---|---|
| **HIGH** | score ≥ 0.8 |
| **MEDIUM** | score ≥ 0.55 |
| **LOW** | score ≥ 0.3 |
| **UNVERIFIED** | below 0.3 — **or any factual claim that could not be grounded, regardless of score** |
| **UNVERIFIED_COVERAGE** | not a claim at all: something Pass 3c found the answer never addressed |

For a factual claim the score is `0.5 × grounding + 0.35 × (1 − critic severity) − 0.15 per assumption flag`. Non-factual claims (opinion, projection, definition) are capped at 0.65 and can never reach HIGH, because there was nothing to ground them against.

**A grounding is worth what its sources are worth.** The grounding term is scaled by the best source the claim has, scored as authority × relevance — so a claim supported by a primary source that plainly says it scores exactly what any grounded claim used to, and one whose only support is a social-media post or a content farm lands LOW and goes back through the revise loop to find something better. A source that is authoritative but does not discuss the claim counts for as little as a perfect match on a junk site; multiplying is the only shape that says both.

Every number in the formula is tunable, from `settings.json`'s `confidence` and `source_scoring` sections or by editing the defaults at the top of `core/reasoning/confidence_scoring.py`. A value outside its range falls back to the default for that one constant and says so once — a mistyped weight should not refuse to start a ten-pass run, and should not silently discard the nine weights beside it that were right.

A claim that stays flagged after two revise/re-validate rounds stops there rather than being quietly retried forever. It keeps the tier its last check gave it, so a partly supported claim stays LOW rather than being relabelled as one nothing supports, and its tag says the rounds ran out and what held it back most: `[LOW] Did not clear after 2 rounds of revision; limited by an assumption it rests on ("rests on one preprint").` The report then ends with a **Where the evidence is thin** section, written in code from every LOW and UNVERIFIED claim and grouped by that reason, with a revised claim's first wording beside it.

### What a source is worth, and how close it actually is

Pass 3a used to hand back two numbers per cited source — how authoritative it is, and how well it
matches the claim — and one model invented both. Nothing checked either, nothing consumed either,
and no source text survived the pass, so nothing *could* have checked them. A real run on disk
scored a Pinterest pin `similarity_score: 1.0` beside the Wikipedia article, on the same claim.

**Authority is computed from the source, not asked for.** A domain class sets it — restricted
registries (`.gov`, `.mil`, `.int`, `.edu`, and `gov.uk`/`ac.uk`-style second levels) at the top,
then standards bodies and peer-reviewed publishers, down through news, preprint servers and generic
hosts to blogs, forums, social media and content farms. Note that `.org` sits barely above `.com`:
anyone can buy one, and treating it as trustworthy is the most common version of this mistake. The
model may then adjust the computed number by at most ±0.15, and only with a stated reason — for
what a domain cannot see, like a manufacturer's own spec sheet on an ordinary `.com`, or an opinion
column on a masthead. An adjustment with no reason is discarded. Base, adjustment, reason and method
are all recorded, so the score can be recomputed from the artifact.

**Similarity is a cosine, when you configure an embedder.** `/embedder <PROVIDER> <model>` picks the
model; the selection is probed rather than looked up in a table, so a provider without an embeddings
endpoint or a chat slug passed by mistake fails at the prompt rather than three passes into a run.
Each source's captured text is split into windows about the length of a claim and the best-matching
one wins — embedding a 10,000-character page whole averages twenty topics into one vector and makes
every long source look equally irrelevant, which is the dilution the windows exist to remove. Raw
cosine is not a 0–1 score (unrelated text sits near 0.1 on some models and above 0.7 on others), so
a per-model band maps the useful range onto 0–1 and the raw cosine is recorded beside it.

Without an embedder, every run says so in its first trace line and similarity stays the grounding
model's own estimate — under an anchored rubric, and marked `similarity_method: "llm"` on every
source, so no reader has to guess which numbers were measured. The model's estimate is recorded even
when a cosine replaces it, so the two are comparable on every run.

**The model's quote is checked against the page.** Pass 3a is asked for the verbatim span it relied
on, and that span is looked for in the text the run actually retrieved — all of every page it
fetched, not only the pages the model read. `quote_verified` has three answers: `true`, `false` —
meaning the run holds the whole of this page and the quoted words are not in it, which is a
fabricated citation — and `null`, meaning there was nothing to check against: no text, or only part
of the source (a search snippet, an abstract, the unread end of a very long document), which is not
the same thing.

**A run reads a page once** (ROADMAP_v3 §106). A later pass that opens a page the run already
fetched reads the run's own copy, which says how old it is and that nothing was sent; the model can
ask for `fresh: true` when the page may have changed, and if it did, both versions are kept and a
quote from either is found.

**A claim can cite a file in your project** (ROADMAP_v3 §139). The harness reads the cited file itself, whatever tool the model read it with, and checks the quote against it on your machine; the file's text is not written to `sources/` or sent to the embedding provider. A file the run wrote or changed while it ran is never evidence for anything: a run that cites its own draft proves nothing. A quote found in a file that was there before the run grounds a claim about the project itself, its code, configuration, data or plan, and for a claim about the outside world (a law, a price, a study) a project file is context only, so that claim still needs an external source. Pass 3a says which each citation is, and the reviewer checks it. The claims view, the annotated draft and the claim graph say what each workspace citation is, and a project file is never in the list of sources the run asks you to supply.

**Cited papers can be scored on their own standing.** With `scholar_lookup: true` in `config.yaml`,
an arXiv or DOI URL is resolved against OpenAlex and scored on venue (peer-reviewed or preprint),
citation standing, and author h-index. Citation standing is a percentile *within the paper's own
field-and-year cohort*, measured by two counting queries rather than modelled — OpenAlex's own
field-normalised metrics are null on preprints, and arXiv is where most cited preprints come from.
A paper too young, or in a cohort too small, reports that and drops the term rather than scoring
low; a retraction floors the source outright. It is **off by default**: it is the one network call
this harness makes outside the tool layer, and an out-of-the-box run should make none you did not
ask for.

It works without an OpenAlex key, on a small daily budget (measured keyless: $0.10 a day, about a
thousand counting queries; each paper takes a few). A free key from OpenAlex raises that to $1:
put it in `OPENALEX_API_KEY`, in the environment or in a `.env` (looked for from the folder you
launch in upwards, or named by `AGENT_ENV_FILE`; the environment variable is the one that covers
every project). It is sent only to
`https://api.openalex.org`, as a header and never in a URL. A DOI OpenAlex does not index is
asked once and the lookup carries on; a rate limit is waited out as its `Retry-After` says; other
failures are retried after one second and then two (`scholar_retry_base_delay_s`); and once the
day's budget is spent the run stops looking up papers and its trace says when it resets, at
00:00 UTC. Papers not looked up keep their domain's score.

**A run can look up what its papers cite, and what cites them** (ROADMAP_v3 §112). While
`scholar_lookup` is on, a Lineage stage after Pass 1 takes the papers the run read or cited, and
any the question names, asks OpenAlex for each one's references and its 20 best citing works, and
lists the works those citing works cite most that none of the run's papers do -- often a field's
landmark, or a neighbouring field's -- in `lineage.json` and a closing report section, *What the
field cites beyond these sources*. Nothing is scored from it: a citation
count says what to read, not what to believe. No pass reads it either, unless you set
`completeness_lineage: true`: the pass that looks for what an answer leaves out is then given it
and asked what is missing. `lineage_max_seeds`, `lineage_citers_per_seed`,
`lineage_field_works` and `lineage_field_min_citers` set its reach.

The report also says *Whether these sources are one literature*. Papers whose surrounding citations
overlap are one group. One group means every source came from one connected body of work, and a
parallel line it never cites would not show; several means separate literatures on the question, or
a paper that is not about it, and the section lists each group and the works that lie between them.
When a group holds together only through one work, the report names that work and shows how the
papers fall apart without it. The two `lineage_group_min_*` keys behind it are measured values:
outside the range `config.yaml` gives, the groups stop being reliable.

Between the two, *Lines of work around these sources* lists the groups found among everything
around the run's papers -- the papers, what they cite and their best citing works -- and names the
ones the run read nothing in. A group is works that cite the same literature and stayed together
through 30 tries, each leaving a fifth of the works out, so most works are in none; each is called by
the topic OpenAlex gives its works and shown by the three its own works cite most. It takes no request
of its own. A run that read other papers would see other lines, so this is what to read next rather
than a map of the field. `lineage_nearby_groups` is how many the report lists, and 0 turns it off.

Fields that solve the same problem often do not cite each other, so no citation leads from one to
the other. `plan_wider_queries: true` has the plan take the question's own subject out of it, write
searches for other fields that meet the same problem, and have the draft try them. It works with
`scholar_lookup` off too. Both settings ship off until a [study](./docs/STUDIES.md) shows the
answers are better for them.

The `citations` tool asks
OpenAlex the same for one paper at the model's request, whether or not `scholar_lookup` is on and
with no approval, as `arxiv_search` asks arXiv; it sends `OPENALEX_API_KEY` too. Without a key,
OpenAlex's daily budget is shared with everyone on your network's address.

The knobs, under `confidence` and `source_scoring` in `settings.json`, each overriding a default in
code:

| Key | Default | Meaning |
|---|---|---|
| `confidence.source_quality_floor` | `0.25` | How little a grounding can be worth when its sources are weak — never zero, because a weak grounding still beats none |
| `confidence.authority_full_credit` | `0.85` | Authority at or above which a source is not what limits the claim |
| `confidence.grounding_weight_factor` | `0.5` | Weight of the grounding term |
| `confidence.critic_weight_factor` | `0.35` | Weight of the critic term |
| `confidence.assumption_flag_penalty` | `0.15` | Subtracted per assumption flag |
| `confidence.disagreement_penalty_factor` | — | Retired in batch 232: still accepted, warns, and does nothing. A claim the ensemble disagrees about is checked instead of marked down |
| `confidence.non_factual_score_cap` | `0.65` | Ceiling for claims that were never grounded |
| `confidence.grounding_weights` | `1.0 / 0.5 / 0.0` | Per grounded / partial / ungrounded |
| `confidence.tier_thresholds` | `0.8 / 0.55 / 0.3` | HIGH / MEDIUM / LOW; must stay ordered |
| `source_scoring.window_chars` | `480` | Window size a source is chunked into |
| `source_scoring.max_windows` | `24` | Windows scored per source |
| `source_scoring.claim_min_chars` | `80` | Below this, a claim's entities are prepended to the query |
| `source_scoring.similarity_floor` / `_ceiling` | per-model | Cosine band; unset means use the table for your embedder |
| `source_scoring.authority_adjustment_cap` | `0.15` | How far the model may move a computed authority |
| `source_scoring.domain_overrides` | `{}` | `{"host": score}` — how you add your own field's trusted domains |
| `source_scoring.venue_weight` / `citation_weight` / `author_weight` | `0.4 / 0.4 / 0.2` | How a paper's score is composed |
| `source_scoring.min_cohort_size` | `200` | Below this the cohort widens before a percentile is trusted |
| `source_scoring.min_citation_age_days` | `60` | Below this, citation counts are noise and the term is dropped |

A value outside its range falls back to the default for that one key and warns once per run, rather
than refusing to start the run — unlike the compaction knobs above, where an incoherent value burns
model calls on every turn. An *unknown* key still raises, as everywhere else in `settings.json`.
`critic_model` and `embedder_model` are rejected there by name: both name a provider this harness
sends research content to, and a project's `settings.json` outranks your own — use `/critic` and
`/embedder`, or `config.yaml`. `fallback_model`, the second model below, is rejected for the same
reason.

### A pass that answers the wrong shape is corrected, then it stops the run

Each pass is asked for a specific JSON structure, and each one is checked against that structure
before anything is applied. A payload that parses but is not what the pass promised goes back to the
model with the problem named — the same corrective turn a malformed one gets — and if it comes back
wrong again the run fails, saying which pass and which field:

```
Pass 3b: entry 0 has severity='0.0', which is string; expected number.
Pass 2: expected a JSON array, got object. Return the array itself, not an object wrapping it.
```

That matters more than it sounds. The failures worth preventing are not the loud ones: a model that
answered about claim ids nobody issued used to produce a *finished* run whose trace said
`Pass 3a: grounded 4 unique entities across 3 factual claim(s)` while grounding nothing, and then
spent four more model calls concluding that nothing could be verified. Those counts are what the
pass was **asked** about; the trace now reports what was actually applied — `grounded 2 of 3` — so a
pass that half-worked says so.

The run does not die over a single stray id: entries that resolve are applied, and only a payload
where *nothing* matched is treated as a failure. Every number in `05_confidence.json`'s
`score_breakdown` is one that was actually used, so the fields reconstruct the score they came with.

### Different models can check each other

Set `critic_model` in `config.yaml`, or pick one with `/critic` in the TUI, and passes 3a, 3b and 6b run on a *different* provider and model from the one that wrote the answer. A model checking its own output brings its own blind spots to the inspection.

**Ensemble mode** extends the same idea to the answer itself. List `{provider_name, model}` pairs under `ensemble_models` in `config.yaml` (a settings.json key is deliberately absent — choosing providers multiplies spend, so it stays in the harness's own file) and Pass 1 runs once per entry, each candidate on its own provider and model. Fewer than two *distinct* pairs is refused: N copies of one model agree most confidently on that model's systematic errors, which is exactly where agreement has to mean something. Claims extracted from all candidates are pooled. A factual claim no more than half the candidates asserted is *contested*: it keeps the score its evidence earns and goes through the revise-and-revalidate passes to be checked, with the count in its feedback. Since batch 232; it used to be marked down instead, which no revision could undo. A candidate that fails mid-run is named and skipped; if only one survives, the run degrades to the ordinary single-response path rather than scoring an "ensemble of one". Artifacts come out as `01_candidate_1.md`, `01_candidate_2.md`, … numbered to match each claim's `asserted_by_candidates` tags.

### What you get out

Every run writes `output/<run_id>/`:

```
00_plan.md             04_assumptions.json   trace.md
01_raw_response.md     05_confidence.json    report.md
01_annotated_draft.md  06_revisions.json     report.pdf          (if weasyprint installed)
02_claims.json         07_review.json        confidence_chart.svg
03_grounding.json      granted_calls.json    sources/  code/
03_critic.json         pass_threads.json     supplied/
03_completeness.json   wanted_sources.json   (if the run could not read some sources)
claim_graph.html
```

`sources/` holds what each cited page actually served: `index.json` lists every URL the run retrieved text from — with the tool, the timestamp, a content hash and the length — and one `<sha256>.txt` per document holds the text itself, redacted. That is what makes a similarity score checkable after the fact rather than a number you have to take on trust; set `persist_source_text: false` in `config.yaml` to keep the index and drop the text.

**`01_annotated_draft.md` is the draft with its checks on it.** It is the Pass 1 draft with each claim marked where it was made, `` `c012 LOW` ``, the claim's id and tier at the end of its sentence, and after the draft an entry for each claim in the order it was made: its score, what held it back, the rounds it took, what the critic found, what it rests on, the claims it uses as premises and the lowest tier beneath them, and its sources. A claim whose source span cannot be found in the draft is listed at the end under a count rather than left out. It is written in code, with no model call. `01_raw_response.md` is unchanged, and `report.md`, the synthesis, opens with a link to it. Set `report_style: draft-first` in `config.yaml`, or with `/config`, to make the annotated draft the report: it is then `report.md` and what the TUI, `/copy report` and the CLI show when a run ends, and the synthesis is kept as `report_synthesis.md`. To keep the synthesis but have it follow the draft's order, set `synthesis_outline: true`: the model writing it is then given the draft's headings and which claims were made under each.

**`claim_graph.html` draws what each claim rests on** (ROADMAP_v3 §111). Pass 2 records, for each claim, the other claims it uses as premises, and the page draws them: the sources in the first column, each claim to the right of the claims it rests on, colour by tier, and a source the run cited and could not read drawn dashed with why. Click a claim to light everything beneath it and, fainter, what rests on it. A claim tiered above the weakest claim anywhere beneath it is marked, naming that claim; `/claims` and the annotated draft say the same, and `02_claims.json` carries it as `premise_floor` and `rests_on_weaker`. It is shown, never scored: no tier is lowered for it, because the links are a model's reading of the draft, and when they were measured about one in five on a conclusion was wrong. Set `recheck_conclusions: true` to have a conclusion that rests on a `LOW` or `UNVERIFIED` claim revised once more, told which. The page is drawn by code, with no model call, opens offline, fetches nothing, and is dark unless you switch it to light; `report.md` and the annotated draft link to it.

**`wanted_sources.json` lists what the run could not read.** Every URL a fetch never obtained, and every source a claim cites that the run never read in full (a failed fetch, a search snippet, an abstract, or nothing), each with why in a few words, the passes that tried it and the claims that cite it; and every question the run asked about them. It is written only when there is something in it. The cited ones are in the report too, under "Sources it could not read", after "Where the evidence is thin", and an annotated-draft entry marks such a source "(not read: …)". Nothing about them changes a score.

**The run asks you about them, after Pass 1 and again after Pass 3a.** Each point asks once, with the sources grouped by host and three answers beside your own: you have put them in the run's `supplied/` folder (made as the run starts, `output/<run_id>/supplied/`), you have connected access such as a VPN and the harness should try them again, or the run goes on without them. Anything you type is a note for the next attempt. An answer that brings something new writes the draft again after Pass 1, and grounds again only the claims that cite those sources after Pass 3a; one that brings nothing goes on. The harness reads `supplied/` itself, once, when you answer: PDF, HTML or text, redacted, up to 200,000 characters a file. A pass reads them with `read_source`, which pages through what the harness read and opens nothing else. The question waits until you answer (`wanted_sources_wait_s`, 0); a piped run, or one launched `--unattended`, never asks and records what it would have asked.

**A file is matched to the address it stands for, by identifiers.** Name it after the address's last part (`s41586-023-06291-2.pdf` for `…/articles/s41586-023-06291-2`), or leave its name alone when its first page carries the DOI or arXiv id in the address. A matched file's text is held under that address too, so a claim citing it is checked against your copy. A file that matches two addresses, or one of two files that match the same address, is matched to neither; any file not matched is read as it is and cited by its name. "Try them again" fetches `wanted_sources_retry_parallel` (4) at a time. A 404 reads "not found (HTTP 404): the address may be wrong", and the question lists those last, since a model can make an address up.

**`--scout` stops after Pass 1, on the list.** A scout runs Pass 0 and Pass 1, asks nothing, and ends `scouted`: its report is what the draft could not read, where to put the files, and the command that resumes it. Gather what you can at your own pace, put it in the run's `supplied/` folder, and `--resume` the run (or `/research --resume` in the TUI). The resume asks the after-Pass-1 question with what you put there, writes the draft again if it brought something, and goes on to the end; a resume with nobody to ask, piped or `--unattended`, takes the folder's files as the answer.

In ensemble mode the Pass-1 slot is `01_candidate_1.md`, `01_candidate_2.md`, … — one file per surviving candidate, numbered to match the trace and each claim's `asserted_by_candidates` tags, since no single candidate is "the" response the claims came from.

Runs are also persisted to the database, so a run that crashes halfway still leaves a record populated through its last completed pass — and so does one you kill with Ctrl+C.

**Source use and publishing:** Fetched pages (`web_search`, `fetch_url`, `arxiv_search`, and MCP servers) are subject to their origin's terms, including `robots.txt` and Terms of Service. `fetch_url` reads each site's `robots.txt` before fetching from it, as RFC 9309 describes, and refuses a page it disallows for this harness (`venastine-research-harness`) or for every crawler, naming the file and the rule; a `robots.txt` that answers with a server error, or not at all, keeps the whole site refused for a minute, and one that is missing refuses nothing. `respect_robots_txt: false` in `config.yaml` turns the check off (ROADMAP_v3 §136). A site's other terms are not something the harness can read. The harness does not bypass paywalls. `arxiv_search` keeps arXiv's API limit -- one request every three seconds, one at a time, retries included -- across every harness window on one machine and every session of one hosted deployment (ROADMAP_v3 §135); it cannot coordinate two machines or two deployments. Every other request a tool sends is paced per site the same way since §107's OA2: one second between the starts of two requests to a site (`site_request_gap_s`; 0 turns it off), and OpenAlex at its documented ten a second, thirty with a key. `report.md` / `report.pdf` may quote third-party pages; do not republish them with large verbatim excerpts without rights — quote, paraphrase, and cite, and verify any claim that matters. **A run folder is more than its report:** `sources/` holds the text of every page the run retrieved and `supplied/` the files you gave it, whole. Being allowed to fetch a page, and sending it to a model provider, does not make it yours to redistribute, so leave both folders out of anything you publish (or set `persist_source_text: false` before the run) unless you hold the rights. See `PRIVACY.md` for what leaves your machine and who receives it.

### Watching it happen

A ten-pass run takes minutes. It reports as it goes, in both shells: pass boundaries, the tools each pass is calling, code-only stages, claim tiers as they land, retry rounds, and warnings.

```bash
python main.py --mode research "does the claim about X hold up?"
```

In the TUI, a sidebar tracks passes and a running tier tally; `/claims` or **ctrl+l** opens every claim with its tier, grounding status, assumption flags and score breakdown — during the run as well as after it. A running pass says how long it has run, what it is doing right now (`waiting 1m05s` for the model's first byte, `fetch_url 12s`, `last byte 2s`), how much it has written and thought, and the tokens it has spent so far. Click any pass, running or finished, to read it: a running one streams its text and thinking into the view as they arrive, and so does any subagent you open. Running rows spin (still with `tui.animations: false`), the five most recent finished subagents stay in the agent panel marked ☑ or ☒, and the CLI prints `.. waiting 1m00s for the model` when a pass has heard nothing for a minute. At the foot of the research panel are the run's time, calls and tokens, a model at a time when it used several; each pass ends with a trace line of what it used (`Pass 2 used 1 call, 12s; ANTHROPIC model-a: 12,000 in (4,000 cache read), 800 out.`) and the run with its total, in both shells and in `trace.md`.

### Picking up a run that stopped

A run that fails, or that you quit, keeps everything it finished. Its last line
says how to pick it up:

```bash
python main.py --resume 1a2b3c4d          # the run's id, or its first eight characters
python main.py --resume                   # list the runs that can be resumed
```

In the TUI, `/research --resume <id>`, or bare `/research --resume` for a picker.

#### Review research settings and compare runs

Each new run records the resolved settings for its start and every resume in
the database, along with connected MCP tool names and approval requirements
and any provider-driven effort and output ceiling adjustments. When an attempt
ends, it refreshes `run_settings.json`, including after a failure. Use
`python main.py --research-settings <run-id>` or `/research --settings <run-id>`
to read the database copy.

`python main.py --compare-runs <run-id> <run-id> [...]` compares completed runs
with the same stored question and matching settings. In the TUI, use
`/research --compare <run-id> <run-id> [...]`. For runs with incomplete settings
history, add `--same-config` if you can confirm all attempts used the same settings.
The configured embedder receives redacted claim text with HTTP(S) URL queries
and fragments removed. If the recorded embedder is different or unknown, both
shells ask before sending. For a non-interactive CLI comparison, pass
`--allow-embedding` to give that permission. Use `--min-similarity` to override
the 0.85 cosine cutoff. The report shows pairwise claim overlap, tier
agreement among matched claims, and claims found in fewer than half the
selected runs. Ambiguous numeric and negation pairs are excluded.

`python main.py --sweep-constants [run-id ...]` shows how much the published
confidence tiers depend on Pass 5's hand-set constants (ROADMAP_v3 §115, ME2). It
moves each constant alone by ±0.05, ±0.10 and ±0.15 from the value each run
recorded, re-scores the claims of the named completed runs (every completed run if
you name none) with Pass 5's own formula, and counts the tiers that change, up or
down, and how many cross into or out of LOW and UNVERIFIED. Nothing is sent to a
model or an embedder. A tier the review set, or one the formula no longer gives back
from what was stored, is counted and left out, and the revision a changed tier would
have caused is not replayed. In the TUI, use `/research --sweep [run-id ...]`.

`python main.py --model-table` shows how each research setup has done in the runs
stored on this machine (ROADMAP_v3 §116, QA2). A row is the setup a run started with:
the main model and its effort, plus the critic when it is a different model and the
Pass 1 ensemble when there is one. Its figures are whole-run figures: how many runs
completed, where the others stopped, the JSON corrections a run needed, and the tokens
a run used as the provider reported them. A run resumed on a different setup is left
out, because its totals cannot be split between the two, and so is one saved before
runs recorded their settings; a line under the table counts both. The project ships
no table of its own, so no model is recommended from anecdote. Nothing is sent. In
the TUI, use `/research --models`.

`python main.py --study run my-cases.yaml` runs a study (ROADMAP_v3 §115, ME3): your
own questions, each run under the pipeline and under one agent given the same model,
effort and research tools and capped at the tokens that question's pipeline run spent.
The case file can also ask for the pipeline with one of its passes removed, or with one
change added that the project has proposed and not shipped, to see whether it matters.
`--study packet` writes a folder of the answers under random codes for a grader, with
which answer came from where kept back; `--study grades` reads the filled-in grades,
and `--study results` reports them by arm. Cases the case file holds out are left out
until you pass `--held-out`, and each time you do is recorded. `--study judge` has a
model you name, one that wrote none of the answers, grade them too. Its grades are kept
and reported apart from a person's, and `--study packet --sample N` picks questions at
random for a person to grade beside it. The case file is yours
and stays outside the repository; [STUDIES.md](./docs/STUDIES.md) describes it, with
an invented example. In the TUI, use `/research --study`.

Passes that completed are not run again. The pass that failed carries on in its
own thread, with its research kept: an answer it had already written is checked
again first, with no model call, and a request the run stopped on is sent again.
The pages it fetched are read back from the stored tool results, so sources are
scored as they would have been. A resume runs on the session's current model,
and takes `--attended`, `--review` and `--grant` again, because a grant is never
stored. A run recorded before resume existed can be picked up too, unless it
stopped inside the revision loop.

### Having it review itself

```bash
python main.py --mode research --review "some query"
```

A reviewer agent reads the finished run and proposes corrections. **Each one is offered to you individually** — accept, reject, refine, or reject everything. Nothing is applied without your say-so, and there is deliberately no "accept all" button, because an injected instruction only needs one reflexive yes. If nothing can ask you (a piped or scripted run), the review still runs and still records what it found, but applies nothing.

---

## Security model

The harness assumes the model is working with untrusted text — web pages it fetched, files it read, output from third-party MCP servers — and that any of it may be trying to steer the next tool call.

### Every tool says what a call to it may cost

Approval answers *whether* a tool may run. It says nothing about how long it may run for, and until
recently nothing else did either: a maths tool handed a large enough number simply never came back,
taking the turn — or an unattended ten-pass run — with it.

Each registered tool now declares one of three answers, and a tool registered without one fails at
startup rather than at its first call:

| | |
|---|---|
| **compute** | The six maths tools. Pure functions of their arguments with nothing to interrupt them from the inside, so they run in a separate process that can be stopped — 20 seconds by default, plus CPU and memory ceilings on Linux |
| **io** | Anything that reads a file, fetches a page or talks to an MCP server. Each already carries its own limit: a request timeout, a size check before opening, a sandbox |
| **human** | `ask_user` and `spawn_subagent`, which wait on a person or on a separately metered sub-run. A ten-minute pause here is the feature |

The distinction between the first two is not bureaucratic. A timeout wrapped around a blocking read
can only stop *waiting* — the work carries on — so declaring an operation bounded when it is not
would produce a harness that reports timeouts that never happened. Compute tools get a bound that
genuinely stops them; io tools have to already have one, and three that did not were fixed:

```
                             before    after
edit (on a 30 MB file)       60.0 MB   0.0 MB   rejected before opening, as `read` always did
read_project_doc             60.0 MB   0.1 MB   one page costs one page, not the whole document
fetch_url                  unbounded   capped   streamed, so a hostile body stops at the cap
```

When a compute tool does hit its limit, the model is told which tool and which limit, so it can ask
for something smaller instead of retrying the same call:

```
symbolic_math exceeded its 20s limit and was stopped. The inputs given are too
large for this operation -- try smaller values.
```

### Access control: stricter always wins

Two separate questions, asked in this order, and they never blend into one score:

1. **May this tool be called at all?** — a logical AND across the global config and every active layer (the current agent, each skill it activated). A tool disabled globally can never be re-enabled by anything else; that check runs first and unconditionally.
2. **Does this specific call need you to approve it?** — a logical OR across the same layers plus the tool's own dynamic check.

Because approval ORs, an override can only ever *add* a prompt. There is no way to spell "this tool no longer needs approval" from an agent or skill definition — and since those can arrive with a repository you cloned, that asymmetry is the design rather than a gap.

### What needs approval by default

| | |
|---|---|
| No approval | `web_search`, `fetch_url` (except an address the model composed, or one given with https that it asks for with http, which asks: §148), `arxiv_search`, `citations` (OpenAlex: a paper's references or citers, §112), `get_time`, the six maths tools (`symbolic_math`, `linear_algebra`, `probability_stats`, `discrete_math`, `logic`, `geometry`), `load_skill`, `pin`, `unpin`, `ask_user`, `todo_write`, `read_project_doc`, `read_source` (offered only in a research run you have supplied files to, and it reads only those), and the three that act on this conversation's own background sessions (`shell_sessions`, `shell_output`, `shell_kill`), and `shell_input` — typing into an interactive shell you already approved (a line naming a protected path still asks, and a Ctrl-C never does) |
| Depends on the call | `read`, `view_image`, `write`, `edit` — decided per path, and all four are denied by default anyway. `view_image` is also only offered where the image can reach the model: a provider marked `accepts_images` in `providers.json`, outside a research pass |
| Always | `shell` and the three that start a session (`shell_background`, `shell_monitor`, `shell_interactive`), `spawn_subagent`, `remember`, `write_project_doc`, and **every MCP tool** |

**"Decided per path" is three rules.** Inside the workspace (the directory you launched from, unless `AGENT_WORKSPACE` or `workspace_dir` in `config.yaml` moves it), a call runs unasked. Outside it, a call asks every time, and that includes the rest of your project when the workspace is a subfolder of it. Where a path is decided by where it really leads: a path inside the workspace that a link takes out of it (a symlink a cloned repository carries, say) asks too, and the question warns that it is a link and names the file it reaches. `file_link_escape: refuse` in `config.yaml` refuses such a path instead, and `file_outside_warning: true` puts the same warning on every file-tool question about a path outside the workspace. A path through a `.venastine/` directory is refused outright, wherever it lands and whichever name reaches it, symlink or hard link, and a `write` or `edit` under `.git/` is refused unless `allow_git_writes` is on (reading it is fine). A `write` or `edit` to a file git runs at your next commit -- anything in the folder `core.hooksPath` names, in a `.husky` folder, or a pre-commit or lefthook configuration file -- asks every time, with a warning that says so, and `file_hook_write: refuse` refuses it instead. So enabling the file tools is what lets the model change the files of the project you launched from without asking.

Every registered tool appears in that table, and a test asserts it (audit #125): `ToolPermissions` and `ToolApprovals` are plain dataclasses, so "did the table keep up with the registry" is a question the suite can answer instead of a reader. `write_project_doc` is the one the omission mattered for — it is what `/init` uses to write documents into a repository, and §24's I1 gives it a fixed allowlist of document *names* with no path parameter precisely because it is dangerous enough to constrain.

`ask_user` is ungated for a reason worth stating, since a table of default approvals is exactly where it belongs: an approval-gated tool is not *advertised* where nothing can ask, so gating the tool whose entire job is asking would make it invisible rather than deniable.

`pin` and `remember` sit either side of the line that matters: pinning a message is thread-scoped and undoable (`unpin` releases it), while remembering something outlives the conversation and silently shapes ones you have not started yet.

### Presets: hardened, permissive, and the shipped default

The shipped settings balance security against working with the projects and setups you already have. Two presets sit beside them, picked before launch (ROADMAP_v3 §141):

```bash
python main.py --preset hardened      # or: venastine --preset hardened
python main.py --preset permissive
python main.py --preset default       # the shipped values again
```

| Preset | What it sets |
|---|---|
| `default` | The shipped values: read, write, edit and shell off, `shell_approval_mode: tiered` |
| `hardened` | Every protection that ships off because it can break a setup: `shell_approval_mode: always`, the container runs as you (`sandbox_run_as_user`) with no capabilities (`sandbox_drop_capabilities`) and a read-only image (`sandbox_read_only_root`), a command stops past 4,096 MB of disk (`shell_max_disk_growth_mb`) and no file it writes may pass 1,024 MB (`shell_max_file_mb`), `write` and `edit` ask, a file path a link leads out of the workspace is refused (`file_link_escape: refuse`) and every file-tool question about a path outside it carries a warning (`file_outside_warning`), and a `write` or `edit` to a file git runs at a commit is refused (`file_hook_write: refuse`). Best on a fresh setup: `chown`, changing a file an earlier root command made, and installing into the image fail -- a venv in the workspace or `/tmp` works |
| `permissive` | `read`, `view_image`, `write`, `edit`, `shell` and the shell sessions on, `shell_approval_mode: contained`, `allow_git_writes: true`. Host access, fallback and automatic approval stay off, and so do WSL and SSH |

**A preset is written into `config.yaml`, and it sticks.** `--preset NAME`, or `/config preset NAME` in the TUI (which asks first and lists every key it changes), writes the preset's value into each security and tool key it covers and sets `preset: NAME`; later launches run on it until you pick another. It covers the frozen-posture keys, the tool entries that ship off and the approvals for `write` and `edit` -- never your classifier settings, your provider rosters or anything else. Edit one of those keys afterwards, by hand or with `/config`, and the config is `custom (from hardened)` -- run exactly as the file says, and named that way at launch, in the TUI sidebar and in `/config`; `--preset hardened` puts every key back. A `settings.json` cannot name a preset, since a project's settings beat yours.

**Hardened refuses nothing up front.** Which workflow it breaks depends on the project, so when a command fails the way one of its protections makes commands fail (`Read-only file system`, `Permission denied`, `Operation not permitted`, `File size limit exceeded`, the disk cap's stop), the result ends with a line naming the key, whether the preset set it, and how to turn it off.

### `shell` is classified, not just approved

`shell` ships **disabled** (`tools.shell: disabled` in `config.yaml`) and cannot be enabled at runtime, so none of this applies to a default install. If you do enable it, the gate is `shell_approval_mode` in the same file:

| mode | behaviour |
|---|---|
| `always` | every command asks except eligible host commands with explicit host auto-approval |
| `tiered` | **shipped.** The classifier decides — see below. Only a read-only command runs unasked; anything that can run code asks, even inside the container |
| `classified` | `tiered`, plus a **decision model** you configure, asked about a single command that would run in the container and that `tiered` would ask about. It runs unasked only if the model's verdict passes all four of your thresholds. A call that declares the network, or runs a command the harness knows uses it, counts as fully networked without the model being asked, so below a `shell_classifier_max_network` of 1 it asks, or is refused under `shell_classifier_on_fail: reject`. Compound commands, reads outside the workspace, host commands, WSL and SSH are never sent to it and ask as under `tiered`. Flagged on the startup banner and the TUI badge |
| `contained` | anything the container confines runs unasked unless it needs network, code included; reads outside the workspace and network commands still ask. Flagged on the startup banner and the TUI badge |
| `never` | nothing asks. Host commands require `host_commands: allowed` |

**`classified` widens what runs without asking you, and that is the point of it.** It is opt-in and ships unconfigured. The `shell_classifier_*` keys in `config.yaml` name the model: TypeSafe's Jev (`https://api.typesafe.ai/v1`), a decision model under Ollama 0.35 or later (`http://localhost:11434/v1`, for example `nimble`), or any OpenAI-compatible model asked for a strict JSON answer. The key comes from a `providers.json` entry you name, never from `config.yaml`. The model is shown the command and the project path, and never the agent's stated reason. It answers four questions: how contained the command's effects are, how risky it is, how much it changes your project, and whether it uses the network. Each answer has a threshold from 0 to 1. A command that fails one asks you, with the verdict in the prompt (`shell_classifier_on_fail: ask`, shipped), or is refused without asking (`reject`). No answer in time, an error, or a malformed answer always asks. The model's guarantee is that its answer has the right type, not that its judgement is right, and the command it judges is text the agent wrote. So start with `ask` and read its verdicts before trusting it. `/classifier` shows the settings and the verdicts held this session; `/classifier test <command>` asks the model without running anything, under any mode; `/classifier clear` asks it afresh.

Shell approval uses the mode and the backend settings below. `tools.shell` takes `disabled` or `allowed`, never `ask`. An agent's `approval_overrides` still reaches shell with the same one-way power -- an agent can demand approval for a command the mode would auto-approve, and can never wave one past a gate the mode set. An unknown mode string raises at startup rather than falling back to a default — one direction of that default asks about everything and the other about nothing, and a typo cannot pick.

For the container backend, the approval check and runner use the following command classifications.

| tier | what it is | where it runs | asked under `tiered`? | under `contained`? |
|---|---|---|---|---|
| `INERT` | read-only command, every argument inside the workspace | container | no | no |
| `HOST_READ` | read-only, but an argument reaches outside the workspace | container | **yes** | **yes** |
| `SANDBOXED` | anything else, no network — it may run code | container | **yes** | no, if a container runtime (Docker or Podman) is confirmed up |
| `SANDBOXED_NET` | **any** word is on the network allowlist (`curl`, `pip`, `git`, …) — first word only for an INERT command, which cannot chain | container, with network | **yes** | **yes** |
| `UNKNOWN` | could not be characterised at all | — | **yes** | **yes** |

Under `tiered` the auto-approved set is narrower than the `read` tool's, which is already unprompted inside the workspace. There is **no list of interpreters** behind that: `python -c` is the obvious case, but `pytest` runs a `conftest.py`, `make` runs a Makefile, and `"python"`, `python3.13` and `echo x | python` are all the same call to a shell, so every command that is not `INERT` is treated as able to run code. Under `contained` a `SANDBOXED` command runs unasked and can do anything code can do inside the container — corrupt the workspace, as `write` and `edit` already can, or read a `.venastine/` directory the workspace contains — bounded to 1 CPU, 2 GB, 200 processes, 120 seconds, no network and no host filesystem.

**The argument rule does not parse, deliberately.** Every token after the first is read as a path and required to stay inside the workspace; a flag like `-la` passes only because it is *relative*, not because anything recognised it as a flag. Refusing to interpret shell syntax is what makes the check trustworthy — a classifier that parses is a shell parser, and a parser that is wrong auto-approves something dangerous. The cost is occasional false positives: `grep /etc/passwd notes.txt` searches for a string that looks like a path, and costs one prompt.

**Quoted arguments are never inert.** The corollary of not parsing: the raw tokens have to be the real tokens. A quoted command is classified `SANDBOXED` and goes to a container, because the classifier splits on whitespace while the executor splits with `shlex` — and `shlex` strips quotes, so `cat "/etc/passwd"` read as one token *inside* the workspace and then ran as two tokens naming the host's file. Under `contained` with Docker this costs nothing: `cat "my notes.txt"` is still auto-approved, it simply runs in the container. Under `tiered` it asks, as every command that is not `INERT` does. Fixed in batch 37; `'single quotes'` and `--file="/etc/x"` did it too.

**Escaped arguments are never inert either.** The same corollary, one character further, and it
took a second batch to find: `shlex` consumes `\` exactly as it consumes quotes, so
`cat \/etc\/passwd` read as one relative token inside the workspace and then ran as `/etc/passwd` on
the host — measured on a POSIX host at the shipped default. With `\` rejected the character class is
now **closed** under `shlex`, which consumes exactly whitespace, `'`, `"` and `\`: the classifier's
tokens and the executor's are provably the same list. On Windows this costs a backslash path such
as `cat sub\dir\notes.txt`, which moves to the container and fails there — use forward slashes.

**These settings are read once, at startup.** Since batch 40 `shell_approval_mode`, the fallback
flags and `redact_tool_outputs` are bound into a frozen posture (`security/posture.py`) rather than
consulted at each decision, so nothing running in-process can move them mid-session. If any of them
is set to something weaker than the shipped default, the harness says so at launch — on stderr, in
`app.log`, and as a badge in the TUI sidebar for as long as the session lasts.

#### Choosing where commands run

With the relevant tool permission enabled, `shell`, `shell_background` and `shell_monitor` accept a `backend`. Only enabled choices are advertised. Interactive shells require a container. The result's `ran_on` records the actual destination. A read of `/etc/passwd` in a container reads the container's file.

| Requested backend | Execution |
|---|---|
| Omitted | Docker or Podman. If neither is available, refuse unless both host access and fallback are enabled. |
| `container` | Container only. A runtime failure never retries on the host. |
| `host` | Native shell in the local workspace, including when a runtime is available. Requires `host_commands`. |
| `wsl` or `ssh` | Only the selected backend, with its own opt-in. |

**Host commands run as you with full filesystem and network access.** They can change the harness itself. To let the agent request them, set `host_commands` to `ask` in `/config` and restart. No preset enables it. These settings all ship off.

```yaml
host_commands: disabled            # disabled, ask or allowed
host_fallback: false
host_inherit_environment: false
host_no_limits: false
wsl_commands: disabled             # disabled, ask or allowed
```

Every host command normally asks, including reads and fallback. Under `never` the harness refuses commands that need this consent. **`host_commands: allowed` skips prompts even under `always`** for ordinary host commands. Agent restrictions can still require approval. Host commands naming protected paths or Git hooks are refused. Named elevation commands still require approval, and the host rejects `needs_root`. The decision classifier never approves host execution. A prompt for the container cannot authorize host execution.

Docker is tried first, then Podman if it can enforce the required limits. For a one-shot command the container runs under a 120-second wall clock, 2048 MB of memory, a single CPU core and a 200-process cap. Output is truncated at 50,000 characters. On Unix, one-shot native commands normally have 30 CPU-seconds and the same memory ceiling. Windows has no Unix resource limits.

Host commands use the native shell with a scrubbed environment and Unix resource limits where supported. `host_inherit_environment` passes through your environment and PATH (its full paths only: the harness leaves relative entries such as `./node_modules/.bin` out of its own copy), potentially including credentials. `host_no_limits` removes the Unix CPU, memory and file-size limits. Harness control variables are filtered. Wall-clock timeouts, process cleanup, disconnected stdin, disk monitoring and Windows executable lookup protection remain. See `/doctor` for the effective limits.

**Upgrading** carries what you set. `allow_host_backend` with `auto_approve_host_commands` is one word now, so together they become `allowed` and the first alone `ask`. An automatic approval that was on while host access was off did nothing, so it stays off, and the update says so. Private hosted sessions retain fallback only. Shared deployments refuse shell tools.

`shell_approval_mode` is **rejected** in `.venastine/settings.json`, by name and with a reason. A project's settings beat your own, and a cloned repository must not be able to set this. Set it in `config.yaml`.

If your workspace contains a `.venastine/` directory, the container covers it with an **empty, read-only** one, so a sandboxed command can neither rewrite nor read the context and MCP definitions that feed later prompts (ROADMAP_v3 §132; before it, a read-only bind of the real directory stopped writes only). This covers the container path, under Docker or Podman — not the subprocess fallback.

**The container runs with `no-new-privileges`, and three stricter flags are yours to turn on** (ROADMAP_v3 §132). `sandbox_drop_capabilities`, `sandbox_run_as_user` and `sandbox_read_only_root` each ship off, because each was measured to break an ordinary workflow, and `config.yaml` says what each one breaks. `sandbox_no_new_privileges` broke nothing and ships on; the badge says so while it is off. Since §140 the container also drops `MKNOD` and `SETFCAP` (`sandbox_drop_mknod_setfcap`, on), each nested repository's `.git` is mounted read-only like the top one, and a command on any route on this machine is stopped once a disk it writes to falls below `shell_min_free_disk_mb` (1024 MB) free; a per-command growth cap and a per-file cap are yours to turn on. `--preset hardened` turns on all five of the flags and caps that ship off (see [Presets](#presets-hardened-permissive-and-the-shipped-default)).

**The workspace may not be the harness.** The container mounts your workspace read-write, and a sandboxed command with no network is auto-approved inside it — so a workspace pointing at the harness's own directory would be unattended write access to the code about to run next. `AGENT_WORKSPACE` is refused at startup, and by the sandbox, when it *is* or sits *inside* the harness install tree or `~/.config/venastine/`. **Since batch 107 the implicit route is refused too**: with the variable unset the project is the directory you launched from, so launching from the install tree made the harness its own project -- the same state, reached by saying nothing instead of by saying it. The two artifact directories `workspace/` and `output/` stay usable, which is the shipped layout; everything else in the install tree is refused, including a module added in a later release — it is an allowlist, so it fails closed. When one of those trees is *nested inside* your workspace instead — a workspace set to your home directory, say — there is nothing to refuse, so it is bind-mounted read-only, along with `providers.json`, the conversation database and the log directory. The guard names the harness that is *running*, so pointing a globally-installed `venastine` at a development clone of its own source still works.

**WSL** ships off. With `wsl_commands: ask`, `shell`, `shell_background` and `shell_monitor` take a `backend` field the agent sets per call, and `backend: "wsl"` runs the command in a WSL distribution (`wsl_distro`, or WSL's default) instead of the container. It is there for work that genuinely needs your machine or a Linux toolchain the image does not carry — and it gives up everything the container provides: your own files, the network always on, no memory or process limits, no read-only bind over `.venastine/`, and Windows interop that no argv or environment choice can switch off. So it is treated as uncontained for every tier: under `tiered` and `contained` only a read-only command whose arguments are all inside the workspace runs without a prompt, a command naming a protected path segment is refused outright rather than asked about, and the backend appears on the startup banner and the sidebar badge for as long as it is on. `wsl_commands: allowed` skips ordinary WSL prompts under `tiered`, `classified` and `contained`. Root still asks in these modes.

**SSH** ships off. With `ssh_commands: ask` and an active target saved with `/ssh` ([SSH targets](#ssh-targets), below), `backend: "ssh"` runs the command on that machine. It is the strictest of the four to use and the least protected to run on: **every SSH command asks unless the mode is `never`**, because the check that decides whether a command's arguments stay inside the workspace resolves them against this machine's filesystem and would be answering about the wrong one. Authentication is a key, an agent, or a passphrase or password stored for the target; a host key that changes is refused rather than accepted; and two things are disclosed rather than fixed — ending a session does not kill the remote command (its in-guest `timeout` does), and `write` saves locally while the shell runs remotely. **The harness can hold the credentials those backends need, encrypted at rest.** `/ssh` stores an SSH target's key passphrase, login password and sudo password, and `/secrets` in the TUI (or `--secrets` on the CLI) a WSL sudo password, in `~/.config/venastine/secrets.json`, sealed with AES-256-GCM under a master passphrase you type once a session. That is what lets an encrypted SSH key or a password-authenticated host work at all: before it, an encrypted key with no agent simply failed. A stacked `publickey,password` host works too. Nothing is taken from the command line -- every value is read at a masked prompt, because an argv is readable by every process on the machine and lands in your shell history. The file is useless without the passphrase, so a shell command the agent runs reads ciphertext; the plaintext lives in process memory only and is dropped on `/secrets lock`, on quit, and on anything unexpected. A stored value never reaches the model: it is stripped from tool output whatever your redaction setting says. **A command can also be run as root, on those two backends and nowhere else.** A call may set `needs_root`; the harness then prefixes `sudo -k -S -p '' --` and supplies the password stored for that machine (`wsl.<distro>.sudo`, or the SSH target's sudo password), on the command's standard input and nowhere else -- never in an argv, an environment or a log, and the command behind `sudo` has its own stdin closed so it cannot read the password either. The container is refused because a command there already runs as root, and the native host because Windows elevation is a consent dialog rather than a password prompt. **You are asked every single time**, above both sandbox opt-ins and in every approval mode but `never` -- and the question is asked whether the call declares `needs_root` or merely writes `sudo` itself, so the declaration is not a thing to forget your way around. If no password is stored for that machine the call is refused outright and the refusal says where to store one: the stored secret is what turns root on at all, and there is no separate switch for it. Two environment knobs affect the mechanics: `AGENT_SHELL` overrides the detected host shell (bash on Linux/macOS, PowerShell on Windows), and `AGENT_SANDBOX_IMAGE` swaps the default `docker.io/library/python:3.13-slim` image (fully qualified, so Podman resolves it without a short-name alias).

### SSH targets

**An SSH target is one machine the agent may reach, saved with `/ssh`** (ROADMAP_v3 §149). It holds the host, the user, the port, an optional key file, the remote folder every command starts in, the server's pinned host key, and up to three secrets. Several can be saved and one is active: the agent asks for `backend: "ssh"` and gets that one, and never names a machine itself. Every command there asks you first, and the question names the target and its address.

**Setting one up:**

1. Set `ssh_commands` to `ask` in `/config`. It is part of the frozen posture, so it applies from the next launch, and no preset turns it on.
2. Open `/ssh` and choose **+ New target**. Outside the TUI, `venastine --ssh add` asks for the same fields one at a time.
3. Fill in the host, user, port, key file and remote folder, or press **Import from ~/.ssh/config** to copy an alias's `HostName`, `User`, `Port` and `IdentityFile` into the form for you to check. The remote folder is required.
4. Pin the host key. **Fetch host key** shows each key the server offers, with its SHA256 fingerprint and the command that prints the same fingerprint on the server; **Copy from ~/.ssh/known_hosts** takes the one you already trust; a pasted `ssh-keyscan` line works too. A command bound for a target with no pinned key is refused.
5. Store the secrets it needs, from the table below, then press **Save and use**.

| You have | Store in the target |
|---|---|
| A key with no passphrase, or one an `ssh-agent` holds | nothing |
| A key protected by a passphrase | its **Key passphrase** |
| A server that asks for a password | its **Login password** |
| Commands that need root | its **sudo password**, or tick **sudo uses the login password** |

**`~/.ssh/config` is not read when a command runs.** Every connection is `ssh -F none`, so an alias's key file, user or proxy applies only once the import has copied it into the target, and an alias that needs `ProxyJump` or `ProxyCommand` cannot be imported. With no key file set, ssh offers its default keys (`~/.ssh/id_ed25519`, `id_rsa`, `id_ecdsa` and the rest) and whatever the agent holds.

**The secrets are encrypted, and the targets file holds none.** A target's record is kept in `~/.config/venastine/ssh_targets.json` (`AGENT_SSH_TARGETS_FILE` moves it) and says only which secrets are stored. The values go to `secrets.json`, under the master passphrase, and the form writes the entries (`ssh.<target>.key_passphrase`, `.login` and `.sudo`), so you never type an entry name. When the store is locked, the first command bound for a target with a stored secret asks for the master passphrase before its approval, and no answer refuses the command rather than sending it key-only.

**A refused secret is not tried again until you replace it.** When the server refuses a stored passphrase or password, the harness stops offering it for the run, so a model retrying cannot lock the account. Replacing it in `/ssh` ends that, and the next command tries the new value. After `venastine --ssh edit NAME` outside the TUI, launch again.

**Switching.** `/ssh use NAME`, or `venastine --ssh use NAME`, changes the active target and is remembered across launches. `venastine --ssh-target NAME` sends one launch's commands to another saved target and remembers nothing, and `/ssh use` ends that pick. A switch applies from the next command; a background session already running keeps the target it started on. `venastine --ssh list` shows each target and what it holds, never a value.

**The six `ssh_host`-style keys in `config.yaml` are retired.** A launch that finds `ssh_host` set while no target is saved turns them into a target named after the host, makes it active and clears them. Once a target is saved they are not read, and the launch says so.

### "Headless" means *unable to ask*, not "not a GUI"

When nothing can put a question in front of a human, approval-gated tools are **hidden from the model entirely** rather than offered and then denied. This is not cosmetic. A tool that is advertised and always refused gets chosen again and again, and the only trace is a denial string buried in a tool result — that exact bug shipped once here, in which `fetch_url` was registered, documented as working, and denied on every call for its whole life. Registering a tool without declaring its permissions now raises at import time instead.

The rule that falls out of this: **inability to ask is never treated as permission to proceed.**

Two consequences, both easier to get wrong than they look:

- **A grant is an answer, so a granted tool stays visible.** "Nothing can ask" is not "nothing has answered" — a pre-flight grant answered the question before the call existed. Getting this wrong is what made `--grant-tools` do nothing on its own for three sections (see below).
- **A headless run cannot spawn a subagent at all**, because spawning is itself approval-gated. That is also why a spawned subagent *keeps* its gated tools: the only runs that can spawn have a human reachable, and the child inherits that route. It is not a separate permission — it falls out of this rule.

When a gated call *is* refused because nothing could ask, the model is told which of the two reasons applies: the tool is unavailable however it is called, or it needs approval **for these arguments** and may not for others. "Requires approval and was not given" invites a retry that cannot succeed, and the model spends its remaining steps discovering that.

### Content policy, on the way in and on the way out

Symmetric, and applied centrally to every tool in every mode rather than by tools that opted in:

- **Arguments are refused, not rewritten.** If a tool call carries something matching a credential pattern or a URL on the blocked-domain list, the call is refused. Silently rewriting an argument would run the tool with parameters neither you nor the model chose, and then report success. An MCP tool's arguments are also refused a cloud metadata service or a link-local address, in a URL or as a bare host (`169.254.169.254`, `fe80::1`, `metadata.google.internal` and the like). Loopback and private addresses stay allowed, since an MCP server on your machine or network is often the point (ROADMAP_v3 §131).
- **Results are redacted.** Anything key-shaped in a tool's output becomes `[REDACTED]` before it reaches the model, the transcript, the database **or the log file**. This recurses through nested structures — third-party MCP servers return arbitrary JSON, and that was once the one path nothing scanned — and it covers *every* key of a result, not a list of expected ones, because the two search tools returned theirs under a key the list did not name. The keys themselves are names a tool or server declared and are not rewritten, so a credential a server sent back *as* an object's key would get through (ROADMAP_v3 §131). The log was a fourth sink and an unlisted exception rather than an accepted one: a failing tool's traceback carries the request that produced it, which for an HTTP client is a URL with the key in its query string.
- **A fetched page is its text, and a PDF is read.** `fetch_url` returns a page's main content without the site's menus, banners and scripts, with links marked `[L1]`, `[L2]` and their URLs listed beside each page of text; a PDF's text comes back page by page, parsed in a separate process that a timeout stops. A long document is read 10,000 characters at a time by offset, to its end. An image or archive is refused with a reason. `fetch_max_html_mb` and `fetch_max_pdf_mb` in `config.yaml` bound the downloads (2 MB and 32 MB). A page a site's `robots.txt` disallows is refused, naming the rule (`respect_robots_txt`).
- **URLs are checked before every request, including redirects.** `fetch_url` follows redirects by hand and re-checks each hop, so a public URL that redirects to a blocked domain or into your private network is refused *before* the request is issued. Addresses that are not publicly routable — loopback, private ranges, link-local, and the cloud metadata endpoint at `169.254.169.254` — are refused outright. The blocklist matches subdomains. **Known limitation:** the address check resolves and then hands the URL to the HTTP client, which resolves again, so a host whose DNS changes between the two is not covered.
- **The scan fails closed.** Traversal is depth-bounded so a hostile structure cannot exhaust the stack, and hitting that bound redacts rather than passing the value through. A bound that emits unchecked data is just a documented bypass.
- **Refusal reasons never quote the secret.** Explaining that a credential leaked, by printing it, would leak it into model context, the transcript and the database.
- **Tool arguments are redacted before they are truncated** for display — truncating first can cut a key below the length its pattern needs to match, which turns a display feature into a disclosure.

### Project directories are untrusted until you say otherwise

A repo you clone can carry project content the harness will load: `.venastine/` — agents, skills, `settings.json`, `mcp.json` — and a root `AGENTS.md`, which is the project context document. On first run in a directory you are shown what it contains and asked once — the file list, `settings.json` and `mcp.json` verbatim, the opening of `AGENTS.md`, and **every agent's and skill's description**, because all of those go into the system prompt of every run in the project the moment you say yes. A repo with an `AGENTS.md` and no `.venastine/` is asked about too; a repo with neither has nothing to trust and is silent. Until then that content is **absent, not loaded-and-disabled**. Trust is keyed to the resolved path *and* a content hash, so it does not silently carry over when the files change.

```bash
python main.py --trust-project        # for CI and scripts
```

For MCP servers, agents and skills, precedence is **harness > user > project** — inverted from the usual "more specific wins", because here "more specific" means "arrived with someone else's repository".

### Granting tools to an unattended run

A ten-pass research run has no human at the keyboard for minutes at a time. Two independent controls, both off by default:

```bash
python main.py --mode research --grant "query"                    # pick from a list, interactively
python main.py --mode research --grant-tools mcp__files__search "query"
python main.py --mode research --attended "query"                 # approve every gated call as it happens
python main.py --mode research --unattended "query"               # ask nothing; for a run left alone
python main.py --mode research --scout "query"                    # Pass 0 and 1, then the sources to fetch
```

The limits are the interesting part:

- **A grant only covers tools with no per-call gate**, which in practice means MCP tools and plugins' tools that are not hazardous — literally so: **on a stock install with no MCP server connected and no plugin, the picker is empty.** `shell` and the file tools decide case by case from the actual arguments, so granting the *name* would authorise a call you never saw; nobody ticking a checkbox labelled "shell" is agreeing to every command for the rest of the run. Those fall back to being asked. Everything else is either ungated already or excluded below.
- **A grant is per tool, and shows you what each one says it does.** MCP exposes no read-only/write metadata, so nothing can tell you that one granted tool searches a library and another posts to a channel; showing its own description is the whole of informed consent here.
- **Every tool declares how far approving its *name* goes**, and both places that can pre-grant — an unattended run, and the sign-off when the model spawns a subagent — read the same declaration. They used to keep separate lists, which is how the sign-off ended up offering the two tools below.
- **`spawn_subagent` and `remember` can never be pre-granted, anywhere.** Approving a spawn *is* the sign-off for the child's entire tool set, so pre-granting it would compound one yes into unbounded delegated authority. A memory outlives the run. An *attended* run can still approve either one live — a per-call human decision, which is what the gate is for.
- **`write_project_doc` can be signed off for one turn, but never pre-granted to an unattended run.** It resolves a document *name* to a path and overwrites it with no diff and no second question, and one of the files it can write is the project context injected into later sessions. A human answering about one named agent for one turn is consent; one tick covering ten unattended passes that are reading fetched web pages is not.
- **A grant makes the tool visible to the model, not just permitted.** These are two different things and the difference was a real bug: gated tools are normally withheld from a run that has no way to ask about them, and until recently the grant was not consulted when deciding that — so `--grant-tools` *on its own* authorised a tool and then sent the model the same list as an unflagged run, while printing that it had authorised something. It only worked alongside `--attended`, which is not the mode any of this is for. A stale grant still cannot widen anything: what may be pre-granted is re-checked against the tool's own declaration at the point the list is built.
- **Running out of grant budget degrades to asking, not to failing.** One budget is shared across all ten passes, and it does not retract a tool mid-run — the ceiling changes *when* you get asked, never what the model can see.
- **Grants are never persistable, and the setting is rejected by name** so nobody "fixes" the omission. A persisted *mode* can only ever add prompts; a persisted *grant list* could only ever remove them — and `settings.json` is the one config file where a project's values beat yours.

### MCP servers: allowed by default, trusted by default never

MCP tools can be called without you naming them, but every call is approved individually unless you add `"autoApprove": true` to that server. They are third-party code the model can reach, and config files grow entries that installers appended.

---

## Everything else

### Long conversations condense themselves

Older turns are summarised automatically as a thread grows. **The archive is never edited** — the full history is always recoverable, and summaries are never written to disk as messages.

Two summarisation strategies exist:

- **`chain` (the default)** — each compaction summarises the *previous summary plus whatever followed it*. The input never grows past summary-plus-tail, so cost stays constant per compaction forever. The trade: loss compounds over a very long-lived thread, since a summary is being made of a summary.
- **`rederive`** — each compaction summarises the *original messages*, so exactly one summarisation step ever sits between what you said and what the model sees. Fidelity-optimal; the cost is that the whole covered span is re-sent every time.

Whichever you configure (`compaction.strategy` in settings.json), a span too large for one call falls back to chain with a warning, and one too large even for chain has its oldest material truncated — stated in both the instruction and the stored summary, never silently.

`pin` keeps recent turns out of any summary (capped at half the compaction trigger per call — a pin is a permanent floor, so refusing beats trimming); `unpin` releases it again when pinned detail goes stale. `/compact` in the TUI triggers a compaction by hand. **When compaction runs depends on what the thread is**: a chat thread folds at a share of the model's context window (90% by default, so 900k on a 1M model and 180k on a 200k one; a window under about 160k keeps 16k free instead, though never more than a quarter of it); research passes and subagents compact only at a hard backstop just under that window, wherever they are resumed — spending a model call on a judgement nobody is watching is not worth it mid-run. The chat trigger used to be a flat 40k regardless of model, which meant a 1M-window thread was condensed at 4% of its window.

The knobs, all under `compaction` in `settings.json`, each overriding a default in `config.yaml`:

| Key | Default | Meaning |
|---|---|---|
| `trigger_tokens` | `40000` | Measured context size that fires automatic compaction |
| `warning_margin_tokens` | `8000` | How far before the trigger you are warned — room to pin something or wrap up first |
| `keep_recent_tokens` | `4000` | Most-recent tokens that always stay verbatim |
| `keep_recent_turns` | `3` | Turn floor beside the token floor — whichever protects more wins, plus the current turn, which never folds |
| `strength` | `3` | Target compression ratio, 1–5: keep ~40% at 1 down to ~5% at 5. A summary is never asked for more than half of `max_output_tokens`, because it has to fit one reply |
| `max_retries` | `2` | Corrective re-asks when a summary misses its target ratio |
| `strategy` | `"chain"` | Or `"rederive"`, as above |

`/trigger` and `/window` override those numbers, and they have different lifetimes on purpose. `/trigger` is for this session only: never written to disk, and `/model` clears it, so switching away and back gives you the derived value. `/window` is REMEMBERED — a context window is a fact about a deployment rather than a preference about a session, and one you must retype after every model switch is one nobody sets. It is kept per `(provider, model)`, for every pair you have answered for, and it outranks both what the provider reports and the built-in table. `/window off` restores the derived value. Both are bound to the `(provider, model)` they were set for, so an agent pinning its own model or a critic-routed pass uses that model's own value rather than a number tuned for a different one. `/compact --strength N` overrides strength for that one invocation and persists nothing; an unknown flag there is an error rather than an ignored typo, because compacting at the default while you believe you asked otherwise looks exactly like a compaction that obeyed you. The relationships between these values are validated rather than trusted — the warning margin must sit strictly below the trigger, and the keep-recent floor strictly below it too — so an incoherent set is refused at startup instead of firing compaction at nonsense times.

A replayed thread always shows what you originally said, never the summary — the archive is what is replayed, so a compacted conversation reads back the way you had it.

### Durable memory

`remember` saves a fact that outlives its thread, scoped to this project or to everything — **with your approval each time**, which is also why it is unreachable from any unattended research pass.

```bash
python main.py --memories        # list what's visible from here
python main.py --forget <id>     # delete one, by id
```

Removal is by id, never by substring: a substring matching two memories would have to pick one, and picking silently deletes something you did not name. Injection is capped at 50 most-recent, and the model is told when it is seeing a truncated set.

### Agents and skills

Markdown files with YAML frontmatter, discovered from three tiers (built-in, yours at `~/.config/venastine/`, the project's at `.venastine/`). Agents set a system prompt and a tool policy; skills pin a body of instructions into the session. `/agent`, `/skill`, `/goal`, `/grill-me`.

A skill declaring `additional_tools` is stating a *need*, not granting anything — activation proceeds and tells you what is missing.

An agent declares `spawnable` — whether the `spawn_subagent` tool can actually feed it. A task string in a fresh thread is all a spawn can pass, and an agent that needs a transcript, a thread or a finished research run cannot be given one; spawning it anyway produces a confident answer about nothing. Your own agents are not spawnable unless they say so.

Eleven ship. Five are not spawnable, each because a real caller supplies something a task string cannot carry — `compactor` (a stretch of transcript), `initializer` (a document manifest), `pipeline-reviewer` (a finished research run), `grill-me` and `plan` (the live conversation). Six are:

| agent | for | reach it with |
|---|---|---|
| `plan` | designing an approach before the work starts — reads what exists, names the decisions, says what would make the plan wrong | `/agent plan` |
| `explore` | finding where something lives and how it is wired, in a codebase or in the literature, and reporting locations and evidence | `spawn_subagent`, or `/agent explore` |
| `review` | reading a finished change or document against what it claims to do, and reporting defects with the evidence for each | `spawn_subagent`, or `/agent review` |
| `build` | implementing a specified change from pointers — reads what exists, makes the smallest diff, reports what changed plus how it was verified | `spawn_subagent`, or `/agent build` |
| `test` | verifying a change against its claim — reproduces, runs the checks, reports pass/fail with the exact command and what was not covered | `spawn_subagent`, or `/agent test` |
| `writer` | turning notes, claims or sources into clear structured prose for a named audience — reports, READMEs, changelogs, decision records | `spawn_subagent`, or `/agent writer` |
| `general` | scoping a task's intent, splitting it into self-contained sub-tasks, delegating to specialized subagents in parallel, synthesizing their answers | `spawn_subagent`, or `/agent general` |

`build`, `test`, `writer`, `explore` and `review` are leaves: they take a task string as their entire input and cannot spawn further. `general` is the one spawnable branch — the spawning discipline lives there and nowhere else, so users who want a less constricted experience change one file or add their own. `plan` keeps its own spawning ability for interactive `/agent` use but is not itself spawnable.

An agent can also name **which** agents it may spawn, with `spawn_targets`. `plan` is the shipped case: it may spawn `explore`, `review`, `writer` and `test`, and asking it for `build` or `general` is refused with a reason rather than quietly obeyed. That is the point of planning as its own turn — you read the plan and change your mind before anything is written. Say nothing and an agent may spawn anything spawnable, which is the default every definition had before the field existed; a list only ever narrows, and narrows again for anything it spawns in turn.

`explore`, `review`, `build`, `test` and `writer` are **read-only or write-only by omission**: none of them lists `spawn_subagent`, `remember` or `write_project_doc`, so no configuration makes one reachable. `build` is the exception that proves the shape — it declares `write`/`edit` because implementing means writing, while the other four simply absent them. They all list tools (`read`, `shell`) which are [denied by default](#what-needs-approval-by-default) and cannot be enabled at runtime — so on a stock install `explore` works from `read_project_doc` and the three network tools, and all become code agents only where you have enabled file access in `config.yaml`. Approving a spawn of a leaf grants nothing standing: `shell` carries a per-call gate, so it is excluded from every grant path by name and each non-inert command still asks.

Fourteen skills ship, under `security/`, `crypto/`, `math/`, `research/` and `software/` — methodologies for reviewing code, debugging, designing tests, designing experiments, statistical inference, reproducibility, evaluating sources, technical writing, numerical methods, formal specification, literature review, proof writing, cryptography verification and cybersecurity research.

#### Writing your own

Drop `.md` files into `~/.config/venastine/agents/` or `.../skills/` for yours, or into the project's `.venastine/agents/` once trusted. Skills may also sit in category folders — the folder is grouping metadata; the name stays global. Same-name collisions resolve harness > user > project, and a harness name can never be shadowed at all.

Agent frontmatter fields:

| Field | Type | Default | Meaning |
|---|---|---|---|
| `name` | string | *required* | Catalog identity, global across tiers |
| `description` | string | `""` | One line into every system prompt — collapsed to a single line and capped at 300 characters (see below) |
| `model`, `provider` | string | inherit session | Pin this agent's own model/provider; `/model` tells you when one is active |
| `allowed_tools` | list | everything allowed | A whitelist that only ever narrows — nothing can widen it |
| `approval_overrides` | mapping | `{}` | Can only ever *add* prompts, never remove one |
| `use_project_context` | bool | `false` | Inject the project's root `AGENTS.md` into the system prompt |
| `use_memory` | bool | `true` | Inject durable memories (plain chat counts as opted in) |
| `max_steps` | int ≥ 1 | caller's ceiling | **Replaces** the caller's ceiling rather than narrowing it — a value above `max_steps` raises it, making this the one frontmatter field that can widen anything; an invalid value is repaired to the default with a warning naming what it read |
| `spawnable` | bool | `false` for your files | Whether `spawn_subagent` may feed this agent |
| `spawn_targets` | list | any spawnable agent | Which agents this one may spawn. It only ever narrows, and narrows again for anything it spawns in turn, as described above |

Skill frontmatter fields: `name` (required), `description`, and `additional_tools` — a list of tool names stating what the skill's methodology *depends on*. It grants nothing: activation proceeds and tells you what is missing under the current agent.

A key that neither list names is **ignored, not refused**, in either kind of file. A field spelled the way another harness spells it, such as `tools:` for `allowed_tools`, therefore does nothing at all; a test holds both lists to the keys the loader reads, so neither can fall behind it.

### A description is text, and the prompt treats it as one line

An agent's or a skill's `name` and `description` go straight into the system prompt, so they are collapsed to a single line and capped at 300 characters when the file is read. Without that, a description written as a multi-line YAML block escapes its bullet and renders as a section of the prompt in its own right — indistinguishable from one this harness wrote. The cap is generous next to real ones: the longest description shipped here is 171 characters.

### MCP servers

Configured in `mcp.json`, at `~/.config/venastine/mcp.json` or `.venastine/mcp.json`. **The user-level one is created empty on startup if it is absent**, and the launch says where it is — two plausible homes and no way to tell from inside a session meant an edit could land in a file the harness never reads. `/init --config` creates an empty project one to fill in. Claude Code compatible, and unrecognised keys are ignored so a config shared with another client works as-is:

```json
{"mcpServers": {"files": {"command": "npx", "args": ["-y", "@example/server"]}}}
```

Tools are namespaced `mcp__<server>__<tool>`. A server that fails to connect is named and skipped, never fatal.

To let the harness read the papers in your own Zotero library, [ZOTERO.md](./docs/ZOTERO.md) gives a tested, read-only entry and how to use it in a research run.

Per-server entry fields:

| Field | Transports | Meaning |
|---|---|---|
| `command`, `args` | stdio | Spawn this local process |
| `env`, `cwd` | stdio | Extra environment variables; working directory. On Windows the server also gets `NoDefaultCurrentDirectoryInExePath=1`, so what it starts by name is not looked for in its working directory first; for a server that needs that, give the variable an empty value here |
| `url` | http, sse | Remote endpoint |
| `type` | http, sse | `"sse"` selects Server-Sent Events; a bare `url` without `type` is always streamable HTTP |
| `headers` | http, sse | Extra HTTP headers — `Authorization` is where a hosted server's credential usually rides |
| `autoApprove` (or `auto_approve`) | both | Skip per-call approval for this server's tools. Must be a real JSON boolean — the string `"false"` warns and stays gated |
| `disabled` | both | Load nothing from this entry |

The first connection to a **user-level** server asks once, showing the resolved command line or URL, whether it auto-approves, and the *names* of its env vars and headers — never their values. The acknowledgement is keyed to the entry's contents, so editing a server later re-asks; project-level servers ride the workspace trust prompt instead. Set `VENASTINE_MCP_ACK_FULL=1` to append the raw JSON entry to that prompt, for audits.

### Plugins

A plugin adds skills, agents, tools and settings of its own without touching a file of the harness.
`/plugin list` browses the marketplace in this repository's [`plugins/`](./plugins/) folder, where
every plugin is reviewed before it is merged; `/plugin install <id>` installs one after a trust
modal that shows everything it adds, and `/plugin install --from <folder>` installs one from your
own computer. `/plugin install --from <git-url> [--path <name.plugin>]` reads one from a Git
repository's default branch. Both external sources are marked as unreviewed. Everything a plugin
adds is named after it (`example:checklist`),
so it can never replace a skill or agent of the harness or one you wrote. Plugins live in
`~/.config/venastine/plugins/`, load in every project until `/plugin disable` turns one off there,
and stop loading if a file of theirs changes after install. A plugin's tools run in a container of
their own (or, with `plugin_tool_isolation: process`, as a process that only Linux can confine),
with no workspace and no network until a project grants them on first use, and every call asks
first unless `/plugin approval <id> auto`, which never covers a call the plugin marks hazardous. A
plugin names every host it contacts and why, though nothing holds it to that list yet, and the
keys it signs in with are in the encrypted secrets store. Their dependencies are a hashed lock, installed after
the trust modal. A plugin can also run MCP servers written in Python, listed with every tool
the model will see in its `mcp.json`, each started on its first call where its tools run;
servers started by `npx` or `uvx`, and remote ones, are deferred to a later version.
Every install is scanned first, and the modal lists what the scanner found: code that runs
what it builds, reaches for credentials or opens a network its plugin said it would not use,
text that hides itself or tells the model to drop its rules, and, for an external install,
locked packages with known vulnerabilities or too new to trust. The marketplace's CI runs
the same scanner on every pull request, then runs each changed plugin where the harness
would.
[docs/PLUGINS.md](./docs/PLUGINS.md) is the guide, to using them and to writing one.

### The TUI

Type `@` in a chat message to complete a file or folder from the project directory. Match by
filename or relative path, use arrows to choose and Tab or Enter to insert. Names with spaces
are quoted, such as `@"docs/my notes.md"`. A mention tells the agent what to inspect; it does
not attach file contents. Normal file-access permissions still apply.

The path list loads in the background at startup. Files created by the agent's `write` tool
refresh it automatically; files you create yourself appear after restart. Ignored paths are
hidden by default; `/mentions ignored on` includes them for this session, and `/mentions`
shows the source and any limits. Git is optional: without a usable repository/binary, a
fallback skips common build/cache directories. The panel labels that fallback. Up to 50,000
paths are cached and 200 matches offered; narrow the query when a limit is shown.

| Command | What it does |
|---|---|
| `/help` | List every registered command with its usage |
| `/doctor` | Print the resolved launch, security posture, preset, model/effort/context-window provenance (known vs assumed), per-provider flags with why each exists, tool permissions and approvals now against as shipped, headless-hidden tools and grant flags, sandbox runtimes and backends in plain words, research services, and credential store state. Read-only: zero network calls, zero prompts, no secrets printed; redacted to session facts in shared hosted mode. Runs in a background worker into the transcript so it is selectable and `/copy`-able. Also in the CLI and as `--doctor` before launch |
| `/theme [name]` | Restyle panels, transcript roles and code blocks — not just borders. Bare shows the current theme and all fourteen names. **Remembered for the next launch**, unless `tui.theme` in settings.json has changed since |
| `/effort [level\|auto]` | Switch reasoning effort, offering only levels this model accepts (Anthropic's are queried live). Session-only (`tui.effort` persists) |
| `/thinking [on\|off]` | Show or hide reasoning inline for this session. Session-only (`tui.show_thinking` persists) |
| `/model [[PROVIDER] name]` | Switch provider and/or model, and it is remembered for the next launch. Refuses mid-turn, warns on a missing key, revalidates effort against the new model, and notes if an active agent pins its own |
| `/critic [[PROVIDER] name\|off]` | Route the grounding and critic passes (3a, 3b, 6b) to a different model than the generator, so it is not checking its own output for errors. Remembered across launches; not cleared by `/model`, since being a different model is the point. Bare reports what is in force and where it came from |
| `/embedder [[PROVIDER] name\|off]` | Choose the embedding model that scores how close each source is to the claim it was cited for. The selection is **probed** — one embedding call checks the provider, the slug and the key, and reports the dimension — and only what worked is remembered. Without one, similarity stays the grounding model's own estimate and every run says so |
| `/providers` | Add, edit or remove a model provider in a form: its base URL, its key (masked; empty keeps the stored one) and its flags. The next request uses the change, with no restart. See [Three credential stores](#three-credential-stores-deliberately-separate) |
| `/setup` | Open the guided [setup](#the-setup): Quick setup, Full setup, or the settings of another install on this computer |
| `/ssh [use NAME]` | Add, edit, delete and switch the SSH backend's saved targets in a form: host, user, port, key file, remote folder, the pinned host key, and the three secrets a target can hold (key passphrase, login password, sudo password), masked and kept in the encrypted secrets store under its master passphrase, which is asked for only when a save or a delete touches one. `use NAME` picks the target SSH commands go to, which the sidebar names while `ssh_commands` is on. The form can fill the address from a `~/.ssh/config` alias, saying what it did not carry, and fetch the host key from the server or copy it from `~/.ssh/known_hosts`, each key shown with its fingerprint and the command that prints the same on the server, for you to confirm. Refused while a turn runs |
| `/submodel [[PROVIDER] name\|off]` | Run spawned subagents on a different model than the session's, so a cheap child need not run on its parent's expensive model. An agent whose own file names a model or a provider keeps its pin, and the compactor, the pipeline reviewer and `/init`'s initializer keep the session model; the command names what it does not reach. Remembered across launches, never in settings.json, and named in the header while set. Also in the CLI |
| `/fallback [[PROVIDER] name\|off]` | Set a second model for when a provider stops a reply for its content. The same conversation goes to it once, unchanged, and it answers for the rest of that turn or research pass; the screen says so, and a research report names the pass. Off until you set it. Remembered across launches, never in `settings.json` |
| `/research [--attended\|--unattended] [--review\|--no-review] [--grant[=a,b]] [--scout] <query>\|--resume [run-id]` | Run the pipeline live from the TUI. Leading flags compose in any order before the query; bare `--grant` opens the picker, `--grant=a,b` names them (`--grant-tools=` works as an alias); without flags, `research.*` settings apply. `--scout` stops after Pass 1 on the list of sources the draft could not read. `--resume` comes last and picks a failed, abandoned or scouted run up where it stopped; bare, it opens a picker. `--help` (or `-h`) prints the usage and the [question guide](./docs/ASKING.md) in brief instead of starting a run; `--settings`, `--compare`, `--sweep` and `--models` read stored runs (see [Review research settings and compare runs](#review-research-settings-and-compare-runs)), and `--study <run\|status\|judge\|packet\|grades\|results> <case-file>` runs or grades a [study](./docs/STUDIES.md) |
| `/compact [--strength 1-5]` | Fold older turns now instead of waiting for the trigger. Recent turns keep exactly the protection an automatic compaction gives them |
| `/trigger [tokens\|off]` | Override **when this chat compacts**, for this session only. An absolute prompt size (`80k`), not a margin below the window. A value below the warning margin or the keep-recent floor is refused naming it; a value below the thread's current size is accepted and says a fold is coming |
| `/window [tokens\|off]` | Set this model's **context window** and remember it, per `(provider, model)` and across launches. It outranks both the provider's own answer and the built-in table, and it moves everything derived from the window: the chat compaction trigger, the research-pass backstop and the summarizer's input budget. Above what the provider reports it warns rather than refusing, because raising it is the point — a gateway or a self-hosted endpoint can report its own default rather than your deployment's |
| `/usage` | The token counts the provider reported for everything this thread caused since it was opened. A section each for the thread's own calls, its subagents at any depth, the research passes of a `/research` run started from it, and the harness's own runs for it (compaction, the summaries `/summary` and `/ref` make, the research review, `/init`). In each, a block per provider and model with input, cache read, cache write and output, because models are billed at different rates: no figure adds two models together. A count the provider did not send reads "not reported", never 0. `/usage --run <id>` is one stored research run instead, by the id `--resume` lists: each pass, then the run, in the same rows with their calls and time. A bare `/usage --run` opens a picker of stored runs; the CLI lists them. In both shells |
| `/network` | What each network meter has used against its ceiling over the rolling window, which part is an estimate, and when room returns. Every ceiling is off until you set one in `config.yaml`; see [Budgets and stop conditions](#budgets-and-stop-conditions) |
| `/classifier [test <command>\|clear]` | The shell's decision model under `shell_approval_mode: classified`: its settings, which `providers.json` entry its key comes from, its thresholds and the verdicts held this session. `test` asks it about a command without running anything, under any mode; `clear` drops the held verdicts so it is asked again |
| `/plugin [list\|info\|install\|uninstall\|disable\|enable\|config\|access\|approval] ...` | Plugins: browse the marketplace, see what one holds, install one behind a trust modal (from the marketplace or `--from` a folder or Git URL), remove it, turn it off or on in this project, set its own settings, decide what its tools may touch here, and whether its tool calls ask first. In the TUI, typing `/plugin ` offers the subcommands, then your plugins, then their settings. [docs/PLUGINS.md](./docs/PLUGINS.md) |
| `/config [key] [value]` | Browse and set the harness's own settings without leaving the session. Typing `/config ` lists every one of them, the two tool tables entry by entry, in the same panel the slash commands use, with the values each one takes and the value in the file; completing a key then offers that key's values. A value you have already changed reads `pending restart` until you relaunch, and bare `/config` lists every one of them, old to new — so several settings can be changed in a row and applied together. Bare `/config <key>` explains one, including what outranks it — an environment variable, a `settings.json` key — and containers are listed but edited in the file. A write goes through the whole document's validation first, keeps every comment in `config.yaml`, and offers to relaunch, because values are read once at startup. The authority keys ask first, naming what the key permits (`sandbox_pass_proxy` warns instead of asking): the shell's approval mode and its decision model, the sandbox and backend switches, output redaction, the three model rosters, the plugin switches and both tool tables |
| `/claims [run id]` | Open the claims view — tier, grounding status, assumption flags, score breakdown per claim — during a run or afterwards (**ctrl+l**) |
| `/copy [last\|report\|claims\|conversation\|all] [--file <path>]` | Copy out of the session. Defaults to the last response; `conversation` is the exchange alone — your turns, the answers, the reasoning, the tool calls and the diffs; `all` is everything on screen (the harness's own lines included) plus report plus claims. Clipboard delivery cannot be confirmed, so `--file <path>` is the route that provably worked |
| `/threads` | Conversations-only picker — research runs' internal threads excluded — most recently active first, capped at 200 with a notice (**ctrl+t**) |
| `/resume <thread-id>` | Open any thread by id, however old |
| `/new` | Start a fresh thread; created lazily on your next message, so `/new` twice leaves nothing behind |
| `/kill [session-id]` | Stop a background session. Bare, it opens the picker **ctrl+b** opens; with an id it stops that one. Deliberately usable *while* sessions are running and holding the other commands — it is the way out of that, so it is the one command that never refuses for being busy. A plain message is not held: it gets a turn of its own while they run |
| `/agent [name\|default]` | Make an agent active for subsequent turns; `default` clears. Active skills are re-checked against the new agent's tool policy |
| `/goal [text\|clear]` | Persistent objective for this thread — injected into every turn in either shell, mirrored in a banner |
| `/grill-me` | One turn under the grill-me agent inside the current thread, reading the live history rather than a digest of it |
| `/skill [name\|off <name>\|clear]` | Activate a skill — its full body pins into every subsequent turn until deactivated — report tools it needs but can't have, or deactivate one/all |
| `/memories` | List durable memories visible from here, with ids for `/forget` |
| `/forget [id]` | Alone, pick the memories to delete from a list, then confirm; with an id, delete that one at once — never by substring. The CLI needs the id |
| `/summary` | Distil this conversation and show it. Describes; does **not** fold — that is `/compact` |
| `/ref [--list\|--clear]` | Pick another conversation and attach its summary to this one as standing context; `--list` and `--clear` manage attachments |
| `/init [--software\|--research] [--config]` | Scaffold the project documentation set; `--config` adds `.venastine/settings.json` and `mcp.json` with default values, and on its own is the whole command |
| `/mentions [ignored on\|off]` | Show file mention status or include ignored paths for this session |
| `/quit` | Leave the harness, on one invocation — a typed command is already deliberate. `/exit` and `/bye` are the same command under other names; type toward either and the suggestion list says so |

Keys: **ctrl+c** twice quits — the first press arms it and the footer changes to say so, and it goes back to `Quit` after a couple of seconds; a **ctrl+c** over selected text copies instead and arms nothing, so nothing you copy can end the session. **ctrl+q** quits on a single press, from anywhere, including under a dialog · **ctrl+t** thread picker · **ctrl+l** claims view · **ctrl+j** (or **shift+enter**) newline in the prompt · **shift+tab** in the prompt switches to the next agent in `config.yaml`'s `agent_cycle` (default → plan → build as shipped) · **up/down** and **enter**/**tab** to pick a slash command, **escape** to dismiss the list · **ctrl+click** a URL in an answer — or in a tool line — to open it, or the name on a `spawn_subagent` line to read what that agent did, or the name on a `shell_background`, `shell_monitor` or `shell_interactive` line to read that session -- its command, why it was started, what it printed, and what became of it. A session the harness no longer holds (it aged out, or you restarted) opens the same way and shows what the agent was given, saying so; a live one refreshes as it writes. The sidebar lists the running sessions, then the five that finished most recently, each marked with how it ended (`☑` exit 0, `☒` with its exit code, `killed`, `timed out` or `failed`), and clicking a row opens it; **ctrl+g** lists the runs going on right now and opens one from the keyboard · **ctrl+b** stops a background session, and always asks which one rather than killing on a single press. While background sessions are running you can still type: a message sent between replies gets a turn of its own, and whatever the sessions return meanwhile wakes the agent after it, never two turns at once. The commands that would change what the wait is waiting for — another thread, another model, a compaction, a research run, a provider — are held, with `ctrl+b` as the way out.

Answers are rendered rather than printed as their source: tables become grids, headings and `**bold**` take weight, `*emphasis*` and `~~strike~~` take their own marks, code fences are highlighted, and a list item that runs past the edge wraps **under its own text** instead of back to the margin. A line indented four spaces or more is left exactly as written, so a code sample keeps its operators and its `#` comments. What is deliberately not rendered: block quotes, horizontal rules, heading *levels* (a `#` and a `######` look the same), and anything at all inside a reasoning block. `/copy` always hands back the markdown the model wrote — the rendering is what the screen does, never what is stored.

**A link can never hide where it goes.** `[the docs](https://example.com)` draws every character it was written with, and the only clickable thing on the row is the URL itself — so a model cannot present one destination and open another. Ctrl+click opens it, in `http`/`https` only, and only when the URL is plain ASCII: a lookalike address built from non-Latin characters still renders and still copies, but will not open on a click. Nor will an address that carries a username before its host — `https://accounts.google.com@else.example/x` goes to `else.example`, so the part you read as the destination has to *be* the destination — and nor will one the harness rewrote to hide a secret in it. The same is true of the `▸ fetch_url https://…` line: where that line shortens a long address, the click still opens the whole one, and the part shown always reaches the end of the site name, so what you can read is where you will land.

The prompt box wraps and grows to four lines as you type, then drops back to one when you send, so a long question can be read back before it goes. A line that runs past the edge wraps on its own — `ctrl+j` is for a break you actually want. `shift+enter` does the same where your terminal can send it, which in practice means kitty, ghostty, WezTerm, or any terminal configured to emit a newline for that chord; elsewhere it arrives as a plain Enter and sends the message, so `ctrl+j` is the one to reach for.

Type `/` and the commands appear above the prompt — name, description and flags, narrowing as you type and coming back if you delete. Arrow up and down to move the highlight — the list scrolls, so every matching command is reachable, not just the ones on screen; **enter** or **tab** fills the command in **without sending it**, so you can still add arguments, and a second **enter** runs it. **escape** puts the list away. The list is the same one `/help` prints, so nothing can go stale, and the panel's title says how many of the matches fit on screen.

Three behaviours worth knowing: an unknown slash command is an error, never a chat turn — a mistyped command cannot silently burn a request. `/effort` and `/thinking` persist nothing, so make those stick through settings.json or launch flags; `/theme`, `/model`, `/critic`, `/embedder`, `/submodel` and `/fallback` are the exceptions — they are remembered for the next launch, in files of their own beside settings.json rather than by rewriting it. And the commands that spend money or swap models mid-session (`/compact`, `/summary`, `/research`, `/init`, `/model`, `/critic`, `/embedder`, `/grill-me`) refuse while a turn is still running rather than acting underneath it.

When a subagent is spawned, you are asked which of its approval-gated tools it may use without asking again — per tool, all unticked by default. Running it with none selected is fine, and refusing the spawn entirely is a separate answer from granting it nothing. Before this, approving a spawn authorised the child's whole set.

`/init` reads the project and writes its documentation set. A root `AGENTS.md` is the hub — the short, factual description this harness injects into every agent that opts into project context, and the filename other agent harnesses look for too — and it links out to the documents that hold the detail: `ARCHITECTURE`, `ROADMAP`, `DEVLOG`, `TECHNICAL_DEBT`, `DOCUMENTATION_STANDARDS`, `TEST_WRITING` and `BREAKING_CHANGES` for a codebase, or `RESEARCH_QUESTIONS`, `METHODOLOGY`, `SOURCES`, `FINDINGS`, `LIMITATIONS`, `EXPERIMENT_LOG` and `OPEN_QUESTIONS` for written work. It asks which kind you have — proposing an answer when there is something to go on, and asking outright when the folder is empty.

Only `AGENTS.md` is written for you in full; the rest arrive as skeletons with real headings and a note in each saying what belongs in it and what does not. That is deliberate: a DEVLOG invented for a project with no history is fiction in a file that then gets committed and read as fact. Documents you already have are never touched, and regeneration revises your `AGENTS.md` rather than replacing it — you see a diff and approve it before anything is written. Everything `/init` writes is an ordinary committed file at the project root, so a repository shared without its `.venastine/` configuration is still a repository whose documentation makes sense. From the CLI it is `--init`, with `--software-project` / `--research-project` to skip the question.

`/init --config` is the other half, and it is independent of the two above: it writes `.venastine/settings.json` and `.venastine/mcp.json`, and creates `.venastine/agents/` and `.venastine/skills/`. On its own it makes **no model call** and costs nothing — no document set, no question about which kind of project this is; combined (`/init --software --config`) it does both under one confirmation. An existing `settings.json` or `mcp.json` is never touched, per file, so a project with one and not the other gets the other. From the CLI it is `--init --project-config`.

The settings file it writes is **every key with a shipped default, at that default** — because the file cannot explain itself. An unknown key raises at startup, so there is no comment syntax, no `$schema` line and no way to leave a key in the file but switched off; the scaffold is the schema. Six keys are deliberately left out, because something reads them by *presence* rather than by value, so writing their own default would decide rather than restate: `default_provider` and `default_model` (adding either discards a model you picked with `/model` in that project), `effort` (makes every launch probe the provider's effort table), `compaction.trigger_tokens` (disables the window-derived trigger, invisibly), `ensemble_mode` and `research.subagent_review` (both defer to `config.yaml` only while absent). Set any of those by hand and they work normally. Everything the scaffold does write changes nothing until you edit it — and because a project's `settings.json` beats yours by *presence*, the command tells you which of your own keys the new file has taken over before it asks to write it.

`/summary` distils this conversation and shows it — it does **not** shorten what the model sees; that is `/compact`. `/ref` picks another conversation, summarises it, and attaches that summary to this one as standing context: you choose what crosses between threads, so nothing read or argued in one conversation can steer another without your say-so. `/ref --list` and `/ref --clear` are the way back out, and the summaries are labelled so the model knows they are not part of this conversation. From the CLI the same two are launch flags: `--summary <thread>` and a repeatable `--ref <thread>`.

`/threads` lists your **conversations** — not the ~15 internal threads each research run creates, nor the one every automatic compaction makes — ordered by last activity, so the conversation you were just in stays on top. Each row leads with its first message so you can tell them apart. The list shows the 200 most recently active and says so when it truncates; `/resume <thread-id>` opens any thread by id, however old, and `/new` starts fresh, redrawing the window rather than leaving the previous conversation on screen beneath it. A run's own pass threads are recorded with the run (`output/<run_id>/pass_threads.json`) and can still be opened by id with `--thread`, if you want to see how a particular pass argued.

`/model` switches provider and model, and the pair comes back at the next launch: it is saved in `~/.config/venastine/ui_preferences.json`, beside `settings.json` and never into it. Editing `default_provider` / `default_model` there still wins — the store records what the file said when you chose, so changing it (or adding it, or removing it) re-asserts the file — and `--provider` / `--model` pin one launch without disturbing what is remembered. [The setup](#the-setup) saves to the same place, so the newer of the two choices is the one that comes back.

Scroll up and the transcript stays where you put it while output keeps arriving: its bottom border counts the new lines below you, and scrolling back to the bottom or sending anything follows the output again. **Drag over the transcript to select text, and ctrl+c copies it**, the rows as they are drawn. `/copy` copies a whole answer or the conversation as its source text, without scrolling to it. Clipboard delivery uses an escape sequence that some multiplexers drop silently and **cannot be confirmed**, so `--file <path>` is the route that provably worked. Shift+drag still bypasses the mouse capture and lets your terminal select natively.

`/copy conversation` and `/copy all` are two targets on purpose. `all` is everything the session put on screen — `/help`'s output, the launch banner, `Resumed thread <uuid>.`, the replay marker — plus the research report and the claims, which is what you want when reconstructing what happened. `conversation` is the exchange with none of that.

### The CLI reads stdin exactly once

Chat mode, the approval prompts, the trust prompt, `--init` and the MCP acknowledgement all read
through **one** object. That sounds like an implementation detail and is not: before it, an approval
prompt started a background reader that never stopped, so from the first gated tool call onwards
chat's own `input()` lost every line to it and blocked forever — silently, and looking exactly like
the model thinking. Recovery was Ctrl+C and `--thread <id>`.

Two disciplines, because the two kinds of prompt want opposite things:

| | drains stale input | deadline |
|---|---|---|
| the gated prompts — approvals, sign-offs, questions, review | **yes** | from the channel |
| the chat prompt and the startup prompts | no | none |

The drain is a safety rule: a line typed after a question timed out was answering *that* question,
and letting it fall through would approve the next call on the strength of it. The chat prompt must
*not* drain, for the mirror-image reason — a line typed while the model was still streaming is an
answer to the prompt about to appear, and the terminal has been buffering it for you.

**A deadline belongs to a run, not to a question.** An approval asked during an attended research run
expires after `approval_wait_s` (600s) and denies that call, because there is a run
waiting on the answer and it has to keep moving. `--init`'s prompts have no run behind them, so they
wait as long as you need — and they do not print a `(600s)` they would not honour.

`--help` and a mistyped flag now do nothing at all. They used to create a 77 KB six-table SQLite
database and a log directory in whichever directory you ran them from, before argparse had seen a
single flag.

`--review` and `--no-review` in chat mode are refused rather than ignored, matching
`--grant`/`--grant-tools`/`--attended`. Inside the TUI, use `/research --review <query>`.

### CLI flag reference

Everything `python main.py` accepts. Wherever a value can come from more than one place, precedence is explicit flag > `settings.json` > built-in default.

| Argument | Effect |
|---|---|
| `query` (positional) | Research mode: the question the pipeline runs on — required there. Chat mode: sent as the first message, then the interactive loop continues |

| Flag | Effect |
|---|---|
| `--version` | Print the harness version and exit |
| `--thread UUID` | Resume a stored conversation; what you said replays so you can see what you are picking up |
| `--mode chat\|research` | Which loop to run. Chat is the default |
| `--tui` | Launch the full-screen interface instead of the line-based CLI |
| `--provider NAME` | Any configured provider — `ANTHROPIC`, `OPENAI`, or an OpenAI-compatible endpoint you added |
| `--model NAME` | Model id as the provider knows it |
| `--effort LEVEL` | Reasoning effort for chat *and* research — typically `low`, `medium`, `high`; `xhigh`/`max` on models that offer them; `auto` sends no effort parameter at all. See [Reasoning effort](#reasoning-effort) below |
| `--grant` | Research only. Pick approval-gated tools to pre-authorise, interactively — needs a terminal; a piped run prints the candidates instead. Empty unless an MCP server offers grantable tools |
| `--grant-tools NAMES` | Research only. Same as `--grant`, but takes an explicit comma-separated list of tool names and works without a terminal |
| `--attended` | Research only. Ask about every gated call as it happens; 600s with no answer denies that call and the run continues. Composes with grants — granted tools aren't asked about, everything else is |
| `--unattended` | Research only. Nothing in the run asks: gated tools are hidden as on a piped run, review findings are recorded and none applied, and the questions about sources it could not read are skipped. Refused with `--attended` |
| `--scout` | Research only. Run Pass 0 and Pass 1 and stop, on the list of sources the draft could not read and the folder to put them in; `--resume` the run when you have them. Refused with `--resume` |
| `--review` / `--no-review` | Research only. Post-pipeline review on/off for this run; `--no-review` is the escape from a persisted setting |
| `--resume [RUN_ID]` | Pick a failed, abandoned or scouted research run up where it stopped; completed passes are not run again. Implies `--mode research`. The id's first eight characters are enough; with none, list the runs that can be resumed and exit |
| `--memories` | List durable memories visible from this directory — id, scope, content — and exit |
| `--forget ID` | Delete one memory by id — never by substring — and exit |
| `--summary [THREAD]` | Print one thread's distilled summary and exit; falls back to `--thread`. A summary still current costs no model call — staleness is detected, not assumed |
| `--ref THREAD` | Attach another thread's summary to this session at launch. Repeatable up to three; past the cap the extra reference is refused and named, not silently dropped |
| `--ssh list\|use NAME\|add\|edit NAME\|delete NAME` | Manage the SSH backend's saved targets and exit -- `/ssh` in the TUI. `add` and `edit` ask each field at a terminal, offer an alias from `~/.ssh/config` and the host key fetched from the server or copied from `~/.ssh/known_hosts`, and take secrets only at masked prompts |
| `--ssh-target NAME` | Send SSH commands to a saved target for this launch only, without remembering it. Refused while `ssh_commands` is off, or with a name that is not saved |
| `--trust-project` | Grant workspace trust non-interactively for scripts/CI, printing what it trusts as it does so |
| `--preset NAME` | Write a preset into `config.yaml`'s security and tool keys and run on it -- `hardened`, `permissive` or `default`; later launches keep it. Refused, with nothing changed and nothing started, when `config.yaml` cannot be written |
| `--setup` | Open the interface with the guided [setup](#the-setup) over it. Needs a terminal |
| `--set NAME=VALUE` | Write a setting to `config.yaml` and exit. Repeatable: all of them are written, or none when one is refused. Takes what `/config` takes, and refuses the settings `/config` confirms |
| `--doctor` | Print the resolved launch, security posture, model/effort/window provenance, provider flags, tool permissions and approvals (now vs as shipped), headless-hidden tools, sandbox/backend availability, research services, and credential store state, then exit. Read-only: creates no `app.db` or `logs/`, makes no network calls, asks no prompts, and starts no MCP servers. Accepts read-only launch-preview flags (`--provider`, `--model`, `--effort`, `--mode`, `--attended`/`--unattended`, `--review`/`--no-review`, `--grant`/`--grant-tools`, `--scout`, `--ssh-target`) |
| `--init` | Generate this project's documentation set and exit. On a pipe there is no consent route, so it reports what it would write and writes nothing |
| `--software-project` / `--research-project` | With `--init`: choose the document set without asking. At most one of the two |
| `--project-config` | With `--init`: create `.venastine/settings.json` and `mcp.json` with default values, plus `agents/` and `skills/`. Without a document-set flag it is the whole command and makes no model call. Refused without `--init`, rather than ignored |

**Combinations the parser refuses** (rather than ignoring):

- `--mode research` without a positional query (or `--resume`).
- `--resume` with a query — a resumed run keeps its own.
- `--tui` with `--resume` — use `/research --resume` inside the TUI.
- `--tui` with `--mode research` — use `/research` inside the TUI.
- `--tui` with a positional query — start the TUI and type.
- `--tui` with `--memories`, `--forget`, `--summary`, `--secrets`, `--ssh`, `--doctor`, `--set`, `--init` or `--project-config` — use the slash command the error names, such as `/memories`, `/doctor` or `/init --config`, inside the TUI.
- `--doctor` with mutating flags (`--preset`, `--trust-project`) or incompatible standalone commands and session flags (`--thread`, `--ref`, `--resume`, `--memories`, `--forget`, `--summary`, `--secrets`, `--ssh`, `--init`, `--study`, a positional query, etc.) — `--doctor` stays strictly read-only.
- Any of `--grant`, `--grant-tools`, `--attended`, `--unattended`, `--review`, `--no-review`, `--scout` outside research mode, including under `--tui`.
- `--attended` with `--unattended`.
- `--set` with anything else, and `--setup` with anything but `--tui` and `--trust-project`.
- `--ssh` with `--ssh-target` -- `--ssh` runs by itself.
- `--ssh-target` naming a target that is not saved, or with a `--preset` (every preset turns the SSH backend off).
- `--scout` with `--resume` — a resumed run goes on in the mode it was started in.
- Both kind flags with `--init`.

**Scripting notes.** Startup prompts degrade instead of hanging when stdin is not a terminal: project content is skipped with a notice unless `--trust-project`, newly seen user-level MCP servers are skipped and named, the grant picker prints its candidates instead of asking, the review records findings but applies nothing, and chat-mode approvals do not exist — gated tools stay hidden entirely. Exit codes: `0` success; `1` operational failure (a failed pipeline, a bad memory id, nothing to summarise); `2` argparse misuse. `--help` and a mistyped flag touch nothing at all — no database, no log directory.

### Reasoning effort

Effort asks a reasoning model how long to think before answering. It rides every chat turn, every research pass, every JSON-retry correction, the reviewer and its re-synthesis — a retry is the same pass continuing, so it inherits the level rather than dropping it.

Where a level comes from, in order: `--effort` > top-level `effort` in `settings.json` > `effort` in `config.yaml` (shipped `"high"`). Inside the TUI, `tui.effort` persists separately and wins there. `auto` is the off switch at either layer — with the default now high, `--effort auto` restores send-nothing behaviour.

A level is validated against the model that will **receive** it, not the one it was chosen for:

| Provider | Levels | Where the set comes from |
|---|---|---|
| Anthropic | `low`, `medium`, `high`, `xhigh`, `max` — whichever the model reports supported | Queried live from the Models API, so newly released Anthropic models need no entry anywhere |
| OpenAI-compatible | `low` through `ultra` assumed for unknown models | The harness's own table, `facts.yaml`, with your entries under `models` in `config.yaml` on top. Known non-reasoning models — gpt-4o family, gpt-3.5 — ship with *empty* lists, meaning "takes no effort parameter": a requested level is dropped cleanly instead of 400ing every call. An unlisted model gets the assumption plus a WARNING naming it. If it then refuses the level with a 400 that mentions reasoning or thinking — a local model that cannot reason does — the same request is sent once more without it; if that succeeds, the model gets no effort for the rest of the session, and a WARNING says which `models` entry makes that permanent |
| Google | Levels map to integer thinking budgets, `low`→2,048 through `max`→dynamic | Mapped at the boundary and sent as `thinking_budget`. On since batch 172, when the `google-genai` pin moved to 2.29.0; an unlisted Gemini model gets the default level set plus a WARNING, like any other unlisted model |

**Seeing the thinking is separate from doing it.** Effort is what makes the model reason; whether the API hands those thoughts back to the client is a different question, and the answer varies by provider. Reasoning streams into the transcript on **Anthropic** and on OpenAI-compatible providers that send it — DeepSeek, Qwen, Z.AI, OpenRouter. It is absent on **OpenAI**, whose Chat Completions endpoint returns no reasoning text at all, and on **Google**, whose request deliberately does not ask for thought summaries: those would be billed as extra output for something the model produces either way. On those two the turn still thinks; you just do not see it. `tui.show_thinking` and `/thinking` control the display, never the reasoning.

A verification that *fails* — a network blip during the query — passes your level through unverified with a warning rather than silently downgrading a deliberate choice. `/effort` in the TUI offers only levels the mounted model accepts, and `/model` revalidates after a switch, since effort is per-model. An agent pinning its own provider/model wins over the session's choice for chat turns, and says so.

### Budgets and stop conditions

There is **no default spend ceiling**. (That absence is also why compaction stopped being a flat number: the trigger was sized against a spend cap that no longer exists.) The cumulative input+output counter is a billing meter — the prompt is re-sent and re-billed on every step of a tool-using turn, so it grows quadratically in steps: correct as billing, meaningless as a size limit. A hard cap exists only if settings.json sets `max_token_budget` (billed tokens per run — one user turn, one research pass, one `/init`). Limits at the provider remain the stronger instrument: they see the same bill and cannot be forgotten by a code path.

Three things can end a turn or pass early:

| Stop reason | When |
|---|---|
| `complete` | The model answered without calling another tool |
| `max_steps_reached` | Step ceiling hit — 250 by default; an agent's own `max_steps` replaces that number, in either direction |
| `token_budget_exceeded` | Only when `max_token_budget` is configured: cumulative billed spend crossed it |

The CLI names the figures behind an early stop — billed this turn, and the thread's measured context size — rather than a bare reason, because "budget exceeded" invites exactly the misreading that there is a size problem.

Other ceilings worth knowing: the six maths tools run in killable subprocesses under a 20-second wall clock (`tool_compute_timeout_s`) and are told which tool and which limit stopped them; pre-granted tool calls cap at 150 per research run (`research_max_granted_calls`), degrading to asking when exhausted; subagent nesting stops at depth 2 (`subagent_max_depth`) and at most three subagents of one turn run at once (`subagent_max_parallel`), with anything beyond that running in waves; attended prompts expire after 600 seconds (`approval_wait_s`), denying that one call while the run continues.

Subagents spawned in one model response run **concurrently**, up to `subagent_max_parallel`. Their answers come back to the model in the order it asked for them however they finish, one approval question reaches you at a time, and the sidebar draws them as a tree rather than a chain. The database runs in SQLite's WAL mode to keep their writes from contending, which means `app.db` is accompanied by `app.db-wal` and `app.db-shm` while the harness is open — both are gitignored, and excluded from `git archive`, because a WAL file holds recently written messages.

**Network limits are off by default.** For a metered connection, `config.yaml` can cap what the harness pulls and pushes over a rolling window, 24 hours unless you change it, with a separate ceiling in decimal megabytes for each of three kinds of traffic: the network tools, the model provider's API, and MCP servers reached over HTTP. A local Ollama or a local MCP server need not count against an allowance, so each is switched on by its own ceiling. A call that would pass its ceiling is refused with a reason that says when room returns; one already running is never cut off, so a meter can end up over by one response. Counts are kept in `~/.config/venastine/network.db`, shared by every harness process, written at most once a minute, and pruned as they leave the window. Shell commands, `stdio` MCP servers, sign-in traffic and TLS overhead are not counted, and `web_search`'s figure is an estimate (its client cannot be counted). `/network` shows the meters, and the sidebar shows them while any is on.

### Logging

Two sinks from startup: stderr, and a rotating file — `logs/app.log` in the working directory, 1 MB per file, three backups kept. `AGENT_LOG_LEVEL` sets verbosity (a name like `INFO` or a number like `20`; anything else prints a warning naming the value and runs at `INFO`, as an unwritable `AGENT_LOG_FILE` does) and `AGENT_LOG_FILE` moves the file, creating the parent directory if needed. The terminal shows WARNING and above, as the TUI's transcript does, and the file keeps INFO too; setting `AGENT_LOG_LEVEL` puts that level on the terminal as well. A tool failure the shell already prints as the call's result is logged at INFO, so it is said once. The file formatter redacts secret-shaped strings on the way out — the same patterns tool outputs get — because a failing tool's traceback routinely carries the request that produced it, and for an HTTP client that is a URL with the key in it.

In the TUI stderr is detached before the screen is taken (anything written there would paint over the rendered UI and vanish on the next repaint); the rotating file keeps everything, and WARNING-and-above is routed into the transcript so warnings stay visible where you are looking.

### Configuration reference

| File | Holds | Notes |
|---|---|---|
| `~/.config/venastine/providers.db` | LLM provider keys, encrypted | one per user; a `providers.json` named by `AGENT_PROVIDERS_FILE` replaces it, in plaintext |
| `.env` | tool API keys | gitignored |
| `~/.config/venastine/ssh_targets.json` | the SSH backend's saved targets and which one is active | no secret: a target's secrets are in `secrets.json`. Written by `/ssh` and `--ssh`; `AGENT_SSH_TARGETS_FILE` moves it |
| `~/.config/venastine/secrets.json` | SSH and WSL passwords and key passphrases, and plugins' keys, encrypted | sealed under a master passphrase; `AGENT_SECRETS_FILE` moves it |
| `settings.json` | defaults and modes | unknown keys **raise**; user copy at `~/.config/venastine/settings.json`, project copy at `.venastine/settings.json` (loaded only when trusted). `/init --config` writes a project copy with every defaulted key in it |
| `mcp.json` | MCP servers | unknown keys ignored; same two locations. `/init --config` writes an empty project copy |
| `trusted_projects.json` | workspace-trust store | user-level (`~/.config/venastine/`); written by the trust prompt or `--trust-project`, keyed to resolved path + content hash |
| `AGENTS.md` | project context for the model | project root; covered by workspace trust |

Precedence for provider and model is CLI flag > `settings.json` > `config.yaml`. Two different merge orders, deliberately:

- **Inside `settings.json`, project beats user** — this is the one file where "more specific wins" holds, which is exactly why the five authority-bearing keys below are rejected there by name. Nested objects merge key-by-key across tiers.
- **MCP servers, agents and skills run harness > user > project**, inverted from the usual rule, because there "more specific" means "arrived with a repository you cloned".

#### Every `settings.json` key

An unknown key raises at startup, naming the file and the key — a typo must never read as a setting. `/init --config` writes a project `settings.json` containing every key below that has a shipped default, at that default, so you can edit rather than transcribe.

| Key | Type | Default | Meaning |
|---|---|---|---|
| `default_provider` | string | `"ANTHROPIC"` | Used unless `--provider` overrides |
| `default_model` | string | `claude-sonnet-5` | Used unless `--model` overrides |
| `effort` | string | `"high"` | Reasoning effort for chat and research; `"auto"` clears even this. See [Reasoning effort](#reasoning-effort) |
| `max_token_budget` | int \| null | null — uncapped | Per-run billed-spend ceiling. See [Budgets and stop conditions](#budgets-and-stop-conditions) |
| `ensemble_mode` | bool | `false` | Master switch for ensemble Pass 1; the roster lives in `config.yaml` |
| `ensemble_n` | int | — | Accepted with a warning; vestigial — the count now derives from the roster |
| `compaction` | object | — | Seven keys tabulated in [the compaction section](#long-conversations-condense-themselves) above |
| `tui.theme` | string | — | One of the fourteen theme names; validated at use and falls back rather than blocking startup. Outranked by a theme you picked with `/theme` — until you change this value, which re-asserts it |
| `tui.animations` | bool | `true` | Master switch for the raven and transitions |
| `tui.effort` | string | — | Persisted TUI effort level; beats top-level `effort` inside the TUI |
| `tui.todo_position` | string | — | `top`, `bottom` or `side`; validated at load |
| `tui.show_thinking` | bool | `true` | Render a turn's reasoning inline in the transcript. Off collapses it to an animated `thinking…` line. Absent on providers that return no reasoning — see below |
| `research.approval_mode` | string | `"none"` | `"attended"` makes research runs ask about every gated call, as if launched with `--attended` |
| `research.subagent_review` | bool | `false` | Review on by default, as if launched with `--review`; escaped per run with `--no-review` |
| `research.unattended` | bool | `false` | Research runs ask nothing, as if launched with `--unattended`; an explicit `--attended` outranks it |

Five keys are rejected **by name** — well-formed shapes that will never load, because a project tier that could set them would decide what runs without being asked:

| Rejected key | Why |
|---|---|
| `shell_approval_mode` | Decides whether shell commands are asked about at all; set `shell_approval_mode` in `config.yaml` instead |
| `ensemble_models` | A roster chooses which providers N research passes call, so a cloned repository could point them at endpoints you never configured and multiply the run's cost by the length of its list; set `ensemble_models` in `config.yaml` instead |
| `critic_model` | Names a provider every claim is sent to; use `/critic`, which writes a user-tier store, or set `critic_model` in `config.yaml` |
| `fallback_model` | Names a provider a whole conversation is sent to when its own provider stops a reply; use `/fallback`, or set `fallback_model` in `config.yaml` |
| `embedder_model` | Names a provider sent claim text and the text of every page a run fetched; use `/embedder`, or set `embedder_model` in `config.yaml` |
| `plugins_enabled` / `plugin_marketplace` | Decide whether third-party skills and agents load into the model's instructions at all, and whose repository `/plugin install` calls reviewed |
| `plugin_tool_isolation` | Decides whether a plugin's code runs in a container of its own or as a process on this computer, which only Linux can hold to its grant |
| `research.granted_tools` | A persisted grant list could only ever *remove* prompts — standing authorisation carried by any repo you clone. Grants are per-run flags precisely so they cannot be |

#### `config.yaml`-only settings

Deliberately not settings.json keys: editing these means editing the harness's own file, which has exactly one location and no override variable, so nothing a cloned repository carries can reach them. `CONFIG_ARCHITECTURE.md` carries the argument for each.

| Key | Default | Controls |
|---|---|---|
| `preset` | `default` | Which preset the security and tool keys were last set from; `--preset` or `/config preset` writes it with every key it covers, and an edit to one of those keys makes the config `custom` |
| `critic_model` | `null` | Routes passes 3a/3b/6b to a different `{provider_name, model}` |
| `fallback_model` | `null` | The `{provider_name, model}` a turn or a research pass goes on with when its provider stops a reply for its content |
| `ensemble_models` (with `ensemble_mode`) | `null` (off) | Pass-1 roster; fewer than two distinct pairs is refused |
| `wanted_sources_wait_s` | `0` | How long a research run's question about the sources it could not read waits for an answer; 0 is until answered |
| `wanted_sources_retry_parallel` | `4` | How many of those sources "try them again" fetches at once |
| `research_unattended` | `false` | Research runs ask nothing, as `--unattended` does; settings.json `research.unattended` outranks it |
| `report_style` | `synthesis` | Which file a research run's `report.md` is: the synthesis, or `draft-first`, the annotated draft, with the synthesis kept as `report_synthesis.md`. The shells show the same one |
| `synthesis_outline` | `false` | Whether the model writing the synthesis is given the draft's headings, with the claims made under each, and told to follow them. Off until a [study](./docs/STUDIES.md) shows the report is better for it |
| `plan_wider_queries` | `false` | Whether the plan also writes searches for the same problem in other fields' words, and the draft is told to try them. Off until a study shows it helps |
| `read_whole_sources` | `false` | Whether the draft is told to read the whole of each source it relies on, asking for a long document's pages together, and to search for a citation rather than write one from memory. Once the draft is written it is asked, once, for the documents it opened and did not finish, and writes the draft again from what it reads. A run then reads more and costs more. Off until a study shows it helps |
| `read_pages_together` | `false` | Whether the passes that read sources (1, 3a and 6b) are told to ask for all the pages they need of a long document in one reply, not one page a reply. It saves replies, and a pass told this also tends to ask for more pages, so a run is not sure to cost less. Off until a study shows it helps |
| `recheck_conclusions` | `false` | Whether a conclusion that rests on a weak claim is revised once more. After the usual revisions, a synthesis or speculative claim that uses a `LOW` or `UNVERIFIED` claim as a premise is sent back, told which, to state what it depends on. Its tier is not lowered for the premise. Costs one more revision round in a run that has such a claim. Off until a study shows it helps |
| `completeness_lineage` | `false` | Whether the pass that looks for gaps is given the run's citation lineage and asked what is missing from it. Does nothing while `scholar_lookup` is off. Off until a study shows it helps |
| `effort` | `high` | Effort when neither flag nor settings speaks |
| `models` | empty | Your own facts about models, on top of the harness's (`facts.yaml`), one at a time: `/config models.<model>.<fact> <value>`. The next rows are the facts. `models.default` is for a model nothing matches, and `null` takes a shipped fact out |
| `models.<model>.effort_levels` | see `facts.yaml` | The levels a model on a non-Anthropic provider takes; an *empty* list means "takes no effort parameter" and drops the level cleanly |
| `models.default.google_thinking_tokens` | low→2,048 … max→dynamic | Google level→thinking-token map |
| `models.<model>.sampling_params` | `false` for current Anthropic models, and the two Gemini models that ignore them | Whether the model takes temperature/top_p/top_k. The Anthropic models 400 on them and the Gemini ones ignore them; such parameters are dropped with a WARNING rather than sent. OpenAI's reasoning models are handled by effort, not by this |
| `models.<model>.similarity` / `.embed_prefixes` | see `facts.yaml` | An embedding model's calibration band, and the prefixes it was trained with |
| `sites` | empty | Your own trust scores, on top of the harness's: `sites.domains` (a website to a kind of site, or to a score from 0 to 1), `sites.classes` (a kind of site to its score) and `sites.venues` (a kind of publication to its credit) |
| `models.<model>.context_window` / `default_context_window` | 256k fallback | The **fallback** for the window, not the only source: Anthropic and Google report it on their model endpoints, and the OpenAI-compatible providers that carry it (Groq, Mistral, Together, OpenRouter) are read through one alias sniff. This table answers for the ones that report nothing (OpenAI, DeepSeek, Perplexity). Feeds the research-pass compaction backstop **and** the summarizer's one-call input budget; an unknown model warns once and assumes the default. Keys are stored normalized — no date suffix, no `vendor/` prefix |
| `shell_approval_mode` | `tiered` | The shell gate: `always` / `tiered` / `classified` / `contained` / `never`; a bad value raises at import. Rejected in settings.json by name, see above |
| `shell_classifier_*` | unconfigured; thresholds 0.75 / 0.25 / 0.5 / 0.5 | The decision model `classified` asks: style, URL, model, the `providers.json` entry its key comes from, how long to wait, what a failure does, and its four thresholds. All ten are authority keys |
| `network_allowed_commands` | pip, curl, git, npm, … | Binaries granted network access inside the sandbox. Matched against **every** word of a command that needs a sandbox, so `cd x && pip install .` is recognised and asked about — and against the **first word only** of an inert one, which cannot chain, so `grep pip notes.txt` still runs unprompted. This list is a *lexical* test, so since ROADMAP_v3 §50 the agent can also declare `requires_network: true` on `shell`, `shell_background`, `shell_monitor` and `shell_interactive` for anything the word list cannot see — an inline script that opens a socket, say. The declaration only ever ADDS network access, and the command is then asked about wherever your approval mode would allow a prompt |
| `read_only_commands` | ls, cat, grep, wc, … | Read-only commands eligible to run unprompted under `tiered` — as a plain argument list in the container |
| Sandbox bounds | image `docker.io/library/python:3.13-slim`; 120 s, 2048 MB, 1 CPU core, 200 pids — under Docker, or Podman when Docker cannot run the sandbox. The container's CPU control is a RATE (`--cpus 1`), so `host_cpu_s` (30 CPU-s) is a budget the weak fallback enforces instead, and on Unix only | `sandbox_image`, `shell_timeout_s`, `shell_memory_mb`, `host_cpu_s`, `sandbox_max_pids` |
| `max_read_chars` / `max_tool_output_chars` | 50,000 / 50,000 | The most text one file read gives the model, and one result of any other tool |
| `tool_compute_memory_mb` | 2048 | Memory for each maths-tool subprocess |
| Background sessions | 3600 s cap; 4 live; 10 consecutive wakes; first 10,000 + last 190,000 characters of output kept, in memory only | `shell_session_timeout_cap_s`, `shell_session_max_live`, `shell_session_max_consecutive_wakes`, `shell_session_output_head_chars`, `shell_session_output_tail_chars` |
| `tools` | see file | One word for each tool: `disabled`, `ask` or `allowed`. The tools that run a shell command take only `disabled` or `allowed`, because `shell_approval_mode` decides when they ask |
| `host_commands` / `host_fallback` | `disabled` / `false` | Commands on your own shell: `ask` lets the agent request them, `allowed` also skips ordinary approvals, even under `always`. The fallback is for a command that names no backend while no container runtime answers |
| `host_inherit_environment` / `host_no_limits` | `false` / `false` | Give those commands your environment and PATH; run them without the Unix resource limits |
| `wsl_commands` / `wsl_distro` | `disabled` / `''` | Let the agent ask for a command to run in WSL, and which distribution. `allowed` also skips ordinary WSL prompts under `tiered`, `classified` and `contained`. WSL is not a sandbox — see below |
| `sandbox_no_new_privileges` / `sandbox_drop_capabilities` / `sandbox_run_as_user` / `sandbox_read_only_root` | `true` / `false` / `false` / `false` | The container's own flags: no setuid privilege gain, no capabilities, run as you (Docker `--user`, `1000:1000` on Windows; Podman `--userns=keep-id`), and a read-only image with a writable /tmp. Only the first ships on; each of the others was measured to break an ordinary workflow. Authority keys; the first is on the badge while off |
| `sandbox_drop_mknod_setfcap` / `shell_min_free_disk_mb` / `shell_max_disk_growth_mb` / `shell_max_file_mb` | `true` / `1024` / `0` / `0` | ROADMAP_v3 §140: no device nodes or file capabilities from root in the container; stop a command once a disk it writes to has less than this many MB free (or 1% of its inodes); stop one that has used more than this many MB of a disk; no file a command writes larger than this many MB. `0` turns a bound off. Authority keys; the first two are on the badge while off |
| `sandbox_pass_proxy` | `false` | Under Podman, give a sandbox command with network access this computer's proxy settings (`HTTP_PROXY`, `HTTPS_PROXY`, `FTP_PROXY`, `NO_PROXY`). Turn it on if networked commands fail behind a proxy; the command and the agent can then read them, a user name and password included. Docker passes none by itself, and its own `proxies` setting names one for its containers. An authority key, on the badge while on; `/config` warns when it is turned on and does not ask |
| `allow_git_writes` | `false` | Let the agent write the workspace's `.git`: the container mounts it read-write and `write`/`edit` may change it. Off, git's hooks and configuration cannot be planted from inside the sandbox. On the badge while on |
| `ssh_commands` / `ssh_binary` | `disabled` / `''` | Let the agent ask for a command to run on the active SSH target, which you save and pick with `/ssh` -- see [SSH targets](#ssh-targets). Nothing runs there unasked, and the target's host key is pinned. `ssh_commands` takes `disabled` or `ask`. `ssh_binary` picks the `ssh` program (empty: the operating system's own) |
| `redact_tool_outputs` | `true` | Master switch for output redaction. Never affects input refusals, the depth-cap bound, or the log formatter's own guard |
| `tool_compute_timeout_s` | 20 | Wall clock per maths-tool subprocess |
| `research_max_granted_calls` | 150 | Pre-granted calls per research run before it must ask again |
| `approval_wait_s` | 600 | Attended prompt deadline; expiry denies that call while the run continues |
| `research_review` | `false` | Shipped default for the post-pipeline review |
| `default_provider`, `max_token_budget`, `research_approval_mode`, `confidence_*`, `source_*`, `theme`, `animations`, `show_thinking`, `todo_position` | see file | The harness-wide value of a setting that `settings.json` can override for one project |
| `max_review_findings` / `max_review_refinements` | 25 / 3 | Consent-fatigue caps on the review stage |
| `research_revision_rounds` / `research_format_retries` | 2 / 2 | Revise/re-validate rounds per claim; corrective attempts per malformed pass payload, or per empty Pass 1 or Final synthesis |
| `research_claims_per_call` | 20 | Claims Passes 3a, 3b, 4, 6a and 6b ask about in one call; more are batched by first entity, and a batch the output ceiling cuts is asked again in halves, once. 0 is one call per pass |
| `max_steps` | 250 | Step ceiling for a turn or pass absent an agent's own `max_steps` |
| `subagent_max_depth` | 2 | `spawn_subagent` nesting limit |
| `subagent_max_parallel` | 3 | How many subagents of one model response run at once; 1 makes them sequential again |
| `pin_max_trigger_fraction` | 0.5 | Largest share of the trigger one pin may protect |
| `compaction_trigger_fraction` | 0.90 | Share of the context window a thread may fill before it folds. Applied to the HEADROOM, which is clamped by the two keys below — so it is exact at 160k and up, and a floor beneath that |
| `compaction_min_headroom_tokens` / `compaction_max_headroom_fraction` | 16,000 / 0.25 | Floor and cap on the room left between the trigger and the window. Nothing recovers from a prompt that overflows the window, and one capped read is 12,500 tokens, so a 64k model keeps 16,000 rather than the 6,553 a bare share leaves |
| `max_injected_memories` / `max_injected_refs` / `max_todo_items` | 50 / 3 / 50 | Prompt-injection caps; refs and todos refuse past the cap rather than trimming silently |
| `summary_target_chars` | 2000 | Size cap on whole-thread summaries injected via `/ref` |
| `max_catalog_text_chars` | 300 | Cap on an agent/skill `name` + `description` entering system prompts |
| `init_read_chars` / `init_max_steps` | 20,000 / 12 | `/init` per-read volume; step-ceiling fallback (the initializer agent's own frontmatter sets 12, which wins) |
| `init_max_hub_chars` / `init_diff_shown_lines` | 1,000,000 / 2,000 | Largest existing `AGENTS.md` `/init` revises (above it, it stops before any model call); most diff lines it prints before asking |
| `plugins_enabled` / `plugin_marketplace` | `true` / `YahyaHammad/Venastine-Research-Harness` | Whether installed plugins load (a hosted deployment loads none), and the GitHub repository whose `plugins/` folder `/plugin` reads. Each plugin's own settings are not here: `/plugin config` |
| `plugin_tool_isolation` | `container` | Where plugins' tools and MCP servers run: `container` (a plugin's own, the shell's image and limits; needs Docker or Podman) or `process` (Landlock and seccomp on Linux, nothing elsewhere) |
| `shutdown_wait_s` | 10 | Shared wall clock for MCP shutdown, never exceeded; stragglers are named in a WARNING |

#### Environment variables

| Variable | Default | Controls |
|---|---|---|
| `AGENT_MODEL` | `claude-sonnet-5` | Built-in default model (`default_model` in `config.yaml`) — still loses to settings.json and `--model` |
| `AGENT_PROVIDERS_FILE` | unset: the encrypted store | A plaintext `providers.json` to use instead of the encrypted store — a deployment's or CI's route |
| `AGENT_SECRETS_FILE` | `~/.config/venastine/secrets.json` | The encrypted store for the shell backends' secrets and plugins' keys |
| `AGENT_SSH_TARGETS_FILE` | `~/.config/venastine/ssh_targets.json` | The SSH backend's saved targets |
| `AGENT_ENV_FILE` | the nearest `.env`, from the directory you launched in upward | The tool-key file (`.env`). Provider keys never come from it, and neither does any `AGENT_` or `VENASTINE_` name |
| `APP_DB_PATH` | `app.db` | SQLite database path |
| `AGENT_OUTPUT_DIR` | `./output` | Research artifacts root |
| `AGENT_WORKSPACE` | `.` (the launch directory) | File-tools and sandbox workspace root. **When you set it, it is also the project**: workspace trust, `.venastine/`, `/init`'s destination, `output/` and project-scoped memories all follow it rather than the directory you launched from. Unset, the project is the launch directory — and launching from the harness's own install tree is refused (exit 2), because that would make the harness its own project. The `workspace_dir` key in `config.yaml` sets the workspace but **not** the project on its own -- the rule is the presence of this variable, never its value -- so the file's way of saying it is the `workspace_is_project` key beside it |
| `AGENT_SHELL` | auto-detect | Host shell binary for the `shell` tool |
| `AGENT_SANDBOX_IMAGE` | `docker.io/library/python:3.13-slim` | Sandbox container image, under Docker or Podman |
| `AGENT_LOG_LEVEL` | `INFO` | Log verbosity — name or numeric level |
| `AGENT_LOG_FILE` | `logs/app.log` | Rotating log location |
| `VENASTINE_REDACT_OFF` | unset | Truthy value disables tool-output pattern redaction for one run. The environment can only ever weaken redaction, never restore it past the constant — and input refusals, the depth-cap bound and the log formatter's guard stay on regardless |
| `VENASTINE_MCP_ACK_FULL` | unset | `=1` appends the raw mcp.json entry to a server's acknowledgement prompt |

#### Provider entries

The encrypted store and a `providers.json` hold the same fields; in the store only `API_KEY` is encrypted. In the TUI, `/providers` edits them without a restart (ROADMAP_v3 §125): `API_URL` on an OpenAI-compatible entry, the key, and the three flags after `is_v1_compatible`, which it shows by what it asks rather than as a box. `providers.json.example` carries every field below on every entry where it has an effect, at the value the field means when it is left out, so an entry can be copied from any of them.

| Field | Meaning |
|---|---|
| `API_URL` | Endpoint base URL; empty for ANTHROPIC and GOOGLE, which use their SDKs' defaults. For an OpenAI-compatible server it is the address the harness adds `/chat/completions` and `/models` to, so it usually ends in `/v1`: a local Ollama is `http://localhost:11434/v1`. Without the `/v1` the server answers `404 page not found`, and the harness's error says it is the address, not the model |
| `API_KEY` | The credential, stored directly. A local OpenAI-compatible server that needs none can leave it empty: the harness sends a placeholder, because the openai SDK will not build a client with an empty key |
| `is_v1_compatible` | `true` routes the provider through the OpenAI-compatible translation |
| `supports_stream_usage` | Promises streamed responses carry token usage. If a stream then ends with none, the harness **raises** rather than accounting zero tokens — a silent zero would disable the budget stop condition while looking healthy. Endpoints that don't return streaming usage ship with `false` |
| `echoes_reasoning` | Opt in to sending this provider's own reasoning back on the next request (§44). Read on OpenAI-compatible entries only, so the example sets it `false` on each of those and leaves it off ANTHROPIC and GOOGLE. Off everywhere by default: there is no standard for it the way there is for receiving reasoning. One provider may refuse `reasoning_content` on input, another may ignore it, and another may refuse a tool call that comes back without it, with a 400 that names the field. If you see that one, turn this on: the error says where. Anthropic needs no flag; its thinking blocks are signed and are echoed to the model that produced them automatically |
| `accepts_images` | Opt in to delivering images that `view_image` attaches (ROADMAP_v3 §81). It must be JSON `true`; a quoted `"true"` does not count. It needs setting per endpoint because whether a request with an image succeeds depends on the endpoint and often the model, and sending one to a model without vision fails the request. The example sets it `true` for ANTHROPIC and GOOGLE, the two providers where every chat model accepts images, and `false` on every other entry. For an OpenAI-compatible endpoint serving a vision model, add it yourself; the image then travels in a harness message after the tool results, because that API's tool messages carry text only. On GOOGLE the image travels the same way, after the function responses, and a GIF becomes a note there rather than an image. A provider without the flag gets a note saying the image was not sent, and `view_image` is not offered to it at all |

`mcp.json` entries are tabulated under [MCP servers](#mcp-servers).

---

## Status

[docs/STATUS.md](./docs/STATUS.md) says which roadmap sections are built and which are left, which
`TECHNICAL_DEBT.md` items are open, and where the code audits stand. The test suite holds that page
to the roadmaps and the debt register, so it cannot fall behind them unnoticed.

Run the test suite with `pytest` — 17947 tests, fully offline, no API keys needed. Since batch 243 the suite holds itself to that: a test that asks DNS for a name, or writes into your home folder, fails by name, and every test process runs with HOME pointing at a throwaway folder of its own. The suite's own packages are `requirements-test.txt`, separate from `requirements.txt` since batch 136: they used to be in the shipped dependency list, so installing the harness also installed a test runner. It runs in parallel by default (`pytest-xdist`, 70% of your cores): **1:26 on a 16-core machine, against 9:06 single-process.** `pytest -n0` forces the old serial run, which is what you want under a debugger or when something is parsing the output. Seventeen further tests are marked `integration` and excluded by default. Six spawn a real stdio MCP server, one runs an external program through the host fallback shell, one builds the hosted bundle's Docker image, three run the installers' uv path against a real uv, three run the pinned Zotero server against a stand-in for Zotero. The last three run a plugin's tool, a plugin's MCP server and the marketplace's checks of a plugin in a real container (`pytest -m integration`).

## Documentation

This file is the user-facing one. The [wiki](https://github.com/YahyaHammad/Venastine-Research-Harness/wiki) arranges it by task: installation, getting started, what each tool may do and when it asks, the shell and its sandbox, writing agents and skills, MCP servers, and an FAQ. It lives outside the repository, so no test checks it: each page names the release it was checked against, and where a page and this file disagree, this file is the reference.

For using it:

- **[STUDIES.md](./docs/STUDIES.md)** — running a study: your own questions, each answered by the pipeline and by one agent on the same budget, graded blind.
- **[ASKING.md](./docs/ASKING.md)** — how to ask it a research question: what it is good at, what a question that works well names, a worked example, and choosing a model, effort and context window.
- **[ZOTERO.md](./docs/ZOTERO.md)** — reading the papers in your own Zotero library, in chat and in a research run.

For working on the code:

- **[AGENTS.md](./AGENTS.md)** — the agent-context file, and the place to start. `CLAUDE.md` and `QWEN.md` are pointers to it so a tool looking for a particular filename finds one without the guidance being duplicated.
- **[ARCHITECTURE.md](./docs/ARCHITECTURE.md)** — file-by-file contracts, what belongs where, and the known gotchas. Read before changing anything non-trivial, especially around persistence (`database.py` / `storage.py` / `core/memory.py` are three distinct and easily confused responsibilities).
- **[PLUGINS.md](./docs/PLUGINS.md)** — using plugins, and the format and guide for writing one.
- **[ROADMAP.md](./docs/ROADMAP.md)**, **[ROADMAP_v2.md](./docs/ROADMAP_v2.md)**, **[ROADMAP_v3.md](./docs/ROADMAP_v3.md)** and **[ROADMAP_v4.md](./docs/ROADMAP_v4.md)** — implementation specs plus the locked Design Decisions Record that most of the reasoning above traces back to. Section numbers run on across the four: v3 opens at §49 and v4 at §151.
- **[docs/devlog/](./docs/devlog/)** — why each change was made and what was rejected, one file per pull request in the folder of whoever opened it. **[DEVLOG.md](./docs/DEVLOG.md)** is the same record up to pull request #394.

### Contributing and policies

- **[CONTRIBUTING.md](./docs/CONTRIBUTING.md)** — inbound license (Apache-2.0 + DCO), the setup and test loop, the issue and PR format, and a table of which document to update for what.
- **[SECURITY.md](./docs/SECURITY.md)** — how to report a vulnerability privately, what is in and out of scope, and the coordinated-disclosure timeline. **Do not open a public issue for one.**
- **[PRIVACY.md](./docs/PRIVACY.md)** — what is stored locally, what leaves your machine, and how to delete it. No telemetry.
- **[CODE_OF_CONDUCT.md](./docs/CODE_OF_CONDUCT.md)** — Contributor Covenant 3.0 (CC BY-SA 4.0), and the private channel for reporting a violation.
- **[THIRD_PARTY_NOTICES.md](./docs/THIRD_PARTY_NOTICES.md)** — the dependency license assessment: every declared direct dependency, its license, and its Apache-2.0 compatibility.

## Citing

If you use Venastine Research Harness in your research, please cite it with the metadata in
[CITATION.cff](./CITATION.cff). GitHub turns that file into the **Cite this repository** link in
the repository's sidebar, which gives the citation in APA and BibTeX to copy.

## License

Apache-2.0 — see [LICENSE](./LICENSE) and [NOTICE](./NOTICE). Copyright 2026 Yahya Hammad.
The one exception is the code of conduct, adapted from the Contributor Covenant 3.0 and so
licensed under CC BY-SA 4.0. The first 23 commits (2026-07-09 to 07-29) were published under MIT
by the same author before the switch to Apache-2.0; THIRD_PARTY_NOTICES records that history.

No third-party source code is bundled here; dependencies are resolved from PyPI at install time
under their own licenses. [THIRD_PARTY_NOTICES.md](./docs/THIRD_PARTY_NOTICES.md) records the
assessment of each one, and of the third-party text the repository reproduces.
