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
