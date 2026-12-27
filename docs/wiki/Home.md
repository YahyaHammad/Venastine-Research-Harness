# Venastine Research Harness

**An open-source, security-first agentic harness for large language models: a tool-using chat assistant and a ten-pass deep-research pipeline that fact-checks, critiques and scores its own claims, in your terminal or in the browser.**

It has two modes that share the same machinery:

- **Chat**: a normal tool-using assistant loop.
- **Research**: a ten-pass pipeline that writes an answer, then independently fact-checks and critiques its own claims, audits the assumptions hiding underneath them, scores every claim by a fixed formula rather than by asking the model how sure it is, and revises only what came back flagged.

It works with Anthropic, any OpenAI-compatible provider (OpenAI, DeepSeek, Groq, Mistral, local endpoints), and Google Gemini.

This wiki holds guides for people using the harness. The [README](https://github.com/YahyaHammad/Venastine-Research-Harness/blob/main/README.md) is the full reference, and [AGENTS.md](https://github.com/YahyaHammad/Venastine-Research-Harness/blob/main/AGENTS.md) is where to start if you want to work on the code.

## Start here

- **[Installation](Installation)**: install from GitHub, npm, yarn, bun, pnpm or a clone, then update or remove it.
- **[Getting Started](Getting-Started)**: the first launch, connecting a model, and your first chat and research run.

## Using it

- **[Using the TUI](Using-the-TUI)**: typing, reading and copying, the sidebar, and the keys.
- **[Models and Providers](Models-and-Providers)**: the encrypted key store, `/connect` and `/providers`, every entry field, local servers, models for different jobs, reasoning effort, and slow or failing providers.
- **[Research Runs](Research-Runs)**: asking a good question, the ten passes, tiers and scores, watching a run, its output and claim graph, the sources it could not read, resuming one that stopped, and comparing runs.
- **[Conversations and Memory](Conversations-and-Memory)**: threads, how long conversations are condensed, summaries, and durable memory.
- **[Usage and Limits](Usage-and-Limits)**: the token figures, `/usage`, a spending cap, network limits, and the ceilings that are always on.
- **[Studies](Studies)**: putting your own questions to the pipeline and to a matched agent, and having the answers graded blind.
- **[Scripting and the CLI](Scripting-and-the-CLI)**: running it from a script, a scheduled job or CI, what changes when nobody can answer, and the exit codes.

## Tools and permissions

- **[Tool Permissions](Tool-Permissions)**: every tool the model can call, what it does, whether it is on, and when it asks you first.
- **[Shell and Sandbox](Shell-and-Sandbox)**: turning on the shell, its approval modes, where each command runs, running commands on your own machine, setting up an SSH target, and background sessions.
- **[Presets](Presets)**: `hardened`, `permissive` and the shipped default, picked before launch, what each sets and breaks, and what `custom` means.
- **[MCP Servers](MCP-Servers)**: connecting third-party tools through the Model Context Protocol.
- **[Plugins](https://github.com/YahyaHammad/Venastine-Research-Harness/blob/main/docs/PLUGINS.md)**, in the repository: installing skills, agents and tools other people wrote, and writing your own.

## Making it yours

- **[Writing Agents and Skills](Writing-Agents-and-Skills)**: the file format, every field, background subagents, and worked examples.
- **[Configuration](Configuration)**: which file holds what, seeing what is in force with `/doctor`, which value wins, `/config`, and the environment variables.

## Understanding it

- **[How It Works](How-It-Works)**: a short tour of the loop, the research pipeline, the safety layers and where your data lives, for anyone curious and for a chatbot explaining the harness.

## When something goes wrong

- **[Troubleshooting and FAQ](FAQ)**: common problems, how to fix them, and what to gather before you report a bug.

## Try it without installing

The same harness runs in your browser on a [Hugging Face Space](https://huggingface.co/spaces/SolenopsisCampo/VenastineHarnessDemo) and a [ModelScope Studio](https://www.modelscope.ai/studios/Venastine-Research/VenastineHarnessDemo). Each tab gets its own session, deleted when the tab closes. Connect a model there with `/connect huggingface` or `/connect openrouter`. The shared demo takes no pasted key and does not offer the file and shell tools.

## Getting help

- **A bug, a missing feature, or a doc that is wrong:** [open an issue](https://github.com/YahyaHammad/Venastine-Research-Harness/issues/new/choose) and pick the form that fits.
- **A security vulnerability:** do not open a public issue. Follow [SECURITY.md](https://github.com/YahyaHammad/Venastine-Research-Harness/blob/main/docs/SECURITY.md) to report it privately.
- **Contributing:** read [CONTRIBUTING.md](https://github.com/YahyaHammad/Venastine-Research-Harness/blob/main/docs/CONTRIBUTING.md) first.

*Checked against release {release} (commit `{commit}`), as was every page here. Where a page and the README disagree, the README is the reference.*
