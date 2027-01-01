# Every open section is in ROADMAP_v4, in short, until its pull request brings it whole

2026-12-27

**Asked for:** ROADMAP_v4 should list every open section, not only plugins, and §60 (the Unified Harness Protocol)
should be marked as deferred. No branch had all of them: plugins were here, the benchmark runner on its own branch, and
the other 22 on a stack of drafts.

**Decided:**

- **A short entry each:** what the section is, how far it got, its branch and its pull request. The decisions and their
  reasons stay on the branch. Two more are being designed and have no branch: §177, the settings brought together, and
  §178, a guided installer.
- **A short entry has to go when its work arrives, and the suite holds that.** Every draft's code, or its line in
  AGENTS.md, cites its own section as ROADMAP_v4 and a number. So the first test run after a draft meets `main` finds a
  section that is cited and still short, and the message names the branch to take the full text from. It also catches an
  index row that was changed without the text, the text without the row, and both kept.
  Tried on the drafts themselves: with `main` and this change merged into the top of the stack (#355) and into #333, it
  names all 22 sections that have a pull request, and says nothing here.
- **The drafts' §151 and §152 are §175 and §176 here.** ROADMAP_v3 has used both numbers for sections that shipped and
  are cited. The drafts keep the old numbers until they are next brought up to date, and the same check tells whoever
  does it to change them.
- **DEFERRED is a status of its own in ROADMAP_v3's index,** and `docs/STATUS.md` names those sections apart from the
  ones still to build.

**Rejected:**

- **Every section in full.** About 1,000 lines that also stand on the branches, so the two copies could come to differ,
  and each draft would conflict with this file when it merges.
- **Only a note that says to replace the entry.** It is read by whoever opens the file, and a draft can be brought up to
  date without opening it. The note is there too, but nothing depends on it.
- **A check that knows the pull request's number.** It would run on GitHub only, and the draft has been pushed by then.
- **Moving all the drafts' numbers up by two.** Every citation on every branch would change, for two that clash.
- **Leaving §60 as not built.** It would read as work v3 still waits for.

**Found on the way:** `docs/changes/` and `scripts/change_ledger.py` are on `main` under ROADMAP_v3 §115, and §154's
draft (#334) builds the same idea at the same paths. Its entry says so. The two changes §174 waited for have merged.
