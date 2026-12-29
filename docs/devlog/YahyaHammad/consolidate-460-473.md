# Consolidate twelve clean contributor PRs by Anand0295 (#460–#462, #464–#465, #467–#473)

2026-12-29

**Decided:**

- **Merge the twelve clean branches from PRs #460–#474 with `--no-ff`** so every original commit and DCO sign-off stays unchanged and GitHub marks all twelve PRs as merged when this PR lands with a merge commit, while updating the documented test counts (17,456 → 17,480) and `tests/BREAKING_CHANGES.md` once for all of them:
  - `#460` (for `#406`): return `sympy.Integer(0)` for negative or non-integer `x` in discrete `distribution_pdf`.
  - `#461` (for `#405`): decide `logic` `equivalent` via SAT so >8-variable formulas work.
  - `#462` (for `#410`): report `settings.json` overrides independently of environment variables in `config_edit.explain()`.
  - `#464` (for `#408`): reject non-object `env`/`headers` in `mcp.json` as named `transport="unknown"` failures.
  - `#465` (for `#404`): advance `split_marker_end()`'s `rfind` upper bound so a page boundary after `[` never splits `[L<n>]`.
  - `#467` (for `#407`): prevent `diffs.wrap_source()` from breaking inside leading indentation when the first token exceeds `width`.
  - `#468` (for `#421`): unify slash-command whitespace and case parsing via `core.commands.parse_slash_command()` and canonicalize aliases in CLI waiting refusal.
  - `#469` (for `#414`): track `in_loop` in `resume.legacy_stage()` so pre-§98 runs that finished the 6a/6b loop and reached `Pass 6c` or `Merge` remain resumable.
  - `#470` (for `#418`): pass `is_na=not_applicable(state, case.id, arm)` into `study._cell_status()` so stale `not_applicable` cells show as `not run`.
  - `#471` (for `#389`): skip empty rows in MathML `mtable` and `maligngroup`/`malignmark` tags in `mtr`/`mlabeledtr` while preserving blank `<mtd></mtd>` cells.
  - `#472` (for `#426`): reject `verbatim()` delimiter lines and skip validated delimiters in `markdown.commit_span()` so streaming and `split_blocks` agree.
  - `#473` (for `#374`): add `--version` reading `config_update.package_version()`, ignore `"version"` beside `"help"` in `_alone()`, and list it in `_USED_BEFORE` and `README.md`.
- **Update `httpx2`'s row in `docs/THIRD_PARTY_NOTICES.md` from `BSD-3-Clause` to `BSD-3-Clause AND MIT`.** Verified directly against the installed `httpx2 2.18.4` wheel: its `License-Expression` is `BSD-3-Clause AND MIT` (`LICENSE.md` is BSD-3-Clause, while `httpx2/_sse.py` and `httpx2/websockets/__init__.py` carry MIT License headers), and `BSD-3-Clause AND MIT` still satisfies older `2.12.x`–`2.18.x` releases that declare `BSD-3-Clause` alone.

**Rejected:**

- **Including `#463` (for `#420`):** its `tests/test_client_translation.py` edit splits `test_tools_empty_returns_none()` in half, stranding `assert _tools_for_provider("ANTHROPIC", None) is None` inside `test_tools_google_flattens_type_arrays()`, and multi-type arrays carrying `"items"`/`"properties"` leave type-specific siblings outside the matching `anyOf` branch.
- **Including `#466` (for `#409`):** calling `find(name)` inside `config_edit.authority_key()` rebuilds `catalogue()` (disk read + YAML parse + ~166 `KeyRow`s) on every call, turning `tui/app.py`'s `_setup_reset` comprehension into $O(N^2)$ disk I/O on the UI thread and breaking pure schema lookups when `config.yaml` is absent (an O(1) `config_moves.new_names(name.lower())` lookup avoids both).
- **Including `#474` (for `#379`):** changing `arxiv_search`'s `TOOL_SCHEMA` fails `tests/test_shipped_run.py::test_a_default_run_is_what_was_recorded` (ROADMAP_v3 §115, ME4), which requires a change ledger entry backed by evidence or an explicit maintainer exception before merging.
- **Merging the twelve PRs one at a time:** each changes the documented test count, so merging sequentially would put every subsequent PR in conflict.
