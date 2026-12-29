# Skip alignment markers and hidden rows in MathML tables (#389)

**Decided:** Filter empty strings in `mtable` and `maligngroup`/`malignmark` tags in `mtr`/`mlabeledtr` in `tools/builtin/_math_text.py` while keeping empty `<mtd></mtd>` cells.

**Rejected:** Filtering empty strings in `mtr`, which would collapse intentionally blank matrix cells.
