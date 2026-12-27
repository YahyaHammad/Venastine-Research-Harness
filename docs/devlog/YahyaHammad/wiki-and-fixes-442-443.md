# The wiki's source in the repository, with two contributor fixes

2026-12-27

This brings in #359, which moves the wiki's pages here, and #442 and #443 (both by rajumuke-dev, for #424 and #425),
with the documented test count set once for all three. The contributors' commits are their own and unchanged.

## The wiki (#359)

**Decided:**

- **The pages live in `docs/wiki/`, are reviewed like any document, and are published from there.** They lived only on
  github.com, where no test reads them, and by 0.3.47 they named settings keys the harness had retired.
- **They are published when a release tag is pushed.** Each page says which release it was checked against, so that has
  to be one people can install.
- **The demo's deploy gate leaves `wiki.yml` out.** #359 said a trigger on tags alone did that. It did not: the run shows
  on `main`'s tip, and the gate counts every check there, so a wiki that refused the push would have held back the demo.
  The gate now skips that one workflow by name, because it checks nothing about the code.
- **The job writes with GitHub's built-in token, in one job.** GitHub has no permission for a wiki alone, so the token
  also reaches this repository while the job runs. The pages are built before any credential is on disk, only the wiki's
  checkout keeps the token, and nothing but git runs after it.
- **Three new pages:** How It Works, Scripting and the CLI, and Studies. The FAQ became Troubleshooting and FAQ and kept
  its file name, so links to it still work.
- **The pages were checked again before this merge.** They were last checked at 0.3.55. All eighteen were read, and
  thirteen were wrong or short somewhere: the step ceiling (250, where one page said 50 and two said 100), the length
  of a fetched page (10,000 characters), the six research settings that ship off, a study's judge and its trial arms,
  and `sandbox_pass_proxy`.
- **A test now holds the ceilings the pages state to `config.yaml`,** since those are what went stale.

**Rejected:**

- **No write access, with the owner pushing the pages by a script.** It would depend on somebody remembering to.
- **A stored personal access token.** It would outlive the job and reach more than this repository.
- **A page of its own for SSH targets.** The setup stays in Shell and Sandbox, where it was already published.

**Not verified:** that the built-in token can push to a wiki. GitHub's documentation does not say so, though widely used
public workflows do it this way. The first release tagged after this merge is the test. If it fails, nothing is
published and nothing else is touched.

## The two fixes

**Decided:**

- **#442:** a model that asks for a subagent with a name or a task that is not a string, or is blank, is told so. A list
  for a name used to raise an error inside the harness. The two functions that word the question for the person say
  nothing for a name like that.
- **#443:** `--resume` with no id and `--project-config` call no model, so they no longer open the provider store or ask
  for its passphrase.
- **`--summary` beside either of those still opens the store.** `--summary` is the one that runs then, and it calls a
  model. As #443 stood the store stayed shut and the summary had no key. The change is a commit of its own, with a test.

**Rejected:**

- **Merging the three one at a time.** Each changes the documented test count, so each would leave the next in conflict,
  and a version whose count is wrong is not published to npm.
- **Refusing `--summary` beside them.** It works today, and refusing it would be a new rule for a small case.
