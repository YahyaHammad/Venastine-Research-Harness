# Settings have clear names, one place, and a list in `/config`

2026-12-28

**Asked for:** "a revision and consolidation of config.yaml keys (some controls overlap, some arent granular enough,
some are too confusing, etc)", and every setting reachable in `/config` without knowing its name. ROADMAP_v4 §177 has the
decisions in full, CV1 to CV24, with a table of every key.

**Decided:**

- **One word where there were two switches.** `tools:` says `disabled`, `ask` or `allowed` for each tool, and
  `host_commands`, `wsl_commands` and `ssh_commands` take the same words.
- **About twenty names change,** and a switch that did two things becomes two. `config.py`'s constants and a run
  record's keys keep their names, so an old run still compares with a new one.
- **Facts about models and websites are in `facts.yaml`.** `config.yaml` holds only what a person changed, one entry at a
  time, so a release's corrected figure arrives.
- **`/config` opens a list** with groups, a search and an editor for every setting. The typed forms still work.
- **An update moves an edited file's values** to the new names, says each old name, and keeps the file from before.
  A name typed later in its old spelling is still read.

**Decided while building,** where the section left room:

- **When a file has both names,** a setting that protects you takes the stricter value and any other the one under its
  new name. The launch says so.
- **A saved old file put back into an install** is moved the same way at the next launch. In a checkout, where nothing
  rewrites the file, the launch says how to go back to the shipped one.
- **The hardened preset no longer says that write and edit ask.** They are off in it, and one word cannot hold both.
  `/config tools.write` offers `ask` and `allowed` when somebody turns them on. A file that has them on with `ask` keeps that.
- **`max_token_budget: null` in `settings.json`** does not lift a cap that `config.yaml` sets.
- **A run records the new limit on tool output only when it differs from the limit on file reads,** which is when it says
  something an older record did not.
- **The list asks about a restart once,** when it closes, and not after each change.

**Rejected:**

- **Nested sections in `config.yaml`.** They read well, but every name in a message, a guide and an old file would change,
  not twenty.
- **On and off as the words.** YAML 1.1 readers turn them into true and false.
- **A user's own file over the shipped one.** Two places to look, and the merge already keeps edits. It can be revisited.
- **Dropping settings nobody seems to use.** There is no telemetry to say which those are, and an advanced setting costs a
  row nobody has to open.
- **Rewriting `settings.json` too.** Installs of different versions share it, and an older one refuses to start on a name
  it does not know.
- **An editor that shows the YAML.** That is opening the file with extra steps.

**Measured:** the settings an unedited 0.4.2 file publishes are the ones this release publishes, name by name. An edited
0.3.70 and an edited 0.4.2 file go through the update with only the edited lines different from the shipped file. The
hardened preset stays the hardened preset.

**Not done:** the list has been driven on Linux only, not on Windows or macOS. Going back to an older release drops the new
names, security settings included. The kept file, `before-<version>.yaml`, is the way back.
