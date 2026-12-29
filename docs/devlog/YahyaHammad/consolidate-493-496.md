# Join two contributor PRs: plugin tests on ARM64, and an unusable package version (#493, #496)

2026-12-30

**Decided:**

- **Merge #493 (by insearcher, for #489) and #496 (by ame-ml-ai, for #479) with merge commits,** so both authors'
  commits stay as they are, with one test count for both (17,525 to 17,533).
- **Tests that start a plugin runner are skipped on Linux without x86_64 and Landlock** (#493), by their own marker,
  `needs_process`. My reply on #489 suggested `needs_walls`. That one also skips macOS and Windows, where the runner
  starts without the Linux walls and these tests are worth running.
- **The marker asks about the machine, never about the error text,** so a refusal on a supported host still fails.
- **`package_version()` is `""` unless the root is an object and `version` is text that isn't blank** (#496). The updater
  and `--version` both read it there, so neither needs a check of its own.

**Rejected:**

- **A check that these tests did run on GitHub's own runners.** If Landlock ever went missing there, 88 tests would be
  skipped and the run would stay green. The tests of the walls already have that gap, so it is a change of its own.

**Measured:** on x86_64 with Landlock, #493 skips nothing new. With the machine reported as `aarch64`, 81 plugin tests
fail on `main` and none do with it: those 81 are skipped, with 7 that passed in spite of the refusal. With Landlock
reported as missing, the same 88 are skipped. Ten odd `package.json` files either raised (5) or gave a made-up version (5)
on `main`. With #496 all ten read as unknown, and a normal version reads as before.
