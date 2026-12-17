# Architecture Reference — Venastine Research Harness

**Purpose of this document:** this is a complete technical account of what has been built, why it's shaped the way it is, and — critically — exactly what belongs in each file and what does not. It exists so a different agent (human or AI) can pick this project up cold, make changes confidently, and not accidentally re-scatter logic across files the way earlier drafts did (memory/storage/database responsibilities got interchanged before this was written).

Companion document: **ROADMAP.md** covers everything NOT yet built, with full implementation specs. This document covers only what already exists.

---

## 1. What this project is

A custom, from-scratch agentic harness (not built on LangChain or similar frameworks — see the design rationale below) supporting two modes:

1. **Regular conversation** — a standard tool-using chat loop, one continuous thread, persisted.
2. **Deep research pipeline** — a ten-pass, self-critiquing pipeline that generates an answer, extracts and independently classifies its claims, source-grounds and critiques them, audits hidden assumptions, deterministically tiers confidence, and selectively revises only what's flagged — optimized to minimize LLM call count via batching, not per-claim round trips.

Both modes share the same underlying call-and-tool-dispatch loop (`core/loop.py`), the same multi-provider client (`core/client.py`), and the same tool registry (`tools/registry.py`). Nothing about the pipeline is a separate codebase bolted on — it's the same primitives, configured differently.

## 2. Design principles that explain most of the file boundaries

These recur throughout the codebase. When you're unsure which file something belongs in, check against these first:

- **Mechanism vs. policy.** `config.yaml` holds values and `config.py` publishes them; `security/permissions.py` holds the logic that decides things based on those values. `tools/registry.py` holds dispatch mechanics; it never defines policy itself.
- **One file, one clearly-named job.** If a file's job needs "and" to describe it, it's probably two files.
- **Deterministic code over LLM calls, wherever a check is actually mechanical.** Pass 5 (confidence scoring) makes zero LLM calls. Thresholds, retry counts, and dedup logic are Python, never prompts.
- **Translate at the boundary, once.** Provider-specific formats (Anthropic vs. OpenAI message/tool shapes) are translated in exactly one place — `core/client.py` — never scattered across callers.
- **Passes distill, they don't share raw history.** Each research pass gets its own fresh conversation thread and produces a compact structured result; the NEXT pass is seeded with that distillation, not the previous pass's full transcript. This keeps context lean and keeps each pass's concerns from leaking into another's.
- **Persistence is layered, not merged.** "How do I connect to a database" (`database.py`), "what's the schema and how do I read/write rows" (`storage.py`), and "what does the agent loop actually hold in memory this turn" (`core/memory.py`) are three different concerns in three different files. This is the exact boundary that got confused before — see §4.4–4.6 below for the precise contract of each.

## 3. Full directory structure

```
Venastine Research Harness/
├── main.py                        # interactive CLI entry point (ROADMAP §1)
├── cli_commands.py                # ROADMAP_v3 §89 (A84, #8): the CLI's slash commands
├── install.sh                     # Bash bootstrap, locates Python 3.11+ and downloads the shared installer before executing it
├── install.ps1                    # PowerShell bootstrap, same helper and configuration, works with irm | iex; batch 241: the same uv question last (UV6)
├── config.yaml                     # ALL tunable settings -- the values themselves, with a short note on what each DOES. Harness tier, ONE location, no env override (that absence is a security property -- see CONFIG_ARCHITECTURE.md)
├── config_schema.py                # the pydantic schema for config.yaml, the env-override table, the loader, and HARNESS_AUTHORITY_KEYS. Imports the stdlib, ruamel.yaml and pydantic and NOTHING first-party, so config.py stays one hop…
├── config_edit.py                  # /config's catalogue: what each key takes, what outranks it, the comment-preserving writer, and RestartRequest. Outside tui/ because the TUI is a shell, not a feature home
├── config_update.py                # keeps an edited config.yaml across an npm update: a three-way merge of the user's file against the pristine copy kept in ~/.config/venastine/config-state, run by bin/venastine.mjs before main.py. npm…
├── config.py                       # the same values as module attributes, for the 30 modules that read them. A shim: reads config.yaml once at import, binds plain mutable globals, rebuilds the ToolPermissions/ToolApprovals dataclasses
├── CONFIG_ARCHITECTURE.md          # why every value is what it is -- config.py's 788 lines of rationale, carried over verbatim and keyed by config.yaml's names
├── credentials.py                 # LLM PROVIDER keys -- NOT misc tool keys. Since ROADMAP_v3 §124 the encrypted store unless AGENT_PROVIDERS_FILE names a plaintext file (using_store)
├── provider_store.py              # ROADMAP_v3 §124 (KS1, KS2, KS6): providers.db, one per user
├── ssh_targets.py                 # ROADMAP_v3 §149 (ST2, ST3, ST6-ST9, ST12-ST15, ST18, ST22, ST23, ST29-ST32): the SSH backend's saved targets in ~/.config/venastine/ssh_targets.json (or the file AGENT_SSH_TARGETS_FILE names)
├── env_secrets.py                 # misc TOOL keys (.env) -- NOT LLM provider keys
├── database.py                    # the DB engine + table creation -- owns the CONNECTION only
├── storage.py                     # thread/message schema + CRUD -- owns PERSISTENCE only. §47 adds the lineage columns (parent_thread_id, parent_call_id, agent_name) and `child_threads()`, the one query that walks the edge
├── json_store.py                  # the atomic-write + versioned-read mechanics the four user-tier JSON stores (trust, MCP, model windows, UI prefs) each had a copy of
├── logging_setup.py                # logging config -- see ROADMAP.md §2, DEVLOG.md §2
├── providers.json.example            # tracked template -- LLM provider credentials structure (empty keys)
├── providers.json                   # gitignored runtime file -- written by credentials.py, NOT tracked
├── .env / .env.example            # misc tool API keys, written by env_secrets.py's convention; OPENALEX_API_KEY is the one read today (ROADMAP_v3 §107, OA1)
├── .gitignore                     # protects .env, providers.json, *.db, *.log, logs/ and build residue (*.egg-info/, build/, dist/) from being committed
├── .github/workflows/tests.yml     # audit #11 -- pytest on push and PR (3.11, providers.json from the example)
├── requirements.txt                # THE dependency list -- pyproject reads it, nothing duplicates it
├── pyproject.toml                  # audit #144 -- metadata ONLY (requires-python >=3.11, optional extras). `dynamic = ["dependencies"]` reads requirements.txt; packages=[] / py-modules=[] because the project runs from a checkout
├── conftest.py                     # ROOT -- test bootstrap, import-time SDK stubs, and since batch 243 a throwaway HOME per test process, and since batch 257 a truecolour terminal (TEXTUAL_COLOR_SYSTEM)
├── pytest.ini                      # testpaths=tests, --strict-markers
├── AGENTS.md                       # THE agent-context file -- locked decisions, invariants, the canonical bug story. Read it before any non-trivial change
├── CITATION.cff                    # how to cite the project, in Citation File Format 1.2.0
├── llms.txt                        # the llmstxt.org index for language models and answer engines
├── CLAUDE.md / QWEN.md             # pointers to AGENTS.md, so a harness that auto-loads one of those names finds the context instead of a second copy of it
│
├── docs/                           # the reference record and the policy documents, moved out of the root
│   ├── ARCHITECTURE.md             # this file -- file-by-file contracts ("what belongs here / what does NOT"), and the known gotchas (§11)
│   ├── ROADMAP.md                  # §1-§12, all built -- specs plus the locked Design Decisions Record
│   ├── ROADMAP_v2.md               # §13-§48, all built -- the same, continued. Append-only: never edit a built section's decision record, add a § or a DEVLOG deviation entry instead
│   ├── ROADMAP_v3.md               # §49 onward -- the same record, a third file by owner decision SS21; numbering continues so a § means one section across all three
│   ├── DEVLOG.md                   # implementation notes for built ROADMAP sections -- see §0
│   ├── TECHNICAL_DEBT.md           # open debt items from reviews, with what was fixed and what was left by design
│   ├── REVIEW_MARATHON.md          # the pre-merge review marathon -- 19 independent scopes over every production module, the finding format, and the read-only rules of engagement
│   ├── CONTRIBUTING.md             # inbound licence (Apache-2.0 + DCO), the contributor workflow, and the "what lives where" table the PR template points at
│   ├── SECURITY.md                 # private vulnerability reporting, scope, and the coordinated-disclosure timeline
│   ├── CODE_OF_CONDUCT.md          # Contributor Covenant 3.0, CC BY-SA 4.0, not Apache-2.0
│   ├── PRIVACY.md                  # what is stored locally vs. what leaves the machine, and how to delete it
│   ├── THIRD_PARTY_NOTICES.md      # the dependency licence assessment. SHIPS in the npm tarball, so package.json's `files` and scripts/prepublish-check.mjs's REQUIRED both name it by its docs/ path
│   └── assets/
│       ├── Venastine_Research_Harness_Cover.png       # the cover, 1280x640; the Space's README names its address on `main` as its `thumbnail`
│       ├── Venastine_Research_Harness_Cover.html      # the page the cover is rendered from, by a headless Chromium; says how, and that its terminal is a sample run
│       ├── Venastine_Research_Harness_Demo_Photo.png  # README.md's screenshot, below the title, the one-sentence definition and the badges since batch 245; its only reference
│       └── research-mode-birds-eye.mermaid           # the research pipeline as a diagram; referenced by no code
│
├── bin/                            # the npm channel's entry point. The package ships as a FOLDER OF SOURCE -- no bundle, no binary
│   ├── venastine.py                # GitHub installation launcher; stdlib only, uses the provisioned venv, preserves argv/cwd/stdio, shares the npm state rules, delegates settings history to config_update.py
│   └── venastine.mjs               # the only thing npm can execute: find a Python >=3.11, make sure the dependencies exist, spawn <root>/main.py with the user's argv, cwd and stdio
│
├── deploy/                         # ROADMAP_v3 §79: the hosted demo. NOT shipped by npm or pip -- package.json's `files` leaves it out, and scripts/build_demo_bundle.py adds it to a Space's or Studio's bundle
│   └── hosted/
│       ├── app.py                  # the entry a Space or Studio runs: Gradio's gr.Server with the bridge's routes on it and the one no-op @spaces.GPU function ZeroGPU will not start without (HD2)
│       ├── web.py                  # the Starlette routes (HD1, HD8): the landing page, /terminal (a one-time ticket), /ws/{ticket} (a same-origin Origin required), /download/{key}, /healthz, and /oauth/modelscope/callback and…
│       ├── supervisor.py           # one `main.py --tui` per tab over Textual's web-driver framing (HD1, HD3), its environment built from an allowlist and never copied: limits, idle and lifetime timeouts, the process group killed on stop, the directory deleted
│       ├── session_env.py          # the sessions' own environment (HD2): built by uv from the bundle's hash-locked session.lock
│       ├── sign_in.py              # HD13: ModelScope's OAuth on either site -- one SITE each for modelscope.ai and modelscope.cn since each its own endpoints, app id, secret and callback, and `offered()` builds each one a deployment has the pieces for
│       ├── single_user.py          # HD7: honoured only while the app's own public URL does not answer an anonymous request, rechecked every minute, allowing only 401/403/404 access denials without the public marker
│       ├── isolation_report.py     # what the container lets a process do -- uid, capabilities, Landlock's ABI, seccomp, the folder modes on the way to the session interpreter
│       ├── requirements.txt        # the BRIDGE's packages: textual-serve (its browser assets only), uv and websockets
│       ├── browser-NOTICES.txt     # full browser component licenses, prepended to the reviewed JS and served at /venastine-static/NOTICE.txt
│       └── landing.html, terminal.html, notice.html, sign_in.html  # the pages; every value HTML-escaped on the way in
│
├── scripts/
│   ├── install.py                  # resolve a GitHub ref, validate/extract its archive, provision a venv, swap managed source with recovery copies, and install a user command
│   ├── version.py                  # the npm-to-Python version mapping, paired edits, branch identity/counter helpers, and refusal to allocate a reachable historical version; policy is AGENTS.md
│   └── bandit-count-check.py  # The half `-b` does not check: bandit suppresses by (file, test id, MESSAGE), not by call site, so a second subprocess call in a file already carrying a baselined B603 is silent
│   └── build_demo_bundle.py        # ROADMAP_v3 §79 (HD9): what a Space or Studio runs, built from the npm `files` allowlist plus deploy/ -- never a git mirror
│   └── bump_copyright_year.py      # ROADMAP_v3 §80: the copyright year in LICENSE and NOTICE, kept current by copyright-year.yml
│   └── deploy_demo.py              # ROADMAP_v3 §79 slice 7 (HD9, amended in batch 169): sends a bundle to the demo
│   └── deploy_gate.py              # ROADMAP_v3 §79 slice 7 (HD9, amended in batch 169): whether a commit may deploy, from GitHub's record of it
│   └── live-ssh-setup.sh           # #234: makes a CI runner a throwaway SSH host
│   └── release_after_merge.py      # ROADMAP_v3 §91 (A86-A90): what release.yml releases after a merge
│   └── change_ledger.py            # ROADMAP_v4 §154 (CL1-CL5, branch `claude/change-ledger`): `check` validates every `docs/changes/<slug>.jsonl`
│   └── prepublish-check.mjs        # package.json's `prepublishOnly` gate, so a non-zero exit aborts the publish
│
├── tests/                          # 14608 tests, all offline, parallel by default since batch 109 and one group per CLASS since batch 114: ~1:26 on 16 cores against ~9:06 serial -- see ROADMAP.md §4, DEVLOG.md §4
│   ├── test_suite_isolation.py     # 23 tests -- the root conftest's throwaway home in force…
│   ├── test_json_store.py          # 9 tests -- `read_regular_text` refuses a FIFO without blocking and a link to /dev/zero without reading it, each in a child capped at 1 GiB and 20 s so a regression fails instead of hanging, plus every reader of cloned content end to end (#214)
│   ├── test_installers.py          # 62 tests -- install.sh, install.ps1 and the shared installer: ref resolution, archive checks, the runtime build (uv when present), one launch at a time, and the command put on PATH
│   ├── test_change_ledger.py       # 50 tests -- ROADMAP_v4 §154 (CL1-CL5): the repository's own `docs/changes/` ledger valid, every schema rule refusing with the file and line…
│   ├── test_versioning.py          # 16 tests -- canonical npm/PEP-440 mapping, paired edits, branch restrictions, historical non-reuse, and compact stacked-branch identities
│   ├── conftest.py                 # fixtures: make_model_response, make_stream_from_response, make_stream_sequence, FakeStorage, ...
│   ├── BREAKING_CHANGES.md         # what-breaks-it / symptom / fix per area
│   ├── test_cli_commands.py        # 91 tests -- ROADMAP_v3 §89, A84, #8 and register item 45: the CLI's slash commands
│   ├── test_command_catalog.py     # 24 tests -- ROADMAP_v3 §89, A84: the census -- each shell binds exactly what core/commands.py declares for it and shows each command as declared
│   ├── test_cli_live_turn.py       # 21 tests -- ROADMAP_v3 §86, A81: a real two-step turn through the real loop prints the lines the replay of its thread prints (#225), a step prints when it finishes so a retried attempt prints nothing, the answer comes from the response, a notice prints once
│   ├── test_cli.py                 # 248 tests -- main.py's CLI: argument parsing and its census, startup lines, the one stdin reader and its handover to the TUI, and every response-channel kind rendered
│   ├── test_fetch_url.py           # 31 tests -- audit #120/#58: fetch_url's whole surface, which no test had ever executed. #53/#54's per-hop policy check, twice: once on the fake httpx and once on REAL httpx through a MockTransport
│   ├── test_e2e.py                 # 5 tests -- e2e chat (multi-turn + tool use), research mode, error handling ×3
│   ├── test_logging_setup.py       # 74 tests -- a bad AGENT_LOG_LEVEL warns and runs at INFO, as a bad log path does, while a bad level handed in by code still raises (#212)
│   ├── test_credentials.py         # 29 tests -- credentials.py: provider keys only, refused when empty or unnamed before any client exists
│   ├── test_provider_entry_messages.py # 24 tests -- what the harness prints about provider entries names the encrypted store and its path with no file named, and the file AGENT_PROVIDERS_FILE names otherwise (`keys.json` here, so a spelled-out providers.json cannot pass)
│   ├── test_output_writer.py       # 27 tests -- ROADMAP §12 artifact file layout, contents, None guard, tier counts
│   ├── test_artifact_links.py      # 29 tests -- ROADMAP_v3 §129 (AW1-AW4): a hard link planted at report.md, trace.md, 00_plan.md, claim_graph.html, the chart, sources/index.json or a source's text is replaced and its file keeps its bytes, and a symbolic link too (skipped where none can be made)
│   ├── test_paging.py              # 122 tests -- ROADMAP_v3 §51 (PG1-PG9): paging for the three network tools
│   ├── test_pass_examples.py       # 88 tests -- ROADMAP_v4 §170 (PX1-PX5): a file for every JSON pass and no other, each example accepted by its pass's validator, made up and example.org only with no tool call, added only for a model whose profile says elaborated, the critic by its own profile
│   ├── test_redact_before_cut.py   # 180 tests -- ROADMAP_v3 §52 (RB1-RB4): `fetch_url` redacts the whole body before it is cut into pages, so a credential straddling character 5,000 is replaced while it is still one string
│   ├── test_net_common.py          # 28 tests -- ROADMAP_v3 §52 (RB5-RB6): the TTL cache the three network tools share, which had no direct tests at all before this
│   ├── test_robots_txt.py          # 47 tests -- batch 315 (ROADMAP_v3 §136) adds that a research run's settings record `respect_robots_txt` and a comparison refuses two runs that differ in it
│   ├── test_privacy_recipients.py  # 8 tests -- ROADMAP_v3 §136 (RT3-RT4): PRIVACY.md names the command for every model role in core/pipeline_models.ROLES, the ensemble roster, the decision model and routers, and the critic's passes as the orchestrator calls them
│   ├── test_propose_skill.py       # 96 tests -- ROADMAP_v4 §156 (SC1-SC8): gated like remember, never granted, hidden headless and off by default
│   ├── test_host_pacing.py         # 34 tests -- ROADMAP_v3 §107 (OA2): a turn spaces starts from the last START and is not held while the request runs
│   ├── test_request_pacing.py      # 17 tests -- ROADMAP_v3 §135 (AP1-AP4): the first request waits for nothing and the next for the rest of the interval, counted from the end of the last
│   ├── test_page_text.py           # 87 tests -- ROADMAP_v3 §92 (PT1-PT10): the extractor's rules (the region, twenty kinds of furniture dropped and three near-misses kept, structure, link markers and their filter, malformed HTML), fetch_url end to…
│   ├── test_network_limit.py       # 70 tests -- ROADMAP_v3 §53 (IO1-IO15): a rolling bound on what the harness pulls and pushes
│   ├── test_project_path_guard.py  # 20 tests -- TECHNICAL_DEBT 26: the harness's own install tree may not be the PROJECT. Naming it was already refused
│   ├── test_process_memos.py       # 8 tests -- #233: every module-level memo in production is reset by an autouse fixture or exempted with a reason, read off the source in both of test_probe_isolation's shapes and checked in both directions
│   ├── test_probe_isolation.py     # 22 tests -- TECHNICAL_DEBT 27: the three live subprocess probes in `security/sandbox.py` are memoised per process, so the first test to reach one decided the answer for the ~5,900 after it and the suite's result depended on whether a daemon was running
│   ├── test_source_read_once.py    # 76 tests -- ROADMAP_v3 §106 (SO1-SO3, SO5-SO7): a research fetch hands the corpus its whole text and a quote from a page never read is verified
│   ├── test_source_corpus.py       # 41 tests -- ROADMAP_v2 §45 SQ2: URL identity (every arXiv spelling, the pre-2007 slashed id), ingest from the three network tools' REAL result shapes, longest-text-wins…
│   ├── test_source_scoring.py      # 87 tests -- ROADMAP_v2 §45 SQ4: domain classification at its BOUNDARIES (evilgov.com is not a government, example.ac is not a university, gov.uk is derived not listed), markup stripping, the bounded authority…
│   ├── test_scholar.py             # 135 tests -- the scholarly search tool's status rules, driven through the real `_http_get` with real httpx responses, and malformed records read as absent signals
│   ├── test_pipeline_models.py     # 32 tests -- ROADMAP_v2 §45 SQ7: the user-tier store for the critic and embedder roles, the store-outranks-config.yaml precedence and why it inverts model_windows, RM4's two-records-one-file rule, the half-record…
│   ├── test_submodel.py            # 24 tests -- ROADMAP_v3 §57, SM5-SM11: the `subagent` role remembered with no config tier and without dropping the critic
│   ├── test_embeddings.py          # 22 tests -- batch 219 adds the fourth unusable response, a component that is not a finite number (#218)
│   ├── test_annotated_draft.py     # 64 tests -- the annotated Pass 1 draft (ROADMAP_v3 §110, AD1/AD2): each claim placed in the text, and the unplaced claims stated once
│   ├── test_wanted_sources.py      # 253 tests -- ROADMAP_v3 §113 (WT1-WT10): the record of failed fetches, wanted sources and `--scout`
│   ├── test_thin_evidence.py       # 42 tests -- ROADMAP_v3 §105: the measured 0.45 claim stays LOW after D2 and its breakdown still recomputes its tier, each deduction read off the breakdown with the weights that scored it, the reason…
│   ├── test_transcript_place_and_selection.py # 40 tests -- ROADMAP_v3 §103, SV1-SV4: a reader who scrolled up stays there through every writer, one row up counts, a scroll between a write and its queued scroll wins, a shorter pane stays at its end, a submit…
│   ├── test_watching_a_pass.py     # 70 tests -- ROADMAP_v3 §108, PW1-PW4, PW6, PW7: the measured defect (a pass that streamed 40,000 characters of thinking and 3,000 of text announced 2,000, and its view read its task alone) is gone
│   ├── test_workspace_evidence.py  # 82 tests -- ROADMAP_v3 §139: a claim citing a workspace file
│   ├── test_run_variance.py        # 22 tests -- §115 ME1: settings comparison, embedding consent, overlap and rare claims
│   ├── test_question_guide.py      # 68 tests -- ROADMAP_v3 §116 (QA1, QA2, QA4): /research --help prints the guide and starts no run, the guide held to the code and the config, the model table one row per run setup with what it leaves out counted…
│   ├── test_study.py               # 164 tests -- ROADMAP_v3 §115 (ME3): the case file refused by name, the record beside it refusing a changed question, a pipeline cell run unattended and resumed when stopped, an agent cell matched to its pipeline…
│   ├── test_constant_sweep.py      # 31 tests -- §115 ME2: each confidence constant moved alone over stored claims scored by score_claim, the tiers the review set or the fields no longer reproduce left out, the recorded baseline, steps a user could…
│   ├── test_planted_sources.py     # 87 tests -- ROADMAP_v4 §158 (MS1-MS7): the served name refused by name, the create-only write that accepts only the same bytes, the start note, the case file's `planted` key refused outside its folder, through a…
│   ├── test_citation_check.py      # 89 tests -- ROADMAP_v4 §159 (CC1-CC8): the citation forms read and those passed over (an organisation, "the Transformer (2017)", a year outside 1900-2099), names compared as words with accents, particles and…
│   ├── test_falsification.py      # 33 tests -- ROADMAP_v4 §168 (FP1-FP4): off by default and then nothing the model sees changes; MEDIUM/HIGH factual and synthesis claims tested; a claim routed to Pass 6a only on a found falsifier with a verbatim-verified quote, never deducted; the pass on the critic model
│   ├── test_unfinished.py          # 30 tests -- ROADMAP_v4 §157 (UR1-UR5): the cutoff at its edges (3 of 29 over, 3 of 30 not, two never), factual claims and the UNVERIFIED tier only, a coverage gap counting alone, a live run and its stored form…
│   ├── test_run_totals.py          # 83 tests -- ROADMAP_v3 §108, PW5: a research run's and each pass's calls, tokens and time
│   ├── test_stalled_calls.py       # 75 tests -- ROADMAP_v3 §102, MW1-MW4: a model call that never answers
│   ├── test_confidence_scoring.py  # 108 tests (3 ROADMAP verbatim regressions)
│   ├── test_client_translation.py  # 48 tests -- core/client.py's wire formats per provider: tool calls and results, and which sampling and effort fields each provider is sent
│   ├── test_client_streaming.py    # 50 tests -- ROADMAP §13 direct call_model_stream coverage…
│   ├── test_loop_stop_conditions.py# 4 tests -- ROADMAP verbatim stop conditions + #45's belt (a non-positive max_steps raises a named ValueError)
│   ├── test_reasoning_only.py      # 48 tests -- ROADMAP_v3 §95 (RO1-RO8): a step with readable reasoning and no text or tool call is asked about ONCE through a harness row, and a second one, or one on the last step, ends the turn with a notice
│   ├── test_empty_reply_refusal.py # 88 tests -- ROADMAP_v3 §126 (NR1-NR6): a stream request answered with no reply
│   ├── test_output_ceiling_resend.py # 45 tests -- ROADMAP_v3 §127 (OC8, OC9): the step ceiling ships at 100 and the output ceiling at 32,000, and a model that refuses the ceiling is sent what fits
│   ├── test_context_after_compaction.py # 21 tests -- ROADMAP_v3 §128 (CX1-CX4): the context figure no call has measured
│   ├── test_streaming_loop.py      # 18 tests -- ROADMAP §13 generator event ordering, exception propagation, D20 persistence, permission_channel, and #158's actionable headless denial (name-gated vs argument-gated)
│   ├── test_claim_graph.py         # 74 tests -- ROADMAP_v3 §111 (batch 300; DG1, DG2, DG4-DG7): a link naming no claim, or its own, dropped and traced and the claims kept
│   ├── test_claim_graph_page.py    # 34 tests -- ROADMAP_v3 §111 (batch 300; DG8-DG10): claim_graph.html escapes every model and page string, its data block cannot end its script and reads back, its Content-Security-Policy pins its own style and…
│   ├── test_providers_command.py   # 104 tests -- ROADMAP_v3 §125 (PE1-PE7), each flow on the store and on a named file: the picker's rows (URL, key held, never the key), the keys choosing one
│   ├── test_provider_store.py      # 85 tests -- ROADMAP_v3 §124 (KS1-KS6): the data key in the keystore or under a passphrase
│   ├── test_provider_store_launch.py # 36 tests -- ROADMAP_v3 §130 (PL1-PL7): a row whose key does not decrypt loses that key, marked, and the others keep theirs
│   ├── test_workspace_default.py   # 62 tests -- ROADMAP_v3 §123 (WD1-WD5): the shipped workspace is `.` and an unchanged install moves with it
│   ├── test_workspace_trust.py     # 26 tests -- ROADMAP_v2 §14 AC1/AC2 + hash-control properties (path-in-hash, determinism)
│   ├── test_config_presets.py      # 62 tests -- the config presets and ROADMAP_v3 §141's drift guard over every authority key
│   ├── test_config_edit.py         # 103 tests -- /config's catalogue against the schema, the comment-preserving writer, the restart, and messages that name config.yaml keys; the round trip is proven lossless with all 212 settable scalars set to their own values in one document
│   ├── test_config_update.py     # 49 tests -- the three-way merge that carries an edited config.yaml across an npm update, including keys a release adds
│   ├── test_config_loader.py       # 143 tests -- core/config_loader.py: frontmatter parsing, the three tiers, settings.json keys, and the config.yaml defaults the loader relies on
│   ├── test_load_skill.py          # 8 tests -- load_skill view-only retrieval, D24 permission declaration, catalog prompt injection
│   ├── test_orchestrator.py        # 54 tests -- the research pipeline's orchestration: pass order, Pass 6b's batch scope, and contested ensemble claims routed to the check loop
│   ├── test_registry_permissions.py# 11 tests -- allow/deny/approval
│   ├── test_tool_budgets.py        # 36 tests -- the transport is bounded too -- a child flooding 6 MB of stderr leaves the parent's tracemalloc peak under 3 MB, and on POSIX one past the RLIMIT_FSIZE cap is stopped with no usable result (#204)
│   ├── test_math_tools.py          # 298 tests -- symbolic equivalence + injection regression
│   ├── test_memory_write_through.py# 10 tests -- write-through + storage-path-mismatch catch + resume-shape + list_threads
│   ├── test_model_call_retry.py    # 21 tests -- the loop's half: a transient model-call failure is retried below the user message and above the accounting
│   ├── test_line_pattern.py        # 18 tests -- ROADMAP_v3 §49 (SS8): a monitor pattern the MODEL wrote cannot stall the harness
│   ├── test_harness_rows.py        # 19 tests -- batch 203 adds the current model identity on a plain wake
│   ├── test_image_input.py         # 77 tests -- ROADMAP_v3 §81: `view_image` attaches an image through the memory and returns a sentence, so the file's sharpest assertion is that the base64 is NOT in the dispatched result (IM3)
│   ├── test_session_backends.py    # 141 tests -- ROADMAP_v3 §49: a background session gets the SAME container a one-shot command gets
│   ├── test_shell_sessions.py      # 63 tests -- ROADMAP_v3 §49: core/shell_sessions.py with a fake backend and a clock the test moves
│   ├── test_session_wake.py        # 18 tests -- ROADMAP_v3 §49 (SS5, SS6): what a finished session says to the model
│   ├── test_session_tools.py       # 65 tests -- ROADMAP_v3 §49 (SS11, SS16, SS17): the seven tools as the TOOL layer
│   ├── test_ssh_backend.py         # 207 tests -- ROADMAP_v3 §49 slice 4 (SS46-SS55): a command on another machine
│   ├── test_ssh_cli.py             # 126 tests -- ROADMAP_v3 §149: ST10, ST34-ST41: SSH targets from the command line, with the stdin reader a script that fails a secret asked at a plain prompt
│   ├── test_ssh_import.py          # 80 tests -- ROADMAP_v3 §149: ST6, ST7, ST27-ST33: what fills the form for you
│   ├── test_ssh_menu.py            # 83 tests -- ROADMAP_v3 §149: ST1, ST3, ST4, ST8, ST19-ST26: `/ssh`
│   ├── test_ssh_targets.py         # 87 tests -- ROADMAP_v3 §149: ST2, ST3, ST8, ST9, ST12-ST15: the targets file and its variable
│   ├── test_ssh_unlock.py          # 56 tests -- ROADMAP_v3 §149: ST5, ST13, ST16-ST18: the master passphrase asked at the first command that needs it
│   ├── test_secrets.py             # 96 tests -- ROADMAP_v3 §49 slice 5a (SS56-SS62): the harness-held secret store
│   ├── test_askpass.py             # 33 tests -- ROADMAP_v3 §49 slice 5a (SS63/SS64): the askpass transport
│   ├── test_sudo.py                # 142 tests -- ROADMAP_v3 §49 slice 5b (SS65-SS72): a command the harness runs as root
│   ├── test_wsl_backend.py         # 126 tests -- ROADMAP_v3 §49 slice 3 (SS35-SS45): a command in WSL. The probe reading UTF-16LE (and a test stating what UTF-8 would have found instead)
│   ├── test_interactive_sessions.py # 154 tests -- ROADMAP_v3 §49 slice 2 (SS25-SS34): the interactive shell
│   ├── test_session_subagent.py    # 9 tests -- ROADMAP_v3 §49 (SS9, SS20): a subagent SLEEPS inside its spawn
│   ├── test_session_cli.py         # 39 tests -- ROADMAP_v3 §49 (SS2, SS5, SS6, SS19), §64 (A21), §86 (A81: a wake turn prints live, and one press during it stops nothing) and §89 (a wake runs under the turn's agent and skills): D12's half
│   ├── test_session_tui.py         # 73 tests -- ROADMAP_v3 §49 (SS2, SS6, SS17, SS19): the TUI's behaviour half
│   ├── test_provider_errors.py     # 80 tests -- which provider failures are transient, route misses, and retry-after headers read safely
│   ├── test_loop_tool_dispatch.py  # 7 tests -- _run tool-dispatch branches
│   ├── test_json_retry.py          # 16 tests -- ROADMAP §3 malformed-JSON recovery (incl. crux test)
│   ├── test_session_display.py     # 87 tests -- SS14 amended, the panel keeps the five most recent FINISHED sessions under the running ones, newest first by when each ended, marked with the research panel's three marks and an outcome the command gives way to
│   ├── test_session_rows_in_order.py # 17 tests -- ROADMAP_v3 §121: the sidebar is left on the newest state (SN1)
│   ├── test_parallel_calls.py      # 48 tests -- an abandoned batch keeps its rows, closed mid-drain or at its first tool_result (#215)
│   ├── test_payload_validation.py  # 114 tests -- ROADMAP_v2 §30 the pass payload boundary: the spec table, the three properties, the id cross-check and its partial-match control
│   ├── test_pipeline_storage.py    # 13 tests -- ROADMAP §5 create/update/load_pipeline_run + inner-failure caplog
│   ├── test_research_resume.py     # 81 tests -- ROADMAP_v3 §98 (RS1-RS9): the real pipeline on the real loop with a scripted model, broken for real at each of the ten model passes (a provider error, a reply that is not JSON, an empty prose reply) and resumed
│   ├── test_streamed_retry.py      # 19 tests -- ROADMAP_v3 §99 (SR1-SR6): the real pipeline on the real loop with a scripted model, each of the ten model passes' first reply broken and its corrective retry fetching a page
│   ├── test_background_subagents.py # 48 tests -- ROADMAP_v3 §100 (BG1-BG10): the real loop and dispatch with the child waiting for the parent's NEXT model call, so it passes only if a background spawn lets the parent go on, and the control that a blocking one still waits
│   ├── test_url_supply.py          # 26 tests -- ROADMAP_v3 §148 (UP1-UP6): what counts as supplied (the person's text and four tools' results, not a harness message, a fold summary, another tool's echo or the model's own text) and what a match is
│   ├── test_stdin_is_terminal.py   # 40 tests -- ROADMAP_v3 §150 (IC1-IC3): `main._stdin_is_terminal` for a stand-in console and NUL (told apart by `_is_console`), a pipe, no descriptor (isatty()'s answer stands), no stdin and a closed one
│   ├── test_program_lookup.py      # 6 tests -- ROADMAP_v3 §146 (BN1-BN5): a copy of `hostname.exe` planted as `whoami.exe` runs from the current folder without `NoDefaultCurrentDirectoryInExePath` and not with it, an empty value is replaced, a…
│   ├── test_modal_text.py          # 62 tests -- ROADMAP_v3 §145 (TM1-TM5): every modal rendered headless with a conceal sequence and an OSC 52 write in each outside field, read off `render_line` as the bytes a terminal gets
│   ├── test_file_link_escape.py    # 61 tests -- ROADMAP_v3 §142 (LE1-LE7), measured first against main in WSL: the one predicate for a path written inside the workspace that a link takes out of it…
│   ├── test_general_goals.py       # 19 tests -- ROADMAP_v4 §162 (GG1-GG4): general_agent_instructions picks general.md or the goals variant, only the body changes, harness general only, a missing file falls back with a warning
│   ├── test_git_hooks.py           # 81 tests -- ROADMAP_v3 §143 (HK1-HK6), measured first on §142's branch: what counts as a file git runs
│   ├── test_file_mentions.py       # 33 tests -- ROADMAP_v3 §54: real git ignores, bounded fallback/indexing, cursor completion, creation refresh, and names-only chat prompts
│   ├── test_file_ops.py            # 118 tests -- ROADMAP §6 path resolution, approval, read/write/edit, registry; ROADMAP_v3 §96 container paths
│   ├── test_shell.py               # 344 tests -- batch 213 adds the inert route and the container one-shot given no console (#203)
│   ├── test_declared_network.py    # 35 tests -- ROADMAP_v3 §50 (NW1-NW5): the agent declares that a command needs the network, because `_needs_network` is lexical over fourteen words and a command it cannot see was auto-approved under `contained` and then run under `--network none`
│   ├── test_decision_classifier.py # 116 tests -- the shell gate's decision classifier (ROADMAP_v3 §56, §144): every request through a real socket, and calls the harness knows
│   ├── test_container_hardening.py # 76 tests -- ROADMAP_v3 §132 (CH1-CH6): no-new-privileges ships on and is on the badge when off
│   ├── test_disk_and_device_bounds.py # 129 tests -- ROADMAP_v3 §140 (CD1-CD6): MKNOD and SETFCAP dropped on every container shape and not beside ALL, the badge when off
│   ├── test_posture.py             # 52 tests -- batch 92 (§48 CE4/CE6) adds the `contained` badge and the fallback pair reported as "no ask" only where the mode honours it
│   ├── test_boundary_checks.py     # 85 tests -- ROADMAP_v3 §131 (SB1-SB4): a line break is a shell metacharacter and the inert tier refuses every whitespace but space and tab, at either end too, so the two tokenisers read one list (seeded over every kind of whitespace)
│   ├── test_policy_enforcement.py  # 224 tests -- batch 268 adds the input side's URL scan held to the list the old pattern found, on eight exact refusals and 20,000 seeded strings, and timed on six long runs (TECHNICAL_DEBT 117), and a token after…
│   ├── test_critic_routing.py      # 2 tests -- ROADMAP §11 critic-model routing (3a/3b/6b to critic, rest to main)
│   ├── test_permission_context.py  # 23 tests -- ROADMAP_v2 §15 AC1-AC7 (stricter wins, mcp default, redaction survives, D24, unregister) + schemas filtering
│   ├── test_agent_activity.py      # 77 tests -- batch 59's agent activity channel: the span that closes even when the run RAISES, the depth-2 spawn that only reaches a shell because the sink is passed DOWN into the child run, `activity=None`…
│   ├── test_agent_navigation.py    # 85 tests -- §47 slice 3: the read-only view of a stored run
│   ├── test_agents.py              # 62 tests -- the agent system: the loader as the only AgentDef constructor, approval answers, and agent tool narrowing
│   ├── test_catalog_advertisement.py # 26 tests -- the initializer's and the compactor's prompts agree with their runs' facts about the agent catalog, with each agent widened to admit spawn_subagent and an attended compaction as the control (#228)
│   ├── test_catalog_text.py        # 33 tests -- batch 215 adds the trust prompt saying where each description goes
│   ├── test_shipped_roster.py      # 36 tests -- ROADMAP_v2 §32 A12-A15, batch 51: what the DEFAULT INSTALL ships as a SET. Every declared tool is registered (a whitelist typo silently subtracts, and nothing caught it), read-only asserted through…
│   ├── test_spawnable.py           # 23 tests -- ROADMAP_v2 §32 A3/A4 (#69): a harness agent that omits `spawnable` is a build error naming every offender, a stranger's silence gets the safe answer, and the default install advertises no spawnable…
│   ├── test_spawn_preflight.py     # 21 tests -- ROADMAP_v2 §32 A7 (#70): one refusal_reason read by the loop, by dispatch ahead of its approval gate, and by run() as the direct-caller backstop
│   ├── test_spend_and_size.py     # 42 tests -- #4: the spend meter and the size instrument separated
│   ├── test_untrusted_content.py   # 44 tests -- ROADMAP_v2 §32 A8 (#72): third-party text framed as untrusted wherever it reaches a prompt
│   ├── test_client_effort.py       # 34 tests -- reasoning effort per provider and model: levels queried or tabled, dropped levels said once, and sampling fields each model refuses
│   ├── test_ensemble_guard.py      # 15 tests -- §10 revisit: refuse an ensemble roster that cannot disagree with itself
│   ├── test_themes.py             # 417 tests -- the theme roster, transcript-role styles, integrity over every selectable theme, and the contrast floors
│   ├── test_tui.py                 # 602 tests -- the Textual app: modals, held widgets, panels, commands, the transcript and the completion line
│   ├── test_mcp_config.py          # 56 tests -- batch 170 adds the consent store's mode, 0o600 under the most permissive umask
│   ├── test_mcp_client.py          # 92 tests -- batch 225 bounds the whole result at max_read_chars: text cut with a note, structured kept whole or dropped, the split word dropped, a repeat of the text named, through a real server and the real registry (A79)
│   ├── test_grants.py              # 57 tests -- batch 216 adds R2's filter dropping a param-gated tool policy allows, beside a plain sibling it offers (#236)
│   ├── test_attended.py            # 17 tests -- ROADMAP_v2 §25 R9-R11: ApprovalProvider consulted, headless lifted, run-scope declined
│   ├── test_rationale.py           # 26 tests -- ROADMAP_v2 §42 RA2-RA6: shell's display-only `rationale`
│   ├── test_research_authorization.py # 52 tests -- ROADMAP_v2 §25 R1/R3/R4/R12/R13: candidates, the per-tool grant policy and its import assert, the two grant paths asserted as a RELATION, grant-spec parsing, both shells' flags, settings precedence
│   ├── test_granted_calls_artifact.py # 5 tests -- ROADMAP_v2 §25 audit artifact + R7 provenance framing in the universal preamble
│   ├── test_review.py              # 99 tests -- ROADMAP_v2 §20 V1-V9: the reviewer agent, consent as data, the accept/reject/refine walk, both shells, 07_review.json, plus the 2026-08-04 hardening class (containment, deferred commit, sanitisation, shell lifecycle)
│   ├── test_skill_usage.py         # 34 tests -- ROADMAP_v4 §155 (SU1-SU6): what a ledger line holds and never holds, 0600 and no link followed, a failed write logged and never raised, rotation keeping one old file, torn lines skipped, the…
│   ├── test_skills.py              # 37 tests -- ROADMAP_v2 §19 K1-K6: stateless manager, body pinning (incl. one-shot turns), precondition check (incl. registration), /skill, the pass-prompt boundary
│   ├── test_diff_view.py           # 42 tests -- on a 256-colour terminal the added row keeps a cube band that is not the page's colour
│   ├── test_docs_consistency.py    # 115 tests -- the documents against the code: test counts, the decision record and its map, pinned figures, and shipped claims
│   ├── test_doc_references.py      # 23 tests -- ROADMAP_v4 §160 (DS1-DS8): every reference a living document makes resolves, the exceptions and model-facing findings held exact, a size ceiling per document
│   ├── test_thought_signatures.py  # 19 tests -- ROADMAP_v3 §82: each Gemini function call's thought signature recorded off the stream (null for an unsigned call) and handed back unchanged to the model that wrote it
│   ├── test_sdk_conformance.py     # 46 tests -- batch 301 asks the pins for every word `core/client.py` reads as a withheld reply…
│   ├── test_prompt_cache.py        # 19 tests -- ROADMAP_v4 §151 (PC1-PC4): an Anthropic request marks the last tool, the end of the stable system base and the newest message's last markable block
│   ├── test_repeat_failures.py     # 11 tests -- ROADMAP_v4 §152 (RF1-RF4): only a result with an `error` key is a failure
│   ├── test_limits_line.py         # 15 tests -- ROADMAP_v4 §161 (LS1-LS4): off by default, shown only from a quarter of a limit left, on the newest tool result and never the system prompt, the caps still stop
│   ├── test_model_profiles.py      # 46 tests -- ROADMAP_v4 §169 (MP1-MP6): user-tier store, only listed performance settings kept, config.yaml when unset, a profile wins for its own model only, runs record it and the model table splits by it, /profile
│   ├── test_report_problem.py      # 31 tests -- ROADMAP_v4 §164 (PB1-PB5): off by default, offered only to a research pass, one trace line per problem with repeats and a cap refused, problems.md linked from the top of report.md and the scout report
│   ├── test_tool_error_templates.py # 18 tests -- ROADMAP_v4 §153 (TE1-TE5): a missing required argument and a value outside an enum (also in anyOf or $ref) are named, the value sent never is
│   ├── test_tool_shaping.py        # 95 tests -- ROADMAP_v4 §171 (TD1-TD5): full is the same list, short cuts only description text, every built-in approval, cost and host note survives, the registry is untouched, the loop sends the shaped list
│   ├── test_fold_digests.py        # 74 tests -- ROADMAP_v4 §172 (FD1-FD6): off by default, one digest per fold of only its stretch, the legacy summary as F0, merging past the cap with labels made from the numbers, and unfold: its own thread only, paged, through the output policy, every call recorded
│   ├── test_outside_text.py        # 55 tests -- ROADMAP_v4 §173 (OT1-OT6): what counts as outside (search, fetch, supplied-file and MCP results, not the person's text), a 16-character run or a host name in a shell command or write path, the person's own text exempt, the question only added, a headless refusal with its hint, and the key
│   ├── test_prompt_tier_boundary.py # 19 tests -- ROADMAP_v4 §151 (PC2): the stable base is the cached prefix of every assembly, the agent-built one included
│   ├── test_fake_storage_mirror.py # 68 tests -- batch 216 adds the pinned span's indices and the turn opener compared against production over every cut of six thread shapes (#231)
│   ├── test_schema_migration.py   # 21 tests -- ROADMAP_v2 §21a M7: database.ensure_columns() adds a declared column to a table already on disk, driven against stdlib sqlite3 rather than the fake sqlmodel
│   ├── test_storage_reads.py      # 19 tests -- ROADMAP_v2 §21a the watermark and pinned reads that the derived view is assembled from (M4/M9, AC1/AC2), plus #88's tool-result re-inclusion
│   ├── test_memory_compaction.py  # 18 tests -- ROADMAP_v2 §21a the derived view (M8/M9) and pin_last's ordinal-to-id mapping
│   ├── test_session_overrides.py  # 22 tests -- ROADMAP_v2 §21's revisit, as split in batch 44: /window and /trigger bound to a (provider, model) but no longer sharing a lifetime
│   ├── test_compaction.py         # 156 tests -- core/compaction.py: the fold, triggers and windows, truncated folds, and what each says once
│   ├── test_context_window.py     # 24 tests -- ROADMAP_v2 §21's revisit, provider side: the Anthropic window riding along on the effort retrieve (one call, two readings), Google's input_token_limit, the four-alias v1-compatible sniff, and the failure/silence split
│   ├── test_loop_compaction.py    # 24 tests -- ROADMAP_v2 §21a where the trigger is evaluated (M3), how notices reach each shell, #44's once-per-run WARNING, and #43's derived compaction mode
│   ├── test_pin_tool.py           # 21 tests -- batch 190 adds `last_n`'s declared default on both schemas and an explicit null read as it (ROADMAP_v3 §83)
│   ├── test_pid_scanner.py        # 5 tests -- #10: the POSIX branch of _child_pids() driven from any platform via a sys.platform monkeypatch and an argv-aware fake ps
│   ├── test_shell_compaction.py   # 17 tests -- ROADMAP_v2 §21a §21's visibility rule at both shells, and /compact
│   ├── test_storage_e2e.py     # 70 tests -- storage against a real database: pipeline runs, checkpoints, and the loop's ask rows
│   ├── test_memories.py           # 16 tests -- ROADMAP_v2 §21b scope resolution, the injection cap (M14) and the opt-in rule (M13)
│   ├── test_forget_memory.py      # 35 tests -- ROADMAP_v4 §165 (FM1-FM5): off by default and then nothing the model sees changes; labels made from the id, distinct and stable; forget_when stored, capped and shown; forget asks first, refuses a label naming no single listed memory before asking, and is never granted
│   ├── test_remember_tool.py      # 19 tests -- batch 190 adds `scope`'s declared default and an explicit null read as it, in the write and the approval notice, while an empty scope is still refused (ROADMAP_v3 §83)
│   ├── test_memory_injection.py   # 12 tests -- ROADMAP_v2 §21b the three placements and the with_catalogs boundary (M13/K6), plus AC5/AC6 end to end
│   ├── test_memory_shells.py      # 16 tests -- ROADMAP_v2 §21b M16's CLI approval provider and M15's /memories, /forget (since batch 238 a bare /forget with nothing to pick says so)
│   ├── test_pick_instead_of_typing.py # 33 tests -- ROADMAP_v3 §59 (UI1-UI8): the shipped cycle default, plan, build
│   ├── test_pipeline_events.py    # 31 tests -- ROADMAP_v2 §22 AC1-AC4: the drainer, the one trace writer (incl. review.py's and json_retry.py's lines), P1's recorded decision, the abandoned-run record, and the live TUI view
│   ├── test_thread_refs.py       # 44 tests -- batch 277 adds --ref on a TUI launch (ROADMAP_v3 §101, LF4)
│   ├── test_thread_legibility.py  # 48 tests -- ROADMAP_v2 §27: what each creation path labels its thread, what the picker is offered, the legacy classification (raw sqlite3), what a replay shows, and the per-thread state a resume must reset
│   ├── test_research_legibility.py # 62 tests -- ROADMAP_v2 §26: a pass's tool calls escaping (P2 amended), the redacted param digest, one stage event per code stage (D2 per ROUND), the role palette, /copy, and ctrl+l vs the Input's ctrl+k
│   ├── test_markdown_render.py    # 187 tests -- the grammar `_split_fences` declined to be, tested as a pure function (tui/diffs.py's split)
│   ├── test_history.py            # 22 tests -- prompt recall as arithmetic, no pilot. Every case simulates the BOX, because that is what `previous(current)` takes: the value handed in is whatever the last call put on screen, and the whole state machine turns on the two differing
│   ├── test_meters.py              # 78 tests -- the turn meter as arithmetic. NO PILOT AND NO CLOCK, which is what `TurnMeter` taking `now` as a parameter buys
│   ├── test_usage_view.py          # 44 tests -- ROADMAP_v3 §97 (UF4-UF9): `/usage`'s tally, ledger, scope and report, as dicts in and lines out
│   ├── test_live_output.py         # 263 tests -- batch 207 pins `browser_opens`, the stand-in that keeps every test from opening a real browser
│   ├── test_tui_edge_cases.py      # 12 tests -- TUI rendering edge cases from the `tui-rendering-improvements` review: a mid-line fence is prose in the splitter and the cap, backslash parity in table cells (double splits, single/triple stay one)…
│   ├── test_interaction.py        # 115 tests -- ROADMAP_v2 §23 J2-J7: core/interaction.py's decode, the declining default per kind, CHOICE and SUBAGENT_SIGNOFF validated against the request, and the strict review decoder
│   ├── test_question_tool.py      # 50 tests -- ROADMAP_v2 §23 slice 2: ask_user through the injected response_channel, QUESTION's three-way answer, and both shells' renderers
│   ├── test_todo.py               # 60 tests -- ROADMAP_v2 §23 slice 2: todo_write's whole-list write (J13), the notice forwarded and stripped (J10), and the panel reading its content from thread state
│   ├── test_project_init.py       # 211 tests -- /init: the manifest, hub limits, the generator's consent and writes, and errors from an unlistable project
│   ├── test_truncated_pass.py     # 11 tests -- _check_not_truncated at the pass: truncated-with-text traces and continues, truncated-with-nothing raises naming the pass, and it runs BEFORE the JSON retry
│   ├── test_output_ceiling.py     # 62 tests -- ROADMAP_v3 §104: a reply the output ceiling ended
│   ├── test_finite_numbers.py     # 71 tests -- ROADMAP_v3 §117: a number a model sends is one the pipeline can do arithmetic with
│   ├── test_resend_and_stream_release.py # 34 tests -- ROADMAP_v3 §118: the reasoning-effort resend on the real openai SDK -- a timeout, a refused connection, a 503 or a 429 raised as itself with the refusal as its cause, retried by the loop until the turn answers, nothing recorded (ER1)
│   ├── test_config_merge_and_confirm.py # 50 tests -- ROADMAP_v3 §119: an update's merge stopped by a full disk at staging, `config.yaml`, the mirror, the baseline or the version, retried with the user's value kept, the new default taken, the shipped…
│   ├── test_mcp_connect_at_once.py # 21 tests -- ROADMAP_v3 §120, over the real SDK and an in-process server: three silent servers beside two good ones at the shipped ratio of the bounds, slow handshakes and closes taking the time of one, the…
│   ├── test_tool_failure_lines.py  # 52 tests -- a failure a tool RETURNS logs at INFO, so neither shell draws it twice
│   ├── test_empty_research_pass.py # 27 tests -- ROADMAP_v3 §95, RO6 amended: a prose pass (Pass 1, each ensemble candidate, Final synthesis) that comes back with no text is asked again in its own thread, up to max_json_retries times, in RO6's wording without the JSON, and still empty FAILS saying why
│   ├── test_tool_failure_containment.py # 27 tests -- dispatch() turning a raising handler into an {"error": ...} result, the two exceptions deliberately raised above it, and the error result still going through check_output_policy
│   ├── test_tool_arguments.py    # 31 tests -- §33 the same containment one layer UP (#37): a tool-call `arguments` string cut mid-object by the token limit used to raise JSONDecodeError out of call_model_stream into the pipeline's except Exception
│   ├── test_pilot_wait.py         # 11 tests -- batch 216 adds the modal park reading the shrunk timeout when it parks, on a bare app nobody answers (#235)
│   ├── test_cancel.py             # 30 tests -- ROADMAP_v3 §61: stopping a turn that is already running
│   ├── test_call_view.py           # 39 tests -- ROADMAP_v3 §55 (TR6-TR15): one tool call, openable
│   ├── test_chatgpt_auth.py       # 90 tests -- batch 314 (ROADMAP_v3 §137, MA1-MA5) adds several accounts: another registered beside the first and never overwriting it, a saved one's sign-in refused for another client id or another account…
│   ├── test_chatgpt_client.py     # 50 tests -- batch 289 reads an incomplete `max_output_tokens` reply as cut, and nothing else (ROADMAP_v3 §104)
│   ├── test_chatgpt_tui.py        # 41 tests -- the ChatGPT plan in the TUI: sign-in, the keyless entry, the account picker and the header
│   ├── test_connect.py            # 76 tests -- batch 195 adds the launch and `/critic` check naming the local-only rule on a hosted deployment, signed in or not
│   ├── test_hosted_mode.py        # 97 tests -- batch 200 ends a turn that streamed past a tick on the idle raven's open eye, its interval shrunk so the hold always outlasts one, and holds that a turn animates at all
│   ├── test_confine.py            # 120 tests -- the confinement layers: the self-test probes, Landlock, and the limits kept in force
│   ├── test_dependency_notices.py # 98 tests -- batch 317 reads a package's license files where its metadata declares none, as setuptools 78.1.1-80.2.0's does
│   ├── test_demo_bundle.py        # 63 tests -- batch 244 adds the Space's search tags, lowercase and hyphenated, on Hugging Face only
│   ├── test_hosted_sign_in.py     # 74 tests -- batch 178 adds the document read over https whatever scheme the provider names, as the Studio injects it, and a provider that is no web address refused
│   ├── test_hosted_bridge.py      # 123 tests -- batch 310 (§135, AP3) adds two sessions handed the same pace directory outside their own folders, kept by the sweep, and the child environment carrying it only when given
│   ├── test_deploy_gate.py        # 72 tests -- ROADMAP_v3 §79 slice 7 (HD9, amended in 170 and 211): batch 211 adds the stranded wait
│   ├── test_deploy_demo.py        # 64 tests -- the hosted demo's deployment: pinned versions, accepted advisories and retry rules
│   ├── test_release_after_merge.py # 53 tests -- ROADMAP_v3 §122 (RC1): a release covers every merged change
│   ├── test_copyright_year.py     # 18 tests -- ROADMAP_v3 §80: the on-time run and one delayed past midnight writing the same year, in UTC whatever the machine's zone
│   └── test_mcp_integration.py    # 6 tests -- ROADMAP_v2 §17 AC8, marked `integration` and excluded from the default run: spawns real stdio MCP servers (see issue #10)
│
├── core/
│   ├── file_mentions.py           # §54: mention grammar, bounded project path snapshots, cached matching and write-creation invalidation; no file contents or access grants
│   ├── client.py                  # ONE model call, normalized across providers
│   ├── loop.py                    # RunAgentLoop -- §13: _run() is a GENERATOR yielding LoopEvent
│   ├── events.py                  # §13: LoopEvent dataclass -- the single event type _run() yields (token_delta / tool_call_start / tool_result / permission_request / notice / final_response / stop_reason)
│   ├── workspace_trust.py         # ROADMAP_v2 §14 (D17): trust store keyed by resolved path + content hash
│   ├── config_loader.py           # ROADMAP_v2 §14: three-tier .md discovery (harness/project/user), line-anchored frontmatter parse, settings.json merge with loud unknown-key rejection, root AGENTS.md opt-in (§44), frontmatter-only…
│   ├── pipeline_models.py          # §45 SQ7: the remembered /critic and /embedder pairs, and since ROADMAP_v3 §57 the /submodel pair a spawned subagent runs on (no config tier)
│   ├── session.py                 # ROADMAP_v2 §21's revisit, halved in batch 44: the EPHEMERAL /trigger override, bound to a (provider, model) pair
│   ├── model_windows.py           # ROADMAP_v2 §44 (WS6): the remembered context window per (provider, model), user-tier, outranking both the provider query and MODEL_CONTEXT_WINDOWS. Its own module because core/compaction.py reads it…
│   ├── model_profiles.py          # ROADMAP_v4 §169 (MP1-MP6): a tuning profile per (provider, model), user-tier beside model_windows.json; a fixed list in code of performance settings only, read through one function, config.yaml's value when unset
│   ├── tool_shaping.py            # ROADMAP_v4 §171 (TD1-TD5): shorter tool descriptions for a model whose profile says tool_descriptions: short; only description text is cut, approval, cost and where-it-runs notes kept, new dicts per run
│   ├── fold_digests.py            # ROADMAP_v4 §172 (FD1-FD6): with compaction_fold_digests on, a short digest per fold under an id made from its numbers, stored on the checkpoint and merged oldest-first past MAX_DIGESTS; research passes fold as before
│   ├── presets.py                 # ROADMAP_v3 §141 (CP7, CP8): what a launch says about its preset (the [preset] line, with hardened's known breakages from the preset's own figures, and custom's base and moved keys), the sidebar's…
│   ├── prompt_cache.py            # ROADMAP_v4 §151 (PC1-PC4): where a request to Claude marks its cache breakpoints
│   ├── provider_errors.py         # which provider failures a model call is retried for (a connection error, 408/409/429/5xx, an error event inside a stream that had already opened), the backoff before a retry, and the one-line…
│   ├── ansi.py                    # ROADMAP_v3 §49 slice 2 (SS27, SS34) plus the one-shot display filter: the two transforms a pty's output passes through before anything sees it
│   ├── line_pattern.py            # ROADMAP_v3 §49 (SS8): the ONE importer of `re2`
│   ├── launch_notices.py          # ROADMAP_v3 §123 (WD4): what a launch says ONCE per user and never again
│   ├── live_runs.py               # ROADMAP_v3 §108 (PW2, PW3): what a run is doing RIGHT NOW, per thread, in memory
│   ├── memory.py                  # ConversationMemory -- in-run message list, provider-NEUTRAL shape, backed by storage.py + resume-shape fix. §21a: assembles the DERIVED view (checkpoint summary + pinned rows + tail) and owns…
│   ├── compaction.py              # ROADMAP_v2 §21a: when to compact (M1 working-set trigger, M6 pipeline backstop), what may be folded (M4/M5's three floors), and the compactor agent run + ratio retry
│   ├── commands.py                # ROADMAP_v3 §89 (A84, #8): the slash-command CATALOG both shells bind to
│   ├── claims_view.py             # ROADMAP_v3 §89: what a research run's claims view shows
│   ├── usage_view.py              # ROADMAP_v3 §97 (UF4-UF9): what `/usage` shows in either shell
│   ├── replay.py                  # ROADMAP_v2 §27: a stored thread as display entries
│   ├── repeat_failures.py         # ROADMAP_v4 §152 (RF1-RF4): refuses a tool call that already failed twice in this turn with exactly the same arguments
│   ├── limits_line.py             # ROADMAP_v4 §161 (LS1-LS4): near the end of a turn, one line in the newest tool result says how many steps and how much of the spend cap are left; off by default
│   ├── problem_log.py             # ROADMAP_v4 §164 (PB3-PB5): the problems a research pass reported, kept as trace lines and rebuilt from them on resume; writes problems.md and the line that links it. Leaf module
│   ├── call_view.py               # ROADMAP_v3 §55 (TR6-TR15): what ONE tool call's view shows
│   ├── session_view.py            # ROADMAP_v3 §49 (SS14, SS18) + §65 (A23): what ONE session's view shows, as the same (role, text) entries core/replay.py produces
│   ├── session_wake.py            # ROADMAP_v3 §49 (SS5, SS6) + §65 (A23): the text and harness record of the row a finished background session starts a turn with
│   ├── shell_sessions.py          # ROADMAP_v3 §49 slices 1 and 2: the process's one SessionManager
│   ├── interaction.py             # ROADMAP_v2 §23: Request / ResponseChannel / decode -- the ONE way anything asks a human. Replaced permission_channel, ApprovalProvider and ReviewConsent
│   ├── agent_activity.py          # Batch 59. WHICH agent is running and how deep
│   ├── approval.py                # ROADMAP_v2 §25/§20: GrantBudget / ApprovalProvider / RunAuthorization / ReviewConsent -- how a run obtains a human's answer, as DATA. Leaf module, no project imports
│   ├── decision_classifier.py     # ROADMAP_v3 §56 (JV11-JV20): the `classified` mode's decision model
│   ├── cancel.py                  # ROADMAP_v3 §61 (CN1): CancelToken -- one run's stop switch, set by a shell and read by the loop
│   ├── chatgpt_auth.py            # ROADMAP_v3 §137: a registration per ChatGPT account in a version-2 file (a version-1 one read as its one account), each window on its own account, sign-out keeping the registration
│   ├── connect.py                 # ROADMAP_v3 §79 (HD5): `/connect` without the drawing
│   │
│   └── reasoning/
│       ├── base.py                # Claim / PipelineRun data model for the research pipeline (now carries run_id + §25 granted_calls + §20 subagent_reviews + §27 pass_threads) §111: Claim.depends_on, the premises Pass 2 records.
│       ├── authorization.py       # ROADMAP_v2 §25: the pipeline's grant POLICY -- candidates(), parse_grant_spec(), NOTHING_TO_GRANT. Shared by both shells so they cannot drift
│       ├── events.py              # §22: PipelineEvent -- kind-discriminated, SEPARATE from core/events.py's LoopEvent (P1)
│       ├── confidence_scoring.py  # Pass 5 -- deterministic scoring, ZERO LLM calls. §105: FLAGGED_TIERS, and deductions/limiting_factor -- what held a flagged claim back, read off its breakdown
│       ├── annotated_draft.py     # ROADMAP_v3 §110 (AD1, AD2): the Pass 1 draft with each claim's id and tier marked where it was made, and an entry per claim after it
│       ├── claim_graph.py         # ROADMAP_v3 §111 (DG1, DG2, DG4-DG7): the premises Pass 2 records (`depends_on`). clean_edges drops and traces a link naming no claim of the run or the claim itself
│       ├── claim_graph_page.py    # ROADMAP_v3 §111 (DG8-DG10): claim_graph.html
│       ├── wanted_sources.py      # ROADMAP_v3 §113 (WT1, WT3, WT5): the sources a run could not read
│       ├── thin_evidence.py       # ROADMAP_v3 §105 (XR2, XR4): a flagged claim's reason in words, its annotation, and the report's "Where the evidence is thin" section, added after the review. Pure code
│       ├── orchestrator.py        # sequences all 10 passes + D0/D1/D2 + _run_pass_with_json_retry + §5 per-pass checkpoints + §11 critic-model routing + §25 authorization passthrough + §20's _review_stage. §22: a GENERATOR…
│       ├── review.py              # ROADMAP_v2 §20: the post-pipeline review -- propose (run_review) / consent (walk_consent) / correct (apply), three functions so the mutating one has no model in it
│       ├── payload_validation.py  # ROADMAP_v2 §30 (B1): ONE shape boundary for the ten passes. §3's retry corrects a response that does not PARSE; nothing checked that what parsed was the SHAPE the pass promised, so the same defect stood in six places at once (#76)
│       ├── json_retry.py          # ROADMAP §3's malformed-JSON recovery, shared by the ten passes and §20's reviewer
│       ├── run_settings.py        # §115 ME1: a redacted settings record for each research attempt
│       ├── run_variance.py        # §115 ME1: one-to-one claim matches and a shared comparison report
│       ├── constant_sweep.py      # §115 ME2: each confidence constant moved alone over stored runs' published claims, re-scored by Pass 5's own formula; §158 (MS5): the `authority_adjustment_cap` row, lowered steps only
│       ├── model_table.py         # §116 QA2: how each run setup has done in this machine's stored runs, one row per setup, whole-run figures; runs resumed on another setup or saved before settings were recorded are left out and counted
│       ├── question_guide.py      # §116 QA1: the short form of docs/ASKING.md that /research --help prints, and the guide's path
│       ├── study.py               # §115 ME3: a study's case file (the user's, outside the repository) and its record, <stem>.study/state.json beside it
│       ├── study_run.py           # §115 ME3: a study's cells as PipelineEvents
│       ├── study_grading.py       # §115 ME3: the blind packet (shuffled answers under random codes, the key kept in the record, the harness's own marks removed), the grades read back, and the results by arm with the held-out half shown only when asked and each showing recorded
│       ├── planted_sources.py     # ROADMAP_v4 §158 (MS1-MS3, MS6): a study's planted file -- the served-name rule, the create-only write into the run's supplied/, the start note, and the claims citing it with the highest tier they got
│       ├── citation_check.py      # ROADMAP_v4 §159 (CC1-CC7): each cited paper with a DOI or arXiv id checked against the claim that names it
│       ├── falsification.py       # ROADMAP_v4 §168 (FP1-FP5): Pass 5b, the falsification pass -- which claims it tests, the routing rule in code, and Pass 6a's feedback. Off by default
│       ├── unfinished.py          # ROADMAP_v4 §157 (UR1-UR4): whether a finished run's report shipped unfinished
│       ├── pipeline_storage.py    # ROADMAP §5: PipelineRunRecord table + create/update/load_pipeline_run. §27: pass_threads_json + classify_legacy_pass_threads (raw SQL, the ensure_columns seam)
│       ├── resume.py              # ROADMAP_v3 §98: a failed or abandoned run picked up where it stopped. prepare() rebuilds it from its resume point (RS2), or for a run recorded before §98 from its trace (RS9), and refuses with a reason before anything is written
│       ├── output_writer.py       # ROADMAP §12: write_run_artifacts -- human-browsable /output/<run_id>/ directory. §45: finally populates sources/. §110: the annotated draft, and report.md for report_style §111: claim_graph.html…
│       ├── source_corpus.py       # §45 SQ2: what a claim was grounded IN -- tool results collected per run, redacted on entry, keyed by normalised URL. ROADMAP_v3 §106: each fetch's whole text, held by position and by version, and the copy fetch_url serves again
│       ├── workspace_evidence.py # ROADMAP_v3 §139: a claim that cites a workspace file
│       ├── source_scoring.py      # §45 SQ2/SQ4: domain classification, markup stripping, sentence-packed windows, cosine + per-model calibration, quote verification, and the per-source coercions. Nothing here raises
│       └── scholar.py             # §45 SQ5/SQ9: OpenAlex. Peer review, cohort citation percentile, author standing
│
├── prompts/
│   ├── system_prompts.py          # loads every pass's .md file into passes_prompts dict; pass_prompt() adds a JSON pass's elaborated/ file for the running model when its profile asks (§170)
│   ├── universal_system_prompt    # preamble prepended to EVERY pass's prompt
│   ├── untrusted_content          # §32 A8: the injection-defence paragraph, in ONE copy — appended to the preamble above AND to core.loop.DEFAULT_SYSTEM_PROMPT, each with its own closing sentence naming where its instructions come…
│   ├── preliminary_plan.md        # Pass 0
│   ├── initial_generation.md      # Pass 1
│   ├── claim_extraction.md        # Pass 2
│   ├── source_grounding.md        # Pass 3a
│   ├── critic_pass.md             # Pass 3b
│   ├── completeness.md            # Pass 3c
│   ├── assumption_audit.md        # Pass 4
│   ├── revise.md                  # Pass 6a
│   ├── revalidate.md              # Pass 6b
│   ├── final_synthesis.md         # Final synthesis
│   ├── agent_baseline.md          # §115 ME3: a study's agent baseline -- under the injection defence with its own instruction source, NOT the universal preamble
│   ├── agent_baseline_push.md     # §115 ME3: the follow-up agent-pushed sends after each answer
│   ├── confidence_tiers.md        # documentation ONLY -- Pass 5 has no live prompt
│   ├── elaborated/                # ROADMAP_v4 §170 (PX1-PX5): pass_0.md ... pass_6b.md, one made-up worked example and a checklist per JSON pass, appended only for a model whose profile says pass_prompts: elaborated
│   └── annotate.md                # documentation ONLY -- Pass 6c is templated, not a live prompt
│
├── security/
│   ├── askpass.py                # ROADMAP_v3 §49 slice 5a (SS63/SS64): how a stored secret reaches `ssh` without being in its environment
│   ├── capability.py              # ROADMAP_v2 §28: CommandProfile + containment + the one auto-approval rule -- generic, reads no config, knows no tool
│   ├── confine.py                 # ROADMAP_v3 §79 (HD11): the walls a math tool's child puts up in a shared hosted deployment, after importing SymPy and before reading the expression
│   ├── program_lookup.py          # ROADMAP_v3 §146 (BN1): on Windows, `NoDefaultCurrentDirectoryInExePath=1` in the process's environment, so no program named without a folder is found in the current folder (the workspace by default)
│   ├── git_hooks.py               # ROADMAP_v3 §143 (HK1-HK5): the files in a repository's working tree git runs on this machine
│   ├── disk_guard.py              # ROADMAP_v3 §140 (CD3-CD5): how much disk a command may use
│   ├── permissions.py             # is_tool_allowed() / requires_approval() -- reads config's dataclasses
│   ├── hosted.py                  # ROADMAP_v3 §79 (HD4, HD6): what a hosted deployment changes inside the harness
│   ├── posture.py                 # UN1: the process's security settings, read from config+env ONCE at import and FROZEN -- before this every flag was read live, so one attribute assignment moved the shell gate
│   ├── secrets.py                # ROADMAP_v3 §49 slice 5a (SS56-SS62): the ONE place the harness holds a secret it did not receive at the moment of use
│   ├── protected_paths.py         # the trees a sandboxed command may never write -- the install tree and ~/.config/venastine refuse a workspace; providers.json / app.db / logs are ro-bound when nested
│   └── sandbox.py                 # ROADMAP §7 + §28 + ROADMAP_v3 §49: container/subprocess sandbox
│
├── safety/
│                                  # X4: `_redact_output_text` -> `redact_output_text`
│   ├── __init__.py                # package init
│   └── policy_enforcement.py      # ROADMAP §8 + §25: content-level policy BOTH directions
│
├── mcp_client/                    # ROADMAP_v2 §17: MCP client. NAMED mcp_client, NOT mcp -- a root mcp/ shadows the installed SDK
│   ├── client.py                  # the background thread + one event loop + the manager task; MCPClient; _normalize (D23), which bounds the whole result at max_read_chars (A79)
│   ├── config.py                  # mcp.json discovery/merge (user beats project, D29) + the first-run acknowledgement store (D31)
│   └── registration.py            # MCP Tool -> ToolSpec, mcp__<server>__<tool>, runtime register/unregister (D15)
│
├── agents/                        # ROADMAP_v2 §18: agent system. Namespace package (no __init__.py), like tools/ and tui/
│   ├── manager.py                 # AgentManager -- thin lookup over config_loader + C6 intersection / C3 depth composition + prompt assembly; since ROADMAP_v4 §162 instructions_for() picks general's body from general_agent_instructions
│   ├── subagent_tool.py           # spawn_subagent tool (D6 model-initiated)
│   ├── tui_commands.py            # /agent, /goal, /grill-me registered into §16's slash registry (TUI-only commands); since ROADMAP_v3 §59 also the shift+tab cycle over config.yaml's agent_cycle, through the same _switch_to as /agent
│   ├── builtin/
│   │   ├── grill-me.md            # built-in agent: surfaces what still needs a decision in the current thread
│   │   ├── pipeline-reviewer.md   # ROADMAP_v2 §20: reviews a finished research run and proposes corrections. No spawn_subagent, no load_skill
│   │   ├── compactor.md           # ROADMAP_v2 §21a: condenses an older stretch of a conversation. allowed_tools: [] -- it summarizes, it does not act
│   │   ├── plan.md                # designs an approach before the work starts
│   │   ├── explore.md             # finds where something lives and how it is wired, in a codebase or the literature. SPAWNABLE -- a task string IS its whole input, which is the only question A3's field asks
│   │   ├── review.md              # reads a finished change or document against what it claims to do. SPAWNABLE. Read-only by OMISSION (§32 A15) -- no write/edit/write_project_doc/remember in the whitelist at all
│   │   ├── build.md               # implements a specified change from pointers; SPAWNABLE C6 leaf (no spawn_subagent). Declares write/edit per A15 -- denied by default, live where the operator enabled them
│   │   ├── test.md                # verifies a change against its claim; SPAWNABLE C6 leaf. No write/edit by omission -- it verifies, never fixes
│   │   ├── writer.md              # turns notes/sources into structured prose; SPAWNABLE C6 leaf. Returns text; the delegator decides where it lands
│   │   ├── general.md             # the only spawnable BRANCH: scopes intent, splits into sub-tasks, spawns leaves in parallel, synthesizes. Holds the A13 superset for its own spawns; plan keeps its own for interactive /agent use
│   │   └── initializer.md         # ROADMAP_v2 §24: reads a project and writes its AGENTS.md (§44 moved the hub out of .venastine/). allowed_tools: [read_project_doc] -- it drafts, the shell writes
│   └── variants/
│       └── general-goals.md       # ROADMAP_v4 §162 (GG1-GG4): general's second set of instructions, the goal and when to delegate, picked by general_agent_instructions: goals. A body with no frontmatter, outside builtin/ so it never loads as an agent
│
├── project_init/                  # ROADMAP_v2 §24: /init. Namespace package, mirroring memories/
│   ├── doc_sets.py                # WHICH documents each project kind gets, where each lives, and the stub templates
│   ├── manifest.py                # deterministic discovery: the listing the agent is shown, and the facts the stubs interpolate
│   ├── config_files.py            # I14-I17: the .venastine/settings.json and mcp.json templates
│   ├── generator.py               # the ONE place that decides what /init does -- both shells call generate()
│   └── tui_commands.py            # /init registered into §16's slash registry
│
├── memories/                      # ROADMAP_v2 §21b: durable memory. Namespace package, mirroring skills/
│   ├── manager.py                 # scope resolution (D25/M12), the injection cap (M14), prompt_fragment() -- the ONE assembly point
│   └── tui_commands.py            # /memories, /forget registered into §16's slash registry (M15); since ROADMAP_v3 §59 /forget alone opens MemoryPickerScreen and confirms before it deletes
│
├── skills/                        # ROADMAP_v2 §19: skill system. Namespace package, mirroring agents/
│   ├── manager.py                 # SkillManager -- HOLDS NO STATE (K3): activate/deactivate take and return the active list; missing_tools (K2); prompt_fragment (K1)
│   ├── tui_commands.py            # /skill registered into §16's slash registry; since ROADMAP_v4 §155 an activation is recorded and `/skill usage` reports
│   ├── usage.py                   # ROADMAP_v4 §155 (SU1-SU6): the skill usage ledger
│   └── builtin/                   # D10 defaults, under CATEGORY FOLDERS (K4) -- category is derived from the folder, never authored
│       ├── security/cybersecurity-research.md
│       ├── crypto/cryptography-verification.md
│       ├── math/proof-writing.md
│       ├── math/numerical-methods.md
│       ├── math/formal-specification.md
│       ├── research/literature-review.md
│       ├── research/experiment-design.md
│       ├── research/statistical-inference.md
│       ├── research/reproducibility.md
│       ├── research/source-evaluation.md   # mirrors §45's own authority x relevance model deliberately, so the prose and the scorer do not teach two different things
│       ├── research/technical-writing.md
│       ├── software/code-review.md         # `software/` is the first category folder added since §19 shipped
│       ├── software/debugging.md
│       └── software/test-design.md
│
├── tui/                           # ROADMAP_v2 §16: the Textual shell. Hosts capabilities; owns none (D12 keeps the CLI first-class)
│   ├── app.py                     # the App -- worker, LoopEvent routing, slash dispatch, permission bridge, both ravens
│   │                              # X4: _snapshot() at tool_call_start and _write_file_diff() at a SUCCESSFUL tool_result -- the post-image is reconstructed from the call's own arguments, never read back
│   ├── widgets.py                 # ROADMAP_v3 §103: a Transcript follows only at its bottom and keeps a scrolled-up reader's place through a redraw (`following`, `keeping_place`), and is selectable (`render_line`'s offsets, `get_selection`)
│   │                              # X5: _render_diff -- every row padded and written with an explicit width=, or Strip.adjust_cell_length pads the tail UNSTYLED and the background stops where the text does
│   │                              # X3: MARK_PENDING / MARK_RUNNING / MARK_DONE / MARK_FAILED / MARK_STAGE -- one checklist vocabulary for TodoPanel and ResearchProgress, which had been spelling it two different ways
│   ├── markdown.py                 # what a markdown answer is made of -- tables, headings and the two inline marks
│   ├── meters.py                  # what a turn is COSTING while it is spent
│   ├── history.py                 # the prompts submitted this session, and where a walk back through them has got to
│   ├── diffs.py                   # §41 (X4-X6): what a `write`/`edit` changed, as the canonical text block `Transcript._entries` stores
│   ├── commands.py                # the TUI's instance of core/commands.py's registry, bound to the catalog (§89); §18/§19/§21/§24 bind their commands into it
│   ├── screens.py                 # ModalScreens: `AccountPickerScreen` (ROADMAP_v3 §137: /connect chatgpt's saved accounts and + Add another account), `ProviderPickerScreen` and `ProviderFormScreen`…
│   ├── themes.py                  # 14 themes -- the 8-theme neutral grid (dark/light x plain/red/green/blue) + 6 standalone tinted themes (matrix, nightmare, ember, midnight, glassy-lapis, paper) whose panels carry the identity
│   ├── preferences.py             # the remembered theme and /model pair -- a USER-tier store beside settings.json (~/.config/venastine/ui_preferences.json), never a write into it
│   ├── ravens.py                  # mascot art + the tool-name -> activity-state table
│   ├── hosted_driver.py           # ROADMAP_v3 §79 (HD13): Textual's web driver plus the three packets a hosted bridge sends back about a ModelScope sign-in, turned into app messages
│   └── app.tcss                   # styles, driven off theme variables rather than literals
│
└── tools/
    ├── base.py                    # ToolSpec -- the bundle every tool gets registered as; §47 adds `opens_thread`, DECLARED on the tool for grant_policy's reason, since two readers ask it (+ §15 available_check)
    ├── context.py                 # §15: ToolContext -- per-run tool restrictions (allowed_tools / approval_overrides / subagent_depth / spawn_targets). Data only; leaf module, no project imports
    ├── argument_check.py          # ROADMAP_v4 §153 (TE1-TE3): a built-in tool call's arguments against its own schema
    ├── error_templates.py         # ROADMAP_v4 §153 (TE4-TE5): the harness's own error results
    ├── isolation.py               # ROADMAP_v2 §31 (H2/H3): a wall clock for tool calls that can actually STOP the work
    ├── registry.py                # the ONLY file that imports both security.permissions AND every tool module. §15: context-aware schemas/approval_needed/dispatch, runtime unregister, D24 import-time check
    ├── url_supply.py              # ROADMAP_v3 §148 (UP1-UP6): whether an address the model asks fetch_url for appeared in the thread (the person's text, and the results of web_search, arxiv_search, fetch_url and read_source) or was composed
    ├── outside_text.py            # ROADMAP_v4 §173 (OT1-OT6): whether a shell command or a write or edit path carries a run of 16 characters or a host name from a search, fetched page, supplied file or MCP result, so the call asks first
    └── builtin/
        ├── _math_common.py        # shared safe-expression-parsing foundation for the 6 math tools
        ├── _net_common.py         # TTLCache, the response cache web_search.py and arxiv.py each had a copy of
        ├── _page_text.py          # ROADMAP_v3 §92, PT1/PT2: an HTML page's readable text, in two stdlib html.parser passes
        ├── _pace.py               # ROADMAP_v3 §135, AP1-AP3: requests to one service spaced and taken one at a time across threads and processes sharing a pace directory (VENASTINE_PACE_DIR, else ~/.config/venastine/pace)
        ├── _pdf_text.py           # §92, PT4/PT5: a PDF's text with pypdf, run ONLY in tools/isolation's killable child
        ├── _robots.py             # ROADMAP_v3 §136, RT1: a site's robots.txt read once an hour per origin through the URL policy and the tool meter, and matched by RFC 9309
        ├── web_search.py          # DuckDuckGo search. Batch 240 (§92 PT10): an empty search is an answer rather than a retried failure, a rate limit is reported at once, and a row carries no null date and a truncation flag only when true
        ├── fetch_url.py           # fetch a specific URL's content
        ├── get_time.py            # current UTC time
        ├── load_skill.py          # ROADMAP_v2 §14: view a skill's full body on request (progressive disclosure; view-only, activation is §19)
        ├── pin.py                 # ROADMAP_v2 §21a/D26: mark recent turns compaction-exempt. Ungated (thread-scoped, reversible) and ordinal (last_n turns), so MessageLog.id stays out of the neutral shape
        ├── forget.py              # ROADMAP_v4 §165: the model deletes one of its own memories, named by the label the harness gives it. Approval-gated and GRANT_NEVER like `remember` (FM1, FM5); off until `forget_memories` is on (FM4)
        ├── unfold.py              # ROADMAP_v4 §172 (FD4): returns the stretch behind a fold digest from the archive, the run's own thread only, paged like read. Ungated (read-only, thread-scoped), offered only while compaction_fold_digests is on; each call recorded in the thread's `unfolds` list
        ├── remember.py            # ROADMAP_v2 §21b: write a durable fact that outlives this conversation. APPROVAL-GATED (D26) where `pin` is not, and GRANT_NEVER in both grant paths (M17/#67) -- a memory outlives the thread and silently shapes conversations the user has not started yet
        ├── propose_skill.py       # ROADMAP_v4 §156 (SC1-SC8): the agent proposes a skill it learned, and a person approves the whole file before it is written
        ├── arxiv.py               # arXiv paper search, bounded in both directions (TECHNICAL_DEBT 41): `MAX_FEED_BYTES` streams and refuses an oversized feed
        ├── symbolic_math.py       # algebra, calculus, trig, arithmetic (SymPy)
        ├── linear_algebra.py      # matrices, vectors, low-order tensors (SymPy)
        ├── probability_stats.py   # descriptive stats + probability distributions
        ├── discrete_math.py       # number theory, combinatorics
        ├── logic.py                # propositional logic (NOT full proof-writing -- see its docstring)
        ├── geometry.py             # points, lines, circles, polygons, triangles
        ├── ask_user.py             # ROADMAP_v2 §23 slice 2: the question tool -- up to 4 options, multi-select, a written answer, and a "chat about this" escape. Asks through the INJECTED response_channel, not the approval bridge, so core/loop.py is untouched by it
        ├── todo.py                 # ROADMAP_v2 §23 slice 2: a model-maintained checklist, persisted per thread in extra_data (J14). WHOLE-LIST write (J13) -- one call replaces the list, so no item is ever addressed by name or index
        ├── file_ops.py             # ROADMAP §6: read/write/edit with path-dependent approval + markitdown
        ├── project_docs.py         # ROADMAP_v2 §24: read_project_doc / write_project_doc
        ├── read_source.py          # ROADMAP_v3 §113 (WT3): pages through the files the user supplied for THIS research run, as the harness read them; opens nothing, offered only where the run holds some
        ├── report_problem.py       # ROADMAP_v4 §164 (PB1-PB2): a research pass reports a problem with what it was given or could reach, once, and carries on; off by default
        ├── shell.py                # ROADMAP §7: shell execution via sandbox module. A command whose tokens name a protected segment always asks (below the mode gate, above the fallback opt-in and the capability rule)
        └── shell_sessions.py       # ROADMAP_v3 §49 (SS11): the seven tools over shell sessions
```

## 4. File-by-file contracts — what belongs where, and what does NOT

This section exists specifically because earlier drafts of this project put persistence logic, memory logic, and credential logic in the wrong files relative to each other. Read this before touching any of the files below.

### 4.1 The config layer — `config.yaml`, `config_schema.py`, `config.py`

Three files, one job. The values live in **`config.yaml`**; **`config_schema.py`** is
the only thing that reads it; **`config.py`** publishes the result as module
attributes for the 30 production modules that consume them. The full argument for
each value, and for the three rules below, is **`CONFIG_ARCHITECTURE.md`**.

**`config.yaml` — the values.** Every tunable setting, keyed by the lower-cased form
of the constant the code uses (`max_tokens` is `config.MAX_TOKENS`), plus the two
nested tables `tool_permissions` and `tool_approvals`. Comments say what a value
*does*; the history is in `CONFIG_ARCHITECTURE.md` so this file stays readable.

**Belongs here:** plain values. **Does NOT belong here:** anything derived. Two
values deliberately have no key at all — `OUTPUT_DIR`, which is composed from
`AGENT_OUTPUT_DIR` / `AGENT_WORKSPACE` in one expression with no branch, and
`WORKSPACE_DIR_EXPLICIT`, half of which is the *presence* of `AGENT_WORKSPACE` and
cannot be expressed in YAML at all. That value decides the PROJECT path, and since
batch 111 the file gets a say in it through an ordinary key: `workspace_is_project`,
OR'd with the variable's presence inside `derived_values(cfg)` so that `main()` still
asks one question (TECHNICAL_DEBT 28, closed). The key is an *input* to the derived
value, not a key *for* it — the other input is a variable no key can stand in for.

**Three rules about the file are load-bearing.**

- **ONE LOCATION, RESOLVED FROM `__file__`, WITH NO ENVIRONMENT OVERRIDE.** There is
  no user tier, no project tier and no `AGENT_CONFIG_FILE`. That absence is the
  security argument, not an oversight: `settings.json` refuses
  `shell_approval_mode`, `ensemble_models`, `critic_model` and `embedder_model` **by
  name** (R12, E2, G7, SQ7) because a project's `settings.json` beats the user's and
  arrives with a directory you cloned. A file that ships inside the harness, in
  exactly one place, carries none of that risk — and an override variable would hand
  it straight back. It would also read as the obvious sibling of `AGENT_ENV_FILE` and
  `APP_DB_PATH`; it is not, because those redirect *state* and this is a shipped
  asset. `test_config_yaml_resolves_to_exactly_one_place` pins it.
- **READ ONCE, AT IMPORT, WITH THE ENVIRONMENT FOLDED IN THERE.** `security/posture.py`
  depends on it: `config` binding at import is what makes `os.environ[...] = ...`
  unable to move the security posture, where anything reading `os.environ` at *call*
  time would follow the mutation (UN1, and batch 37's asymmetry).
  `tools/builtin/shell.py` validates the approval mode at its own import, so the
  values must be final before it runs. Nothing re-reads the file; an edit takes
  effect at the next launch.
- **EVERY FIELD IS REQUIRED, AND UNKNOWN KEYS ARE REFUSED.** No schema field has a
  default. A missing key, an unknown key, a duplicated key or a wrong type is a
  startup error naming the key. That is the D24 defect made impossible rather than
  merely fixed: `fetch_url` was registered and documented as working while having no
  `ToolPermissions` field, so `getattr(..., False)` denied every call to it for as
  long as the tool existed.

**`config_schema.py` — the schema and the reader.** The pydantic models, `CONFIG_PATH`,
the `ENV_OVERRIDES` table, the two derived values, `HARNESS_AUTHORITY_KEYS`, and the
factories that rebuild the two dataclasses.

**Belongs here:** the stdlib, `ruamel.yaml` and `pydantic`. **Does NOT belong here:**
any first-party import. `core/config_loader.py` imports `config_schema`, and `config.py`
imports it too — reaching back into `core/` from here is a cycle by a longer route,
and it would also cost `config.py` the leaf-adjacency that makes it safe for
`security/` to depend on.

The permission tables are the one place the split is subtle: the **field names** are
declared in Python, here, while the **booleans** come from the YAML. That is what keeps
D24's "every registered tool has a field in both tables" a build-time check rather
than a runtime surprise caused by an omission in a data file.

**`config_edit.py` — the catalogue and the writer** (batch 84). What each key takes
(generated from the schema's own `Field` constraints, so a range that changes there
changes what `/config` offers), what outranks it, the value grammar, the
comment-preserving round trip, and `RestartRequest`.

**Belongs here:** everything `/config` knows that is not drawing. It may import
`core/config_loader` where `config_schema` may not — nothing imports this module
back, so the cycle cannot form from this end. **Does NOT belong here:** anything
about a terminal, and anything that applies a change to a running process.

**Two values per key, and keeping them apart is the point** (batch 85). `KeyRow.in_file` is what `config.yaml` says — what `/config` edits and what the next launch will read — and `in_session` is what this process is running, bound at import and never re-read. A write moves the first without moving the second, so `pending` is the difference, and every number `/config` shows is the file's. One field for both was the defect: the panel, the `(was …)` on a write and the authority modal all reported the LAUNCH value while the write went against the file, so a second change to one key in one session named the wrong value as the one it replaced. `model_name` carries a third fact beside both: the remembered `/model` pair, shown as `remembered` in the panel and expanded into the running sentence by `explain()` — the store is the one tier `catalogue()` cannot otherwise see, and the file/session pair alone reads as the whole precedence.

**A THIRD VALUE FOR A COMPACTION KEY, and `in_session` is not it** (batch 111, TECHNICAL_DEBT 12). `config.COMPACTION_*` is bound at import from `config.yaml`, and the settings.json merge happens inside `core/config_loader.effective_compaction` -- it never reaches the `config` module at all. So for those rows the value in force is a third thing and `in_session` is the file's number wearing the session's name. `explain()` reads the settings tier directly for that sentence; a test asserts the two differ, and asserts that they differ, so it cannot go quiet if `config.yaml` ever ships the number it uses.

**Where a settings value came from is recorded, not recomputed** (batch 111). `_load_merged_settings` returns `(values, sources)` in one pass, because that is the only moment the user and project tiers are distinguishable -- afterwards the merge has destroyed the distinction, which was the whole of TECHNICAL_DEBT 12. `settings_sources()` exposes it per dotted key, `compaction_sources()` walks `effective_compaction`'s own ladder to name `config.yaml` / `user` / `project` / `override`, and both halves come out of one shared `_compaction_merge` so a provenance report cannot disagree with the value it describes.

`pending` excludes an environment override exactly, and needs no startup snapshot to do it: for the five keys with a variable the two legitimately differ from launch, and for every other key they were equal at launch by construction, so a difference IS a change made since. The parsed document is cached on `(mtime_ns, size)` because `catalogue()` runs on every keystroke the panel sees; `write()` clears it outright, since `16000` and `18000` are the same size and two writes inside one filesystem tick would otherwise be invisible.

**`config_update.py` -- the merge that survives an `npm update`** (batch 86). `config.yaml` ships INSIDE the package, and npm replaces a package directory wholesale rather than merging it -- measured with `npm pack` and two installs into a scratch prefix, where an edited `max_tokens: 31337` came back as the shipped `16000`. Moving the file to the home directory would fix that and give away the security property the one-location rule exists for, so the file stays put and this module puts the user's values back into it. `~/.config/venastine/config-state/` keeps the pristine copy of the version that was installed and a mirror of the user's own file; deviations are the one against the other, re-applied onto whatever npm has just written. Keys the user never touched therefore adopt the new version's defaults, and keys the new version ADDS need no code at all -- the merge starts from the new file, so they are already there.

**The state is keyed by the install** (batch 87): `config-state/<12 hex of sha256 of the install directory>/`, the way `runtimePaths()` in the launcher is already keyed by version and requirements hash. One flat directory had a global npm install, a local one and a checkout sharing a single mirror, and whichever ran last overwrote the others' saved settings. The slug is computed HERE AND NOWHERE ELSE -- `installs.json` is how the launcher's doctor line finds it -- because two languages agreeing about a hash by inspection fails silently, writing the mirror where the merge does not look.

Three properties are easy to lose and were each measured. **The mirror is refreshed only after the version check**, because copying `config.yaml` over it first overwrites it with the file npm just replaced -- which is why batch 87 moved the post-session copy out of the launcher and into `--mirror`, where the same guards apply. **A container is restored with the prose that follows it**: ruamel anchors the text after a block sequence to that sequence's LAST INDEX, so replacing the node deleted a section banner and an AUTHORITY note from the file, silently, while every scalar restored cleanly. **Nothing here can stop a launch** -- every failure is a printed report, `main()` returns 0 whatever happened, and the launcher does not check its status.

**Nothing is recorded until the write it describes has happened** (batch 87). `shipped.yaml` used to be copied down before `config_edit.write()`, so a write that raised left the baseline advanced while `version` still named the old release -- and the retry then read every default that had changed between the two as a user edit and pinned it forever, on top of the original failure.

Three further rules. A proposed change is validated as the BYTES it will become — dumped,
re-read through `config_schema.load(path=...)`, which is the candidate seam batch 83
built: no environment overlay, no cache, so a file missing `db_path` is refused even
in a shell where `APP_DB_PATH` would have covered for it. The write preserves
everything it did not change, measured — load and re-dump reproduces all 28,177
bytes, so a one-value change is a one-line diff and the 600 lines of comments
survive. And nothing here applies a change in place: `config.py` binds at import and
`security/posture.py` depends on that (UN1), so a reload would leave the frozen
posture disagreeing with the file it came from.

**`config.py` — the module attributes.** Reads the schema once and binds the values as
plain globals. It is not a file to edit, and nothing a person reads names it: a message
names `config.yaml` and the lower-case key (batch 257; AGENTS.md's Conventions).

**Belongs here:** the `config_schema.load()` call, the `globals().update()`, and the two
dataclass bindings. **Does NOT belong here, and this is §4.1's original rule
unchanged:** any function that reads these values and makes a decision, any `if`/`else`
that changes behaviour, any `os.environ` read. The environment handling moved to
`config_schema.py` rather than arriving here. If you are about to write a function in
this file, stop — it belongs in whichever file consumes the setting.

The globals are **plain and mutable, and bound eagerly rather than through a module
`__getattr__`.** Four access patterns depend on that and a lazy proxy breaks at least
one of each: `monkeypatch.setattr(config, ...)`, a bare `config.X = v` (an autouse
fixture in `tests/conftest.py` does this for every test in the suite),
`mocker.patch.dict(config.__dict__, {...})`, and `getattr(config, "<NAME>", default)`,
which must raise `AttributeError` rather than `KeyError` for a name that does not exist.

`ToolPermissions` / `ToolApprovals` stay **real dataclasses**, rebuilt from the schema
with the YAML's booleans as field defaults — not the pydantic models themselves,
because `security/permissions.py` calls `config.ToolPermissions()` with no arguments on
every check, ~25 test sites mutate an instance and then swap this module's attribute for
a factory returning it, and `tests/test_docs_consistency.py` enumerates `vars(instance)`
to check README's approval table names every registered tool. A frozen pydantic model
satisfies none of those.

**Two YAML parsers in the tree is deliberate.** `pyyaml` parses agent/skill frontmatter
in `core/config_loader.py`, where nothing is written back and ~70 tests pin the
behaviour; `ruamel.yaml` is here for the half `pyyaml` cannot do, which is preserving a
hand-authored file's comments across a *write*. The import path uses `typ="safe"` — which
also refuses `!!python/...` tags in a file that decides the tool permissions — and the
round-trip parser is what a future config editor needs. Do not unify them.

### 4.2 `credentials.py` — LLM provider keys ONLY

**Belongs here:** `load_provider_data()`, `save_credentials()`, `load_credentials()` — all operating on `providers.json`, a structured JSON file keyed by provider name (`OPENAI`, `ANTHROPIC`, ...), each entry holding `API_URL` / `API_KEY` / `is_v1_compatible`.

**Does NOT belong here:** any key that isn't for an LLM provider client (`core/client.py`'s `api_initialization`). A GitHub token, an NVD API key, a weather API key — none of these are LLM provider credentials, and none belong in `providers.json`. Those go through `env_secrets.py` instead (§4.3).

**Consumers:** only `core/client.py` (`api_initialization()`) reads from this.

**An empty `API_KEY` on an `is_v1_compatible` entry is sent as `core.client.KEYLESS`** (batch 258). A local OpenAI-compatible server legitimately takes no key, which `missing_key_message` has always said, but openai 3.x refuses `api_key=""` while the client is being built, in its own words about `OPENAI_API_KEY` -- measured on 3.45.0. Only an empty key is replaced; ANTHROPIC, which has no local case, is still refused by `empty_key_refusal`.

### 4.3 `env_secrets.py` — misc TOOL keys ONLY

**Belongs here:** `get_env_secret(key, required=True)`, reading from `.env` via `python-dotenv`. READ at the call, never LOADED: the process environment answers first, nothing is written to `os.environ`, and the file cannot supply an `AGENT_*` or `VENASTINE_*` name (A70, batch 160). Single flat name→value secrets that one specific tool needs (a GitHub token for a future GitHub tool, an NVD/NIST key for a future CVE-lookup tool), and since batch 288 the OpenAlex key the scholarly lookup sends (`OPENALEX_API_KEY`, ROADMAP_v3 §107, OA1).

**Does NOT belong here:** LLM provider credentials (those are `credentials.py`'s job, structured differently and consumed differently). Do not add provider URL/compatibility metadata here — if a secret needs more structure than "one name, one value," it's a sign it should be modeled more like `providers.json`, not shoehorned into `.env`.

**Consumers:** individual tool files, at the point they need a specific external service's key (e.g. a future `tools/builtin/github_lookup.py` would call `get_env_secret("GITHUB_API_TOKEN")`). The one shipped consumer is not a tool: `core/reasoning/scholar.py` asks for `OPENALEX_API_KEY` once per lookup object, at its first request, and only while `scholar_lookup` is on.

### 4.4 `database.py` — the CONNECTION only

**Belongs here:** `engine` (the SQLAlchemy/SQLModel engine object, built once from `config.DB_PATH`), and `create_db_and_tables()` (calls `SQLModel.metadata.create_all(engine)`), and the per-connection pragmas concurrent writers need (§47 NA18).

**The pragmas are here for this file's own reason.** WAL and the busy timeout are properties of the CONNECTION, not of any table, so they sit beside the engine and `storage.py` never learns they exist. They arrived with §47 slice 8, which is the first time two writers could be in flight at once — measured at the real engine: three concurrent writers do not lock, eight do, and WAL removes that while being about twice as fast at three. Registered on `connect` rather than run once at import, because the pool opens connections over the life of the process; and guarded by an `isinstance` check on a real SQLAlchemy `Engine`, because the suite stubs `sqlmodel` before collection and an `except` there would have swallowed a genuine misregistration in production too.

**Does NOT belong here:** any table class (`ConversationThread`, `MessageLog`, or any future table). Does NOT belong here: any function that reads or writes a row. This file has zero awareness of what data exists — only how to connect to wherever it lives.

**Why this matters:** if you ever swap SQLite for Postgres, or add a test database, this is the ONLY file that changes. `storage.py` doesn't know or care what `database.py`'s connection details are, it just imports `engine`.

**Location note:** this file lives at the **project root**, not under `core/`. `storage.py` also lives at the project root, as a sibling — not under `core/`. This was a real bug earlier (an import expected `core.storage`, the file was actually at the root) — don't reintroduce it.

### 4.5 `storage.py` — the SCHEMA and CRUD only

**Belongs here:** `ConversationThread` / `MessageLog` (SQLModel table classes), `create_thread()`, `get_thread()`, `save_message()`, `get_session_history()`, `list_threads()`. This file owns the JSON encode/decode needed to fit structured message content into a text column — callers pass and receive plain Python objects and never need to know JSON is involved. `list_threads()` returns threads ordered by `created_at` descending for CLI/TUI thread browsing; `core/memory.py` does NOT call it.

**§27 added `ConversationThread.kind` and the `THREAD_KIND_*` vocabulary here**, beside the table that stores it — plain strings rather than an Enum, so an unmigrated row reads back as data instead of raising. `list_threads(kind=...)` filters in SQL and defaults to conversations only; `kind=None` returns everything. It also carries a `preview` of each thread's first user message, read from the ARCHIVE for the same reason replay is (T3). What a *kind* MEANS is not this file's business — `core/loop.py` decides which one a run creates, and `core/reasoning/pipeline_storage.py` owns the one-time classification of pre-§27 rows, because that signal is a pipeline fact.

**Does NOT belong here:** any notion of "the current conversation" or "what the agent loop is doing this turn" — that's `core/memory.py`'s job. `storage.py` has no concept of an active run; it only knows how to durably read and write rows given a `thread_id`.

**Naming note:** there is no `user_id` anywhere in this schema. This app runs one database per local user, so every row in a given database already belongs to the same person — a column that never varies within its own table provides no information. Do not add `user_id` back without a concrete reason (e.g. genuine multi-profile support within one shared local install).

### 4.5b `json_store.py` — how a small user-tier JSON file is read and written

**Belongs here:** the temp-file-plus-`os.replace` write (with an optional mode
for the temp file), and the fail-soft versioned read. Mechanics, and nothing
else.

**And a TEXT writer since batch 146,** which is why both public writers now sit
over one private `_replace_through_temp`. `write_text_atomic` is the fifth
consumer and the first that is not a JSON store: the file tools reach it for a
reason the four stores do not have, which is that `os.replace` replaces a NAME
rather than following it. `os.path.realpath` cannot see a hardlink -- a hardlink
is not a link to anything, it IS the file -- so no containment test can stop a
write through a hardlinked name, and a measured `write` through one put an
`mcpServers` object into a protected `settings.json` whose direct spelling is
refused. It also defaults to `newline=""` where the JSON path keeps
`newline=None`, because the stores' bytes on disk were written through the
translating default and rewriting four of them to no end is worse than the
inconsistency; the file tools want the opposite and say so there. The two
callers disagreeing about exactly one thing is why that is a parameter.

**And the project loader's reads since batch 219** (#214). `read_regular_text`
is the one way a cloned project's content is read: the trust prompt's listing
(the hub, `settings.json`, `mcp.json`, every agent and skill), `initialize`'s
hub and settings reads, and `mcp_client`'s `mcp.json`. It opens non-blocking
and refuses anything `fstat` does not call a regular file, because git carries
a symlink and `/dev/zero` is on every POSIX machine: measured, the listing read
a skill linked to it until a 1 GiB cap raised MemoryError, before any grant. The
refusal is an OSError, which every one of those readers already reported or
skipped. **And `DestinationInUse`** (#242): a rename refused because another
program holds the destination open raises this `PermissionError` subclass,
telling the user to close it, where a read-only destination's identical
WinError 5 stays a plain `PermissionError`. An `r+b` probe tells them apart.

**Does NOT belong here:** anything about what a store MEANS. Six callers use
it and they disagree on purpose — `core/workspace_trust.py` is unversioned,
fails CLOSED and raises on a failed write; `mcp_client/config.py` carries F3's
legacy-v1 re-ask arm; `core/model_windows.py` and `tui/preferences.py` fail
soft and WARN. Each keeps its own module, path, `STORE_VERSION` and error
policy, argued where it lives.

**Why the project root.** `core/model_windows.py` is read by
`core/compaction.py`; `tui/preferences.py` states it imports nothing from
`core/`; `mcp_client/` and `security/` each document a reason not to reach into
`core/` either. A root module is the one place all four already see, like
`config`, `storage` and `credentials`.

**What it fixed on the way in.** Three of the four wrote atomically and each
spent four to eight docstring lines explaining why a truncate-then-write is
unacceptable. The fourth — `mcp_client`'s, which stores a record of CONSENT —
used a bare `open(path, "w")` and said nothing. Sharing the write is what makes
that stop being a convention four comments long with one copy not following it.

**And batch 108 found the same shape twice more, outside the four.**
`credentials.py` and `security/secrets.py` each kept a private
`os.open(..., O_TRUNC)` over the live file — the two stores in this project
that hold credentials, and the last two still carrying the pattern this module
exists to delete. `providers.json` is the worse of them: it is in use for every
user who has ever saved a key, where the secrets store is opt-in. Routing them
here also made a path SHAPE matter for the first time — `LLM_PROVIDERS_FILE`
defaults to a bare relative name, `os.path.dirname` of which is `""`, and
`os.makedirs("")` raises — so the helper now guards that, and sweeps its temp
file when a write fails.

### 4.6 `core/memory.py` — the ACTIVE conversation state only

**Belongs here:** `ConversationMemory` — `add_user_message()`, `add_assistant_message()`, `add_tool_result()`, and the `.messages` property. This is what the agent loop reads from directly, every turn, to build the next model call.

**Does NOT belong here:** any SQL, any table class, any provider-specific message shape (Anthropic content blocks, OpenAI tool_calls arrays). This file stores and returns a **provider-neutral** shape:

```python
# user turn
{"role": "user", "content": "text"}

# assistant turn
{"role": "assistant", "text": "...", "tool_calls": [
    {"id": "...", "name": "...", "input": {...}}, ...
]}

# tool result turn (one entry per individual tool result)
{"role": "tool", "tool_call_id": "...", "content": "..."}
```

`add_assistant_message()` takes the normalized `ModelResponse` from `core/client.py` directly (`.text`, `.tool_calls`) — never a raw provider SDK object. If you find yourself writing `response.raw.content` or anything provider-specific inside this file, stop: that reach-through was a real bug, already fixed once, and the translation belongs in `core/client.py` instead.

**Relationship to `storage.py`:** `ConversationMemory.__init__` calls `storage.create_thread()`/`storage.get_thread()` to start or resume a thread, and every `add_*` method calls the matching `storage.save_message()` — write-through persistence, not a separate sync step. `core/memory.py` is the ONLY file that calls into `storage.py` for conversation data.

**Resume-shape fix (ROADMAP §3 + §1):** `core/memory.py`'s `add_assistant_message`/`add_tool_result` persist only the role-specific payload to `storage.save_message` (never the whole neutral entry dict, which would redundantly re-wrap `role` inside `content`), and `storage.get_session_history` reconstructs the exact neutral shape directly, per `msg.role`. A resumed turn is therefore identical to a freshly-written one for every role, with no separate normalization step in `core/memory.py` at all. (An earlier version fixed this with a read-side special case for `role == "assistant"` only — the identical bug in the tool row went uncaught for a time as a result; fixing what gets written, once, closes this for every role rather than one at a time.) Without this, `_messages_for_provider()` would see different shapes depending on whether the thread was just created or resumed — and ROADMAP §3's JSON-retry path (which re-enters a thread via `continue_conversation`) would break silently. Tests: `test_memory_write_through.py` asserts the uniform shape for both the assistant row and the tool row; `test_json_retry.py::test_resumed_history_contains_failed_assistant_turn` proves the failed-malformed turn is visible to `_run` after resume.

### 4.7 `core/client.py` — ONE model call, and the ONLY place provider formats exist

**Belongs here:** `api_initialization()`, `call_model_stream()` (the one model call, with three provider streaming implementations), `ModelResponse`/`ToolCallRequest` (the normalized shapes), the `StreamToken` type (`text_delta` / `final_response`), and the two translation functions `_tools_for_provider()` / `_messages_for_provider()`.

**Does NOT belong here:** any looping/retry logic, any tool dispatch, any conversation-level bookkeeping. This file answers exactly one question — "given neutral messages, a system prompt, and tool schemas, make one call and hand back a normalized response" — and nothing else.

**The two translation functions are the crux of multi-provider support.** `_tools_for_provider()` converts tool schemas (always authored in Anthropic's native shape by every tool's `TOOL_SCHEMA`) into whatever the target provider expects. `_messages_for_provider()` does the same for conversation history. If you add a new provider, these two functions are what you extend — nowhere else.

**Anthropic vs. OpenAI vs. Google, the load-bearing differences to remember:**
- System prompt: Anthropic takes it as a dedicated `system=` parameter, never a message. OpenAI wants it prepended as a `{"role": "system", ...}` message. Google uses `system_instruction` inside `GenerateContentConfig` — a third distinct pattern.
- Tool results: Anthropic batches every tool result from one turn into a SINGLE user message with multiple `tool_result` content blocks. OpenAI wants one separate `{"role": "tool", ...}` message per result. Google wraps each result in `Content(role="user", parts=[Part(function_response=FunctionResponse(name=..., response=...))])` — the function name must be looked up from the assistant message that made the call (the neutral shape doesn't carry it).
- Assistant role name: Anthropic and OpenAI use `"assistant"`. Google uses `"model"` — NOT `"assistant"`.
- Token limit parameter: OpenAI's Chat Completions API uses `max_completion_tokens`, not the deprecated `max_tokens` (which reasoning/o-series models reject outright). Google uses `max_output_tokens` inside `GenerateContentConfig`.
- Response parsing: Anthropic iterates `response.content` blocks by `.type`. OpenAI reads `response.choices[0].message`. Google iterates `response.candidates[0].content.parts` — `response.text` raises `ValueError` when function_call parts are present, so parts must be parsed manually.
- Tool call IDs: Anthropic and OpenAI always provide an `id` on tool calls. Google's `FunctionCall.id` is optional (defaults to `None`) — `call_model_stream` generates a UUID when missing.
- **A stream request that brings back no reply raises `NoReply`, in all four branches (ROADMAP_v3 §126, NR1-NR4).** Three shapes, each measured on the pins over a mock transport. An answer whose content type is not `text/event-stream` and that delivers nothing is refused with its status, its type and up to 300 redacted characters of its body -- the openai SDK parses a `stream=True` body as events whatever the type says, so an OpenAI-compatible gateway's 200 `application/json` answer, `{"code":"-1","respCode":"Connection prematurely closed BEFORE response"}`, was zero chunks and an empty `ModelResponse`. `_keep_what_is_read` copies the first 64 KiB of the decoded body as the SDK reads it, through `response.iter_bytes` on the `response` the openai and anthropic streams expose; a server that streams real events under the wrong type still streams, which is the owner's rule that the fix refuse nothing that was not refused before. The effort resend records nothing on such an answer. A stream that delivered nothing is refused: no chunk, no event (anthropic raised a bare `AssertionError` for it), or, on Google, no chunk carrying a candidate, a rule that reads no header because google-genai hands headers over only on a parsed chunk and the real API's was not measured. And a reply the provider withheld with nothing kept is refused naming its word: `content_filter`, anthropic's `refusal`, Google's content finish reasons or a prompt `block_reason` with its message, the Responses API's `content_filter`. All three sit ABOVE D21, so an empty stream is not reported as missing usage. `NoReply` is a RuntimeError with no `status_code`, which is what makes `provider_errors.is_transient` refuse to retry it (NR4): the same thread gets the same answer, and every turn after sends that content again.
- **A model that refuses the output ceiling is sent what fits, once (ROADMAP_v3 §127, OC8).** `max_tokens` ships at 32,000, sent unclamped as each provider spells it, so a refusal that names the ceiling -- a stated cap, a prompt and ceiling over the window -- is read by `provider_errors.lower_ceiling` and the request made once more with what fits, through `_open_lowering` in all four branches: anthropic's stream manager entered through an `ExitStack`, google-genai's generator primed (`_Primed`) so its request is made before the read loop. A stated cap is kept for the session (`ceiling_for`), a window fit is not, and the response carries the figure it was sent (`ceiling`).
- **The empty assistant turn is not a provider difference — it is dropped before the split (#13, #36).** A turn with neither text nor tool calls (a truncation, an empty pass response, a reply the loop asks about since ROADMAP_v3 §126 -- and, before §126, a safety filter, which raises now where the provider says so) is persisted by D20, so it reaches translation on every resume of that thread. It used to produce `content: null` on OpenAI, `content: []` on Anthropic and a skip on Google, from one neutral input; only Google was guarded, and only because Google was the provider under debug when it surfaced. `_is_empty_assistant_turn()` now filters it once at the top of `_messages_for_provider`, and Google's local `if parts:` was removed so there is one rule rather than two. **Both halves must be empty** — an empty text WITH tool calls is a legitimate tool-call-only turn, and dropping it orphans the `tool_result` that follows. The filter can leave two consecutive `user` messages, which is the shape Google's branch always produced here.

**Google Gemini (ROADMAP §9):** fully implemented. `_tools_for_provider` wraps schemas in `Tool(function_declarations=[FunctionDeclaration(...)])`. The raw `input_schema` dict does **not** auto-convert to `types.Schema` — it validates against it, and `Schema.model_config` is `extra="forbid"`, so a JSON Schema key the pinned SDK has no field for is a `ValidationError` rather than something ignored. This sentence claimed the opposite until batch 132, and the branch had never built a request: `probability_stats`' `Optional[dict[str, float]]` renders an `additionalProperties`, so the one list comprehension over every schema refused all 15 and no model call on GOOGLE could be made at all. `_reduce_for_google` now drops keys the SDK cannot carry and flattens `anyOf: [X, null]` to X plus `nullable`, with the accepted-key set read off the SDK at call time rather than written down. `_messages_for_provider` builds a `{tool_call_id: name}` lookup from assistant messages for `FunctionResponse.name`. `call_model` calls `client.models.generate_content(...)` with `GenerateContentConfig(system_instruction=..., tools=...)` and parses parts manually.

**Streaming (ROADMAP §13, extended by §38):** `call_model_stream()` is a generator yielding `StreamToken(text_delta=...)` for incremental text, `StreamToken(thinking_delta=...)` for incremental reasoning, and a terminal `StreamToken(final_response=ModelResponse)`. Four implementations which must agree with each other about the `ModelResponse` they produce for the same inputs: Anthropic iterates `client.messages.stream(...).text_stream` then `get_final_message()`; Google iterates `generate_content_stream(...)` chunks (accumulating text + function_call parts, usage from the last chunk's `usage_metadata`); OpenAI-compatible iterates `chat.completions.create(..., stream=True)` chunks, accumulating tool-call `arguments` AND `name` fragments by `index` (both are split across deltas on some providers — a last-write-wins `name` corrupts the tool name). The ChatGPT plan (ROADMAP_v3 §83) iterates `responses.create(..., stream=True)` events, dispatched on `type` alone, because the openai SDK parses an event it does not know as the wrong class. **D21 usage-or-raise:** `supports_stream_usage` is read once from `providers.json` at the top; ALL FOUR branches raise if the flag is true but the stream completes without usable usage (a silently-zero budget would disable `max_total_tokens` and §21's compaction trigger). **Since batch 147 the rule and the reads are one function each** (`_stream_usage`, `_token_count`), and the rule covers a count that is PRESENT and not a number -- §64's A20. The Google branch's `getattr(usage_meta, "candidates_token_count", 0)` never fired its default, because on the pinned `google-genai` every usage field is `Optional[int] = None` and a bare usage object is truthy; `usage` then carried None, `None != 0` so the guard stayed quiet, and `core/loop.py`'s `usage_in + usage_out` died three layers from the cause. The other two branches are not exempt despite annotating those fields `int` and REQUIRED: both SDKs parse wire JSON through pydantic's `construct`, which skips validation, so the annotation states what the server promises rather than what the object holds -- `tests/test_sdk_conformance.py` asks the real packages, including anthropic's own accumulator, which guards `input_tokens` with `is not None` against its own `int` annotation. `_stream_usage` returns two ints always, which is why nothing downstream needs a guard of its own -- and since ROADMAP_v3 §97 it returns them with the names of any it coerced (`ModelResponse.usage_unreported`, for `/usage`), plus each branch's cache counts under one spelling (`cache_read_tokens`, `cache_write_tokens`) only when reported. Input is the whole prompt on every branch: the Anthropic SDK reports its cached part apart, so that branch adds it (UF5). Google's output is candidates plus thoughts (UF2). This paragraph used to exempt Anthropic on the reasoning that `get_final_message()` always carries usage -- audit #40 closed that, since it is exactly the assumption D21 exists because nobody can verify it from inside, and it left the one provider whose example config ships the flag `true` as the one provider where setting it did nothing. **The flag does not gate whether TEXT streams**: every branch yields deltas regardless of it, which §38 records because it is the first place someone chasing streaming latency looks.

**§38's thinking capture, and §44's record of it.** Anthropic iterates the `MessageStream` instead of `stream.text_stream` (one shared underlying iterator, so a caller gets text or both kinds, never text plus thinking) and matches the SDK's synthetic `TextEvent`/`ThinkingEvent`; the OpenAI-compatible branch reads `reasoning_content` or `reasoning` off the delta, which arrive only because `ChoiceDelta` is `extra="allow"`. Google is deliberately unchanged and yields none. Thinking never joins the accumulated TEXT, so `ModelResponse.text` is byte-identical to the pre-§38 one.

**`display: "summarized"` is sent explicitly (§44).** Its default is `"omitted"` on Fable 5, Opus 5, Opus 4.8/4.7 and Sonnet 5, which streams thinking blocks with EMPTY text -- so §38 rendered nothing at all on Anthropic for its whole life, invisibly, because the OpenAI-compatible branch is unaffected.

**`ModelResponse.thinking` carries `{provider, model, blocks}` (§44 WS3/WS4).** The blocks are the PROVIDER'S, read off `get_final_message()` and `model_dump()`'d field for field, because an Anthropic block's `signature` is what the model verifies against its own state -- a record rebuilt from the display deltas would be unsigned. They are persisted in `MessageLog.thinking` and echoed back by `_messages_for_provider` gated on the `(provider, model)` pair, leading the assistant content array; the OpenAI-compatible echo is opt-in per provider (`echoes_reasoning`). A turn that produced none records `None`, so nothing about a pre-§44 thread changes. Both SDK shapes are asserted against the real pinned packages in `tests/test_sdk_conformance.py`, per D22. A stream that completes without yielding a terminal token is an error, raised by `_run()` — that contract used to belong to `collect_response()`, and moved with the code when §33 deleted it.

**Sampling and reasoning effort (ROADMAP_v2 §16):** two more translate-at-the-boundary helpers, for the same reason the other two exist — the providers disagree.

- **`_sampling_kwargs(provider, model, temperature, effort)`** returns `{}` when the model rejects sampling parameters (`config.MODELS_REJECTING_SAMPLING_PARAMS`), logging at WARNING rather than dropping silently. Current Anthropic models removed `temperature`/`top_p`/`top_k` outright; Sonnet 5 rejects non-default values; Gemini 3.6 Flash and 3.5 Flash-Lite ignore them. On `OPENAI` it also drops one whenever the `effort` being sent is not `none`, OpenAI's own rule for its reasoning models (ROADMAP_v3 §87, A82). This is what made ROADMAP §10's ensemble mode unrunnable against the default model — see §11.
  **Since §10's revisit, nothing in the harness passes a `temperature`.** Ensemble mode was the only caller; diversity now comes from a roster of different models. This function and the `temperature` threading through `core/loop.py` are kept as a **backstop**: they are the boundary the next caller wanting sampling variation will meet, and the WARNING is how that caller finds out it cannot have it. Deleting them as dead code restores the silence that made §10's defect invisible.
- **`_thinking_for_provider(provider, effort)`** — Anthropic gets `output_config.effort` + `thinking: {type: "adaptive"}` (`budget_tokens` was removed and 400s); OpenAI-compatible gets `reasoning_effort`; Google gets an integer `thinking_config.thinking_budget`. **`effort=None` sends nothing on every provider**, and that is load-bearing: `reasoning_effort` is rejected by OpenAI-compatible non-reasoning models and adaptive thinking by pre-4.6 Anthropic models, so silence is the only universally safe value.
- **`context_window_for(client, provider, model)`** — **queries** the provider for its context window, returning `(window_or_None, authoritative)`. Anthropic is a cache hit off the effort query's own `models.retrieve` (`max_input_tokens` rides on the same `ModelInfo`, so it costs no extra call); Google reads `input_token_limit`; every v1-compatible provider goes through one alias sniff over `.model_extra`, which works because `openai.types.Model` is `extra="allow"`. A query that RAISED is warned and not cached (#35's rule — one transient error must not suppress the query for the life of the process); a query that succeeded and reported nothing IS cached, because that is a real answer. `known_context_window(provider, model)` is the cache-only read `core/compaction.py` uses, which is what lets it ask without holding a client.
- **`effort_levels_for_model(client, provider, model)`** — **queries** Anthropic (`capabilities.effort` on the Models API) so a newly released Anthropic model needs no manual entry, and falls back to `config.MODEL_EFFORT_LEVELS` for providers with no capability endpoint, logging at WARNING on the fallback path (§21's `MODEL_CONTEXT_WINDOWS` posture). Cached per `(provider, model)`. Returns `[]` when the model supports no effort control, which callers must treat as "offer no picker, send no parameter".
- **`_google_supports_thinking_budget()`** — the old pin, `google-genai==1.0.0`, shipped a `ThinkingConfig` carrying only `include_thoughts`, so Google reported no effort levels. The pin is 2.29.0 since batch 172 (ROADMAP_v3 §82), and 2.32.0 since batch 234; both carry `thinking_budget`, so this answers True and Google effort is on. The installed SDK is still inspected once rather than assumed: D22's don't-assume-a-dependency's-shape rule, applied a second time.
- **Thought signatures (ROADMAP_v3 §82)** — the GOOGLE stream records each function call's `thought_signature` in `ModelResponse.thinking`, one block per call; `_google_signatures` hands it back to the model that wrote it, and `_GOOGLE_FOREIGN_SIGNATURE` stands in on the first call of a turn another model wrote. `_google_schema_keys` narrows the SDK's `Schema` fields to `_GOOGLE_SCHEMA_VERIFIED`, because 2.29.0's `additional_properties` is refused by the Gemini API.

### 4.8 `core/loop.py` — the shared call-dispatch-repeat control flow

**Belongs here:** `RunAgentLoop` with one internal `_run()` method that THREE public entry points call — `run_agent_conversation()` (regular chat), `run_deep_research_mode()` (one research pass, fresh thread), and `continue_conversation()` (ROADMAP §3 — re-enter an existing thread with a follow-up user message). None of the entry points reimplement the loop; each configures `_run()` differently (system prompt, thread lifetime) and lets it do the actual work. ROADMAP §13 makes `_run()` a **generator** yielding `LoopEvent` objects (from `core/events.py`); the three public wrappers stay synchronous by draining it through `run_to_completion()`, so every existing caller still gets a `ModelResponse`. `_run()` also accepts an optional `permission_channel` (a `queue.Queue`) for the TUI approval flow.

**Does NOT belong here:** anything provider-specific (that's `core/client.py`), anything about which tools exist or are allowed (that's `tools/registry.py` + `security/permissions.py`), anything about claim-level pipeline state (that's `core/reasoning/`).

**The stop conditions, all live in `_run()`:**
1. **Task complete** — the model's response has no tool calls. `stop_reason = "complete"`. One exception since ROADMAP_v3 §95: a response with readable reasoning and neither text nor a tool call is asked about ONCE per run, through a harness row that opens no turn (`storage.starts_turn`), and the loop takes another step. A second such response, or one on the last step, completes with a notice saying so. Since ROADMAP_v3 §126 (NR5) a BARE empty response -- no text, no readable reasoning, no tool call -- takes the same path in its own words and shares the one ask; a stream that delivered nothing never reaches here, because `call_model_stream()` raises `NoReply` for it.
2. **Max tool-call turns** — `max_steps` loop iterations exhausted (each iteration = one model call, regardless of how many tools that single call requested). `stop_reason = "max_steps_reached"`.
3. **Cumulative token budget** — running total of input+output tokens across every call in this `_run()` invocation meets or exceeds `max_total_tokens`. Checked immediately after each call; if exceeded, the loop returns immediately WITHOUT dispatching that response's pending tool calls or making another call. `stop_reason = "token_budget_exceeded"`.

4. **The output ceiling** (ROADMAP_v3 §104, batch 289) — a response with no tool calls that the provider says its output ceiling ended, which `call_model_stream()` maps from four spellings to `ModelResponse.finish_reason == "length"`. `stop_reason = "max_tokens"`, named for the config key. Read before §95's ask: a response that spent the ceiling reasoning would spend the ask the same way. A response cut with a tool call takes the next step, the cut call answered with §33 W4's error (on Anthropic since §104, whose SDK otherwise hands back a cut call's partial input as if whole).

`ModelResponse.stop_reason` is set by `_run()`, never by `call_model_stream()` — the call boundary doesn't know about steps or budgets, only about making one call. `finish_reason` is the opposite: it is the provider's, so `call_model_stream()` sets it and `_run()` only reads it.

**Always-persist behavior (ROADMAP §3 fix):** `memory.add_assistant_message(response)` is called immediately after the stream completes and the token count is updated, BEFORE any branching on stop conditions. Earlier drafts called `add_assistant_message` only on the tool-calling path, which silently dropped plain-text final answers (and any response cut short by the budget-exceeded exit) from the persisted thread — a thread resumed via `ConversationMemory(thread_id=...)` would be missing its last assistant turn. The fix closes that bug AND unblocks ROADMAP §3's JSON-retry path, which relies on the failed assistant output being present in the resumed thread's history so `continue_conversation` can show the model its own prior malformed output. ROADMAP §13 preserved this ordering in the generator (`_run()` calls `add_assistant_message` right after the stream completes, before any stop-condition `yield`/`return`) and promoted it to decision D20 with a regression test (`test_streaming_loop.py` AC6) that inspects the persisted `MessageLog`, not the return value.

**Persist-before-emit for tool results (#42, Audit Pass 1):** the same ordering one level down. `memory.add_tool_result()` runs BEFORE the `tool_result` `LoopEvent` is yielded; it shipped the other way round. A generator only advances while someone iterates it, so emitting first made the row's durability depend on a consumer continuing to read — and §22 states that rule explicitly for `_Progress.checkpoint()`, which persists a trace line before yielding it, for exactly this reason. The consequence was specific rather than theoretical: D20 has *already* written the assistant turn carrying the `tool_use` block, so a generator abandoned at that yield left a `tool_use` with no matching `tool_result` — M4's pairing broken from the other side, and a thread that cannot be resumed without a provider error naming none of it. The tool had run; only the record was lost. Reachable in the TUI, which closes its generator on shutdown (`events.close()`) and otherwise drops it to the garbage collector after catching anything its plain `for event in generator` raises -- there is no `_pump` in `tui/`, which this sentence named until batch 221 -- and on the pipeline path (`_translate`, when a `PipelineEvent` consumer stops). **Per batch, not only per call, since batch 221** (#215): a parallel group records EVERY row before announcing ANY event, and `_dispatch_parallel` closed mid-drain waits for its workers, records each finished call in the model's order, and only then lets the close through. Per-call ordering alone had left both windows open: outcomes parked in futures while a sibling's narration was yielded, and the later calls of a drained group while the first one's `tool_result` was. `tool_call_start` deliberately stays BEFORE its dispatch — there is nothing to persist at that point, and a consumer showing "calling X…" depends on it arriving first; `test_the_tool_call_start_event_still_precedes_the_dispatch` pins that so the fix is not over-applied.

**Approval single source of truth (ROADMAP §13, extended by §15):** the loop's permission bridge and `registry.dispatch()` must agree on whether a call needs approval. `ToolRegistry.approval_needed(tool_name, params, context)` is that single source: the tool's own path/command-dependent `approval_check` when present (file_ops outside the workspace, shell non-inert) **OR'd with** the context-aware `requires_approval()` lookup (§15 — it was an either/or before, see §4.10). Both `dispatch()` and `_run()` call it, so a path-dependent tool yields a `permission_request` `LoopEvent` (letting the TUI prompt the user) instead of being silently denied by one check while the other says no approval. When the user approves via `permission_channel`, `_run()` passes `approval_callback=lambda n, p: True` to `dispatch()` so the internal re-check doesn't deny an already-approved tool.

**Tool scoping via `ToolContext` (ROADMAP_v2 §15):** `_run()` takes an optional `context: Optional[ToolContext]` — which **replaced** an `allowed_tools: list[str]` parameter that expressed the same restriction one layer up. The loop no longer performs a tool-membership check of its own: it computes `registry.schemas(context)`, passes the context to `approval_needed()` and `dispatch()`, and lets `security/permissions.py` compose the layers. A restricted tool is denied inside `dispatch()` and surfaces as an error result, with the message distinguishing a context restriction ("not available in this context" — the model can route around it by choosing another tool) from a global policy denial ("disabled by policy" — it cannot). All three public wrappers accept `context=` and default it to `None`; nothing in production constructs a non-`None` context until §18.

`ModelResponse.thread_id` is set by `run_deep_research_mode()`, `run_agent_conversation()`, and `continue_conversation()` before they return — never by `call_model_stream()` (which doesn't know which thread it's running against). Callers use it to thread-followup calls (e.g. JSON retries).

**`continue_conversation()` (ROADMAP §3):** the public entry point `RunAgentLoop.continue_conversation(thread_id, message, system_prompt, model, ...)` re-enters an existing thread, appends `message` as a user turn, and runs `_run()` to completion. The resumed thread's history (every prior user/assistant/tool turn, persisted by the always-persist behavior above and reconstructed into the same neutral shape by `storage.get_session_history`) is loaded by `ConversationMemory` and visible to the next `call_model` invocation. The JSON-retry path uses this to retry a pass that returned malformed JSON — the corrective follow-up is sent into the same thread the failed pass used, so the model sees its own prior output in context and can correct it.

**Chat identity (§58, PR1–PR6):** `core.loop.with_persona` adds the harness name, its tool-using chat and separate research mode, and the effective model/provider at turn time. Ordinary CLI chat and wakes add it only when building the default prompt; active TUI agents and spawned subagents receive it before their agent body, after model overrides resolve. TUI one-shot turns use the pair actually sent. The internal compactor, pipeline reviewer and research passes retain their task prompts. It stays outside `with_catalogs`, which those passes share. The paragraph's measured local cost is 36–39 `o200k_base` tokens in the two model-switching TUI turns checked in batch 203; this is a tokenizer measurement, not provider-billed usage.

**Reasoning effort (§16):** `_run()` and all three public wrappers take an optional `effort`, forwarded to `call_model_stream`. `None` (the default) sends nothing — see §4.7.

### 4.9 `core/reasoning/base.py`, `confidence_scoring.py`, `orchestrator.py` — the research pipeline

Covered in full in §7 below. The short version of the file boundary: `base.py` is data only (`Claim`, `PipelineRun`), `confidence_scoring.py` is Pass 5's pure-Python formula (must remain zero LLM calls), `orchestrator.py` sequences everything and is the only one of the three that calls `RunAgentLoop`. Since §22 (see §4.22) the sequencing is a generator, and `base.py` is still data only — the event watermark deliberately lives on the orchestrator, not on `PipelineRun`.

### 4.10 `security/permissions.py` vs. `tools/registry.py`

`security/permissions.py` is **policy**: `is_tool_allowed(name, context=None)` and `requires_approval(name, params, context=None)`, both reading `config.ToolPermissions()` / `config.ToolApprovals()`. `tools/registry.py` is **mechanism**: it's the single choke point every tool call passes through, and it's the only file that imports both `security.permissions` and the individual tool modules. Tool files themselves (`tools/builtin/*.py`) never import `security.permissions` at all — permission checks happen once, centrally, in `registry.dispatch()`, before a tool function is ever called.

**"Stricter wins" (ROADMAP_v2 §15, D14).** Every currently active layer is consulted — global config, plus an optional `ToolContext` (`tools/context.py`) contributed by the active agent (§18) and the skills it has activated (§19):

- **Allow/deny is a logical AND.** A tool is available only if global policy allows it AND every layer expressing an opinion allows it. The global check runs **first and unconditionally**: a globally disabled tool can never be re-enabled by any context. This is what makes workspace trust survivable — agent definitions can come from a merely-trusted project directory, and none of them may grant themselves a capability the user turned off.
- **Approval is a logical OR.** Required if the tool's own `approval_check` says so, OR the global config says so, OR the context says so. `approval_overrides` is therefore a one-way ratchet: an entry can ADD an approval requirement, but a `False` entry is indistinguishable from the key being absent. Do not "fix" this into a three-state override.
- **`_default_for_unknown_tool(name)`** gives dynamically-named tools an explicit, named default instead of letting `getattr`'s fallback decide by omission: `mcp__*` tools are allowed (their control point is §17's server-level trust gate), anything else unknown is denied.
- **`assert_permissions_declared()` (D24)** runs at import from the bottom of `tools/registry.py` and raises if any statically registered tool lacks a field in both dataclasses. The helper lives in `permissions.py` (which owns knowledge of the dataclasses) and is *called* from `registry.py` (because `permissions.py` must not import the registry — the dependency runs one way, `tools -> security`). `mcp__*` names are exempt.

**A registered gate must be TOTAL over any JSON object (batch 146).** `approval_check` and `refusal_check` run ABOVE the handler boundary, and `core/loop.py` calls `approval_needed` and `refusal_reason` with no `try` -- the `try` around `dispatch()` catches only `ToolCallDenied`. So an exception out of either leaves `_run` and ends the turn, and in a research pass propagates into the handler that records a durable `status='failed'`, while in a parallel batch the identical input becomes one call's error result. `file_ops`' two gates were the one pair in the tree that was not total: `os.path.join(WORKSPACE_ROOT, None)` on a `{"path": null}`, which is well-formed, so nothing above had anything to object to. `tools/base.py` carries the one copy of this reasoning -- the six modules in `tools/builtin/` that had restated half of it, in the present tense and wrongly, now cite it -- plus `invalid_params`, the renderer that turns a mistyped parameter into a refusal the model can read WITHOUT echoing the value (an error result the LOOP builds does not pass the output redactor, while every result `dispatch()` returns does, including its own error results -- batch 147's unknown-tool error was the first, and the refusal path **— which this sentence claimed from batch 146 and did not become until batch 156 (§73 A60) —** is the second. Measured before that: a `ghp_` token the model put in an `agent_name` came back whole through the refusal early-return, the one `return` in `dispatch()` that skipped the call. This parenthesis asserted the invariant in the same breath as the producer-side discipline that existed BECAUSE it did not hold, which is the most likely reason the review read the gap as structural rather than measuring it. The discipline stays anyway, for the reason A60 gives: register item 52 measured sixteen of twenty-two credential shapes surviving the redactor, so a refusal that does not echo cannot leak what no pattern knows). `tests/test_tool_arguments.py` holds the relation over every statically registered tool, every declared property and six wrong-typed values, and `tests/test_docs_consistency.py` holds the one-copy relation.

**`ToolSpec.approval_check` (ROADMAP §6/§7, semantics changed by §15):** an optional `Callable[[str, dict], bool]` letting tools define path- or command-dependent approval policies (file_ops auto-approves within WORKSPACE_DIR; shell auto-approves when Docker is available) without `security/permissions.py` knowing about tool internals. **§15 changed this from a REPLACEMENT for `requires_approval()` to one term of an OR.** Before, defining an `approval_check` made a tool invisible to config- and context-level approval settings entirely, which would have made agent `approval_overrides` silently inert for `read`/`write`/`edit`/`shell` — the four tools where per-agent tightening matters most.

**`ToolRegistry.approval_needed()` is the single source of truth** for "does this call need approval", and it is where that OR is computed. Both `dispatch()` and `core/loop.py`'s permission bridge call it, so they cannot disagree. Do not inline the composition into `dispatch()` — §15's own spec sketch does, because it predates §13's introduction of `approval_needed()`, and following it literally re-opens the divergence §13 closed (DEVLOG §15.3.1).

**`dispatch()` contains a raising handler; it does not let one kill the run.** A tool exception becomes `{"error": ...}` — logged at ERROR *with the traceback*, so a genuine handler bug stays findable now that it no longer crashes the process, while the model sees only the message. Contained at this boundary rather than in each tool because this is where a handler becomes a tool result, and it therefore covers every built-in, every future tool, and every MCP server (third-party code that can raise anything at all). Before this, one transient network error inside one research pass propagated out of `dispatch()`, out of the pass, and into the orchestrator's `except Exception` — a finished ten-pass run flipped to `status='failed'` over a redirect (see §11's arXiv entry).

Three things about it are load-bearing:

- **`ToolCallDenied` does not reach the handler's `except`.** Every raise of it is above, before the handler runs. A policy denial is the caller's to handle (`core/loop.py` has its own wording) and must stay distinguishable from a tool failure. `ValueError` for an unknown tool likewise -- **and "likewise" was false until batch 147**, which is the finding: the loop caught one of the two exceptions this boundary raises on purpose, and the one it let through was the one a MODEL causes rather than a programmer. An unknown name ended the turn and left the thread with a `tool_use` nothing answered. `_dispatch_one` now reports it as that call's error, asking `registry.is_registered` on the exception path to stay specific -- a bare `except Exception` would stop this boundary being the fail-closed backstop described above. The registry's raise is unchanged, because it is the right answer for a caller who can read a traceback (ROADMAP_v3 §64).
- **The error result goes through `check_output_policy` too.** An exception message routinely carries the request that produced it, and for an HTTP client that means a URL with an API key in the query string — redacting only the success path would make a *failing* tool the way secrets escape.
- **It is a backstop, not the primary route.** `web_search` and `arxiv_search` return their own error dicts after exhausting retries, so the model gets a specific message; `fetch_url` always did. The containment exists for the cases nobody anticipated.

**`ToolSpec.available_check` (§15):** an optional `Callable[[], bool]` meaning "do I have anything to act on right now?", consulted by `schemas()` only. Distinct from permissions — the tool is allowed, it just has nothing to do yet (`load_skill` with an empty skill catalog). `dispatch()` deliberately ignores it: a tool declaring itself unavailable is expected to return a clean error if called anyway.

**`registry.schemas(context)` advertises only what is actually callable** (§15) — filtered by `is_tool_allowed(name, context)` and by `available_check`. Advertising an uncallable tool is not harmless: the model keeps choosing it and burning a turn per attempt, with the only signal a denial string buried in a tool result. That is exactly what the `fetch_url` defect did for its entire life. **Before any discovery has run** this is 15 of 36 registered tools -- the state the assertion below can measure deterministically, and not quite the state a launched harness is in. Twenty are hidden, for **two** different reasons across three groups: `read`/`view_image`/`write`/`edit`/`shell` are permission `False`, the seven session tools (ROADMAP_v3 §49) are permission `False` as well, and `load_skill`/`pin`/`unpin`/`spawn_subagent`/`propose_skill`/`report_problem`/`forget`/`unfold` fall out through `available_check` (`propose_skill`'s is `propose_skills`, `report_problem`'s is `report_problems`, `forget`'s is `forget_memories` and `unfold`'s is `compaction_fold_digests`, all off by default, ROADMAP_v4 §156, §164, §165 and §172; `report_problem` is also offered only to a research pass that holds a problem log, PB1) — the mechanism described three sentences below, which is easy to state and then forget to count. The session tools carry BOTH reasons: enabled, they are still hidden wherever nothing would wake the run when a session reports (SS17), which is every research pass. So does `view_image` (ROADMAP_v3 §81): enabled, it is still hidden unless the run's provider is marked `accepts_images` and the thread is not a research pass (IM6), a third filter `schemas()` takes as an argument because `available_check` cannot see the run. Of the 15 advertised, 13 are callable headless; `remember` and `write_project_doc` are approval-gated and so hidden again when nothing can ask. These three numbers are asserted against the live registry by `tests/test_docs_consistency.py` (audit #126) rather than recounted by hand, because this paragraph *is* the argument and a stale count weakens it. The numbers AROUND them are not asserted, and both had drifted by two before batch 110 read them off the registry -- five session tools where there are seven, twelve hidden where there were fourteen. A guard that pins the claim it was written for does not pin the sentence next to it. It was 11 before §19: `load_skill`'s `available_check` hid it while no skills existed, and §19 ships four builtins, so it is advertised for the first time once discovery has run — which is also the first time the D10 defaults make `load_skill`'s progressive disclosure do anything. **Two of the hidden come back once discovery runs**, which is why the count above names its state: `load_skill` when §19's four shipped builtin skills are found, and `spawn_subagent` when a SPAWNABLE agent is — batch 51 ships two, so a default install advertises both. `spawn_subagent`'s check is TECHNICAL_DEBT 13 (batch 110): its schema tells the model to name an agent "exactly as listed in the Available agents catalog", so with no catalog its only possible answer is `Unknown agent`, and the asymmetry with `load_skill` outlived the defect by fifty-nine batches. Advertised, it is still approval-gated (§18 sign-off), so `schemas(callable_only=True)` drops it on headless runs — which is **R16**: a headless run therefore cannot spawn at all, so every run that can spawn has a channel and `subagent_tool` forwards it. (These counts are the no-grant case; a grant adds its own tools back, see §11's headless rule.)

**`register()` / `unregister()` (D15):** registration works at runtime, not just import time, for MCP (§17). `unregister()` is idempotent because disconnect handling can run more than once for the same server — and since §37 F7 it has a real caller, not just a justification: `teardown_mcp()` unregisters after disconnecting. This is why `dispatch()`'s unknown-tool `ValueError` guard matters more since §15, not less — a stale tool name is now a reachable state rather than a programmer error.

**`safety/policy_enforcement.check_output_policy` (ROADMAP §8):** `registry.dispatch()` also calls `check_output_policy(tool_name, result)` after every tool handler returns, applying content-level policy (secret redaction) to the result before it reaches the caller. This is a post-call filter, not a pre-call gate — distinct from `security/permissions.py`'s access control.

### 4.11 `safety/policy_enforcement.py` — content-level policy, both directions (ROADMAP §8, ROADMAP_v2 §25)

**Belongs here:** `BLOCKED_DOMAINS` (centralized set of harmful domains), `is_domain_blocked(url)` (used by `web_search.py` and `fetch_url.py` to reject URLs before fetching), `_SECRET_PATTERNS` (7 regex patterns for OpenAI/Anthropic/GitHub/AWS/Google/Slack/PEM keys), `redact_secrets(text)` (replaces matches with `[REDACTED]`), `redact_diagnostic_text(text)` (the composition every sink the harness's OWN diagnostics reach must use -- live values, then patterns, then shapes, all unconditional; batch 144, S07-01), `check_output_policy(tool_name, result)` (scans `content`/`result`/`stdout`/`stderr`/`error` keys in tool output dicts), and `check_input_policy(tool_name, params)` (scans a call's ARGUMENTS, returning a refusal reason or `None`). `registry.dispatch()` calls the input check before the handler and the output check after it.

**One traversal, two callers.** `_walk(value, leaf, on_cap, scan_keys=)` is shared: redaction and argument scanning differ only in what they do at a leaf and at the depth bound. Writing it twice is how a nested-INPUT hole would appear beside the nested-output hole §17 already found and fixed.

**Input REFUSES, output REDACTS, and the asymmetry is deliberate.** Rewriting an argument silently changes what the call does, so the tool would run with parameters neither the model nor the user chose and report success; a denial is legible to both (the same reasoning D24 settled for uncallable tools). `scan_keys=True` on the input side only, because rewriting a result's dict keys would change the shape consumers see, while a secret in an argument key is a plausible way past a values-only scan.

**The input check closes two holes older than §25.** Results were scanned and arguments never were, so an approved tool could be handed context-derived text with nothing watching the one direction that leaves the harness. And `BLOCKED_DOMAINS` was enforced only by the two tools that import `is_domain_blocked()` — every other tool taking a URL bypassed it, which is the `fetch_url` shape again: a control that exists, is documented, and does not cover what it claims to. Both are fixed at `dispatch()` so they hold for every tool in every mode, not at the pipeline boundary that prompted them.

**Bare domains are deliberately not refused at dispatch, only scheme-bearing URLs.** This harness researches security topics, so a blocked domain's NAME appears in legitimate queries, claims and reports constantly; refusing every mention would break normal use while blocking nothing an attacker could not rephrase. `fetch_url.py` keeps its own bare-domain check for the value it is handed.

**Does NOT belong here:** access control (that's `security/permissions.py`'s job — "may this run at all?" vs. "is this content acceptable?"). Do not add `is_tool_allowed` or `requires_approval` logic here even though both files now run before the handler; they answer different questions.

### 4.12 `logging_setup.py` — logging infrastructure

**Belongs here:** `configure_logging()` — one public function that sets up the root logger with a `StreamHandler(stream=sys.stderr)` -- at WARNING unless a level is asked for (batch 266), the TUI transcript's rule -- and a `RotatingFileHandler` writing to `logs/app.log` (1 MB × 3 backups). Both handlers share a `%(asctime)s [%(levelname)s] %(name)s: %(message)s` format with `%Y-%m-%d %H:%M:%S` datefmt. Idempotent on repeated calls (clears and closes pre-existing root handlers before attaching). Reads `AGENT_LOG_LEVEL` (default `"INFO"`, accepts int/name/numeric-string) and `AGENT_LOG_FILE` (default `"logs/app.log"`, overridable via `log_file=` kwarg). Auto-creates the log-file parent directory if missing.

**Does NOT belong here:** any import of `core/` modules, any call to `configure_logging()` at module level. This file is passive — it defines the config function; wiring it into production code is `main.py`'s job (currently deferred to ROADMAP §1 — see DEVLOG.md §2.5).

**Why on the project root and not `core/`:** logging is cross-cutting infrastructure (like `config.py`), not conversation-loop-specific. A future CLI rewrite, a scheduled-job runner, or a web service wrapper would all use it without importing `core/` at all.

**Known gotcha:** the file is named `logging_setup.py` (not `logging.py`) to avoid shadowing Python's stdlib `logging` module — the original gotcha documented in §11.

### 4.13 `tests/` directory and supporting root files

**Files in scope:**

- **`pytest.ini`** (project root): `testpaths = tests`, `--strict-markers`, `-m "not integration"`, `-n auto` and `--dist loadscope`. No asyncio mode and no `filterwarnings` overrides. Its comments carry the reasons for `loadscope` (three ordered pairs of tests that must share a worker) and the list of integration tests, which run only under `pytest -m integration`.
- **`conftest.py`** (project root): import-time stubs. Before any test module is collected it puts fakes into `sys.modules` for `openai`, `anthropic`, `google` / `google.genai` / `google.genai.types`, `sqlmodel`, `httpx`, `ddgs` and `markitdown`, so modules that import an SDK at the top can be collected with no SDK installed and no network. `markitdown` is not an SDK: it is an optional extra that tests patch by string target, and its fake `convert()` raises, so an unpatched call fails loudly. `pydantic` and `sympy` are deliberately real. The same file points the home directory at a throwaway one and sets the xdist worker count (`pytest_xdist_auto_num_workers`).
- **`tests/conftest.py`**: shared fixtures, in two groups.
  - **Autouse isolation and guards**, which reset process-wide state before every test: client, config-loader, schema, scholar and network-tool caches; UI preferences, request pacing, model windows, sandbox probes, pipeline models, research artifacts, launch notices, provider checks and the provider store; the network ledger and skill usage. Two of them are guards that fail a test by name: `no_name_lookups` (a real DNS lookup) and `nothing_written_to_home` (anything left in the throwaway home).
  - **Opt-in helpers**: `make_response` (the fixture form of the `make_model_response(...)` helper, which builds a `ModelResponse` directly), `fake_storage`, `fake_anthropic_factory` / `fake_openai_factory`, `http`, `public_dns` (one public address for every name, for tests that drive `fetch_url` through the fake `httpx`), `cli_stdin`, `session_starter` / `interactive_starter`, `real_legacy_files` (the shipped legacy-credential lookups, which every other test sees stubbed) and `real_harness_tier` (a tmp project with the shipped agents and skills left real).
- **`tests/BREAKING_CHANGES.md`**: per-file tables of what breaks a test when production code changes, the symptom, and the fix.
- **The test files themselves.** The §3 tree is the authoritative list, with each file's purpose and test count. `tests/test_docs_consistency.py` checks it against the collected session in both directions: a wrong count fails, a collected file with no entry fails, and an entry for a file that no longer exists fails.

**What belongs here:** tests that run offline, with no network, no real DNS lookup and no real API key. The root stubs handle import-time resolution, `tests/conftest.py` handles shared state and construction, and each test file covers one area of production code.

**What does NOT belong here:** a test that needs a real API key, makes an outbound HTTP call or a real DNS lookup, writes the user's home, or depends on a file on disk that its own fixture doesn't create and remove. A test that needs a real process or a provider's real wire format is marked `integration` and runs only on request.

**Why the stubs are in the root `conftest.py` and not in a fixture:** pytest runs the root `conftest.py` before it collects any test module. Fixtures run at test time, which is too late, because `core/client.py`'s `import openai` would already have failed during collection.

**The SQLModel fake:** the fake `SQLModel` supports construction with `Field`-declared keyword arguments (defaults and `default_factory`), and its `Session` keeps an in-memory table across commits, so `add` / `commit` / `get` round-trip. That lets tests such as `test_orchestrator.py` run `create_pipeline_run` / `update_pipeline_run` end to end without patching storage out. Tests that need real SQLite, such as `test_pipeline_storage.py`'s column-serialization checks, swap the fake for the real module with `monkeypatch`, as `test_memory_write_through.py`'s docstring describes.

### 4.14 `core/reasoning/pipeline_storage.py` — ROADMAP §5 pipeline persistence

**Belongs here:** `PipelineRunRecord` (one SQLModel table row per `run_deep_research_pipeline()` invocation), `create_pipeline_run(user_query) -> UUID` (inserts a `status='running'` row), `update_pipeline_run(run_id, run, status=None)` (re-serializes the live `PipelineRun` into seven of the nine data columns, `usage_json` among them -- ROADMAP_v3 §108, PW5 -- and sets `status` and `finished_at` if a status is given), `save_resume_point(run_id, point)` (the eighth, `resume_json`, written only at the end of a stage -- ROADMAP_v3 §98, RS2), `reopen_pipeline_run(run_id)` and `list_resumable_runs(limit)` (a resume's two other needs), `list_pipeline_runs(limit)` (every stored run, for `/usage --run`'s picker), and `load_pipeline_run(run_id) -> dict` (reads a record back as a plain dict with 14 fields: `id`, `user_query`, `status`, `started_at`, `finished_at`, `claims`, `trace`, `coverage_gaps`, `pass_threads`, `candidates`, `final_report`, `resume`, `usage`, `settings_history`). Creating or reopening a run also records its attempt settings in `settings_json`, independently of pass checkpoints. The provider adjustment writer updates the attempt identified by its own ID. These are the ONLY functions the orchestrator should call for pipeline-level persistence.

**Does NOT belong here:** any notion of "what pass we're on" or "what claim is currently being revised" — that's `core/reasoning/orchestrator.py`'s in-memory `PipelineRun` object. The orchestrator owns the per-pass checkpoint *calls*; this file owns the persistence mechanics those calls go through. **Those calls are no longer 16 hand-paired sites** — §22 replaced every `run.log(...)` + `update_pipeline_run(...)` pair with one `_Progress.checkpoint()`, which persists and then emits every trace line appended since it last ran. That change was what made "§5's persistence fires on every trace line" true for the first time: `review.py` writes fifteen trace lines and checkpointed after none of them, and `json_retry.py` appends its own line directly to the list. `load_pipeline_run` returns claims as raw dicts (the shape `vars(c)` produced at write time), not reconstructed `Claim` instances — pipeline resume (ROADMAP_v3 §98) rebuilds `Claim` objects itself in `core/reasoning/resume.py`, filtering to every field `Claim` declares rather than `_claim_from_json`'s input fields, because a resumed claim carries its grounding, critique and tier too.

**Separate columns, not one blob:** the record stores `claims_json` / `trace_json` / `coverage_gaps_json` / `pass_threads_json` / `candidates_json` (each a `json.dumps`'d string) and `final_report` (plain text) as six separate typed columns, mirroring `storage.py`'s `MessageLog` convention (separate columns for semantically distinct data; JSON-encode only the genuinely variable shapes). This is deliberate: a persistence layer built for crash-resilience shouldn't itself be a single point of failure — a serialization problem in one field must not corrupt the others. `status` ∈ {`running`, `complete`, `failed`} — `complete` matches `ModelResponse.stop_reason`'s literal for a normal non-error finish. `started_at` is set at creation; `finished_at` is `None` while `running` and set only on a terminal (`complete`/`failed`) transition, so a `NULL` `finished_at` meaningfully reads as "still running." Claims serialize via `vars(c)`, matching every other claim-serialization site in `orchestrator.py` (see the migration note on `Claim` in `base.py`).

**`update_pipeline_run`'s `status` is `Optional[str] = None` on purpose:** the minimal core only ever passes a terminal status, but §5 proper's deferred per-pass checkpointing will call this for plain data snapshots WITHOUT a status. A defaulted status value would silently reset a `complete`/`failed` record back to that default on a data-only update; `None` means "don't touch status unless told to," making that future extension safe by construction.

**Failure-mode handling:** `update_pipeline_run` raises `ValueError` for an unknown `run_id`. The orchestrator's try/except wrapper calls `update_pipeline_run(run_id, run, status='failed')` to persist the partial state before re-raising the original exception; if storage itself is the failure point, the inner update's error is logged at ERROR via the module logger (it reaches stderr through Python's lastResort handler even before `logging_setup` is wired in) — NOT `run.log()`, which would be inert here since the propagated exception carries no reference back to the local `run` and persistence already failed. The original exception always propagates (`tests/test_pipeline_storage.py::test_inner_storage_failure_propagates_original_exception_and_logs_run_id` documents this contract).

### 4.15 `core/workspace_trust.py` + `core/config_loader.py` — file syntax, config loading, workspace trust (ROADMAP_v2 §14)

**Belongs here:** `workspace_trust.py` owns the D17 gate ONLY — `is_trusted()`/`grant_trust()` keyed by resolved project path + a sha256 content hash of everything `content_files()` lists: the root `AGENTS.md` plus everything under `.venastine/`, as PROJECT-relative posix paths fed into the hash with `\0` separators so renames and swaps change the digest. Since §44 `_content_hash()` ITERATES that listing rather than walking a second time, so the trust prompt and the trust digest are one set of files by definition (since ROADMAP_v4 §156 the same pass also yields each file's own digest, for `grant_trust_if`, a re-grant that stores the hash only when the files are exactly the caller's expected set, so a write followed by a re-grant has no window) — the module's invariant is that the loader may read no file the listing omits, and two traversals that had to agree by construction is how #18 drifted. `is_trusted()` asks the listing whether there is anything to trust, so a repo carrying an `AGENTS.md` and no `.venastine/` is asked about. `config_loader.py` owns discovery and parsing: line-anchored `---` frontmatter regex (a bare horizontal rule inside a body must not terminate the block — AC4), three-tier `.md` discovery (harness `<root>/{agents,skills}/builtin/` → project `.venastine/` (trust-gated) → user `~/.config/venastine/`), D18 harness-collision rejection with a warning, `settings.json` merge (trusted project > user; unknown keys RAISE; compaction keys are consumed by §21a's effective_compaction(), which also validates the RELATIONSHIPS -- warning_margin < trigger, keep < trigger -- at load rather than leaving incoherent trigger math for later), root `AGENTS.md` caching with per-agent opt-in (`context_for_agent`), and the frontmatter-only `skill_catalog_text()`. Startup cache via `initialize(project_path)` / `reset()`.

**The hash must cover exactly what the loader reads (#18, Audit Pass 1).** These two modules perform three separate traversals of "the project's content": `content_files()` (the listing the trust prompt shows), `_content_hash()` (the gate), and `config_loader._md_files()` (what actually loads) — and the third is rooted one level deeper than the other two. `os.walk` follows the path handed to it as `top` but not symlinked subdirectories, so `.venastine/skills` being a symlink was a subdirectory the first two would not descend and the top the third would. Directory names never enter the hash, so the link contributed nothing at all. Behind it, definitions loaded as project tier while absent from the prompt AND from the hash — and since the hash is what `is_trusted()` compares, their bodies stayed rewritable forever after one grant with no re-prompt. `_tier_dirs()` now treats a symlinked **project** tier root as absent and warns; harness and user tiers are exempt because nothing hashes them and symlinking one's own config into a dotfiles repo is legitimate. The invariant to preserve however this is refined — and the one worth asserting rather than the mechanism — is **the loader reads no file the trust listing omits**. Collapsing `content_files()` and `_content_hash()` into one traversal (so the prompt shows what the hash covers by construction rather than by parallel maintenance) is still open.

**Does NOT belong here:** skill activation semantics (`additional_tools`, slash commands — §19), agent execution (§18), `mcp.json` loading (§17), compaction consumption (§21), and the trust-prompt UX — `main.py` owns prompting (interactive y/N on a TTY showing `describe_project_content()` output, `--trust-project` for scripts/CI, notice-and-skip on non-TTY); `workspace_trust.py` owns only the store.

**Progressive disclosure (user decision, §14 build):** system prompts list skills as name + one-line description ONLY; full bodies enter context via a `load_skill` tool result, or — since §19 — by being *activated*. Assembly lives in ONE place, `prompts/system_prompts.py`'s `with_skill_catalog()` / `pass_prompt()`, used by the chat loop, every research pass, and the §3 JSON-retry path, so the catalog cannot diverge between an attempt and its retry. `load_skill` is a normal registered tool with declared `ToolPermissions`/`ToolApprovals` fields (D24). The catalog is grouped by category (§19 K4) and marks active skills, so it never invites `load_skill` for a body already pinned into the same prompt.

**A catalog is suppressed when its tool is unreachable (§19–§20 review f19, generalised 2026-08-05).** Both catalogs' prose *instructs* the model to call a tool — "call the load_skill tool with a skill name", "can be spawned with the spawn_subagent tool". Neither knew the `ToolContext`, so every agent whose `allowed_tools` excluded one was being told to call a tool it does not have, and a model that complies burns a denied call against `max_steps`. `with_catalogs(base, active_skills, context)` now checks `registry.is_allowed()` per catalog — two independent conditions, not one switch — and `AgentManager.system_prompt_for` forwards a context rather than carrying a `catalogs=` flag, because a flag saying what the context already knows is a second source of truth. Callers pass the context their run actually uses: `spawn_subagent` passes `child` (the C6 intersection, so a parent that excluded spawning cannot have the catalog re-invite its child), `/grill-me` passes none (its turn really is unrestricted), and `pass_prompt()` passes none, so research prompts are byte-identical. Suppressing the whole section rather than trimming its prose is deliberate: listing the skills without the means to load one is worse than silence, since the model can then only guess at their contents.

**§19 K6 — active skill bodies are appended OUTSIDE `with_catalogs()`.** That function feeds `pass_prompt()`, so anything added inside it lands in all ten research passes; a skill activated in a TUI chat session has no business governing a pipeline run started separately. `with_catalogs(base, active_skills)` passes the active list only as far as the catalog, where it MARKS entries. The bodies themselves are pinned last by `core.loop.session_tiers()` (batch 227, A80), via `skills.manager.prompt_fragment()`, at every call site — the one-shot's too (2026-08-04 owner decision: K1's "every subsequent turn" includes /grill-me turns). This is the one cross-shell leak the design can have, and `test_skills.py` drives the real turn-prompt assembly to assert the pinning site holds.

**Load-bearing invariants:** untrusted project content is ABSENT, not loaded-but-disabled (no partial trust); the trust store path and user config dir resolve at call time, not import time (tests redirect them via env/monkeypatch); provider/model resolution is CLI > settings.json > `config.yaml` in `main.resolve_runtime_defaults()`, which is only possible because the argparse defaults are `None` — an argparse-filled default would be indistinguishable from an explicit choice and would silently always beat settings.json.

### 4.16 `tui/` — the Textual shell (ROADMAP_v2 §16)

**Belongs here:** presentation and event routing. `app.py` runs `_run()` on a Textual thread worker and forwards each `LoopEvent` to the UI thread via `post_message`; `widgets.py`/`screens.py`/`themes.py`/`ravens.py` render. `commands.py` is a registry, not a set of commands — the same mechanism-vs-policy split `tools/registry.py` has; since ROADMAP_v3 §89 the mechanism and the catalog it binds to are `core/commands.py`, shared with the CLI.

**Does NOT belong here: any capability.** D12 makes the CLI a permanent fallback, so anything implemented in `tui/` is invisible to the CLI *and* to the research pipeline. The question tool, todo list, goal mode, `/init`, session summaries and cross-thread referencing were all requested as TUI features and are all specified elsewhere (§18, §21, §23, §24) precisely for this reason. The shell hosts capabilities; it does not own them.

**The transcript renders a curated markdown grammar, and one rule keeps that honest** (batches 53 and 58). `tui/markdown.py` owns the grammar -- tables, headings, `**strong**`, `` `code` ``, `*emphasis*`, `~~strike~~`, list items and bare URLs -- and `tui/widgets.py` owns the painting, the same split `tui/diffs.py` and `_render_diff` already keep. A table renders as a `rich.table.Table`, the route `Syntax` already takes: `RichLog.write` accepts any renderable, so column widths and in-cell wrapping stay Rich's problem. Textual's own `Markdown` is a Widget rather than a renderable and cannot go inside a `RichLog` at all. What is deliberately absent -- block quotes, horizontal rules, heading LEVELS, markdown inside a reasoning span -- is absent by decision rather than by omission; see AGENTS.md and `TECHNICAL_DEBT.md` 17.

The rule is `markdown.commit_span`, which generalises §38's open-fence hold into a CAP over five constructs. `RichLog` appends and cannot rewrite a drawn row, so a fence, a table, a heading, a list item or an unclosed `**` committed in halves renders as its own source forever. Paired with it, `_split_committable`'s width rule measures RENDERED cells rather than source characters -- `**bold**` draws four cells narrower than it is written -- and the two are useless apart: the cap is what makes the measurement well-defined, since no cut is offered while a mark is still open. The property both serve is that a streamed answer and the same text replayed by `rerender()` produce identical rows.

**Two things bound that cap, and both are batch 58.** `line_start` tells the renderer a chunk begins mid-line, so nothing that depends on where a line starts fires on its first line -- the fix for a shipped defect where a wrap boundary just before a `# ` token made the fragment render as a heading and swallow the hash. `HOLD_LIMIT` bounds the three line-scoped holds so a model that never sends a newline cannot hold the screen; past it the line is prose on BOTH paths, which is what keeps the rows equal. A fence and a table are exempt: both must be drawn whole to be drawn correctly, and `flush_stream` is their bound. See AGENTS.md for the four constructs, why detection is GFM-strict, and why the indent rule is stateless.

**A link's URL is its own label** (batch 58), which is the security posture as a data shape rather than a check: `[text](url)` is not a construct, a bare `http(s)://` URL is marked wherever it appears, and the marked span's TEXT is the target -- so nothing can hide a destination behind a friendly name. Ctrl+click opens it through `Transcript.open_url` on a thread worker, `http`/`https` and ASCII only, with the URL carried in style metadata rather than in textual's parsed `@click` action string.

**Does NOT change:** `_entries` still holds the markdown the model wrote, so `/copy` hands back pipes, hashes, list markers and the brackets of a link, and a `/theme` replay re-derives the grid; thinking spans stay bar-prefixed prose parsed for nothing; `tui/app.py`, `app.tcss` and `PromptInput` are untouched; the CLI is unaffected, since it prints `response.text` whole.

**The prompt box wraps and grows, and it is a `TextArea` for that reason** (batch 54). `PromptInput` in `widgets.py` replaced a plain `Input`, which is single-line by construction; it soft-wraps, grows to four rows via `height: auto` + `max-height: 6` in `app.tcss`, and collapses when the turn is sent. The layout absorbed it unchanged — `#prompt` was already `dock: bottom` above a `1fr` `#transcript`, so the transcript is what pays for the extra rows and gets them back. `enter` submits (`priority=True`, which is what beats `TextArea._on_key`'s own newline insert), `ctrl+j` and `shift+enter` insert a break, and a `value` property over `.text` is what let ~60 existing test sites go untouched. See AGENTS.md for why `shift+enter` cannot be the primary binding and why `alt+enter` is unusable.

**Does NOT change:** the submit handler's body, including its clear-after-the-busy-check rule; the CLI's own input path; the two modal `Input`s in `screens.py`, which stay single-line.

**The slash commands are offered while they are typed, from the registry `/help` reads** (batch 55). `SlashSuggest` in `widgets.py` is a `Static` in `#main`, not a screen: `#prompt` is docked, so the last widget in the flow lands directly above it and the panel "opens upwards" with no layer and no focus to juggle. `CommandRegistry.matching()` supplies the list -- prefix on the name -- so a command registered by §18, §19, §21b or §24 is offered without anything here knowing it exists. Past the first space the COMMAND answers, through an optional `complete(argument)` (batch 84): a command without one offers nothing once a space is typed, exactly as every command did before the field existed, and `/config` is the only one that has one. Its rows are named for the whole line, so `/config max_tokens` draws and completes through the same two methods `/help` does. The panel owns the row budget AND the highlight, because how many entries fit is a function of the rendered width and a prompt that owned the selection could highlight an entry the panel had no room for. `enter` and `tab` complete, the arrows move the highlight over ALL the matches with the window sliding to follow, `escape` latches it shut; all four hand the key straight back when the panel is closed, which is what keeps batch 54's four-row prompt navigable. See AGENTS.md for the API-vs-keyboard seam and the two rendering traps.

**Does NOT change:** `on_prompt_input_submitted`, whose body is untouched; what `/help` prints (batch 57 adds an alias note to one row of it); the dispatcher, which still reads a `strip()`ped line.

**File mentions share that panel** (batch 204, ROADMAP_v3 §54 AT1–AT13).
`core/file_mentions.py` owns grammar, bounded name snapshots and cached matching; `app.py`
supplies a pure callback to the prompt. Completion replaces only the token at the cursor,
including quoted names, and keeps the panel's row budget and transcript pin. A worker eagerly
indexes the resolved project, with optional git ignore semantics and a labeled fallback.
`write` invalidates relevant snapshots after successful creation; a timer reads that flag
without probing the filesystem. `/mentions ignored on|off` changes the cached view only.
`core/loop.py::with_file_mentions` adds the latest user's names and the project root beside
the conversation tiers, for plain chat, active agents and wake turns. It never opens a file,
widens permission, or modifies `with_catalogs`; internal tasks and research retain their own
prompts. See §54 for limits and measurements. TECHNICAL_DEBT 19 stays open.

**Quitting takes two presses of one key that used to mean four things** (batch 57). `ctrl+c` was `copy` in the prompt — and nothing at all there without a selection — an immediate quit one `tab` away, nothing under a modal, and `copy` again in a modal's `Input`; `README.md` promised it quit. It is now a `priority=True` app binding, which is the only kind that reaches past a focused text widget *and* past `ModalScreen`'s block on app bindings, and the app performs the copy itself because that flag pre-empts `TextArea.copy` outright. The rule is **copy when there is something to copy, arm when there is not**, so no sequence of copies can end a session. The armed state's one visible consequence is the footer: two bindings on `ctrl+c` with different descriptions and `check_action` enabling exactly one, which is textual's dynamic-actions path and the only way a footer label can change at all. `/exit` and `/bye` arrive in the same batch as `SlashCommand.aliases` — a field, so `all()` and `names()` stay canonical and `matching()` offers an alias only once a prefix is typed. See AGENTS.md for why `check_action` must return `False` rather than `None`, and why a bare slash stays the canonical menu.

**Does NOT change:** `PromptInput`, which needs nothing for either half — a priority app binding does not go through the focused widget, and an alias row is an ordinary `SlashCommand`; `app.tcss`; `exit()`, `/quit` and `ctrl+q`, which all still end the session on one invocation; and what a bare `/` offers, which is the same 26 commands in the same order.

**The permission bridge is the load-bearing part.** The worker thread blocks inside `_run()` on `permission_channel.get()` while the UI thread shows the modal; the answer unblocks it. Nothing re-enters or restarts the generator. Two invariants:

- **Every dismissal path must produce a boolean.** Escape, and any dismissal carrying `None`, resolve to a denial. A dismissal that puts nothing on the queue leaves the worker blocked for `ATTENDED_APPROVAL_TIMEOUT_S` — 600s, so "forever" in every way that matters to a person, and *indistinguishable* from forever under pytest, which is why an autouse fixture shrinks it for the suite (TECHNICAL_DEBT 8). It presents as a hang, not an error, and is why `test_tui.py` asserts against the *dispatched tool* rather than against the modal appearing. **"Every path" includes the ones nobody chose** (batch 145, S14-01/S14-03): review f10 put the release in `exit()`, which is the funnel every deliberate route shares and which the crash path does not reach, so the release now also runs in `on_unmount` — measured to run on both — and the shared `_blocking_modal` re-tests `_shutting_down` AFTER publishing the queue, because the seven caller-side guards close the sequential re-arm and leave the one that is concurrent with the release. The release is read-and-clear, so a release that lands before the publication puts nothing anywhere and the ask parks on a queue with no writer left.
- **A screen that cannot RENDER never reaches a dismissal path at all** (batch 42, RA1). The rule above was necessary and not sufficient: Textual parses console markup out of any `str` handed to a `Static`, so a square bracket in a tool argument raised `MarkupError` inside `compose()`. The screen was pushed — `isinstance(app.screen, PermissionScreen)` was true — it simply never drew, its dismissal callback never fired, and the worker waited out the same 600s. Every renderable in `tui/screens.py` built from a non-literal is wrapped in `Text(...)`, and an AST walk over that file pins it.
- **A screen that renders can still draw NOTHING, and the layout is what decides** (§46, EP1/EP3). Third rule in the same family, and the one that had been true the longest. `#permission-dialog` sized its middle grid row `1fr` inside a `height: auto` container, and a fractional row in an auto-height container resolves to **zero** — so `#permission-params` had `region.height == 0` and `virtual_size.height == 0` on all four screens sharing that dialog: every tool approval, `SubagentSignoffScreen`'s empty branch, `ConfirmScreen`, and `ProjectKindScreen` with its 277 characters of explanation. Titles and buttons drew; the substance never did. Unlike the two rules above there was no hang and no exception — the modal looked fine and answered correctly, it simply asked its question with the evidence missing. It survived because every assertion about these screens reads `.visual._renderable.plain`, the string the widget was BUILT from, which a zero-height widget still reports in full. One adjacent trap holds: a **`Static`** given `max-height` truncates without scrolling, because its `virtual_size` follows the clamped box rather than the content (`max_scroll_y == 0`, the hidden rows gone rather than below the fold). The other one recorded here — that a scrollable container asked for `height: auto` also resolves to zero — was **false, and batch 49 removed it after it caused the next defect**: the zero belonged to the `1fr` row the box had been measured inside. So a bounded, scrollable block is a `ScrollBox` with `height: auto; max-height: N` wrapping an auto-height `Static`, never a definite height: a definite height bounds what the box DRAWS and not what its parent RESERVES, so the row keeps growing with the content and the dialog's last children — its buttons — are clipped off the bottom. That cost the Allow/Deny row on nine of fourteen modal shapes. `test_every_modal_actually_draws_its_body` walks every screen in `_modal_cases()` and fails any widget that carries text and was allocated no rows; `test_every_modal_keeps_its_decision_on_screen` is the one that can see the buttons, over a case table with content long enough to overflow.
- **`run_worker(..., exit_on_error=False)` plus an `on_worker_state_changed` handler are both required.** Textual's default is `exit_on_error=True`, which tears the whole app down on a transient network error.

**`/model` switches provider and model, and is remembered for the next launch.** The TUI could previously only be pointed at a provider by relaunching it, so a user with no key for `config.MODEL_NAME`'s provider could not reach the shell at all. Three things are load-bearing and each is test-pinned: it **refuses while `_busy`** (swapping under a running worker leaves the transcript claiming one model while the thread records another — the same guard `/new`, `/research` and the thread picker use); it **re-runs the mount-time effort validation**, because effort is per-MODEL and a level the old model accepted can be rejected outright by the new one; and it **warns rather than refuses** on a provider with an empty `API_KEY`, since an OpenAI-compatible endpoint running locally legitimately needs none. It writes nothing to `settings.json` — that file is where a trusted project tier beats the user tier (D29), so a session rewriting it is a decision rather than a convenience, and the project copy is inside D17's trust content hash, so writing `default_model` there would re-trigger the trust prompt at the next launch. Since §43 the pair is remembered BESIDE it instead, in the store `/theme` already uses (RM3): recorded against the `default_provider`/`default_model` it was chosen against, restored whole or not at all, suppressed by a `--provider`/`--model` flag (`cli_pinned`), refused if the provider has left `providers.json`, and announced as `(remembered)` on the mount banner. `App.sub_title` carries the current pair in the header, because the mount banner scrolls away.

**A `--tui` launch is handed everything its command line asked for, or refused** (ROADMAP_v3 §101, LF1–LF5). `tui.app.run` takes `effort` with `effort_pinned`, `thread_id` and `refs` beside the pair and `cli_pinned`: a pinned effort outranks `tui.effort` for the launch, the thread opens at mount through `switch_to_thread` above the banner, and the references attach through `attach_launch_refs` in `memories/tui_commands.py`, the writer `/ref` uses. A flag with none of those answers belongs in `main()`'s refusals. A data command such as `--memories` is refused under `--tui` by `_refuse_a_data_command_under_tui`, straight after `parse_args`, because it would otherwise return before the other refusals are reached; the error names its slash command. `TestEveryFlagReachesTheTuiOrIsRefused` reads the parser and fails on a flag nobody placed.

**`/theme` and `/model` are remembered across sessions, in a file beside `settings.json` rather than in it.**
The never-writes rule above is about the file, not about preferences in general — so the theme is
persisted to `tui/preferences.py`'s `~/.config/venastine/ui_preferences.json`, at the user tier
only, where no project tier can reach it. Read fail-soft and versioned like `trusted_projects.json`
and `known_mcp_servers.json`, atomic on write, and a failed write WARNS (reaching the transcript
through `TranscriptLogHandler`) and returns False rather than raising, so `/theme`'s confirmation
cannot claim a save that did not happen. The store records the theme *and* the `tui.theme` value it
was chosen against: a remembered choice outranks `settings.json` only while that value is unchanged,
so editing the file re-asserts it instead of being silently outranked forever. Persisting happens in
`watch_theme` rather than in `_cmd_theme`, which is what makes ctrl+p's command palette — including
Textual's own built-in themes — a route that is remembered too; and `_theme_persisting` arms after
the mount assignment, because `App.theme` is a `Reactive` with `init` on and would otherwise record
every launch's restored default as a choice.

**The TUI detaches the stderr log handler, and routes WARNING+ into the transcript instead.** Textual owns the terminal and repaints it, so a log line written to stderr lands on top of the rendered screen — over the input bar, behind the panels — and vanishes at the next repaint: corrupting and unreadable at once. `main.py` calls `configure_logging(stderr=False)` immediately before `run_tui()` rather than at the top of `main()`, because everything logged up to that point (database creation, the trust prompt, MCP connections) is pre-mount and genuinely wants a terminal. `TranscriptLogHandler` is the other half — without it, dropping stderr would make every warning invisible until someone reads `logs/app.log`, which nobody does mid-run. It is attached in `on_mount` and **removed in `on_unmount`**: the handler holds a reference to the app, so leaving it on the root logger keeps a dead app alive and stacks one handler per instance across the test suite. `emit()` swallows everything, because a logging handler that raises inside a message pump would kill the app over a diagnostic.

**Raven activity states are table-driven** (`ravens.TOOL_STATES`), and unknown tool names map to a generic working state — so §17's runtime-registered MCP tools and §18's subagents animate without the table being edited.

**Research mode was coarse by construction, and §22 fixed it at the producer.** Until §22, `run_deep_research_pipeline()` was synchronous and reported nothing while running: every pass was drained through `run_to_completion()` inside the orchestrator, so no event escaped and §5's checkpoints wrote to the database rather than to a caller. The TUI now runs `stream_deep_research_pipeline()` on the worker and forwards each `PipelineEvent` through `PipelineEventMessage`; `ResearchProgress` in the sidebar renders pass boundaries, claim tiers and retry rounds, and the transcript writes each trace line as it arrives.

**A pass's internals were opaque, and §26 amended P2 to change that.** §22 did not forward a pass's `LoopEvent`s up, on the premise that a pass's internals were not worth seeing. A real ten-pass run disproved the premise: a Pass 1 making fourteen `fetch_url` calls over several minutes was indistinguishable from one that had hung. §26 has `_run_pass` iterate `RunAgentLoop.stream_deep_research_mode()` and **translate** a chosen subset into pipeline kinds — so a consumer still receives exactly one event type (which is what P1 and P2 were jointly protecting) while tool calls, failed results and streamed-output volume now escape. `client.py`, `json_retry.py` and `review.py` are still untouched. See §4.26.

**`on_research_finished` must not print `run.trace`.** Every line already arrived as a `trace_line` event and was written as it happened; re-dumping the list at the end prints the whole run twice, with the second copy reading like a different artifact. `test_pipeline_events.py` pins this.

### 4.17 `mcp_client/` — the MCP client and its async bridge (ROADMAP_v2 §17)

**Belongs here:** every symbol imported from the `mcp` SDK, without exception. `client.py` owns the bridge and `_normalize()`; `config.py` owns `mcp.json`; `registration.py` owns the registry translation. A future major-version migration should touch this directory and nothing else.

**The package name is load-bearing.** The project root is on `sys.path`, so a top-level `mcp/` package — which is what §17's spec sketches — shadows the installed SDK, and `import mcp` inside it resolves to itself. Same failure as the root `logging.py` incident, with a wider blast radius.

**The bridge exists so nothing else has to be async.** One dedicated thread owns one event loop; every call crosses via `run_coroutine_threadsafe(...).result(timeout=...)`. `_run()`, `dispatch()` and every handler stay plain synchronous functions (D2a).

**The manager task is required, not stylistic.** `AsyncExitStack` cannot be entered by `connect_all()` and closed by `disconnect_all()`, because anyio binds cancel scopes to the **task** and `run_coroutine_threadsafe()` creates a new task per call — being on the correct loop is necessary but not sufficient. The failure is `RuntimeError: Attempted to exit cancel scope in a different task than it was entered in`, reproduced against the real SDK before this code was written. One long-lived `_manager()` task enters every context, signals ready, and parks on an event until shutdown, so the stack unwinds where it was entered. **Since ROADMAP_v3 §120 (batch 293, MC1) every server connects at once**, which one task cannot do, so each server has a long-lived task of its own (`_serve`) that enters its connection, parks until shutdown and exits it; the manager owns those tasks and passes a force-cancel on to each. The rule is the same, held per server.

**Shutdown is not tidiness.** stdio servers are child processes this harness spawned, and the MCP thread is a daemon that dies at interpreter exit without unwinding. `main.py` calls `teardown_mcp()` in a `finally` around all three modes; skipping it orphans subprocesses that accumulate across sessions.

**AC8 is now observed on three paths rather than asserted on one** (batch 150). `connect_all`'s own comment records that a timeout there used to abandon the manager permanently -- *"it would still be parked mid-connect holding every child process already spawned, and NOTHING could close it"* -- and that recovery was pinned only over the in-process transport, which cannot see a child. Measured with real children: the per-server handshake timeout and the caller-side timeout each reap theirs. The except branch also releases the `_start` task, which it did not (A33): that task is parked on `_ready.wait()` and stays parked, because `CancelledError` is a `BaseException` so the manager's `except Exception` never reaches its `_ready.set()` -- and a task left pending surfaces as an asyncio ERROR through the root logger, which in the TUI means a user's transcript. Since ROADMAP_v3 §120 (MC2) only a loop that stops answering reaches that branch: a server that never answers is stopped at the manager's own limit, a little under the caller's, and the servers that connected are kept, so the tests of that branch block the loop thread instead of leaving a server silent.

**What `register_all` refuses, and why it refuses rather than repairs** (A30/A31, batch 150). A composed `mcp__<server>__<tool>` name must match `^[a-zA-Z0-9_-]{1,64}$` -- the rule Anthropic, OpenAI and Google all publish -- and a tool whose serialised schema exceeds `MAX_TOOL_SCHEMA_CHARS` is refused too. Both halves of the name come from outside this repository and the SDK constrains neither, so a reachable working server could put a name in the catalogue that made EVERY request malformed: `schemas()` is rebuilt per call (K7), and a 400 on a malformed `tools` array is not transient. Refused rather than mangled, because a renamed tool is one the model cannot name back. The description is whitespace-collapsed and capped at `MAX_TOOL_DESCRIPTION_CHARS` after the prefix and the server's `title` are composed in -- A5's producer rule, applied to the one source of model-facing third-party text that did not have it. This is within decision G: nothing in `register_all` reads `mcp.json`, and a per-server named failure is G's own remedy rather than the up-front schema validation it rules out.

**`_normalize` discloses what it drops** (A32, batch 150). The non-text placeholder fired only when no text block produced anything, so a mixed result dropped its non-text blocks silently; it is appended now, the kinds come from the blocks the join skipped, one WARNING names the tool (which made the tool name a parameter), and a structured error payload rides in the single error string D23 promises rather than a second key.

**Two timeouts, deliberately.** `read_timeout_seconds` cancels the request at the protocol level; `future.result(timeout=)` only unblocks the calling thread. The margin makes the protocol one win, so a hung server is told to stop rather than merely stopped being waited on. The caller-side one remains as the backstop for a wedged loop.

**Approval is a base default, not an `approval_check`.** MCP tools are allowed by default (`_default_for_unknown_tool`) but require approval by default (`_default_for_unknown_approval`), with a per-server `autoApprove` opt-out registered via `permissions.set_dynamic_approval_default()`. The opt-out cannot be a `ToolSpec.approval_check`, because `approval_needed()` ORs those in and OR can only tighten — expressed there it would be silently inert (D28).

**Does NOT belong here:** secret redaction (`safety/policy_enforcement.py` owns it, and §17 made it recurse so `structured_content` is covered), approval *policy* (`security/permissions.py`), dispatch mechanics (`tools/registry.py`), or the trust prompt UX (`main.py` — `workspace_trust.py` owns only the store).

### 4.18 `agents/` — the agent system (ROADMAP_v2 §18)

**Belongs here:** `manager.py` owns lookup (`get`/`names`/`all` over `core.config_loader.get_agents()`, which already applies D29 tier order) and the §18 composition rules: `active_context()` (session-scoped `/agent` switch, depth 0), `child_context()` (C6 intersection-with-parent on tools AND on `spawn_targets`, which would otherwise be escapable by one hop, + C3 depth increment), `system_prompt_for()` (base + skill/agent catalogs + agent body + opt-in `AGENTS.md`, one assembly point). `subagent_tool.py` owns `spawn_subagent` (D6 model-initiated half). `tui_commands.py` owns `/agent`, `/goal`, `/grill-me` registered into §16's slash registry — the shell hosts, this section owns. `builtin/grill-me.md` is the first built-in agent.

**Dispatch injection is the §18 mechanism.** `tools/registry.dispatch()` inspects handler signatures at `register()` time and hands `parent_context` / `parent_run` (a `tools.context.RunInfo`: model / provider / effort) to handlers that declare them. `spawn_subagent` declares both; the twelve pre-§18 tools declare neither and are byte-for-byte untouched. Generalised on purpose so §23's response-channel tools add a third injectable name without reopening `dispatch()`.

**The headless callability rule (§15–17 finalization, user-widened; §25 broadened the condition).** `schemas(callable_only=True)` drops any tool whose `approval_needed(name, {}, context)` is True when the run has **no way to ask** — it is uncallable in that configuration, and advertising uncallable tools is the `fetch_url` damage class. `core/loop._run()` passes `callable_only=(response_channel is None)` — **one** condition since §23 merged the two routes into `ResponseChannel`; this read `permission_channel is None and approval_provider is None` while there were two — and logs a WARNING naming `headless_hidden()` output -- deduplicated on the hidden SET, not once per process, because the set is context-dependent and a per-process flag left every later run's larger set silent. autoApproved MCP servers stay advertised because they need no approval.

**What `callable_only` GUARANTEES, and what it does not** (#158). It probes with **empty params**, so for a tool whose `approval_check` reads the params the answer is about a call the model will never make. It means *some* call shape is callable, not that every one is: `write` resolves an empty path inside the workspace, survives the filter, and is then denied for out-of-workspace paths. That is deliberate — an in-workspace write genuinely is callable headless — but it means a survivor of the filter is no promise about a particular call. So `core/loop._denial_reason()` distinguishes *gated by name* (uncallable however called; tell the model to stop) from *gated by these arguments* (tell it to vary them), asked through the same `approval_needed(name, {}, context)` both `dispatch()` and the loop already share. A channel present means somebody was asked and declined, which keeps the original wording: an answer is a decision, not an absence.

**A GRANT is an exception to that rule, and R15 is why** (#156). Both `schemas()` and `headless_hidden()` take `granted=` and share `_answered_by_grant()`: `headless` asks *"can anything ask?"*, but a pre-flight grant is an answer given before the call existed, so the question is *"can anything answer for this tool?"*. A granted tool stays advertised with no channel — which is what `--grant-tools` on an unattended run is for, and it did nothing at all until this. The predicate is `grantable()` **and** `grant_policy == GRANT_ANYWHERE`, re-derived rather than trusted from the set: `ANYWHERE` rather than `!= NEVER` because this path is reached only when the run is headless, which is the unattended case `GRANT_SIGNOFF_ONLY` exists to exclude. The grant **budget** is deliberately not consulted — advertisement is decided once per step, and R6's exhaustion fallback is a call-time answer.

"Headless" means *unable to ask*, not *not a TUI*. A research pass carrying an `ApprovalProvider` (§25 attended mode) can ask, so hiding its gated tools would report a limitation the run does not have.

**The `{}`-params probe is an approximation, and only for param-DEPENDENT checks.** `approval_needed(name, {})` cannot resolve a `ToolSpec.approval_check` that depends on arguments (file_ops outside the workspace, shell on a non-inert command), so once `read`/`write`/`edit` are globally enabled a headless run advertises them while a specific call can still require approval and be denied mid-run. That is a clean denial, not a bypass -- the security-relevant direction holds in every config -- but "advertises only what is actually callable" is exact for approval-by-configuration and approximate for approval-by-argument.

**§25 turns that same distinction into a rule about GRANTS.** `registry.grantable(name)` is False for any tool declaring an `approval_check`, because a name-level grant given before any call exists cannot be informed consent for a decision made from the arguments -- ticking a box labelled "shell" is not agreeing to whatever command the model later chooses. The loop re-checks grantability on every call rather than trusting the set it was handed, so a stale or hand-built grant cannot widen anything, and `agents/manager.candidate_approvals()` filters to the same rule so a sign-off notice never promises authority the grant will not carry. Non-grantable tools are not blocked: they fall back to being asked.

**Goal mode lives in `ConversationThread.extra_data`.** `storage.update_thread_extra()` / `ConversationMemory.extra` + `set_extra()` persist it; `core/loop.with_goal()` appends the `## Persistent objective` section in EVERY shell (applied centrally inside `run_agent_conversation()`; the TUI worker calls it explicitly because it drives `_run()` directly, and there are exactly those two call sites -- `main.py` has none); `tui/widgets.GoalBanner` mirrors it. `/goal` is the only writer.

**Does NOT belong here:** discovery / frontmatter parsing / tier precedence (`core/config_loader.py`), skill activation (§19), the slash registry mechanism and its catalog (`core/commands.py`), thread persistence (`storage.py`), or any LLM call — `spawn_subagent` and `/grill-me` both route through `RunAgentLoop`, never a bespoke client path.

### 4.19 `core/reasoning/review.py` + `json_retry.py` — the post-pipeline review (ROADMAP_v2 §20)

**What belongs here:** proposing corrections to a finished run, obtaining consent for each, and applying the accepted ones. Three functions, in that order, and the split is the security argument rather than a style choice — the pipeline reads attacker-controlled web pages by design, so the step with write access to a finished run's output (`apply`) has no model call in it at all.

**What does NOT belong here:** pass sequencing (`orchestrator.py` decides *when* the stage runs and re-runs final synthesis when something was accepted), how to reach a human (`ReviewConsent` arrives from the shell), or what may be granted (§25's `authorization.py`, unchanged — the reviewer inherits the run's bundle rather than getting an axis of its own).

**Two parameters, not one.** `run_deep_research_pipeline(subagent_review=..., review=...)` separates "does the review run" from "can anyone be asked". Collapsing them loses the case that matters: `build_review_consent()` returns `None` on a non-tty stdin (V6 by construction), so if the consent object alone enabled the stage, `--review` on a piped run would skip the review entirely and report nothing. `subagent_review=None` falls back to `config.SUBAGENT_REVIEW`, matching `ensemble_mode`.

**Standing constraint (V8): a review adds no `Claim` field and no database column.** A `Claim` field would be a fourth thing every `vars(c)` site must keep JSON-native. A `PipelineRunRecord` column is worse — `create_db_and_tables()` creates missing *tables* and never `ALTER`s, so adding one breaks every existing database at the first `SELECT`. A reviewer tier override therefore marks the **existing** `score_breakdown` dict with `review_override`, without which `05_confidence.json` shows a stale raw_score beside a downgraded tier and reads as a bug in the scoring formula — and rewrites `annotation` to the new tier, since the stale `[OLD-TIER]` tag would contradict the corrected tier inside the re-synthesis input and every `vars(c)` dump (2026-08-04 hardening).

**Containment and deferred commit (2026-08-04 hardening).** A transient *reviewer* failure (provider error, unrecoverable JSON) is a traced skip and the run completes — an optional stage must not flip a finished ten-pass run to `status='failed'`; a failure that escapes the stage itself (a bug, not a transient error) still lands on the failed path. Accepted corrections land on a deep copy (`apply_deferred`) and commit to `run.claims`/`final_report` only after the re-synthesis succeeds, so a failed re-synthesis never persists corrected claims beside a stale report. `_validated` drops unhashable/non-string shapes and duplicate `(claim_id, kind)` findings with a trace instead of raising or silently overwriting; the refine loop makes exactly `MAX_REVIEW_REFINEMENTS` send-backs for MAX+1 asks, and the decision record carries the refinement history (`refinements: [{round, note, superseded}]`).

**The report is regenerated, never edited.** `final_report` was synthesised *from* the claims, so a correction that changes a claim and leaves the report alone gives one run two artifacts that contradict each other. `_synthesis_input` is a function for exactly this reason: reusing the string built before the review would regenerate from the *uncorrected* claims, so the report would change for no reason while the correction went nowhere. **The re-synthesised report is not re-reviewed** — that regress is cut deliberately and is not a gap to close.

**`json_retry.py` is shared, so it must not assume it serves a pass.** It takes an already-obtained response plus what is needed to continue that response's thread; hardcoding `pass_prompt(label)` inside it looks right for all ten passes and hands the reviewer a source-grounding prompt mid-review. Its `on_response` hook is where §25's granted-call record attaches, so every retry response must reach it — not just the last or the successful one. Caller-neutrality covers three surfaces (2026-08-04 hardening): the corrective wording names no shape ("the JSON your original instructions asked for"), the parse error says "Response" not "Pass", and a `context` parameter is forwarded to every continuation — the reviewer's tool restriction binds on every turn of the review, not just turn 1. The reviewer's own prompt is built with `catalogs=False` so it is never invited to call tools its `allowed_tools` excludes.

**`write_run_artifacts` now has two production call sites** (`main.run_research` and the TUI's `/research` worker). It had one, which is why a TUI research run produced no `/output/<run_id>/` at all — the same "whichever shell remembers it" failure that put §20's own invocation in the orchestrator instead. `07_review.json` follows `granted_calls.json`'s rule: written only when non-empty, so its presence is itself the signal that a run was reviewed, and it is the only durable record on a run with no consent route.

### 4.20 `core/compaction.py` — conversation compaction (ROADMAP_v2 §21a)

**Belongs here:** when a thread should be compacted (`should_compact`, in two modes
— `working_set` for chat, `backstop` for machinery threads, M6 — **derived from
`ConversationThread.kind` since batch 16's #43**: research_pass and subagent
threads get the backstop wherever they are resumed, chat threads the ordinary
trigger, and an explicit `compaction_mode` beats both), what may be folded
(`compactable_span` and its three floors, M4/M5), running the compactor agent
(`compact`, plus the ratio-retry loop), and #90's input gate: a span too large
for one call forces chain with a WARNING when a previous summary exists and is
truncated oldest-first with the cut stated in the instruction AND the stored
summary otherwise. Also `pin_measurements`, the numbers behind pin.py's cap
— which takes an optional `(model, provider_name)` since batch 148, because
#89's cap is a fraction of the trigger that FIRES and that has been derived
per model since batch 44 (S11-06, A22). Without a pair it reads the
configured trigger, which is what every caller got before.
Owns the re-entrancy guard: the compactor is an agent, so compacting runs the
loop, which evaluates the trigger.

**`compact()` returns an outcome dict, never None** (batch 16, #44): every exit —
folded / blocked / all-pinned / missing-agent / no-progress / reentrant /
empty-summary — carries `{status, kind, text}`. Reportability lives with the
caller: `_maybe_compact` says standing conditions (blocked, all-pinned,
missing-agent) ONCE PER RUN, notice and WARNING together under the same dedup;
per-evaluation WARNINGs inside this module were #44. The TUI `/compact` worker
renders whatever status comes back.

**`all-pinned` is decided on the SEGMENT, not on the strategy** (batch 148,
S11-02). That branch read `if not segment and not
chaining:` from the day it was written, and batch 16 made `chain` the
default — so the shipped strategy fell through the one branch built for the
state it had reached, into the harm the no-progress guard twenty lines above
names as its own reason for existing: chain prepends the previous summary to
the segment, so an EMPTY segment makes the compactor's whole input its own
last answer. Measured: a 2,489-character checkpoint came back as 23
characters, reported as `status="folded"`, "0 earlier messages compacted into
a summary". An empty segment means pinned and nothing else —
`history_through` excludes pinned rows (AC2) and excludes nothing else — so
the message is as true under chain as under rederive, and an explicit
`/compact` is refused there for the reason the no-progress guard refuses
one.

**Does NOT belong here:** *where* the trigger is evaluated — `core/loop.py` calls in
at a turn boundary and between steps, because that is the one choke point all three
shells pass through. Assembling the derived view — `core/memory.py` owns that, and
`compact()` asks it to rebuild rather than splicing a summary in. Resolving settings
— `core/config_loader.py`'s `effective_compaction()`, which owns the merge (and
resolving here would be an import cycle, since this module reaches `agents.manager`).

**The trigger is a working-set target, not `context_limit - buffer`** (M1). §21
specified the latter and it cannot fire: a window-derived threshold sits at a size
a working thread never reaches. The trigger reads measured context size
(`memory.last_input_tokens`) -- an estimate, marked as one, between a fold or a call that
reported no input count and the next measurement (ROADMAP_v3 §128) -- and has NEVER read the billing meter — batch 27 (#4)
made that split explicit: there is no default spend ceiling at all, and the only
cap is the user's settings.json `max_token_budget`. A REMEMBERED window (`core/model_windows.py`, §44) sits above everything below and is checked first, bound to the `(provider, model)` it was set for and kept across launches. Under it, `MODEL_CONTEXT_WINDOWS` is
now the FALLBACK for the window rather than its only source — `context_limit()`
prefers what the provider reported (`core/client.py:context_window_for`, cached
per `(provider, model)` and primed on the path every send crosses) and
normalizes the model id before consulting the table. It feeds the pipeline
backstop — ordered against the working-set trigger since batch 148, not
merely given a bigger margin, because below a 200,000-token window the fixed
margin made it fire FIRST (S11-04, §65) — **and**
`_input_budget()`, which sets the summarizer's one-call ceiling
and gates the lossy truncation in `summarize_thread()` — so a wrong entry costs
discarded thread content, not merely a mistimed backstop.

**And the floor says when it has left no room** (batch 148, S11-03, A24).
The dependent floor is applied with no reference to the window, so at or
below 8,000 the trigger it returns is ABOVE the window and `used` — the
provider's own count of what it was sent — can never reach it: measured on
4,096, `should_compact` answers "warn" at every value from 1 to 4,097 and
"compact" at none of them, while `warn_at` collapses to 1 so the only line
the user saw was "approaching the compaction threshold", constant and false.
`derived_trigger` now emits one WARNING per (provider, model) when the FLOOR
is what bound the trigger and the headroom left is under one bounded read,
with two wordings — cannot fire at all, or fires with 191 tokens to grow
into — and both name the two settings that produce the floor, since lowering
them is the only remedy. It fires at or below a 10,666-token window and
nowhere above: above that the headroom CAP is what binds, the cap is
deliberate, and the remedy there is a bigger model rather than a setting
(TECHNICAL_DEBT 96).

**Measurement is by characters and says so** (M10). No tokenizer is available
offline and `usage["input_tokens"]` measures a whole prompt, not a segment. The
proxy appears on both sides of every comparison this module makes, so its accuracy
cancels — never compare a value derived from it against a provider's token count.

**The ratio retry is §3's JSON-retry loop with a length check in place of a parse**,
deliberately not routed through `core/reasoning/json_retry.py`: that module takes a
run trace and names passes, and bending it to serve memory would invert the
dependency for three lines of shared structure.

### 4.21 `memories/` — durable cross-thread memory (ROADMAP_v2 §21b)

**Belongs here:** which memories a session may see (`scope_path`, `visible` — D25's
project/global split keyed to M12's `project_path` column), how many reach a prompt
(`prompt_fragment` and M14's cap), and §16's `/memories` / `/forget` commands.
Mirrors `skills/` deliberately: a manager over rows the loader does not own, holding
no session state, plus a single `prompt_fragment()`.

**Does NOT belong here:** persistence (`storage.py`'s `UserMemory` + CRUD), the
decision to write one (`tools/builtin/remember.py` plus D26's approval gate), and
WHERE the fragment is appended — `agents/manager.py` for an agent run and each shell
for a plain chat turn.

**THE FRAGMENT IS APPENDED OUTSIDE `with_catalogs()`** (M13). That function feeds
`pass_prompt()`, so a memory added inside it would land in all ten research passes,
from a shell that wrote none of them. §19 recorded this as K6 for skill bodies; §21b
is its second instance, and the reason the fragment is appended by its callers rather
than by the assembly point they share.

**A package under the project root, not a module under `core/`** — `core/memory.py`
already means the in-run conversation state, and two names that close together is a
trap rather than a convention.

### 4.21b Thread summaries and cross-thread references (ROADMAP_v2 §21c)

The last third of §21. A thread can be distilled on demand, and one thread's
distillation can be attached to another as context. Built almost entirely from §21a's
parts, so the file contracts matter more than the new code does.

**`storage.ThreadSummary` is a SEPARATE TABLE from `CompactionCheckpoint`, and that is
the section's central decision** (M18). The two carry nearly the same columns and mean
opposite things:

| | `CompactionCheckpoint` | `ThreadSummary` |
|---|---|---|
| effect | CHANGES what the model sees — `latest_checkpoint` feeds `_derived_view` | changes nothing about the thread |
| read by | `ConversationMemory` every turn | `/summary` to show a person, `/ref` to inject elsewhere |
| stale row | un-compacts a live conversation, silently and durably | describes a thread as it was; `advances()` notices |

So a summary row in the checkpoint table would compact the thread it was only meant to
describe, and would win by being newest. Separate tables make that impossible rather
than warned about — and `save_thread_summary` therefore has **no** advance guard, which
its docstring explains so nobody copies `save_checkpoint`'s or routes a summary through
it to get one.

**`compaction.summarize_thread()` describes; `compact()` folds** (M20). Same summariser,
different requests. It reads `archive_history()` rather than the derived view (T3's
reasoning), so a summary of a compacted thread describes the conversation instead of
describing the summary of it. Its target is `config.SUMMARY_TARGET_CHARS` — **absolute,
not a `COMPACTION_TARGET_RATIOS` entry**, because §21c's consumer is a prompt tier
present on every turn of the referencing thread, where nothing it replaces bounds it. A
thread already shorter than that is stored verbatim with no model call at all.

**`core/loop.py` owns the tier: `with_refs` / `attach_ref` / `clear_refs`.**

*Belongs there:* one reader and one writer, beside `with_goal` and taking the same
argument, because a reference is THREAD state — attached by a person, persisting across
a resume, applying whichever agent is active. Both shells go through them, so neither can
disagree about the cap or the stored shape.

*Does NOT belong there:* the summarising (that is `core/compaction.py`), the storage
(`storage.py`), or the picking (each shell). And `agents/manager.system_prompt_for()` is
deliberately NOT a third call site the way it is for memories: it has no memory object,
and a ref is not an agent's opt-in.

**`with_refs` is appended OUTSIDE `with_catalogs()`** — §19's K6, third instance after
§21b's M13. It is also appended **unconditionally**, unlike `with_memories`: copying the
`if system_prompt is None` guard from the line above would make an active agent lose
every attached reference, which is why that has its own test.

**The cap refuses rather than dropping** (`config.MAX_INJECTED_REFS`). A reference is
something a person chose by name, so making room silently is what M15's rule against
substring removal exists to prevent. The fragment states the cap when it truncates (M14)
and says outright that its contents are not this conversation's history — the same risk
`SUMMARY_PREFIX` addresses one section earlier.

**The CLI got flags, then commands too** (M21, amended by ROADMAP_v3 §89). `--summary
[thread]` and a repeatable `--ref <thread>` mirror `--memories` / `--forget`, and stay for a
scripted run; since §89 the CLI also has `/summary` and `/ref` mid-conversation, in
`cli_commands.py`. The TUI's `/summary` and `/ref [--list|--clear]` live in
`memories/tui_commands.py` with §21b's pair — same section's family, and `/ref` reads what
`/summary` writes. Both shells' pairs bind to the one catalog in `core/commands.py`.

### 4.22 `core/reasoning/events.py` + the pipeline generator (ROADMAP_v2 §22)

**Belongs here:** `PipelineEvent` and `PIPELINE_EVENT_KINDS` — the kinds
`stream_deep_research_pipeline()` yields and nothing else. §22's seven were
`pass_start`, `pass_complete`, `trace_line`, `claim_extracted`, `claim_tiered`,
`retry`, `run_complete`; §26 added `stage`, `tool_call`, `tool_result` and
`pass_activity`. It is a leaf module: a dataclass, a tuple of names, and the recorded
reasoning for both.

**Growing this type is what P1 chose it for**, and is the opposite of growing
`LoopEvent`. The discriminator here is in the data, so a reader of `kind` cannot be
wrong about which fields to trust; `LoopEvent`'s rule lives in a docstring, so a
seventh field there widens a convention nothing checks — which is why that one is
test-pinned at six and this one is not pinned at all.

**Does NOT belong here:** when an event is emitted (`orchestrator.py`), how one is
rendered (`tui/app.py`, `main.py`), or anything a `LoopEvent` describes.

**A separate, kind-discriminated type — decision P1, and §22 AC4 required it be made
before any event was added.** `LoopEvent` is a flat dataclass whose "exactly one field
is populated" convention lives in a docstring rather than in the type. That was right
for six kinds; §22 adds seven of a different family and §23 adds more, at which point
~15 optional fields with valid combinations described only in prose stops paying for
itself. The two families also have different consumers and different lifetimes: a
`LoopEvent` describes one model call and lives for a turn, a `PipelineEvent` describes
a ten-pass run and lives for the run. A tagged union for both was rejected as
disproportionate — it rewrites every `if event.token_delta:` read in `tui/app.py`,
`core/loop.py` and the streaming tests, a §13-scale breakage inside a §22 change.
`test_pipeline_events.py` pins the consequence: `LoopEvent` still has exactly six
fields, so a §23 event landing there turns the decision red rather than making it by
accretion.

**Three names where there was one, exactly §13's shape.**
`stream_deep_research_pipeline()` is the generator, `run_pipeline_to_completion()` is
the drainer (including the same `RuntimeError` when a generator ends without its
terminal event), and `run_deep_research_pipeline()` is the drainer applied to the
generator — unchanged in signature and behaviour, which is §22 AC1. The public name
did **not** become the generator: fifteen test sites, `main.py` and `tui/app.py` all
call it, and only a shell that wants live progress needs the generator.

**`_Progress` is the one place a trace line is recorded (AC3), and it derives rather
than duplicates.** Before §22 this file paired `run.log(...)` with
`update_pipeline_run(...)` at twenty call sites — and `run.trace` had three writers,
of which two checkpointed nowhere (`review.py`'s fifteen `run.log()` calls,
`json_retry.py`'s bare `trace.append()` per failed parse). Adding a per-call-site event
emission would have made two independent writers of related data, which §22 warns
about by name. So both persistence and events are derived from `run.trace` itself via
a watermark: `checkpoint()` persists, then yields every line appended since it last
ran. The other two writers are carried without either module knowing this exists,
which is also why a JSON-parse retry needs no event kind of its own.

**Persist BEFORE emitting, not after.** A generator only advances while someone
iterates it, so yielding first would let a consumer that abandons the run between the
yield and the persist take that checkpoint down with it — §5's durability would
silently start depending on a UI's willingness to keep reading.

**An abandoned generator leaves `status='running'`, deliberately.** A consumer that
stops iterating raises `GeneratorExit` inside the pipeline's `try`, which
`except Exception` does not catch. That is honest — the run was abandoned, not failed
— and flipping it to `'failed'` would make an interrupted run indistinguishable from
a broken one. What must hold is that the checkpoints already taken survive, which is
what the persist-before-emit ordering guarantees. Test-pinned.

**The watermark lives on `_Progress`, not on `PipelineRun`.** `base.py` is data only
and §5 serializes that object; a field meaningful only inside a live generator has no
business in a persisted row.

### 4.26 Research legibility — pass internals, code stages, the claims view (ROADMAP_v2 §26)

§22 made the pipeline report *that* it was working. §26 makes a run readable: what a
pass is doing, which stages ran, what the claims actually say, and how to get any of it
out of the terminal.

**`stream_deep_research_mode()` is a second generator/drainer pair in `core/loop.py`,
and `run_deep_research_mode()` is its drainer** — unchanged in signature and return
type, which is what every pre-§26 caller depends on. This is the project's own shape
for the third time (`_run`/`run_to_completion`,
`stream_deep_research_pipeline`/`run_deep_research_pipeline`). A callback or observer
parameter on the existing function was rejected: §23 AC1 exists to stop a third bespoke
request/response channel appearing beside `permission_channel` and `ApprovalProvider`.

**The response is RETURNED, not read off the terminal event.** `thread_id` is attached
after the loop finishes, so `return_value_of()` exists beside `run_to_completion()`
rather than as a branch inside it — and `_translate` uses `next()` rather than a `for`
loop for the same reason, since a `for` loop swallows a generator's return value. Get
this wrong and every pass gets a response with no `thread_id`, whose only symptom is
§3's JSON retry silently opening a new thread instead of correcting the failed one.

**Translation happens in ONE place**, `orchestrator._translate()`, consumed by both
`_run_pass` and `_run_pass_with_json_retry`. Two emission sites for one translation is
how they drift; this file already has the twenty-checkpoint version of that mistake in
its history.

**The param digest is redacted at the boundary, before truncation.** Tool *arguments*
are the genuinely unscanned path: §25 R5 added `check_input_policy()`, but that
**refuses** a call rather than redacting one, and `dispatch()`'s `check_output_policy`
only ever saw results. Redacting after truncating would cut a credential below the
20-character minimum its pattern needs and leave the fragment matching nothing.

**Zero-LLM stages get their own kind, not a `pass_start`/`pass_complete` pair.** A code
stage completes in the time it takes to yield, so a consumer showing it as "running"
would be showing a state that never exists. `D2` emits **once per retry round**, outside
the per-claim loop — inside it, a round that exhausted six claims would read as six
separate stages.

**There is deliberately no step event.** §26 set out to report which model call a pass
was on, and `_run()` has no step marker to read: within a step it yields
`tool_call_start`/`tool_result` in pairs, and between steps it yields nothing unless the
model happened to stream text. Inferring a boundary from that interleaving would be a
guess presented as a fact, and a real marker would mean growing `LoopEvent`. So a
consumer counts `tool_call` events itself — derivation, not a second writer — and
`pass_activity` (a throttled running character total, never the content) covers the
passes that call no tools at all.

**Colour is resolved from the `Theme` object, not from literals.** Everything else in
the TUI styles itself through `app.tcss`'s theme variables; a `RichLog` cannot, because
it renders Rich `Text` and a Rich style needs a concrete colour. `themes.role_styles()`
holds the mapping so the same property survives: no literal, and a new theme needs no
edit. Only `warning`/`error`/`success` are shared by every theme, so severity uses those
three and identity uses the per-variant hues.

**`Transcript._entries` is the source of truth for replay and for `/copy`.** A `RichLog`
stores rendered segments, so a `/theme` switch cannot restyle what is on screen —
`rerender()` replays from the entry log. Every write path must go through `_emit()`, or
a line appears on screen and is absent from both the replay and the copy.

**A terminal resize replays it too, and by a second door** (batch 112,
`TECHNICAL_DEBT.md` 23). Nothing already drawn re-wraps itself, so a widened
window left every earlier row at its old width. `rerender()` cannot serve:
it flushes first, which ends an open answer span and would split a live
answer into two entries under two labels. `reflow()` is the same replay
without the flush -- it hands an open span's half-drawn line back to the
pending buffer, redraws, and re-commits at the new width -- debounced, keyed
on the wrap width actually changing, and restoring the reader's position as
a fraction rather than a row, because the row count changes with the width.

Source of truth means READ from, not shadowed. `last_answer()` scans the log backwards
for the newest `assistant` entry, which is what `/copy last` hands over; the app kept a
`_last_response` field beside it until batch 48, fed by whichever flush site remembered
to capture `flush_stream()`'s return, and the one that mattered did not — the terminal
`final_response` event flushes first and discards, so `on_turn_finished`'s flush found
the span closed and returned `""`. `reset()` clears the log, which is the per-thread
reset §27 AC4 and §43 RM2 ask for.

**The transcript renders as the answer arrives (§38).** Deltas used to be buffered whole
and drawn only by `flush_stream()`, so an answer with no tool calls appeared in one lump at
`TurnFinished`. `RichLog` appends and cannot rewrite a drawn row, so a chunk is now committed
when it ends where a rendered row ends: through the last newline, and past that a tail longer
than one row up to its last space — which is what streams a single long paragraph, and why
the wrap is computed here rather than left to Rich. An open ``` fence is held until it closes
(checked against `_stream_text + chunk`, not the whole buffer, so a prefix cannot end inside a
block), which is what preserves the syntax highlighting above. A streamed span still produces
exactly ONE `_entries` row, updated in place — the `_emit()` obligation kept by a different
route, since appending per chunk splits a copied answer and draws a label per fragment.

**Thinking has an inline form and a collapsed one, and one closing path.** `tui.show_thinking`
(default `True`) renders reasoning as a bar-prefixed block in the `thinking` palette role;
off, `ThinkingIndicator` — a `Static` under the transcript — shows an animated ellipsis,
because a `RichLog` row cannot animate. Both are ended by `VenastineApp._end_thinking()`,
which every non-thinking event calls. `_write_thinking_chunk` must close an open answer through
`_close_answer()` rather than `flush_stream()`: the latter re-enters `end_thinking()` while
`_thinking_pending` still holds the remainder of the chunk being committed, emitting it as a
stray entry and then dropping it.

**`/copy` was the only way out of the transcript until ROADMAP_v3 §103, and the textual
8.2.8 pin did NOT change that** — which corrects what stood here. Terminal text selection
arrived at **2.0.0**, not 3.x (`App.ALLOW_SELECT`, `Widget.ALLOW_SELECT`,
`Widget.get_selection`, `Screen.get_selected_text`), and `RichLog.allow_select` has
never existed in any release. `RichLog` implements no `get_selection`, and the default
`Widget.get_selection` extracts from `self._render()` — which for a `ScrollView`
subclass is a debug `rich.panel.Panel`, not a `Text` or `Content`, so it answers
`None`. Making the transcript selectable meant writing `Transcript.get_selection`
ourselves, and batch 281 did (§103): `render_line` adds the `offset` metadata the
screen maps a pointer through, and `get_selection` returns the rows as drawn rather than
`_entries`' source text, the owner's choice. `/copy` stays for the source text.
`App.copy_to_clipboard`
writes OSC 52, which **cannot be confirmed**: the terminal either honours the escape or
ignores it and nothing comes back. So the message says what was sent rather than
claiming it arrived, and `--file` is the route that provably worked.

**`all` and `conversation` are two targets because they answer two questions.** `all` is
the superset — the transcript entire, plus the report and the claims that never reach it
(#140) — so it carries the harness's own lines, which are what reconstructs what
happened. `conversation` is the exchange without them, and the split lives in
`tui/widgets.py` as `CONVERSATION_ROLES` / `META_ROLES` feeding `as_text(roles=...)`. An
allowlist, so an unclassified role is absent from the copy rather than leaking into it;
`tests/test_themes.py` fails on a role that is in neither set. Classification is about
COPY, not about the §43 label: a research run's tool lines are `pipeline_tool` —
CONVERSATION, so batch 48's "the query, the tool lines and the report" copy shape is
unchanged — while only `tool` is a label OPENER, because the run's `venastine ›` belongs
to the report and not to the first call inside it.

**The claims view is bound to `ctrl+l`, not `ctrl+k`.** Textual's `Input` binds `ctrl+k`
to `delete_right_all` and holds focus almost always, so a `ctrl+k` binding here would be
shadowed — pressing it would silently delete the rest of the typed line. Verified
against the installed version per D22, and test-pinned by pressing the key with text in
the input.

**`ClaimsScreen` takes plain dicts, never `Claim` objects.** Its three sources are
`vars(c)` for a finished in-session run, `load_pipeline_run()` for an earlier one (which
already returns the dicts `vars(c)` wrote), and the partial picture assembled from
events mid-run. One shape means no branch inside the renderer, and it is the shape §5
already persists.

### 4.27 Thread legibility — replay, thread kinds, and the legacy classification (ROADMAP_v2 §27)

Two independent bugs, both found by using the app rather than reading it: resuming a
thread displayed nothing (and left the previous thread's transcript on screen under the
new id), and the picker listed far more threads than there had ever been conversations.

**`core/replay.py` owns what a stored thread LOOKS LIKE; the shells only paint it.**

*Belongs here:* the read (which rows), the policy (which of them are shown, and in what
form), and the redaction of a replayed tool call. `replay_entries(thread_id)` returns
`(role, text)` pairs whose roles are transcript palette roles, so `tui/widgets.py` can
style them with what it already has and `main.py` can label them "You:" / "Agent:".

*Does NOT belong here:* painting, labels, or widget calls. And not a second copy in
either shell — D12 makes the CLI permanent, so a per-shell renderer would let the two
disagree about whether tool results are shown, which is policy.

**It reads `storage.archive_history()`, never `memory.messages`** (T3). The derived view
on a compacted thread begins with the synthesized summary that §21a's M8 says must never
be mistaken for something a person said — replaying it renders harness-generated text
under a `you ›` label. The same reasoning applies to `list_threads()`' new `preview`
field, which is also read from the archive.

**Tool calls replay as one line; tool RESULTS are skipped** (T4). A grounding-heavy
thread carries hundreds of kilobytes of fetched page text in those rows, and the call is
what says what happened. The line's parameter digest comes from
`safety/policy_enforcement.param_digest` — **moved there in §27**, beside
`redact_secrets`, because the replay renderer is its second caller and the
redact-before-truncate ordering must not exist as two copies.

**`ConversationThread.kind` (T1) is a column, and deliberately unindexed.** An
`extra_data` key would need no migration but would force `list_threads()` to load every
row and filter in Python, and that is the one query which must stay cheap on a database
gaining ~15 rows per research run. No index, because `ensure_columns()` ALTERs a column
in without building one and `create_all()` adds none to an existing table — `index=True`
would mean an index on fresh databases and none on migrated ones, a divergence visible
only as a performance difference.

**Three kinds, five creation paths.** `chat` is the default, so every existing caller
keeps creating conversations. `research_pass` comes from `stream_deep_research_mode()`
— the fresh thread per pass is a locked invariant, and the missing label was the bug.
`subagent` covers `spawn_subagent`, §20's reviewer (which §20 already calls a subagent,
so it gets no fourth kind) and **§21a's compactor, which §27's spec did not count** —
every automatic compaction creates a thread, so the picker filled up fastest on exactly
the long conversations §21a exists to serve.

**`ConversationMemory` learns nothing from `kind`.** It takes the kwarg and forwards it
to `storage.create_thread`, passing through `__init__` and nothing more: it owns active
in-run state and must stay unaware of what data exists. It is ignored when `thread_id`
is given, because resuming is not reclassification.

**Hiding a pass thread must not orphan it.** `PipelineRun.pass_threads` (T2) records
`{"pass", "thread_id"}` per pass — a `list[dict]` for the same reason `granted_calls` and
`subagent_reviews` are, and the run's OWN list shared by reference, so the record exists
at every §5 checkpoint and on the failure path. Recorded BEFORE
`_check_not_truncated()`, which raises for a pass cut off mid-tool-call: that pass's
thread is the one most worth opening. It persists as a checkpointed
`pass_threads_json` column and is written to `output/<run_id>/pass_threads.json`.

**The legacy classification is separate from the migration, and idempotent by
construction.** `ensure_columns()` is additive and never backfills (M7), so the column
arrives with every existing row defaulted to `chat`.
`pipeline_storage.classify_legacy_pass_threads(connection)` runs at every launch, right
after `create_db_and_tables()`, as raw SQL over a DBAPI connection — the same seam
`ensure_columns` uses, and for the same reason (the suite's fake `sqlmodel` can run
neither DDL nor a correlated subquery, and a seam that only works in production is not a
seam). It moves only `chat` rows inside a **finished** run's window; the signal is
structural rather than heuristic, since the CLI is blocked inside the synchronous
pipeline call and the TUI's `_busy` guard refuses `/new` and thread switching mid-run. A
run with `finished_at IS NULL` (§22's abandoned generator) has no closing bound and is
skipped: under-classifying leaves a straggler in the picker, over-classifying hides a
real conversation, and only one of those is recoverable by the user. It lives in
`pipeline_storage.py` rather than `storage.py` because the signal is a pipeline fact and
`storage.py` must not learn what a run is.

**Resuming resets per-thread state** (AC4). `_last_run`, `_live_claims` and
`_last_response` survived a thread switch, so `/claims` or `ctrl+l` after a resume showed
the PREVIOUS thread's run under the new thread's id — the same class of bug the goal
banner already fixed in that same callback. `Transcript.reset()` is separate from
`rerender()`'s `clear()`: the latter keeps `_entries` on purpose so a `/theme` switch can
redraw them, while a resume must drop them or `/copy all` keeps returning a thread the
session has left.

### 4.28 `project_init/` — `/init` and the project documentation set (ROADMAP_v2 §24)

`/init` reads a project and scaffolds its documentation: a root `AGENTS.md` as the
hub, plus the documents it links. (§44 WS8 moved the hub there, reversing I9 --
`.venastine/` is configuration only now, and `CONTEXT.md` is gone outright rather
than kept as a fallback.) `--init` on the CLI (M21 — no command layer there).

**Five modules, split by what they can be wrong about.** `doc_sets.py` and `config_files.py`
are data and pure rendering (which documents and which settings, where each lives, what a
stub and a template look like), so both can be asserted directly. `manifest.py` is a
directory walk. `generator.py` is the only place
that *decides* anything, and both shells call it — §26's L6 and §27's T5 again, because a
per-shell implementation is how the CLI and the TUI come to disagree about whether an
existing document is overwritten, which is policy and not painting. `tui_commands.py`
does the three things only a TUI can: run the work off the UI thread, render a diff, and
put a modal in front of a human.

**The reason the two scoped tools exist at all.** §24's spec preferred routing the write
through the existing `write` tool. That is not possible: `write` is not merely `False` by
default in `config.ToolPermissions` but unoverridable at runtime — `is_tool_allowed()`
reads the dataclass directly, `settings.json` has no `permissions` section (and
`_KNOWN_SETTINGS` *raises* on an unknown key), and D14 forbids a `ToolContext` widening
anything, with the global check running first and unconditionally. `dispatch("write", …)`
raises `ToolCallDenied` **before** the `approval_callback` is consulted, for every user.
`read` is blocked identically, ruling out an exploring agent by the same mechanism. So
§24 adds `read_project_doc` and `write_project_doc` instead of flipping either global,
which would have handed every agent and all ten research passes standing file access to
serve one command.

**`/init --config` and the one write that does NOT go through that tool** (batch 50, I14-I17).
`write_project_doc` denies `.venastine/` by path segment, naming `mcp.json` and `settings.json`
as the reason, so the third flag writes them directly under the same single consent — the shape
`_settle_trust` already uses to write the trust store from here. Widening the allowlist was the
alternative and is rejected in the record: `mcp.json` names a local command to execute, and the
tool is advertised to every run and all ten passes, not only to this one command.

The template is every setting with a shipped default, at that default, read from
`config_loader.shipped_defaults()` rather than retyped — `_validate_settings` raises on an
unknown key, so the file carries no comment, no `$schema` and no inert line, and it has to be
right the first time or the harness stops starting in that directory. Six keys are omitted
because a consumer reads them by PRESENCE, so writing their own default decides rather than
restates: the `/model` staleness pair, `effort`'s `_effort_named`, `compaction.trigger_tokens`
(which silently disables the window-derived trigger), and the two `is None` mode switches. What
survives is inert across the whole observable set including the log, and the run still names
every key the new file takes over from the user's own `settings.json` before it asks — a
project tier beats a user tier by presence (D29), which is true even of a file of defaults.

**`write_project_doc` has no path parameter.** It takes a document *name* from a fixed
allowlist, and the destination is derived -- the hub and everything else alike sit at
the project root. "Cannot be aimed elsewhere" USED TO BE STATED AS STRUCTURAL RATHER
THAN VALIDATED, and batch 146 found that a document name which is a LINK aims it
elsewhere: the write path had no realpath containment while `read_run` in the same
module had always resolved before deciding, so a cloned project carrying
`ARCHITECTURE.md -> ~/.bashrc` took the bytes to the link target under a consent that
named the in-project path. It is now structural AND validated -- the destination is
resolved and a name landing outside the project is refused in the sense the
unknown-name branch means, and the approval notice renders the resolved path so a
consent can never again name a file the bytes will not land on. The write also goes
through `json_store.write_text_atomic`, which replaces the name rather than writing
through it: `os.path.realpath` cannot see a HARDLINK at all, so no resolution closes
that half. The allowlist is the union of both sets plus the hub, so a research project
that grows a codebase can gain an `ARCHITECTURE.md` without being re-classified first.

**`read_project_doc`'s narrow set is load-bearing, not tidiness.** A registered tool with
permission `True` is advertised to EVERY run — the initializer's `allowed_tools` narrows
*that agent*, not plain chat and not a research pass. Restricting it to documentation and
manifests (and denying `.venastine/`, `.env*` and `providers.json`) keeps it out of source
files — widening it to those would quietly turn it into `read` with no approval gate.

**What it does reach is larger than "the project's own README", which is what this paragraph
used to say (audit #97).** The tool takes a *path*, resolves it anywhere under the project,
and admits `.md` / `.markdown` / `.rst` / `.txt` plus ten named build files. Measured against
the real tool on this repository: **40 files, ~1.1 MB, at depths 0 through 3.** In a
documentation-heavy project that is on the order of a megabyte, not a page. I2's scope is not
violated — the decision says "documentation, not text files", and documentation is what
shipped — but the sentence quantifying it was understated, which is the one direction a
security bound should not be wrong in.

Worth naming separately, because it does not follow from the extension list: when the resolved
project *is* the harness directory, which is how `python main.py` is normally run, the readable
set includes **every agent and skill body** under `agents/builtin/`, `agents/variants/` and `skills/builtin/`.
Those are prompts rather than credentials, so it is a note rather than a breach — but a
prompt-injected pass can read the system prompt of every agent it might later be asked to spawn.

**One consent, covering a named list.** `write_project_doc` is approval-gated, so a naive
implementation prompts eight times for one command — the shape of consent that gets
clicked through. The user sees the hub's diff and the exact list of files once,
and that answer is passed as `approval_callback` to each dispatch: the same move
`core/loop.py` makes after a channel approval. With no way to ask, nothing is written
(§25's V6, sixth instance).

**Only the hub is generated; the rest are stubs.** One model call drafts the hub —
short, factual, and re-sent with every request, so every sentence is paid for repeatedly.
The others are templates carrying real headings and a what-belongs/what-does-not pair,
interpolating only facts the manifest established deterministically. A DEVLOG invented
for a project with no history is confident fiction in a file that then gets committed,
linked from the hub, and read as established.

**The index is a pure function of the project kind**, and that was a bug fix. Marking
which documents already existed made the index change on the second `/init` purely
because the first had created them — rewriting the hub for no reason, defeating the
"nothing to do" path, and labelling documents `/init` had authored moments earlier as
preserved pre-existing work. Which files a run left alone is a fact about that run and is
in its report.

**Trust is settled after the write, and only for a project that was already trusted.**
The state is captured *before* it, because the D17 content hash has moved afterwards and
`is_trusted()` then answers `False` for a project that was trusted a moment ago — exactly
the state the distinction exists to tell apart. An untrusted project is left untrusted:
its `.venastine/` may already hold agents, skills and an `mcp.json` that arrived with a
cloned repo, and granting as a side effect of `/init` would wave all of it through.
The hub is never special-cased out of the hash -- and since WS9 the root `AGENTS.md`
is inside `content_files()`, so that statement covers it where it now lives.

### 4.29 `core/interaction.py` — the response channel (ROADMAP_v2 §23)

Five ways to ask a human something became one. `permission_channel` (§13, a
`queue.Queue` of booleans), `ApprovalProvider` (§25, a callable), `ReviewConsent`
(§20, another callable) and §24's two TUI methods were the same exchange with
five sets of plumbing, each re-deriving what a dismissal carries, what a timeout
means, how shutdown releases a parked worker, and how a malformed answer decodes.

**The dataclasses are the cheap part; `decode` is the point.** A
`Request(kind, payload, notice)` / `ResponseChannel(ask, honour_run_scope)` pair
is nearly free to write badly — five call sites can each build one and still each
invent their own failure handling. What pays is that every route into an answer —
no channel, a callback that raised, a timeout, a shutdown release's bare `False`,
a return of the wrong shape — funnels through one function owning the declining
default per kind. §25's "the inability to ask is not permission to proceed" stops
being a habit five places remember.

**`decode` takes the REQUEST, not the kind**, because two kinds cannot be
validated without knowing what was asked. A `CHOICE` is valid only against the
options offered; a `SUBAGENT_SIGNOFF` subset only against the candidates listed.
That second one is a real control rather than tidiness: a shell returning a tool
name nobody offered must not thereby grant it, and the intersection is what stops
it. `decode(Request(kind), None) == SAFE_DEFAULTS[kind]` for every kind, pinned by
a test, which is what lets `ask()` route its failure paths through `decode` rather
than reading the table.

**Every default declines, and review's is the strictest.** Review decoding
requires a well-formed `(decision, notes)` pair — the two decoders it replaced
disagreed about a bare `"accept"` string, neither behaviour was tested, and strict
won because review is the only kind whose *permissive* failure applies an edit
rather than declining one.

**The loop asks the registry what shape of question a tool needs.**
`ToolSpec.request_kind` and `ToolSpec.request_payload` sit beside `grant_scope`
and `approval_notice` for the same reason it does: no tool name appears in
`core/loop.py`. `spawn_subagent` sets `request_kind="subagent_signoff"` and
supplies the agent and its candidates, computed through the same
`manager.candidate_approvals()` that builds the notice — so the list shown, the
list offered and the list granted cannot drift.

**Per-tool sign-off (AC1b) is what proves the abstraction.** Approving a spawn
used to authorise the child's entire approval-gated set; §18 shipped it that way
as S1 precisely because a boolean channel cannot carry a list out and a subset
back. `_obtain_approval` now returns `(approved, grant)`, and the sign-off's
answer is three-way: `None` refuses the spawn, `set()` spawns with nothing
granted, a non-empty set grants those. The middle value is the fragile one, which
is why `decode` tests `isinstance` rather than truthiness.

**`RunInfo.signoffs` is keyed by (tool, subject)** — J8's amendment to S1.
`grant_scope="run"` meant a second spawn in the same turn was not asked at all,
and the test pinning that spawned agent `a` then agent `b`, so one prompt about
`a` silently covered `b`. Keying the memo by agent keeps the anti-noise intent
(the same agent twice is one prompt) without the part that was wrong.

**`tui/app.py` collapsed two paths into one.** The chat turn used to push its
modal from `on_loop_event` while the loop held a queue; an attended research pass
pushed from its worker. Both now go through `_ask_blocking`, and
`_blocking_modal` holds the park-on-a-queue mechanics that four asks had copied.
`_permission_channel` survives, but it is no longer the loop's channel — it is
this app's parked-worker queue, and it is what `_release_permission_channel`
reaches for when the app exits with a modal open.


**Slice 2 added one kind, `QUESTION`, whose answer is three-way.** `None` is
nobody answering — dismissed, timed out, no channel, or a shape `decode` cannot
read. A dict carrying `defer=True` is the spec's "chat about this" escape and is
a **real answer**: the user engaged and declined to pick, which tells the model
something a closed modal does not. Anything else is
`{"options": [...], "text": str, "defer": False}`, with the options intersected
against `payload["options"]` in **offered order** — J3's rule for its third time.

That is `SUBAGENT_SIGNOFF`'s `None`/`set()`/subset distinction one kind along,
and it is why the dict test is `isinstance` rather than truthiness: a blank
submission is someone who was present, not someone who was absent, and the tool
says different things about each.

**A kind is four edits plus two renderers.** A constant, a `SAFE_DEFAULTS`
entry, a `decode` branch, and a branch in each shell's dispatcher
(`tui/app.py`'s `_ask_blocking`, `main.py`'s `ask`). The renderers are not
optional: a kind a shell does not render falls through to `None`, which `decode`
turns into the declining default — so the feature reports "nobody answered" on
every run in that shell while looking wired up. `CONFIRM` and `CHOICE` are in
exactly that state on the CLI today, masked only because `/init` supplies its own
callbacks instead of going through the channel.

`tests/test_interaction.py` parametrizes its invariant tests over
`sorted(SAFE_DEFAULTS)`, so a new kind inherits J4's default check and the
every-default-declines check without being named in either.

**The two tools this existed for** are `ask_user` (`tools/builtin/ask_user.py`)
and `todo_write` (`tools/builtin/todo.py`). Neither goes through the approval
bridge and neither is gated (J12/J9) — see §11's entries for why, and for the
generic tool-result `notice` route that feeds the TUI's `TodoPanel`.

### 4.30 Source scoring — what a cited source is worth (ROADMAP_v2 §45)

Pass 3a returned two numbers per cited source, `authority_score` and
`similarity_score`, and one model invented both. Neither was validated, neither
was consumed by anything, and no source text survived the pass — so nothing
*could* have checked them. A run on disk scored a Pinterest pin
`similarity_score: 1.0` beside the Wikipedia article on the same claim. Five
modules replace that, and each owns one job.

**`core/reasoning/source_corpus.py` — what a claim was grounded IN.**

*Belongs here:* collecting `fetch_url` / `arxiv_search` / `web_search` results
into a run-scoped store keyed by normalised URL; redaction on entry; and **URL
identity for the pipeline** — every arXiv spelling (`abs`/`pdf`, versioned, the
`export.` host, the pre-2007 slashed id) collapsing onto one key, so a model
citing the paper it fetched is not told its own citation has no text.
*Does NOT belong here:* anything about what the text is worth. It stores and
serves; it does not score.
*Consumers:* `source_scoring` (windows and quote checks), `output_writer`
(`sources/`), `scholar` (which imports `arxiv_id_from_url` rather than
re-deriving it), and since ROADMAP_v3 §106 `fetch_url`, which hands it each
fetch's whole text (`hold`) and serves a research pass the run's copy
(`copy_at`) -- reaching it through `RunInfo.corpus`, never by import.
*Why this matters:* it attaches to `_translate` as a **second sink**, not a
change to it — §26's rule that a successful result body never reaches the UI is
untouched. Two copies of "what counts as the same paper" is how the corpus and
the scholarly lookup come to disagree about one source in one artifact.

**`core/reasoning/source_scoring.py` — the scoring stage.**

*Belongs here:* the domain-class table's *logic* (the table itself is data in
`config.py`); markup stripping; sentence-packed windowing; cosine and its
per-model calibration; the `EmbeddingScorer`'s batching, caching and give-up
flag; quote verification; and the per-source coercions with their trace lines.
*Does NOT belong here:* the model call itself (`core/client.embed_texts`), the
confidence formula (`confidence_scoring`), or any table of values (`config.yaml`).
*Why this matters:* **nothing here raises.** Every input is a value a model
produced; a source that cannot be scored is dropped, an out-of-range number is
clamped, and each is reported to `run.trace` aggregated by kind — sixty lines in
a twenty-line trace is the same as no trace. It is silent on a clean payload,
which `test_orchestrator`'s trace-order test depends on.

**`core/reasoning/scholar.py` — OpenAlex.**

*Belongs here:* DOI/arXiv resolution, peer-review detection, cohort percentiles,
author standing, and the one HTTP call, which is **injectable** so the whole
module is testable offline -- and, since ROADMAP_v3 §107, what each answer to
that call means: the status rules (OA3, OA4), the trace's wording of a failure
(OA5), and the OpenAlex key, read through `env_secrets` and sent only as a
header to `api.openalex.org` (OA1). A status is read in `_http_get`, not raised
by `raise_for_status`, so a test of a rule drives `_http_get` with
`_net_common.get` replaced, never an injected `fetch`, which skips it.
*Does NOT belong here:* anything about non-scholarly sources.
*Why this matters:* `fwci` and `citation_normalized_percentile` are null on
preprints — verified against the live API — and arXiv is the only scholarly
source this harness reaches, so the ready-made normalisation does not cover the
case that matters. Cohort counting does, and it self-calibrates across fields
because the comparison set is the same field. It is the **first network call in
this harness made by something that is not a registered tool**, so it does not
appear in `granted_calls.json`; that is stated rather than worked around, and it
is off by default.

**`core/pipeline_models.py` — the critic and embedder roles.**

*Belongs here:* the user-tier store for the two `(provider, model)` pairs that
are not the session model, and the precedence between it and `config.yaml`.
*Does NOT belong here:* deciding whether a model is a usable embedder — that is
`/embedder`'s probe, the same split `model_windows` has with `/window`.
*Why this matters:* it lives in `core/` because the pipeline reads it and D12
forbids core importing the shell (WS6's argument). Precedence **inverts**
`model_windows`: there a configured value could be confidently wrong about a
deployment, so the person won; here `config.yaml` is the harness default and the
store is a choice made at a command prompt.

**`core/client.embed_texts` — the embedding call.**

§33's rule applied to a second kind of model call: this file is where a model
call lives, and it shares `api_initialization` and its client cache with the
chat path. Three failure modes are treated as errors rather than data, because
each produces a *wrong number* downstream rather than an exception — a batch
reordered by the provider, a ragged batch, and all-zero vectors, which read as
"no source supports this claim" and are indistinguishable from a real finding.

**How it composes.** `_ground_and_score` in the orchestrator is the one seam both
grounding sites go through (Pass 3a and Pass 6b's re-validation), because a
source re-grounded after a revision must be re-scored against the revised claim.
**Which claims that round touches is the caller's to say** (ROADMAP_v3 §66, A26):
the seam's `claims` argument narrows the apply and the rescoring together, Pass
3a leaves it at the whole run because it is the first grounding, and the 6a/6b
loop passes its current batch. Before that it was wide at both ends while the
re-tiering beside it was narrow, so a 6b round rewrote the sources of claims D1
had already finished with — measured, a claim the payload never named had its
`quote_verified` recomputed against a corpus that round had grown.
Per-source quality is `authority × similarity`, aggregated as the max across a
claim's sources, and it **scales Pass 5's grounding component** rather than
adding a fourth weighted term — §10 shipped a fourth term and reversed it, and
scaling leaves the unscored formula literally unchanged so the byte-for-byte
regression guard holds by construction.

**Known gotcha.** The domain table is a *ranking*; the formula needs an
*evidential* scale. Feeding authority in raw multiplies two rank-scales and
collapses the tier — swept across the table, Nature, arXiv, Reddit and a
Pinterest pin all landed MEDIUM. `AUTHORITY_FULL_CREDIT` is what separates them,
and `test_confidence_scoring` sweeps the table so a future retune that collapses
it fails rather than shipping.

---

## 5. Request lifecycle — regular conversation, traced end to end

1. Caller calls `RunAgentLoop.run_agent_conversation(user_goal, model, provider_name, max_steps, max_total_tokens)`.
2. A `ConversationMemory()` is constructed (new thread) or resumed (`thread_id` given) — this calls into `storage.py`, which calls into `database.py`'s `engine`.
3. `memory.add_user_message(user_goal)` — appended to `.messages` AND persisted via `storage.save_message()`.
4. `RunAgentLoop._run()` begins its loop:
   a. `client = api_initialization(provider_name)` — cached after first call.
   b. `tool_schemas = registry.schemas(allowed_tools)` — `None` means every registered tool.
   c. `call_model_stream(client, provider_name, model, memory.messages, system_prompt, tool_schemas)` — this is where `_messages_for_provider()` and `_tools_for_provider()` translate the neutral shapes into the provider's actual wire format, the SDK call happens, and the raw response is parsed back into a normalized `ModelResponse`.
   d. Cumulative token usage is updated; budget checked (stop condition 3).
   e. If no tool calls: return (stop condition 1).
   f. Otherwise: `memory.add_assistant_message(response)`, then for each tool call: check `allowed_tools` membership, then `registry.dispatch(name, input)` — which itself checks `is_tool_allowed()` and `requires_approval()` before ever calling the tool's `run()` function. Result fed back via `memory.add_tool_result()`.
   g. Loop continues until one of the three stop conditions fires (stop condition 2 = `max_steps` exhausted).
5. Caller receives the final `ModelResponse`, with `.text`, `.tool_calls` (empty if complete), `.usage`, and `.stop_reason`.

## 6. Multi-provider abstraction — current state

**Anthropic:** fully implemented and verified end-to-end (real tool dispatch, not just mocked responses) — message translation, tool schema translation, response parsing, usage extraction.

**OpenAI-compatible** (OpenAI, and any provider in `providers.json` with `is_v1_compatible: true` — DeepSeek, Groq, Mistral, etc., since they all speak the OpenAI wire format): fully implemented and verified end-to-end the same way.

**Google:** fully implemented (ROADMAP §9) and covered by `test_client_translation.py` / `test_client_streaming.py`. See §4.7 for the three load-bearing shape differences (`system_instruction`, `role="model"`, `max_output_tokens`) and the streaming/usage details.

**Provider selection is currently per-call, not persisted per-thread.** Every call to `run_agent_conversation`/`run_deep_research_mode` takes `provider_name`/`model` fresh; nothing stops you from resuming a thread that was built with Anthropic's message shape and continuing it with OpenAI (this would likely break, since the neutral shape stored is provider-agnostic but was populated based on whichever provider actually ran — this hasn't been an issue in practice since every observed usage keeps one provider per thread, but it's not enforced).

## 7. The deep-research pipeline

### 7.1 Data model (`core/reasoning/base.py`)

```python
@dataclass
class Claim:
    id: str
    text: str
    type: Literal["factual", "synthesis", "speculative"]
    entities: list[str]
    source_span: str
    # populated by later passes:
    grounding_sources: list[dict]       # Pass 3a (factual claims only)
    grounding_status: Optional[str]     # "grounded" | "partial" | "ungrounded"
    fallacies: list[str]                # Pass 3b (factual claims only)
    contradictions: list[str]
    critic_severity: float
    assumption_flags: list[str]         # Pass 4 (ALL claims)
    confidence_tier: Optional[str]      # Pass 5 (pure code)
    score_breakdown: dict
    revision_text: Optional[str]        # 6a
    retry_count: int
    final_text: Optional[str]           # 6b / fallback
    annotation: Optional[str]

@dataclass
class PipelineRun:
    user_query: str
    run_id: Optional[UUID]      # §5 minimal core: PipelineRunRecord row id;
                                #   None in tests that bypass persistence
    plan: dict                  # Pass 0
    raw_response: str           # Pass 1
    claims: list[Claim]         # Pass 2, mutated throughout
    completeness: dict          # Pass 3c
    coverage_gaps: list[dict]   # Pass 5-derived, tagged UNVERIFIED_COVERAGE
    assumptions: dict           # Pass 4
    trace: list[str]            # human-readable audit log
    final_report: str
```

### 7.2 Pass sequence and what's an LLM call vs. pure code

| Pass | LLM call? | Reads | Produces |
|---|---|---|---|
| 0 — Preliminary plan | Yes | original query | forward-looking plan sketch (JSON) |
| 1 — Initial generation | Yes | query + plan (loose) | raw prose, NO self-hedging/self-tagging |
| 2 — Claim extraction | Yes | raw response only | list of `Claim`s, independently classified |
| **D0 — claim-type routing** | **No (pure code)** | claim types | factual → 3a/3b; synthesis/speculative → straight to 5 |
| 3a — Source grounding | Yes (batched, w/ tools) | factual claims, deduped entity list | grounding status per claim |
| 3b — Critic | Yes | raw response, factual claims + grounding | fallacies/contradictions/severity |
| 3c — Completeness | Yes | **original query + plan only, NOT raw_response** | gaps + coverage_score |
| 4 — Assumption audit | Yes | query, ALL claims, grounding, critic, **completeness** | hidden premises, per-claim flags |
| **5 — Confidence tiering** | **No (pure code)** | grounding, critic, completeness, assumptions | tier + score_breakdown per claim |
| **D1 — threshold check** | **No (pure code)** | tiers | flagged = tier in `{LOW, UNVERIFIED}` |
| 6a — Revise | Yes (ONE batched call, all flagged claims) | flagged claims + their specific feedback | revised text per claim |
| 6b — Re-validate | Yes (batched, re-runs 3a/3b logic) | revised claims only | fresh grounding + critic for that subset |
| **D2 — retry cap check** | **No (pure code)** | retry_count vs `MAX_PIPELINE_RETRIES` | loop back to 6a, or fallback |
| ↳ *where retry_count comes from* | **No (pure code)** | every claim still in `flagged` after 6a returns — the ROUND, not 6a's response (#74) | the cap above is reachable without the model's cooperation |
| Fallback | No (template) | — | tier forced to UNVERIFIED, templated note |
| 6c — Annotate | No (templated in this version) | clean claims | `[TIER]` tag attached |
| Merge | No (pure code) | — | final claim set assembled |
| Final synthesis | Yes | merged annotated claims + coverage gaps | human-facing report |

**Important non-obvious behaviors, found via testing, not assumed:**

- **Pass 6b does NOT re-run Pass 4.** It only re-runs 3a/3b logic on the revised subset. This means a claim flagged *purely* for an assumption-audit issue has no mechanism to clear during the retry loop — `assumption_flags` is never reassessed after revision — and will typically exhaust `MAX_PIPELINE_RETRIES` and end at the tier it scored, marked `loop_exhausted` (§105; it used to be relabelled `UNVERIFIED`), even if the revision genuinely addressed the assumption. This was confirmed via a full mocked pipeline run, not assumed. If you want assumption-flagged claims to be able to clear, Pass 6b (or a new step) needs to explicitly re-check assumption flags on the revised text — this is a real design decision, not yet made.
- **Each pass gets its own fresh `ConversationMemory` / thread** — passes do NOT share raw conversation history. What carries forward is the distilled JSON each pass produces, explicitly folded into the next pass's opening message by `orchestrator.py`. This is deliberate (keeps context lean, keeps each pass's concerns from leaking) — do not "simplify" this into one shared thread without understanding the tradeoff (see the reasoning discussion this design came from).
- **The scoring formula in `confidence_scoring.py` has a documented, tested subtlety:** for non-factual claims, the score cap (`NON_FACTUAL_SCORE_CAP`) is applied to the critic component BEFORE subtracting the assumption-flag penalty, not after. Applying it after would let the cap silently swallow the penalty whenever the pre-penalty score already exceeded it — this was a real bug, caught by testing two claims (one flagged, one not) that landed on the identical tier before the fix. Don't "simplify" this back to capping the final score.

### 7.3 Orchestrator entry point

```python
def run_deep_research_pipeline(user_query: str, model: str, provider_name: str = "ANTHROPIC") -> PipelineRun
```

Returns the full `PipelineRun` (not just the final report) — every intermediate pass's output, the trace log, and every claim's final tier are all inspectable, not just the finished prose.

**Malformed-JSON recovery (ROADMAP §3):** the eight JSON-emitting passes (0, 2, 3a, 3b, 3c, 4, 6a, 6b) go through `_run_pass_with_json_retry()` instead of bare `_run_pass()`. On a parse failure it re-enters the SAME pass-thread through the pass's own entry point (`stream_deep_research_mode(resume_thread=..., follow_up=...)`, ROADMAP_v3 §99, so the retry streams like the attempt) with a corrective follow-up (parse error + first 200 chars of the failed output + "respond with ONLY valid JSON"); the model sees its own failed turn because `_run()`'s always-persist behavior already wrote it to the thread. Up to `config.MAX_JSON_RETRIES` corrective attempts; an unrecoverable failure raises `ValueError`. The two plain-text passes (1, Final synthesis) stay on bare `_run_pass()` — they have nothing to parse — and since batch 267 an EMPTY reply from either is corrected the same way: `stream_until_text` sends RO6's no-text wording without its JSON half into the same thread, within the same `max_json_retries`, and a pass still empty raises `ValueError` (ROADMAP_v3 §95, RO6 amended). A corrective attempt is read by the first attempt's stop rule.

**Pipeline persistence wrap (ROADMAP §5 minimal core):** the whole pass sequence runs inside a try/except. On entry, `create_pipeline_run()` inserts a `PipelineRunRecord` (`status='running'`) and its id is stored on `run.run_id`. On clean completion, `update_pipeline_run(run.run_id, run, status='complete')` persists the final state into the record's separate columns (`claims_json` / `trace_json` / `coverage_gaps_json` / `pass_threads_json` / `candidates_json` / `final_report`). On any exception, the except block calls `update_pipeline_run(..., status='failed')` with the partial state before re-raising; if that storage write itself fails, the failure is logged at ERROR via the module logger (not `run.trace`, which would be inert once persistence has failed) and the original exception still propagates — the status update is best-effort and never masks the real error.

**Ensemble roster guard (ROADMAP §10, as revisited):** `_ensemble_roster(ensemble_mode)` raises `ValueError` before any work on three conditions — ensemble mode on with an empty `config.ENSEMBLE_MODELS`, a malformed entry, or fewer than two **distinct** `(provider_name, model)` pairs. A separate function so every refusal is testable without running a pipeline.

This *replaces* §16's sampling-parameter refusal, which guarded a mechanism that no longer exists: ensemble mode raised `temperature` on N runs of one model, and current Anthropic models reject that parameter, so §10 was built, documented as working, and could not run against `config.MODEL_NAME`'s default. What carries over is the reason. Refusing beats running degraded, because a degraded ensemble run does not fail — it generates N near-identical candidates, spends N times the tokens, and reports maximal cross-candidate consistency for every claim, feeding a falsely confident number into Pass 5.

**The distinctness check is that reason restated for the new mechanism.** Repeating one entry N times is exactly how the original defect can be recreated through the new config, since no sampling variation remains to make the candidates differ. Counting entries instead of distinct pairs is a pinned mutation.

Validated by **shape only** — provider names and API keys are not checked (E6), matching §16's `/model` (which warns rather than refuses on an empty `API_KEY`, so a local OpenAI-compatible endpoint stays usable) and MCP's "validation is by connecting". A candidate whose provider is unreachable is named, traced and skipped at run time instead; one survivor degrades to the single-candidate path. See §11 and ROADMAP.md §10's revisit note.

**Critic-model routing (ROADMAP §11):** when `config.CRITIC_MODEL` is set (a `dict` with `"provider_name"` and `"model"` keys), the orchestrator resolves `critic_provider`/`critic_model` once at the top of `run_deep_research_pipeline()` and routes Pass 3a, 3b, and 6c (which re-runs 3a/3b logic) to the critic provider/model instead of the generator's. Every other pass (0, 1, 2, 3c, 5, 6a, Final synthesis) keeps using the main `provider_name`/`model`. When `CRITIC_MODEL` is `None` (the default), all passes use the same provider/model — routing is a no-op. No changes to `_run_pass`, `_run_pass_with_json_retry`, `RunAgentLoop`, or `core/client.py` — this is purely an orchestrator-level routing decision, since every underlying function already accepts `model`/`provider_name` as parameters. Pass 6a intentionally stays on the generator model (revision should reflect the generator's voice/style).

## 8. Security/permissions model — current state

`config.ToolPermissions` / `config.ToolApprovals` are dataclasses with one boolean field per registered tool name — and **every statically registered tool must have a field in both, with one deliberate exception**, enforced at import by `assert_permissions_declared()` (D24). The exception is `shell` in approvals, whose approval lives solely in `shell_approval_mode`. `security/permissions.py`'s `is_tool_allowed(name, context)` / `requires_approval(name, params, context)` read these. `tools/registry.py.dispatch()` checks both, in that order, before calling any tool's `run()`. After the handler returns, `dispatch()` calls `safety/policy_enforcement.check_output_policy()` to redact secrets from the result.

**"Stricter wins" (ROADMAP_v2 §15, D14):** allow/deny ANDs across global config and every active `ToolContext`; approval ORs across all of them plus the tool's own `approval_check`. A context can narrow what is available and tighten what needs approval; it can never widen or loosen. Full contract in §4.10.

**Path-dependent approval (ROADMAP §6/§7):** `ToolSpec.approval_check` lets tools contribute a dynamic approval term, OR'd with the config/context lookup (§15 — it used to replace it outright). `file_ops` uses it for workspace-boundary approval; `shell` uses it for Docker-availability-aware approval with a TOCTOU safety net.

**Sandbox (ROADMAP §7, routing amended by ROADMAP_v2 §46):** `security/sandbox.py` provides hybrid Docker/subprocess isolation. Almost everything runs in Docker (default) or, on explicit opt-in, the subprocess fallback. The ONE exception is tier `HOST_READ` -- a read-only command whose argument resolves outside the workspace -- which takes a lightweight host subprocess because the file it names is one no container can see; it always requires approval, and the prompt names the binary `shutil.which` resolves. Tier `INERT` (every argument inside the workspace) took that same host path until §46 (EP5) and now runs in the container, as an argv rather than through `bash -c`: it is the tier the gate auto-approves, and on Windows the host path was resolving `ls`/`cat`/`grep` off the user's PATH to whichever POSIX toolchain other software had installed. Every result carries `ran_on` (`"container"`/`"host"`) and `tier` (EP4) -- the gate had always told the human where a command would run and never told the model, which is the party that then writes the user an answer about the output. `containment_for()` mirrors this routing and must keep doing so (EP6). Network is disabled by default with a configurable allowlist; containers carry `--label venastine.sandbox=1` and the resolved image ID is logged once per process (EP7).

**Content-level policy (ROADMAP §8):** `safety/policy_enforcement.py` provides centralized blocked-domain enforcement (used by `web_search` and `fetch_url`) and secret redaction on all tool output.

## 9. Persistence model — recap

`database.py` (connection) → `storage.py` (schema + CRUD, provider-neutral JSON-encoded content) → `core/memory.py` (active conversation state, write-through to storage). One SQLite database per local user; no `user_id` anywhere in the schema.

**A pass that ends on a stop condition did not finish, and the orchestrator checks.** `_run_pass` used to return `response.text` and discard `stop_reason`. A stop condition returns the last response *as it stands* — so a pass cut off while still making tool calls returns the **empty string**, which was stored as `raw_response` exactly as if the pass had answered with it. `_check_not_truncated()` splits the two cases: truncated **with** text is degraded but usable (traced, run continues, because failing there throws away work the later passes can use), truncated with **no** text raises immediately naming the pass and the stop reason. It runs *before* the JSON-retry loop, because a truncated pass returned no JSON through being cut off rather than through writing malformed JSON — nudging it would spend more of an already-exhausted budget to be told the same thing.

**There is no default token budget anywhere** (batch 27, #4 closed item 9). The cumulative counter in `_run()` is a SPEND meter — the prompt re-bills every step, which is correct as billing and meaningless as a size limit. Both 1M pass/init envelopes existed only because the old 250k chat constant was misread as bounding pass context; with no default cap they had nothing to work around and died. A user who wants a ceiling sets settings.json `max_token_budget` (per `_run()`: one turn, one pass, one /init run); wrappers resolve it through a sentinel so explicit `None` still means genuinely uncapped. Size reasoning reads `ModelResponse.turn_new_tokens`/`.turn_billed_tokens` (unpriced counts) and `memory.last_input_tokens` — never the spend figure.

**Pipeline run records are fully durable (ROADMAP §5):** `run_deep_research_pipeline()` creates a `PipelineRunRecord` row (`status='running'`) up front via `core/reasoning/pipeline_storage.py`, checkpoints the run's structured output into separate columns (`claims_json` / `trace_json` / `coverage_gaps_json` / `pass_threads_json` / `candidates_json` / `final_report` / `usage_json`) after **every** trace line — data-only `update_pipeline_run(run.run_id, run)` calls with no status argument, made from §22's single `_Progress.checkpoint()` rather than from hand-paired call sites, and flips the record to `'complete'` (on clean completion) or `'failed'` (on any `Exception`) at the end. A hard kill (`KeyboardInterrupt` / `SystemExit`) bypasses the `except Exception` block but still leaves the record populated through the last completed pass, because the per-pass checkpoint already wrote it. `load_pipeline_run(run_id)` provides the read API (returns a 14-field dict; claims as raw dicts). Both counts in this section and §4.14's enumeration are pinned against the function itself by `test_the_documented_record_shape_matches_what_load_returns` — T2 and E13 each grew the record by a column and left every sentence written about it behind (S09-04, batch 154). The record's `id` is carried on `PipelineRun.run_id`. The underlying per-pass conversation threads still persist independently (each pass is a real `ConversationMemory`).

## 10. Tools reference

| Tool name | File | Status | Notes |
|---|---|---|---|
| `web_search` | `web_search.py` | Working | DuckDuckGo via `ddgs` package, cached, retried. Results filtered through `is_url_permitted(..., resolve=False)` — the same checker `fetch_url` uses, minus the DNS lookup a filter does not need |
| `fetch_url` | `fetch_url.py` | Working | Raw HTML text, truncated. Follows redirects **by hand**, checking `is_url_permitted` before each hop and reporting the URL that *answered* (#53/#54). Denied on every call until §15/D24 added its `ToolPermissions`/`ToolApprovals` fields — see §11 |
| `get_time` | `get_time.py` | Working | No args, UTC only |
| `arxiv_search` | `arxiv.py` | Working | Keyword + optional category, Atom XML parsed. Pages via `start` (§51 PG3); feed read streamed and bounded, author list capped with its real count reported (batch 126) |
| `symbolic_math` | `symbolic_math.py` | Working | Algebra/calculus/trig/arithmetic via SymPy, exact by default |
| `linear_algebra` | `linear_algebra.py` | Working | Matrices/vectors/low-order tensors via SymPy |
| `probability_stats` | `probability_stats.py` | Working | Descriptive stats (stdlib) + distributions (sympy.stats) |
| `discrete_math` | `discrete_math.py` | Working | Number theory + combinatorics via SymPy |
| `logic` | `logic.py` | Working | Propositional logic ONLY — see its docstring for scope limits. The parsed expression must be Boolean, and a truth table above **8 columns** is refused rather than enumerated (batch 143) |
| `geometry` | `geometry.py` | Working | Points/lines/circles/polygons/triangles via SymPy |
| `file_ops` | `file_ops.py` | Working | read/write/edit with path-dependent approval, markitdown for rich formats (an *optional* extra since #144 — `_read_rich` names `pip install -e ".[documents]"` when it is absent), line/char pagination. **Both `read` and `write` are denied by a global that nothing can flip at runtime — see §11**. Any path resolving into `PROTECTED_SEGMENTS` (`.venastine/`) is hard-refused — `refusal_check` pre-approval, handlers as backstop — whatever the approval booleans say |
| `read_project_doc` | `project_docs.py` | Working | ROADMAP_v2 §24: project documentation only, confined by realpath, no approval |
| `write_project_doc` | `project_docs.py` | Working | ROADMAP_v2 §24: a document NAME from a fixed allowlist, no path parameter, approval-gated. `grant_policy=GRANT_SIGNOFF_ONLY` (R13) — the only tool in the gap between the two grant paths: a human may pre-grant it for one turn about one named agent, an unattended pipeline run may not (#133) |
| `shell` | `shell.py` | Working | Shell execution via sandbox module; inert fast-path; Docker default, subprocess fallback. A command whose tokens name a protected segment (`PROTECTED_SEGMENTS`) always requires approval under `tiered` and `contained` — approval-side only, the routing is unchanged. Under `tiered` only an inert command runs unasked (§48 CE1, `CommandProfile.runs_code`); `contained` keeps the pre-§48 rule, contained and no network (CE2) |

**Every registered tool declares `ToolSpec.grant_policy`** (R13): `GRANT_ANYWHERE`, `GRANT_SIGNOFF_ONLY` or `GRANT_NEVER`, answering *may approving this NAME, before any call exists, stand in for consent?* — a different question from `registry.grantable()`, which is mechanical (*does this tool decide from its params?*). Both grant paths check both. `spawn_subagent` and `remember` are `NEVER`, `write_project_doc` is `SIGNOFF_ONLY`, the four param-dependent tools are `NEVER`, everything else is `ANYWHERE`. Declared even on ungated tools on purpose: whether a tool is gated is *config*-dependent, so a policy inferred from today's gating would be answered by whoever edited `settings.json`. `assert_grant_policy_declared()` raises at import for an undeclared **or misspelled** value, in the same shape and for the same reason as D24's permission check.

All math tools share `_math_common.py`'s `safe_parse()`. Any new math-adjacent tool should use this, not its own `eval`/`sympify` call.

**Every math result is bounded at the producer, in two places on purpose** (batch 143). `_math_common.serialize` refuses a rendered result above `config.MAX_READ_CHARS` — the same number `config.yaml` already names as *"the largest a single bounded read can return"*, so the compaction arithmetic keeps one premise instead of two — and `logic` refuses a truth table above **8 columns** *before* materialising `2**n` rows, because that is the one math operation whose output size is predictable from its input. That split is H5's move (refuse at the boundary rather than pay a full budget to learn the answer cannot be returned) and it leaves **H4 standing**: a symbol count is derived from the expression, not a parameter anyone can cap. Until this batch the only ceiling was `tools/isolation.MAX_CHILD_OUTPUT_BYTES`, a 4 MB **transport** limit — measured, a 14-symbol truth table from 27 characters of input returned 786,441 proxy tokens, 49× `compaction_min_headroom_tokens`, and `core/compaction.py` is explicit that nothing in this harness recovers from a prompt that overflows the window. Both refusals name the number the caller controls.

`serialize` also carries **H6** for the three tools that call it (`symbolic_math`, `linear_algebra`, `geometry`): it was implemented in `discrete_math` alone, so a correct answer merely too large to *print* — CPython caps `int → str` at 4,300 digits — escaped `run()` as a bare `ValueError` and was reported down dispatch's **bug** branch with a traceback naming the install path. `parse_params` closes the same shape one line higher: all six tools built `Model(**params)` above their `try`, so a field constraint that fired left `run()` as a pydantic `ValidationError` — including `operation="nope"`, the most ordinary mistake a caller can make, which is also why every tool's `else: Unknown operation` arm has never run.

**`logic` checks its domain** (batch 143). `safe_parse` admits the whole allowlist, so `expression` need not be Boolean and no operation used to look: SymPy's `truth_table` substitutes 0/1 and coerces the arithmetic value through `bool()`, so `x - 1` came back as a confident NOT table and `x + y` as the truth table of OR — which has a plausible caller, since in GF(2) `x + y` *is* XOR. The check is one `isinstance` against `boolalg.Boolean`, measured to be enough: `Symbol`, `BooleanTrue`/`BooleanFalse` and every `Relational` already subclass it, so `a`, `true`, `Eq(x, 5)` and `x > 0` pass while `Add`, `Mul`, `Pow`, `Matrix` and `Integer` do not — and one name stays closed over whatever Boolean type a future SymPy adds.

**What `safe_parse` actually guarantees, and what it used to claim (#52).** This paragraph previously read "a SymPy expression parser with `__builtins__` explicitly blanked, verified via test to actually block a real injection payload, not just assumed safe." Both claims failed. Arbitrary code executed through the real `registry.dispatch` on all six tools, which are `permission=True, approval=False` — advertised and callable with no prompt in plain chat and in all ten research passes, on expression strings the model wrote while reading third-party pages.

Two independent mechanisms, neither reachable by pruning a namespace:
1. **Parser re-entry.** `_SAFE_GLOBALS` is `{n: getattr(sympy, n) for n in dir(sympy)}`, so `sympify`, `parse_expr`, `var`, `S`, `lambdify` and `init_printing` are in scope *by construction*. `sympify`'s inner `parse_expr` builds its own globals via `exec('from sympy import *', d)`, and Python inserts real `__builtins__` into any globals dict passed to `exec`/`eval` that lacks them — so the outer blanking never applies to the inner parse. `chr(111)+chr(115)` also defeats any string-matching defence.
2. **Attribute traversal.** `().__class__.__bases__[0].__subclasses__()` is attribute access on a literal — no name lookup, so no namespace change can stop it.

**A third mechanism, and the reason the guard is not a token filter.** The first fix rejected dunder and non-allowlisted NAME *tokens*. It was bypassed within the hour:

```
f"{sympify('__import__(chr(111)+chr(115)).getpid()')}"   ->  the pid
"{0.__class__.__bases__}".format(pi)                     ->  dunder attributes
sin(pi).func.mro()                                       ->  classes, no underscore anywhere
```

On Python 3.11 an f-string is a **single `STRING` token** — PEP 701 split it into `FSTRING_*` tokens only in 3.12 — so a NAME-token filter cannot see inside one, while the code within is evaluated with `_SAFE_GLOBALS` in scope. `str.format` reaches attributes through its own mini-language, and `.func.mro()` shows the dunder rule never covered non-dunder traversal either. The general statement: **a token stream is not the language**, and which constructs the tokenizer hides is a property of the Python version, not of this code — so a token filter cannot be argued sound.

**The guard is `_validate_ast`.** `parse_expr` is `stringify_expr` (apply transformations, emit code) followed by `eval_expr` (eval it), so `safe_parse` calls the two halves itself and validates in between — after `2x` has become `Integer(2)*Symbol('x')`, and before anything runs. It checks the AST of **exactly the string that will be evaluated** against a closed allowlist of 39 node types out of Python's ~120 concrete ones (119 on 3.13.13 — the denominator moves with the interpreter and the compat workflow spans more than one, so it carries a tilde for the same reason `AGENTS.md`'s sympy figure does; the numerator is a literal in the source and does not), plus a name rule (`_ALLOWED_NAMES`, or the caller's `symbols=`).

- **`ast.Attribute` is absent, and it is the load-bearing omission.** Attribute access *is* mechanism 2 — `().__class__.__bases__[0].__subclasses__()` needs no name lookup at all — and it is equally how `str.format`, `.mro()` and every bound-method route is reached. No transformation emits an attribute for a legitimate expression; the functional forms (`diff(f, x)`, not `f.diff(x)`) are what the tools take.
- **Closure is the property, not coverage.** `JoinedStr`, `FormattedValue`, `Lambda`, the four comprehensions, `NamedExpr`, `Starred`, `Dict`, `Set`, `IfExp`, `Await`, `Yield` are refused for being **unlisted**, not for being recognised. A construct a future Python adds is refused on arrival. `test_the_node_allowlist_is_closed_and_small` and `test_the_dangerous_node_types_are_refused` are the artifacts to re-run on a Python upgrade.
- **`_SAFE_GLOBALS` still contains 26 submodule objects** (`external`, `parsing`, `printing`, …) reaching `os`, `subprocess`, `sys` and `builtins` by *plain* attribute access. They are unreachable today only because `auto_symbol` rewrites non-callable names into Symbols — an undocumented SymPy detail. Attribute is refused outright and no module is in the name allowlist, so nothing depends on it. (`evalf` is a **module** in `_SAFE_GLOBALS`, not the method; it was allowlisted by mistake once and `test_no_module_object_is_permitted` caught it.)
- **String literals are LICENSED, not filtered (mechanism 4).** Auditing the 230 allowlisted names against their own source — rather than guessing — found seven that call `sympify()` internally: `factor`, `cancel`, `together`, `apart`, `roots`, `degree`, `nsolve`. That is harmless when their arguments are already SymPy objects, and an escape the moment a string literal reaches one, because `sympify` re-enters the parser with SymPy's default globals and real builtins. `factor(" __import__(chr(111)+chr(115)).getpid() ")` returned the pid. An earlier dunder tripwire on string contents did not stop it: it matched prefix and suffix, so a single leading space defeated it — the same category of mistake as `chr(111)+chr(115)` defeating a search for the literal `"os"`. `stringify_expr` gives a string argument to exactly two calls (`Symbol('x')` for every free variable, `Float('1.5')` for every non-integer literal), so `_STRING_ARG_CONSTRUCTORS` licenses those two positions and refuses every other string literal. This also removes `"%s" % pi` and every other string-valued construct without a rule per construct — closure again, rather than a filter.

The single-payload test (`__import__('os').system(...)`) is kept, and was itself an instance of the pattern: it passed because `auto_symbol` turned the bare `__import__` into a Symbol, not because `__builtins__` was empty. It is now one of fourteen, beside a 37-case legitimacy battery — an allowlist with no legitimacy battery is one bad entry away from silently breaking the tools it protects.

## 11. Known gotchas — real bugs found during development, not hypothetical

- **A check that passes by finding nothing cannot tell it looked in fewer places** (#147, batch
  15). The citation check reads comments and docstrings across every production file and passes
  when nothing is unresolved. Narrowing it to comments only — dropping the docstrings, where most
  citations live — left every assertion green. Its own mutation pass scored that as a survivor.
  Same class as batch 14's vacuous tests, reached the other way: there the assertion could not
  discriminate, here the DOMAIN silently shrank. Pin the input in both directions.
- **An id that resolves to two places is a cross-reference that fails silently** (#16, #17, #147,
  batch 15). Six namespaces share the `LETTER+NUMBER` shape. `AC6` meant three different
  acceptance criteria in three files, `D0` a pipeline gate where the record starts at `D1`, and
  `C1`'s only lookupable definition answered a different question. You read the wrong one and it
  makes sense. Every citation now names its namespace, checked by `test_docs_consistency.py`.
- **A comment can be made false by a change somewhere else** (batch 15). `_CITATION`'s `(?<!-)`
  guard was written for `[a-zA-Z0-9]` in a regex literal; once the scan stopped reading code, the
  reason was obsolete while the line stayed correct for a different reason (range endpoints). The
  mutation pass found it, not a reading.
- **Four lists answered one question, and no two agreed** (#96, #94, batch 14). `/init` decided "what counts as a project file" in four places: `manifest._MANIFEST_FILES` (12 names), `detect_facts`' stack branches (7 of those 12), `_root_documents.interesting` (extensions plus `readme*` plus the 12), and `project_docs`' allowlist (4 extensions plus 10 exact names). Every pair disagreed. The five filenames `detect_facts` read no branch for — Gemfile, pom.xml, build.gradle, Makefile, Dockerfile — were exactly the five project shapes proposed as `research` **with `"no code manifests found"` printed as the reason while the manifest listed the manifest**, and the listing advertised six paths the read tool refused while hiding four it accepted. **The general shape: when a value is derived in two places, the bug is not that they drift — it is that nothing can tell you they have.** Neither list was wrong on its own terms; there was no term both were answerable to. The fix is one table and one predicate, so the disagreement has nowhere to live.
- **A test written for the vacuity class was itself vacuous, twice** (#98, batch 14). The batch replaced two tests that could not see the property in their names, and the mutation pass found the same defect in two of the replacements. `os.walk` hands back an already-sorted list on NTFS, so three ordinary filenames could not discriminate a `sorted()` call; and `_first_heading` returns on the first NON-EMPTY line, so a heading buried after 5,000 `x` characters was unreachable whether the 4 KB read cap was there or not. **Both are the ordinary 'input cannot discriminate' shape — the one the sweep is supposed to catch — and what caught them was mutating the line rather than rereading the test.** Carry the practical rule: when a test's assertion depends on an ORDER or a BOUND, the filesystem and the parser have opinions about both, so hold them still (patch `os.listdir`/`os.walk` to answer in reverse; pad with blank lines rather than characters) instead of hoping the environment disagrees with the code.
- **The reachable failure path had no handler, and the unreachable one did** (#95, batch 14). `/init`'s write loop caught `ToolCallDenied`, which cannot fire — consent is granted four lines above — while `_write` raises `InitError` for every error dict `write_run` returns, and `write_run` turns ANY `OSError` into one. So disk full, permissions and a read-only mount all took a path that did not exist: the list of files already created was discarded, and `_settle_trust` was never reached, which left a project the user trusted a moment ago untrusted with nothing saying so. **Worth asking of any `except` clause: what actually raises this, and what raises the thing next to it?** The handler that is present is weak evidence that the failure was thought about.
- **Widening an allowlist is two questions, and only one of them gets asked** (#94, batch 14). Adding `setup.py` to `read_project_doc` sounds like "can a research pass now read arbitrary Python" — no: the matcher is exact-basename OR suffix, so five names were added and `.py` never entered `_DOC_EXTENSIONS`. The question nobody asks is the one that mattered: a basename matches **at any depth**, so it would have meant every `setup.py` in the tree, `src/vendor/setup.py` included. All ten pre-existing entries still behave that way. The five are root-only. **Drive the matcher rather than reasoning about the list**, and check the axis the entry is indexed on, not only the entry.
- **A raising TRANSLATION had none of the containment a raising TOOL has** (#37). `dispatch()` turning a handler's exception into `{"error": ...}` is the entire reason a broken tool cannot kill a run — and nothing played that role one layer up. The accumulated tool-call `arguments` string was parsed with a bare `json.loads`, and `core/loop.py`'s call site sits inside no `try`, so a response cut mid-arguments by the token limit took a `JSONDecodeError` out of `call_model_stream`, out of `_run()`, and into the pipeline's `except Exception` — `status='failed'` on a run that had finished nine passes. **The general shape: containment is a property of a LAYER, not of a function**, so when you find one layer that has it, ask what the layer above it does with the same class of failure. Here the answer was a traceback naming `json.loads` in a file the user has never heard of. Also worth knowing: the parse is OpenAI-compatible only — Google hands back `fc.args` and Anthropic hands back `b.input`, both already dicts — so this is the branch a LOCAL model server takes, which is where truncated tool arguments are likeliest.
- **A test's input could not reach the line the test was named for** (#37, batch 13). `test_finish_reason_survives_the_usage_chunk` asserted that a length cut is still reported once the usage chunk arrives. True, and irrelevant: a usage chunk has `choices: []`, so `if chunk.choices:` skips it and the line under test is never reached. Deleting the mechanism it was written for survived the mutation pass, green. **This is a fourth instance of the vacuity class and a NEW SUB-SHAPE.** §31's `os.times()` (already 0.0 on Windows), #71's `first`/`second` (already sorted) and #69's emptied catalog are all inputs that cannot DISCRIMINATE; this is an input that cannot ARRIVE. The distinction is practical, not taxonomic: the sweep that catches the first three — vary the input and see whether the assertion still holds — does not catch this one, because the assertion DOES hold, for a reason that has nothing to do with the code being tested. What catches it is mutating the line and asking which test should have gone red.
- **Deleting a helper can silently delete a property** (#38, batch 13). `core.client.collect_response()` raised when a stream yielded no final response, and had a test saying so. It had no production caller and was deleted — but `core/loop.py` enforces the same contract, and **nothing covered that copy**, so the obvious tidy-up (delete the helper, delete its test) would have removed the only coverage of a live guard while looking like pure subtraction. When you delete a function, its tests are a list of properties to re-home, not a list of things to remove.
- **A dead helper that is WRONG is worse than a dead helper** (#39). `list_models(client)` took a client and returned model ids, so it read as provider-neutral; it was OpenAI-shaped (`client.models.list().data`, `model.id`), which Google's SDK does not have. That made it a third place provider wire knowledge lived, contradicting the contract AGENTS.md states in the same breath — *"provider wire formats exist in exactly two functions"*. Nothing was broken at runtime and nothing could be: the cost is entirely in what the next person reaches for. Same class as #23's `APICredentials`.
- **Import cost is paid by the commands that use none of it** (#135). `core/client.py` imported all three provider SDKs at module scope; `core.loop` imports it and `main.py` imports `core.loop`, so `--help`, `--summary`, `--ref`, a mistyped flag and the thread picker each paid for three SDKs before argparse ran, of which any one run uses at most one. Paired measurement (`git stash` between runs, AFTERs bracketing the BEFORE, because absolute milliseconds on this machine varied by 2× between sessions): `import core.client` **1766ms → 58ms**, `main.py --help` **2619ms → 1182ms**. **Two things worth carrying:** the import belongs inside the BRANCH that uses it, not at the top of the enclosing function — three of these functions name `genai_types` only on their GOOGLE branch, so the issue's own suggested fix would have kept paying it on every Anthropic turn while looking correct. And the guard test must run in a SUBPROCESS and check the FULL dotted name: the root conftest stubs all three SDKs into `sys.modules` before collection, and `google` alone is a namespace package protobuf puts there regardless — a check on the first segment reports a false positive, which this batch did to itself once while measuring.
- **The prompt told the model to call a tool the same run had just hidden from it, and logged both facts** (#68). `with_catalogs` gated the agent catalog on `registry.is_allowed(name, context)` — POLICY, "is this tool permitted" — while `registry.schemas()` decides advertisement from context AND `callable_only` AND `granted`. A research pass is headless, so the loop dropped `spawn_subagent` from the schema list and named it in that run's own `headless_hidden()` WARNING, while the prompt appended 819 characters saying "The agents below can be spawned with the spawn_subagent tool" — **19% of Pass 1's system prompt**, an instruction the pass could not follow. **The general shape: the schemas are built where the RUN is and the prompt is built before the run exists**, so the catalog asked the only question it could reach from where it stood. A seam, not a mistake in either half — and the fix is not a better condition but ONE predicate (`is_advertised`) with three readers, which is the same remedy `_answered_by_grant` records one method up in the same class. This is review f19's defect on the axis f19 did not cover: its reasoning about advertising uncallable tools was never specific to the context axis, and the headless filter is the axis the pipeline ALWAYS runs on.
- **A fix that empties a collection makes every test asserting absence from that collection vacuous** (#69, batch 12). Declaring all four shipped agents `spawnable: false` emptied the agent catalog, and three assertions in `test_review.py::TestCatalogsFollowTheContext` — written for a different section, about context suppression — would have gone on passing for the wrong reason: *absent because the context suppressed it* and *absent because there was nothing to suppress* are the same observation. Third recorded instance of the vacuity class after §31's `os.times()` (always 0.0 on Windows) and #71's `first`/`second` (already in sorted order), and **the first found by making a change rather than by sweeping for it** — which is the usable part, because the batch doing the emptying is the only moment anyone is positioned to notice. The sibling entry below (batch 6, "a fix that shrinks a set") is the same rule for a smaller set; this is it for an empty one.
- **A description in a file you cloned is prompt text, and the prompt is line-oriented** (#131). Both catalogs render `- {name}: {description}`, and `description` was `str(fm.get("description", ""))` with no length, shape or content check — so a YAML block scalar does not look untidy, it LEAVES ITS BULLET and forges a top-level `## Available tools` section in the system prompt of every run in that project. Reached by one `y` at a trust prompt that listed the file by name and showed 199 characters, none of them the payload. The trust prompt's own comment already stated the criterion — the files shown verbatim are "the ones whose contents change what runs" — and a description meets it exactly; it was excluded because nobody had noticed it qualifies. **Two lessons, and the second is the reusable one:** bound model-facing text from a source you did not write AT THE PRODUCER (arxiv's `MAX_SUMMARY_CHARS` and web_search's `MAX_SNIPPET_CHARS` were already doing this), and a consent screen must show the NORMALISED value — displaying something other than what gets injected invites trust in a string that is not the one used.

- **A bound on one axis is not a bound** (A54, batch 155, S08-03). The trust prompt has four sections and the finding named one: the file listing had no bound at all (20,000 padding files were 20,001 lines), `settings.json` and `mcp.json` had none (2 × 2.2 MB rendered as **4.5 MB in 30 lines**, with the `mcp.json` command the section exists to show sitting at 99.9994% of the way in), the catalog bounded each description at `max_catalog_text_chars` and not the NUMBER of them (3,000 project agents were 1 MB in 6,002 lines), and the hub — cited by the finding as the bounded contrast — had §44's **line** bound only, which a 2 MB single line walks straight through and twenty 100 KB lines walk through from inside. One `_bounded()` helper now renders every section under a line bound AND a char bound, with a marker naming what was withheld in both currencies. **What the bound buys is not that a buried command becomes visible — it is that the burial does.** A project can still push its real `mcp.json` command past the cut; what it can no longer do is decide how long the screen is, and the marker says "2,440,000 more characters are not shown", which is itself the answer to the consent question. The numbers were measured against the largest LEGITIMATE shapes rather than picked, because a cap that trims ordinary files turns its own marker into noise.
- **A document that asserts the invariant is the reason nobody measures the code** (A60, batch 156, S03-02). `dispatch()` has exactly two `return`s and only the second passed `check_output_policy`; the refusal early-return went straight out. Measured, `spawn_subagent` with a `ghp_` token in its `agent_name` returned the **whole credential** to the model and the transcript — and the same params are refused by `check_input_policy`, which runs BELOW the refusal return, so one path skipped both scanners on a surface where §25 (R5) argues the input half exists because "the parameters were chosen by a model reading an attacker's web page". **The review rated it S4 on "no reachable secret-bearing refusal input", and the most likely reason is that this file said the hole was closed.** Batch 146 wrote that "every result `dispatch()` returns" passes the redactor, "including its own error results — the refusal path was the first member of that set", inside the parenthesis explaining why `invalid_params` renders the field and never the value. The producer-side discipline existed BECAUSE the invariant did not hold, and the sentence asserting the invariant sat in the same breath as it. **The general shape: a claim that a property holds, written next to the workaround for its not holding, is the hardest kind to check — each half explains why the other is there.** The discipline stays, on a reason that survives: register item 52 measured sixteen of twenty-two credential shapes surviving the redactor, so a refusal that does not echo cannot leak what no pattern knows.
- **A new cap is a new cut, so a bound and the redaction above it are one change** (A58/A59, batch 156, S05-01 + S05-02). Two findings, one defect: `web_search` and `arxiv_search` cut their third-party text and let `check_output_policy` redact the piece that was KEPT — measured, a `ghp_` token straddling any of the three cuts survived post-hoc redaction at **36 of the 39 offsets it could straddle** while redacting the whole value first caught every one — and four sibling values in the same two functions had no cap at all. **Fixing the caps alone would have manufactured four more straddle sites in the fields being repaired**, which is why the ordering landed first and the caps came free. §52's own gap register had declined to solve this generally — "a future tool that returns a long body and slices it would have to make the same choice, and nothing mechanical forces it to" — and two such tools were already in the tree when it was written. Now one helper owns the order and a TABLE of cut points owns the sweep, so the sixth cut is a row rather than a rediscovery. **And the axis nobody had asked about was the row count**: both schemas advertise a bound (`le=10`, `le=20`), neither was enforced on the way out, and a request for five results returned all 5,000 rows the provider sent — so every per-value cap was multiplied by a number nothing bounded.
- **A gate that consults the environment is green for a reason that does not ship** (A63/A64, batch 157). `test_the_push_channel_ignores_every_sample_that_claims_it` drove `git check-ignore` in ROOT, and `logs/`, `output/` and `.ipynb_checkpoints/` are **directory-only patterns** — git decides directory-ness by asking the filesystem. All three exist on a machine that has run the harness, because the harness creates them, and none exists in a clone: so the gate answered yes here and no in CI, and **seventeen batches of local green sat behind a branch whose gate had never met a fresh clone**. What it guards was never broken — `git add -A` stages FILES, and `logs/app.log` is ignored with or without the directory present, which is already why `CLAUDE-SECURITY-2026-01-01/report.md` resolved while its three siblings did not, so the list had a working example of the right sample shape in it the whole time. **The general shape: when a check reads anything the repository does not carry — the working tree, `.git/info/exclude`, a global `core.excludesFile` — its verdict is about the machine as much as the code, and the local run is the one that cannot tell.** The driver now builds the tree it measures and neutralises both git config scopes, and the control that earns that is the old ROOT driver with the old sample restored: it **still passes here**, so the sample reshape alone would have been green again for the same bad reason. Asking the same question one level down — which declared pattern does no SAMPLE reach — found `__pycache__` claimed for the git channel with no rule in `.gitignore` at all, enforced wholesale by npm in the same breath, which is A65.
- **A scanner's source heuristic reads names, not values** (A66, batch 158). PR #200's first `CodeQL` check raised 13 high-severity alerts, and **every one was a false positive** once traced to its source. Ten came from `py/clear-text-logging-sensitive-data`, whose sources include any identifier containing `secret` or `passphrase`: `args.secrets` (the `--secrets` argparse destination, so a secret's NAME), `_secret_twin_name()` (another name) and `KEY_PASSPHRASE` (the constant `"key_passphrase"`, a label). `run_secrets_command` prints names and never a value (SS62), and the code was right. Three more were test assertions — `"evil.com" in reason` — read as URL sanitizers. It is the class `bandit.yml` records for B105/B106, and **the bandit answer does not transfer**: B105/B106 match a literal, so every new fixture re-fires and no baseline absorbs them, while a CodeQL dismissal holds by fingerprint and a NEW flow into the same sink still reports. So the rule stays on shipped code, the eight shipped false positives are dismissed with recorded reasons, and only `tests/` is skipped — because `package.json`'s `files` does not ship it, which `test_codeql_ignores_only_what_never_ships` checks file by file. **Do not rename an identifier to quiet a name heuristic**: it changes what the scanner reads and nothing the code does. The same red check closed TECHNICAL_DEBT 76: the CodeQL gate is GitHub's pull-request check, not anything in `codeql.yml` (A67).
- **Clearing an approval flag is not the same as granting the call** (#70, batch 12). The loop's `needs_approval = False` for a call that will be refused anyway only stops the LOOP asking; `dispatch()` re-checks approval itself, finds no callback because nothing asked, and denies — so an unknown agent name came back as `spawn_subagent requires approval and was not given`, a cause that is not the cause and **worse than the empty modal it replaced**. The `is_allowed` precedent one line above works only because dispatch raises its own, correct `ToolCallDenied` first. **The general shape: when you copy a line that suppresses a question, check what answers it downstream** — and the control for "we stopped doing X" is always "the thing X was for still happens", which is why `test_the_refusal_still_reaches_the_model` exists.
- **A security feature printed that it had authorised something and then did nothing, for three sections** (#156). `--grant-tools` without `--attended` builds a grant with no provider; `core/loop.py` sets `headless = response_channel is None` and hands that to `schemas(callable_only=…)`, which never saw the grant — so the run sent the model *byte-identical tools to an unflagged run* while the CLI printed `[grant] authorised for this run only: …`. Enforcement was correct the whole time (a granted call dispatches unprompted headless, and a test proved it); the model was simply never told the tool existed, so it never emitted the call. **This is §25's own founding defect on the path §25 was written for** — the section's problem statement names the mechanism exactly, `--attended` cleared `headless`, and grant-only never did. **The general shape: a filter that asks whether anyone CAN ANSWER must also ask whether anyone ALREADY DID**, because a pre-flight grant is an answer given before the call existed. The near-miss in the fix is worth as much as the fix: `grantable()` alone would have let `spawn_subagent` through — it has no `approval_check`, so it *is* grantable — and R14 would then have refused a tool the model had been shown, recreating the same advertised-and-uncallable shape one line down. The filter reads R13's declared `grant_policy` too.
- **A test that supplies the model's move cannot detect that the move was unavailable** (#156). Twenty-three green grant tests, every one passing against a version where the grant reached nothing, because each builds the model's response itself — `make_model_response(tool_calls=[{"name": tool_name, …}])` — and injects the tool call *downstream of the filter that would have hidden it*. The suite could observe what the loop did with a chosen tool and could not observe whether the tool was choosable. **Where a test stands in for the model, it has authority over the model's options, and any assertion about what the model could do is then circular.** The fix asserts on the `tools` argument reaching `call_model_stream`. Same family as *"a test that PATCHES the wiring cannot see the wiring break"* below, and as batch 6's shrinking-set tautology above — three distinct ways for a green suite to be evidence of nothing.
- **Two functions answered one question, and only one of them subtracted the exclusions** (#67/#133). `candidate_approvals()` (§18 sign-off) and `candidates()` (§25 pipeline) were both `headless_hidden ∩ grantable`, and R2's stated purpose was that they could not drift — "one mechanism, so the two cannot drift into different ideas of what a grant covers". `grantable()` genuinely *was* one function. The exclusion list was a frozenset in the pipeline's module, invisible to the other caller, so the sign-off offered the two tools R4 and M17 exist to keep out of a grant — and R4's argument is *about* the sign-off. **The general shape: sharing the mechanism is not sharing the policy, and a shared helper can make two callers look unified while the thing that actually decides lives in one of them.** The test that pins it asserts the *relation* between the two sets, because asserting each separately passes against a version where they drift apart again.
- **A denylist defaults an unknown entry to permitted, so it fails silently and on a schedule nobody controls** (#133). `PIPELINE_UNGRANTABLE` held two names; §24 registered `write_project_doc` afterwards; the list never learned about it, and the entire `--grant` menu became the one built-in that overwrites files in your repository. Nobody edited the policy file, which is exactly why nothing surfaced it. D24 had already settled this argument for permissions after `fetch_url` spent its whole life denied. The fix is the same trade: declare per tool, raise at import on omission — **and on a misspelled value**, which is the sharper half, because an unrecognised string is not `None`, so a presence-only check passes it and the tool then drops out of both paths while *looking* answered.
- **A fix that shrinks a set turns every "x not in set" assertion about it into a tautology** (batch 6). Excluding `write_project_doc` made `candidates()` empty on a default install, and `test_remember_cannot_be_granted_to_a_research_run` had no fixture — so it would have kept passing while proving nothing. Sweeping for the class found one that *predated* the batch: `test_candidate_approvals_omits_tools_the_grant_cannot_cover` patches the config classes down to a single `shell` field, which left the list empty, so `"shell" not in []` had never discriminated anything. Both now prove the exclusion by subtraction from a populated set. **Whenever a change makes a set smaller, the negatives about it need re-checking — green is not evidence they still discriminate.**
- **A root-level `logging.py` once shadowed Python's own `logging` stdlib module**, because the project root is on `sys.path` and any file doing `import logging` got the empty local file instead. Renamed to `logging_setup.py`. If a new top-level file is ever named after a stdlib or installed package, this exact failure mode recurs silently (no error at the shadowing point, just broken behavior wherever the real module was expected).
- **`core/memory.py` once imported `from core.storage import ...` when the real file was `storage.py` at the project root.** Always verify actual file location before assuming a package-relative path.
- **`tools/registry.py` at one point only registered 1 of 5 imported tools**, and separately had a dead/wrong import line (`import builtin.fetch_url as fetch_url`) alongside a correct one a few lines below. When adding a tool: import it, register it with `registry.register(ToolSpec(...))`, and confirm the registration line actually exists — importing a tool module is not the same as making it callable.
- **`fetch_url` was registered, documented as Working, and denied on every call for its entire life**, because it had no field in `config.ToolPermissions` and `getattr(permissions, name, False)` therefore returned `False`. Nothing logged and nothing raised: the schema was still advertised to the model, so the model kept choosing the tool, and the only trace was a denial string inside a tool result it then worked around. This is the same shape as the gotcha above — a tool that is *nearly* wired — one layer further down, which is why §15/D24 replaced the defensive `getattr` default with an import-time check (`assert_permissions_declared`) rather than just adding the missing field. **Adding a tool is now four steps: import it, register it, add a boolean to BOTH `config.ToolPermissions` and `config.ToolApprovals`, and the import-time check enforces the third.** The general lesson, recorded in ROADMAP_v2's *Why these calls*: a defensive default is only safe where absence is impossible.
- **Ensemble mode (ROADMAP §10) was built, documented as Working, and could not execute against the harness's own default model.** Its diversity mechanism is a raised `temperature`, which current Anthropic models reject outright; `config.MODEL_NAME` defaults to `claude-sonnet-5`. Nothing caught it because `ENSEMBLE_MODE = False`, so the failing request was never made — and ROADMAP_v2 §14 then shipped the first convenient way to enable it. **This is the third instance of one shape** (after `fetch_url` registered-but-denied, and §14's argparse-defaults gap that made settings.json inert): a feature that is wired, documented, and has never been executed end to end on the shipped configuration. The recurring lesson is that "built" and "runs" are different claims, and only the second one is worth writing down. **Fixed in two stages.** §16 stopped the crash: `_sampling_kwargs()` drops the rejected parameter with a WARNING instead of sending it, and the pipeline refused outright rather than generating N identical candidates and reporting maximal cross-candidate consistency for all of them. §10's revisit then removed the mechanism: diversity comes from a roster of different models, so no sampling parameter is involved and no model is excluded.
  **Reading the code for that revisit found the defect was wider than "broken on Anthropic".** `ENSEMBLE_TEMPERATURE = 1.0` was an ABSOLUTE value used as though it were a raise — `_sampling_kwargs` sends `temperature` only when explicitly given, so omitting it means "provider default", and 1.0 is the documented default on OpenAI Chat Completions and Google's `GenerateContentConfig`. On the two providers the revisit note said ensemble "works only on", the diversity knob plausibly sent the value the provider would have used anyway, and across the 15 providers in `providers.json.example` the default differs — so what "2 of 3 agreed" meant varied by provider with no way for Pass 5 to know. Two live checks are recorded as still open: those provider defaults, and whether OpenAI's reasoning models belong in `MODELS_REJECTING_SAMPLING_PARAMS` (the set lists only Anthropic names, so §16's guard likely never fired for `gpt-5.1` — the model AGENTS.md's own example command names). **The generalisable half: a config value that reads as a delta but is sent as an absolute is not checkable by any test that mocks the provider.** **Both answered in ROADMAP_v3 §87 (batch 229)**, from the providers' documentation: the default is 1.0, and OpenAI's reasoning models refuse a temperature whenever reasoning effort is not `none`, which the guard now follows.
- **A fresh database was missing `pipelinerunrecord` entirely, so ROADMAP §5's pipeline persistence did not work on a clean install.** SQLModel table classes register on `SQLModel.metadata` at module-IMPORT time, and `create_db_and_tables()` creates only what is registered when it runs. `storage` reached metadata by luck (`main.py` → `core.loop` → `core.memory` → `storage`); `pipeline_storage` did not, because `main.py` imports the orchestrator lazily inside `run_research()` — after `create_db_and_tables()` has already run. It looked fine only because a long-lived local `app.db` already had the table, and `*.db` is gitignored, so a clone got nothing. **Fixed:** `main.py` now imports both table modules explicitly for the side effect (do not "tidy" those imports away — they are load-bearing), and `create_db_and_tables()` raises if no table classes are registered at all. `database.py` still knows nothing about which tables exist, per §4.4; declaring them is the entry point's job.
- **`prompts/system_prompts.py`'s loader once built a local `passes_prompts` dict and returned it without ever assigning it back to the module-level variable of the same name** — the module-level dict stayed permanently empty. If you see a function that constructs a local variable shadowing a module-level one, check that the return value is actually being used, not just implicitly expected to "just work" via the shared name.
- **Resuming a thread loaded it correctly and displayed nothing — and left the PREVIOUS thread's transcript on screen under the new thread's id.** `ConversationMemory(thread_id=...)` reads the full history at construction, so every layer below the shell was right; the TUI's picker callback swapped the object, refreshed the goal banner, wrote `Resumed thread <uuid>.` and stopped, and `main.py --thread` printed one line and dropped into the prompt. **This is the same shape as the ensemble-mode and `fetch_url` gotchas above — wired, documented, never executed end to end — with one addition worth recording: the failure was not "nothing happens" but "the wrong thing is shown confidently", and no test in a 1028-test suite could fail on it, because every one of them asserted on state rather than on what reached the screen.** Fixed in §27 by `core/replay.py` plus `Transcript.reset()`. The generalisable rule: when a fix is "display the state we already have", the test has to assert on the rendered output, since a call-count assertion passes for the version that renders the new thread under the old thread's transcript.
- **One research run created ~15 threads and every automatic compaction one more, and the thread picker offered all of them as conversations.** The per-pass fresh thread is a locked invariant (passes share distilled JSON, never raw history), so the defect was that `ConversationThread` had no field saying what a thread was. Two things about the fix are worth keeping: the compactor was a **fifth** thread source that §27's own spec did not count, found only by grepping every `run_agent_conversation` call site rather than by reading the section — the project's "grep every call site sharing the root cause" rule, paying off in a section that had already been specified; and the legacy classification had to be **separate from `ensure_columns()`**, which is additive-only and never backfills, so a schema migration would have left every existing database's pass threads in the picker while looking migrated.
- **`config.ToolPermissions.write = False` reads as a default and is in fact a permanent denial**, and §24 was specified against the wrong reading of it. The roadmap's preference — "prefer running `/init` through the existing `write` tool rather than bypassing the permission layer" — describes something no user can do: `is_tool_allowed()` reads `config.ToolPermissions()` directly, `settings.json` has no `permissions` section and `_KNOWN_SETTINGS` *raises* on an unknown key, and D14 forbids a `ToolContext` widening anything, with the global check running first and unconditionally. `dispatch("write", …)` therefore raises `ToolCallDenied` **before** the `approval_callback` is even consulted. `read` is denied identically, which also rules out an agent that explores a project with the existing read tool. **The shape to notice: a `False` in a config dataclass invites you to assume something can turn it `True`.** Nothing here can, and grepping for a consumer of the field is what shows that — `security/permissions.py` instantiates the dataclass fresh on every call and nothing else writes to it. §24's answer was two narrowly-scoped tools (`read_project_doc`, `write_project_doc`) rather than flipping a global, because a global flipped for one command's convenience is standing authority for every agent and all ten research passes.
- **A registered tool is advertised to every run, not to the caller that wanted it.** §24's initializer agent declares `allowed_tools: [read_project_doc]`, which narrows *that agent* — it does nothing to stop plain chat or a research pass from calling the same tool, since a run with no `ToolContext` gets global policy only. This is why `read_project_doc`'s readable set is documentation and manifests rather than "text files under the project", and why `.venastine/`, `.env*` and `providers.json` are denied by name: the question a new scoped tool has to answer is not "what does my caller need?" but "what does the least trusted run in the harness now have?". The pipeline is the answer to that, and it reads attacker-controlled web pages.
- **Running `/init` twice rewrote `CONTEXT.md` the second time, for no reason.** Its documentation index marked which documents already existed, so the first run created them and the second run's index differed *because of the first run* — which also defeated the "nothing to do" path and, worse, labelled documents `/init` had authored moments earlier as pre-existing work it had carefully preserved. Found by running the command twice, which no test did until one asserted idempotence. The rule that came out of it: **content derived from "what is already on disk" makes an operation non-idempotent by construction**, and a fact about one run (which files it skipped) belongs in that run's report rather than in a file the run writes.
- **Five ways to ask a human something, and the fifth two were added by the section immediately before the one that unified them.** §13 built `permission_channel`; §25 added `ApprovalProvider` because `run_to_completion()` discards the event carrying the question; §20 added `ReviewConsent`; §24 added two TUI methods. Each re-derived the same four rules, and one of §24's — the project-kind guard — shipped with a mutation that proved nothing, because the only test covering it dismissed with `None`, which returns `None` with or without the guard. **The shape: a mechanism that is *nearly* general gets copied rather than extended, and every copy is a fresh chance to get the failure path wrong.** §23's spec predicted it exactly ("doing the tools first and the generalisation afterwards produces two bespoke channels and a third when §18 wants one") and was under by two. The fix is not the dataclass; it is that one function now owns what a non-answer means.
- **A test that PATCHES the wiring cannot see the wiring break.** §23's sign-off memo test mocks `registry.request_kind` and `request_payload` so it can be about the memo — which left four mutations green: removing `request_kind="subagent_signoff"` from the registration, emptying the candidate list, and dropping the injected subset from `dispatch()`'s map all passed. Every sign-off test called `subagent_tool.run()` directly, so the injection itself was never exercised either. **Anything a test patches, some other test has to assert for real**, and the same applies to a handler that tests reach past its dispatcher.
- **A pilot test that asserts while a modal is open turns a failure into a hung suite.** Textual runs thread workers on non-daemon threads, so a worker parked on `queue.get()` blocks `run_test()`'s teardown — and an assertion that fires before the modal is dismissed leaves it parked. Two §23 mutations presented as a stalled pytest rather than a red test. **Capture what you need, dismiss, settle, then assert**: it costs nothing and turns the same regression into a readable failure. TECHNICAL_DEBT 8 shortened the stall by shrinking `ATTENDED_APPROVAL_TIMEOUT_S` under test, which makes the same mistake fail in seconds instead of ten minutes — it does not make the mistake safe.
- **A pilot predicate can go true before the state the test depends on** (TECHNICAL_DEBT 8). `isinstance(app.screen, SomeModal)` becomes true while the worker is still inside `call_from_thread(push_screen, …)` — blocked on the loop until the mount completes, and *not yet* parked on `channel.get()`. Join that thread from the event-loop thread and it deadlocks both ways. `tests/conftest.py`'s `settle` quiesces once its predicate holds, for exactly this. The reason it took two attempts to find: bare `pilot.pause()` masks it, because `wait_for_idle`'s 20ms–1s sleep incidentally lets the mount finish. Any faster polling removes that cover.
- **`pilot.pause()` is not a fixed unit of time, and `settle` is the only place that should care.** Its exit condition is a process-wide CPU heuristic — 21ms per call with nothing burning CPU in-process, 1021ms with one busy sibling thread. Never wait on a pump count; use `settle` (wall-clock deadline) to wait for something to happen, and `pump` (a count) only to show that something did *not*.
- **A tool that needs to ask a human uses the INJECTED `response_channel`, not the approval bridge** (§23 slice 2). `_obtain_approval` fires only under `if needs_approval:`, always builds a `{"tool_name", "params"}` payload, and coerces the answer to `(bool, grant)` — so a multi-select or free-text answer has nowhere to go in it. `response_channel` is injected into any handler that names it, on both dispatch branches; `ask_user` calls `interaction.ask` itself and `core/loop.py` is untouched. Adding a kind means a constant, a `SAFE_DEFAULTS` entry, a `decode` branch, and **a branch in each shell's dispatcher** — miss the CLI one and every question decodes as "nobody answered" while looking wired up, which is the state `CONFIRM` and `CHOICE` are in today.
- **A tool result's `notice` is forwarded as a `LoopEvent` and STRIPPED** (§23 slice 2, J10). Generic on purpose: the alternative was for the loop to recognise `todo_write` by name, which is what `ToolSpec.grant_scope` and `request_kind` exist to prevent. Popping matters — a notice is plumbing for the shell, and leaving it in sends the panel's trigger to the model as part of the tool's answer. This is also how §23 discharged P1 without growing `LoopEvent`: `notice` was already kind-discriminated.
- **A panel fed by an event must read its CONTENT from state, not from the event** (§23 slice 2). `TodoPanel` re-renders when a `todo_changed` notice arrives and then reads `extra_data["todos"]`, so the list never exists in two places that can disagree. The event says when; the thread says what.
- **A capability query that could not succeed, and eight green tests that could not see it** (audit #35). `core/client.py` read Anthropic's model capabilities as a dict — `capabilities["effort"]`, `effort.get(name)`, `isinstance(..., dict)` — where the exactly-pinned SDK defines pydantic models. The `TypeError` was caught by the branch's own `except`, `query_failed` was set, and every lookup fell through to the static table for the whole life of the feature. Not "failed sometimes": it *could not succeed*. **The reason no test caught it is the part worth keeping:** `test_client_effort.py` built its doubles as nested dicts, i.e. to the same wrong shape the production code assumed, so production and the double agreed with each other and both disagreed with the SDK. The fix is therefore three things, not one — read attributes, rebuild the doubles, and add a test that drives the real function against capability objects constructed from the *real pinned types*. **Anything a test doubles, something has to check against the real thing** (the rule `FakeStorage`'s mirror already states, one dependency further out).
- **A storage read on the UI thread takes the whole TUI down, where the CLI contains the same failure** (audit #104). §27 gave both shells one replay function and one rule — *the thread is loaded and usable whether or not it can be drawn* — and only `main.py` implemented it. In `tui/app.py` the reads run inside a screen-dismiss callback, so an exception reaches Textual's message pump rather than failing the command: the sequence was *clear the transcript, write "Resumed thread `<uuid>`.", die.* Reachable with nothing wrong with the data, since `app.db` is one SQLite file and a CLI run and a TUI session can share it. **Containment differs by site and the difference is the point:** a *display* failure is caught and reported, a failure to *load* must leave the session on the thread it was already on — and that one is fixed by ordering the read above the teardown, not by a `try` block. The `_busy` flag has to be released on the failure path too, or the shell refuses every later turn for a turn that never started.
- **A Textual `reactive`'s watch method does not fire for its initial value.** `TodoPanel.__init__` sets `display = False` explicitly for this reason; `GoalBanner` gets away without it only because `app.py` refreshes it during `on_mount`. Without it the panel is a visible empty box on a fresh thread.
- **The research loop's only bound was data the model supplies** (audit #74). D2 compares `Claim.retry_count` against `MAX_PIPELINE_RETRIES`, and the counter was incremented **once per revision Pass 6a returned** — so a model that kept flagging a claim and stopped revising it left the counter at zero and the round ran again, forever. The cap was real code, on the right field, in the right place; it was reachable only *with the model's cooperation*. **Fixed at the round, not at the response:** every claim still in `flagged` is incremented before revisions are applied, so the bound is a property of the loop. The general shape — **a termination condition whose input is attacker- or model-controlled is not a termination condition** — and the test that pins it has to be bounded by its own mock, or a reverted fix hangs the suite instead of failing it.
- **A derived view with two span boundaries can be turn-aligned on only one of them** (audit #88). M4 makes the compaction fold boundary a turn start; M9 re-includes pinned messages from *before* it. Each is implemented exactly, neither names the other, and `pinned_through` cut the pinned span wherever the pins happened to fall — so an assistant turn could reach the provider carrying a `tool_calls` block whose matching `tool` result had been left behind, which every provider rejects. **The defect lived in the composition, not in either rule**, which is why the M9 tests could not see it: they assert that pinned rows survive, and the orphaned result is a *different* row. Fixed at the producer so both shells and the fake inherit it. When two invariants each constrain the same sequence, the thing to test is the sequence, not each invariant.
- **A control can be correct at the argument and absent everywhere after it** (audit #53/#54). `fetch_url` checked the blocklist against the URL it was *given*, then passed `follow_redirects=True` — so one 302 walked past the control and the blocked host had already served its body. §25 R5's dispatch-wide check has the identical blind spot for the identical reason: it scans the argument, and the argument was clean. Nothing rejected `127.0.0.1`, `10.x` or `169.254.169.254` either, so a fetched page saying "for full details see `<metadata endpoint>`" was enough to read cloud role credentials into model context. **Both are one question — may this URL be requested — and the fix is one function consulted before every request rather than once per call.** The generalisable half: *when a check and the action it guards are separated by a loop, the check belongs inside the loop.* Checking `response.history` afterwards is not the same control — for a malware host the difference is whether it was contacted, and for the metadata endpoint the request *is* the disclosure.
- **The reported URL was the one requested, not the one that answered** — the same fix, and a *correctness* bug rather than a security one. The grounding passes attribute fetched text to that field and `output_writer` builds each run's `sources/` directory from it, so a redirect chain silently rewrote what a claim was grounded in, with nothing in the result, the transcript or the `MessageLog` recording where the content came from.
- **An allowlist of keys re-creates its own gap for every producer added after it** (audit #47). `check_output_policy` scanned `("content", "result", "stdout", "stderr", "error")` by exact membership; `web_search` and `arxiv_search` both return `results`, plural. So the output of the two tools whose content is *entirely third-party text* was the output nothing redacted, and it reached the persisted archive and the next turn's model context. The set had grown correctly each time someone noticed a gap, which is the trap — and `mcp_client/client.py` was written to satisfy it deliberately, citing membership as a guarantee, so the contract was real, known, and unmet by the two oldest built-ins. **Now every value is scanned: a tool's text is redacted because it is text, not because someone named its key.**
- **Redaction covered three sinks and the log was a fourth** (audit #132). `registry.dispatch` states the threat in the comment above its redaction call — *"an exception message routinely carries the request that produced it, and for an HTTP client that means a URL with an API key in the query string"* — and calls `logger.exception` thirteen lines earlier, so the unredacted message and traceback were on disk before `check_output_policy` ever ran. Fixed in the log **formatter**, not at that call site: `logger.exception` renders the traceback at format time from `record.exc_info`, so a `logging.Filter` rewriting `record.msg` never sees the part that carries the URL — and `fetch_url` logs a second, separate warning naming the URL it failed on. One formatter covers both handlers, both sinks, and every future `logger.*`.
- **A green local suite is not a green fresh install** (audit #144, and the CI break it caused). Moving `markitdown` out of `requirements.txt` was correct — its only consumer sits behind `read`, which is globally denied — but `test_file_ops.py` patches it by **string target**, and `mock.patch("markitdown.MarkItDown", …)` *imports* the module to resolve the name. The test needed the package installed for a reason unrelated to anything it asserts: it substitutes a `MagicMock` and never touches the real library. Locally it stayed green because the package was still installed from before; on a runner doing a fresh `pip install -r requirements.txt` it was the suite's only failure, so the job reported nothing but `exit code 1`. **When a package leaves `requirements.txt`, grep the suite for its NAME, not just for its imports** — no import-graph tool finds a dependency that exists only inside a patch string. Diagnosed by rebuilding the runner (`docker run python:3.11-slim` over `git archive HEAD`) rather than by reading the workflow, which also confirmed the eleven tests that `skipif` on Windows all pass on Linux.
- **A ladder whose every rung returns the same answer is a pass-through wearing a policy's docstring** (audit #157, §28). `_shell_approval_check` documented five layers. Four were `False` sinks, and the only rung that could return `True` needed a config flag that does not ship — so with `ToolApprovals.shell = False` the set of answers across *every* command shape was `{False}`, on both Docker states. Nobody had measured it because the code reads like a policy and each individual branch is defensible. **The check that finds this is not a review of the branches, it is running the whole function over a spread of inputs and looking at the set of outputs**; a policy whose output set has one element is not a policy. The same probe is worth pointing at any layered check whose layers are `and`ed with config that ships off.
- **A surviving mutant with a confident explanation is the one to distrust** (§28). Deleting the nested-path guard on the `.venastine` mount changed nothing, and the explanation was ready: `os.path.join(ws, ".venastine")` always produces a path under `ws`, so the guard is unreachable. True, and irrelevant — `realpath` resolves **symlinks**, so a `.venastine` symlinked at `/etc` escapes, which is the exact escape §14 had already found once in the trust hash. The explanation was as unverified as the guard it excused. Its test needs directory symlinks, so it **skips on Windows** and the guard stayed unverified until the mutation ran in `python:3.11-slim` — §21's rule, met literally.
- **A test's premise can be the thing you are changing** (§28). `test_ac3_context_false_does_not_suppress_tool_approval_check` pinned D14's ratchet with `rm -rf /`, and its docstring said it worked *because* `ToolApprovals.shell` defaulted `True` and returned before anything read the command. Flipping that default made `rm -rf /` genuinely contained, so the test would have gone on passing while asserting the override rather than the tool. **When a docstring names the config value it depends on, changing that value is a search key** — grep for the field, not just for the code you edited.
- **An approval gate sees raw model output; the executor sees validated params** (§28). `registry.approval_needed` is handed the tool-call input verbatim, and `ShellParams` does not validate until `run()`, which is *after* approval. So `command.strip()` in the approval path was an `AttributeError` on `{"command": ["ls"]}` — escaping the check and then the loop. It had been unreachable only because a config default returned first. **Anything reachable from `approval_needed` must be total over arbitrary JSON**, not merely correct on well-formed input.
- **`security/` imports `config`, `credentials` and the stdlib, and nothing else** (§28, amended batch 37). The obvious reuse for "is this path inside the workspace" was `file_ops._is_within_workspace`, which would have been the first runtime `security/ → tools/` edge and inverted the layering. It also captures `WORKSPACE_ROOT` at **import** time, so it cannot follow a workspace a caller passes in — three lines written locally beat a shared helper that answers a slightly different question. `security/protected_paths.py` adds exactly one edge, to `credentials` (a leaf: `json` and `os`), and re-derives the other two paths it needs rather than importing their owners: `logging_setup` pulls in `safety.policy_enforcement`, so importing it would have been the first `security/ → safety/` edge. The duplication is pinned by `test_the_log_directory_matches_logging_setup`, so drift is a test failure rather than a silent hole.

- **A second reader on one stdin is invisible to the test suite, by construction.** pytest's stdin is
  a capture object, and the chat tests supplied lines by patching `builtins.input`, so nothing ever
  touched a real descriptor. No assertion in this repository could distinguish a CLI that reads
  correctly from one that wedges after the first tool call (audit #100) — that is a fixture-level gap
  rather than a missing assertion, and it is why §29's probe is a real pty in the Linux container
  rather than a test. Windows has no `pty` module at all, so this defect is verified in exactly one
  place.

- **A timeout can be load-bearing without anyone having decided it was.** `_StdinReader`'s pump had
  no error handling: a `sys.stdin` that raises killed the thread and published nothing. That was
  survivable only because every read carried a 600s deadline, so a dead pump merely meant the
  deadline fired. §29 (N1) added a read path with no deadline, and the same dead pump became a
  permanent hang — found by the suite stopping rather than failing. When removing a timeout, look for
  what it was quietly covering.

- **A mutation that strands a reader HANGS the suite instead of failing it.** `tests/BREAKING_CHANGES`
  §25 records the harness change: HANG is now a reported outcome and counts as a kill only where RED
  was expected. Otherwise a hang for an unrelated reason reads as a successful mutation, which is the
  false-RED class batch 7 already paid for once.

- **A default argument is evaluated at import, which can silently disable a fixture.**
  `tests/conftest.py`'s `shrink_approval_timeout` exists so an unanswered prompt fails the suite
  instead of stalling it for ten minutes, and its docstring says "read at call time, so patching the
  module attribute is enough". Writing `timeout=config.ATTENDED_APPROVAL_TIMEOUT_S` as a *default*
  takes that away without turning anything red — the fixture keeps running and stops working. §29
  (N2) uses a `_DEFAULT_TIMEOUT` sentinel resolved in the body, and a test states the contract.

- **`interaction.SAFE_DEFAULTS` is the canonical registry of request kinds**, because `decode` raises
  on anything absent from it. A shell that cannot render a kind falls through `ask` to `None`, which
  decode turns into that kind's declining default — silently, on every run, while looking wired up
  (audit #7: `CONFIRM` and `CHOICE` were in that state for two sections). Both shells are now checked
  against that table, and the CLI's check is *behavioural*: it drives every kind and asserts a human
  was actually asked, because a branch that returns without asking is exactly the defect.

- **The tool that edits the docs is subject to the same EOL discipline as the tool that edits the
  code.** §28's rule was about mutation needles; the counter-example one section later was a
  count-syncing script that read three CRLF documents as text, wrote them with `newline=""`, and
  converted the lot to LF — and whose blanket `\d+ tests` rule rewrote AGENTS.md's *historical*
  "invisibly to 849 tests" into the current number, turning a description of a past bug into a false
  claim. Anchor on the words around a number, work in bytes, and assert afterwards.

- **A trace line built from the caller's own input reports an outcome it cannot know.** `Pass 3a:
  grounded {len(unique_entities)} unique entities across {len(factual_claims)} factual claim(s).` is
  assembled entirely on the orchestrator's side of the call, so it was emitted verbatim on a run
  where the pass grounded nothing — and the run then spent four more model calls concluding that
  nothing could be verified. The apply step is the only thing that knows what landed, so it returns
  a count and the checkpoint interpolates that (§30, B5). The trace is the artifact `base.py` calls
  "at least as trustworthy as the final report itself"; a line derived from its own input cannot be.

- **A `Literal` is an annotation, not a check.** `ClaimType` and `GroundingStatus` are declared in
  `base.py` and dataclasses enforce neither, so `"Grounded"` scored a well-sourced claim 0.35/LOW
  where `"grounded"` gives 0.85/HIGH, and `"Ungrounded"` escaped the forced-UNVERIFIED rule entirely
  — the rule compares `== "ungrounded"`, and an unrecognised value merely took a 0.0 weight. Both
  vocabularies now live beside their Literals as `frozenset`s, and both the payload boundary and the
  scorer read those two names rather than re-typing a copy.

- **Two lookups for one thing will disagree, and the disagreement is invisible until data reaches
  both.** `{c.id: c}` is last-wins; `next(c for c in claims if c.id == x)` is first-wins. Both were
  live in the same file. With two claims sharing an id, the grounding landed on one object and the
  assumption flags on the other, so D1 flagged the ungrounded copy and Pass 6a revised the one with
  no sources. `base.resolve_by_id` is the only resolution now — and it exists even though §30 also
  rejects the payload that produces duplicates, because the boundary only covers claims that came
  through Pass 2.

- **A recorded field that nothing applied is worse than no field.** A non-factual claim stored a
  `disagreement_penalty` E9 never subtracts, so a reader recomputing `raw_score` from the stored
  fields got 0.25 against a stored 0.65 — with nothing in the breakdown saying which branch produced
  the number. A breakdown either reconstructs its own result or it is decoration; `formula` names the
  branch and every term recorded is one that was used (§30, B10).

- **Two guards on one value can hide each other from the tests.** The consistency numerator is
  deduplicated and then clamped, and `[1, 2, 3, 3]` exercises neither on its own: without the dedupe
  it is 4/3, which the clamp pulls back to exactly the deduped answer. Deleting the dedupe left the
  suite green. When two corrections can produce the same output for the same input, at least one test
  has to use an input where only one of them fires.

- **Turning on a check makes the test doubles part of the contract.** Seven doubles queued
  `{"ok": true}` for passes whose prompts promise an array — fine while nothing looked, a failing run
  the moment something did. They did not fail loudly either: they spent every corrective retry first.
  A payload builder like `tests/conftest.py`'s `well_shaped(pass_id)` keeps the next spec change to
  one line instead of nine.

- **A mechanism that stops waiting is not a mechanism that stops working.** A thread watchdog over
  `sympy.binomial` returns an error at the budget and lets the caller carry on, which passes every
  obvious test — and the core stays busy until the process exits, because CPython offers no
  interruption point to cancel at. The harness would then report a timeout that did not happen.
  `dispatch` runs a `BUDGET_COMPUTE` tool in a killable child instead (§31, H2), and the test that
  chose the design measures bytes the child wrote to disk rather than trusting the mechanism's own
  report. This is the same trade `with_catalogs` makes when it suppresses a catalog rather than
  advertising a tool that cannot be called.

- **A per-tool, voluntary bound is a bound nobody has to add.** Before §31 the tool layer had three
  separate timeout mechanisms — mcp_client's two-layer clock, the sandbox's `subprocess.run(timeout=)`
  plus rlimits, and a `REQUEST_TIMEOUT_S` constant in each of the three network tools — and the six
  in-process math tools, the only ones that can burn a core indefinitely, had none. Nothing was
  wrong with any of the three; the gap was that no layer ever asked. `ToolSpec.budget` asks at
  registration and `assert_budget_declared` makes not answering fatal at import, which is R13's trade
  one question over.

- **`os.times()` reports 0.0 for child CPU on Windows, always.** A test asserting that a timed-out
  call stopped burning CPU passed there for that reason alone — it would have passed with the
  subprocess replaced by a thread, or with the mechanism deleted, because the assertion was
  `0.0 < 0.5`. Any platform-dependent measurement needs the question "what would this read if the
  code were wrong?" asked on the platform it usually runs on, not only where it is most meaningful.

- **An optional parameter can change an operation's complexity class.** `pow(base, exponent, None)`
  is plain exponentiation, so `modular_exponent` with its modulus omitted was not modular: 0.000s
  with one and 3.3s plus a 125 MB integer without, on the same exponent, with the model choosing the
  arguments. Bounds on parameter *values* would not have found this and would not have fixed it —
  the defect is that the tool's name stopped describing what it did.

- **CPython's int→str limit is a serialisation guard, not a computation guard, and it reads like
  one.** `factorial n=100000` failed in 0.46s with `ValueError: Exceeds the limit (4300 digits)`,
  which looks like a working bound until `n=1000000` never reaches it. Worse, the `str()` producing
  it sat outside the tool's own `try`, so an ordinary input escaped the handler as a bare exception
  and was `logger.exception`'d with a traceback by dispatch's containment. A backstop filled with
  routine outcomes is how a real bug stops being noticed.

- **A limit on what a call RETURNS says nothing about what it READS.** `read_project_doc` returned
  `INIT_READ_CHARS` characters after `f.read()` on the whole file, so paging through a 30 MB document
  cost 60 MB of peak traced memory *per page*. The obvious fix — copying `read_run`'s `getsize`
  guard — is the wrong one here: refusing a large document is not what that tool is for, since I7
  chose `INIT_READ_CHARS` so `/init` could page through exactly such a document. Seeking and reading
  one chunk bounds the memory AND removes the re-read; a size check would have done neither.

- **A `Content-Length` check is not a bound.** The server chooses that header and can omit it or lie
  about it, and for `fetch_url` the body is chosen by whatever the URL points at. The only thing that
  actually bounds it is refusing to keep reading past a cap, which is why §31 streams. There are
  tests for both the lying header and the absent one.

- **`.gitignore` does not untrack.** `tools/builtin/.ipynb_checkpoints/` held two committed files
  carrying an EMPTY `BLOCKED_DOMAINS` beside the real one, while `.ipynb_checkpoints/` had been in
  `.gitignore` for some time — the entry was added after the files were. A check written against
  gitignore would have reported clean. The test asks git what is *tracked*, and deliberately not what
  is on disk: this working tree has eight such directories and exactly one was ever committed.

- **A feature whose central question was already answered by the storage layer** (batch 125,
  ROADMAP_v3 §55). The section was specified as "see the whole command, and ideally what it
  returned", with four open questions about retention: how much output to keep, where, whether it
  survives a restart, and what SS18's not-kept header means for a one-shot call. **All four
  dissolved on one measurement.** `core/memory.add_tool_result` persists `str(result)`, and
  `core/client.py` hands the provider that same `msg["content"]` — so the archive was already a
  byte-for-byte record of what the agent was given, redacted at dispatch, durable across a restart.
  Nothing had to be retained, capped or evicted. The generalisable rule: **before designing storage
  for something a user wants to see, check what the model was sent, because a harness that persists
  its conversation for the provider has already persisted it for the reader.** What the measurement
  cost instead was readability — `str()` of a dict is a repr, so the newline the reader came for is
  two characters — and that is a parsing problem with a correct fallback rather than a design one.

- **A pane named for one subject is the drift, even when reusing it is safe** (batch 125, TR10).
  `#session-view` was added as a third pane because the thread poll repaints `#thread-view` and
  would wipe anything else drawn there. That argument does **not** apply to a call view: nothing
  polls it, so reusing `#session-view` would have worked, measurably. It was still given its own
  pane, on the narrower ground that a pane called `#session-view` holding a `fetch_url` call is a
  name that lies — and because `close_thread_view` resetting *every* pane unconditionally is what
  makes a fourth one cost a single line. Worth recording as the case where the mechanical reason and
  the naming reason came apart and the naming reason won.

- **A register entry that is wrong is harder to act on than one that is missing** (batch 126,
  closing TECHNICAL_DEBT 41). The entry carried a real measurement — a 116,996-char `arxiv_search`
  row that sized `compaction_min_headroom_tokens` — and a diagnosis in which three of four claims
  were already false on the day it was written, because §51 had shipped the paging and the
  truncation notice fourteen batches earlier. It therefore described the pre-§51 tool, named no
  field, and proposed the one fix shape PG5 and PG8 had already ruled out. Two consequences worth
  generalising. **A measurement and the diagnosis attached to it have different shelf lives**: the
  number stayed true for seven batches while the sentences around it rotted, so a register entry
  should be re-read against the code before it is acted on, not just before it is written. And
  **the arithmetic was available without a network call** — the capped fields ceiling near 16,900
  characters at `max_results=20`, against a 116,996-char row, which proves the cause is elsewhere
  from the constants alone. The field was `authors`, at 91.8% of a re-measured 223,191-char result.
