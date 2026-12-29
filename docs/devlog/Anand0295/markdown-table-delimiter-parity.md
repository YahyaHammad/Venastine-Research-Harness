# Align table delimiter handling between split_blocks and commit_span (#426)

**Decided:** Reject `verbatim()` lines in `_delimiter_aligns()` and `_delimiter_possible()`, and skip the validated delimiter row in `commit_span()`.

**Rejected:** Requiring outer pipes in `_is_row()`, which would break GFM single-column bare delimiters.
