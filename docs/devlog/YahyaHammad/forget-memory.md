# The model can ask to forget one of its own memories (#347)

2027-01-01

ROADMAP_v4 §165 has the decisions in full, FM1 to FM5. Written in December as the fifteenth of a row of drafts, and brought
up to `main` on its own here.

**Found:** the model could save a memory with `remember` and never remove one. Only you could, with `/forget`, so a stale
fact stayed in every later conversation until somebody noticed it.

**Decided by the owner:**

- **Each deletion is approved,** and the prompt shows the memory itself and the model's reason.
- **The harness makes the labels,** from each memory's id, so no two can match.
- **Off by default,** behind `forget_memories`, because it changes what the model is told.
- **Only #347's own change goes in.** The 14 drafts under it wait for their own review.

**Decided while bringing it up to date:**

- **A run that isn't offered `forget` isn't told about it.** The branch put the labels, and the sentence that says to call
  `forget`, in every prompt that lists memories. A subagent or a piped chat has no such tool. The list now asks the
  registry, as the skill and agent catalogues do.
- **`tools.forget: ask`** is one word, where the branch had a row in each of the two tables that §177 joined.
- **`forget_memories` sits under the advanced settings in `/config`.** The setup still opens once after the update, because
  `tools.forget` is a security setting that is new (GI3).
- **Nothing from §153 or §164 came along.** The branch also checked calls against `remember`'s current schema and hid a
  tool outside research passes. Both belong to drafts that haven't merged.

**Rejected:**

- **Merging the branch as it is.** It holds all 14 drafts below it.
- **A place to restore a forgotten memory from.** It is in §165's gap register, as before.

**Checked:** a database made by 0.4.13 opens, gains the new column and keeps its memories, and 0.4.13 still reads and writes
it afterwards. With the setting off, a research run is offered exactly what it was (`test_shipped_run.py`).

**Not measured:** whether real models forget the right memories.
