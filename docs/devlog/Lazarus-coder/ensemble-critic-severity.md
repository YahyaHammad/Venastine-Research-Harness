# Keep agreement separate from critic severity

**Decided** to give the candidate share its own variable. The warning needs the original severity even after the ensemble calculation has finished. For example, unanimous agreement used to hide an invalid severity of 1.4.

**Rejected** changing the scoring formula. In 630 offline comparisons the warning changed in 396 cases and every other breakdown field, score and tier stayed the same.
