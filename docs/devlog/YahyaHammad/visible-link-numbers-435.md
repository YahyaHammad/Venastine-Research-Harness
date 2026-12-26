# Bring in the link number fix with the documented test count

2026-12-27

**Decided:** merge the branch of #435 (by CyberKun, for #415) here, and update the documented test count beside it. It
adds two tests, and its issue asked the author to leave the count to the maintainer. The commit is the author's own and
unchanged, and `docs/devlog/CyberKun/visible-link-numbers.md` explains the fix.

**Rejected:** merging it alone and fixing the count afterwards. Publishing to npm runs the whole suite on the release tag,
so that version would not have been published.

**Measured:** the old and the new reader on 60,000 generated pages. The text and every link's target are the same, and the
numbers now run from 1 without gaps, in reading order.
