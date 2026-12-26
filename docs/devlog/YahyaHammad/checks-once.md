# Checks on pull requests and `main` only

2026-12-27

Six workflows ran on every push and on every pull request, so each commit of a pull request from this repository ran them
twice. A release tag ran them a third time, on a commit `main` had just checked.

**Decided:**

- **tests, compat, lint, bandit, gitleaks and codeql run on pull requests and on pushes to `main`.** Nothing is checked
  less before a merge: a pull request, a draft included, runs every job, on its branch merged with `main`. pip-audit
  already worked this way. A pull request's commit now takes 11 jobs instead of 22 from the account's shared queue.
- **A branch with no pull request has no checks.** That includes the secret scan, so open a draft to get them. A pull
  request that conflicts with `main` has none either, until the conflict is resolved.
- **The demo's deploy still waits for a release tag.** `publish.yml` runs the whole suite and the secret scan on it, and
  the gate counts that run. `--linger` therefore stays.

**Rejected:**

- **Keeping both triggers and cancelling one.** The two runs have different refs, and a cancelled run shows as a failed
  check on the commit.
- **Pushes only.** A fork's pull request pushes to the fork, so contributors would get no checks.
