# Every pull request says why, in a file of its own

2026-12-25

**Asked for:** two small pull requests from new contributors, #390 and #394, had no DEVLOG entry. The owner wanted every
pull request to explain its decisions, so that nobody has to judge which are big enough.

**Decided:** each pull request opened after #394 adds `docs/devlog/<GitHub username>/<short-name>.md`, with what was
decided and what was rejected. A bot comments when that looks missing, and blocks nothing.

- **A file per pull request.** Two open pull requests never touch the same file. #391 and #393 both append to
  `DEVLOG.md`, and whichever merges second conflicts there.
- **A folder per username**, because whoever opens a pull request answers for it, whatever wrote the code. A first name
  can be two people. An agent's app has no folder.
- **`DEVLOG.md` stays where it is, whole and closed.** More than a hundred lines in the repository name it, and they
  stay true. Pull requests opened before the rule still append to it, and nothing here touches its end.
- **No batch numbers.** Two open pull requests would take the same one, and the last four entries never got theirs.
- **"No decisions" is a full answer.** Many good first issues say exactly what to change.
- **The bot runs on `pull_request_target`**, so it can answer a fork at once. Its token writes to pull requests only, and
  it checks out one script from `main`. It repeats nothing from the pull request but the opener's username, checked
  against GitHub's rule for one.
- **No release for this pull request.** The owner's choice: nothing in the harness changes, so it is labelled
  `release:skip` and carries `main`'s own version. A working branch otherwise keeps a beta version, and the release
  after the merge replaces it. A skipped merge gets no release, so a beta here would have stayed on `main` until the
  next one.

**Rejected:**

- **Relying on `git blame`.** It finds the commit, and no tool can recover a reason nobody wrote down.
- **The pull request's description.** It is not in the repository, so a reader with only the code never sees it.
- **One file per person.** It conflicts with itself whenever that person has two pull requests open. `merge=union` is no
  way out: tried on two entries, it folded their shared lines together and left one without its second half, and GitHub
  does not read the attribute.
- **Moving `DEVLOG.md` into the owner's folder**, where 2.4 MB would sit beside entries of a few lines.
- **A check that blocks.** Whether an entry says enough is a person's call, and a machine that is wrong about it would
  send a first contributor away.
- **A `pull_request` run and a second workflow that comments.** It needs no new permission on GitHub, but a first
  contributor's run waits for approval, and that wait is what the comment saves.

**Found on the way:** `AGENTS.md` states exactly how many documents `read_project_doc` can reach, and a test holds it. An
entry per pull request would have put that number in every diff, so entries are weighed in its size limit and left out
of its count.

**Not done:** the comment has not been seen on a real pull request. The event runs the file `main` has, so the first pull
request opened after this merges is the first one it can answer, once the repository's Actions policy allows
`devlog.yml` as it does `release.yml`.
