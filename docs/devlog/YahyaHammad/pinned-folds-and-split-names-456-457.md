# Two fixes by jay23606: a fold of pinned messages, and names wrongly called split

2026-12-28

**Decided:**

- **Merge the branches of #456 (for #423) and #457 (for #422) here,** with one test count for both. The commits are
  unchanged.
- **A fold is refused when its second try finds everything pinned too** (#456). Under `compaction_strategy: rederive`, a
  span too long for one call falls back to the previous summary plus what came after it. When all of that is pinned, the
  compactor was handed its own summary alone, and a shorter copy replaced it.
- **A name counts as split when SymPy's own source has no symbol of that name** (#457). The result was the wrong place to
  look, since `x_1 - x_1` is 0 and names nothing.
- **`Eq(x_1, x_1)` gets a test of its own.** It is the fifth case in #422, in another tool, and its result is a plain
  `True`.
- **The one-letter check in `_rewritten_names` stays,** though no test needs it now: a single letter always has its
  symbol. It says why such a name is never looked up.

**Rejected:**

- **Reading the symbol names from the syntax tree,** as #422 suggests. `_validate_ast` has already refused every string
  except the names SymPy writes, so a pattern on the same text finds the same ones.

**Measured:** the old and the new check on 6,200 parses. No name is newly reported. The ones no longer reported were all
kept whole, and every split name still is. An expression that uses SymPy's `Ne` with nothing to compare was an error
because the old check could not read it. The tools still answer with an error, in other words.
