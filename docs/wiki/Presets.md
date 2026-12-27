# Presets

The settings the harness ships with are a balance: safe enough to leave on, and loose enough to work with the projects and setups you already have. Two presets sit beside them, and you pick one **before launch**, without editing `config.yaml` key by key:

| Preset | For | In short |
|---|---|---|
| `default` | Everyone, to start with | The shipped settings: read, write, edit and shell off until you turn them on |
| `hardened` | People who take security seriously, on a fresh setup | Every protection that ships off because it can break a setup, turned on. Every shell command, write and edit asks first |
| `permissive` | People who were going to turn the file and shell tools on anyway | Read, write, edit and shell on, contained commands run without asking. Commands on your own machine stay off |

## Picking one

```bash
venastine --preset hardened
venastine --preset permissive
venastine --preset default      # back to the shipped settings
```

(`python main.py --preset ...` from a clone.) It works the same with `--tui`. Inside the TUI, `/config preset hardened` does the same thing for your next launch: it asks first and lists every setting it is about to change.

**A preset sticks.** It is written into `config.yaml` -- every setting it covers, plus a line saying `preset: hardened` -- so the next launch, with no flag, runs on it too. You only pass the flag again to switch.

**`config.yaml` always says what runs.** There is no hidden layer: open the file after `--preset hardened` and you see `shell_approval_mode: always`, `sandbox_run_as_user: true` and the rest.

## What each preset sets

A preset covers the security and tool settings, and nothing else: your model, your classifier, your critic and embedder, your limits and every other setting stay as they are.

| Setting | `default` | `hardened` | `permissive` |
|---|---|---|---|
| `shell_approval_mode` | `tiered` | `always` | `contained` |
| `sandbox_run_as_user` | off | **on** | off |
| `sandbox_drop_capabilities` | off | **on** | off |
| `sandbox_read_only_root` | off | **on** | off |
| `sandbox_max_disk_growth_mb` | `0` (no cap) | **`4096`** | `0` |
| `sandbox_max_file_mb` | `0` (no cap) | **`1024`** | `0` |
| `sandbox_no_new_privileges`, `sandbox_drop_mknod_setfcap` | on | on | on |
| `sandbox_min_free_disk_mb` | `1024` | `1024` | `1024` |
| `allow_host_backend`, `allow_insecure_sandbox_fallback`, `auto_approve_host_commands`, `allow_unisolated_host_commands` | off | off | **off** |
| `allow_wsl_backend`, `auto_approve_wsl_commands`, `allow_ssh_backend` | off | off | off |
| `sandbox_pass_proxy` | off | off | off |
| `allow_git_writes` | off | off | **on** |
| `file_link_escape` | `ask` | **`refuse`** | `ask` |
| `file_outside_warning` | off | **on** | off |
| `file_hook_write` | `ask` | **`refuse`** | `ask` |
| `redact_tool_outputs` | on | on | on |
| `tool_permissions`: `read`, `view_image`, `write`, `edit`, `shell` | off | off | **on** |
| `tool_permissions`: `shell_background`, `shell_monitor`, `shell_interactive`, `shell_input` | off | off | **on** |
| `tool_approvals`: `write`, `edit` | off | **on** | off |

[Shell and Sandbox](Shell-and-Sandbox) explains the approval modes and the container settings; [Tool Permissions](Tool-Permissions) explains each tool.

## What hardened breaks

Each protection hardened adds ships off because it was measured to break something ordinary:

- **The container runs as you, not root**, with **no capabilities** and **its own files read-only**. So `chown` fails, a file an earlier root command made cannot be changed, and `pip install` into the image fails. A virtual environment in the workspace or in `/tmp` works.
- **A command is stopped once it has used 4,096 MB of disk**, and **no file it writes may grow past 1,024 MB**. A large download or install can be stopped part way.
- **Every shell command asks first**, read-only ones included, and so does every `write` and `edit` once you turn those tools on.
- **The file tools refuse a path a link leads out of the workspace**, and **a `write` or `edit` to a file git runs at a commit** (a hooks folder, `.husky`, a pre-commit or lefthook configuration). Every question about a path outside the workspace carries a warning. See [Tool Permissions](Tool-Permissions#file-tools).

That is why it suits a fresh setup better than a project that already depends on root in the container.

**Nothing is refused at launch.** Which of these a project trips over depends on the project, so instead, when a command fails the way one of these protections makes commands fail, its result ends with a line like this:

```text
Hardening may explain this: sandbox_read_only_root is on (the hardened preset sets it), so the
container's own files are read-only, so installing into the image and writing the home folder fail;
write in the workspace or /tmp instead -- a venv there works. To relax it, set
sandbox_read_only_root: false in config.yaml (in the TUI, /config sandbox_read_only_root false)
and relaunch.
```

The model reads that line too, so it can work around the protection or tell you which one to relax.

## Changing one setting: `custom`

Presets are fixed, but you are not stuck with all of one. Change any setting a preset covers -- by editing `config.yaml` or with `/config` -- and your config becomes **`custom`**, starting from the preset you had:

```text
[preset] custom (from hardened: 1 key differs -- tool_permissions.shell). config.yaml is run as it
stands; --preset hardened puts every one of those keys back.
```

A custom config runs exactly as `config.yaml` says, and keeps every hardened setting you did not change. `--preset hardened` puts all of them back.

## Seeing which one is in force

- **Every launch** prints a `[preset]` line: the preset, what hardened breaks, or, for a custom config, which preset it started from and which settings differ.
- **The TUI's sidebar** shows the preset above the security badge, for anything but the shipped default.
- **`/config preset`** says the current state and what each preset sets, and `/config <setting>` says what your preset sets for that setting.

`permissive`'s `contained` approval mode and writable `.git` also appear on the **reduced security** badge, as they would if you had set them by hand.

## Good to know

- **A project cannot pick a preset for you.** A project's `.venastine/settings.json` is refused if it names one, because a project's settings outrank yours and a cloned repository must not be able to turn the shell on.
- **Updates keep your preset.** When an update adds a new setting to the presets, an install on `hardened` gets hardened's value for it, not the shipped default. If an update changes what a preset sets for a setting you already have, your config shows as `custom` naming that setting, and `--preset hardened` applies the new value.
- **Every preset turns the SSH backend off**, so `--ssh-target` is refused beside `--preset`.
- **An install you cannot write** (a global npm prefix owned by root, say) refuses `--preset` and starts nothing, rather than running a preset `config.yaml` does not hold.

*Checked against release {release} (commit `{commit}`). The README's [Presets](https://github.com/YahyaHammad/Venastine-Research-Harness/blob/main/README.md#presets-hardened-permissive-and-the-shipped-default) section is the reference.*
