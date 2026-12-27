# Say when a shell command's output was cut

2026-12-27

**Found:** a one-shot shell command's output was cut at `max_read_chars` (50,000 characters) from the start, and nothing
in the result said so. A 156,931 character test log came back without its last line, the one naming the failed test, and
read as a complete log. Paged reads, file reads and MCP results already say when they were cut.

**Why now:** a December 2026 paper on literature agents (Tomesphere and TomeBench, by Monish Soundar Raj) measured the
same kind of cut in another harness. It hid the evidence for 65% of the reading questions,
and pages in its place raised accuracy by 8 to 31 points.

**Decided:**

- **Keep the start and the end, half each, with a line between them** saying how many characters are missing. Builds and
  test runs name the failure last, and what they were doing first.
- **Cut at a space when one is near**, so half a number can't read as another number.
- **One place for every backend.** The container, WSL and SSH each made their own cut, and the host route made a fourth.
  They now return what they read, and `run_sandboxed` applies the output policy and then the cut to all of them.
- **A stream over 2 million characters has only its two ends read by the policy**, a million characters each. It takes
  0.24 s per million, measured, and what lies between never reaches the result.
- **The tool's description says the same**, so the model knows the end is there. No research run is offered `shell`, so
  what a default run sends doesn't change.

**Rejected:**

- **The end only.** It names the failure, but loses the first error of a build and the header of a listing.
- **Mostly the end**, as an interactive session's buffer does (10,000 and 190,000). At 50,000 the larger start costs the
  end little: 25,000 characters is several hundred lines.
- **Pages of a finished command's output.** The whole output would have to be held somewhere, for how long and for which
  thread. A background session already does that, and a file in the workspace is simpler.
- **A separate field in the result.** The line stands where the text is missing, which is where a reader looks.

**Left out:** the bound itself, and output from a command that timed out, which returns only the timeout's message.
