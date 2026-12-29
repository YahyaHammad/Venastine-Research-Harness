# Keep MathML table separators between visible cells

A hidden cell and a visible blank cell both produce empty text. The HTML parser can still tell them apart, so it skips hidden children of table rows there. Filtering out every empty string would shift later columns to the left. The row renderer drops a row only when none of its cells contain text.
