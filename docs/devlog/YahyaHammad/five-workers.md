# Five test workers on GitHub

2026-12-27

**Decided:** GitHub's full test runs use five workers on their four cores instead of three. It saves about a minute and a
half a run and drops nothing.

**Measured** after #437, on five of GitHub's machines, three and five workers in turn on each, 35 full runs a side:

| | Three workers | Five workers |
|---|---|---|
| Average time | 7:06 | 5:32 |
| Runs with a chance failure | 0 | 1 |

- **Why more than the cores.** A screen test spends much of its time waiting for the screen to settle, so a core is often
  free for another worker.
- **The one failure had a cause, and it is fixed here.** A test server in `test_decision_classifier.py` answered a caller
  that had already given up, up to a second after its test was over. That failed, and Python printed the error into
  whichever test was running by then: this time one that checks for exactly that. The server now ends with its test.
  Three workers could have hit it too. With the fix, another 35 runs with five workers had no failure.

**Rejected:**

- **Five everywhere.** On your own machine the suite should leave room for other work, so `-n auto` stays.
- **Four workers.** Compared on four machines, four took 5:17 on average, five 4:55 and three 6:22. Six was never compared
  on the same machine as five.
- **Running a failed test again by itself.** It would hide the next one of these.
