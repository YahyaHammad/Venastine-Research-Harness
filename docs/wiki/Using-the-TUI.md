# Using the TUI

The TUI is the full-screen shell over the same harness the line-based CLI runs. This page covers launching it, typing, reading and copying, what the sidebar shows, and the keys. The [README's command table](https://github.com/YahyaHammad/Venastine-Research-Harness/blob/main/README.md#the-tui) lists every slash command in full.

## Launching it

```bash
venastine --tui
```

Launch it from your project folder, as [Getting Started](Getting-Started#run-it-from-your-project-folder) explains. These flags work with it:

| Flag | Effect |
|---|---|
| `--provider`, `--model` | Use this provider and model for this launch, without changing what `/model` remembered |
| `--effort <level>` | Use this reasoning effort for this launch, over `tui.effort` and `effort` in `settings.json` |
| `--thread <id>` | Open that conversation, its history replayed first |
| `--ref <id>` | Attach another conversation's summary as standing context. Repeatable, up to three |
| `--trust-project` | Trust the project without asking, printing what it trusts |
| `--preset <name>` | Write a [preset](Presets) into `config.yaml` and run on it; later launches keep it |

The flags for one-off jobs are refused with `--tui`, and the error names the slash command to use inside instead: a research query or `--mode research` (`/research`), `--resume` (`/research --resume`), `--research-settings`, `--compare-runs`, `--sweep-constants`, `--model-table` and `--study` (`/research --settings`, `--compare`, `--sweep`, `--models` and `--study`), `--memories`, `--forget`, `--summary`, `--secrets`, `--ssh` (`/ssh`), `--doctor` (`/doctor`), and `--init` with its options (`/init`).

## Typing

- **Enter** sends. **Ctrl+J** starts a new line; **Shift+Enter** does too in terminals that can send it (kitty, ghostty, WezTerm), and elsewhere it arrives as a plain Enter. The box wraps and grows to four lines as you type.
- **Ctrl+Up** and **Ctrl+Down** bring back the prompts you sent this session. An edit you make to a recalled prompt is kept as your draft.
- **`/`** opens the command list above the prompt, narrowing as you type. Arrows move the highlight, **Enter** or **Tab** fills the command in without sending it, so you can add arguments, and **Escape** puts the list away. An unknown command is an error, never a chat turn.
- **`@`** completes a file or folder from the project, by name or path. Names with spaces are quoted, as `@"docs/my notes.md"`. A mention tells the model what to look at; it does not attach the file, and the [file tools' permissions](Tool-Permissions#file-tools) still apply. Ignored paths are hidden unless you run `/mentions ignored on`.
- **Shift+Tab** switches to the next agent in `agent_cycle` in `config.yaml` (default, then `plan`, then `build`, as shipped).

## While a turn runs

The prompt's border shows the turn's time and an estimated `~tok/s`, and while the model has sent nothing yet, `waiting 1m05s`. Once a stream has been quiet for ten seconds it shows `last byte 14s` instead. When the turn ends, a line under the answer says how long it took and, where the provider reports it, how many tokens came out and how fast.

- **Escape stops the turn.** A tool call already running finishes first, and a model call already waiting has to come back before the turn ends, so the transcript says `stopping` at once.
- **The box stays editable,** but a message sent before the turn ends is refused (`Still working`) and left in the box.
- **The commands that spend money, switch models or change providers** (`/compact`, `/summary`, `/research`, `/init`, `/model`, `/submodel`, `/fallback`, `/critic`, `/embedder`, `/connect`, `/disconnect`, `/providers`, `/grill-me`) refuse until the turn ends.
- **While the model waits on a background session,** you can send a message and it gets a turn of its own; see [Shell and Sandbox](Shell-and-Sandbox#background-sessions).

## Reading and copying

**Answers are rendered:** tables become grids, headings and bold take weight, code is highlighted, and a list item that wraps stays under its own text. A line indented four spaces or more is left exactly as written. Block quotes, horizontal rules and heading levels are not rendered. Every finished `write` or `edit` shows its diff.

**Scroll up and the transcript stays where you put it** while output keeps arriving. Its bottom border counts the new lines below you, and scrolling back to the bottom, or sending anything, follows the output again.

**Drag over the transcript to select, and Ctrl+C copies the selection**, as the rows are drawn. Ctrl+C over a selection never counts towards quitting.

**`/copy` copies source text** without scrolling to it:

| Command | Copies |
|---|---|
| `/copy` or `/copy last` | The last answer, as the Markdown the model wrote |
| `/copy report`, `/copy claims` | The research report, or the claims. Under `report_style: draft-first` the report is the annotated draft |
| `/copy conversation` | The exchange alone: your turns, the answers, the reasoning, the tool calls and the diffs |
| `/copy all` | Everything on screen, the harness's own lines included, plus the report and the claims |

Some terminal multiplexers drop clipboard writes silently and the harness cannot tell, so add `--file <path>` to write to a file instead. **Shift+drag** bypasses the TUI and lets your terminal select natively.

**A link shows where it goes.** Only the URL itself is clickable, and **Ctrl+click** opens it, for `http` and `https` addresses in plain ASCII. A lookalike address in non-Latin characters, an address with a username before its host, and an address the harness rewrote to hide a secret still show and copy, but will not open on a click.

## Opening what happened

- **Ctrl+click the name on a tool line** to read what it did: a `spawn_subagent` line opens that agent's run, and a `shell_background`, `shell_monitor` or `shell_interactive` line opens that session, with its command, why it was started, what it printed and how it ended.
- **Click a row in the sidebar** to open a research pass, a subagent or a session, running or finished. A running one streams into the view as it arrives.
- **Ctrl+G** lists the runs going on right now and opens one from the keyboard.
- **Escape** goes back to the conversation.

## The sidebar

From the top, each part appearing once it has something to show:

| Part | Shows |
|---|---|
| Preset | The [preset](Presets) this launch runs, `hardened`, `permissive` or `custom (from ...)`; hidden for the shipped default |
| Badge | Any security setting weaker than the shipped default, such as a shell approval mode that asks less than `tiered`, commands allowed on your own machine, the WSL or SSH backend, a writable `.git` or a container protection turned off, for the whole session |
| Agents | The active agent and subagents as a tree, running ones spinning, then the five most recent finished ones marked ☑ or ☒ |
| Sessions | Running background sessions, then the five most recent finished ones, marked `☑` (exit 0), `☒` with the exit code, `killed`, `timed out` or `failed` |
| Usage | `usage · ctx 40k/200k (fold 180k) · billed 118k`: the conversation's size against the model's window and the point where it is condensed, and what it has billed. `~` and `estimated` mark a size no call has measured yet, as right after a fold. See [Usage and Limits](Usage-and-Limits) |
| Network | Each network meter you turned on, against its ceiling |
| Todo | The checklist the model keeps, unless `tui.todo_position` in `settings.json` puts it at the `top` or `bottom` of the transcript |
| Research | The passes of a running or finished run, a running tally of tiers, and at its foot the run's time, calls and tokens |

## Keys

| Key | Action |
|---|---|
| **Enter** | Send |
| **Ctrl+J**, **Shift+Enter** | New line |
| **Ctrl+Up**, **Ctrl+Down** | Previous or next prompt from this session |
| **Shift+Tab** | Next agent in `agent_cycle` |
| **Escape** | Stop the running turn; close a view; dismiss the command list |
| **Ctrl+T** | Thread picker |
| **Ctrl+L** | Claims view |
| **Ctrl+G** | Runs going on now |
| **Ctrl+B** | Stop a background session, after asking which |
| **Ctrl+C** | Copy a selection; otherwise press twice to quit |
| **Ctrl+Q** | Quit at once, from anywhere, even under a dialog |
| **Ctrl+click** | Open a link, a subagent's run or a session |

`/quit`, `/exit` and `/bye` also quit.

## What it remembers

| Remembered for the next launch | This session only |
|---|---|
| `/model`, `/critic`, `/embedder`, `/submodel`, `/fallback`, `/window`, `/theme` | `/effort`, `/thinking`, `/trigger`, `/mentions ignored on` |

The remembered choices live in files of their own in `~/.config/venastine/`, never in `settings.json`. For `/model` and `/theme`, editing `default_provider`, `default_model` or `tui.theme` in `settings.json` later makes the file win again. To make a session-only choice stick, set it in `settings.json`: `tui.effort`, `tui.show_thinking`, `tui.theme` (one of fourteen themes), and `tui.animations` to turn off the raven and transitions.

## Commands the CLI does not have

The CLI has most commands. These are the TUI's alone: `/connect`, `/disconnect`, `/providers`, `/config`, `/copy`, `/critic`, `/embedder`, `/research`, `/init`, `/kill`, `/secrets`, `/setup`, `/ssh`, `/theme`, `/thinking`, `/trigger`, `/window` and `/mentions`. The CLI's `/help` lists each one and where to find it instead, such as a launch flag. The CLI has one the TUI lacks, `/call`, which lists the conversation's tool calls and shows one in full, its answer to ctrl+clicking a tool line.

*Checked against release {release} (commit `{commit}`). The README's [The TUI](https://github.com/YahyaHammad/Venastine-Research-Harness/blob/main/README.md#the-tui) section is the reference.*
