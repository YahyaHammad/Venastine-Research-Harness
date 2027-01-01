# Systematic cleanup of redundant, unreachable, and overengineered code

2026-12-25

**Decided:** Audited every subsystem in the harness (extensions/hosted/MCP/scripts, tools and builtin tools, research pipeline and prompts, core, root/security/safety modules, and the TUI/stylesheet) and removed verified dead/test-only code, consolidated duplicated logic, and simplified overengineered implementations while keeping runtime behavior unchanged.

- **Preserve every pinned contract and test count.** Kept all private symbols referenced in `AGENTS.md`, `tests/BREAKING_CHANGES.md`, and `tests/test_docs_consistency.py` (such as `_blocking_modal`, `_emit`, `_kill_container`, `_mcp_input_leaf`, `_plain_cut`, `_tint`, the 13 `on_mount` held-widget assignments, and `compaction._summarize`'s `authorization` contract from `#228`). Adapted tests to exercise production surfaces instead of deleting tests, keeping the suite at 15,433 tests.
- **Deduplicate across real shared seams only.** Shared `config_schema.validate_text`, `security.secrets.twin_name`, `json_store._require_regular_fd`, `storage._decode_json_dict`, `security.protected_paths.{_matching_segment,bounded_readonly_mounts}`, `safety.policy_enforcement._check_input_text`, `tui.widgets._styles_for`, `tui.screens.{_ListPicker,_NewItemPicker,_run_row_parts}`, `tui.app.{_held_widget,_activate_view,_ask_modal,_reset_thread_state}`, and consolidated 24 duplicate modal centering rules in `tui/app.tcss`.
- **Leave behavioral bugs untouched in a behavior-preserving cleanup PR.** Recorded them below instead of silently shifting behavior under a refactor diff.

**Rejected:**

- **Merging `/secrets` and `/ssh` passphrase-unlock flows in `tui/app.py`.** Each flow has distinct user-facing copy, empty-input messages, error callbacks (`say`/`err` with `StoreUnreadable` + `recovery_hint()` vs. inline form `#ssh-error` via `refused(...)`), so parameterizing both into one helper would add indirection without reducing code or complexity.
- **Deleting `Transcript._emit`, `markdown.{display_len,safe_commit_limit}`, or `compaction._summarize`'s `authorization` parameter.** All are pinned contracts (`AGENTS.md`, `tests/BREAKING_CHANGES.md`, `#228` attended-compaction advertisement).
- **Splitting `ModalScreen` base classes in `tui/screens.py` or collapsing concrete modal CSS rules onto `ModalScreen`.** Plain mixins keep `tests/test_tui.py`'s modal table and concrete-screen `BINDINGS` invariant intact, and concrete TCSS selectors preserve exact specificity.
- **Dropping tests whose only target was a removed test-only helper.** Every test was adapted to check the production state/API instead so coverage and documented counts stay honest.

**Found on the way:** Two real behavioral bugs were noticed and intentionally left unchanged here so this pull request stays strictly behavior-preserving:

- `core/reasoning/confidence_scoring.py` (`score_claim`): in ensemble mode, line 304 reassigns `reported` to the ensemble consistency ratio, shadowing `reported = finite_number(claim.critic_severity)` from line 284; line 420 then reads `reported` to populate `breakdown["out_of_range_critic_severity"]`.
- `security/sandbox.py` (`start_interactive`): line 4763 calls `os.makedirs(workspace_dir, exist_ok=True)` before checking `route != ROUTE_CONTAINER` at line 4765, creating the directory even when raising `SandboxUnavailable`.
