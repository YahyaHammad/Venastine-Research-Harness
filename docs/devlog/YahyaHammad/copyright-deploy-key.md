# Push the yearly copyright update with the deploy key

2026-12-27

`copyright-year.yml` commits the new year to `main` with `GITHUB_TOKEN`. Once `main` requires a check, GitHub refuses that
push: the commit was made a moment ago, so no check has run on it. A ruleset can let deploy keys past. On a repository that
a person owns, it cannot let `GITHUB_TOKEN` past.

**Decided:**

- **It pushes with `RELEASE_DEPLOY_KEY`, as the releases do.** The job runs in environment `release`, which holds the key
  and is limited to `main`, and its own token may now only read. One entry in the ruleset then covers both pushes.
- **The commit gets CI and a demo deploy.** A `GITHUB_TOKEN` push started neither, so the demo kept last year's LICENSE until
  the next push. It starts no release, because `release.yml` runs for a merged pull request only.
- **Every run first makes a test push that sends nothing.** The job writes once a year, and without the key checkout falls
  back to a token that may only read. The test push shows a missing or read-only key on any run, so a manual run is a real
  test. It cannot show whether the ruleset lets the key past, because GitHub reads the rules on a real push.

**Rejected:**

- **Opening a pull request each year.** A pull request opened with `GITHUB_TOKEN` starts no checks, so the required one would
  hold it until somebody stepped in.
- **Changing the year by hand.** Nothing to maintain, and one more thing to remember, which is why the workflow exists.
- **The releases' concurrency group for this job.** Its push could then never cross a release's. But GitHub keeps one waiting
  run in a group and cancels an older one, so the yearly run could cancel a release.

**The cost:** a second workflow can use a key that writes to `main`. It runs from `main` only, and never on a pull request.
