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
