# Bring in Markdown manifest heading fix (#570, for #555) with review polish

2027-01-01

**Decided:**

- **Merge #570 (by DushsK, for #555) with a merge commit,** keeping the contributor's commit intact and adding one follow-up commit on top (`docs/devlog/DushsK/manifest-heading.md` records the original design).
- **Tighten three edge cases in `_first_heading`:**
  1. Only recognize a fresh HTML comment opener at 0–3 leading spaces, matching CommonMark's indentation rule already used for fences and ATX headings, so a 4-space indented code block containing a comment opener cannot hide a real heading below it.
  2. Start searching for the closing comment marker two characters after the opener so short empty HTML comments close on the same line instead of staying unclosed across the rest of the prefix.
  3. Capture `fallback` only after confirming a line is not an ATX heading, so an empty heading (`#`, `## ###`) does not shadow real fallback prose below it.
- **Restore the historical batch 14 (#98) 27-mutation row in `tests/BREAKING_CHANGES.md`** and place the new `#555`/`#570` guard rows and the updated test count (17,800 to 17,815; `test_project_init.py` 212 to 227) in a new section at the top of the file.

**Rejected:**

- **Merging #570 directly without a prep commit.** PR #570 had `maintainerCanModify: false`, edited the historical batch 14 mutation table (breaking its 27-mutation count against the paragraph directly beneath it), and missed the empty-heading fallback, 4-space indented comment, and short empty comment edge cases.
- **Parsing full CommonMark, Setext headings, or YAML `title:` metadata.** Keeping the bounded 4 KB scan simple matches #555's scope and avoids reading large root documents in full.

**Measured:** across all 174 Markdown files in this repository, 28 change from `---` or an HTML comment opener to their real heading or first visible line and 0 regress. Eight of #570's ten new cases fail on `main` without its fix (the other two are controls), and all four new edge-case regressions fail against #570 before the follow-up commit.
