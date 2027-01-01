# Tool Permissions

The model works by calling tools: searching the web, reading a file, running a command. This page explains every built-in tool, whether it is on when you install, and when it stops to ask you first.

## Two questions, asked in order

Every tool call has to pass two separate checks, and they never blend into one score:

1. **May this tool be called at all?** That is its word under `tools` in `config.yaml`: a tool that says `disabled` is never offered to the model, and nothing else can switch it back on: not an agent, a skill, a project's `settings.json` or an environment variable.
2. **Does this call need you to approve it?** `ask` always asks and `allowed` does not, plus a per-call check for the tools whose risk depends on their arguments (the file tools and the shell).

The rule that ties them together is **stricter always wins**. An agent or a skill can narrow the tools the model may use and add approval prompts, but it can never remove one. That matters because agents and skills can arrive inside a repository you cloned.

## Changing a permission

In the TUI, type `/config`, search for the tool and pick a word. Or type it, and confirm once the question names what the key permits:

```text
/config tools.read allowed
/config tools.web_search ask
```

`shell`, `shell_background`, `shell_monitor` and `shell_interactive` take only `disabled` or `allowed`, because `shell_approval_mode` decides when they ask. You can also edit `tools` in `config.yaml` by hand. [Installation](Installation#check-your-install) says where that file is. Either way the change applies **at the next launch**: the harness reads these settings once, at startup, so nothing running in a session can change them. `/config` offers to relaunch for you.

**To change many at once, use a preset.** `--preset permissive` turns on `read`, `view_image`, `write`, `edit`, `shell` and the four shell-session tools; `--preset hardened` and `--preset default` put them back to `disabled`. A preset writes the same words, so `/config` shows what it set. See [Presets](Presets).

Moving a tool to `ask` adds a prompt and is always safe. Moving it to `allowed` removes a prompt you would otherwise see, so think about what the tool can do first; the sections below say.

## What "asks you" means

When a call needs approval, the harness shows you the tool and its arguments and waits for your yes or no. What a model, a tool or a file wrote is shown without its terminal control sequences, and in the TUI a question you answer says how many it removed, because something in the call tried to redraw the prompt. When nothing can ask you (a piped CLI run, or an unattended research pass), the tools that need approval are **not offered to the model at all**, rather than offered and refused. Being unable to ask is never treated as permission to proceed.

## Every tool at a glance

**On** means switched on in a fresh install. **Asks** is the shipped approval behaviour.

| Tool | What it does | On | Asks |
|---|---|---|---|
| `web_search` | Searches the web | yes | no |
| `fetch_url` | Reads a web page or PDF by URL | yes | only an address the model composed, or one given with `https` that it asks for with `http` |
| `arxiv_search` | Searches arXiv for papers | yes | no |
| `citations` | Lists a paper's references, or the works that cite it, from OpenAlex | yes | no |
| `get_time` | Tells the model the current date and time (UTC) | yes | no |
| `read_source` | Reads a file you supplied to a research run | yes | no |
| `symbolic_math`, `linear_algebra`, `probability_stats`, `discrete_math`, `logic`, `geometry` | Exact maths | yes | no |
| `read` | Reads a file | **no** | outside the workspace |
| `view_image` | Looks at an image file | **no** | outside the workspace |
| `write` | Creates or overwrites a file | **no** | outside the workspace |
| `edit` | Replaces one exact span of text in a file | **no** | outside the workspace |
| `shell` | Runs a command | **no** | by [approval mode](Shell-and-Sandbox) |
| `shell_background`, `shell_monitor` | Start a command that keeps running | **no** | by approval mode |
| `shell_interactive` | Opens a shell the model can type into | **no** | by approval mode |
| `shell_input` | Types a line into that open shell | **no** | no (see below) |
| `shell_sessions`, `shell_output`, `shell_kill` | List, read and stop this conversation's sessions | yes | no |
| `ask_user` | Asks you a question | yes | no |
| `todo_write` | Keeps a visible checklist | yes | no |
| `pin`, `unpin` | Protects recent turns from being summarised, or releases them | yes | no |
| `load_skill` | Reads a skill's full instructions | yes | no |
| `read_project_doc` | Reads one of the project's docs | yes | no |
| `write_project_doc` | Writes one of the project's standard docs | yes | **always** |
| `remember` | Saves a fact for future conversations | yes | **always** |
| `forget` | Deletes one of its own memories | yes, once `forget_memories` is on | **always** |
| `spawn_subagent` | Hands a task to another agent | yes | **always** |
| MCP tools (`mcp__<server>__<tool>`) | Whatever the server provides | yes | **always**, unless the server is set to auto-approve |
| A plugin's tools (`plugin__<plugin>__<tool>`) | Whatever the plugin provides | yes, once you install it | **always**, unless you set the plugin to `auto`; a call the plugin marks hazardous asks even then |

## Web and research tools

On, and they do not ask, with one exception for `fetch_url` below. They only read public information, or files you gave a research run, and the harness checks every request.

- **`web_search`** searches the web for current information.
- **`fetch_url`** returns a page's readable text, without the site's menus, banners and scripts. Links are marked `[L1]`, `[L2]` with their URLs listed beside the text, and a PDF's text comes back page by page. A long document is read 10,000 characters at a time. Every URL is checked before the request and again at every redirect: addresses on your own network, loopback, and the cloud metadata address are refused, and so is any domain on the blocked list. Downloads are capped at 2 MB for a page and 32 MB for a PDF (`fetch_max_html_mb` and `fetch_max_pdf_mb`). It reads each site's `robots.txt` first and refuses a page it disallows for this harness (`venastine-research-harness`) or for every crawler, naming the rule; a `robots.txt` that answers with a server error, or not at all, keeps the site refused for a minute, and a missing one refuses nothing. `respect_robots_txt: false` in `config.yaml` turns the check off.
- **`fetch_url` asks about an address the model composed.** An address that appeared exactly in what you wrote, in a search or arXiv result, in a page it fetched or in a file you supplied runs unasked. Any other address asks, saying first that the model composed it, because a composed address can carry what the conversation holds out to the site in its query string. An address you or a page gave with `https` asks too when the model asks for it with `http`, because the request and the page would travel unencrypted. Where nobody can answer, as in an unattended research pass, it is refused, and the model is told to fetch addresses exactly as a result or a page gave them.
- **`arxiv_search`** searches arXiv by keyword and category, and returns titles, authors, abstracts, dates and PDF links. It keeps arXiv's limit of one request every three seconds, one at a time, across every harness window on your machine.
- **`citations`** lists a paper's references, or the works that cite it, from OpenAlex, best first and up to 50 at a time. It takes a DOI, an arXiv id, an OpenAlex id or an address, and is on whether or not `scholar_lookup` is. It sends `OPENALEX_API_KEY` when you have one; without one, OpenAlex's daily budget is shared with everyone on your network's address. Its links count as given addresses, so `fetch_url` opens them without asking.
- **`get_time`** returns the current date and time in UTC.
- **`read_source`** reads the files you put in a research run's `supplied/` folder, a page of 10,000 characters at a time, as the harness read them when you answered the run's question. It takes a file's name, never a path, opens nothing itself, and is offered only to a run that has such files. See [Research Runs](Research-Runs#putting-files-in-supplied).

**Requests are paced per site.** Every other request a tool sends waits one second after the start of the last one to the same site (`site_request_gap_s`; 0 turns it off), across every window and subagent on your machine. Pages you fetch stay subject to their sites' terms, and a site's terms beyond `robots.txt` are not something the harness can read. It does not bypass paywalls.

## Maths tools

`symbolic_math`, `linear_algebra`, `probability_stats`, `discrete_math`, `logic` and `geometry`. On, and never ask. They are pure calculations on their arguments: algebra and calculus, matrices, statistics and distributions, number theory and combinatorics, propositional logic, and classical geometry. Results are exact unless the model asks for a number.

Each call runs in a separate process that is stopped after 20 seconds (`tool_compute_timeout_s`), with CPU and memory ceilings on Linux, so a call on a huge number cannot hang the turn. When one is stopped, the model is told which tool and which limit, so it can ask for something smaller.

## File tools

`read`, `view_image`, `write` and `edit` are **off in a fresh install**, and only you can turn them on, in `config.yaml`.

Once on, each call is decided by its path:

- **Inside the workspace:** runs without asking. The workspace is the directory you launched from, unless you set `AGENT_WORKSPACE` (which also makes it the project) or `workspace_dir` in `config.yaml`. Your home folder, a folder that contains it, a folder that contains `~/.config/venastine` and a drive root are refused as a workspace. While `shell` or a tool that starts a shell session is on, a path written the way the container sees it, `/workspace/notes.md`, means that file in your workspace, so the model can use the name a command printed.
- **Outside the workspace:** asks every time, including the rest of your project when the workspace is a subfolder of it. `file_outside_warning: true` in `config.yaml` puts a warning on every such question.
- **Inside the workspace, but a link leads out of it:** a path is judged by where it really leads, so one that a symlink takes outside the workspace (a link a cloned repository carries, say) asks too, and the question warns that it is a link and names the file it reaches. `file_link_escape: refuse` refuses such a path instead.
- **Any path through a `.venastine` folder:** refused outright, wherever it is, even through a symlink or a hard link. That folder holds the agents, skills and MCP server definitions that feed your future sessions, so a tool must not rewrite it.
- **A `write` or `edit` under `.git`:** refused unless `allow_git_writes` is on in `config.yaml`. Git runs hooks from that folder on your machine at your next commit, so a planted hook would run outside every sandbox. Reading it is fine. While `allow_git_writes` is on, the badge says so.
- **A `write` or `edit` to a file git runs at your next commit:** anything in the folder `core.hooksPath` names, in a `.husky` folder, or a pre-commit or lefthook configuration file. It asks every time, with a warning that says so, even inside the workspace. `file_hook_write: refuse` refuses it instead.

- **On Windows, a `write` or `edit` to a name Windows would rewrite:** a folder or file name ending in a dot or a space, or one with a `:` in it (an alternate data stream), is refused. Use the plain name.

The [`hardened` preset](Presets) sets `file_link_escape: refuse`, `file_hook_write: refuse` and `file_outside_warning: true`.

So turning the file tools on lets the model change the files of the project you launched from without asking. Before you do, remember what that means. To keep it to a folder made for it, set `workspace_dir: ./workspace` in `config.yaml`; the first launch says once that a subfolder is the narrower choice.

What each one does:

- **`read`** returns a file's text, at most 500 lines or 50,000 characters per call, and pages through longer files. PDF, DOCX, PPTX, XLSX and HTML files are converted to Markdown first when the optional `documents` extra is installed. A file over 25 MB is refused before it is opened.
- **`view_image`** attaches a PNG, JPEG, GIF or WEBP image (up to 3,932,160 bytes) so the model sees the picture itself. It is only offered when the provider's entry is marked `accepts_images`, and never inside a research pass.
- **`write`** creates or overwrites a file, creating parent folders as needed. In the TUI, every finished `write` or `edit` shows its diff in the transcript.
- **`edit`** replaces one span of text that must appear exactly once in the file; zero or several matches is an error rather than a guess.

## The shell and its sessions

`shell` and the four tools that start or type into a session are **off in a fresh install**. The three that only list, read and stop this conversation's own sessions are on, because a [background subagent](Writing-Agents-and-Skills#how-spawning-works) is a session too, and they are how the model checks on one or stops it. When you turn `shell` on, `shell_approval_mode` decides which commands ask: the shipped `tiered` mode runs only read-only commands inside the workspace without asking, and asks about everything else. Commands run inside a Docker or Podman container, and without one they are refused unless you have allowed commands on your own machine. [Shell and Sandbox](Shell-and-Sandbox) covers the modes, where commands run, running commands on your machine, and the WSL and SSH backends.

- **`shell`** runs one command and returns its output.
- **`shell_background`** starts a command that keeps running (a test suite, a build, a server) and wakes the model when it finishes. **`shell_monitor`** does the same and also wakes it each time a line of output matches a pattern.
- **`shell_interactive`** opens a shell in the container and keeps it open, for a REPL or a database client.
- **`shell_input`** types a line into that open shell. It does not ask, because approving the shell approved what is typed into it. A line naming a protected path still asks. Set `tools.shell_input` to `ask` to be asked about every line.
- **`shell_sessions`**, **`shell_output`** and **`shell_kill`** list, read and stop this conversation's own sessions, background subagents included. They cannot start or type anything, so they never ask.

## Conversation helpers

On, and never ask. They act only on the current conversation.

- **`ask_user`** asks you a question and waits for your answer. It is deliberately never gated: a tool that needs approval is hidden wherever nothing can ask, so gating the tool whose whole job is asking would make it invisible.
- **`todo_write`** keeps a checklist you can see, for multi-step work.
- **`pin`** keeps the most recent turns word for word when a long conversation is summarised. **`unpin`** releases them. Both are limited to this thread and can be undone.
- **`load_skill`** reads the full instructions of a skill listed in the model's prompt. It is offered only when there is a skill to load.

## Project documents

- **`read_project_doc`** reads one of the project's documentation or manifest files: Markdown, text and manifest files only, inside the project folder, at most 20,000 characters per call. It never asks. On a fresh install it is how agents read your project, since `read` is off.
- **`write_project_doc`** **always asks.** It writes one of the standard documents `/init` creates (`AGENTS.md`, `ARCHITECTURE.md` and so on). It takes a document's *name*, not a path, so it cannot write anywhere else, but it overwrites that file, and `AGENTS.md` feeds the instructions of later sessions.

## Memory

- **`remember`** **always asks.** It saves a fact that outlives the conversation, for this project or for everything, and memories shape conversations you have not started yet. That is why it is never available to an unattended research run. List them with `/memories` (or `--memories`) and delete one with `/forget` (or `--forget <id>`).
- **`forget`** **always asks**, and is offered only when `forget_memories` is on. It deletes one memory that no longer applies. The prompt shows the memory and the model's reason, and a deleted memory can't be restored.

## Delegation

- **`spawn_subagent`** **always asks.** It hands a self-contained task to one of the [spawnable agents](Writing-Agents-and-Skills#how-spawning-works), which runs in its own thread and returns its answer. By default the model waits for that answer. With `background: true` the child runs as a session instead and the model carries on, and the child's answer wakes it when it arrives.

When you approve a spawn, you are asked which of the child's approval-gated tools it may use without asking again, one tick box per tool, all unticked by default. Running it with none selected is fine. A child can never have more tools than its parent. Spawns nest at most two deep, and at most three from one response run at once. A background child still asks you its own questions, naming itself, while you type or the parent works.

## MCP tools

Tools from an MCP server are named `mcp__<server>__<tool>` and **ask on every call**, unless you set `"autoApprove": true` on that server in `mcp.json`. They are third-party code the model can reach. See [MCP Servers](MCP-Servers).

## Plugin tools

A tool an installed plugin adds is named `plugin__<plugin>__<tool>` and **asks on every call**. `/plugin approval <id> auto` stops that for one plugin, except for a call the plugin marks hazardous. Nothing is granted at install: the first time one of a plugin's tools runs in a project, you are asked whether it may have the workspace and network access the plugin declares, and `/plugin access <id>` changes the answer. [Plugins](Plugins) covers installing plugins, where their code runs and what holds it.

## Pre-granting tools for an unattended research run

A ten-pass research run has no one at the keyboard for minutes at a time, so tools that need approval are hidden from it unless you do one of these:

```bash
venastine --mode research --grant "query"                       # pick tools from a list
venastine --mode research --grant-tools mcp__files__search "query"
venastine --mode research --attended "query"                    # be asked about each call as it happens
```

- **Only a tool with no per-call check can be pre-granted.** In practice that means MCP tools and plugins' tools, except a plugin's hazardous ones, so on an install with no MCP server and no plugin the list is empty. The file tools and `shell` decide from each call's arguments, so ticking "shell" would approve commands you never saw; those still ask, or stay hidden.
- **`spawn_subagent`, `remember` and `forget` can never be pre-granted.** Approving a spawn signs off the child's whole tool set, and saving or deleting a memory outlives the run.
- **`write_project_doc` can be signed off for one subagent turn, but never pre-granted** to an unattended run.
- **A grant lasts one run** and is never saved, and a project's settings cannot add one.
- **Granting a plugin's tool does not give it access.** With nobody to ask, it runs with the workspace and network you allowed it in that project before, which is neither until you do.
- With `--attended`, an approval left unanswered for 600 seconds denies that one call, and the run continues.
- **`--unattended` asks nothing at all**, for a run you leave alone: tools that need approval stay hidden, grants still apply, the review's findings are recorded and none applied, and the run does not stop to ask about sources it could not read. It is refused with `--attended`.

The README covers the [reasoning behind each rule](https://github.com/YahyaHammad/Venastine-Research-Harness/blob/main/README.md#granting-tools-to-an-unattended-run).

## What the harness checks on every call

Whatever a tool's permissions, two checks apply to every call in every mode:

- **Arguments are refused, not rewritten.** A call whose arguments contain something shaped like a credential, or a URL on the blocked list, is refused. An MCP tool's arguments are also refused a cloud metadata service or a link-local address, in a URL or as a bare host; addresses on your own machine and network stay allowed, since an MCP server there is often the point.
- **Results are redacted.** Anything key-shaped in a tool's output becomes `[REDACTED]` before it reaches the model, the transcript, the database or the log.

*Checked against release {release} (commit `{commit}`). The README's [What needs approval by default](https://github.com/YahyaHammad/Venastine-Research-Harness/blob/main/README.md#what-needs-approval-by-default) table is the reference, and a test keeps it in step with the code.*
