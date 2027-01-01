# Consolidate #510, #558, and #559: full multi-select options, stopped replies, and second model

2027-01-01

**Decided:**

- **Merge #558 (by YahyaHammad, for #514 part 1), #559 (by YahyaHammad, stacked on #558, for #514 part 2), and #510 (by jay23606, for #508) with `--no-ff` merge commits,** so every original commit stays intact and GitHub marks the merged PRs when this lands with a merge commit, while updating the documented test count once for all of them (17,546 -> 17,727).
- **Stopped replies (#558, ROADMAP_v4 §179) and second model (#559, ROADMAP_v4 §180):** both branches are green across every CI job (`pytest`, `docs-consistency`, `ruff`, `bandit`, `integration`, `live-ssh`, `windows-subset`, `py313-info`, `py314-info`, `CodeQL`) and merge cleanly onto `main` in stack order.
- **Full highlighted multi-select option in `QuestionScreen` (#510, for #508):** jay23606 addressed all three review findings from `consolidate-463-466-509-511.md` (single sequence count via a separate `Shown()` for `#question-detail`, 3-row `#question-detail`, and `render_line(y)` screen-row assertions with a 100-character path option) and marked the PR ready for review with all CI checks passing.
- **Follow-up fix for 80×24 overflow in `QuestionScreen` + devlog sync:** review of #510 measured that with `allow_text=True`, a 2-line question, 4+ options, and a 100-character option wrapping to 3 rows, `#question-list` (`max-height: 6`) plus `#question-detail` (`max-height: 3; margin-bottom: 1`) totaled 10 rows against `#question-dialog`'s 7-row options budget (`18 - 1 title - 4 body - 3 input - 3 buttons`), pushing `Answer` and `Discuss instead` below `dialog.content_region` (`'Answer' ON SCREEN: False`). Bounding `#question-list` to `max-height: 4` (2 visible options plus borders, scrollable) and removing `#question-detail`'s bottom margin matches `#question-options`'s exact 7-row budget (`4 + 3 = 7`), keeping both the full 3-line option and the decision buttons on screen at 80×24. Strengthened `question-multi-long` in `tests/test_tui.py` to exercise that exact case, and synced `docs/devlog/jay23606/question-long-options.md` to say "two- to three-line `Static`".

**Rejected:**

- **Including #513 (by Anand0295, for #508):**
  1. Duplicate PR for #508, opened after #510 was already opened and reviewed (without claiming #508 in comments).
  2. Fails #508's primary requirement ("shows each one whole, up to 100 characters"): `#question-detail-box` is a `ScrollBox` capped at `max-height: 2`, so the 100-character path option (`"Keep the existing configuration in ~/.config/venastine/settings.json and merge new keys alongside it"`) wraps to 3 rows inside a 2-row viewport and clips `"alongside it"` off the visible screen (measured via `app.screen._compositor.render_strips`: `'alongsideit' ON ACTUAL SCREEN: False`). Its test passed only because it read `detail.render_line(y)` over `detail.size.height` (all 3 virtual lines of the inner `Static`) rather than the clipped viewport, and ran at 80×30.
  3. Shrinks `#question-list` to `max-height: 3`, leaving `content_region.height == 1` (only a single option visible at a time inside the list border).
  4. Missing devlog entry under `docs/devlog/Anand0295/`.
- **Including #515 (by vivekaashyap, for #499):**
  1. `tui/app.py` does not parse — `IndentationError` at two sites (`TranscriptLogHandler.emit()` line 294 has `return` at column 8 instead of 12; `VenastineApp.on_worker_state_changed()` line 6040 indents `logger.error(` to column 20 instead of 12), causing all 8 CI test/lint/bandit jobs to fail.
  2. All four new tests in `tests/test_tui.py` crash with `AttributeError: 'tuple' object has no attribute 'plain'` because `app._transcript._entries` holds `(role, text)` tuples, not Rich `Text` objects.
  3. Even after unpacking `(role, text)`, all four assertions check exact list membership (`"[error] Worker '<name>' failed: boom" [not] in [...]`), whereas `TranscriptLogHandler.emit()` appends ` (ValueError: boom)`. As written, the three suppression tests pass vacuously without the fix and the `doctor` control test fails even with the fix.
  4. None of the tests checks that the error notification (`self.notify`) still shows, which #499 lists under "Done when".
- **Merging #510, #558, and #559 sequentially:** each changes the documented test counts verified by `tests/test_docs_consistency.py`, so merging them one by one would put the remaining PRs in conflict.

**Measured:**

- **#510 (before vs after follow-up CSS fix):** on `QuestionScreen` at 80×24 with a 2-line question, 4 options starting with the 100-character path option, and `allow_text=True`, before the fix `buttons` landed at `y=20..23` outside `dialog.content_region` (`y=3..21`, `'Answer' ON SCREEN: False`); after `#question-list { max-height: 4; }` + `#question-detail { margin-bottom: 0; }`, `buttons inside dialog: True`, `'alongsideit' ON SCREEN: True`, `'Answer' ON SCREEN: True`.
- **#513:** compositor render at 80×24 on the same 100-character path option confirms `qlist.content_region.height == 1`, `detail.size.height == 3` inside `detail-box.size.height == 2`, and `'alongsideit' ON ACTUAL SCREEN: False`.
- **#515:** `python3 -m py_compile tui/app.py` fails with `IndentationError` on line 294; `ruff check` reports 3 syntax errors; direct inspection confirms `app._transcript._entries` contains `('error', "[error] Worker 'doctor' failed: boom (ValueError: boom)")`.
