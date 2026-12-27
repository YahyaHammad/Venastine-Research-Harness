# Usage and Limits

The harness counts the tokens your providers report and shows them as it goes, but it sets **no spending ceiling by default**. This page covers reading the figures, the limits you can set, and the ceilings that are always on.

## The figures as you go

**In the TUI**, the sidebar's usage line reads like this:

```text
usage · ctx 40k/200k (fold 180k) · billed 118k
```

- **`ctx`** is the size of the conversation's last prompt, against the model's context window, and `fold` is where it will be [condensed](Conversations-and-Memory#how-long-conversations-are-condensed). A `*` after it means you set it this session with `/trigger`. Right after a fold, or after a call whose provider reported no usage, no call has measured the size yet, so the line shows an estimate and says so until the next call does: `ctx ~32k/200k (fold 180k), estimated`.
- **`billed`** is what the conversation has billed since you opened it: every step's input and output added up.

**`billed` grows much faster than `ctx`**, and that is correct. The whole prompt is sent again, and billed again, on every step of a turn that uses tools, so a turn of ten steps bills its prompt ten times. `billed` is a bill, not a size.

Under each answer, a line says how long the turn took and, where the provider reports it, how many tokens came out and how fast: `took 12s · 1,234 tokens out · 40 tok/s`. The rate counts only the time the model was writing, not the time spent in tools or waiting on you. While a turn runs, the prompt's border shows an estimated `~tok/s`.

## `/usage`

`/usage` shows the tokens the provider reported for everything this conversation caused since it was opened, in both shells. It has a section for each source that had calls:

- **this thread**, its own turns;
- **subagents**, at any depth, background ones included, counted as they run;
- **research passes** of the runs started from this conversation;
- **harness runs** for it: compaction, the summaries `/summary` and `/ref` make, the research review, and `/init`.

Within each, a block per provider and model gives **input**, **cache read**, **cache write** and **output**. Models are billed at different rates, so no figure adds two models together. Input is the whole prompt, cache included. A count the provider did not send reads `not reported`, never 0.

**`/usage --run <id>`** shows one stored research run instead, by the id `--resume` lists: each pass, then the run, with their calls and time. A bare `/usage --run` opens a picker of stored runs in the TUI and lists them in the CLI. Each research pass also prints what it used when it ends; see [Research Runs](Research-Runs#watching-a-run).

## A spending cap

`max_token_budget` in `settings.json` caps the tokens billed by one run: one chat turn, one research pass, or one `/init`. It is unset, and so uncapped, as shipped.

```json
{ "max_token_budget": 500000 }
```

A ten-pass research run can therefore bill up to ten times that figure. **Spending limits set at your provider are the stronger control**: they see the same bill and no code path can skip them.

A turn or pass ends early for one of three reasons:

| Stop reason | When |
|---|---|
| `complete` | The model answered without calling another tool |
| `max_steps_reached` | It took 250 steps (`max_iterations` in `config.yaml`), or the number an agent's own `max_steps` sets, which can be higher or lower |
| `token_budget_exceeded` | Only with `max_token_budget` set: the run's billed tokens passed it |

The CLI names the figures behind an early stop, the tokens billed and the conversation's size, so a spending stop is not mistaken for a size problem. `max_tokens` in `config.yaml` (32,000) is a different thing: the most one model call may write, thinking included on current Anthropic models. A model that refuses that much is sent what fits, once (see [Models and Providers](Models-and-Providers#when-a-provider-is-slow-or-fails)), and a reply the ceiling cut says so, naming the figure it was sent.

## Network limits

For a metered connection, `config.yaml` can cap what the harness sends and receives over a rolling window. Every ceiling ships at 0, which means no limit and no counting.

| Key | Counts |
|---|---|
| `network_limit_tools_mb` | `fetch_url`, `arxiv_search`, `citations`, `web_search` and the scholarly lookup |
| `network_limit_provider_mb` | Every model call: chat, research passes, the embedder. The upload is the large part, since every step sends the thread again |
| `network_limit_mcp_mb` | MCP servers reached over HTTP or SSE |
| `network_window_hours` | The window, 24 hours as shipped |

Each ceiling is in decimal megabytes and covers both directions. Each meter is turned on by its own ceiling, so a local Ollama or a local MCP server need cost nothing. A call that would pass its ceiling is refused with a reason that says when room returns; one already running is never cut off, so a meter can end up over by one response. Shell commands, local `stdio` MCP servers, plugins, sign-in traffic and connection overhead are not counted, and `web_search`'s figure is an estimate. `/network` shows each meter, what it has used and when room returns, and the TUI's sidebar shows them while any is on.

## Ceilings that are always on

| Ceiling | Default | Key in `config.yaml` |
|---|---|---|
| Steps in one turn or pass | 250 | `max_iterations` |
| Output of one model call | 32,000 tokens | `max_tokens` |
| Claims a research pass asks about in one call | 20 | `research_claims_per_call` |
| Time for one maths tool call | 20 seconds | `tool_compute_timeout_s` |
| Waiting for a model's next byte | 600 seconds | `model_call_read_timeout_s` |
| Retries of a failed model call | 2, so 3 tries | `model_call_max_retries` |
| Time between the starts of two requests a tool sends to one site | 1 second | `network_host_min_interval_s` |
| Free space a command leaves on a disk it writes to | 1,024 MB | `sandbox_min_free_disk_mb` |
| Subagent nesting | 2 deep | `subagent_max_depth` |
| Subagents from one response at once | 3 | `subagent_max_parallel` |
| Background sessions at once | 4 | `shell_session_max_live` |
| One background session's run | 1 hour | `shell_session_timeout_cap_s` |
| Pre-granted calls in one research run | 150, then it asks again | `max_granted_tool_calls` |
| An attended research prompt | 600 seconds, then that call is denied | `attended_approval_timeout_s` |
| A research run's question about sources it could not read | until you answer; a limit you set lets the run go on without them | `wanted_sources_wait_s` |
| Sources fetched again at once, on "try them again" | 4 | `wanted_sources_retry_parallel` |

[Models and Providers](Models-and-Providers#when-a-provider-is-slow-or-fails) explains the timeout and the retries.

*Checked against release {release} (commit `{commit}`). The README's [Budgets and stop conditions](https://github.com/YahyaHammad/Venastine-Research-Harness/blob/main/README.md#budgets-and-stop-conditions) section is the reference.*
