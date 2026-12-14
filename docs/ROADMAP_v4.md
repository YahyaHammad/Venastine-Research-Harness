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
| **SU5** | **`/skill usage` in both shells** (the owner's choice) shows, per skill, the model's loads, the person's activations, the last use and how many threads. It names skills no line mentions and learned skills (project tier, under `learned/`) unused for 30 days, **as suggestions only** (the owner's choice): nothing is removed or hidden |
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
