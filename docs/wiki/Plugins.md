# Plugins

A plugin adds skills, agents, tools and settings to the harness without changing any of the harness's own files. This page covers finding one, installing it, and deciding what it may do. It works the same in the TUI and the CLI, always through `/plugin`.

## Try the example

The repository holds a small worked example, with one skill, one agent, one tool and two settings. It needs Git on your PATH, and Docker or Podman to run its tool:

```text
/plugin info --from https://github.com/YahyaHammad/Venastine-Research-Harness.git --path docs/plugin-template/example.plugin
/plugin install --from https://github.com/YahyaHammad/Venastine-Research-Harness.git --path docs/plugin-template/example.plugin
```

`info` shows what the plugin holds and installs nothing. `install` shows the same and then asks. After a yes you have the skill `example:checklist`, the agent `example:planner` and the tool `plugin__example__outline`. Ask the model to outline a few points with it, then remove it with `/plugin uninstall example --purge`.

## Where plugins come from

| Source | Command | Reviewed |
|---|---|---|
| The marketplace, the repository's [plugins](https://github.com/YahyaHammad/Venastine-Research-Harness/tree/main/plugins) folder | `/plugin install <id>` | Yes, by a person, before it is merged |
| A Git repository | `/plugin install --from <git-url> [--path <name.plugin>]` | No |
| A folder on your computer | `/plugin install --from <folder>` | No |

`/plugin list` shows the marketplace one level at a time, and says so when there is nothing there yet. A marketplace plugin's id is its path, such as `math/calculus`. One from anywhere else has its name as its id.

For a private Git repository, set up your Git credential helper or SSH first, and keep passwords and tokens out of the address.

## What you see before it installs

Every file is scanned first, without running any of it. Then you are shown, and asked about:

- where the plugin comes from, and a warning when nobody has reviewed it;
- what the scanner found. A **HIGH** finding is where a reviewer would stop: hidden characters, code that runs code it builds, something that reads credentials, text that tells the model to ignore its rules. Nothing is refused for a finding, so read each one;
- every skill, agent and tool it adds, with the words the model will read;
- each host its tools contact, and why;
- its settings, its files and the start of its README.

Until you say yes, nothing is kept. After it, the plugin loads at once and in every project. If one of its files changes later, it stops loading until you install it again.

To update a plugin, run the same install command again. Your settings are kept where they still fit.

## What its tools may do

**Every call asks you first.** `/plugin approval <id> auto` stops that for one plugin, in every project. It never covers a call the plugin marks `hazardous`, which is one that sends, changes, deletes or moves something. `/plugin approval <id> ask` turns the question back on.

**Each project decides what a plugin may touch.** Nothing is granted at install. The first time one of its tools runs in a project, you are asked whether it may have what it declares: your workspace, to read or to write, and the network. A plugin that declares neither gets neither, and does not ask. If you say no, it runs without. To change the answer:

```text
/plugin access <id>                  what it asks for, and what this project gave it
/plugin access <id> read             none, read or write
/plugin access <id> network off      on or off
```

**It reaches the hosts it names and nothing else.** A plugin names each host its tools contact, and that is what you agree to. The harness makes those connections for it, and every other address is out of its reach. One case is not held, `process` on Windows and macOS, and the prompt says so in capitals. A host you allow can still be sent anything the plugin can see, so allow it only to a plugin you trust with that.

`/plugin info <id>` shows what it reached this session, and what was refused. A host that leads into your own network is marked when you are asked. If one starts leading there later, it is refused until you say yes again.

**Where the code runs** is `plugin_tool_isolation` in `config.yaml`:

- `container`, as shipped: containers of the plugin's own, with the shell sandbox's image and limits. Without Docker or Podman, the model is not offered the tools.
- `process`: on your computer directly. Linux holds the code to what you granted, or refuses to run it where the system does not allow that, as Ubuntu 24.04 does not. **On Windows and macOS nothing holds it**, and it can read, write and send anything you can.

**Keys.** When a plugin signs in somewhere, `/plugin key <id> <name>` asks for the key at a prompt that hides it and keeps it in the encrypted secrets store. Only the tools that use a key are given it, and they can send it wherever they can reach. `/plugin key <id> <name> --forget` takes it back.

A research run cannot ask you, so a plugin's tools are hidden from it unless their calls are on `auto` or you grant them for that run. See [Tool Permissions](Tool-Permissions#pre-granting-tools-for-an-unattended-research-run).

## Every command

| Command | What it does |
|---|---|
| `/plugin` | Lists what is installed, and says why one is not loading |
| `/plugin list [category]` | Browses the marketplace |
| `/plugin info <id>` | Shows what a plugin holds, and once installed, what it may do here |
| `/plugin install <id>` | Installs or updates one |
| `/plugin uninstall <id> [--purge]` | Removes one. `--purge` also removes its settings, its keys and what you allowed it |
| `/plugin disable <id>`, `/plugin enable <id>` | Turns it off, or on again, in this project |
| `/plugin config <id> [<key> [<value>]]` | Shows or changes its settings. `--reset` in place of a value goes back to the default |
| `/plugin access <id>` | What its tools may touch in this project |
| `/plugin approval <id> [ask\|auto]` | Whether its calls ask first |
| `/plugin key <id> [<name>]` | The keys it signs in with |

In the TUI, typing `/plugin` and a space offers these, then your installed plugins, then their settings.

`plugins_enabled: false` in `config.yaml` turns every plugin off without uninstalling any. A project's own settings cannot change that, or where plugins run.

## When a plugin does not work

| What you see | What to do |
|---|---|
| `files changed since install, so not loading` | Install it again. If you did not change the files, find out what did first |
| Its tools are not offered to the model | Start Docker or Podman. `/plugin info <id>` says whether that is the reason |
| A tool says it has no workspace or no network | `/plugin access <id>` shows what this project allows it, and changes it |
| A tool says it needs a key | `/plugin key <id>` names the ones it is missing |
| It needs a newer harness | Update the harness, then install it |
| Its packages cannot be used any more, after you changed the sandbox image or where plugins run | Install it again, which builds them again |

## Writing one

A plugin is a folder whose name ends in `.plugin`, with a manifest, a README and what it adds. Copy the [example](https://github.com/YahyaHammad/Venastine-Research-Harness/tree/main/docs/plugin-template/example.plugin), rename it, and install it from its folder with `--from` as you go. The [plugin guide](https://github.com/YahyaHammad/Venastine-Research-Harness/blob/main/docs/PLUGINS.md#writing-a-plugin) has every field, how tools and MCP servers are written, how dependencies are locked, and what a pull request to the marketplace goes through.

To add a skill or an agent for yourself only, you need no plugin: see [Writing Agents and Skills](Writing-Agents-and-Skills).

*Checked against release {release} (commit `{commit}`). The [plugin guide](https://github.com/YahyaHammad/Venastine-Research-Harness/blob/main/docs/PLUGINS.md) is the reference.*
