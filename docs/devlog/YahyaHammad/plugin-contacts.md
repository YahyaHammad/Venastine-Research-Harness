# A plugin says what it contacts, before the first one exists

2026-12-25

**Asked for:** whether the plugin system needs anything now, so that the resource adapters of a later version (compute,
instruments, security-testing ranges) do not break the plugins published before it. ROADMAP_v4 §166 has the decisions
in full, PN52 to PN59.

**Decided:**

- **`contacts` in `plugin.yaml` replaces `access.network`.** `network: true` said nothing about where, why or how
  dangerous. Each contact names its hosts, the reason, and what a call of each tool can do there. It costs nothing to
  change while no plugin is published.
- **The host list is declared and granted now, and enforced in a pull request of its own.** Until then every prompt that
  shows the list says that nothing enforces it, and no plugin enters the marketplace.
- **`/plugin approval <id> auto` covers `read` and `costly`, never `hazardous`,** and not a tool an update adds or moves.
- **Keys are in the encrypted store.** A tool gets them with a call. A local MCP server gets them when it starts, because
  the MCP specification has such servers read them from the environment.
- **Tools share a container only when they contact the same things.** Measured: calls are as fast. The second container
  costs one start a session, 0.33 s, or 1.9 s when both sides load scikit-learn and pandas.
- **One plugin to a pull request,** and a plugin's own log is in its folder. Both checks read the changed files.

**Rejected:**

- **Wildcard hosts.** Shorter to write, but nobody can review the names one covers.
- **Granting some of the hosts.** A container has the whole network or none, so a refused host would still be in reach.
- **One container for the whole plugin.** A tool that contacts nothing would sit beside the network, and the modal's
  word on each tool would describe something nothing holds.
- **Keys in a plugin's settings,** which are plain text and shown by `/plugin config`; or in environment variables of the
  user's own, which every process they start can read.
- **A label to tell a plugin's pull request.** Another workflow adds it, so the first devlog comment would come before it.
- **Reading a rename as one plugin.** It is a new id with a new install, and whoever has the old one keeps it.

**Found on the way:** a plugin written for a newer harness was called broken, because its unknown field was reported
before its `min_harness` was read. And MCP SDK 2.3.0 warns on `Client.send_ping`, which PN46's check used, so it now asks
the session itself.

**Not done:** `scripts/plugin-review-requirements.txt` takes PyYAML 6.0.5 with `main`'s pin. It came out on December 15,
inside that file's own rule of two weeks until December 29.

## Brought up to 0.3.84, 2026-12-27

`main` gained the wiki's source in `docs/wiki/`, which is published over the wiki at each release. This branch's release
would have published pages that were written before plugins existed.

**Decided:**

- **The sentences plugins made wrong are corrected here.** Two pages said only MCP tools can be granted to an unattended
  run, and one listed what leaves your machine without them. The pages that list every tool, file or place an agent
  comes from now name plugins, and each links to `docs/PLUGINS.md`.
- **`docs/PRIVACY.md` lists plugins:** their folder, their keys, what an install fetches and from where, and how to
  delete one. It said that nothing else leaves the machine.
- **What a plugin prints or fails with goes through the output policy before it is cut,** as the shell's output does since
  0.3.83. The runner now sends the whole error, up to 100,000 characters, and the harness keeps 2,000 of it.
- **The examples of `min_harness` say 0.4.** They named 0.3.14, which has no plugins.

**Rejected:**

- **A wiki page of its own for plugins, in this pull request.** It would be a new guide rather than a correction, and the
  marketplace holds nothing to show yet.
- **A limit on the length of a plugin tool's result here.** It has a pull request of its own after this one.
