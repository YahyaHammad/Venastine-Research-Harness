# Join eight contributor PRs and the forget tool (#347, #561 to #568)

2027-01-01

**Decided:**

- **Merge #561 to #566 (by atharvmantri), #567 (by jay23606) and #568 (by mzmzgithub) with merge commits,** so the authors'
  commits stay as they are, with one test count for all of them (17,727 to 17,800). `forget-memory.md` has #347.
- **#561 (#547):** a size's unit follows its rounded value, so nothing reads `1000.0 kB`.
- **#562 (#552):** `fetch_url` follows five redirects, as its limit says. Each address is still checked before it is asked.
- **#563 (#545):** arXiv ids from before April 2007 are read, and an OpenAlex address with a query.
- **#564 (#519), #565 (#521), #566 (#520):** an area is never negative, a negative `n` or `r` is refused, and the
  exponential density is 0 below 0.
- **#567 (#557):** a checklist item of only spaces is refused. It came without a devlog entry, so this is its record: the
  check has to judge the text that would be stored.
- **#568 (#534):** a study file that isn't UTF-8 is named in a readable error.

**Rejected:**

- **Including #515 (for #499),** unchanged since `consolidate-510-558-559.md`. `tui/app.py` still doesn't parse, and its four
  tests read entries that are tuples as objects. The design is right: with both put right, each failure is shown once and
  the other workers' errors still reach the transcript.
- **Changing #563 so that `math.GT/0309136` loses its `.GT`.** OpenAlex knows the paper as `math/0309136` only, so the id is
  read and then not found. The same paper's address already did that, so it is a fix of its own, for both.

**Measured:** each PR's new tests fail without its fix. 300,000 random sizes never show 1000 of a unit that has a larger one.
