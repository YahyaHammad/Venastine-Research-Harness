# Models and Providers

The harness talks to Anthropic, Google Gemini, and any provider with an OpenAI-compatible API, a server on your own machine included. This page covers connecting one, choosing models for different jobs, reasoning effort, and what happens when a provider is slow or fails. [Getting Started](Getting-Started#connect-a-model) has the short version.

## Where the keys live

Each provider is an entry named in capitals: `ANTHROPIC`, `OPENAI`, `GOOGLE`, `DEEPSEEK`, `OPENROUTER` and so on. The entry's name is what `/model`, `--provider` and an agent's `provider:` field refer to.

**The entries are kept in one encrypted store for your user**, `~/.config/venastine/providers.db`, however you installed and whatever folder you launch from. Each key is sealed with AES-256-GCM under a data key that your OS keystore holds (Windows Credential Manager, the macOS Keychain or a Linux Secret Service), so nothing asks and an unattended run starts. Only the key is encrypted: the URL and the flags stay readable, so a launch can list the providers and say which have no key without unlocking anything.

- **No keystore.** Where none answers (a headless Linux box, some WSL setups), the first launch asks you to choose a passphrase of at least eight characters, and each launch after asks for it. With no terminal to ask on, provider keys are not available for that session, and the launch says so.
- **An older `providers.json`** in `~/.config/venastine` is moved into the store at the next launch and deleted. One in the launch folder is not imported, because that folder is the agent's workspace and something the agent wrote there must not become a provider: the launch names it and says where to move it if it is yours. An entry the store already holds is never overwritten: when the file disagrees with it, the file is kept and named. A file that cannot be read, or whose entries do not all look like a provider's, is left where it is.
- **A plaintext file instead.** Name one with `AGENT_PROVIDERS_FILE` and the harness reads and writes it as before, in the clear. That is how a deployment or a CI job hands the harness its keys, and how a run starts where no keystore answers and no one can type a passphrase. Start from `providers.json.example`.

**What the store protects against:** the file leaving your machine (a backup, a sync client, an accidental commit) and a sandboxed command, which sees the workspace and nothing of the keystore. It does not protect against another program running as you outside the container, because the keystore unlocks for any of them.

Tool keys (a GitHub token, the OpenAlex key) go in `.env` instead, so the code that talks to third parties never holds your model keys.

**In the TUI, `/connect` adds a key or a sign-in.** `/connect <name>` asks for a key in a masked prompt and saves it. Three providers let you sign in instead: `/connect huggingface`, `/connect openrouter`, and `/connect chatgpt` for a ChatGPT Plus or Pro plan on a local install. Several ChatGPT accounts can be saved: `/connect chatgpt` lists them by email and can add another, and each window keeps the account it chose. `/connect custom <NAME> <url>` adds any OpenAI-compatible endpoint, over https unless it is on your own machine. `/disconnect <name>` asks first, then blanks the key and says where to revoke it, or signs that ChatGPT account out; `--forget` also removes the account from this install. The next turn uses the change, with no restart.

**`/providers` edits what is there.** It lists every provider with its base URL and whether a key is held, never the key. Pick one to change its base URL (on an OpenAI-compatible entry), its key or its flags, or to delete it after a yes. The last row makes a new OpenAI-compatible entry from a name, a base URL and, optionally, a key. The key field is masked, and left empty it keeps the stored key; a box removes it. A name, URL or key the harness would refuse is refused while the form is still open, with what you typed kept. A save goes where your entries are kept, the store or the file `AGENT_PROVIDERS_FILE` names, and the next request uses it. The provider the session is using cannot be deleted until `/model` switches away.

## Entry fields

The store and a `providers.json` hold the same fields. `/providers` edits `API_URL` on an OpenAI-compatible entry, the key, and the three flags after `is_v1_compatible`, which it shows by what it asks rather than as a box. `providers.json.example` lists fifteen providers, each with every field below that applies to it, so you can copy any entry and change it.

| Field | Meaning |
|---|---|
| `API_URL` | The base address. Empty for `ANTHROPIC` and `GOOGLE`, which use their own SDKs' addresses. For an OpenAI-compatible server, the harness adds `/chat/completions` and `/models` to it, so it usually ends in `/v1` |
| `API_KEY` | The key itself. A local server that needs none can leave it empty |
| `is_v1_compatible` | `true` sends this provider through the OpenAI-compatible client |
| `supports_stream_usage` | `true` promises that a streamed reply reports its token counts. If one then arrives with none, the call fails rather than counting zero, because a silent zero would disable the budget. Leave it `false` for an endpoint that does not report them |
| `echoes_reasoning` | Sends the model's own reasoning back to it on the next request. Read on OpenAI-compatible entries only, and off by default, because providers disagree: some refuse it with an error, others ignore it, and others refuse a tool call that comes back without it, naming `reasoning_content`. If you see that last error, turn this on: the error says where. Anthropic needs no flag |
| `accepts_images` | Lets `view_image` deliver pictures to this provider. It must be JSON `true`, not `"true"`. The example sets it for `ANTHROPIC` and `GOOGLE`. Add it yourself for an OpenAI-compatible endpoint serving a vision model; without it, `view_image` is not offered at all |

## A local server

A model served on your own machine, by Ollama for example, is an ordinary OpenAI-compatible entry. In the TUI, the last row of `/providers` makes one: a name, the base URL and no key. In a `providers.json` it looks like this:

```json
"OLLAMA": {
  "API_URL": "http://localhost:11434/v1",
  "API_KEY": "",
  "is_v1_compatible": true,
  "supports_stream_usage": false
}
```

Then `/model OLLAMA <model>`, using the model's name as the server lists it.

- **Keep the `/v1`.** Without it the server answers `404 page not found`, and the harness's error says the address is the problem, not the model.
- **An empty key is fine.** The harness sends a placeholder, because the openai SDK will not build a client without one.
- **A model that cannot reason** may refuse the reasoning effort the harness sends. When it refuses with an error that mentions reasoning or thinking, the request is sent once more without it, and that model gets no effort for the rest of the session. The warning names the `models` entry in `config.yaml` that makes this permanent.
- **Its context window** may not be what the server reports. Set it with `/window <tokens>`; see [Conversations and Memory](Conversations-and-Memory#how-long-conversations-are-condensed).

## Choosing a model

| Where | Lasts | Wins over |
|---|---|---|
| `--provider` and `--model` | one launch | everything below |
| `/model [[PROVIDER] name]` in the TUI, or the model picked in `/setup`: the newer of the two | remembered for the next launch | `settings.json`, until you change the value there |
| `default_provider` and `default_model` in `settings.json` | until you edit it | the built-in default |
| the built-in default | | `ANTHROPIC` `claude-sonnet-5` |

`/model` saves its choice in a file of its own beside `settings.json`, never in it. If you later edit `default_provider` or `default_model`, the file you edited wins again. In the CLI, `/model` lasts for the session only. An [agent](Writing-Agents-and-Skills#agent-fields) that names its own `model` or `provider` keeps it, and `/model` tells you when one does.

### Different models for different jobs

| Job | How to set it | Remembered |
|---|---|---|
| Spawned subagents | `/submodel [[PROVIDER] name\|off]`, in both shells. An agent that pins its own model keeps it, and the compactor, the research reviewer and `/init` keep the session's model | yes |
| Checking a research run's claims (passes 3a, 3b and 6b) | `/critic [[PROVIDER] name\|off]` in the TUI, or `critic_model` in `config.yaml` | yes |
| Going on when a provider stops a reply for its content | `/fallback [[PROVIDER] name\|off]`, in both shells, or `fallback_model` in `config.yaml`. [What it does](#when-a-provider-stops-a-reply) | yes |
| Scoring how closely a source matches a claim | `/embedder [[PROVIDER] name\|off]` in the TUI, or `embedder_model` in `config.yaml`. The choice is tested with one embedding call before it is kept | yes |
| Writing a research answer several times over | `ensemble_models` and `ensemble_mode` in `config.yaml`, at least two different pairs | in the file |

No `settings.json` can name the critic, the second model, the embedder or the ensemble's models, because each sends your work to a provider, and a project's settings, which a cloned repository can carry, outrank your own. [Research Runs](Research-Runs#different-models-checking-each-other) says what each does to a run.

## Reasoning effort

Effort asks a reasoning model how long to think before it answers. It applies to every chat turn and every research pass.

| Where | Notes |
|---|---|
| `--effort <level>` | This launch only, in either shell; `auto` sends no effort at all |
| `/effort [level\|auto]` in the TUI | This session only; it offers only the levels the current model accepts |
| `tui.effort` in `settings.json` | The TUI's remembered level |
| `effort` in `settings.json` | Both shells |
| `effort` in `config.yaml` | Shipped as `high` |

The level is checked against the model that will receive it:

- **Anthropic** models report the levels they accept (`low` up to `max`), so a new model needs no entry anywhere.
- **OpenAI-compatible** models are looked up in the harness's own table, with your entries under `models` in `config.yaml` on top (`/config models.<model>.effort_levels low medium high`). A model listed with an empty list takes no effort parameter, so the level is dropped rather than refused. An unlisted model is assumed to take every level, with a warning naming it.
- **Google** levels become thinking budgets, from 2,048 tokens at `low` to dynamic at `max`.

**Seeing the reasoning is a separate question.** Anthropic, and OpenAI-compatible providers that send it, stream the reasoning into the transcript. OpenAI's Chat Completions API returns none, and Google's thought summaries are not requested because they would be billed as extra output, so on those two the model still thinks and you see only the answer. `/thinking` and `tui.show_thinking` change the display, never the reasoning.

A reply that was all reasoning, with no text and no tool call, is asked again once; a second one ends the turn with a notice. So is a reply with nothing in it at all, no text, no reasoning and no tool call, which both shells show as `[empty reply: no text, no reasoning and no tool call]`. A tool call written inside the reasoning is never run.

## When a provider stops a reply

A provider's safety filter can decline a request, or stop a reply partway, on ordinary security or biology work too. **You can name a second model to go on with**: `/fallback OPENAI gpt-5.1`, from any provider you have connected. `/fallback` alone says what is set, and `/fallback off` clears it. Nothing is tried until you set one.

- **It is sent the same conversation, once and unchanged.** That is everything the first model was sent, so choose a provider you would show it to.
- **It answers for the rest of that turn, or of that research pass.** Your next message goes to your own model again.
- **Half an answer is taken back** and the second model's takes its place. You pay for both.
- **The screen says so each time**, with the first provider's reason. A research report has a section naming each pass the second model answered, and says so if that left one model checking its own work.
- **If the second model stops too, the turn ends** with both reasons.

Some stops are not tried again: Claude's `reasoning_extraction`, which asks for a different prompt rather than another model, Claude's `general_harms`, and OpenAI's `misalignment_policy_violation`. The turn says when that is why. A [study](Research-Runs) never uses the second model, because it measures the models it names.

## When a provider is slow or fails

**A call that fails in a way that can pass is retried.** That covers a dropped connection, a timeout, a 408, 409, 429 or 5xx status, and an error sent inside a stream that had already started. `model_call_max_retries` (2) sets how many more tries a call gets, so three in all, and each retry is a warning on screen. The first waits `model_call_retry_base_delay_s` (3 seconds) and each later one twice as long. A server's `retry-after` can make a wait longer, up to 60 seconds. Nothing else retries: the provider SDKs are told not to. A ChatGPT plan's usage limit stops the turn and points you at the plan's page instead.

**A request that brings back no reply is an error that says what came back**, never an empty turn: an answer that is not a stream and held no reply, a stream that delivered nothing, or a reply the provider withheld for its content. Something in front of the model can answer that way to what a thread holds, so the error says so, and it is not retried.

**A reply the provider stops partway keeps its text and says so.** The turn ends with `[stopped early: refused ...]` and the provider's own reason, when it gives one. No tool call in that reply is run. The same request to the same model usually gets the same answer, so [set a second model](#when-a-provider-stops-a-reply), try another one yourself, or start a new conversation without what was declined.

**A model that refuses the output ceiling is sent what fits, once.** Every call asks for up to `max_output_tokens` (32,000) of output. A model capped lower, or a server whose window must hold the prompt and the ceiling together, may refuse that; when its error names the ceiling, the call is sent again with what fits, and a cap the model states is kept for the session. A reply the ceiling cut names the figure it was sent.

**A call waits up to `model_call_read_timeout_s` (600 seconds) for each byte.** That is per read, not per answer, so a long answer that keeps arriving is never cut off. Ten minutes is long because a thinking model on a busy server can be silent for minutes before its first word. Lower it in `config.yaml` if your provider is never that slow; it takes effect at the next launch. The lookups for a model's context window and effort levels wait 30 seconds.

**While a call waits, both shells say so.** The TUI's prompt border shows `waiting 4m12s` until the first byte, and `last byte 14s` once a stream has been quiet for ten seconds. The CLI prints `.. waiting 1m00s for the model` after a minute, then every five minutes.

**A stop is never retried past.** Press **Escape** in the TUI, or **Ctrl+C** twice in the CLI. A call already waiting still has to come back or time out before the turn ends, but no further try is sent, and the turn ends as stopped with what it had drawn. An OpenAI-compatible stream is closed the moment you stop, so the server is not left sending the rest of the answer.

*Checked against release {release} (commit `{commit}`). The README's [credential stores](https://github.com/YahyaHammad/Venastine-Research-Harness/blob/main/README.md#three-credential-stores-deliberately-separate), [Reasoning effort](https://github.com/YahyaHammad/Venastine-Research-Harness/blob/main/README.md#reasoning-effort) and [Provider entries](https://github.com/YahyaHammad/Venastine-Research-Harness/blob/main/README.md#provider-entries) sections are the reference.*
