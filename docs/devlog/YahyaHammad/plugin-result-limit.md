# A plugin tool's result has the limit an MCP tool's has

2026-12-27

**Asked for:** the first of the three pull requests planned after the plugin system went in. A plugin tool's result was
limited only by the 1 MB its runner may send, which is about 250,000 tokens. An MCP tool's result stops at
`max_read_chars`, 50,000 characters as shipped. ROADMAP_v4 §166 has the decision as PN60.

**Decided:**

- **The same limit, `max_read_chars`,** and not a setting of its own: a plugin tool's result is a read like the others,
  and the compaction headroom check already counts on no read being longer.
- **A longer result keeps its shape** (owner). Small fields stay whole, long ones share what is left equally, a text
  keeps its start and a list its first items. A field the harness adds, `result_cut`, says what is missing.
- **A failed call is held to it too.** Its error was cut to 2,000 characters, but the traceback repeats the error on its
  last line, and that line was not cut. Each line now is.
- **Text goes through the output policy before it is cut,** as it does for a shell command's output and an MCP result.
- **1 MB stays the runner's limit,** and still fails the call by name.

**Measured** on a made-up search result of 300 papers, 292,633 characters: 51 papers, the total and the next page's
marker stay, in 49,930 characters.

**Rejected:**

- **The first 50,000 characters of the JSON.** The simplest, and what an MCP result's text gets. But the model would
  read JSON that stops in the middle, and in the example above the total and the next page's marker, which come after
  the list, would be gone.
- **An error that says the result is too long.** Nothing is ever half there, but the call may have taken minutes or
  spent something, and the model gets nothing for it. A plugin's author can still do this in the tool.
- **Dropping long fields whole,** as an MCP result's structured part is dropped. The longest field is usually the answer.
- **Telling the tool its limit, through `context`.** It would let a tool plan its pages. It also adds to the interface
  every plugin is written against, so it waits until a plugin needs it.

**Moved:** the cut that never leaves part of a word behind went from `mcp_client/client.py` to
`safety/policy_enforcement.py`, as `cut_text`, because both limits use it now. An MCP result is cut as before.
