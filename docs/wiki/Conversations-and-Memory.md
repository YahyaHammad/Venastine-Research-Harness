# Conversations and Memory

Every conversation is stored, so you can leave and come back to it. A long one is condensed as it grows, without losing what was said, and the harness can carry facts and summaries from one conversation to another, but only when you say so. This page covers all three.

## Conversations

Each conversation is a *thread* with an id. They are kept in the harness's database: `~/.config/venastine/app.db` for a GitHub or npm-family install, and `app.db` in the directory you launched from for a clone.

| To | TUI | CLI |
|---|---|---|
| List your conversations | `/threads` or **Ctrl+T** | `/threads` |
| Open one by id | `/resume <id>` | `/resume <id>`, or launch with `--thread <id>` |
| Start a fresh one | `/new` | `/new` |

`/threads` lists conversations only, most recently active first, each row starting with its first message. It leaves out the fifteen or so internal threads each research run makes and the ones compaction makes, and shows the 200 most recent, saying so when it cuts the list. `/resume` opens any thread by id, however old. `/new` creates nothing until your next message, so `/new` twice leaves no empty thread behind.

**Opening a conversation replays it**, so you can see what you are picking up. Tool calls replay as one line each and their results do not, since one research turn can carry hundreds of kilobytes of fetched pages. A condensed conversation replays as you wrote it, never as its summary.

**`/goal <text>`** sets a standing objective for this thread, added to every turn in either shell and shown in a banner. `/goal clear` removes it.

## How long conversations are condensed

As a thread grows, older turns are summarised so the model's prompt stays inside its context window. **The stored conversation is never edited**: the summaries are what the model sees, and the full history is always kept.

**When it happens depends on the thread.** A chat condenses when its prompt reaches 90% of the model's context window. On a window under about 160,000 tokens it leaves more room than that, 16,000 tokens or a quarter of the window, whichever is less, so one large file read cannot overflow it. Research passes and subagents condense only at a hard limit just under the window, because spending a model call on that judgement mid-run is not worth it. You are warned shortly before a chat condenses, with room to pin something first. When it has condensed, its line says about how large the thread now is, and the TUI's context figure follows at once, marked as an estimate until the next call measures it. Two windows open on the same conversation can both condense it without either one moving its summary back.

| To | Use |
|---|---|
| Condense now | `/compact`, or `/compact --strength 1-5` to keep more (1) or less (5) this once |
| Keep recent turns word for word | Ask the model to `pin` them; `unpin` releases them. One pin may protect at most half the trigger |
| Change when this chat condenses | `/trigger 80k` in the TUI, for this session only; `/trigger off` goes back. `/model` clears it |
| Correct the model's context window | `/window 128k` in the TUI, remembered for that provider and model; `/window off` goes back. Useful when a gateway or a local server reports a default rather than your deployment's |

The most recent turns, and the turn in progress, are never condensed. The rest is tuned under `compaction` in `settings.json`:

| Key | Default | Meaning |
|---|---|---|
| `warning_margin_tokens` | 8000 | How far before the trigger you are warned |
| `keep_recent_tokens`, `keep_recent_turns` | 4000, 3 | The recent stretch that always stays word for word; whichever protects more wins |
| `strength` | 3 | How hard to compress, from about 40% kept at 1 to about 5% at 5. A summary is never asked for more than half of `max_output_tokens`, because it has to fit one reply |
| `strategy` | `chain` | `chain` summarises the last summary plus what followed it, so each fold costs the same; `rederive` summarises the original messages each time, which is more faithful and costs more |
| `trigger_tokens` | none | A fixed trigger instead of one derived from the window. Setting it turns the window-based trigger off |

A set of values that cannot work together, such as a warning margin above the trigger, is refused at startup.

## Carrying context between conversations

Nothing read or argued in one conversation reaches another unless you choose it.

- **`/summary`** distils this conversation and shows it. It describes; it does not condense what the model sees, which is `/compact`. From the command line, `--summary <thread>` prints one and exits. A summary that is still current is shown again without a model call.
- **`/ref`** picks another conversation and attaches its summary to this one as standing context, labelled so the model knows it comes from elsewhere. `/ref --list` shows what is attached and `/ref --clear` removes it. At launch, `--ref <thread>` does the same, up to three times.

## Durable memory

**`remember`** lets the model save a fact that outlives the conversation, for this project or for every project. It **asks you every time**, because a memory shapes conversations you have not started yet, and for the same reason an unattended research run can never use it.

| To | TUI | CLI |
|---|---|---|
| List the memories visible from here | `/memories` | `/memories`, or `--memories` |
| Delete one | `/forget`, which lets you pick from a list and then confirm | `/forget <id>`, or `--forget <id>` |

A memory is deleted by its id, never by matching text, so one command can never remove a memory you did not name. The model is shown the 50 most recent memories and told when there are more. An agent with `use_memory: false` in its file is shown none.

**`forget`** lets the model ask to delete one of its own memories when it stops being true. It is off until you set `forget_memories: true` in `config.yaml` or `/config`. Each memory the model is shown then starts with a short label, and the prompt you answer shows the memory itself and the model's reason. With it on, `remember` can also note when a fact will stop applying, such as "once PR #12 is merged", and `/memories` shows the note. Nothing is deleted by itself when that time comes.

The [privacy page](https://github.com/YahyaHammad/Venastine-Research-Harness/blob/main/docs/PRIVACY.md) lists everything the harness stores and how to delete each part.

*Checked against release {release} (commit `{commit}`). The README's [Long conversations condense themselves](https://github.com/YahyaHammad/Venastine-Research-Harness/blob/main/README.md#long-conversations-condense-themselves) and [Durable memory](https://github.com/YahyaHammad/Venastine-Research-Harness/blob/main/README.md#durable-memory) sections are the reference.*
