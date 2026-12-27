# A page for plugins on the wiki

2026-12-27

**Asked for:** a page of its own, after the plugin system's pull request corrected the pages that left plugins out.

**Decided:**

- **The page is for somebody using plugins.** Finding one, what is shown before it installs, what its tools may do, and
  what to do when it does not load. Writing one stays in `docs/PLUGINS.md`, which the page links to.
- **It opens with an example that can be installed today,** the template in this repository, read over Git. The
  marketplace is empty, so an example from there would fail.
- **It says what is not held:** the host list, and everything under `process` on Windows and macOS. It promises no date
  or version for either.
- **It does not say that the marketplace is empty as a fact of its own.** `/plugin list` says so, and a sentence here
  would be wrong from the first plugin on, with no test that could run on that plugin's pull request.
- **The other wiki pages link here** where they linked to the guide.
- **A test holds the command table to `/plugin`'s own list of subcommands,** since a command added later would be the
  first thing to go missing.

**Rejected:**

- **Copying the manifest reference.** Two copies would drift, and only one of them is held by tests.
- **A section inside MCP Servers or Tool Permissions.** Plugins also bring skills, agents and settings.
