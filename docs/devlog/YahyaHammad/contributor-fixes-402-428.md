# Bring in two contributed fixes with the documented test counts

2026-12-26

**Decided:** merge the branches of #402 (by Lazarus-coder, for #399) and #428 (by rajumuke-dev, for #416) here, and update
the documented test counts beside them. Both add tests, and their issues asked the authors to leave the counts to the
maintainer. Publishing to npm runs the whole suite on the release tag, so a release with the old counts would not be
published. The commits are the authors' own and unchanged, and each branch has its own devlog entry.

**Rejected:**

- **Merging both as they are and fixing the counts afterwards.** npm would miss the versions in between.
- **Squashing or rebasing them.** The commits would no longer be the ones in the authors' pull requests, and GitHub would
  not mark those as merged.
