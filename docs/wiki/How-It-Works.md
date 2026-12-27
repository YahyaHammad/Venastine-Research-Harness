# How It Works

This page is a short tour of the machinery: what happens when you send a message, how a research run decides how sure to be, and what stands between the model and your machine. You don't need it to use the harness. It's here for people who want to know what they're running, and for a chatbot explaining the harness to someone. Each section links to the full reference.

## One loop, two modes

Chat and research share one loop. It sends the conversation to the model, runs the tools the model asks for, feeds back the results, and repeats until the model answers without calling a tool. It also stops when it reaches its step ceiling (250 by default) or a `max_token_budget` you set.

- **Chat** is that loop with you at the keyboard.
- **Research** runs the same loop once per pass, each pass in a fresh conversation of its own.

The loop lives in `core/loop.py`, and `core/client.py` is the one place that knows each provider's wire format. Anthropic, any OpenAI-compatible endpoint (OpenAI, DeepSeek, Groq, Mistral, a local Ollama) and Google Gemini all go through it, so the rest of the code never sees a provider's shape.

## The research pipeline

A query goes through ten passes. Each pass starts with a clean conversation and hands the next one distilled JSON, never its raw history, so a later pass can't be talked into agreeing with an earlier one by reading how it argued.

1. **Plan, then answer.** Pass 0 plans what needs establishing, and Pass 1 writes a first full answer.
2. **Break it into claims.** Pass 2 splits the answer into separate claims that can each be checked.
3. **Check each claim three ways.** Pass 3a looks for real sources, Pass 3b attacks each claim on its merits, and Pass 3c and Pass 4 look for what the answer never addressed and what it took for granted.
4. **Score by formula.** Pass 5 gives every claim a confidence score and a tier, using a formula in `core/reasoning/confidence_scoring.py`. No model takes part in this step, so the model never grades its own work.
5. **Fix only what was flagged.** Pass 6 rewrites the flagged claims and checks them again, a set number of times at most.
6. **Write the report** from the tiered claims.

Six of the stages, including the scoring and every routing decision, are plain Python with no model call. A run is saved after every pass, which is why one that stops can be resumed without redoing finished passes. [Research Runs](Research-Runs) covers what you see and get out.

## What stands between the model and your machine

The harness assumes that anything the model reads, whether a web page, a file or a tool's output, may be trying to steer its next tool call. Five layers answer that.

- **Permissions: stricter always wins.** Whether a tool may run at all is decided by AND across the global config and every active agent and skill. Whether one call asks you first is decided by OR. So an agent or skill that arrives with a cloned repository can add a question but can never remove one. [Tool Permissions](Tool-Permissions) lists what each tool does by default.
- **The sandbox.** Shell commands are classified before they run. Most run in a Docker container with the network off, and a command that reads outside the workspace asks first. [Shell and Sandbox](Shell-and-Sandbox) has the tiers and approval modes.
- **Content policy, both ways.** A tool call whose arguments hold something key-shaped, or a blocked address, is refused rather than rewritten. Anything key-shaped in a tool's output becomes `[REDACTED]` before it reaches the model, the transcript, the database or the log. `fetch_url` checks every address and every redirect, and asks first about an address the model composed itself.
- **Untrusted projects.** A cloned repository's `.venastine/` folder and `AGENTS.md` aren't loaded until you've seen them and said yes, and that yes is tied to their content, so a change asks again.
- **Plugins.** Each one is scanned, and shown to you with everything it adds, before it installs. Its tools run in a container of their own, with no workspace and no network until you allow them in that project. The [plugin guide](https://github.com/YahyaHammad/Venastine-Research-Harness/blob/main/docs/PLUGINS.md) says what is enforced and what is not yet.

**When nothing can ask you, the answer is no.** In a piped or unattended run, tools that would need your approval are hidden from the model rather than offered and refused. A tool you granted before the run stays visible, because the grant already answered the question.

## Where your data lives

Everything is kept on your machine. What leaves it is what you send to your model provider, the searches and pages the tools request, what goes to any MCP server you connect, and what a plugin you install sends. There's no telemetry.

- **Conversations, research runs and memories:** one SQLite database, `app.db`. An npm or installer install keeps it under `~/.config/venastine/`.
- **Research output:** each run's report, claims, sources and trace go in a folder under `output/`, beside the work that produced it.
- **Keys:** model provider keys are in an encrypted store, `providers.db`, unlocked by your OS keystore or a passphrase. The shell backends' passwords, and the keys you give plugins, are in `secrets.json`, under a master passphrase you type. Tool keys, such as a GitHub token, go in `.env`.
- **The log:** `logs/app.log`, with key-shaped strings redacted.

`venastine --venastine-doctor` prints where this install keeps each of them. [PRIVACY.md](https://github.com/YahyaHammad/Venastine-Research-Harness/blob/main/docs/PRIVACY.md) lists every file, what leaves your machine and how to delete it.

## Going deeper

The reasons behind each layer are recorded beside the code:

- **[README: Security model](https://github.com/YahyaHammad/Venastine-Research-Harness/blob/main/README.md#security-model)** explains each rule and the bug that led to it.
- **[README: How the research pipeline works](https://github.com/YahyaHammad/Venastine-Research-Harness/blob/main/README.md#how-the-research-pipeline-works)** gives the confidence tiers and how sources are scored.
- **[ARCHITECTURE.md](https://github.com/YahyaHammad/Venastine-Research-Harness/blob/main/docs/ARCHITECTURE.md)** says what each file is responsible for and traces a chat turn from end to end.
- **[AGENTS.md](https://github.com/YahyaHammad/Venastine-Research-Harness/blob/main/AGENTS.md)** lists the rules anyone changing the code must keep.

*Checked against release {release} (commit `{commit}`). The README's [Security model](https://github.com/YahyaHammad/Venastine-Research-Harness/blob/main/README.md#security-model) section is the reference.*
