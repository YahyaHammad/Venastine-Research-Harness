# Scripting and the CLI

`venastine` with no `--tui` is the line-based CLI. It's the default, it has most of the TUI's commands, and it's the shell to use from a script, a scheduled job or CI. This page covers running it with nobody at the keyboard. In a clone, `python main.py` takes the same flags.

## Running from a script

Launch it from the project folder, as you would by hand. The folder you start in is the project and the workspace, and the harness's own install folder is refused as one (exit code 2).

```bash
cd ~/my-project
venastine --mode research --unattended "does the claim about X hold up?"
```

A research run writes `output/<run_id>/` in that folder, with `report.md` and each pass's output beside it. Its last line names the run's id, which `venastine --resume <id>` picks up if the run stops.

## What changes when nobody can answer

The harness checks whether stdin is a terminal. When it isn't, every question it would ask has a fixed answer instead, and **no question ever counts as a yes**:

- **Project content** (`.venastine/` and `AGENTS.md`) is skipped with a notice, unless you pass `--trust-project`.
- **A user-level MCP server added since the last launch** is skipped and named.
- **Tools that need your approval are hidden from the model** rather than offered and refused. That includes `fetch_url` for an address the model composed itself.
- **The review** records its findings and applies none.
- **`--grant`** prints the tools it could grant rather than asking. Use `--grant-tools` with their names instead.
- **`--init`** reports what it would write and writes nothing.

On Windows, a stdin redirected from `NUL` counts as no terminal too.

Stdin is read through one channel for the whole session, so lines you pipe in go to the prompts in order. In chat mode, a query given on the command line is the first message, and the chat continues on the lines that follow.

## Flags for unattended work

| Flag | What it does |
|---|---|
| `--mode research "query"` | Runs the ten-pass pipeline on the query |
| `--unattended` | Asks nothing for the whole run: gated tools stay hidden, review findings are recorded but not applied, and the questions about sources it couldn't read are skipped |
| `--grant-tools a,b` | Lets the run use the named tools without asking. Only tools with no per-call check can be granted, which in practice means MCP tools and plugins' tools that are not marked hazardous. `spawn_subagent`, `remember` and `write_project_doc` never can |
| `--scout` | Stops after Pass 1, listing the sources the draft couldn't read and the folder to put them in. `--resume` carries on once you've added them |
| `--resume [id]` | Picks up a stopped or scouted run without redoing finished passes. With no id, it lists the runs it can resume |
| `--trust-project` | Trusts this project's `.venastine/` and `AGENTS.md`, printing what it trusts |
| `--provider`, `--model`, `--effort` | Choose the model for this launch |
| `--study run <case-file>` | Runs a study's cases. See [Studies](Studies) |

## Settings from a script

`venastine --set max_steps=100 --set effort=medium` writes settings to `config.yaml` and exits, all of them or none. It takes what `/config` takes. A setting that decides what may run without asking is refused, because nobody is there to confirm it: use `--preset` for those.

The [README's flag reference](https://github.com/YahyaHammad/Venastine-Research-Harness/blob/main/README.md#cli-flag-reference) lists every flag, and which combinations are refused.

## Keys where nobody can type a passphrase

The encrypted key store opens with your OS keystore, or with a passphrase where there's none. A job that can't type a passphrase can name a plaintext provider file instead, with `AGENT_PROVIDERS_FILE=/path/to/providers.json`. Start from `providers.json.example`, keep the file outside the project folder, and treat it like any other secret. Without either, provider keys aren't available for that run, and the launch says so.

## Exit codes

| Code | Means |
|---|---|
| `0` | It worked |
| `1` | It ran and failed, such as a failed pipeline, a memory id that doesn't exist, or nothing to summarise |
| `2` | The command line was wrong, or the launch was refused, such as being started from the harness's own folder |

`--help` and a mistyped flag create nothing: no database and no log folder.

## How this works

Every check for "is someone at a terminal" goes through one function in `main.py`, so a new prompt can't treat a pipe or `NUL` as a person. The README's [The CLI reads stdin exactly once](https://github.com/YahyaHammad/Venastine-Research-Harness/blob/main/README.md#the-cli-reads-stdin-exactly-once) explains why every prompt shares one reader, and [Headless means unable to ask](https://github.com/YahyaHammad/Venastine-Research-Harness/blob/main/README.md#headless-means-unable-to-ask-not-not-a-gui) explains why hidden beats refused.

*Checked against release {release} (commit `{commit}`). The README's [CLI flag reference](https://github.com/YahyaHammad/Venastine-Research-Harness/blob/main/README.md#cli-flag-reference) is the reference.*
