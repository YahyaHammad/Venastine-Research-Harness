# Troubleshooting and FAQ

Find the symptom below. If nothing here fits, [Reporting a problem](#reporting-a-problem) says what to gather before you open an issue.

## Starting up

### It refuses to start and says the project is the harness (exit code 2)

You launched it from the harness's own folder. The directory you launch from is the project, and the harness may not be its own project. `cd` to the folder you want to work in and launch from there, or name it with `AGENT_WORKSPACE=~/my-project`. See [Getting Started](Getting-Started#run-it-from-your-project-folder).

### It refuses to start and says the workspace is my home folder, or a drive root

The workspace is the folder you launch from, and the file tools and the shell work inside it without asking, so a launch from your home folder, a folder that contains it, a folder that contains `~/.config/venastine` (`~/.config`, say) or a drive root would put your SSH keys and every other project in the agent's reach. `cd` to the folder you want to work in, or set `workspace_dir` in `config.yaml` (or `AGENT_WORKSPACE`) to it.

### Which Python do I need?

Python 3.11 or newer, with its `venv` module, for every install. The npm, yarn, bun and pnpm routes also need Node.js 18 or newer for the launcher. An older Python is refused at install time.

### It stops at startup naming a key in `settings.json`

An unknown key in `settings.json` stops the harness on purpose, naming the file and the key, so a typo never reads as a setting. Fix the spelling, or check the [list of every key](https://github.com/YahyaHammad/Venastine-Research-Harness/blob/main/README.md#every-settingsjson-key).

Six well-formed keys are refused by name, with a reason, because a project's `settings.json` outranks yours and a cloned repository must not be able to set them: `shell_approval_mode`, `ensemble_models`, `critic_model`, `embedder_model`, `research.granted_tools` and `preset`. Set the first four in `config.yaml` (or with `/critic` and `/embedder`). Grants exist only as per-run flags, and a preset is picked with `--preset` or `/config preset`.

### The launch says a `providers.json` in this folder was not imported

The harness imports an old `providers.json` into its encrypted store only from `~/.config/venastine`. One in the folder you launch from is left alone, because the agent works in that folder and could have written it. Move the file to `~/.config/venastine` and launch again, or point `AGENT_PROVIDERS_FILE` at it to use it as a plaintext file. See [Models and Providers](Models-and-Providers#where-the-keys-live).

### How do I see which settings this launch is really using?

Run `/doctor` in either shell, or `venastine --doctor` before launching. It prints the security posture and preset, the model, effort and context window, the tools and their approvals against what ships, the sandbox runtimes and backends it can find, and the credential stores' state, each with where it came from. It only reads: no network call, no question, no secret. See [Configuration](Configuration#seeing-what-is-in-force-doctor).

### Every model call fails

No provider key is set up yet, and both shells say so at launch. In the TUI, run `/connect`, or `/providers` to add an entry; both save to the encrypted provider store, which the CLI reads too. To use a plaintext file instead, name it with `AGENT_PROVIDERS_FILE`. See [Getting Started](Getting-Started#connect-a-model).

If the launch said the provider store could not be opened, the keys are there but locked for this session: see the next question.

### It asks for a provider store passphrase at every launch

No OS keystore answered when the store was made, as on a headless Linux box or some WSL setups, so the store's key is kept under the passphrase you chose and each launch asks for it. Where nobody can type it, as in a piped or scheduled run, the store stays shut for that session; name a plaintext `providers.json` with `AGENT_PROVIDERS_FILE` for such a run. See [Models and Providers](Models-and-Providers#where-the-keys-live).

### A turn ends with an error saying something in front of the model sent this

The provider's side answered without a reply: a body that was not a stream, a stream with nothing in it, or a reply withheld for its content. A filter in front of a model can answer that way to something the conversation holds, such as a pasted file, and then it answers every later turn the same way, so the error says so and the call is not retried. Start a new conversation without that content, or use another provider. See [Models and Providers](Models-and-Providers#when-a-provider-is-slow-or-fails).

### My local server answers `404 page not found`

The entry's `API_URL` is missing its `/v1`. The harness adds `/chat/completions` and `/models` to that address, so a local Ollama is `http://localhost:11434/v1`. The error says it is the address and not the model. A local server that needs no key can leave `API_KEY` empty. See [Models and Providers](Models-and-Providers#a-local-server).

### A turn says `waiting` and nothing arrives

The model has not sent its first byte. A thinking model on a busy server can be silent for minutes, so each call waits up to `model_call_read_timeout_s` (600 seconds) for its next byte, then is tried again, three tries in all. Each retry is a warning on screen. Press **Escape** in the TUI, or **Ctrl+C** twice in the CLI, to stop; a stopped turn is not retried. Lower the timeout in `config.yaml` if your provider is never that slow. See [Models and Providers](Models-and-Providers#when-a-provider-is-slow-or-fails).

### A local model refuses the reasoning effort

A model that cannot reason may refuse the effort level the harness sends. On an OpenAI-compatible endpoint, when it refuses with a 400 error that mentions reasoning or thinking, the same request is sent once more without it, and that model gets no effort for the rest of the session. The warning names the `model_effort_levels` entry in `config.yaml` that makes it permanent. `--effort auto` sends no effort at all.

## Tools

### The model says it cannot read my files or run commands

`read`, `view_image`, `write`, `edit`, `shell` and the shell session tools are off in a fresh install, and only you can turn them on, in `config.yaml` or with `/config` in the TUI. [Tool Permissions](Tool-Permissions) explains each one first.

### I turned a tool on and nothing changed

- **Relaunch.** `config.yaml` is read once, at startup.
- **`view_image`** is offered only when the provider's entry is marked `accepts_images`, and never in a research pass.
- **`shell`** runs nothing, read-only commands included, until Docker or Podman is running, unless you have allowed commands on your own machine. See [Shell and Sandbox](Shell-and-Sandbox#turning-it-on).
- **An active agent** may leave the tool out of its `allowed_tools`. `/agent default` goes back to no agent.
- **A piped CLI run**, or one whose input comes from a file or `NUL`, cannot ask you anything, so tools that need approval are hidden from it entirely.

### A shell command is refused because no container runtime can run the sandbox

A command goes to a container, and neither Docker nor Podman could run one. Start Docker (or Docker Desktop), or install Podman, and run the command again. A rootless Podman that can't enforce the sandbox's limits is refused too, with the reason. To run commands on your own machine instead, see the question on that below.

### The file tools ask about every file in my project

They run without asking only inside the *workspace*, which by default is the folder you launched from. If they ask about every file in your project, the workspace has been moved: `AGENT_WORKSPACE`, or `workspace_dir` in `config.yaml`, names another folder, such as a `./workspace` subfolder made for the agent. Everything outside the workspace asks. A path through a `.venastine` folder is always refused, and a `write` or `edit` under `.git` is refused unless `allow_git_writes` is on.

Two things ask even inside the workspace: a path that a symlink leads out of it, and a `write` or `edit` to a file git runs at your next commit, such as a `.husky` hook or a pre-commit configuration. Each question says why. See [Tool Permissions](Tool-Permissions#file-tools).

### A `git commit` in the sandbox fails, or a tool cannot write `.git`

The project's `.git` is read-only to the agent, in the container and for the file tools, because git runs hooks from it on your machine at your next commit. Commit from your own terminal, or set `allow_git_writes: true` in `config.yaml` to lift it; the badge then says so. See [Shell and Sandbox](Shell-and-Sandbox#where-commands-run).

### `fetch_url` refuses a page, naming `robots.txt`

The site's `robots.txt` disallows that page for this harness or for every crawler, and `fetch_url` keeps to it. A site whose `robots.txt` answers with a server error, or not at all, is refused for a minute. `respect_robots_txt: false` in `config.yaml` turns the check off; the site's other terms still apply.

### Why did `fetch_url` ask me about an address?

The model composed that address: it did not appear in your messages, a search or arXiv result, a page the run fetched, or a file you supplied. A composed address can carry text from the conversation to the site in its query string, so it asks, and says so first. Say yes if the address is what you expect. Where nobody can answer, as in an unattended research run, such a fetch is refused, and the model is told to use addresses as a result or a page gave them. See [Tool Permissions](Tool-Permissions#web-and-research-tools).

### Can the model run commands on my own machine, with my own tools?

Yes, once you allow it: set `allow_host_backend: true` in `config.yaml` and relaunch, and the model can ask for `backend: "host"`. A host command runs as you, with your files and the network, and every one asks first unless you also turn on `auto_approve_host_commands`. On Linux and macOS its `PATH` is `/usr/bin:/bin` unless you turn on `allow_unisolated_host_commands`. See [Running commands on your machine](Shell-and-Sandbox#running-commands-on-your-machine).

### After an update, shell commands that ran without Docker are refused

Since 0.3.50, running on your own machine needs its own consent. `allow_insecure_sandbox_fallback: true` does nothing until `allow_host_backend` is on too, and `auto_approve_sandbox_fallback` is gone: the update dropped it, named it, and asked you to review the host settings. A read-only command no longer runs on your machine when there is no container either. Turn on `allow_host_backend`, or start Docker or Podman. See [Running commands on your machine](Shell-and-Sandbox#running-commands-on-your-machine).

### A shell command with a Windows path fails

Use forward slashes. A backslash counts as an escape character, so `cat sub\dir\notes.txt` is sent to the container, where that path does not exist. `cat sub/dir/notes.txt` works.

### Can I keep typing while a background command runs?

Yes. Once the model has finished its reply and is waiting on a background session, a message you send gets a turn of its own, and the session's result wakes the model after it. A few commands, such as switching threads or models, are held until the sessions finish. See [Shell and Sandbox](Shell-and-Sandbox#background-sessions).

### Why did this command ask me? It only reads

Under the shipped `tiered` mode, only a read-only command whose arguments all stay inside the workspace runs without asking. An argument that looks like a path outside it, a quoted or escaped argument, or a program not on the `inert_commands` list each makes it ask. A read outside the workspace still runs in the container, so `cat /etc/hosts` shows the container's file, not yours. [Shell and Sandbox](Shell-and-Sandbox#what-a-command-is-classified-as) explains why the check is that strict.

### Does the SSH backend use my `~/.ssh/config`? Where do a key passphrase and a password go?

It does not read `~/.ssh/config` when a command runs: the backend runs `ssh -F none`. `/ssh`'s **Import from ~/.ssh/config** copies an alias's host, user, port and key file into a target once, for you to check. With no key file set, ssh offers its default keys (`~/.ssh/id_ed25519`, `id_rsa` and the rest) and whatever your `ssh-agent` holds. A key passphrase, a login password and a sudo password each have a masked field in the target's form, and are kept encrypted under a master passphrase. [Setting up an SSH target](Shell-and-Sandbox#setting-up-an-ssh-target) walks through it.

## Projects, agents and skills

### My project's agents, skills or `AGENTS.md` are being ignored

They load only after you trust the project, and trust is tied to the files' contents, so it is asked again after they change. If you answered no, or the run had no terminal to ask in, they stay absent. In a script, `--trust-project` grants it and prints what it trusts.

### My own agent or skill does not show up

Work through the [checklist](Writing-Agents-and-Skills#checklist-when-a-file-does-not-load). The usual causes are an agent in a subfolder of `agents/`, frontmatter that does not start on the first line, a name that a built-in already uses, or no relaunch after the edit. Every file the loader skips is logged with the reason.

## Updates and data

### My `config.yaml` edits disappeared after an update

- **pnpm** puts every install in a new directory, so `config.yaml` edits do not survive an update. Use npm, yarn or bun if you rely on them.
- **npm** merges your values back after an update, except an edit made after your last session that you never launched before updating.
- **The GitHub installer** carries them forward on every rerun.

`settings.json` and everything else in `~/.config/venastine` survive every update.

### Where is my data, and how do I delete it?

[PRIVACY.md](https://github.com/YahyaHammad/Venastine-Research-Harness/blob/main/docs/PRIVACY.md) lists everything stored on your machine, what leaves it and when, and how to delete each part. There is no telemetry. `venastine --venastine-doctor` prints where this install keeps its database, log and keys.

### Where is the log?

`venastine --venastine-doctor` prints its location. In a clone it is `logs/app.log` in the directory you launched from. Set `AGENT_LOG_LEVEL=DEBUG` for more detail. Secret-shaped strings are redacted on the way into the file.

## Research runs

### How should I ask it a research question, and on which model?

[ASKING.md](https://github.com/YahyaHammad/Venastine-Research-Harness/blob/main/docs/ASKING.md) is the guide: what the harness is good at, what a question that works well names, a worked example, and how to choose a model, effort and context window. `/research --help` prints it in brief. The project ships no table recommending models; `--model-table` (or `/research --models`) shows how each setup has done in the runs on your machine. See [Research Runs](Research-Runs#comparing-runs-and-checking-the-scoring).

### Can I cap what a research run costs?

There is no default spend ceiling. `max_token_budget` in `settings.json` caps the tokens billed by each chat turn, each research pass and each `/init`, so a ten-pass run can bill up to ten times that figure. Spending limits set at your provider are the stronger control: they see the same bill and cannot be skipped by a code path.

### How much did a run, or this conversation, use?

`/usage` shows the tokens everything in this conversation used, by model: its own turns, its subagents, the research runs started from it, and the harness's own work such as compaction. `/usage --run <id>` shows one stored research run, pass by pass. Each research pass also ends with a line saying what it used. See [Usage and Limits](Usage-and-Limits).

### How do I stop a run, and is the work lost?

In the CLI, press **Ctrl+C**. In the TUI, Escape stops a chat turn but not a research run; quitting the TUI ends the run. Either way, a run is saved pass by pass, so one you stop, or one that fails, keeps everything up to the last pass it finished. Its last line says how to pick it up: `venastine --resume <id>`, or `/research --resume` in the TUI. Passes that completed are not run again. See [Research Runs](Research-Runs#picking-up-a-run-that-stopped).

### A run stopped to ask about sources it could not read. What now?

Save the ones you can get, as PDF, HTML or text, in the run's `supplied/` folder, which the question names, and pick "I've put them in the run's supplied/ folder". If you were missing access, such as a VPN, connect it and pick "try them again". Otherwise pick "Proceed without those sources". A file named after the address's last part, or carrying its DOI or arXiv id, is matched to that address, so a claim citing it is checked against your copy. To stop a run asking, launch it with `--unattended`; to get the list before the rest of the run, launch it with `--scout` and resume it later. See [Research Runs](Research-Runs#sources-it-could-not-read).

### Why does a claim say UNVERIFIED when it looks right?

UNVERIFIED covers a claim scoring below 0.3, and any factual claim the run could not ground against a source, whatever its score. It means "not checked", not "false". Open the claim with `/claims` (or **Ctrl+L**) to see its score breakdown and sources.

A claim still flagged after two rounds of revision keeps the tier its last check gave it, so a partly supported claim stays LOW, and its tag says the rounds ran out and what held it back most. The report's **Where the evidence is thin** section lists every LOW and UNVERIFIED claim, grouped by that reason.

## Copying and the TUI

### How do I copy text out of the TUI?

Drag over the transcript to select, then press **Ctrl+C**: it copies the rows as they are drawn, and does not quit while text is selected. To copy a whole answer as the Markdown the model wrote, use `/copy`: the last answer by default, or `report`, `claims`, `conversation` or `all`. Some terminal multiplexers drop clipboard writes silently, so `/copy --file <path>` is the route that always works. Shift+drag still lets your terminal select text itself.

### The transcript stopped scrolling while output arrives

You scrolled up, so it stays where you put it. Its bottom border counts the new lines below you. Scroll back to the bottom, or send anything, and it follows the output again.

## Reporting a problem

Before you open an issue, gather these, so it can be fixed without a round of questions:

1. **What the install says about itself:** the output of `venastine --venastine-doctor`, which gives the version, commit, Python and where it keeps its files. Remove your user name from the paths if you'd rather not share it.
2. **What you did:** the command or slash command, what you expected, and what happened instead.
3. **The log around the error:** a few lines from `logs/app.log` (the doctor prints where it is). Key-shaped strings are redacted, but read the lines first, because they can hold your queries and file paths.
4. **For a research run:** its id and the pass it stopped at. **For a shell command:** the approval mode, and whether Docker or Podman is running.
5. **Your system:** the operating system and how you installed the harness.

Then:

- **A bug, a missing feature, or a doc that is wrong:** [open an issue](https://github.com/YahyaHammad/Venastine-Research-Harness/issues/new/choose).
- **A security vulnerability:** never in a public issue. Report it privately, as [SECURITY.md](https://github.com/YahyaHammad/Venastine-Research-Harness/blob/main/docs/SECURITY.md) describes.

*Checked against release {release} (commit `{commit}`). Where this page and the README disagree, the README is the reference.*
