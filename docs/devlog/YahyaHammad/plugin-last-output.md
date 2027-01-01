# Wait for a dead plugin runner's last output

2027-01-02

`test_what_a_runner_that_died_had_printed` failed once on #333 and once on #572, neither of which touches plugins. The test was right: a plugin's replies and its stderr are two pipes read by two threads, and the error for a runner that exited was written when the first one ended. If the second had not been read yet, the error said "it printed nothing" and the traceback that explained the crash was lost.

**Decided:**

- **`_exit_note` waits for the stderr reader before it reads the tail.** Both places that report a stopped runner go through it, the end of its replies and a failed write to it.
- **The wait ends after 2 seconds** (`LAST_OUTPUT_WAIT_S`). A process the plugin started inherits stderr and can keep it open after the runner is gone, so waiting for its end alone could hold a call for as long as that process lives. What was read by then is still shown.
- **The reader is handed its stream when it starts,** instead of taking it from `self.proc`, which is cleared when the runner ends.

**Rejected:**

- **Retrying the test, or a sleep in it.** It would pass, and a person whose plugin crashed would still sometimes be told that it printed nothing.
- **Sending stderr to a file, as an MCP server's is** (`core/plugin_mcp.py`). No thread to wait for, but the file would grow with everything a long-lived runner prints, where the reader keeps the last 200 lines.

**Measured:** holding the reader back on 0.4.15 gives the exact failure from #333 and #572. With the limit taken out, a plugin that left a 30-second process behind held its call for 30 seconds; with it, 2.
