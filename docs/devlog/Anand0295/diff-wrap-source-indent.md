# Avoid wrapping inside leading indentation in wrap_source (#407)

**Decided:** Require `rest[:space].strip()` before breaking at a space in `tui/diffs.py` `wrap_source()`, falling back to hard-cutting at `fit` when the first token exceeds `width`.

**Rejected:** Re-indenting subsequent rows, to preserve verbatim source alignment.
