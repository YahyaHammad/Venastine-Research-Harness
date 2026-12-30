# Join two contributor PRs: a fence after a streamed table, and hidden MathML cells (#490, #491)

2026-12-29

**Decided:**

- **Merge #490 (by ZhangBlossom, for #484) and #491 (by hunkyukang, for #483) with merge commits,** so both authors'
  commits stay as they are, with one test count for both (17,513 to 17,525).
- **A code fence ends a streamed table even with a pipe in its info string** (#490). `split_blocks` already asks about the
  fence first. `commit_span` asked about the row first, took the closing fence for an opener and held back the rest.
- **Hidden cells of a MathML table are dropped where the page is parsed** (#491). Later, a hidden cell and a blank one are
  both an empty string, and only the blank one has a column. Fractions and scripts keep a hidden part's place.
- **A table row with no text in any cell is dropped,** however many columns it has.

**Rejected:**

- **Including #463 (for #420),** unchanged since `consolidate-474-476-485-487.md`. A type list such as
  `["array", "string"]` still leaves `items` outside the array's branch, and its new test still takes the last line of
  the test above it.
- **Including #466 (for #409),** unchanged since then too. `authority_key()` rebuilds the whole catalogue on each call:
  280 ms for all 220 settings, against 0.1 ms on `main`. It also needs `config.yaml` to exist.

**Measured:** 1,500 random answers with tables and fences, streamed in pieces and compared with the same answer written at
once: #490 puts 10 right and changes no other. For #491, 5,000 random tables with hidden cells read the same as the same
tables with those cells deleted, and in 4,000 more only separators changed.
