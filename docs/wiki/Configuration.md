# Configuration

The harness reads its settings from a few files, each with one job, plus a handful of environment variables. This page says which file holds what, which wins when two disagree, and how to change a setting from inside a session.

## The files

| File | Holds | Where |
|---|---|---|
| `config.yaml` | The harness's own settings: which tools exist, what asks for approval, the shell and its sandbox, models for research, limits and timeouts | One copy, in the install. `venastine --venastine-doctor` prints where |
| `settings.json` | Your preferences: default model, effort, spending cap, compaction, research defaults, the TUI's look | `~/.config/venastine/settings.json`, and a project's `.venastine/settings.json` once you trust the project |
| `providers.db` | Model provider entries: keys, encrypted, with their URLs and flags | `~/.config/venastine/providers.db`, or a plaintext `providers.json` that `AGENT_PROVIDERS_FILE` names. `/connect` and `/providers` change it. See [Models and Providers](Models-and-Providers#where-the-keys-live) |
| `.env` | Keys for tools that reach third parties, such as a GitHub token, and the OpenAlex key | The directory you launch from, or the nearest one above it with a `.env`, or the file `AGENT_ENV_FILE` names. There is no user-level copy, so a key every project needs belongs in your environment |
| `mcp.json` | MCP servers | `~/.config/venastine/mcp.json`, and a project's `.venastine/mcp.json`. See [MCP Servers](MCP-Servers) |
| `plugins/` | Installed plugins, with each one's own settings | `~/.config/venastine/plugins/`. Change it with `/plugin`, never by hand: a plugin whose files changed stops loading. See [Plugins](Plugins) |
| `AGENTS.md` | What the model is told about the project | The project's root, once trusted |

Choices you make with `/model`, `/critic`, `/embedder`, `/submodel`, `/fallback`, `/window` and `/theme`, the projects you trusted, your SSH targets, and the secrets `/ssh` and `/secrets` store, each live in a file of their own in `~/.config/venastine/`. [PRIVACY.md](https://github.com/YahyaHammad/Venastine-Research-Harness/blob/main/docs/PRIVACY.md) lists every one.

## Why there are two settings files

**`config.yaml` holds everything that decides what the model may do without asking you.** It has exactly one location and no project copy, so nothing a cloned repository carries can reach it. Tool permissions, approvals, the shell approval mode, the sandbox, commands on your own machine, the WSL and SSH backends, the critic, the embedder and the ensemble all live here.

**`settings.json` holds preferences**, and it has a project tier, which a repository can bring with it. Inside `settings.json`, **the project's copy beats yours**, key by key, and nested objects merge. That is why seven well-formed keys are refused there by name, with a reason: `shell_approval_mode`, `ensemble_models`, `critic_model`, `embedder_model`, `fallback_model`, `research.granted_tools` and `preset`. Set the first four in `config.yaml` (or use `/critic` and `/embedder`); grants exist only as per-run flags, and a preset is picked with `--preset` or `/config preset`.

**An unknown key in `settings.json` stops the harness at startup**, naming the file and the key, so a typo never reads as a setting. `/init --config` writes a project `settings.json` with every key that has a shipped default, at that default, so you can edit it rather than type it out.

`settings.json` keys:

| Key | Default | Meaning |
|---|---|---|
| `default_provider`, `default_model` | `ANTHROPIC`, `claude-sonnet-5` | The model, unless `--provider` or `--model` says otherwise |
| `effort` | `high` | Reasoning effort; `auto` sends none |
| `max_token_budget` | none | Billed tokens one turn or one pass may use. See [Usage and Limits](Usage-and-Limits#a-spending-cap) |
| `ensemble_mode` | `false` | Turns on the research ensemble whose models `config.yaml` lists |
| `compaction` | | How long conversations are condensed. See [Conversations and Memory](Conversations-and-Memory#how-long-conversations-are-condensed) |
| `confidence`, `source_scoring` | | The research scoring weights. See [Research Runs](Research-Runs#tiers-and-scores) |
| `tui.theme`, `tui.animations`, `tui.effort`, `tui.todo_position`, `tui.show_thinking` | | The TUI's theme, animations, remembered effort, todo list position, and whether reasoning is shown |
| `research.approval_mode` | `none` | `attended` makes every research run ask about each gated call |
| `research.subagent_review` | `false` | Runs the review after every research run |
| `research.unattended` | `false` | Research runs ask nothing, as if launched with `--unattended`. An explicit `--attended` outranks it |

## Presets

Three fixed sets of the security and tool settings -- `default` (what ships), `hardened` and `permissive` -- are picked with `--preset NAME` at launch or `/config preset NAME` in the TUI. Either **writes** the preset's values into `config.yaml` beside a `preset:` line, so the file always says what runs and later launches keep it. Edit one of those settings afterwards and the config is `custom`, starting from that preset. [Presets](Presets) has what each one sets and what hardened breaks.

## Seeing what is in force: `/doctor`

`/doctor` in either shell, or `venastine --doctor` before a launch, prints the settings this launch actually runs on and where each came from: the security posture and preset, the model, effort and context window (and whether the window is known or assumed), each provider's flags, the tool permissions and approvals now against as shipped, the tools hidden where nothing can ask, which sandbox runtimes and backends are available, the research services, and the state of the credential stores. It only reads: it makes no network call, asks nothing and prints no secret. `--doctor` also takes the launch flags it would preview, such as `--model`, `--effort` or `--ssh-target`, and is refused beside a flag that changes something, such as `--preset`.

`venastine --venastine-doctor` is the launcher's own check: the installed version, the interpreter and the paths the install uses.

## Which value wins

For the provider and model: a launch flag, then `settings.json`, then `config.yaml`'s `default_model` (or `AGENT_MODEL`). A choice made with `/model` in the TUI comes back at the next launch and wins over `settings.json` until you change the value there.

For agents, skills and MCP servers the order is the other way round: **built in, then yours, then the project's**. There, "more specific" would mean "arrived with a repository you cloned", so a project's file can never replace one of yours. A plugin's agents and skills carry the plugin's name, such as `example:checklist`, so they replace nothing.

## Changing `config.yaml` from a session

In the TUI, **`/config` on its own opens a list of every setting**, so you never need to know a name or open the file. The ones most people change come first, under their groups; **Show all settings** at the bottom opens the rest. Type in the box at the top to search by name, by what a setting does, or by a name it had before. Each row shows the value in the file and says if it was changed, waits for a restart, asks before it changes, or is overridden, and by what. Press Enter on a row to change it: a word, a number, a list or a table each get their own editor.

The same changes can be typed:

| Command | Does |
|---|---|
| `/config <key>` | Explains one, including anything that outranks it, such as an environment variable or a `settings.json` key |
| `/config <key> <value>` | Sets it, for example `/config effort medium` or `/config tools.read ask`. Typing `/config ` with the space completes names and values |
| `/config <list> add <entry>` or `remove <entry>` | Changes one entry of a list, for example `/config network_allowed_commands add uv` |
| `/config models.<model>.<fact> <value>` | Says something about a model, for example `/config models.my-model.context_window 262144` |
| `/config sites.domains.<website> <kind or score>` | Says how much to trust a website, for example `/config sites.domains.example.org 0.7`. `remove` in place of the value takes yours out again |
| `/config preset <name>` | Applies `hardened`, `permissive` or `default` at the next launch: lists every setting it is about to change, asks, then writes them all. See [Presets](Presets) |

A change is checked against the whole file before it is written, keeps every comment in `config.yaml`, and offers to relaunch, because the file is read once, at startup. A key marked AUTHORITY, one that changes what may run without asking, asks you to confirm first, naming what it permits. The one exception is `sandbox_pass_proxy`, which warns instead of asking.

Editing `config.yaml` by hand works too, and also takes effect at the next launch. [Installation](Installation#check-your-install) says where the file is for each kind of install.

**Updates keep your edits** on the GitHub installer and on npm, yarn and bun, which merge your values into the new version's file and name any they had to drop. A setting that has a new name keeps your value under it, and your file from before is kept beside the merge's own record, whose place the launch names. An old name you type into the file still works, and the launch says what it is called now. On npm, yarn and bun the one edit that can be lost is one made after your last session and never launched before the update. pnpm puts every install in a new directory and does not carry them across; see [Installation](Installation#with-yarn-bun-or-pnpm).

## The setup after an update

`/setup`, or `venastine --setup`, walks through the settings with the same list and editors as `/config`, and writes them together at the end. After an update it opens by itself only when an everyday or a security setting is new, or has a new default that you were using, and offers four choices:

1. **Keep as is:** your settings stay, and new ones are at their defaults.
2. **Review what's new:** only the settings that changed.
3. **Walk through everything:** Full setup.
4. **Start over with the shipped settings:** `config.yaml` goes back to what this version ships with, after a question that names your security settings. Your file is kept beside it. Keys, conversations and `settings.json` stay.

If another install on this computer has settings of its own, the setup's first screen offers to bring them over.

## Environment variables

| Variable | Default | Controls |
|---|---|---|
| `AGENT_WORKSPACE` | `.`, the launch directory | The file tools' and sandbox's workspace. **Setting it also makes it the project**: trust, `.venastine/`, `output/` and project memories follow it |
| `AGENT_PROVIDERS_FILE` | unset: the encrypted store | A plaintext `providers.json` to use instead of the encrypted store, which is how a deployment or a CI job hands the harness its keys |
| `AGENT_SECRETS_FILE` | `~/.config/venastine/secrets.json` | The encrypted store for the SSH and WSL secrets that `/ssh` and `/secrets` save, and the keys `/plugin key` saves |
| `AGENT_SSH_TARGETS_FILE` | `~/.config/venastine/ssh_targets.json` | The SSH backend's saved targets |
| `AGENT_ENV_FILE` | found from the launch directory | Where the tool keys' `.env` is read from |
| `AGENT_MODEL` | `claude-sonnet-5` | The built-in default model, below `settings.json` and `--model` |
| `APP_DB_PATH` | `app.db` | The database of conversations, memories and runs |
| `AGENT_OUTPUT_DIR` | `./output` | Where research runs write their folders |
| `AGENT_SANDBOX_IMAGE` | `docker.io/library/python:3.13-slim` | The sandbox's container image |
| `AGENT_SHELL` | detected: bash, or PowerShell on Windows | The shell a command on your own machine runs in |
| `AGENT_LOG_LEVEL`, `AGENT_LOG_FILE` | `INFO`, `logs/app.log` | How much is logged, and where |
| `VENASTINE_REDACT_OFF` | unset | Turns off redaction of key-shaped strings in tool output for one run. It can only weaken redaction, never strengthen it past `config.yaml` |
| `VENASTINE_MCP_ACK_FULL` | unset | `1` shows a server's raw `mcp.json` entry in its first-use prompt |

`workspace_dir` in `config.yaml` moves the workspace without making it the project; add `workspace_is_project: true` beside it for that. It ships as `.`, the folder you launch from; `./workspace` keeps the agent to a subfolder of it. Your home folder, a folder that contains it or `~/.config/venastine`, and a drive root are refused as a workspace.

*Checked against release {release} (commit `{commit}`). The README's [Configuration reference](https://github.com/YahyaHammad/Venastine-Research-Harness/blob/main/README.md#configuration-reference) is the reference.*
