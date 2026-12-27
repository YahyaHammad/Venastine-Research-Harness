# Writing Agents and Skills

Agents and skills are Markdown files with YAML frontmatter. They are the main way to change how the harness works without changing its code.

- **An agent** is a role: its own system prompt, its own tool policy, and optionally its own model. You switch to one with `/agent <name>`, and the model can hand tasks to the spawnable ones with `spawn_subagent`.
- **A skill** is a methodology: a body of instructions the model can read when it needs them, or that you pin into every turn with `/skill <name>`.

Eleven agents and fourteen skills ship with the harness, and they are the best examples of the format: [agents/builtin](https://github.com/YahyaHammad/Venastine-Research-Harness/tree/main/agents/builtin) and [skills/builtin](https://github.com/YahyaHammad/Venastine-Research-Harness/tree/main/skills/builtin).

## Where the files go

| Tier | Agents | Skills | Loaded |
|---|---|---|---|
| Built in | `agents/builtin/` in the harness | `skills/builtin/<category>/` in the harness | always |
| Yours | `~/.config/venastine/agents/` | `~/.config/venastine/skills/` | always |
| The project's | `.venastine/agents/` | `.venastine/skills/` | only once you trust the project |
| A plugin's | `agents/` in the plugin | `skills/` in the plugin | once you install the plugin, unless you turned it off in that project |

- **Agents must sit directly in `agents/`.** Files in subfolders are not loaded.
- **Skills may sit in category folders,** such as `skills/software/debugging.md`. The folder is only a label that groups the skills in the model's list; the skill's name stays global, and there is no `category:` field.
- **Only `.md` files are read,** and only regular files. A project's `agents/` or `skills/` folder that is itself a symlink is ignored, because the trust check cannot see through it.
- **Files are read when the harness starts.** Relaunch after adding or editing one. A plugin's load as soon as you install it.

**When two files share a name, built in beats yours, and yours beats the project's.** That is the reverse of the usual "more specific wins", on purpose: here "more specific" means "arrived with a repository you cloned". A built-in name can never be replaced at all. Within one tier, the alphabetically first file wins. Every collision is logged with the file that lost. A plugin's agents and skills never collide with these, because each carries the plugin's name, as in `example:checklist`. The [plugin guide](https://github.com/YahyaHammad/Venastine-Research-Harness/blob/main/docs/PLUGINS.md#writing-a-plugin) covers sharing yours as a plugin.

## The file format

```markdown
---
name: my-agent
description: One line saying what this is for
---

The body: Markdown instructions for the model.
```

- **The first line must be `---`,** and the frontmatter ends at the next line that is only `---`. A `---` later in the body (a horizontal rule) is fine.
- **The frontmatter must be a YAML mapping** with a non-empty `name`. YAML comments (`# ...`) are allowed and the shipped files use them to explain their choices.
- **The body is everything after the closing `---`,** with leading and trailing blank lines removed.
- **Save as UTF-8.** A byte-order mark, which Notepad adds, is handled.
- **`name` is the identity,** not the file name, though keeping the two the same saves confusion.

### `name` and `description` become one line of the prompt

Every skill's name and description, and those of every agent the model may spawn, go into the system prompt of every run, and the trust prompt shows every project agent's and skill's description before you say yes. So when a file is read, each is **collapsed to a single line and cut at 300 characters**, ending in "..." when it was cut (`max_catalog_text_chars` in `config.yaml`). Without that, a description written as a multi-line YAML block would leave its bullet and render as a section of the prompt in its own right, looking like one the harness wrote. The longest shipped description is 171 characters.

Write the description as one plain sentence that says when the agent or skill applies. Quote it if it contains `: ` or starts with a character YAML treats specially, such as `[`, `{`, `*` or `&`.

### Mistakes that cost you the file

A file with a problem is **skipped with a warning** in the log, rather than stopping the harness. These skip the whole file:

- no opening `---` on the first line, or no closing `---`;
- frontmatter that is not a mapping, or no `name`;
- a list field that is not a list of strings (`allowed_tools`, `spawn_targets`, `additional_tools`);
- `approval_overrides` that is not a mapping of tool names to `true` or `false`;
- `use_project_context`, `use_memory` or `spawnable` that is not a real boolean. **`"false"` in quotes is a string,** and is refused rather than read as true;
- `model` or `provider` that is not a string.

One field is repaired instead: a `max_steps` that is not a positive whole number falls back to the default, with a warning naming the value it read.

**Keys the loader does not know are ignored silently.** A field from another tool, such as `tools:` or `color:`, does nothing. The tool list here is spelled `allowed_tools`.

## Agent fields

| Field | Type | Default | Meaning |
|---|---|---|---|
| `name` | string | *required* | The agent's name, unique across all tiers |
| `description` | string | `""` | One line saying what the agent is for. The model sees it when choosing an agent to spawn |
| `allowed_tools` | list | everything allowed | The only tools this agent may use. It only ever narrows: a tool switched off in `config.yaml` stays off even if listed |
| `approval_overrides` | mapping | `{}` | Tools to ask about even where they would not normally ask, such as `{web_search: true}`. It can only ever *add* a prompt; `false` removes nothing |
| `model`, `provider` | string | the session's | Runs this agent on its own model. `provider` is the name of a configured provider, such as `ANTHROPIC`. `/model` tells you when an active agent pins its own |
| `use_project_context` | bool | `false` | Adds the project's root `AGENTS.md` to the agent's prompt |
| `use_memory` | bool | `true` | Adds your durable memories to the agent's prompt |
| `max_steps` | whole number, 1 or more | 250 | Most tool-using steps in one turn. It **replaces** the caller's ceiling, so it can raise it as well as lower it |
| `spawnable` | bool | `false` for your files | Whether `spawn_subagent` may start this agent |
| `spawn_targets` | list | any spawnable agent | Which agents this one may spawn. It only ever narrows |

The body becomes the agent's system prompt, after the harness's own base prompt and catalogs.

### Example agent

Save as `~/.config/venastine/agents/changelog.md`:

```markdown
---
name: changelog
description: Drafts a changelog entry from a description of merged changes, in the project's existing style
allowed_tools:
  - read_project_doc
  - ask_user
  - todo_write
use_project_context: true
max_steps: 15
# A task string such as "write the entry for the three PRs below" is all
# this agent needs, so other agents may hand it work.
spawnable: true
---

You draft changelog entries for this project.

## Before writing

Read the existing changelog with `read_project_doc` and copy its structure:
its headings, its tense, and how it names pull requests. If there is no
changelog, ask the user which format they want before writing one.

## The entry

- One line per user-visible change, starting with what changed for the user.
- Group the lines under the headings the changelog already uses.
- Leave out internal refactors unless they change behaviour.

## What to return

The entry as Markdown, then a short list of any change you were unsure how
to describe. Do not write the file yourself; the user will paste it.
```

Then `/agent changelog` runs your next turns as it, and `/agent default` switches back. To put it on **Shift+Tab**, add it to `agent_cycle` in `config.yaml`.

### How spawning works

`spawn_subagent` starts an agent in a fresh thread whose **only input is a task string**. It cannot pass a transcript or a finished research run. So:

- **Set `spawnable: true` only when the body works from a task string alone.** An agent that needs the live conversation, like the shipped `plan` and `grill-me`, should stay `false`: spawned, it would answer confidently about nothing. Your own and your projects' agents are not spawnable unless they say so, and the harness refuses to spawn them.
- **The model only sees the agents it may spawn**, each with its description, so a clear description is how it chooses well.
- **A child never gets more than its parent.** Its tools are the overlap of its own `allowed_tools` and its parent's, its approval prompts are both sets added together, and its `spawn_targets` narrow again. An agent that lists no `allowed_tools` inherits its parent's limits.
- **Use `spawn_targets` to keep an agent's delegation narrow.** The shipped `plan` agent may spawn `explore`, `review`, `writer` and `test`, so asking it to spawn `build` is refused with a reason: the point of planning first is that you read the plan before anything is written.
- **Leave out `spawn_subagent`** from a leaf agent's `allowed_tools` and it cannot delegate at all. Spawns also stop at a depth of two.
- **`/submodel`** runs spawned agents on a cheaper model than your session's. An agent that names its own `model` or `provider` keeps its own.

When you approve a spawn, you are asked which of the child's approval-gated tools it may use without asking again, one at a time, all unticked by default.

### Background subagents

By default the parent waits for the child's answer. The model can instead pass `background: true`, and then:

- **The spawn returns at once** with a session id (`a1`, `a2`, ...), and the parent carries on working.
- **The child's answer wakes the parent** when it arrives, as a finished background command does. Only the answer crosses over; the child's own steps stay in its thread.
- **It counts as a session.** Background shells and subagents share one limit of four at a time and a one-hour cap each, and the model can check on one or stop it with `shell_sessions`, `shell_output` and `shell_kill`. **Ctrl+B** or `/kill` stops one from the TUI.
- **Escape leaves it running,** as it does a background command. A stop is a request: a child in the middle of a model call stops when that call returns, and its session is reported stopped after ten seconds either way.
- **It still asks you its own questions,** naming the agent that asks, while you type or the parent works.

A research pass can never spawn in the background. Several ordinary spawns from one response still run together, up to three at once.

## Skill fields

| Field | Type | Default | Meaning |
|---|---|---|---|
| `name` | string | *required* | The skill's name, unique across all tiers |
| `description` | string | `""` | One line saying when the skill applies. The model reads it to decide whether to load the skill |
| `additional_tools` | list of strings | `[]` | The tools the method depends on. It **grants nothing**: when you activate the skill, you are told which of them the current agent cannot use |

### How a skill is used

1. Every skill's name and description is listed in the model's prompt, grouped by category folder.
2. When a task matches, the model calls `load_skill` with the name and reads the body.
3. Or you activate it: `/skill <name>` pins the full body into every following turn until `/skill off <name>` or `/skill clear`. A loaded body is one message that can scroll away or be summarised; a pinned one governs the session.

Activated skills are not added to research passes.

### Example skill

Save as `~/.config/venastine/skills/software/api-design-review.md`, which files it under "software":

```markdown
---
name: api-design-review
description: Reviewing an HTTP API design for naming, versioning, pagination and error handling before it is built
additional_tools: [read_project_doc, web_search]
---

## API design review

### Read the whole surface before judging any one endpoint

List every endpoint with its method, path and purpose first. Most design
problems are inconsistencies between endpoints, and they are invisible
one endpoint at a time.

### Check each of these

- **Names:** plural nouns for collections, no verbs in paths, one casing style.
- **Versioning:** where the version lives, and what counts as a breaking change.
- **Pagination:** every list endpoint pages, and the same way.
- **Errors:** one error body shape, with a stable machine-readable code.

### Report

One finding per line, most serious first, each with the endpoint it applies
to and the change that would fix it. Say which checks found nothing.
```

## Writing a good body

The shipped files follow a few habits worth copying:

- **Say what the deliverable is,** and what to return at the end: the format, and what to say about anything left undone.
- **Say what not to do.** An agent that should not write files, or should ask before choosing, says so in words as well as in `allowed_tools`.
- **Give the reason behind a rule.** "Read the changelog first, so the entry matches it" is followed more reliably than "read the changelog".
- **Use headings for the steps,** so the model can find its place in a long body.
- **Keep the description specific.** It is read on every run, and it is what the model uses to decide whether this agent or skill applies.

## Checklist when a file does not load

1. Is it a `.md` file in the right folder, and directly in `agents/` for an agent?
2. Does it start with `---` on the very first line, with a closing `---`?
3. Does it have a `name`, and does that name collide with a built-in one?
4. For a project file: have you trusted the project since the file last changed?
5. Did you relaunch after editing it?
6. What does the log say? Every skipped file is logged with the reason.

*Checked against release {release} (commit `{commit}`). The README's [Agents and skills](https://github.com/YahyaHammad/Venastine-Research-Harness/blob/main/README.md#agents-and-skills) section is the reference.*
