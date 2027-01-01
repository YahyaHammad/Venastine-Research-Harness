# Code and tables that touch, and a table that ends an answer

2026-12-27

**Decided:**

- **Merge the branches of #448 (by jay23606, for #427) and #447 (the wiki's plugins page) here,** with one test count for
  both. The commits are unchanged.
- **#448's fix stays as written.** A newline alone between two code or table blocks is where one ends and the next
  begins, so it draws nothing. A blank line between them is still one blank row.
- **The end of a streamed answer drops its last newline, as every chunk before it does.** #448's test of a table after a
  code block failed on an older fault: a table is held until something follows it, so one that ends an answer is drawn
  when the answer closes, and that path kept the newline. The live answer had a blank row under the table, and the same
  answer replayed did not. It now goes through `_write_stream_chunk`, which already had the rule.

**Rejected:**

- **Taking the failing case out of #448.** It is right, and it found the fault.
- **Trimming the newline in `_render_blocks`.** Every chunk goes through it, and the blank line between two paragraphs
  would go with it.

**Measured:** 600 random answers made of code, tables, headings, lists and prose, streamed in pieces of several sizes and
compared with the same answer replayed. `main` drew 124 of them differently, #448 alone 102, both fixes 42, and none that
`main` drew the same. What is left is older and not touched here, such as a heading right after a code block.
