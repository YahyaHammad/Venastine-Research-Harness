# Stop finished tests from slowing down the rest

2026-12-27

**Decided:** end the shell sessions a test leaves running, and keep Python's garbage collector off the objects that live
as long as a test worker. Nothing in the harness changes, and the same 15,489 tests run.

- **Sessions.** Most tests that start a fake shell session never end it, and its thread asks every 10 ms whether it has.
  By the end of a run one worker had 55 such threads. Textual's `pause()` waits for the process to go quiet, for up to
  1 s, and those threads kept it from ever being quiet. So every screen test after them took a second per step instead
  of 20 ms: one that takes 0.5 s alone took 8 s in the suite. `sessions_end_with_their_test` closes them.
- **A guard as well as a clean-up.** The same fixture fails a test whose session is still there afterwards, because this
  one went unseen for months: nothing failed, the suite only got slower.
- **The collector.** Collecting the suite leaves about 820,000 objects in each worker, and the collector walked them all
  each time it ran in full. They are frozen after collection, and the thresholds are higher.
- **Four small waits.** Three test servers took half a second to stop, a test sat through arXiv's 3 s pause twice, and
  two source scans ran more than once with the same answer.

**Measured** on 4 cores with Python 3.11 and the default 3 workers, the whole suite, the same tests passing each time:

| | Time |
|---|---|
| Before | 13:30 |
| Sessions ended | 7:38 |
| With the rest | 6:44 |

**Rejected:**

- **Ending each session in the test that starts it.** It is 128 tests today, and the next one would bring the
  problem back without anything failing.
- **A slower poll in the tests' managers.** They ask every 10 ms so that a test does not wait on a session, and the
  threads would still pile up.
- **Replacing Textual's `pause()` with a shorter one.** Its wait is what makes the screen settle before a test reads it.
- **Turning the collector off.** Memory would grow for the whole run, and tests about released objects rely on it.
