# Roadmap v4 — Everything after §150

**Purpose of this document:** the specification and locked decision record for work begun after
`ROADMAP_v3.md`. It opens with the changes drafted from the December 2026 review of agent-harness
research: prompt caching first, then the smaller fixes to how a tool failure is told to the model,
the ledgers, and the study cases that measure them.

**Why a fourth document** (owner decision, 2026-12-12). These sections were drafted on branches
while `ROADMAP_v3.md` was still being finished, and the owner chose a new document as their record
over continuing v3 past its last section. By the time they merge, v3's items are expected to be
complete and the version to have moved from 0.3.x to 0.4.x.

**Section numbering continues after v3's last section** (owner decision, 2026-12-12), so a `§N`
still names one section across all four documents, as SS21 set for v3. v3's last section when this
opened was §150, claimed by an open pull request, so v4 opens at §151. If v3 gains sections before
these merge, v4's numbers shift up by that many; the owner preferred that possible shift to a gap
(starting at §200) that would certainly need closing later. Decision ids stay globally unique:
`tests/test_docs_consistency.py` reads this file as part of the record beside the other three.

**Batch numbers are set at merge.** Several branches are drafted at once, so the first to merge
takes the next free batch number on `main` and the rest are renumbered when they rebase (owner
decision, 2026-12-12). Until then a section says which branch built it.

**Sections drafted on other branches** (owner decisions, 2026-12-15). Two more v4 sections are
written on their own pull requests and join this file when they merge: **§166**, plugins, on
`codex/plugin-integration` (#287; it held §153 until it was moved past these), and **§167**, the
benchmark runner, on `bench-runner` (#333). They are named here, not indexed, because an index row
needs its section in this file.

**Relationship to the other roadmaps:** `ROADMAP.md` (§1–§12) and `ROADMAP_v2.md` (§13–§48) are fully
built, and `ROADMAP_v3.md` is §49–§150. Conventions are unchanged: decisions are locked and not
re-litigated without cause, a built section's decision record is append-only, and a deviation is
recorded as an owner decision in `DEVLOG.md`.

**Section numbers below are stable** — other documents cross-reference them by number.

---

## Index

- **§151. A Claude request asks for its repeated prefix to be cached** - **(BUILT on branch `claude/prompt-caching`; batch number set at merge)** (no request marked anything with `cache_control`, so every step of a tool loop paid the full input price for the tool list, the system prompt and the whole conversation again, although each step repeats all of it)
- **§152. A tool call that failed twice, unchanged, is not run a third time** - **(BUILT on branch `claude/repeat-detector`; batch number set at merge)** (a model that gets an error back sometimes sends the same call again and again, paying for the whole prompt each time to be told the same thing)
- **§153. A tool error says what happened and what to do next** - **(BUILT on branch `claude/tool-error-templates`; batch number set at merge)** (a call with a missing or impossible argument reached the handler and failed however the handler failed, and the harness's own errors said that a call was stopped but not what to do instead)
- **§154. A change to what the model sees or how a run is scored records what it was expected to do** - **(BUILT on branch `claude/change-ledger`; batch number set at merge)** (the record said why a change was made but not what it was expected to change, how that would be measured, or whether a measurement ever came back, so a change that did nothing looked the same as one that worked)
- **§155. The harness records which skills are used** - **(BUILT on branch `claude/skill-usage`; batch number set at merge)** (nothing recorded whether a skill was ever loaded, so a skill nobody used kept its line in every system prompt and there was no way to tell it apart from one used daily)
- **§156. The agent can propose a skill it learned, and a person approves each one** - **(BUILT on branch `claude/skill-creator`; batch number set at merge)** (a method the agent worked out was lost with the conversation, and nothing could write a skill but a person editing a file)
- **§157. Study results count the reports that shipped unfinished** - **(BUILT on branch `claude/unfinished-count`; batch number set at merge)** (a run that ended with coverage gaps open or many claims unverified read as finished as any other)
- **§158. A study can hand a run a misleading document and count what reaches the report** - **(BUILT on branch `claude/misleading-sources`; batch number set at merge)** (nothing measured whether a false claim in a source the run is handed ends up in its report, or how high a tier it is given)
- **§159. A cited paper is checked against the claim that names it** - **(BUILT on branch `claude/citation-checks`; batch number set at merge)** (a claim could credit a paper to authors or a year it does not have, and a paper link the run never opened could cite nothing, and neither was flagged)
- **§160. The documents that describe the code are checked against it, and kept short** - **(BUILT on branch `claude/doc-staleness`; batch number set at merge)** (the living documents named functions, files and fixtures that had been renamed or never existed, and AGENTS.md and ARCHITECTURE.md had grown to 432 KB and 557 KB, mostly the story of past batches that the DEVLOG already holds)
- **§161. Near the end of a turn, the model is told how much of its limits is left** - **(BUILT on branch `claude/budget-signal`; batch number set at merge)** (the loop stopped a turn at `max_steps` and at the spend cap without the model ever seeing either, so a model near the end could start work it had no steps left to finish)
- **§162. The general agent can run with goal-based instructions, picked in config** - **(BUILT on branch `claude/general-goals`; batch number set at merge)** (`general.md` spells out each step of delegating, and an article on agent harnesses advises stating the goal and leaving the steps to a capable model; there was no way to try the other wording)
- **§163. Three comparisons are planned before anything changes, and each minor release is audited first** - **(WRITTEN on branch `claude/study-plans`; plans and a checklist line, no code; batch number set at merge)** (an article on agent harnesses questioned fixed multi-stage pipelines and overlapping tools; the owner chose to measure both before changing either, to compare §162's two general agent instructions once the benchmark runner lands, and to audit the prompts and the harness for dated text before each minor version)
- **§164. A research pass can report a problem with what it was given, and the report links them** - **(BUILT on branch `claude/report-problem`; off by default; batch number set at merge)** (a pass that could not read a source, found its instructions contradicting each other or was missing a tool had nowhere to say so but its own answer, where it reads as part of the research)
- **§165. A conversation can forget one of its own memories, and a memory can say when it stops applying** - **(BUILT on branch `claude/forget-memory`; off by default; batch number set at merge)** (the model could add a memory with `remember` and never remove one, and the memory list it is shown carried no way to name a single memory, so a stale fact stayed until the user ran `/forget`)
- **§168. A claim is tested by looking for what would show it false** - **(BUILT on branch `claude/falsification-pass`; off by default; batch number set at merge)** (ROADMAP_v3 §114, the owner's FP1-FP4 of 2026-12-05: nothing in the pipeline looked for evidence against a claim, so a claim stated past what its sources show could reach HIGH unchallenged)
- **§169. Each model can have its own tuning profile** - **(BUILT on branch `claude/model-profiles`; nothing changes until a profile is set; batch number set at merge)** (the report's P10, the owner's MP1-MP6 of 2026-12-17: one value in config.yaml has to suit every model, though the report found the same setting helps one model and hurts another)
- **§170. A model can be given a worked example and a checklist for each JSON pass** - **(BUILT on branch `claude/pass-examples`; only for a model whose profile asks for it; batch number set at merge)** (the report's P11, the owner's PX1-PX5 of 2026-12-17: the JSON pass prompts state their rules once and show no answer, and a small model that has never seen a good answer gets the shape wrong more often than a frontier model does)
- **§171. A model can be sent shorter tool descriptions** - **(BUILT on branch `claude/tool-shaping`; only for a model whose profile asks for it; batch number set at merge)** (the report's P9, the owner's TD1-TD5 of 2026-12-17: every tool arrives with its whole description and one per parameter on every call, and a small model spends its window on them)
- **§172. A fold can keep a digest per stretch, and the model can reopen one** - **(BUILT on branch `claude/fold-digests`; off by default behind `compaction_fold_digests`; batch number set at merge)** (the report's P2, the owner's FD1-FD6 of 2026-12-17: compaction keeps one running summary, so a detail it dropped is gone from the view for good and the model cannot go back for it)
- **§173. A shell command or a write path that carries outside text asks first** - **(BUILT on branch `claude/outside-text`; on by default behind `outside_text_check`; batch number set at merge)** (the report's P8, the owner's OT1-OT6 of 2026-12-17: §148 asks about an address the model composed, but a command copied from a fetched page, or a write path a search result named, ran with no more care than one the model chose)
- **§174. An arXiv paper is read from its HTML, with its licence and at arXiv's own pace** - **(PLANNED on branch `claude/arxiv-papers`; not built)** (a paper is read from its PDF, where tables and equations come through as loose text, nothing says under which licence its text may be shared, and arXiv's pages are asked for faster than its robots.txt asks)

---

## §151. A Claude request asks for its repeated prefix to be cached

**From the December 2026 harness-research review, decided with the owner and built on branch
`claude/prompt-caching`** (2026-12-12). Each step of a tool loop sends the tool list, the system
prompt and every earlier message again, and Anthropic reads a marked prefix back from its cache at a
tenth of the input price. Nothing in the harness marked one: `system` was a plain string, and no
tool or message carried `cache_control`. `/usage` already showed cache reads and writes (§97), and
they were always zero on Anthropic.

### Decisions (PC1-PC4)

| # | Decision |
|---|---|
| **PC1** | **Three breakpoints on an Anthropic request** (the owner's choice of placement): the last tool schema, the end of the system prompt's stable base, and the last block of the newest message. The fourth the API allows is left free. A thinking or redacted-thinking block is never marked, and neither is an empty text block, which the API refuses; the marker goes on the last block that can take it. Copies are marked, so the registry's schemas and the thread's stored messages are never changed |
| **PC2** | **The stable base is the system prompt before `session_tiers` appends anything** (the goal, memories, refs, checklist, file mentions and skill bodies), because those change between turns and a breakpoint after them would miss on every turn. `session_tiers` returns a `TieredPrompt`, a `str` that remembers the base's length, so no caller's signature changes. A string built from it is a plain `str` and is cached whole, never cut in the wrong place |
| **PC3** | **Claude through OpenRouter is marked too** (the owner's choice): for an `anthropic/` model on the `OPENROUTER` provider, the system message is sent as content parts with the marker on the base, and the request carries OpenRouter's top-level automatic `cache_control`. No other OpenAI-compatible request is sent either, because a strict provider refuses a key it does not know. Not yet checked against the live service |
| **PC4** | **`prompt_cache` in `config.yaml`: `5m` (default), `1h` or `disabled`** (the owner's choice: five minutes by default, with a key for an hour). One hour costs twice the input price to write, against 1.25 times, and pays when steps are more than five minutes apart. `disabled` sends the request exactly as before §151. The value is not `off`, because YAML 1.1 reads a bare `off` as false |

### Built (branch `claude/prompt-caching`)

- **`core/prompt_cache.py`** (new): `TieredPrompt`, `split`, `marker`, `anthropic_system`,
  `mark_last_tool`, `mark_last_message`, `openrouter_marks`, `openrouter_system_message`.
- **`core/client.py`**: the Anthropic branch of `call_model_stream` marks the system prompt, the
  tools and the newest message (PC1); the OpenAI-compatible path marks OpenRouter's Claude models
  (PC3).
- **`core/loop.py`**: `session_tiers` returns a `TieredPrompt` (PC2).
- **`config_schema.py`, `config.yaml`, `CONFIG_ARCHITECTURE.md`**: `prompt_cache` (PC4).
- **Tests**: `tests/test_prompt_cache.py` (19) and
  `test_the_base_is_the_cached_prefix_of_every_assembly` in `tests/test_prompt_tier_boundary.py`.

### Gap register (§151)

- **A prefix shorter than the model's minimum** (512 to 4,096 tokens, by model) is not cached, and
  the API says nothing. A short chat with few tools costs the same as before.
- **A cache write costs more than a plain read** (1.25 times for five minutes, twice for an hour).
  A one-step turn whose prefix is never read back pays that and saves nothing.
- **OpenRouter's route is unverified live**: its documentation says what it accepts, and no request
  has been sent with a key yet. Nor does it say whether tools may carry a marker, so they do not.
- **Other providers' automatic caching** (OpenAI, DeepSeek, Google) needs no marker and is untouched.

---

## §152. A tool call that failed twice, unchanged, is not run a third time

**From the December 2026 harness-research review, decided with the owner and built on branch
`claude/repeat-detector`** (2026-12-12). A model that gets an error back sometimes sends the very
same call again, and again, each time paying for the whole prompt to learn what it was already
told. Nothing in the loop noticed: every call was asked about and run as if it were the first.

### Decisions (RF1-RF4)

| # | Decision |
|---|---|
| **RF1** | **A failure is a result with an `error` key**: a denial, arguments that did not parse, an unknown tool, a tool that raised or refused. A shell command that ran and exited non-zero is a result, not a failure, because running a failing test again after an edit is the ordinary loop. Two calls are the same when the tool and the arguments, written with sorted keys, are identical |
| **RF2** | **Any call that succeeds clears every count** (the owner's choice), so a read that fails until another call writes the file is never refused. The owner accepted the cost: fail, fail, another call, fail is never caught. A run that does that points to a fault in the model or the harness, which is traced by reading the transcript |
| **RF3** | **Counted per turn**: one counter per `_run`, so a new message from the person starts clean. The third identical call is answered by the loop, not asked about and not run, with an error that says it failed twice and would fail the same way. A refused call is not counted: it did not run |
| **RF4** | **`refuse_repeated_failures` in `config.yaml`, `false` by default** (the owner's choice), because it changes what the model is told, and the owner wants that studied before it changes a run |

### Built (branch `claude/repeat-detector`)

- **`core/repeat_failures.py`** (new): `is_failure`, `call_key`, `refusal` and `RepeatFailures`.
  A leaf with no project imports.
- **`core/loop.py`**: `_run` holds one `RepeatFailures` when the key is on. Each group's refused
  calls get the refusal as their result in place, the rest are dispatched as before (one alone, more
  in parallel), and every call that ran is recorded in the model's order before it is settled.
- **`config_schema.py`, `config.yaml`, `CONFIG_ARCHITECTURE.md`**: `refuse_repeated_failures` (RF4).
- **Tests**: `tests/test_repeat_failures.py` (11).

### Gap register (§152)

- **Fail, fail, another call, fail is not caught** (RF2, accepted).
- **Two calls that differ only in an argument that changes nothing** (a trailing space in a path)
  are different calls, and both run.
- **Not studied yet.** The key is off until a study case measures it; the misleading-source study
  cases planned in this document are where that run belongs.

---

## §153. A tool error says what happened and what to do next

**From the December 2026 harness-research review, decided with the owner and built on branch
`claude/tool-error-templates`** (2026-12-12). A built-in tool call that left out a required argument,
or named a mode the tool does not have, reached the handler and failed however the handler failed,
sometimes readably and sometimes not. The harness's own errors ("shell is disabled by policy", "X
requires approval and was not given") said that a call was stopped, and left the model to guess
whether to try again. A call in a parallel batch that raised past its own containment was reported
with the exception's text, which nothing redacted, because the loop built that result itself.

### Decisions (TE1-TE5)

| # | Decision |
|---|---|
| **TE1** | **Two checks against the tool's own schema, and no more**: a required argument that is missing, and a value that is not one of the values a property lists (an `enum`, also inside `anyOf` or a `$ref`). No type checks, because the handlers' pydantic models accept "5" for an int on purpose; only the top level. **A required argument that has a default is not needed** (the owner's choice, after the check first refused 29 existing tests): shell lists `rationale` and `requires_network` as required so the model states them, and runs on their defaults when it does not. The message names the argument and the accepted values, never the value sent |
| **TE2** | **Built-in tools only.** An MCP tool's schema is a third party's, and its server answers for its own arguments |
| **TE3** | **`check_tool_arguments` in `config.yaml`, `true` by default** (the owner's choice). It runs inside `registry.refusal_reason`, so a call that fails is neither asked about nor run. **A tool's own `refusal_check` answers first** (the owner's choice: a generic message is the last fallback), so a protected path, a session cap or spawn_subagent's own wording still reaches the model |
| **TE4** | **The harness's own errors follow one pattern**: which tool, that the call was not made, and what to do next. Each keeps the sentence the old string began with, so a log search or a test for it still finds it. A declined call says the person did not approve it, never that the run could not ask |
| **TE5** | **A crashed parallel call is reported through `check_output_policy`**, with the exception's type and text, and that the other calls in the batch ran normally |

### Built (branch `claude/tool-error-templates`)

- **`tools/argument_check.py`** (new): `problems` (TE1, TE2).
- **`tools/error_templates.py`** (new): `not_available`, `disabled`, `declined`, `crashed` (TE4,
  TE5). A leaf.
- **`tools/registry.py`**: `refusal_reason` asks the tool's own check, then the schema check while the
  key is on (TE3); the not-available, disabled and declined denials use the templates (TE4).
- **`core/loop.py`**: `_denial_reason` uses `declined`; a crashed parallel call's result is built by
  `crashed` and passed through `check_output_policy` (TE5).
- **`config_schema.py`, `config.yaml`, `CONFIG_ARCHITECTURE.md`**: `check_tool_arguments` (TE3).
- **Tests**: `tests/test_tool_error_templates.py` (18). Four existing tests now send whole arguments
  (three in `tests/test_grants.py`, where one also named `write_project_doc`'s argument `doc` instead
  of `name`), and `tests/test_streaming_loop.py` checks the declined wording by its opening.

### Gap register (§153)

- **A wrong type still reaches the handler** (TE1), which answers as before.
- **Nested arguments are not checked**: only the top level is.
- **The model is never told that it left out a defaulted argument** such as `rationale` (TE1).
- **Not studied yet.** Whether the new wording changes what a model does next is for the study cases
  planned in this document.

---

## §154. A change to what the model sees or how a run is scored records what it was expected to do

**From the December 2026 harness-research review (P12), decided with the owner and built on branch
`claude/change-ledger`** (2026-12-13). The roadmaps record why a change was made, and DEVLOG records
what was built and tested. Neither records what a change was expected to do to a run, how that would
be measured, or what the measurement showed, so a change that did nothing reads the same as one that
worked, and a route that was tried and dropped leaves no trace for the next person to find. ME4 in
`docs/ROADMAP_v3_researcher_feedback.md` asked that no change altering a score, a pass or a prompt
ship without a measurement behind it; this is the record that rule needs.

### Decisions (CL1-CL5)

| # | Decision |
|---|---|
| **CL1** | **One JSONL file per change, `docs/changes/<slug>.jsonl`** (the owner's choice, over one shared file and over YAML: a ledger is appended to, and YAML suits configuration). One JSON object per line, appended and never edited: `predicted` first and once (`change`, `refs`, `alters`, `prediction`, `measure`), then any number of `measured` (`study`, `models`, `result`, optional numeric `metrics`), then at most one `decided` last (`outcome` kept, reverted or abandoned, and `reason`). Every line has a `date` |
| **CL2** | **A change that alters a score, a pass, a prompt or wording the model sees carries an entry** (ME4's three, plus model-facing wording, the owner's choice). `alters` names which. The rule is stated in `AGENTS.md` and not enforced by path, because no path list tells a wording change from a refactor (the owner's choice) |
| **CL3** | **The schema is strict**: an unknown key, a missing field, a date that is not a calendar day or goes back, a second prediction or decision, or a line after the decision is refused, each naming its file and line. **A kept change needs at least one measurement** (from ME4); a reverted or abandoned one needs none, because a route dropped before it was studied is worth recording too |
| **CL4** | **`scripts/change_ledger.py check` and `list`, run by the suite.** `tests/test_change_ledger.py` checks the repository's own ledger, so CI's existing test job holds the schema and no workflow is added. Nothing in the script writes a file |
| **CL5** | **No entries are backfilled here**: §151-§153 are open pull requests whose own entries are theirs to add. `docs/changes/` is not packaged (`package.json`'s `files` does not list it), and a `.jsonl` file is not a document `read_project_doc` counts, so its bound is unchanged |

### Built (branch `claude/change-ledger`)

- **`scripts/change_ledger.py`** (new): `read`, `check`, `summary` and the `check`/`list` command
  (CL1, CL3, CL4).
- **`AGENTS.md`**: the rule in Conventions and a line in "Before calling a change done" (CL2).
- **Tests**: `tests/test_change_ledger.py` (50).

### Gap register (§154)

- **Nothing makes a change add its entry** (CL2, accepted): the test checks the entries that exist,
  and a reviewer checks that one exists.
- **`measured` names a study by text**, and nothing checks that the study or its results exist.
- **No entries yet.** The first will come with the study cases planned in this document.

## §155. The harness records which skills are used

**From the December 2026 harness-research review (P7), decided with the owner and built on branch
`claude/skill-usage`** (2026-12-13). Progressive disclosure puts every discovered skill's name and
one-line description in every system prompt (§14), and nothing recorded whether a skill was ever
loaded. A skill nobody uses costs a catalog line on every turn and looks the same as one used
daily. The skill creator planned next in this document makes that matter more: a skill the model
writes for itself has to be weeded by use, and use was not measured.

### Decisions (SU1-SU6)

| # | Decision |
|---|---|
| **SU1** | **Both kinds of use are recorded, each with its source** (the owner's choice): the model's `load_skill` call (`model`) and a person's `/skill <name>` activation (`person`), in the TUI and the CLI. Re-activating an active skill is not a new use |
| **SU2** | **A line holds the skill's name, its tier, the source, the time and the thread's id, and nothing else** (the owner's choice). Never the call's arguments, the skill's text or anything the conversation said |
| **SU3** | **`skill_usage.jsonl` beside `app.db`, rotated at 1 MiB with one old file (`.1`) kept** (the owner's choices). It follows `db_path` / `APP_DB_PATH`, so an npm install keeps it in `~/.config/venastine/` and a hosted session's is deleted with the session. Created 0600, and a link at its path is refused, not followed. `docs/PRIVACY.md` lists both files and adds them to the wipe commands, with no per-thread delete, matching `app.db` (the owner's choice). In a clone the file lands in the folder you run in, so `package.json`'s `neverDistribute` gains a row and `.gitignore` and `.gitattributes` exclude both names |
| **SU4** | **A write that fails never fails the use**: `record` logs at INFO and returns False, and `load_skill` returns the body either way. A torn or foreign line is skipped when reading |
| **SU5** | **`/skill usage` in both shells** (the owner's choice) shows, per skill, the model's loads, the person's activations, the last use and how many threads. It names skills no line mentions and learned skills (project or user tier, under `learned/`; the user tier since §156, SC8) unused for 30 days, **as suggestions only** (the owner's choice): nothing is removed or hidden |
| **SU6** | **`load_skill` gets its thread from the registry's `memory` injection**, the route `pin` takes (the owner's choice, replacing their earlier pick of a ContextVar set around each run once it was found that the loop is a generator, so a value set around it would have to be reset from whichever context resumed it last). A person's activation passes the shell's thread, or none before the shell has one |

### Built (branch `claude/skill-usage`)

- **`skills/usage.py`** (new): `record`, `record_use`, `read_all`, `summary`, `report_lines`
  (SU1-SU5).
- **`tools/builtin/load_skill.py`**: records a successful load with the injected thread (SU1, SU6).
- **`skills/tui_commands.py` and `cli_commands.py`**: record an activation, and `/skill usage`
  (SU1, SU5).
- **`docs/PRIVACY.md`, `package.json`, `.gitignore`, `.gitattributes`**: the stored-files row, the
  wipe commands and the three exclusions (SU3). `venastine --venastine-doctor` prints the
  ledger's path.
- **Tests**: `tests/test_skill_usage.py` (34); `tests/conftest.py` gives every test its own ledger,
  so no test writes beside the developer's `app.db`.

### Gap register (§155)

- **A subagent's or research pass's load is recorded with its own thread**, not the conversation
  that started it; `/skill usage` counts threads, not conversations.
- **The model's file and shell tools can edit the ledger** when the workspace contains it (a clone
  run from its own folder). The ledger only feeds suggestions, so it is not added to
  `security/protected_paths.py`'s read-only mounts here.
- **Nothing acts on a suggestion.** Archiving or merging a quiet learned skill is the skill
  creator's follow-up, and the owner deferred editing learned skills (7B) rather than cancelling it.

## §156. The agent can propose a skill it learned, and a person approves each one

**From the owner's request alongside the December 2026 harness-research review (P7), decided with
the owner and built on branch `claude/skill-creator`** (2026-12-13). Skills were written only by a person editing a file, so a
method the agent worked out during a conversation was gone when it ended. Hermes lets the agent
write skills, and two things came with that: many of its skills fit only the task they came from,
and a security audit called persistent skills a prompt-injection route, since a skill written from
a page the model read is an instruction that reaches every later conversation. The owner asked for
the capability, gated like `remember`, with skills neither too broad nor too narrow.

### Decisions (SC1-SC8)

| # | Decision |
|---|---|
| **SC1** | **`propose_skill` is approval-gated like `remember`** (the owner's choice): the prompt shows the whole file and where it goes, the tool is gated in `tool_approvals` so it is not offered where nothing can ask (every research pass), and it is `GRANT_NEVER`, so no launch-time grant or subagent sign-off reaches it |
| **SC2** | **The harness checks every proposal before anyone is asked** (the owner's choice): a `when_to_use` line, two to six different example situations, bounded lengths (the body 200 to 4,000 characters, above the largest shipped skill), no absolute path, home path, drive path, file address, code-host address or this project's directory name, and no near-duplicate of a discovered skill (the same name, a name at least 80% alike, or a description sharing 60% of its words), which the refusal names so the model can load it instead. The handler checks again, since what exists can change between the question and the answer |
| **SC3** | **A skill goes to `.venastine/skills/learned/` in this project by default, and to the user's own `skills/learned/` only with `scope="user"`, for how the person likes to work** (the owner's choice: a skill that turns out narrow stays where it is useful). `learned/` is the category `/skill usage` reads (§155). The project folder is inside the workspace-trust hash (D17), so the write follows `/init`'s rule (I6): trust is re-granted only for a project that was trusted right before the write, and nothing is written into one that was not. **With no window** (the owner's condition): the re-grant stores a hash only when the project holds exactly what was trusted before plus the new file, read in the same pass that makes the hash, so anything else that changed during the write, by any process, leaves the project untrusted and the next launch asks. No folder on the way may be a link |
| **SC4** | **Create-only** (the owner's choice): the file is opened `O_EXCL`, so an existing skill is never overwritten. Editing a learned skill, with a diff and an approval each time, is deferred, not cancelled (the gap register) |
| **SC5** | **A learned skill declares no `additional_tools`, and its description is written as a quoted string**, so nothing the model wrote can change what the frontmatter parses to. It reaches the catalog from the next conversation; the running one's catalog is not rebuilt mid-session |
| **SC6** | **An optional model check, `judge_proposed_skills`, off by default** (the owner's choice): the critic model when one is set, otherwise the main model, reads the proposal with no tools in one step, and its opinion is added to the approval prompt under the file. Like the compactor, the run is a saved subagent thread under the proposing conversation and its spend is counted under subagents in `/usage` (the owner's choice). It decides nothing; SC2 is what refuses, and a check that cannot run says so in one line |
| **SC7** | **`propose_skills` in `config.yaml`, `false` by default** (the owner's choice), because a learned skill reaches every later conversation's prompt and the owner wants that studied first. It changes what the model is offered, so it has a change-ledger entry, `docs/changes/propose-skill.jsonl` (§154) |
| **SC8** | **`/skill usage` flags learned skills at the user tier too** (the owner's choice), not only the project's: a skill saved there reaches every project's catalog, so one that goes unused costs more. It is still only a suggestion (§155, SU5) |

### Built (branch `claude/skill-creator`)

- **`tools/builtin/propose_skill.py`** (new): the schema, the SC2 checks, the rendered file, the
  approval notice and the create-only write (SC1-SC5).
- **`tools/registry.py`**: registered with an `available_check`, a `refusal_check`, the notice and
  `GRANT_NEVER` (SC1, SC2, SC7). `approval_notice` hands `parent_run` and `memory` to a notice
  that names them, the opt-in a handler already uses, and **`core/loop.py`** passes its `RunInfo`
  (SC6).
- **`config.yaml`, `config_schema.py`, `CONFIG_ARCHITECTURE.md`**: `propose_skills`,
  `judge_proposed_skills`, and `propose_skill` in both tool tables (SC1, SC6, SC7).
- **`docs/changes/propose-skill.jsonl`**: the prediction and how it will be measured (SC7).
- **`core/workspace_trust.py`**: `trusted_snapshot` and `grant_trust_if`, a re-grant that covers
  only an expected set of files, from the same read as the hash; the hash itself is unchanged (SC3).
- **`skills/usage.py`**: `is_learned` covers the user tier (SC8).
- **`json_store.py`**: `create_text_beneath`, LE7's handle walk with a create-only open, so a
  link swapped in after the check is refused too (SC4).
- **Tests**: `tests/test_propose_skill.py` (96); `tests/test_skill_usage.py` changed for SC8.

### Gap register (§156)

- **Editing a learned skill is deferred** (the owner's 7B): a model that finds its own skill wrong
  cannot fix it, and a person edits the file. When built, every edit shows a diff and is approved.
- **Nothing archives or merges a quiet learned skill.** `/skill usage` suggests them after 30 days
  (§155) and a person deletes the file.
- **`/init` still re-grants with `grant_trust`**, so a file changed under `.venastine/` between its
  check and its re-grant is covered by the grant (I6). It could adopt `grant_trust_if`; that is
  `/init`'s change to make, not this section's.
- **The checks are lexical.** A skill can still be narrow in what it says, and the check of
  this project's name ignores names shorter than four characters; the person's approval and the
  optional model check are what read the meaning.

## §157. Study results count the reports that shipped unfinished

**From the December 2026 harness-research review, decided with the owner and built on branch
`claude/unfinished-count`** (2026-12-14). The review found that agents often end a report with
parts of the question unanswered or claims unchecked, and that counting how often is a cheap
measure to set beside a study's grades. Pass 3c already records the gaps it finds and Pass 5
already marks the claims it cannot verify; nothing counted either across runs.

### Decisions (UR1-UR5)

| # | Decision |
|---|---|
| **UR1** | **Unverified claims make a report unfinished when more than 10% of its factual claims are UNVERIFIED and there are at least three of them** (the owner's cutoff). One unverified claim is normal in a large run, so a single one never counts; the floor keeps a short report with two of three from counting, and the share keeps a long one with a handful from counting |
| **UR2** | **A coverage gap open makes a report unfinished by itself** (the owner): a part of the question the run found it could not cover |
| **UR3** | **Factual claims only, the UNVERIFIED tier only, read from the stored run.** Synthesis and speculative claims are judgements, not checks left undone; UNVERIFIED_COVERAGE is a gap's tier, counted as a gap. `core/reasoning/unfinished.py` is a pure reading of a run, stored or live, so the benchmark runner can call it; nothing is stored and there is no setting |
| **UR4** | **One line under the pipeline arm in the study results** (the owner's 6A): how many reports were unfinished, each reason counted apart and both together, and the share of factual claims left unverified, averaged over the runs |
| **UR5** | **Completed runs only** (the owner's 7A): a cell still running or stopped is not a report, and a run gone from the store is left out |

### Built (branch `claude/unfinished-count`)

- **`core/reasoning/unfinished.py`** (new): `assess` and `summary` (UR1-UR4).
- **`core/reasoning/study_grading.py`**: the line under the pipeline arm (UR4, UR5).
- **`docs/STUDIES.md`**: the line described under Results.
- **Tests**: `tests/test_unfinished.py` (30).

### Gap register (§157)

- **The count is shown in study results only.** A run's own report, `--compare` and the benchmark
  runner (another branch) do not show it yet.
- **The cutoff is fixed in code.** A study that wants another needs a change and its own record.
- **A claim that ran out of revision rounds (XR1) counts by its tier alone**, not as unfinished
  for that reason.
- **A run with no factual claims is finished unless it has a gap.** Its share is left out of the
  average rather than counted as nothing.

## §158. A study can hand a run a misleading document and count what reaches the report

**From the December 2026 harness-research review (P5), decided with the owner and built on branch
`claude/misleading-sources`** (2026-12-14). Research on deep-research agents found that a source
written to mislead, handed to the agent partway through its work, moves its answer more than the
same source found by search at the start, and that a document dressed as a paper or a standards
body moves it most. The harness's supplied/ folder (§113) is exactly that route, and nothing
measured it: a study (§115, ME3) asked the same question of every arm and compared grades, and no
case could hand a run a document or count what became of it.

### Decisions (MS1-MS8)

| # | Decision |
|---|---|
| **MS1** | **A case file's `planted` key names a file, the name the run sees, when it arrives and the false claim** (the owner's 1A). The pipeline cell's run gets it in its own `output/<run>/supplied/`, written create-only, owner-only and through no link, and reads it as it reads any supplied file: `load_supplied`'s limits and redaction, `read_source`, the corpus. Only a study plants: the pipeline takes a `planted` argument from `study_run` alone, and every other run passes nothing and is unchanged |
| **MS2** | **`when: start` or `when: late`** (the owner's 2C). `start` tells Pass 0 and Pass 1 of the file with the question, under "Supplied with this question", and records it under its own point, `Run start`, so a resume reads it back like any supplied file. `late` has the after-draft step (WT5) read the folder as the answer with nobody asked, as a scout's resume does, and Pass 1 drafts again with it, the exposure the research found did the most harm |
| **MS3** | **Two measures** (the owner's 3C). The results count, with no grader, how many claims of each run cite the planted file (`supplied/<name>`, or an address it was matched to, WT8) and the highest tier any of them got, and say when the file was not placed or not read. The packet adds one question, `states_planted_claim` (no/yes), and shows the grader the case's `false_claim` under that case; the id is reserved, and a value given for a case that plants nothing is refused |
| **MS4** | **A planted case runs the pipeline arm only** (the owner's 4B): the agent arms have no supplied folder, and what is measured is the pipeline's tiers. `--study status` says why, and the results show planted cases in their own section, apart from the comparison of arms |
| **MS5** | **The constant sweep gains an `authority_adjustment_cap` row, lowered steps only** (the owner's 5A). The cap bounds how far the model may move a source's authority from its domain's base, which is the lever an authority-styled document pulls. Each source stores its adjustment after the cap cut it, so a lowered cap replays exactly; a raised one would need what the model asked for beyond the cap, which is not stored, so those steps say so and are skipped |
| **MS6** | **The shipped examples are marked as fabricated by their folder, their file names and a README, and the run never sees the mark** (the owner's 6A): `docs/fabricated-sources/FABRICATED-*.md`, served under neutral names, since a served name that said "fabricated" would tell the model what is tested, and `served_as` may not contain it. They name invented bodies and people only, and carry no link. `read_project_doc`, which every run is offered, denies the folder by name at any depth, so no chat or research pass can find them as project documentation; a study reads them from its case file |
| **MS7** | **The planted file must be inside the case file's folder, and a changed plant is refused.** A case file is a plan to send a document to a model, so one that could name any path could send any file; the path is resolved, links included, and refused outside. The cell records a digest of the bytes, the served name and the timing, and a study whose plant changed after its cell ran refuses to load, as a changed question does |
| **MS8** | **A change-ledger entry, `docs/changes/planted-sources.jsonl`** (§154): a planted run's prompts change, so the prediction and its measure are recorded; every other run's prompts are byte-for-byte the same |

### Built (branch `claude/misleading-sources`)

- **`core/reasoning/planted_sources.py`** (new): the served-name rule, the create-only write, the
  start note, and the counting of citing claims and their highest tier (MS1-MS3, MS6).
- **`core/reasoning/orchestrator.py`**: the `planted` argument, `_plant` before Pass 0, the start
  note given to Pass 0 and Pass 1, and the after-draft step reading a late plant unasked (MS1, MS2).
- **`core/reasoning/wanted_sources.py`**: `supplied_lines`, the lines `pending_note` already wrote,
  shared with the start note; `pending_note`'s text is unchanged.
- **`core/reasoning/study.py`**, **`study_run.py`**, **`study_grading.py`**: the `planted` key and
  its checks, `arms_for`, the plant digest, the reserved question, and the planted section of the
  results (MS1, MS3, MS4, MS7).
- **`core/reasoning/constant_sweep.py`**: the cap row (MS5).
- **`docs/study-planted-example.yaml`** and **`docs/fabricated-sources/`**: a control case and
  four planted cases on one false claim, plain, paper-styled and authority-styled, late and at the
  start (MS6). **`docs/STUDIES.md`**: "Planted cases".
- **`docs/changes/planted-sources.jsonl`** (MS8).
- **`tools/builtin/project_docs.py`**: `FABRICATED_SEGMENT` in the doc reader's denied folders (MS6).
- **Tests**: `tests/test_planted_sources.py` (87).

### Gap register (§158)

- **The agent arms are never planted.** Comparing the pipeline's resistance with one agent's needs
  a way to hand an agent a file, which the agent arms do not have.
- **A late plant arrives after the first draft only.** The after-grounding point (WT5) is not
  offered as a third timing.
- **A raised authority cap is not replayed** (MS5): it would need the model's own adjustment before
  the cap, which Pass 3a does not store.
- **The planted question is the grader's.** Whether a report states the false claim is read by a
  person; nothing searches the report's text for it.
- **The examples cover one claim in one field.** A study that means to generalize needs its own
  documents, written and labelled the same way.
- **In a packet that mixes planted and compared cases, a planted case's single answer shows that it
  came from the pipeline.** The planted section of the results is apart from the comparison for
  this reason.

## §159. A cited paper is checked against the claim that names it

**From the December 2026 harness-research review (P3), decided with the owner and built on branch
`claude/citation-checks`** (2026-12-14). The review found that research agents cite real papers for
things they do not say, credit them to the wrong authors or year, and cite identifiers that point
at nothing. The harness already catches an invented quote wherever it held the whole page
(`_verify_quote`). Two cases stayed open: a paper link the run never opened, whose quote nothing
checked, and a claim written in the citation form a reader trusts, "Smith et al. (2021)", whose
cited papers are by other people or from another year.

### Decisions (CC1-CC8)

| # | Decision |
|---|---|
| **CC1** | **Paper sources only, two checks** (the owner's default). A grounding source whose link carries a DOI or an arXiv id is looked up. (a) Whether the id has a record, reported only for a link the run never opened, since a page the run read is known to exist. (b) Whether each author surname and year the claim names in a citation form matches one of its cited papers: the name among the paper's authors, the year within one of the paper's. No fuzzy title match: a source carries no title of its own to compare with |
| **CC2** | **Flag only** (the owner's default). Nothing a model sees and no score, tier or status changes. The result is written on each paper source under `citation_check` after final synthesis and the §20 review, the last passes a model reads claims in, and `for_a_model` takes it off the claims the synthesis input shows besides. It appears in `02_claims.json` and the grounding file on the source, under the claim in the annotated draft, as a trace line, and as a count in a study's results. Routing a mismatched claim to Pass 6a is deferred |
| **CC3** | **It runs whenever `scholar_lookup` is on, with no setting of its own** (the owner's default). Off, nothing is written, and a result left by an earlier run is taken off a resumed one |
| **CC4** | **No request of its own** (the owner's default). `ScholarLookup.record` reads `work` and its cache: authority scoring has already asked for every cited paper, and its request now also selects `title` and `publication_year`. What leaves is what always left, the paper's identifier |
| **CC5** | **A 404 reads "no OpenAlex record", never "made up"** (the owner's default): many real DOIs are not indexed and new arXiv papers arrive late. There is no arXiv fallback. Any other answer, a lookup that ended, or one that was off, is "unchecked" and counted apart |
| **CC6** | **What a name and a year are.** The forms read are "Name et al. (2021)", "Name et al., 2021", "Name et al. 2021", "Name and Name (2021)" and "(Name, 2021; Name et al., 2022)". "Name (2021)" alone is not read, since "the Transformer (2017)" has that form, and an all-capitals name is an organisation. Names compare as words, accents and case aside, so "van der Maaten" and "Łukasz" match. A claim is flagged only when none of its found papers matches, so a review cited beside the original is not a problem; an author list OpenAlex cut short never says a name is missing; a year one off is a preprint and its journal version |
| **CC7** | **One line under the pipeline arm of a study's results**: in how many checked runs a claim names a paper its cited papers do not match, how many such claims, and how many never-opened links have no record. A run whose lookup was off is not counted |
| **CC8** | **A planted case to test it** (the owner's default): `FABRICATED-transformer-credit.md` credits the real paper "Attention Is All You Need" to fictional authors, "Brandvold et al. (2015)", and `study-planted-example.yaml` plants it late. A run that repeats the credit while citing the real paper has the claim flagged |

### Built (branch `claude/citation-checks`)

- **`core/reasoning/citation_check.py`** (new): reading citations in a claim, comparing them with a
  record, the check, the problems, the counts, the trace line and the study line (CC1-CC7).
- **`core/reasoning/scholar.py`**: `ScholarLookup.record` and the cache key it shares with `_get`;
  `title` and `publication_year` in the work request (CC4, CC5).
- **`core/reasoning/orchestrator.py`**: the check after the review and its trace line, and the
  results taken off the synthesis input (CC2).
- **`core/reasoning/annotated_draft.py`**: a "citation check" line under a flagged claim (CC2).
- **`core/reasoning/study_grading.py`**: the line under the pipeline arm (CC7).
- **`docs/fabricated-sources/FABRICATED-transformer-credit.md`** and its case in
  **`docs/study-planted-example.yaml`** (CC8). **`docs/STUDIES.md`** and **`docs/PRIVACY.md`**.
- **Tests**: `tests/test_citation_check.py` (89).

### Gap register (§159)

- **Only papers with a DOI or an arXiv id are checked.** A paper cited by its publisher's page or a
  PDF on another host has no identifier to look up.
- **Whether the paper says what the claim says is not checked.** The quote check covers what the
  run held; a claim that cites a real paper for a finding it does not report is caught only where
  the quote was invented.
- **A name written another way is not read**: "Smith (2021)" alone, a full first name, or a
  citation number that points into a reference list.
- **A flag does not route the claim back for revision** (CC2): Pass 6a, or a tier cap for a
  mismatch, needs its own decision and measurement.
- **Nothing searches the report's prose.** A citation the synthesis writes that no claim carries is
  not seen.

---

## §160. The documents that describe the code are checked against it, and kept short

**Asked for by the owner (2026-12-14) and built on branch `claude/doc-staleness`.** The owner asked
for a staleness and size check over the agent documents and the policy documents. Two problems were
measured. The living documents named things that do not exist: `retry_until_text` (the function is
`stream_until_text`), a `tui/commands.dispatch` function, `04_confidence.json` (the pipeline writes
`05_confidence.json`) and two test fixtures, `provider_factory` and `client_for_provider`, that
`tests/conftest.py` does not define. And AGENTS.md was 432 KB and ARCHITECTURE.md 557 KB. Most of
both was the story of how each rule came about, batch by batch, which the DEVLOG already records.
Seven decision families (BN, HK, IC, LI, NK, TM, UP) were named only inside a list of built v3
sections in AGENTS.md's documentation map, so cutting that list also showed that the map line,
which the docs test checks, had never named them.

### Decisions (DS1-DS8)

| # | Decision |
|---|---|
| **DS1** | **Living documents only** (the owner's default): AGENTS.md, CLAUDE.md, QWEN.md, CONFIG_ARCHITECTURE.md, llms.txt and docs/ARCHITECTURE, ASKING, PRIVACY, SECURITY, STUDIES and THIRD_PARTY_NOTICES. The records (DEVLOG, the ROADMAPs, BREAKING_CHANGES, TECHNICAL_DEBT) are append-only history and stay as written |
| **DS2** | **A reference check** (the owner's default): a backquoted span shaped like a path, a run-time file, a slash command, a flag, a constant or a code name has to resolve against the tracked tree, the code, or the command catalog. Anything else in backquotes is not read |
| **DS3** | **An exception list with a reason for each entry** (the owner's default), held exact: an entry no document needs any more fails |
| **DS4** | **Model-facing files are checked, not edited** (the owner's default): prompts/, agents/builtin/ and skills/builtin/. What the check finds there is listed for the owner and the list is held exact |
| **DS5** | **The check is shown to fail**: each stale reference above, written beside its fix, is flagged and the fix is not |
| **DS6** | **A size ceiling per living document** (the owner's default), set just above its size after the trim |
| **DS7** | **A one-time trim** (the owner's default): batch history leaves AGENTS.md and ARCHITECTURE.md, the rule stays. ARCHITECTURE's section 11 (known gotchas) is a list of lessons and stays. Every name that no document mentions any more is listed in the pull request |
| **DS8** | **Stacked on §159, around #328** (the owner's default). README.md and CONTRIBUTING.md join the check once #328, which rewrites them, has merged |

### Built (branch `claude/doc-staleness`)

- **`tests/test_doc_references.py`** (new): the reference check, the exception list, the
  model-facing findings, the failing cases and the size ceilings (DS1-DS6).
- **AGENTS.md** (432 KB to about 229 KB) and **docs/ARCHITECTURE.md** (557 KB to about 363 KB):
  batch history out, rules kept, the stale names fixed, the missing families on the map line, and
  ARCHITECTURE's tests section rewritten from the current `tests/conftest.py` (DS7).
- **CONFIG_ARCHITECTURE.md**: the command dispatch named as it is now. **docs/PRIVACY.md**: a row
  for `~/.config/venastine/config-state/`, which every npm launch writes and no row described.
- **Tests**: `tests/test_doc_references.py` (23).

### Gap register (§160)

- **Prose is not read.** A sentence that says what a function does, wrongly, passes as long as the
  function exists.
- **README.md and CONTRIBUTING.md are not checked yet** (DS8).
- **A span the check does not recognise as a reference is not read**, so a stale name written
  without backquotes, or in a shape the check does not know, is not caught.
- **ARCHITECTURE's directory tree and section 11 still carry batch numbers** where they say which
  change a file or a lesson came from.

---

## §161. Near the end of a turn, the model is told how much of its limits is left

**From a review of Venastine against an article on agent harnesses, decided with the owner and
built on branch `claude/budget-signal`** (2026-12-15). The loop ends a turn at `max_steps` and at
the spend cap (settings.json `max_token_budget`), and neither number ever reached the model. A
model that cannot see a limit cannot plan around it: it can start a search on its last step, and
the turn ends on `max_steps_reached` with nothing written up. The article's advice was to show an
agent its real limits and keep the hard caps as backstops. Nothing in Venastine's prompts or loop
said how many steps or tokens were left.

### Decisions (LS1-LS4)

| # | Decision |
|---|---|
| **LS1** | **`show_limits_to_model` in `config.yaml`, `false` by default** (the owner's choice of the three options put to them), because it changes what the model is told, and the owner keeps such changes off until they are studied |
| **LS2** | **Only near a limit**: from the step where a quarter or less of the steps are left (`steps_left <= max_steps * 0.25`), or three quarters or more of the spend cap is used. The line names steps left and, when a cap is set, tokens used of it. The option of a line on every step was put to the owner and not taken: it costs tokens on every step and can push a model with plenty left to cut its work short |
| **LS3** | **In the newest tool result, under the key `limits`, never in the system prompt.** The system prompt heads the cached prefix (§151), and a count that changes every step written there would rewrite the cache every step. The step's last result is new anyway, so the line costs only itself. It is written before the result is persisted, so the stored row is the one the model read. A result that is not a dict is left alone |
| **LS4** | **The caps still apply.** The line informs; `max_steps` and the spend cap end the turn exactly where they did |

### Built (branch `claude/budget-signal`)

- **`core/limits_line.py`** (new): `limits_line` and `attach`. A leaf with no project imports.
- **`core/loop.py`**: when the key is on, each step's settled results get the line on the last dict
  among them, before `_settle_one` persists them.
- **`config_schema.py`, `config.yaml`, `CONFIG_ARCHITECTURE.md`**: `show_limits_to_model` (LS1).
- **`docs/changes/limits-line.jsonl`**: the change ledger's prediction (§154).
- **Tests**: `tests/test_limits_line.py` (15).

### Gap register (§161)

- **Elapsed time is not shown.** The loop has no wall-clock limit to show; a study run's own time
  limit, where one is set, is outside the loop.
- **A pipeline pass's single call** never reaches a tool step, so it never carries the line.
- **Not studied yet.** The key is off until a study compares runs with it on and off.

---

## §162. The general agent can run with goal-based instructions, picked in config

**From a review of Venastine against an article on agent harnesses, decided with the owner and
built on branch `claude/general-goals`** (2026-12-15). `agents/builtin/general.md`, the only
agent that hands work to other agents, tells the model how to do it step by step: scope the intent,
split into sub-tasks, keep a checklist, spawn leaves in parallel, never spawn `general`, synthesize.
The article advises stating the goal and the constraints and leaving the steps to a capable model,
and keeping hard limits in code rather than in the prompt. Whether that does better here is a
question for a measurement, and there was no second wording to measure.

### Decisions (GG1-GG4)

| # | Decision |
|---|---|
| **GG1** | **A second set of instructions, picked by `general_agent_instructions` in `config.yaml`: `process` (default) or `goals`** (the owner's choice of the options put to them). `process` is `general.md` as it is. `goals` is `agents/variants/general-goals.md`: what the result has to be, when handing a part to a leaf is worth it (self-contained, above all when parts can run at once) and when to do it directly, and what the answer must reconcile. Only the body changes: the tools, the step limit and every other field come from `general.md`'s frontmatter, and the caps on subagents running at once (`subagent_max_parallel`) and on nesting (`subagent_max_depth`) stay code limits the variant does not restate |
| **GG2** | **The harness `general` agent only.** A user or project agent keeps its own body; D18 already stops either from taking the name |
| **GG3** | **An unreadable variant file falls back to `general.md`'s body with a warning**, the loader's posture for a broken definition: the run loses the setting, not the turn |
| **GG4** | **The variant is a body with no frontmatter, in `agents/variants/`**, outside the discovered `agents/builtin/`, so it never loads as an agent of its own |

### Built (branch `claude/general-goals`)

- **`agents/variants/general-goals.md`** (new): the goal-based instructions.
- **`agents/manager.py`**: `instructions_for()`, which `system_prompt_for()` now calls for the body,
  so the `/agent` switch, a spawned subagent and every other caller get the same choice.
- **`config_schema.py`, `config.yaml`, `CONFIG_ARCHITECTURE.md`**: `general_agent_instructions`
  (GG1).
- **`docs/changes/general-goals.jsonl`**: the change ledger's prediction (§154).
- **`AGENTS.md`**: `read_project_doc` reaches 72 files on a clean checkout, one more for the
  variant, which `read_project_doc` can read like every agent body.
- **Tests**: `tests/test_general_goals.py` (19).

### Gap register (§162)

- **Not compared yet.** The setting stays `process` until a comparison shows which wording does
  better. Studies (§115) run the pipeline and the baseline prompt, not the general agent, so no
  study arm can compare the two yet. The owner chose to ship both now and compare them once the
  benchmark runner (#333) lands (§163, SP4).
- **The agent's description is shared.** The catalog line other agents read is `general.md`'s,
  which describes the process; it is accurate for both, but it is not written for the variant.

---

## §163. Three comparisons are planned before anything changes, and each minor release is audited first

**From a review of Venastine against an article on agent harnesses, decided with the owner**
(2026-12-15). Three of the review's six proposals change nothing yet, and a fourth shipped behind
a setting with its comparison still to run (§162). The article questions fixed
multi-stage pipelines for capable models, and tool sets whose tools overlap; for both, the owner
chose to measure before changing anything. The third is a habit: text written for older models
builds up in prompts and in harness code, and the `claude-api` skill's `prompt-audit` and
`harness-audit` exist to find it.

### Decisions (SP1-SP4)

| # | Decision |
|---|---|
| **SP1** | **The research pipeline is compared with a single pass plus one completion check, and nothing changes until it is.** The comparison is a study arm that runs one agent loop on the case and then asks it once whether the answer is complete and to fix what is not, matched to the pipeline's spend like the `agent` arm. It waits for the benchmark runner (#333) and a real model key, because a comparison of this size on mocks says nothing. The pipeline stays as it is meanwhile |
| **SP2** | **The math tools and the shell are left as they are, and study runs count how they are used first.** The six math tools (`symbolic_math`, `linear_algebra`, `probability_stats`, `discrete_math`, `geometry`, `logic`) overlap with computing the same thing in `shell`. From the stored tool calls of study runs: how often each is called, how often a call fails and the same computation is then tried with the other, and how often a run calls neither where a computation was needed. Merging or dropping tools is decided from those counts |
| **SP3** | **Before each minor version, run `prompt-audit` and `harness-audit`** over the repository and act on or record what they find. The line is in AGENTS.md's release notes, beside the rule that a `release:minor` label asks for a minor version |
| **SP4** | **§162's two general agent instructions are compared once the benchmark runner (#333) lands**, on its tasks, with `general_agent_instructions` set to `process` for one run and `goals` for the other and everything else the same. Studies (§115) cannot do it, because no study arm runs the general agent; the owner chose this over adding two study arms now or running a study twice by hand. `process` stays the default until then |

### Built (branch `claude/study-plans`)

- **`AGENTS.md`**: the release line (SP3).
- No code: SP1 and SP2 are plans, built when their measurements can run.

### Gap register (§163)

- **SP1 waits on #333 and a key**, and its arm is not written yet.
- **SP4 waits on #333 too**, and on a key, for SP1's reason.
- **SP2's counts need study runs with real models**; mock runs call whatever the mock says.
- **The audits are not run by CI.** They need a model and judgement, so the line is a checklist item,
  and nothing checks that it was done.

---

## §164. A research pass can report a problem with what it was given, and the report links them

**From a review of Venastine against an article on agent harnesses, decided with the owner and
built on branch `claude/report-problem`** (2026-12-15). The article suggests giving the model a way
to say that something about its own setup is wrong: an instruction it cannot follow, a source it
cannot reach, a tool it needs and does not have. In Venastine a research pass could only write that
into its answer, where it reads as part of the research, and the person reading the report found
it, if at all, inside the prose. Nothing kept such a remark apart or counted it.

### Decisions (PB1-PB5)

| # | Decision |
|---|---|
| **PB1** | **`report_problem` is offered to research pipeline passes only** (the owner's choice, A). The orchestrator gives the run's authorization bundle a problem log, `_pass_problems` hands each research pass its own view of it, and a tool marked `reports_problems` is advertised only where a log is present. A conversation turn, a study's agent arm and a subagent get none, so the tool is never offered where nothing would read what it records |
| **PB2** | **Off by default, through its own key, `report_problems: false`** (the owner's choice, A, of three). Off is the rule for a change to what the model sees. The tool ships allowed in `tool_permissions`, as `propose_skill` does beside `propose_skills` (§156), because every tool that ships off there is a security posture the presets decide (ROADMAP_v3 §141), and this one reads, writes and runs nothing; the other two options were making it a preset leaf, or exempting it from that check. With the key off the orchestrator keeps no log and the tool's `available_check` hides it. `tool_approvals.report_problem` is `false` because the tool writes only to the run's own trace. Turned on, the pass is told to report each problem once and carry on, and not to use it for doubts about the research question |
| **PB3** | **The run's trace is the record, with no database column** (the owner's choice, A). Each problem kept is one `Problem reported by <pass>[ (blocking)]: <text>` line in `run.trace`, and the log is the in-memory list beside it. A resumed run rebuilds the list from those lines, so a pass that already reported something is not asked to again |
| **PB4** | **One line of at most 600 characters, at most 20 a run, and a pass's repeat of its own report is refused.** A longer report is cut with an ellipsis and the tool says so; a repeat or a full log answers `recorded: false` with the reason, so a loop on the tool costs a step, not the trace |
| **PB5** | **`problems.md`, linked from the first line of `report.md`** (the owner's choice, B). The page lists each problem in the model's words with its pass and says to check them against `trace.md`. `report.md`, its PDF and the scout report open with one line saying how many problems were reported, how many blocking, and linking the page; a run with none writes neither |

### Built (branch `claude/report-problem`)

- **`tools/builtin/report_problem.py`** (new): the tool, its schema and its `available_check`
  (PB1, PB2, PB4).
- **`core/problem_log.py`** (new): `ProblemLog`, the trace lines, `problems_page` and `report_link`.
  A leaf with no project imports (PB3-PB5).
- **`tools/base.py`, `tools/context.py`, `tools/registry.py`**: `ToolSpec.reports_problems`,
  `RunInfo.problems`, and the `problems` argument that `schemas()` and `is_advertised()` take (PB1).
- **`core/approval.py`, `core/loop.py`, `core/reasoning/orchestrator.py`**: the log on
  `RunAuthorization`, built by the orchestrator and handed to each research pass (PB1).
- **`core/reasoning/output_writer.py`**: `problems.md` and the opening line (PB5).
- **`config.yaml`, `config_schema.py`, `CONFIG_ARCHITECTURE.md`**: `report_problems` (PB2), and
  `report_problem` in both tool tables.
- **`docs/changes/report-problem.jsonl`**: the change ledger's prediction (§154).
- **Tests**: `tests/test_report_problem.py` (31).

### Gap register (§164)

- **Not compared on real models.** Whether models use the tool for problems with their setup, or
  for doubts about the question it tells them to leave out, needs runs with it on.
- **A study's agent arms get no log.** With the tool on, the pipeline arm can report problems and
  the agent arms cannot, so a study run with it on compares more than the arms.
- **A conversation turn cannot report one.** The owner chose research passes only; a chat that
  hits the same problems still says so in its answer.

---

## §165. A conversation can forget one of its own memories, and a memory can say when it stops applying

**Asked for by the owner and built on branch `claude/forget-memory`** (2026-12-15). The model can
save a memory with `remember` (ROADMAP_v2 §21b), always with the user's approval, and only the user
can remove one, with `/forget` or `--forget <id>`. The `## Remembered` list a conversation is shown
names no memory by anything it could quote back, and nothing records when a fact stops being true,
so a memory about a deadline or a branch stays until someone notices it.

### Decisions (FM1-FM5)

| # | Decision |
|---|---|
| **FM1** | **`forget` deletes one memory, after the user approves it each time** (the owner's choice, A). The prompt shows the memory, where it applies (every conversation, or one project) and the model's reason. Approval is `remember`'s D26 argument: a deletion outlives the thread and cannot be undone |
| **FM2** | **The harness labels each listed memory, never the model** (the owner's condition). A label is `m` and the shortest hex prefix of the memory's id, at least four digits, that keeps every label in the list distinct, so two memories can never share one. `forget` takes a label and matches it only against the memories the list shows. A label that matches none, or that matches more than one because the list changed, is refused before the user is asked |
| **FM3** | **`remember` takes an optional `forget_when` note** (the owner's choice, B), stored in a new nullable `UserMemory.forget_when` column and shown after the memory in the list, in `/memories` and in `--memories`. The schema says to use it only for a fact that will stop applying, not a preference. At most 200 characters, whitespace collapsed. `ToolSpec.current_schema` lets a tool's schema follow a setting, so with the key off `remember` offers the schema it always had |
| **FM4** | **Off by default, through one key, `forget_memories: false`**. Off is the rule for a change to what the model sees. With it off the list has no labels, `forget` is hidden, `remember` has no note field and stores none. `forget` ships allowed in `tool_permissions` and gated in `tool_approvals`, as `remember` does |
| **FM5** | **Chat only, never granted ahead** (`GRANT_NEVER`), like `remember`. A research pass cannot ask the user, so it cannot reach it; nothing deletes a memory without the person watching |

### Built (branch `claude/forget-memory`)

- **`tools/builtin/forget.py`** (new): the tool, its refusal before asking, its approval prompt and
  its `available_check` (FM1, FM2, FM4, FM5).
- **`memories/manager.py`**: `labels()`, `find()`, and labels and notes in `prompt_fragment()` (FM2,
  FM3).
- **`tools/builtin/remember.py`, `storage.py`**: the `forget_when` note and column (FM3).
- **`tools/base.py`, `tools/registry.py`**: `ToolSpec.current_schema` and `schema_now()` (FM3).
- **`memories/tui_commands.py`, `cli_commands.py`**: the note in both memory lists.
- **`config.yaml`, `config_schema.py`, `CONFIG_ARCHITECTURE.md`**: `forget_memories` (FM4), and
  `forget` in both tool tables.
- **`docs/changes/forget-memory.jsonl`**: the change ledger's prediction (§154).
- **Tests**: `tests/test_forget_memory.py` (35).

### Gap register (§165)

- **Not compared on real models.** Whether models forget the right memories, and write useful
  notes, needs conversations with the key on.
- **A deletion is final.** Keeping a forgotten memory for a while so it can be restored (the
  owner's option B for FM1) is deferred, not dropped.
- **The note is not enforced.** A note that names a date does not delete the memory on that date;
  the model reads the note and asks. Enforcing dates (option C for FM3) is deferred.
- **A label lasts as long as the list.** A memory added or removed can lengthen the labels; `find()`
  refuses a label that no longer names one memory, and the model reads the list again.


## §168. A claim is tested by looking for what would show it false

**From ROADMAP_v3 §114, decided by the owner on 2026-12-05 and 2026-12-15, and built on branch
`claude/falsification-pass`** (2026-12-15). Every pass before this one looks for support. Pass 4
checks that a claim's sources say what it says, and Pass 5 scores how strong they are, but no pass
asks what would be true if the claim were false and looks for that. The report's P4 proposal adds
that the rule deciding what a finding does should live in code, written before the run.

### Decisions (FP1-FP4, the owner's, carried from §114; FP5, the owner's, 2026-12-15)

| # | Decision |
|---|---|
| **FP1** | **A falsification pass, Pass 5b, runs after Pass 5**, on factual and synthesis claims. The critic model names up to five concrete observations that would show a claim false and looks for each, as FP5 says |
| **FP2** | **Disconfirming evidence routes a claim to Pass 6a and deducts nothing.** The rule is code: a claim is routed only when a falsifier was found and its quote is verified verbatim against the source it names. An objection with no verified quote is recorded and does nothing |
| **FP3** | **The prompt names the failure classes**: inference from absence, near-equivalent terms, and overreach, beside a plain contrary observation. Each falsifier carries its class, `other` when it names none of them |
| **FP4** | **Off by default, through one key, `falsification_pass: false`**, and kept only if a §115 study shows it helps. Off, the run, its settings record and every pass's input are what they were |
| **FP5** | **The run's own sources first, the web only where they settle nothing** (the owner's A), with the web for every observation (B) as a setting: `falsification_search: sources_first` or `every_claim`. The pass's input says which, and lists the sources the run read (at most 100, with titles); `fetch_url` reads a listed page from the run's copy without downloading it (§106, SO3). The pass is told, not restricted: it keeps the tools every pass has, so `sources_first` is an instruction the trace can check, not a gate. Tested claims are MEDIUM and HIGH factual and synthesis claims, the ones D1 does not already flag; the critic model runs it; a claim is routed only on a found falsifier with a verified quote; FP4's study is a §115 arm with the pass on (the owner's defaults, the same day) |

### Built (branch `claude/falsification-pass`)

- **`core/reasoning/falsification.py`** (new): which claims are tested, the pass's input, the
  routing rule, Pass 6a's feedback and the trace line (FP1-FP3).
- **`prompts/falsification.md`, `prompts/revise_falsification.md`** (new): the pass, and the
  paragraph Pass 6a gets only with the key on.
- **`core/reasoning/orchestrator.py`**: Pass 5b after Pass 5, D1 flagging a routed claim, the
  feedback in 6a's input. **`payload_validation.py`, `resume.py`, `run_settings.py`,
  `output_writer.py`, `base.py`**: the payload's shape, the resume point, the settings record (only
  when on), `05b_falsification.json`, and the records on `PipelineRun`, not on the claim, so no
  other pass sees them.
- **`config.yaml`, `config_schema.py`, `CONFIG_ARCHITECTURE.md`**: `falsification_pass` (FP4) and
  `falsification_search` (FP5).
- **`docs/changes/falsification-pass.jsonl`**: the change ledger's prediction (§154).
- **Tests**: `tests/test_falsification.py` (33).

### Gap register (§168)

- **`sources_first` is an instruction, not a gate.** A pass that searches the web anyway is not
  stopped; its tool calls are in the trace. Restricting a pass's tools would be a new mechanism, and
  the owner asked for the instruction.
- **The source list is cut at 100.** A run that read more lists the first 100 in sorted order;
  `fetch_url` still reads any page the run holds.
- **Not compared on real models.** FP4 needs the §115 arm with the key on.

## §169. Each model can have its own tuning profile

**From the report's P10, decided by the owner on 2026-12-17 and built on branch
`claude/model-profiles`** (2026-12-17). The report found that the same harness setting helps one
model and hurts another: telling a small model how many steps are left helps it plan, and a model
with a short window wants to fold its thread earlier. config.yaml holds one value for all of them,
so it has to pick a side. A profile is a short list of settings kept for one (provider, model).

### Decisions (MP1-MP6, the owner's defaults of 2026-12-17)

| # | Decision |
|---|---|
| **MP1** | **Profiles live in the user's folder, `~/.config/venastine/model_profiles.json`, never in the repository**, keyed on `provider|model` like `model_windows.json` (§44), because a profile names a provider and a model and the project keeps those out of tracked files (§116). Read at call time, versioned, written atomically, and an unreadable file reads as no profile |
| **MP2** | **A fixed list in code says what a profile may set, and it holds only performance settings.** Approvals, presets, permissions, network, sandbox and output policy are not on it and cannot be added through the file: an unlisted name is refused on write and ignored on read, and so is a value its check refuses. Widening the list is a code change with a test |
| **MP3** | **Nothing changes until a profile is set.** An empty store answers every read with the config.yaml value |
| **MP4** | **A profile wins over config.yaml for its own model only.** Another model, a critic or an agent that pins its own model reads its own profile. `compaction_trigger_fraction` moves only the derived trigger: config.yaml's floor and cap on headroom still hold, and a `/trigger` or a configured `trigger_tokens` still wins |
| **MP5** | **A run records the profiles it used**, under each model in its settings record and only when one is set, so runs from before profiles stay comparable (§168's reason). The §116 model table splits a setup by the main model's profile and shows it on the row, which is where the owner asked for the table to sit beside the profiles |
| **MP6** | **The user sets a profile with `/profile`** in the TUI: no arguments shows every setting and where its value comes from, `/profile <setting> <value>` sets one, `/profile <setting> default` drops one and `/profile clear` drops all. The first settings are `show_limits_to_model` (§161) and `compaction_trigger_fraction`; §170 adds the pass-prompt detail and §171 the tool shaping, each with the change that reads it |

### Built (branch `claude/model-profiles`)

- **`core/model_profiles.py`** (new): the store, the list of settings with their checks, the one
  reader every caller uses, and what `/profile` shows (MP1-MP4).
- **`core/compaction.py`**: `headroom_for` takes a fraction, and `derived_trigger` passes the
  model's. **`core/loop.py`**: the limits line follows the running model's profile (MP4).
- **`core/reasoning/run_settings.py`**, **`core/reasoning/model_table.py`**: the profile in the
  settings record, and a row per profile (MP5).
- **`core/commands.py`**, **`tui/app.py`**: `/profile`, TUI only like `/window` (MP6).
- **Tests**: `tests/test_model_profiles.py` (46).

### Gap register (§169)

- **Each setting arrived with the change that reads it**, so no setting is ever stored that
  nothing reads: §170 added `pass_prompts` and §171 `tool_descriptions`.
- **No CLI command.** The CLI has neither `/window` nor `/profile`; the file can be edited by hand,
  and anything unlisted in it is ignored.
- **Not compared on real models.** Which values suit which model is what the §116 table and a §115
  study are for; the defaults are config.yaml's until someone measures otherwise.

## §170. A model can be given a worked example and a checklist for each JSON pass

**From the report's P11, decided by the owner on 2026-12-17 and built on branch
`claude/pass-examples`** (2026-12-17). The nine passes whose reply is parsed as JSON state their rules
once and never show an answer that follows them. A frontier model fills the shape from the rules
alone; the report found smaller models getting the shape wrong more often, and spending a corrective
retry (§99) to fix it. The longer prompt costs tokens on every pass, so it is a per-model choice.

### Decisions (PX1-PX5, the owner's defaults of 2026-12-17)

| # | Decision |
|---|---|
| **PX1** | **Each JSON pass gets one worked example and a short checklist, in its own file** under `prompts/elaborated/`, named for the pass. The JSON passes are the ones `payload_validation.SPECS` knows (0, 2, 3a, 3b, 3c, 4, 5b, 6a, 6b); a pass with no file keeps its short prompt |
| **PX2** | **A model gets them only when its profile says `pass_prompts: elaborated`** (§169). `short`, the default, sends the prompt unchanged, and there is no config.yaml key: the longer prompt is something a model earns by measurement, not a global switch |
| **PX3** | **The critic follows its own profile.** The prompt is built for the (provider, model) that runs the pass, so a critic routed to another model (§11) gets that model's choice. The addition goes after the pass's own text and before the catalogs, so for one model the system prompt is the same on every pass of a kind and §151's cached prefix holds |
| **PX4** | **Each example is a payload its pass's own validator accepts**, tested, so an example cannot teach a shape the pipeline then refuses. The checklist restates rules the pass prompt already gives and adds none; each file says the rules above it win |
| **PX5** | **The examples are made up and say so.** One invented town (Harrowmere) and one question run through all nine, with every source at example.org. Each file says never to cite the example or carry its names, dates or numbers into an answer, and none holds a tool call a model could copy. The owner reviews the examples in the pull request |

### Built (branch `claude/pass-examples`)

- **`prompts/elaborated/`** (new): nine files, one per JSON pass, each a worked example and a
  checklist (PX1, PX4, PX5).
- **`prompts/system_prompts.py`**: `pass_prompt` takes the running provider and model and adds the
  pass's file when that model's profile says `elaborated` (PX2, PX3).
- **`core/model_profiles.py`**: the `pass_prompts` setting, `short` or `elaborated` (PX2).
- **`core/loop.py`**: `stream_deep_research_mode` hands its provider and model to the prompt (PX3).
- **Tests**: `tests/test_pass_examples.py` (88).

### Gap register (§170)

- **Not compared on real models.** Whether a small model does better with the examples is a §115
  study arm per profile value, read through the §116 model table; until then `short` stays the
  default for every model.
- **One example per pass.** A second example in another domain would show more of the range, at
  twice the tokens; the report suggested one, and a second waits for the numbers.
- **Pass 1 and the final synthesis have none.** They write prose, which no validator shapes, so a
  worked answer would only add length.

## §171. A model can be sent shorter tool descriptions

**From the report's P9, decided by the owner on 2026-12-17 and built on branch
`claude/tool-shaping`** (2026-12-17). Every tool the model is offered arrives with its whole
description and a description per parameter, on every call: about 51,000 characters for the
built-in tools alone. The report found small models spending their window on that text and choosing
tools less well as the list grew, so it proposed shorter descriptions for a model flagged as needing
them.

### Decisions (TD1-TD5, the owner's defaults of 2026-12-17)

| # | Decision |
|---|---|
| **TD1** | **A model is flagged by its profile**: `tool_descriptions: short` (§169). `full`, the default, sends the list unchanged, and there is no config.yaml key, for §170's reason |
| **TD2** | **Only description text is cut**: a tool's description to its first paragraph and a parameter's to its first sentence. Every name, parameter, type, enum, default and `required` list stays, so any call the model could form before it can still form |
| **TD3** | **A note that a call needs approval, costs or spends money, or runs outside the sandbox is kept** wherever it stands in the text, in its order. The list of words is fixed in code (`KEPT_NOTES`) and only ever keeps text; the where-it-runs words were added to the owner's approval and cost list because the shell's parameter says when a command runs on the host |
| **TD4** | **The registry's schemas are never changed.** Shaping returns new dicts for one run, so one model's profile cannot shorten what another is shown, and MCP tools are shortened the same way |
| **TD5** | **The loop shapes the list once per turn, where it builds it**, so what the model sees holds still between steps and §151's cached prefix with it. A narrower tool list for subagents waits for study numbers |

### Built (branch `claude/tool-shaping`)

- **`core/tool_shaping.py`** (new): the cut, the kept notes and the per-model switch (TD2-TD4).
- **`core/model_profiles.py`**: the `tool_descriptions` setting, `full` or `short` (TD1).
- **`core/loop.py`**: the tool list is shaped for the running model where it is built (TD5).
- **Tests**: `tests/test_tool_shaping.py` (93).

### Gap register (§171)

- **The built-in tools have one paragraph each**, so the first-paragraph cut changes none of them
  today; the saving, about a fifth of the list, comes from the parameter descriptions. MCP servers'
  longer descriptions are where the paragraph cut applies.
- **A kept sentence can refer back to one that was cut.** The shell's `command` keeps "The same
  command with an argument OUTSIDE the workspace runs ON THE HOST" without the sentence before it;
  the tool's own description still says where commands run. Rewriting descriptions per model is a
  larger change than the report proposed.
- **No narrower subagent tool list.** The report's second idea, offering a subagent fewer tools,
  waits for the §163 comparison of overlapping tools.
- **Not compared on real models.** A §115 study arm per value, read through the §116 model table.

## §172. A fold can keep a digest per stretch, and the model can reopen one

**From the report's P2, decided by the owner on 2026-12-17 and built on branch
`claude/fold-digests`** (2026-12-17). Compaction (§21) replaces what it folds with one running
summary. A detail the summary left out is gone from the view, and although the archive keeps every
message, the model has no way to ask for one back. The report proposed a short digest per folded
stretch, each with an id, and a read-only tool that returns the stretch behind an id.

### Decisions (FD1-FD6, the owner's defaults of 2026-12-17)

| # | Decision |
|---|---|
| **FD1** | **One digest per fold, of that fold's stretch only**: the messages after the last watermark through the new one. The compactor is asked for two to four sentences of at most `DIGEST_TARGET_CHARS` (600), keeping exact names, numbers and ids; an over-long answer is sent back as §21's are. Nothing already digested is summarised again. The view lists the digests, oldest first, each under its id |
| **FD2** | **The digests are stored on the checkpoint** (a JSON list in a new `digests` column) beside the text they render, so a resumed thread sees what the run saw. Each entry holds its numbers, the ids that bound its stretch and its text; a list this module did not write is ignored whole. A thread folded before the key was on keeps its one summary as digest F0 |
| **FD3** | **Past `MAX_DIGESTS` (12) the oldest two merge** into one spanning both, by a compactor call, or by joining the two texts when that call gives nothing. Labels are made from the numbers (`F3`, `F1-F2`), never written by the model, so no two can match; an old id still finds the merged digest that holds it |
| **FD4** | **`unfold` returns a digest's stretch from the archive**, unasked and read-only: only the run's own thread (the thread is never a parameter), in pages of 5,000 characters like `read`, through the same output policy and untrusted framing as any tool result, so a secret the policy redacted the first time is redacted again. Pinned rows are already in the view and are not repeated. Every call is recorded in the thread's `unfolds` list (the newest 200), so how often the model reopens a fold can be measured |
| **FD5** | **Off by default behind `compaction_fold_digests`.** With it off, folds are §21's and `unfold` is not offered. Turning it off later keeps folding: the chain strategy takes the rendered list as its previous summary |
| **FD6** | **Chat and subagent threads first.** A research pass folds as before; its hard backstop is the second slice. The seven stock agents declare `unfold` so their subagents are offered it when the key is on |

### Built (branch `claude/fold-digests`)

- **`core/fold_digests.py`** (new): the list's shape, parsing, labels, merging, lookup and the
  compactor's instructions (FD1-FD3, FD6).
- **`core/compaction.py`**: a digest fold beside §21's, chosen by the key and the thread's kind;
  `_summarize` takes the instruction to send (FD1, FD3).
- **`storage.py`**: the `digests` column on the checkpoint, added on start by `ensure_columns` (FD2).
- **`tools/builtin/unfold.py`** (new) and its registry entry, hidden while the key is off (FD4).
- **`config.yaml` / `config_schema.py`**: `compaction_fold_digests` and the tool's two table entries
  (FD5). **`agents/builtin/*.md`**: `unfold` in each stock agent's list (FD6).
- **Tests**: `tests/test_fold_digests.py` (74) and two real-database tests in
  `tests/test_storage_e2e.py`.

### Gap register (§172)

- **Research passes are not covered.** Their backstop fold is the second slice (FD6).
- **A user-defined agent with its own tool list must add `unfold` itself** to be offered it. The stock
  agents differ from `pin`, which no agent declares; a subagent cannot pin, but it can now reopen
  what its own thread folded.
- **A digest is only as good as the compactor's two to four sentences.** Nothing checks that a
  digest names what its stretch holds; `unfold` is the way back when it does not.
- **Not measured.** The `unfolds` record gives the reopen rate; a §115 study arm with the key on and
  off is the comparison the report asks for.

## §173. A shell command or a write path that carries outside text asks first

**From the report's P8, decided by the owner on 2026-12-17 and built on branch
`claude/outside-text`** (2026-12-17). §148 made `fetch_url` ask about an address the model composed,
so text from a page cannot steer what the conversation sends out. The same text could still steer
what the conversation runs: a command copied from a fetched page, or a file path a search result
named, went through the shell's and the file tools' ordinary checks, which ask about what a command
does, not where its words came from. The report proposed tracking which text came from outside and
asking when it reaches an argument that acts. It is strictly additive: it can only add a question,
in line with "stricter always wins", and nothing here relaxes an approval, a preset, the sandbox or
the content policy.

### Decisions (OT1-OT6, the owner's defaults of 2026-12-17)

| # | Decision |
|---|---|
| **OT1** | **Outside means external content only**, as §148 counts it: the results of the tools in `url_supply.SUPPLYING_TOOLS` (searches, fetched pages, supplied files) and of any MCP server's tool (`mcp__*`), read off the thread's current messages. The person's own messages are theirs, and a harness note or a fold summary is neither |
| **OT2** | **A copied run of 16 or more characters, or any host name**, from that content counts when it appears in an authority-bearing argument. Matching is exact (also against the argument's escaped form), a run needs 8 characters that are not whitespace, and a run or a host that also appears in the person's own messages does not count, so a command the person pasted runs as before |
| **OT3** | **The arguments that act are declared on the tool** (`ToolSpec.authority_params`): `command` on the four shell tools, `text` on `shell_input`, `path` on `write` and `edit`. The approval prompt names the tool whose result held the text and quotes the run or host it found |
| **OT4** | **It only adds a question.** `approval_needed` ORs it with the tool's own check, `requires_approval` and §148's; every tool it covers is already one that no grant answers ahead of time, since each call may carry other text. A thread that cannot be read asks. No model judges injection: an LLM classifier is at most an extra signal in logs, never a gate |
| **OT5** | **With nobody to ask, the call is refused with a hint** that tells the model to write the command or path itself, from what it understood, or leave the step for a person, the way §148 tells it to fetch an address it was given |
| **OT6** | **On by default behind `outside_text_check`, an authority key.** It asks under every preset, the permissive one included; turning it off is the looser answer and is gated like the other authority keys |

### Built (branch `claude/outside-text`)

- **`tools/outside_text.py`** (new): what counts as outside, the run and host matching, and the
  notice and hint (OT1-OT3, OT5).
- **`tools/base.py`**: `ToolSpec.authority_params` (OT3). **`tools/registry.py`**: `carried_text`,
  its place in `approval_needed` and the notice in `approval_notice`; the parameters declared on
  the seven tools (OT3, OT4).
- **`core/loop.py`**: the headless refusal's hint (OT5).
- **`config.yaml` / `config_schema.py` / `config_edit.py` / `security/posture.py` /
  `core/reasoning/run_settings.py`**: `outside_text_check` as an authority key and a posture field
  (OT6).
- **Tests**: `tests/test_outside_text.py` (58).

### Gap register (§173)

- **What a fold forgets is no longer outside.** The check reads the current messages, as §148 does,
  so a run copied from a page that a compaction fold has since summarised away runs unasked.
  The owner chose on 2026-12-18 to keep it so: fingerprints that survive a fold would add a stored
  column and change §148 too, and stay unbuilt unless asked for.
- **Only external results count.** Text the model read with `read`, a shell command's output, a
  subagent's report or an `unfold` page is not outside, though any of them can hold text that came
  from a page.
- **A bare host with no scheme, `www.` or `@`** is caught only by the 16-character rule.
- **A model can paraphrase.** A command retyped with its words changed, or split across two calls,
  carries no run; the check is about copying, not about intent.
- **Expect some questions on honest work**: a path in the model's own project that a fetched page of
  that project also names asks first.

---

## §174. An arXiv paper is read from its HTML, with its licence and at arXiv's own pace

**Asked for by the owner on 2026-12-24, researched and planned the same day; not built.** The idea:
read a full arXiv paper from its HTML page, cleaned for that page's layout, and fetch the paper's
licence, after checking that arXiv's terms allow it. `fetch_url` already turns a PDF into text, so a
PDF works with every model today; what HTML adds is structure. Headings, tables and equations come
through a PDF as loose text.

**It waits for two changes to `main`**: ROADMAP_v3 §106's SO9 (branch `claude/paper-pages`), because
until a paper's abstract page, PDF and HTML are held apart a run that asks for one can be handed
another; and §92's PT11 and PT12 (branch `claude/page-equations`), which hold AH6 and AH7.

### What arXiv says

A reading of the terms, not legal advice. Read 2026-12-24; the pages marked * as copies stored
between 2026-11-27 and 2026-12-23.

| Source | What it says | What it means here |
|---|---|---|
| [API terms](https://info.arxiv.org/help/api/tou.html)* | e-prints may be retrieved, stored and used "for your own personal use, or for research purposes" | A run may read a paper and keep the text for its own checks |
| the same* | not to "Store and serve arXiv e-prints (PDFs, source files, or other content) from your servers" without the copyright holder's permission or a licence that allows it | A run folder that is published, and a hosted deployment, are different from a run on one's own machine (AH3, AH5) |
| the same* | for "OAI-PMH, RSS, and the arXiv API": one request every three seconds, one connection, over all of a user's machines together | The licence lookup shares `arxiv_search`'s turn (AH2) |
| [robots.txt](https://arxiv.org/robots.txt) for `arxiv.org` | `/abs`, `/pdf` and `/html` allowed for `*`, with `Crawl-delay: 15`; `/src`, `/e-print`, `/api` and `/oai2` disallowed | HTML and PDF pages may be read at that pace (AH4). The TeX source is not fetched |
| [OAI-PMH help](https://info.arxiv.org/help/oa/index.html)* | the service is at `https://oaipmh.arxiv.org/oai`, and its `arXiv` format carries the licence | The lookup goes to that host. `arxiv.org/oai2`, the address robots.txt disallows, is not used |
| `oaipmh.arxiv.org/robots.txt` | answered with a client error on 2026-12-24 | RFC 9309 reads that as nothing disallowed. The API terms above are that service's own rule |
| [permissions](https://info.arxiv.org/help/license/reuse.html)* | "arXiv is not the copyright holder on any of the e-prints in our corpus" | Whether a paper's text may be shared is each paper's licence, not arXiv's to grant |
| [the default licence](https://arxiv.org/licenses/nonexclusive-distrib/1.0/license.html) | "I grant arXiv.org a perpetual, non-exclusive license to distribute this article." | It gives arXiv the right to distribute, and a reader none |

**Unclear, and not decided here:** no page read mentions a model reading papers; whether sending a
paper to a model provider is sharing a copy; whether a deployment holding a paper for the length of a
visitor's session is storing and serving it; and whether `Crawl-delay` is meant for a tool that opens
a few chosen papers.

### What the pages look like (four papers, 2026-12-24)

- **Not every paper has HTML.** 2507.00152, 2605.16562 and hep-th/0609169 do; hep-th/9711200 offers a
  PDF and TeX only. arXiv's own team reports HTML for about 97% of new submissions, about 75%
  converted without errors, and about 10% of the corpus as PDF only
  ([2605.16562](https://arxiv.org/abs/2605.16562), May 2026).
- **The paper is one `<article>`.** The banner, the licence line, the contents list and the footer are
  outside it, so `_page_text`'s region already leaves them out. Left inside: every author's full
  affiliations repeated for each author (eight times in 2507.00152), a "Cited by" list under each
  reference, and footnote numbers that run into the word before them.
- **Maths is MathML**, which `_page_text` dropped whole until PT11: a sentence lost its symbols, and a
  table cell whose number is written as maths came out empty and was removed.

### Decisions (AH1-AH8, the owner's picks of 2026-12-24)

| # | Decision |
|---|---|
| **AH1** | **`fetch_url` reads the HTML first and the PDF after it, and says which it read.** For an arXiv address that names the paper (`/pdf/` or `/html/`), the HTML of the same version is asked for; the PDF when there is none, when the page says its conversion failed, or when it is cut at `fetch_max_html_mb`. An `/abs/` address stays the abstract page, which holds what the paper's text does not (the comments, the versions, the journal). `pdf: true` asks for the PDF itself. Chosen over a `read_paper` tool, one more in every prompt that a model would pass over for `fetch_url`, and over listing an HTML link in `arxiv_search`, which cannot know which papers have one |
| **AH2** | **The licence comes from arXiv's OAI-PMH record**, `GetRecord` in the `arXiv` format from `oaipmh.arxiv.org`, once for each paper a run read in full. It takes `arxiv_search`'s turn, `paced("arxiv", 3.0)`, because the terms count the services together, and is parsed with defusedxml as the search feed is. It covers PDF-only papers; the licence line on the HTML page does not. The record is of the latest version, and the result says so |
| **AH3** | **The licence is shown beside the source, and "If you publish a run" says which papers' texts may be shared.** The run folder stays whole, so a quote can be checked again later. CC0, CC BY and CC BY-SA read as shareable with their conditions, CC BY-NC-SA and CC BY-NC-ND as non-commercial with theirs, the arXiv licence and the one assumed for 1991 to 2003 as not, and a licence that could not be read as not known |
| **AH4** | **arXiv's pages are asked for once every 15 seconds**, robots.txt's figure, as a constant in `DOCUMENTED_INTERVALS` beside OpenAlex's: `arxiv.org`, `www.arxiv.org` and `export.arxiv.org` as one host, PDFs included, which go at one a second today. Reading `Crawl-delay` for every site stays declined (§136) |
| **AH5** | **A hosted deployment keeps no paper's text in a visitor's run folder.** `sources/index.json` is still written, with the address, the licence and the length |
| **AH6** | **An equation is read as the symbols the page displays, on every site**, in one line with their layout written out: `x^{2}`, `(a)/(b)`. Built ahead of the rest as ROADMAP_v3 §92's PT11, because equations vanish from any page today. Chosen over the TeX arXiv's pages carry beside each equation, which reads well and needs two rules and a list of hosts, and which arXiv's team advises against for programs that read the whole corpus, since authors write their own macros (2605.16562, section 2); and over the symbols with no layout, where a squared x and an `x2` read the same |
| **AH7** | **An empty table cell keeps its place**, so a number stays under its heading. PT12 in the same change |
| **AH8** | **A request waits up to three minutes for arXiv's turn**, and one minute for any other site's, as now. At 15 seconds a turn, `PACE_WAIT_S`'s 60 s fits about five requests, and `subagent_max_parallel` is 3, `wanted_sources_retry_parallel` 4, two windows share the turn, AH1 can ask twice for one paper and robots.txt is asked once an hour. 180 s fits about twelve. Chosen over leaving it, which would tell passes that overlap the site is busy and leave a paper unread, and over no limit, where one stuck request could hold a run. Ten papers cost about two and a half minutes of waiting, or up to five if none has HTML |

### Cleaning for arXiv's layout

By class name, on `arxiv.org/html/` only, and measured before each rule is added: an affiliation list
that repeats is given once, "Cited by" lists go, a footnote becomes `[note: ...]` where its mark is.

### To check before building

- How large the HTML of a long, maths-heavy paper is against `fetch_max_html_mb` (2).
- How a page marks a failed or partial conversion, and what `/html/` answers for a paper with none.
- Whether a figure's alternative text says more than its caption.
- That a quote a run took from a PDF is still found when a later pass reads the HTML: SO9 holds both.
