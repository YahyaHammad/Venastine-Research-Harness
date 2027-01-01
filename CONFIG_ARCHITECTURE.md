# CONFIG_ARCHITECTURE.md

**Why every value in `config.yaml` is what it is.**

`config.yaml` holds the harness's tunable values and says, in a line or two
per key, what each one *does*. This file is the other half: the argument. Most
of these numbers were chosen against a specific measurement or a specific
incident, several were reversed once, and a few are load-bearing in ways that
are invisible from the value alone. **Read the entry for a key before changing
it.** More than one of these has been "corrected" back to a value it was
deliberately moved away from.

The prose here was `config.py`'s, from the years when the values and their
history lived in one 1,210-line module of which 788 lines were comment. It was
carried over verbatim. Section headings are `config.py`'s own; the entry for
each key is named by its **`config.yaml` key**, so a key you are editing leads
straight here.

**Two things about that port, both worth knowing before you trust a
sentence here.** First, it is no longer verbatim in five places, each
marked and dated: the `tool_compute_timeout_s` arithmetic described a
value the code has not had for some time, three entries told the reader to
set something in `config.py` where an edit is now silently overwritten at
import, and one described a `settings.json` key that does not exist. The
rest is unchanged, so a diff against `config.py` before the migration is
still the way to check it. Second, **this file is hand-maintained from
here.** It was produced once by a migration script that was not kept;
nothing regenerates it, so a value's rationale moves when someone moves
it.

## How configuration is laid out

| File | Holds | Tier |
|---|---|---|
| `config.yaml` | every tunable value | harness, one location |
| `config_schema.py` | the schema, the environment overrides, the loader | -- |
| `config.py` | the same values as module attributes, for the code | -- |
| `~/.config/venastine/settings.json` | the user's overrides | user |
| `<project>/.venastine/settings.json` | a project's overrides, if trusted | project |

`settings.json` is merged across tiers by `core/config_loader.py`, and for the
keys it knows a **project's file beats the user's** (D29) because it is what
you authored versus what arrived with a directory you cloned. That precedence
is the reason for the two rules below.

### One location, and no override variable

`config.yaml` resolves from `config_schema.__file__`, beside `config.py`. There
is no user-tier copy, no project-tier copy, and **no environment variable that
redirects it**. That absence is a security property rather than an oversight.

`settings.json` refuses `shell_approval_mode`, `ensemble_models`,
`critic_model`, `embedder_model`, `fallback_model` and
`research.granted_tools` **by name** -- R12, E2, G7 and SQ7, each argued in
`ROADMAP_v2.md`, and FB2 in `ROADMAP_v4.md` -- and the argument is
always the same shape: a project's `settings.json` beats the user's and arrives
with a clone, so a key there would let a cloned repository set this harness's
approval posture or point its research passes at a provider you never chose. A
file that ships inside the harness, in exactly one place, carries none of that
risk. An `AGENT_CONFIG_FILE` variable would hand it straight back, and it would
look like the obvious sibling of `AGENT_ENV_FILE` and `APP_DB_PATH`. It is not:
those redirect *state*, and this is a shipped asset.

### The one location survives an npm update (batch 86)

`config.yaml` ships inside the package, and **npm replaces a package directory wholesale** -- measured with `npm pack` and two installs into a scratch prefix: an edited `max_output_tokens: 31337` came back as the shipped `16000`, and the new version's `max_steps` default arrived with it. So the rule above had a cost nobody had paid attention to: every value an npm user had chosen was discarded at each update.

The fix is a merge, **not a second location**. `config_update.py` keeps the pristine copy of the installed version and a mirror of the user's own file in `~/.config/venastine/config-state/`, and after an update it re-applies the difference onto whatever npm has just written. The live document is still the one inside the harness, still resolved from `__file__`, still with no variable that redirects it -- the state directory holds HISTORY, which is state, and state has always been redirectable here. A reader who finds a `config.yaml` under the home directory and concludes the user tier is back has found the mirror, which nothing reads at startup. A merge that stops part way is finished by the next launch: the bytes the new version shipped are staged in that directory before `config.yaml` is touched, and a retry reads those rather than a file that may already hold the merge (ROADMAP_v3 §119).

Two consequences worth stating. Keys the user never touched adopt the new version's defaults, and keys the new version adds arrive at theirs -- the merge starts FROM the shipped file, so that half needs no code. And the AUTHORITY keys are restored like any other, each one named in the report the launch prints: an update must neither silently loosen nor silently tighten the posture, and the file surviving is the status quo.

### Read once, at startup

`config.py` imports `config_schema`, which reads the file, folds the
environment into the raw document, and validates the result — **once**, in
that order. The environment goes in *before* validation so that there is one
model with the overrides already in it: applied afterwards they would reach
only the namespace `config.py` publishes, and `config_schema.current()` would
quietly disagree with `config.<NAME>` about any key that has a variable.
Nothing re-reads the file. `security/posture.py`
depends on that: `config` binding at import is what makes
`os.environ[...] = ...` unable to move the security posture, where anything
reading `os.environ` at call time would follow the mutation (UN1, and batch
37's asymmetry). `tools/builtin/shell.py` validates the approval mode at its
own import, so the values must be final before it runs.

Editing `config.yaml` while the harness is running therefore changes nothing
until the next launch.

### The keys marked AUTHORITY

The keys marked AUTHORITY decide what the harness may do to its host, or name a
provider it sends your content to. Nothing *unattended* can change them -- not a tool
call, not a settings file, not an environment variable.
`config_schema.HARNESS_AUTHORITY_KEYS` is the machine-readable list, and a
test holds it against `security/posture.Posture`'s fields and the six
by-name `settings.json` rejections. (Five ROADMAP markers, six keys:
`critic_model` and `embedder_model` share SQ7.)

**Batch 84 gave `/config` a route to them, behind a confirmation.** Until
then the rule was absolute: no in-session surface at all, a slash command
included. What changed is the reading of *why*. The `settings.json`
rejections argue from a file that arrives with a directory you cloned, and
the environment argument from a variable a subprocess can set; neither
describes a person typing at the prompt, who is the harness operator and is
the one `config.yaml` has always been edited by. The model cannot reach the
route -- `tui/commands.dispatch` is called from the prompt's submit handler
and nowhere else.

**What the file tools do here, stated accurately** (corrected in batch 87).
This said "the file tools refuse the harness install tree", and they do not:
`security/protected_paths.PROTECTED_SEGMENTS` is `{".venastine"}`, so
`file_ops._protected_path_error` denies a path carrying that segment and
returns None for `<install>/config.yaml`. The control that actually holds is
weaker and still real — `write` and `edit` ship **disabled** in
`tools` and cannot be enabled at runtime, and `protected_paths`
makes a workspace that overlaps the harness tree a *startup error*, so the
install tree is never inside the workspace and a write there is
approval-gated rather than auto-approved. `protected_paths.py` says why the
difference is worth a paragraph: a half-understood control is worse than
none.

The compensating control is that the confirmation says what the key
PERMITS, not "are you sure": `config_edit.AUTHORITY_EFFECT` carries one
sentence per key and a test fails if a key has none. (`sandbox_pass_proxy`
shows its sentence as a warning and is written without the question:
`config_edit.WARNED_KEYS`.) And the change still
does not take effect in the running process -- it is written to the file
and applied by relaunching, so the frozen posture is never edited under a
session that has already read it.

`ensemble_mode` is deliberately *not* one of them. It is a mode, persistable in
`settings.json`, and the worst it can do is spend more of a provider you
already chose -- the line `core/config_loader.py` draws between authority and
cost.

### Settings, groups and names (ROADMAP_v4 §177)

Every setting has a group, a level (everyday or advanced) and a one-line summary in
`config_catalog.py`, and `/config` lists them all, so none has to be known by name or
edited in the file. `config.yaml` is written in the same twelve groups.

About twenty settings changed their names, and pairs of switches became one word. The
constants `config.py` publishes kept theirs (`config_schema.CONSTANTS`), because run
records compare by them. `config_moves.py` is the one table from old names to new: the
update reads both versions' files through it before comparing them, the loader reads an
old name as the new one and the launch says so, and `/config` finds a setting by
either. Where a file holds both and they differ, a security setting takes the stricter
value and any other takes the one under its new name. The entries below carry the new
names; prose from before may use an old one where it tells what happened.

What the harness ships knowing about models and websites is in `facts.yaml`, beside this
file's subject and not part of it: eleven tables, 195 values, that a release corrects.
`models` and `sites` in `config.yaml` hold only what a person changed. When the tables
were keys, one edited entry kept the whole table from ever being corrected again.

### The guided setup's draft, and what an update leaves behind (ROADMAP_v4 §178)

The installer collects choices in a `config_edit.Draft`: the document's text with each choice
spliced in, held in memory, and read by `/config`'s own catalogue and editors while the setup
is open. Its one write goes through the same checks as `/config`'s. If the file was saved by
something else meanwhile, the choices are put onto that file, and a setting that was itself
changed there stops the write.

The update merge saves what it did as data too: `changes.json`, beside its other records in
`~/.config/venastine/config-state/<install>/`, with the settings added, the defaults that
moved under somebody who had not set them, and the settings that were renamed. The setup reads
it to decide whether an update is worth a question, and deletes it once it has been seen. Two
updates in a row are merged into one record.

`venastine --set name=value` is a draft with nobody at the screen. It refuses the keys marked
AUTHORITY, because there is no one to ask.

### Two values with no key in the file

Both are derived in `config_schema.derived_values()` because neither is a static
default, and giving either a key would change behaviour:

- **`OUTPUT_DIR`** is `AGENT_OUTPUT_DIR`, else `<AGENT_WORKSPACE or ".">/output`
  -- one expression with no branch in it. Its `"."` was not `workspace_dir`'s
  default until ROADMAP_v3 §123 moved that from `"./workspace"`, so an unset
  variable meant `./output` beside the workspace then and inside it now. A key would have to be ignored whenever
  `AGENT_WORKSPACE` is named, which is the branch this form exists to avoid.
- **`WORKSPACE_DIR_EXPLICIT`** answers "was this workspace named as the project?",
  and since batch 111 it has **two inputs, OR'd**: the **presence** of
  `AGENT_WORKSPACE`, never its value, and the `workspace_is_project` key. The
  presence rule is why the variable cannot be a value test -- a `workspace_dir`
  naming a subfolder (the shipped `./workspace` until §123) would otherwise
  move the project one level down for everyone who set nothing else, and YAML
  cannot express "was this variable named?". The key exists because that left a
  person editing `config.yaml` with no way to say it at all (TECHNICAL_DEBT 28),
  which cost them a refused launch telling them to set a variable in a session
  where they had just set the key. Still live from batch 107: an unset variable
  and an undeclared key make the LAUNCH DIRECTORY the project, and
  `protected_paths.check_project` refuses that at startup when it is the install
  tree (TECHNICAL_DEBT 26).

### The environment variables

`AGENT_MODEL`, `APP_DB_PATH`, `AGENT_WORKSPACE`, `AGENT_SHELL` and
`AGENT_SANDBOX_IMAGE` each override one key; `AGENT_OUTPUT_DIR` and
`AGENT_WORKSPACE` feed the two derived values above.
`config_schema.ENV_OVERRIDES` is the table, and `HARNESS_ENV_VARS` the full
list, so neither has to be maintained by hand anywhere else. An override is
folded into the document before validation, so it goes through the same type
check the file's own value does.

Note that there is **no variable for `config.yaml`'s own path** — see *One
location, and no override variable* above. That is the one absence in this
list which is a decision rather than an omission.


## Contents

- [Model and loop](#model-and-loop)
- [Loop control](#loop-control)
- [Subagents (ROADMAP_v2 §18)](#subagents-roadmap_v2-18)
- [The active agent (ROADMAP_v3 §59)](#the-active-agent-roadmap_v3-59)
- [Deep research pipeline](#deep-research-pipeline)
- [Spend cap (batch 27, #4)](#spend-cap-batch-27-4)
- [Ensemble mode (ROADMAP §10, as redesigned by its revisit)](#ensemble-mode-roadmap-10-as-redesigned-by-its-revisit)
- [Sampling-parameter support (ROADMAP_v2 §16 prerequisite)](#sampling-parameter-support-roadmap_v2-16-prerequisite)
- [Critic-model routing (ROADMAP §11)](#critic-model-routing-roadmap-11)
- [Embedder routing (ROADMAP_v2 §45, SQ2/SQ7)](#embedder-routing-roadmap_v2-45-sq2sq7)
- [Source authority: domain classes (ROADMAP_v2 §45, SQ4)](#source-authority-domain-classes-roadmap_v2-45-sq4)
- [The sources/ artifact (ROADMAP_v2 §45, SQ8)](#the-sources-artifact-roadmap_v2-45-sq8)
- [The report (ROADMAP_v3 §110, AD2)](#the-report-roadmap_v3-110-ad2)
- [Scholarly authority: OpenAlex (ROADMAP_v2 §45, SQ5/SQ9)](#scholarly-authority-openalex-roadmap_v2-45-sq5sq9)
- [Reasoning effort (ROADMAP_v2 §16; default changed batch 25, #139)](#reasoning-effort-roadmap_v2-16-default-changed-batch-25-139)
- [Database](#database)
- [Output artifacts](#output-artifacts)
- [File-ops workspace (ROADMAP §6)](#file-ops-workspace-roadmap-6)
- [/init (ROADMAP_v2 §24)](#init-roadmap_v2-24)
- [MCP teardown (ROADMAP_v2 §37 F6, #64)](#mcp-teardown-roadmap_v2-37-f6-64)
- [Plugins (ROADMAP_v4 §166)](#plugins-roadmap_v3-94)
- [Network limits (ROADMAP_v3 §53)](#network-limits-roadmap_v3-53)
- [Reading web pages and PDFs (ROADMAP_v3 §92)](#reading-web-pages-and-pdfs-roadmap_v3-92)
- [Presets (ROADMAP_v3 §141)](#presets-roadmap_v3-141)
- [Shell / sandbox (ROADMAP §7)](#shell-sandbox-roadmap-7)
- [Output redaction (#167/#49, batch 20)](#output-redaction-16749-batch-20)
- [Compaction (ROADMAP_v2 §21)](#compaction-roadmap_v2-21)
- [Catalog text (ROADMAP_v2 §32, A5)](#catalog-text-roadmap_v2-32-a5)
- [Summaries, references and the checklist (ROADMAP_v2 §21c / §23)](#summaries-references-and-the-checklist-roadmap_v2-21c-23)
- [Context windows (ROADMAP_v2 §21 M1, as amended by batches 30 and 44)](#context-windows-roadmap_v2-21-m1-as-amended-by-batches-30-and-44)
- [Tool permissions and approvals (ROADMAP_v2 §15, D24)](#tool-permissions-and-approvals-roadmap_v2-15-d24)

---

## Model and loop

### `default_model`

--- Model / loop settings -- these were missing; call_model, RunAgentLoop,
and database.py all depend on them ---

### `max_output_tokens`

Per-call output ceiling. Raised from 4096 in ROADMAP_v2 §16: on current
Anthropic models max_output_tokens caps THINKING PLUS RESPONSE TEXT together, so
4096 truncated answers mid-sentence as soon as reasoning effort was
enabled. There is no default cumulative budget for it to interact with any
more (batch 27, #4): spend is uncapped unless settings.json
max_token_budget says otherwise.

A reply that reaches it is reported since ROADMAP_v3 §104 (batch 289), in
every provider's spelling: a chat turn ends `[stopped early: max_output_tokens --
the reply reached the 16,000-token output ceiling (max_output_tokens in
config.yaml)]`, a research pass's JSON answer it cut is used only if it
still parses and otherwise fails the pass naming this key, and a resume
after raising it asks the pass once for the whole answer. It was the remedy
for a JSON pass that answers for many claims in one call until §104's
batching (OC2) was built in batch 350; `research_claims_per_call` is the
other half now.

32,000 since batch 302 (ROADMAP_v3 §127, OC9), the owner's figure; 16,000
from batch 16 until then. Nothing clamps it to a model, so a model capped
below it, or a server whose window must hold the prompt and the ceiling
together, refuses it where it took 16,000 -- and the owner's rule is that no
change may make a provider refuse a call it took before. OC8 answers that at
the call, not here: a refusal that names the ceiling is sent once more with
what fits -- the cap it states (kept for the session), the room its window
leaves (not kept, it depends on the prompt), or 16,000 when it states no
number -- and a cut reply's message names the figure that call was sent.

## Loop control

### `max_steps`

Raised from 20 in batch 16 (#45): this is THE default step ceiling -- the
`or config.MAX_ITERATIONS` fallback at every agent-shaped call site, the
value an invalid `max_steps:` frontmatter field is repaired to, and the
ceiling of every chat turn and research pass that does not name its own.

250 since batch 369 (ROADMAP_v3 §127, OC13), the owner's figure, one key for
chat turns and research passes alike; 100 from batch 302 and 50 from batch
16. A step is one reply from the model, and a reply can call several tools.
A research pass that reaches the ceiling with nothing written fails the run,
so the ceiling is also how much a pass can read before it must answer. The
fetch cache's entry cap (`tools/builtin/_net_common.MAX_ENTRIES`, §52 RB6)
is derived from it -- a pass that asks for a page a step makes at most this
many calls, and a redirecting fetch keeps two keys -- so it rose with it, to
512, and a test holds the relation rather than the number. A value set above
255 outgrows that cap.

### `model_call_max_retries`

Batch 91. Nothing retried a model call before this, and the SDKs cover less
than they appear to: openai and anthropic retry a request that fails BEFORE
its stream opens (408/409/429/5xx, connection errors, twice each), but an
error sent inside a stream that opened with 200 is raised straight up by
both, and google-genai retries nothing at all unless told to (1.0.0,
2.29.0 since batch 172, and 2.32.0 since batch 234, measured on a 503:
with no `retry_options` it makes one attempt).
OpenRouter reports an
overloaded upstream exactly that way -- "The service is temporarily
unavailable", "Upstream idle timeout exceeded" -- which failed four nested
subagents in the run that prompted this.

Two, so a call gets three attempts. Batch 91 KEPT the SDK retries (owner
decision), inside each attempt, so the worst case was nine HTTP requests
for one call. Batch 284 turned them off (ROADMAP_v3 §102, MW1, the owner's
answer to a measurement). Against an endpoint that never answers, a turn
made fifteen requests: nine for the call and six for the lookups in front
of it. The SDKs also logged their retries where no screen shows them. Their
retry-after handling, the reason for keeping them, is the harness's own
now, `retry-after-ms` and `x-should-retry` included. A run that was stopped
is not retried (MW4). `core/provider_errors.py`
decides what qualifies -- temporary provider errors only, never a bad
request, an auth failure or a harness bug -- and `core/loop.py` decides
WHEN: a run whose output reaches no screen is retried whatever it had
streamed, a run someone is watching only before its first delta, because a
transcript row cannot be taken back.

### `model_call_retry_base_delay_s`

Batch 91. Three seconds, then six, with a quarter either way of jitter.
Deliberately slower than the SDKs' half-second start (owner decision): these
retries sit ABOVE the SDK's own, so by the time one fires the provider has
already refused several requests in quick succession, and a rate limit met
with more of the same only extends itself. The jitter is for siblings: the
failures that prompted this came in pairs from one parallel spawn batch, and
without it they would retry in the same instant. A server's retry-after can
lengthen a wait, never shorten it, up to 60 seconds.

### `model_call_read_timeout_s`

Batch 284 (ROADMAP_v3 §102, MW2). How long one attempt waits for its next
byte: the first token, or the next piece of a stream. It applies PER READ,
which is httpx's meaning, so an answer that keeps arriving is never cut,
however long it is. The default is 600, the openai and anthropic SDKs' own
figure, kept by the owner's choice. A thinking model on a busy server can be
silent for minutes before its first token, and a shorter default would
turn slow into failed.

Every provider uses it:

- openai and anthropic take it as `Timeout(600, connect=5.0)`. Their own
  connect figure is kept, so a host that does not answer at all still fails
  in seconds.
- google-genai takes it as `HttpOptions.timeout`, in milliseconds, covering
  the connect too. Before this it had NO timeout. Measured: a stalled
  endpoint was still blocked after twenty seconds on its first request, and
  nothing would have ended it.

The metadata lookups in front of a call (a model's context window, its
effort levels, the provider's listing) are not model calls. They wait 30
seconds, `core/client.py`'s `LOOKUP_READ_TIMEOUT_S`, and each already warns
and falls back when it fails.

The key is read when a client is built, once per provider per process, so a
change takes effect at the next launch.

## Subagents (ROADMAP_v2 §18)

### `subagent_max_depth`

Maximum spawn_subagent nesting. The counter lives on
ToolContext.subagent_depth; this is the value it is checked against (C3).

### `subagent_max_parallel`

§47 slice 8 (NA10). How many calls of one response may run at once, for
tools whose ToolSpec declares `parallel`. A ceiling, not a target: a
response naming fewer runs fewer, and a response naming more runs them in
waves of this size. 1 makes the parallel path behave exactly like the
sequential one, which is the escape hatch if concurrency is ever suspect.

Three because that is the case the design keeps citing -- one turn
spawning `explore` three times -- and because three children at depth 1,
each able to nest to SUBAGENT_MAX_DEPTH, is a bounded worst case for the
serialised approval queue and for the SQLite writers.

## The active agent (ROADMAP_v3 §59)

### `agent_cycle`

UI3, UI5 and UI6. The agents shift+tab steps through in the TUI's prompt,
in order. The cycle is short on purpose. Twelve or more built-in, user and
project agents would make a list to scroll through, not a cycle, and the
request was for moving between two or three ways of working.

**`default` is always the first stop and is never listed** (UI6). The
plain harness is then never more than a few presses away, and no roster can
strand a user in an agent. A `default` entry is ignored rather than refused:
the stop is already there.

**Names, checked when the key is pressed.** The user and project tiers are
discovered after this file is read, so the schema cannot know whether a
project's agent exists. A name no tier provides is skipped and named in the
transcript once per session. Refusing the launch over it would make a
project agent's absence a reason not to start.

**Here and not in an agent's frontmatter** (UI5, the owner's choice). A
frontmatter flag would let a project's agent add itself to the user's cycle,
and the order would have to come from tier and file name.

An empty list gives shift+tab back to Textual's reverse focus, which is
what it did before §59. `/agent <name>` reaches every agent, listed or not.

## Deep research pipeline

### `research_revision_rounds`

max revise/re-validate loop iterations per claim before fallback

### `research_format_retries`

max corrective follow-up attempts when a pass returns malformed JSON

(total attempts per pass = MAX_JSON_RETRIES + 1). See ROADMAP §3.

Since batch 267 the same budget covers Pass 1 and Final synthesis coming back with no
text at all: each is asked again that many times, then the pass fails (ROADMAP_v3 §95,
RO6 amended).

### `research_claims_per_call`

How many claims Passes 3a, 3b, 4, 6a and 6b ask about in one call (ROADMAP_v3 §104, OC2,
batch 350). Shipped **20**.

Each of those passes answers for every claim it is given in one reply, and a long run's reply
outgrew the provider's output ceiling: the researcher's Pass 3a grounded 63 claims in one
answer and was cut at character 36,142. Since OC1 a cut answer fails the pass at once, naming
`max_output_tokens`; this is the other half of the remedy, a smaller question. More claims than this
are split into batches, run one after another (OC12), each claim with the others that name
the same entity first, and a batch the ceiling still cuts is asked again as two halves, once.

**20 is the proposal's number, and it is measured against the ceiling, not the model.** A
stored 77-claim run's grounding answer was 26,812 characters, about 350 per claim, and the
researcher's 63-claim answer was cut past character 36,142, at least 570 per claim. At those
rates 20 claims is 7,000 to 11,500 characters, a few thousand tokens under the 32,000-token
ceiling, which leaves the rest for thinking where a provider counts both against it. A run
of 20 claims or fewer asks exactly what it asked before: one call, the same input.

**0 turns batching off**: every claim in one call, and a cut answer fails the pass as OC1
says, with no halves. Raising it trades calls for size; lowering it below about 10 mostly
adds calls, since Pass 3a then researches more shared entities in more than one batch.

A run records the number it used in its settings (`limits.research_claims_per_call`), so two
runs compared under §115 say whether they were batched alike, and a resume continues with
the claims a failed batch was asked about, whatever this number is now (OC11).

### `plan_wider_queries`

ROADMAP_v3 §112 (LG4, LG21, LG22). Whether Pass 0's plan also writes three to six searches
for work on the same problem in other fields, and Pass 1 is told to try them. Lines of research
that solve one problem often do not cite each other, because each has its own words for it, so a
search in the question's own words does not find them.

The plan is told to take the question's own subject out of it first and then to write one search
for each other field that meets what is left. That order matters: asked only to use another
field's words, a live model wrote searches of the question's own field.

OFF BY DEFAULT, by `synthesis_outline`'s rule: it changes what every run reads, and no graded
study has shown the answers are better for it (§115). It costs Pass 1 up to six more searches and
whatever they lead it to read, for each ensemble candidate. `docs/STUDIES.md` says how to run a
study; its `with-wider-queries` arm sends exactly what this does, and is refused while this is on.
The trace says how many searches the plan wrote. A resumed run whose plan holds none is told of none.

### `read_whole_sources`

ROADMAP_v3 §116 (QA3, QA5, QA6). Whether Pass 1 is also told to read the whole of each source its
answer relies on, and to search for a citation it has in mind rather than write it from memory.
Left to itself a model often opens a paper, reads one page and goes on.

The same words say how to do that within what a pass is given. A page is 10,000 characters, so a
long paper is several, and it is told to ask for all that are left in one reply. A pass has no time
limit but stops at `max_steps` replies, and a draft that has not been started by then fails the
run, so it is told to choose its sources, read those whole, and write.

Then it is asked. Once the draft is written the harness lists each document the pass opened and did
not read to its end, with the offsets left, and asks for the pages the answer relies on and the whole
answer again. It asks once, and not at all when nothing was left unread or when a ceiling or the spend
cap ended the draft. The first draft stands if the
model reads nothing more, or does not finish, or replies with a remark instead of a draft, so a run is
never worse off for the ask; the trace says what was unread and which draft stands.

On the one model it was tried on, an inexpensive one at low effort, four runs opened 27 documents longer
than a page and had read none of them whole when their drafts were written. After the ask they had read
17 whole. The ask was between a seventh and a third of what each pass sent.

OFF BY DEFAULT, by `synthesis_outline`'s rule: no graded study has shown the answers are better for
it (§115), and every page read is sent again with each later reply of the pass. `docs/STUDIES.md`
says how to run a study; its `with-whole-sources` arm sends exactly what this does, the ask included, and is refused
while this is on.

### `read_pages_together`

ROADMAP_v3 §106 (SO4, SO8). Whether the three passes that read sources, 1, 3a and 6b, are also told to
ask for all the pages they need of a long document in one reply. `fetch_url` hands a document over
10,000 characters at a time, and a pass that asks for one page, reads it and asks for the next sends
everything before it again each time. How much of a document to read is left to the pass:
`read_whole_sources` is the setting that asks for more reading. With both on, Pass 1 is given both.

The one model it was tried on, an inexpensive one at low effort, did as it was told about half the time,
almost all of it in Pass 1, and asked for more pages of a document than runs without it had gone on to
read. So it saves replies, and it is not shown to save tokens.

OFF BY DEFAULT, by `synthesis_outline`'s rule: no graded study has shown what it does to a run (§115).
`docs/STUDIES.md` says how to run a study; its `with-pages-at-once` arm sends exactly what this does, and
is refused while this is on. The study's results set the arm's tokens beside its pipeline run's on the
same passes, which is the measurement this one is missing.

### `recheck_conclusions`

ROADMAP_v3 §111 (DG3, DG11-DG14). Whether a conclusion that rests on a weak claim is revised once more.
Pass 2 records which claims each claim uses as premises. With this on, once the 6a/6b loop is over, every
`synthesis` or `speculative` claim still above LOW that names a LOW or UNVERIFIED claim as a premise goes
back through Passes 6a and 6b, told which premise, how it reads now and what limited it. 6a is asked to say
what is left of the claim if the premise is false: to state the condition it depends on, or put that on the
part that needs it. A claim that does not use the premise is to come back unchanged.

**It never lowers a tier for a premise.** The links are a model's: measured on one inexpensive model, about
four in five of a conclusion's name something it draws on, and about half something it needs. That is
enough to have the claim looked at again and not to score it. 6b's critic does score the conclusion, as it
does any revised claim, so a tier can fall for what the critic finds.

It happens once a run and costs one more round of the two passes, in a run that has such a conclusion. The
trace says which claims went back and why, or that none did, and `02_claims.json` gives each claim's
`rechecked_for`.

OFF BY DEFAULT, by `synthesis_outline`'s rule: no graded study has shown a report is better for it (§115).
Its study arm is `with-rechecked-conclusions`, which sends exactly what this does, starts where its pipeline
run's loop ended, and is refused while this is on.

## Spend cap (batch 27, #4)

There is NO default spend ceiling any more. The loop's cumulative
input+output counter is a BILLING meter -- the prompt is re-sent and
re-billed on every step of a tool-using turn, so it grows quadratically
in steps, which is correct as billing and meaningless as a size limit.
Reading it as "how large may a thread get" is the defect TECHNICAL_DEBT
item 9 recorded; size reasoning reads ModelResponse.turn_new_tokens and
memory.last_input_tokens now, and compaction keys off measured context
size (it never keyed off this number).

A user who wants a hard ceiling sets settings.json `max_token_budget`
(int tokens per _run() invocation -- one user turn, one research pass,
one /init run). core/config_loader.spend_cap() resolves it, and the
headroom advisory in effective_compaction() speaks only when a cap is
configured. Hard limits at the provider remain the stronger instrument:
they see the same bill and cannot be forgotten by a code path. The three
constants this file used to carry (MAX_TOKEN_BUDGET 250k,
RESEARCH_PASS_TOKEN_BUDGET 1M for passes, INIT_TOKEN_BUDGET 1M) died
here -- the two 1M envelopes existed only because the 250k chat value
was misread as bounding pass context (the Pass-1-with-14-tool-calls
incident in DEVLOG), and with no default cap there is nothing to work
around.

Deferred for now (core sequential pipeline only, per current scope):
```text
  (none remaining -- ensemble_mode/ensemble_n built in ROADMAP §10,
   critic_model built in ROADMAP §11)
```

## Ensemble mode (ROADMAP §10, as redesigned by its revisit)

### `ensemble_mode`

Run Pass 1 once per entry below, then extract the union of claims across
candidates, and send a factual claim at most half of them asserted to Pass
6a/6b to be checked (ROADMAP_v3 §90). Off by default.

DIVERSITY COMES FROM DIFFERENT MODELS, NOT DIFFERENT SAMPLING (E1). §10
originally raised `temperature` on N runs of one model. That could not work
on current Anthropic models, which reject sampling parameters outright (see
MODELS_REJECTING_SAMPLING_PARAMS), so the section was built, documented as
working, and could not execute against this harness's own default model.
ENSEMBLE_TEMPERATURE is deleted rather than repaired: it was an ABSOLUTE
value being used as though it were a raise, so what "1.0" meant differed
per provider, and so did how much diversity a run actually got.

The deeper reason is §11's, verbatim: "a model checking its own output for
errors shares that model's blind spots." N samples of one model agree most
confidently on that model's systematic errors, which is exactly where a
research harness needs agreement to mean something. Different models do
not share blind spots, so their agreement is real evidence.

N is len(ENSEMBLE_MODELS) -- derived, never configured separately (E3). The
denominator of a confidence score must not be able to disagree with the
roster that produced it.

`config.yaml` ONLY, deliberately -- there is no settings.json key for
this, following `critic_model` (E2). Trusting a cloned repo already lets it pick
the provider and multiply pipeline cost; a project-tier list of N providers
is that same grant multiplied by N.

Fewer than two DISTINCT (provider_name, model) pairs is refused, not
tolerated: one model cannot disagree with itself, so every claim would
score maximal consistency and Pass 5 would read that as confidence. That
is the original defect, and repeating the same entry N times is the way to
recreate it through this config.

### `ensemble_models`

Example, as it is written in `config.yaml` -- a sequence of mappings,
not the Python assignment this example used to show:

```yaml
ensemble_models:
  - {provider_name: ANTHROPIC, model: claude-opus-5}
  - {provider_name: OPENAI, model: gpt-5.1}
  - {provider_name: GOOGLE, model: gemini-2.5-pro}
```

## Sampling-parameter support (ROADMAP_v2 §16 prerequisite)

### `models_rejecting_sampling_params`  (in `facts.yaml`)

Models that reject temperature/top_p/top_k. Current Anthropic models
removed these parameters outright (any value returns HTTP 400); Sonnet 5
rejects non-default values. Steering is expected to happen through
prompting and MODEL_EFFORT_LEVELS instead.

A static table rather than a capability query: the Models API capability
tree does not report sampling support, so unlike effort levels (which ARE
queryable, see MODEL_EFFORT_LEVELS) there is nothing to ask. Same posture
as §21's MODEL_CONTEXT_WINDOWS -- honest about being incomplete, and
incompleteness is safe here because the failure is a loud 400, not a
silent wrong answer.

EXCEPT FOR A MODEL THAT IGNORES THEM, which is why two Google names are
listed (ROADMAP_v3 §87, A82). Gemini 3.6 Flash and 3.5 Flash-Lite ignore
the parameters: no error, no effect. Google says every later Gemini will do
the same and then refuse them with a 400, so a new Gemini belongs here when
it ships. OpenAI's reasoning models are NOT listed: core/client.py drops a
temperature on OPENAI whenever a reasoning effort other than "none" is
sent, which is OpenAI's documented rule and needs no names.

ON ANTHROPIC THE LIST IS NOT CONSULTED, since batch 234 (A82, amended).
anthropic 2.x sends API version 2026-10-21, which refuses all three
parameters on every model, even at the default, so core/client.py drops a
temperature there on every model. The claude names stay, and the five
5.x-generation ones were added (Fable 5.1, Mythos 5.1, Opus 5.5, Sonnet
5.5, Haiku 5.5), for Claude reached by its bare name through an
OpenAI-compatible gateway, which still sends whatever it is given.

## Critic-model routing (ROADMAP §11)

### `critic_model`

Route the critic/grounding passes (3a, 3b, 6b) to a different model than
the generator, so a model isn't checking its own output for errors.
None means every pass uses the same provider/model — no special routing.
Example to enable: {"provider_name": "OPENAI", "model": "gpt-5.1"}

## The second model (ROADMAP_v4 §180)

### `fallback_model`

The model a turn or a research pass goes on with when its own provider stops
a reply for its content. It is sent the same request once, unchanged, and
answers until that turn or pass ends. None -- the default -- means the turn
ends there and says why.

`config.yaml` ONLY, with no settings.json key (FB2): it is sent the whole
conversation, so choosing it is a grant. `/fallback` writes to the user-tier
store in core/pipeline_models.py, which OUTRANKS this.
Example: {"provider_name": "OPENAI", "model": "gpt-5.1"}

## Embedder routing (ROADMAP_v2 §45, SQ2/SQ7)

### `embedder_model`

The model that turns a claim and a source passage into vectors, so
`similarity_score` is a cosine rather than a self-report. None -- the
default -- means the pipeline warns once at launch and falls back to the
grounding model's own number, under source_grounding.md's anchored
rubric.

`config.yaml` ONLY, with no settings.json key, following `critic_model`
and `ensemble_models` (E2): choosing a provider is a grant, and this one sends
claim text and fetched page text to whoever is named. `/embedder` writes
to the user-tier store in core/pipeline_models.py, which OUTRANKS this.
Example: {"provider_name": "OPENAI", "model": "text-embedding-3-small"}

### `similarity_calibration`  (in `facts.yaml`)

Asymmetric embedders score materially worse without their prefixes and
produce NO ERROR AT ALL when they are missing, which is why this is a
table rather than something inferred. Keyed by a substring of the model
slug, longest match wins; a model matching nothing gets no prefix, which
is correct for every symmetric embedder (OpenAI's, Cohere's, Voyage's).

`task_type` is Google's equivalent and is ignored by every other
provider. Incomplete on purpose: an unlisted asymmetric model scores
lower than it should, which is visible in the artifact as a low cosine
on a source that plainly matches -- and adding a row is the fix.
Raw cosine is NOT a 0-1 score, and treating it as one is the quiet way
to publish a wrong number. Unrelated text sits near 0.1 on some models
and above 0.7 on others, so the same passage would score "irrelevant" on
one embedder and "supports the claim" on another. This maps the useful
band onto 0-1: below `floor` is noise, above `ceiling` is as close as
that model gets.

Keyed by a substring of the model slug, longest match wins; anything
unlisted takes DEFAULT_SIMILARITY_CALIBRATION. The RAW cosine is always
recorded beside the calibrated score, so a bad row here is visible in
the artifact and fixable after the fact rather than baked in.

### `default_similarity_calibration`  (in `facts.yaml`)

### `embedder_prefixes`  (in `facts.yaml`)

## Source authority: domain classes (ROADMAP_v2 §45, SQ4)

### `domain_authority_classes`  (in `facts.yaml`)

What a source is worth before anything is known about the specific page.
Two tables, deliberately: a CLASS carries the number, and a SUFFIX names
which class a host belongs to. A user who thinks preprints deserve more
edits one number; a user adding their field's own trusted domain edits a
membership. One combined {suffix: score} table would make the first of
those a find-and-replace across a hundred rows.

THE SIGNAL IS A RESTRICTED REGISTRY, NOT A FAMILIAR SUFFIX. `.gov`,
`.mil`, `.int` and `.edu` gate registration -- you cannot buy one -- and
so do `gov.uk`, `ac.uk`, `gc.ca` and their equivalents worldwide, which
is why source_scoring derives the `<kind>.<cc>` forms rather than
enumerating them here. `.org` gates nothing at all and never has, so it
sits barely above `.com`; treating it as trustworthy is the single most
common version of this mistake.

INCOMPLETE ON PURPOSE, and safe when incomplete: an unlisted host takes
DEFAULT_DOMAIN_AUTHORITY, which is the generic-commercial number. The
failure mode is a good source scored ordinary, never a bad source scored
authoritative, and the model's bounded adjustment (below) is the route
for the first.

**Notes on individual entries.**

.gov .mil .int .edu, gov.uk, ac.uk...
WHO, UN, World Bank, OECD, EU
IETF, W3C, ISO, NIST, IEC
not peer reviewed; §45 SQ5 refines this
encyclopaedias -- a pointer to a source
an unrestricted registry, small bump

### `default_domain_authority`

== generic_commercial, for an unknown host

### `domain_authority_suffixes`  (in `facts.yaml`)

host suffix -> class. Longest suffix wins, so `blogs.nature.com` can be
listed separately from `nature.com` if it ever needs to be.

**Notes on individual entries.**

Restricted registries. The bare TLDs; the `<kind>.<cc>` second-level
forms are derived in source_scoring.py rather than listed.
Intergovernmental bodies, whose hosts are ordinary .org/.int names.
Standards bodies.
Peer-reviewed publishers and indexes.
Preprint servers and repositories -- not peer reviewed.
News organisations with a correction policy and a masthead. An
ALLOWLIST, because "news site" is not a property of a domain suffix
and the alternative is scoring every .com that publishes articles.
Tertiary references -- they summarise sources rather than being one.
Blog and newsletter platforms: the host says nothing about the author.
Forums and Q&A. Often correct, never attributable.
Social media. Speculation and unattributed claims travel here fastest,
which is the whole reason a claim needs grounding elsewhere.
Aggregators that republish without attribution, and image boards with
no text to ground anything in. The measured case: a Pinterest pin
scored similarity 1.0 on a Nobel Prize claim.

### `authority_adjustment_cap`

How far the model may move a computed authority, in either direction
(§45, SQ4). Small on purpose: it is a correction for what a domain
cannot see -- a primary source on an ordinary host, an opinion column on
a masthead -- not a second opinion about the number. An adjustment
arriving without a reason is discarded rather than clamped.

## The sources/ artifact (ROADMAP_v2 §45, SQ8)

### `persist_source_text`

Whether output/<run_id>/sources/ keeps the TEXT each cited page served,
or only its hash, size and provenance.

On by default, because it is what makes a similarity score reproducible
after the run -- and the directory output_writer has created since §12
was described by fetch_url.py's own comment for just as long. Everything
written there has been through redact_output_text on entry to the
corpus.

ROADMAP_v3 §52 (RB1) is what makes that sentence true again for a paged
document, and it was measured false first. §51 cut a page out of the
body before the redactor saw it, so a credential straddling character
5,000 matched nothing in either page and PG7's append rejoined it here
-- reproduced end to end into artifact_entries(), which is exactly what
this directory is written from. fetch_url redacts the whole body before
it cuts now, so the halves never exist.

It is new data at rest, so it has a switch and PRIVACY.md says what it
holds. Turning it off costs the audit trail, not the scores: the corpus
still exists in memory for the run that computes them.

## The report (ROADMAP_v3 §110, AD2, AD4)

### `report_style`

Which file a research run's `report.md` is, and so what the TUI's answer,
`/copy report` and the CLI's printout show when the run ends.

`synthesis`, the default, is the report final synthesis writes from the
claims, as before §110, opening now with a link to `01_annotated_draft.md`,
and since §111 to `claim_graph.html`.
`draft-first` makes `report.md` the annotated draft itself -- the Pass 1
draft with each claim's id and tier marked where it was made, and an entry
per claim after it -- and keeps the synthesis as `report_synthesis.md`.
Every run writes both files and `01_raw_response.md`, whichever this says;
the setting only picks which one is "the report".

The synthesis stays the default because the two serve different readers.
The researcher §110 was built for reads the draft, because it sets its
assumptions out one at a time and the synthesis hides how its points lean
on each other; an annotated draft is also long, and the same researcher
said a reader skimming would count that against it. The owner chose the
default (batch 285).

A cosmetic key, and not an authority key: it changes which of two files a
run already wrote is called the report, and nothing the harness may call
or run.

### `synthesis_outline`

ROADMAP_v3 §110 (AD3, AD4). Whether final synthesis is given the outline of
the draft its claims were taken from: the draft's headings in order, and
under each the ids of the claims made there. It is told to follow the
argument the draft made rather than arrange the claims afresh. Without it
the synthesis sees the claims as a flat list and never the draft, which is
how a report comes to lose the order a reader needs to reject one step and
know what falls with it.

OFF BY DEFAULT, and not because of what it costs: an outline is a line for
each heading and an id for each claim. It changes the text of every report,
and no study has shown the reports are better for it. The rule for such a
change is §115's: a graded study first. The owner chose a setting over
waiting for one (batch 365), so the study decides the default and a reader
who wants the draft's order can have it now. `docs/STUDIES.md` says how to
run one; its `with-outline` arm sends exactly what this does, and is refused
while this is on, since every run would then be that arm.

It changes the synthesis only. `01_annotated_draft.md`, `report_style` and
the claims are what they were. The run's settings record says when it was
on.

## Scholarly authority: OpenAlex (ROADMAP_v2 §45, SQ5/SQ9)

### `scholar_lookup`

OFF BY DEFAULT. This is the first network call in this harness made by
something that is not a registered tool, so it bypasses the approval
registry and granted_calls.json -- and an out-of-the-box run must make
no call the user did not ask for. With it off, a paper takes its
preprint-server or publisher domain class and nothing else.

### `scholar_api_url`

`OPENALEX_API_KEY` (in the environment or `.env`, never in this file) is
sent only when this names `https://api.openalex.org` (ROADMAP_v3 §107,
OA1). A key is a bearer credential, so a mirror, a proxy or a typo here
gets every lookup without it, and the run's trace says so once.

### `scholar_timeout_s`

### `scholar_max_retries`

Counts the attempts a failure is worth, and a 429 that is a pace rather
than a spent budget is one of them (§107, OA3). A 404 is an answer -- no
record -- and is never retried; neither is a 401, a 403 or a spent daily
budget, each of which ends the lookups for the run (OA4).

### `scholar_retry_base_delay_s`

ROADMAP_v3 §107 (OA3). One second, then two, a quarter either way:
OpenAlex's own guidance is 1 s, 2 s, 4 s, and the model calls'
`model_call_retry_base_delay_s` is the same shape at three seconds. The
lower figure is deliberate: these waits sit inside a scoring pass someone
is waiting on, and OpenAlex's per-second limit is a second. A 429's
`Retry-After` can lengthen a wait, never shorten it, up to 60 seconds.
Until §107 every failure was retried at once, so a rate limit was met
with two more requests in the same instant.

### `scholar_cache_ttl_s`

Also how long a 404 is remembered (§107, OA4), so an unindexed DOI cited
by several claims costs one request.

### `scholar_mailto`

OpenAlex asks for a contact address to put a caller in its "polite pool"
(higher rate limits). EMPTY BY DEFAULT AND NEVER DERIVED: an address is
personal data, and sending one the user did not type -- from a git
config, an environment variable, anywhere -- is not a rate-limit
optimisation, it is an unasked-for disclosure.

### `scholar_venue_weight`

How a paper's score is composed. Renormalised over whichever terms are
actually available, so a paper too young to have a citation percentile
is not scored as though it had a bad one.

### `scholar_citation_weight`

### `scholar_author_weight`

### `scholar_venue_credit`  (in `facts.yaml`)

Venue credit. A preprint scores lower than a comparable published paper
-- generally, not strictly, which is why it is a weight and not a gate.

**Notes on individual entries.**

arXiv, bioRxiv, institutional repositories

### `scholar_h_saturation`

max h-index across a paper's authors, log-saturated. 60 is a full career
at the top of most fields; the curve is deliberately flat above it,
because the difference between 60 and 90 says more about field size and
career length than about this paper.

### `scholar_min_cohort_size`

Below this many works, a field-and-year cohort is too small for a
percentile to mean anything and the window widens instead.

### `scholar_min_citation_age_days`

Below this age, citation counts are noise: 72% of computer-science
preprints from 2024 have zero citations, so a three-week-old paper's
zero says nothing at all. The term is DROPPED and the remaining weights
renormalise, rather than being scored as low impact.

### `scholar_retracted_authority`

A retracted paper is not evidence, whatever its venue or citation count
-- and a heavily cited retraction is the most dangerous shape there is.

## The lineage of a run's papers (ROADMAP_v3 §112)

Read only while `scholar_lookup` is on: the Lineage stage after Pass 1
asks OpenAlex through the run's own lookup, so each of these bounds
requests the run spends of the same budget Pass 3a's scoring spends.
Measured keyless (2026-12-20): a seed's record costs no credit, a list
request one, and five seeds at these numbers took about six of the
1,000 a day. Run settings record them all, because two runs that
differ in them list different works or groups.

### `lineage_max_seeds`

How many of the papers the run read or cited become seeds, the most
cited kept (LG9, the owner's choice). Each seed costs one request for
its citers and its share of the references' requests.

### `lineage_citers_per_seed`

How many of a seed's citing works are kept, the best of its 200 most
cited by OpenAlex's own percentile or else citations per year (LG8).
Twenty because the measured order changed four or five of the best
twenty against the raw count, and the kept citers' references are
the next request: 4.6 kB a row.

### `lineage_field_works`

How many works the report lists that the kept citers cite and no seed
does. 0 lists none and still writes `lineage.json`.

### `lineage_field_min_citers`

How many of the kept citers must cite a work before it is listed. At
three, five seeds' 58 citers left 433 candidates; the list is the
most cited of them, so this is a floor, not the cut.

### `lineage_group_min_share` and `lineage_group_min_works`

When two of the run's papers count as one literature (LG11): the works
around them -- a paper, its references, its kept citers and what those
cite -- share at least `lineage_group_min_works`, and at least
`lineage_group_min_share` of the smaller set. Both must hold. The check
for one work that holds a group together (LG15) uses the same two.

**Change them only to experiment** (LG14, the owner's choice: keys, with
this said). They are measured values rather than preferences, and no
others are supported. Over 24 topics of six papers each, how many
topics stayed in one group, and how many of 132 pairs of topics stayed
apart when put together:

| share | 1 work | 3 works | 5 works | 10 works | 20 works |
|---|---|---|---|---|---|
| 0 | 23, 35 | 23, 92 | 23, 101 | 23, 113 | 18, 126 |
| 0.01 | 23, 112 | 23, 118 | 23, 119 | 23, 121 | 18, 127 |
| 0.015 | 22, 115 | 22, 123 | 22, 125 | 22, 126 | 16, 128 |
| **0.02** | 22, 120 | 22, 125 | **22, 129** | 22, 129 | 16, 129 |
| 0.03 | 22, 124 | 22, 127 | 22, 130 | 22, 130 | 16, 130 |
| 0.05 | 20, 128 | 20, 129 | 20, 131 | 20, 131 | 16, 131 |
| 0.1 | 15, 131 | 15, 131 | 15, 131 | 15, 131 | 13, 131 |

So from 0.015 to 0.03 with 3 to 10 works the groups hardly change, and
outside that they stop being reliable, in a known direction: lower,
unrelated fields run together; at 0.05, or at 20 works, one subject
breaks into pieces. Groups from two runs with different values cannot
be compared. `lineage.json` records both, and every pair's overlap, so
a reader can see how near a pair was to the line.

### `lineage_nearby_groups`

How many lines of work the report lists around the run's papers (LG18,
the owner's choice of one key): groups of all the works the stage asked
about that cite the same literature and hold still when a fifth of the
works is left out. Twelve because the owner asked for every group and no
topic measured had more; past it the report counts the rest, and
`lineage.json` has them all. 0 turns the grouping off, and the
references are then asked for without their own reference lists. On, it
adds no request: only longer answers, about 4.6 kB a reference, and a
second or so of work where a run's papers have hundreds of works around
them.

The rule's own numbers are not here (LG20). They were measured together
over 24 topics, no others were, and `lineage.json` records them.

### `completeness_lineage`

ROADMAP_v3 §112 (LG4, LG21). Whether Pass 3c, which asks what a complete
answer would need, is given the lineage and asked what is missing from it: a
line of work the run read nothing in, a work the field cites and these papers
do not, or a literature that is not there at all, which it is told to search
for. What it names becomes a coverage gap, which the assumption audit reads
and the report discloses. It still sees nothing of the answer itself.

It does nothing while `scholar_lookup` is off, because a run then has no
lineage, and the trace and `/doctor` say so. A run whose papers OpenAlex does
not know has none either: the pass is asked all the same to look for
literature that is missing, and the trace says it was given no lineage.

OFF BY DEFAULT, by `synthesis_outline`'s rule. No graded study has shown the
report is better for it (§115). `docs/STUDIES.md` says how to run one; its
`with-lineage` arm sends exactly what this does, and is refused while this is
on. It spends no OpenAlex request: the lineage is already built. Nothing in it
is scored (LG3), whatever this says.

## Reasoning effort (ROADMAP_v2 §16; default changed batch 25, #139)

### `effort`

The default effort level requested when the user has not chosen one.

This shipped as None -- "send nothing", the one universally safe value,
because reasoning_effort is rejected by OpenAI-compatible NON-reasoning
models. Batch 25 changed it to "high" by owner decision: the pipeline
now consumes the setting (#139), so None meant the mode this project
exists for ran at the provider's own default forever, invisibly. The
risk the old note named is managed in MODEL_EFFORT_LEVELS rather than
by silence: known non-reasoning models are listed there with an EMPTY
level set, which effort_for() treats as authoritative and drops the
level cleanly instead of sending a parameter that would 400.

### `model_effort_levels`  (in `facts.yaml`)

Fallback effort levels for providers whose APIs expose no capability
endpoint (every OpenAI-compatible provider, and Google). ANTHROPIC is NOT
listed here on purpose: its Models API reports per-model effort support,
so client.py queries it and new Anthropic models need no entry.

An entry whose value is an EMPTY list means "this model takes no effort
parameter at all" and is authoritative: effort_for() DROPS the requested
level with a naming warning instead of sending it. That is the safety
mechanism behind DEFAULT_EFFORT="high" -- without these entries, the
fallback for an unknown model ASSUMES ["low","medium","high"] and the
default high would reach gpt-4o-class endpoints as a 400 on every call.
Incomplete on purpose (same posture as MODELS_REJECTING_SAMPLING_PARAMS):
an unlisted non-reasoning endpoint still fails loud, and the fix is one
line here or `--effort auto`.

### `default_effort_levels`  (in `facts.yaml`)

### `google_thinking_budgets`  (in `facts.yaml`)

Google expresses reasoning depth as an integer token budget rather than an
enum, so a level has to be mapped to a number at the boundary. -1 is the
SDK's "decide dynamically" sentinel.

Live since batch 172 (ROADMAP_v3 §82). Until then this map was never sent:
the google-genai pin, 1.0.0, had no `thinking_budget`, so Google reported
no levels. The pin has it since 2.29.0 (2.32.0 since batch 234). Measured on Gemini 3: every budget here,
and 0, was accepted by gemini-3.1-flash-lite. Gemini 3's native control
is `thinking_level`; this map sends budgets, which it still takes. A Gemini
model with no `model_effort_levels` entry gets `default_effort_levels` and a
WARNING, like any other unlisted model.

## Database

### `db_path`

Must not be empty (#213). An empty path was accepted until then and
opened SQLite's anonymous temporary database, so every thread and memory
vanished at exit without a word.

## Output artifacts

### `output_dir`

BESIDE THE WORK, which since batch 44 means beside the WORKSPACE when one
was named. "State is global, artifacts are local" is the distribution
split, and the local half is only true if "local" tracks where the work
is: with AGENT_WORKSPACE pointing at a project, a run launched from the
harness checkout wrote its reports into the harness. Reading the env var
rather than WORKSPACE_DIR below, and defaulting it to ".", so this stays
one expression with no branch in it -- an unset AGENT_WORKSPACE gives
./output exactly as before, not ./workspace/output.

## File-ops workspace (ROADMAP §6)

### `workspace_dir`

`.` -- the folder you launch from -- since ROADMAP_v3 §123 (WD1), and
`./workspace` before. The owner's reason: an existing project is rarely laid
out around a subfolder the harness made. The cost is the reach. The file
tools write inside the workspace without asking and the sandbox mounts it
read-write, so a subfolder made for the agent stays the narrower choice, and
the first launch on this default says so once (WD4). Two guards came with
it. A workspace that is the home folder, contains it, or is a drive root is
refused however it is named (WD2, `protected_paths.too_broad`), and
since §131 so is one that contains the user config directory (SB2). And the
project's `.git` is read-only to the agent unless `allow_git_writes` is on
(WD3, WD5). An update moves an install that never changed `./workspace`, as
it moves any default nobody changed.

An empty one is refused by name at startup, by
`protected_paths.check_workspace`, which answers both routes to it -- this
key and an empty `AGENT_WORKSPACE`. The schema deliberately does not
refuse it too (#213): it would answer the variable's case first, as an
error about this file.

### `workspace_is_project`

Whether the workspace above is also the PROJECT (batch 111,
TECHNICAL_DEBT 28). Shipped `false`.

THE SECOND OF TWO ROUTES TO ONE ANSWER, and it exists because the first
one is an environment variable. `AGENT_WORKSPACE` has decided this since
batch 44, by its presence; someone configuring the harness through
`config.yaml` alone had no way to say it. What they got instead was the
workspace they asked for and a project of `os.getcwd()` -- and, launched
from the install tree, a refusal telling them to set a variable in the
same breath as the file where they had just named the directory they
meant. The refusal's own last paragraph used to say so.

THE TWO OPTIONS THE DEBT ENTRY OFFERED WERE BOTH WORSE, and the second
for a reason the entry did not have. "Any value in the file counts" is
always true, because the shipped file writes `workspace_dir` out in full
(`./workspace` then, `.` since §123) -- so it moves the project for every install nobody has
edited. "Differs from the shipped default" needs a shipped default to
compare against, and `HarnessConfig` has none: every field is required
and comes from the file, by design, so the comparison would need either
the first schema default in the codebase or a second hand-written copy
of `"./workspace"` -- the exact staleness `shipped_defaults()` exists to
prevent. It also quietly makes `./workspace` un-nameable.

NOT AN AUTHORITY KEY, deliberately. An authority key is one no
unattended surface reaches, and `ENV_OVERRIDES` and
`HARNESS_AUTHORITY_KEYS` are disjoint for that reason
(`test_no_authority_key_has_an_environment_override`). `AGENT_WORKSPACE`
already produces this exact effect through an ordinary override, so
gating the file key would put the confirmation on the louder of the two
routes and leave the quieter one open. It is also strictly less
dangerous than `workspace_dir` itself, which is ungated and carries the
sharper hazard named above it.

### `workspace_dir_explicit`

Whether the workspace was NAMED as the project, as opposed to defaulted
(batch 44; a second input added in batch 111).

`cfg.workspace_is_project or "AGENT_WORKSPACE" in os.environ`. The
variable half is its PRESENCE, never its value: the default
"./workspace" (until §123) was a subdirectory of wherever you launched,
so a value test would have made it the project for everyone who never set
anything, and still would for anyone who names a subfolder -- which is the whole population this must not disturb. main()
reads this to decide the project path; the decision is there, because
the config layer holds plain values and this is one.

OR, with no precedence between the halves. Both say the same thing about
the same directory, so there is no conflict to resolve, and inventing a
winner would mean a user who did both getting less than a user who did
either. main() never learns there are two routes -- that is the point of
computing the OR here.

Batch 107 made the UNNAMED branch a refusal rather than a silent
fallback: with nothing naming a workspace the project is os.getcwd(), and
protected_paths.check_project() refuses that when it is the harness's own
install tree. Naming the harness had always been refused by
check_workspace; the implicit route reached the same state by saying
nothing. Batch 111 closed what that left open (TECHNICAL_DEBT 28) and the
refusal now offers three ways out rather than two and a dead end.

Note that this value has NO `config.yaml` key of its own -- it is computed
in `config_schema.derived_values(cfg)`, because half of it is a question
about the environment that YAML cannot ask. `workspace_is_project` is an
input to it, not a key for it. There is nothing here to edit.

### `file_link_escape`

`ask` or `refuse`; shipped `ask` (ROADMAP_v3 §142, LE2, batch 330). What the file tools do with a path that is inside the workspace AS WRITTEN and outside it once its links are followed -- `notes/todo.md` when `notes` is a link a cloned repository carries to a folder outside, say.

Before §142 such a path asked as any outside path does, and the question named only the path the model typed, so a yes to `notes/todo.md` wrote a file the person never saw named. `ask` keeps the question and changes what it says: the harness's own notice calls the path a link out of the workspace and names the real file, and both shells mark the prompt (LE3). `refuse` refuses it before anyone is asked, and the refusal says that naming the real path asks as usual. The owner shipped `ask`: a link out of the workspace is sometimes the folder a person means.

**An AUTHORITY key** in the frozen posture, and a preset key on an `order` scale (`config_schema.PRESET_ORDERS`, read from the schema's own `Literal`): hardened sets `refuse` (LE5). `settings.json` refuses it as it refuses every key it does not know.

### `file_outside_warning`

`true` or `false`; shipped `false` (ROADMAP_v3 §142, LE4, batch 330). Whether every file-tool question about a path OUTSIDE the workspace carries the warning a link escape carries, link or not. Off, a path written outside asks with a plain notice naming the resolved file. The owner's choice, as an option rather than the default: an outside path a person typed is usually the one they meant, and a warning on every one would teach them to read past it.

**An AUTHORITY key** in the frozen posture and a preset key: hardened sets `true` (LE5).

### `file_hook_write`

`ask` or `refuse`; shipped `ask` (ROADMAP_v3 §143, HK2, batch 331). What `write` and `edit` do with a file git runs on this machine at a commit, outside every sandbox: anything in the folder `core.hooksPath` names when that is not under `.git`, anything in a `.husky` folder, pre-commit's `.pre-commit-config.yaml`, and lefthook's configuration files (`security/git_hooks.py` holds the list).

Before §143 such a write ran unasked wherever writes inside the workspace did -- `.git` was the only part of a repository refused -- and the next commit ran it on the host. `ask` asks every time, whatever `tools` says, with the warning mark §142 introduced and a notice saying why; `refuse` refuses it before anyone is asked, and again in the handler. `read` is unaffected. A shell command naming such a file asks under either answer, and the container mounts the ones that exist read-only beside `.git` while `allow_git_writes` is off.

**An AUTHORITY key** in the frozen posture, and a preset key on the `order` scale: hardened sets `refuse` (HK6).

### `max_file_size_bytes`

25 MB — hard reject before opening

### `max_read_lines`

max lines per read call

### `max_read_chars`

max chars per read call

### `max_tool_output_chars`

The bound on what any other tool returns. It was `max_read_chars` until
ROADMAP_v4 §177 split the two, and an update gives both the value the one
key had.

It is the bound on an MCP tool's whole result (ROADMAP_v3 §84, A79,
batch 225). The server's text is cut at it with a note giving the size it
had, a structured payload is kept whole if it fits in what the text left
and dropped with a note if not, and a word the cut splits goes too, so the
redactor never sees half a credential. The compaction headroom check
(`compaction_min_headroom_tokens`, below) measures one read against the
larger of the two keys, since an MCP result is a read for that purpose.

And on a plugin tool's result (ROADMAP_v4 §166, PN60), for the same reason.
That one is a JSON object of the plugin's own design, so it is shortened
inside its fields rather than cut as text: small fields whole, the start of a
long text, the first items of a long list, and `result_cut` saying what is
missing (`core/plugin_result.py`).

### `max_image_bytes`

ROADMAP_v3 §81 (IM7). The largest image file `view_image` will attach:
3,932,160 bytes, which is 3.75 MiB.

The number is derived, not chosen. An image travels as base64, which is 4/3
the size of the file, so 3.75 MiB of file is 5 MiB on the wire. 5 MiB is
Anthropic's per-image limit, the smallest of the wires §81 delivers to;
OpenAI's is larger, and Google's limit (a wire since batch 173) is on the whole
request rather than per image. A cap at 5 MiB of FILE would put a 6.7 MiB payload
on the wire, and Anthropic would reject it with a 400 that names neither the
file nor this key.

It is also a cost bound, separate from `max_file_size_bytes` (25 MB). That
key limits what a tool may operate on; this one limits what is resent with
every request for as long as the image stays in the conversation's view.
Raising it toward the 25 MB general limit would not be consistent, it would
break: the provider would reject the request.

## /init (ROADMAP_v2 §24)

### `initializer_agent`

### `init_read_chars`

Three bounds, each doing a different job (I7). /init is a tool-heavy loop
over documentation that can run to hundreds of kilobytes -- this repo's own
root markdown is 721KB, with DEVLOG.md alone at 226KB.

INIT_READ_CHARS is well below MAX_READ_CHARS because of TECHNICAL_DEBT
item 9 (now closed, batch 27): the billing meter re-counts the WHOLE
prompt on every step, so each 50KB read is re-billed for every step that
follows it. 20KB keeps a dozen reads affordable and still returns a
useful span of a document per call. It stays even though the meter no
longer caps anything by default -- it bounds per-read VOLUME, which is a
different axis from spend and from the number of reads.

### `init_max_steps`

The number of reads, which neither budget nor read size bounds: a model
can spend an unbounded number of small reads inside any ceiling.

### `init_max_hub_chars`

Batch 221 (#226, TECHNICAL_DEBT 72). The existing hub was the one read on
/init's path with no bound at all: measured, a 5.4 MB `AGENTS.md` became a
5.4 MB model task and a 5.4 MB diff in the transcript. A cap with a notice
("the first N characters are shown") was rejected, because the initializer's
reply REPLACES the whole file -- a model shown the head would write the hub
back without its tail. So past this size /init stops before any model call
and says to trim the file or edit it by hand. 1,000,000 characters is about
three times this repository's own 347 KB hub and past what most model
windows hold anyway, so an ordinary hand-grown hub never meets it. The owner
chose the shape and the number.

### `init_diff_shown_lines`

The other half of #226: below the cap a hub can still produce a diff of
tens of thousands of lines, and printing it whole is the transcript freeze
S15 removed. Only the PRINT is cut, with a line saying how many lines were
not shown; the whole diff still decides whether anything changed, and the
write is still the whole proposal. 2,000 lines is enough to judge a rewrite
by -- this repository's own hub is about 3,300 lines.

## MCP teardown (ROADMAP_v2 §37 F6, #64)

### `shutdown_wait_s`

ONE shared wall-clock budget for the whole goodbye -- polite close,
force-cancel, loop-thread join -- replacing three sequential 15-second
waits whose worst case hung a quitting harness for ~45s, Ctrl+C
included. Servers still alive when the budget expires are named in a
WARNING; their child processes may outlive this session. The value
lives with the other harness bounds and is re-exported by
mcp_client/client.py beside its sibling timeouts.

It is never exceeded (ROADMAP_v3 §120 TB1). The polite close gets 60% of
it, the force-cancel what is left after the join's reserve (a tenth of
the budget, at most 1 s), and the join the rest: 6 s, 3 s and 1 s at the
default. The waits had floors of 1 s, 1 s and 0.5 s until batch 293, so
a budget under about 3 s ran over it. A budget too small for the
force-cancel to be delivered can leave a server's process running past
the session; the warning names it.

## MCP results

### `mcp_max_event_bytes`

16 MiB (16,777,216), the owner's number (batch 208). mcp 2.3.0 reads
each Streamable HTTP server-sent event whole and fails the call when one
exceeds `max_sse_event_size`; 2.2.0, on the httpx2 it installed, had no
limit at all. A result a server STREAMS is one event, so for those this is
the memory one result can take before the harness sees it -- a bound on
the transport, NOT on what reaches the model. That one is `max_tool_output_chars`,
applied to the whole result since batch 225 (A79).

WHICH RESULTS IT COVERS, measured rather than read (batch 208). A server
may answer a request as SSE or as plain JSON. mcp 2.3.0's own server,
negotiating 2026-07-28, answered every request as `application/json`, and
the client reads that body whole with no limit: 4 MB and 40 MB results
both arrived, at this ceiling and at 1 MiB. So this key bounds streamed
answers only. Through `mcp_client` against a server streaming every answer
(an in-process mock on 2025-06-18): a 2 MB result passed at 16 MiB and
failed at 1 MiB with "MCP call failed: SSE stream failed: Server-sent event
exceeded the 1048576 byte limit."; 16,000,000 characters passed at 16 MiB
and 20,000,000 failed naming 16777216.

Why not the SDK's 1 MiB: a screenshot is 0.2-3 MB, base64 adds a third,
and a tool that returns one would fail outright, text included -- this
harness replaces an MCP image with a note and keeps the text, but only if
the event arrives. 16 MiB fits an image at Claude's 5 MB per-image limit
(~6.7 MB encoded) with headroom while a broken or hostile server still
costs a bounded amount per event. Uploads are unaffected: this bounds what
a server sends back.

Read per connection by `mcp_client/client.py`, which passes it on BOTH
Streamable HTTP branches, because a bare URL takes the SDK's default. The
legacy "sse" transport keeps the SDK's fixed 1 MiB: `sse_client` takes no
size. An ordinary key rather than harness authority, like
`max_tool_output_chars`: it is a resource bound, not a permission.

## Plugins (ROADMAP_v4 §166)

Three keys, all harness authority (PN10, PN11, PN25): one decides whether any third party's
skills and agents reach a system prompt, one whose repository `/plugin install` calls reviewed,
and one whether a plugin's code runs in a container or as a process on this computer. A
plugin's OWN settings are not keys here and never can be: each plugin declares them in its
manifest and `/plugin config` keeps your values beside the install (PN6). That is the owner's
rule, so that no plugin can add a key to this file or steer the parser that reads it.

### `plugins_enabled`

`true`. The owner's default (batch 249): `/plugin install` works out of the box, and the trust
modal is the gate. `false` hides every installed plugin without uninstalling one, which is the way
back from a plugin that breaks startup. A hosted deployment loads none whatever this says,
because one install there would be every visitor's. With it off, `/plugin` answers only its bare
listing and `uninstall`. Read at call time from `config`, so `/config` applies it at the next
launch, like every other key.

### `plugin_marketplace`

`YahyaHammad/Venastine-Research-Harness`, as `owner/name`, validated at launch: anything else would
be pasted into an API path. Installs come from that repository's DEFAULT branch, resolved to one
commit at install time, so the files installed are one merged state of it; every file is then
checked against that commit's git blob hash. A fork points this at its own marketplace, and the
trust modal calls whatever repository it names reviewed -- which is why it is an authority key.

### `plugin_tool_isolation`

`container`, the owner's default (batch 249): each plugin's tools in a container of their own,
from `sandbox_image` through the shell's own argv builder, so a plugin can never run
laxer than a shell command, and never in an image it names. `process` is the fallback the
owner asked for, allowed on every platform: each plugin's own process, with its dependencies
built for this Python. On Linux the runner confines itself with Landlock and seccomp to what
the project granted, or refuses every call (PN25); elsewhere nothing confines it, and the trust
modal says so. A plugin's dependencies are built for one or the other, so changing this means
reinstalling any plugin that has them; its tools say so rather than run on the wrong build.
Since batch 251 the key covers a plugin's MCP servers too (PN30): each server is a container of
its own, or a process behind the same walls, started by the same launcher.
A plugin that contacts something is held to its hosts in both (PN61, PN65): its container or, on
Linux, its process has an empty network, and `core/plugin_connector.py` makes each connection from
outside it. `process` on Linux needs user namespaces for that. Ubuntu 24.04 does not allow them to
an ordinary program as shipped, so a plugin with contacts is refused there and `container` is the
answer. There is no key for it: a plugin's list is its manifest's and your yes.

## Network limits (ROADMAP_v3 §53)

Four keys: one window and three ceilings. Every ceiling ships at 0, and a
meter at 0 admits every call, counts nothing and never opens the ledger, so
a harness nobody has configured behaves exactly as it did before §53 and
writes no file for it (IO1).

### `network_window_hours`

24, the owner's choice (IO8), and one window for all three meters rather
than one each, also the owner's. No span of this length may exceed a
meter's ceiling.

The length was weighed both ways. A shorter window bounds a burst more
tightly and frees room sooner, but over a day it lets through 24 / window
times the ceiling: a "250 MB" read as per day is 1 GB a day at 6 hours,
which a user finds out about by running out of data. A longer window maps
straight onto an allowance, and its failure is loud instead -- a refusal
that says when room returns, after a wait that can be the whole window.
24 hours is the shortest period allowances are commonly sold in.

The ledger's buckets are this window over 1,440 and never narrower than a
minute (IO10): 60 s at 24 hours, 30 minutes at 30 days. A bucket that
straddles the window's old edge counts whole, so a figure errs high by at
most one bucket and never low.

### `network_limit_tools_mb`

The tool meter's ceiling. `fetch_url`, `arxiv_search` and the scholar
lookup are counted at the wire through `_net_common.stream` and
`_net_common.get`. `web_search` is charged an ESTIMATE, 21,000 bytes per
result asked for (IO15, amending IO3), because `ddgs` talks through
primp, which has no hook. Measured live through a counting proxy, five
and ten results cost 85,746 and 206,637 bytes on the wire; IO3's "the size
of what it returned" would have counted 1,967 and 2,445. Re-measure when
`ddgs` moves, since which backends it queries decides the number.

### `network_limit_provider_mb`

The provider meter's ceiling: every model call -- chat, the research
passes, the critic, the embedder -- through event hooks on each SDK's own
HTTP client, which `core/client.py` builds with hooks only while this is
set. The upload is the large part, because every step re-sends the thread,
so this meter is admitted on what a request will SEND as well as on what is
already used: an upload that would pass the ceiling is refused whole,
before it leaves.

### `network_limit_mcp_mb`

The MCP meter's ceiling, for servers reached over `http` or `sse`. A
`stdio` server is a child process whose sockets are its own, and is not
counted. Admitted in `mcp_client.call_tool`, before a call is sent; the
hooks on the client only count.

**What all three share.** Decimal megabytes (1 MB = 1,000,000 bytes, as a
carrier counts), and download and upload together, the way an allowance is
charged (IO9). 0 is off, so each meter is enabled separately (IO1): a
local Ollama or a local MCP server costs no allowance and should not be
charged against one bought for a tether.

**A call is checked before it starts** (IO11): refused when its meter is
full or, where what it will send is known, when sending it would pass the
ceiling. A response already in flight completes and is counted, so a meter
can end a window over its ceiling by one response, and no body is ever cut
part-way (IO6). A tool refusal reaches the model as the meter's own
sentence, a provider refusal ends the turn with it and is never retried,
and the transcript gets one warning for each run of refusals.

**The ledger** is `~/.config/venastine/network.db`, shared by every
harness process and subagent (IO10). It holds counts, never traffic, and
deletes rows past the window on every write, so it stops at about 1,440
rows per meter however much traffic there was. Counts reach it at most once
a minute and only when something was counted (IO12); a crash loses at most
that minute. A file that cannot be read or written does not turn a meter
off: the process's own counts still enforce, and `/network` says the
ledger is not in use.

Not authority keys: a ceiling decides how much may be spent, which is
`ensemble_mode`'s side of the line, not what may run. What none of them can
count (IO5): shell commands (containers, WSL, SSH), `stdio` MCP servers,
sign-in and token-refresh traffic, and TLS and TCP overhead. `/network`
lists every meter, what it has used and when room returns.

## Reading web pages and PDFs (ROADMAP_v3 §92)

### `fetch_max_html_mb`

2, decimal megabytes (PT3, the owner's amendment of PG6). How much of one
HTML page `fetch_url` downloads. What the model reads is the page's
extracted text -- its main content without the site's navigation -- held up
to 200,000 characters and paged; so this bounds the download, not the
memory. Measured: Wikipedia's article began at HTML character 73,396, which
the old 64 KB cap never reached. A page past the limit is read that far and
says the rest was never retrieved.

### `fetch_max_pdf_mb`

32, decimal megabytes (PT6, the owner's number, configurable at their
request). How large a PDF `fetch_url` will download. arXiv papers run 1-5 MB
and the Llama 2 report is 13.7 MB. A PDF cannot be read in part, because its
index is at the end, so one past the limit is refused whole -- before any of
it is read when the server states its size. It is parsed with pypdf in
`tools/isolation`'s child, which `tool_compute_timeout_s` stops.

Neither is an authority key: each bounds how much is downloaded, not what
may run. Text that is neither HTML nor a PDF keeps PG6's 64 KB.

### `respect_robots_txt`

true (ROADMAP_v3 §136, RT2, the owner's choice: honour it, and let a key
turn it off). Whether `fetch_url` asks a site's robots.txt before every
request it sends there, redirect hops included, and refuses a page it
disallows. Matching follows RFC 9309 -- the longest matching rule, with
Allow winning a tie -- rather than `urllib.robotparser`, whose answer
changes with the Python patch release: on `Disallow: /` then
`Allow: /public/`, 3.13.13 and 3.14.4 take the first matching rule and
refuse every page under /public/, and 3.13.18 takes the longest. The
group is the one naming `venastine-research-harness`, the first word of
the User-Agent the harness sends, else `*`.

What the RFC says about a robots.txt that does not answer 2xx is
followed as written: a 4xx (403 included) disallows nothing; a 5xx, or
no answer at all, disallows the whole site, and that is held for a
minute rather than the hour a read file is, so a passing outage passes;
five redirects are followed and a sixth counts as no file. The read goes
through the URL policy and the tool meter like any page. Crawl-delay is
not part of RFC 9309 and is not read.

Not an authority key: it decides which pages are fetched, not what may
run or where content goes.

A research run records it with the rest of its settings (ROADMAP_v3
§115), under `source_policy` in `run_settings.json` and the database,
since batch 315: two runs that differ in it read different pages, so
`--compare-runs` refuses them as runs whose settings differ.

### `site_request_gap_s`

1.0 (ROADMAP_v3 §107, OA2, the owner's answers). The shortest gap, in
seconds, between the starts of two requests a tool sends to one host:
`fetch_url` (each redirect hop it follows, and each robots.txt), the
scholarly lookup, and `web_search` as one service. Shared by every pass,
subagent and harness window on this machine, and every session of a hosted
deployment, through the pace directory §135 made. The starts are spaced and
the requests overlap, so a slow page does not hold up the next one to its
site. A host that documents a limit is paced at it whatever this says --
OpenAlex at 10 a second with no key and 30 with `OPENALEX_API_KEY`, the
keyed requests a pace of their own -- and arXiv keeps its own three seconds,
one at a time. `0` turns it off for every other host. A turn not had within
a minute is a result, "nothing was sent". robots.txt's Crawl-delay is not
read (§136). Not an authority key: it decides how fast pages are asked for,
not which.

## Presets (ROADMAP_v3 §141)

### `preset`

`default`. The owner's request (batch 327): the shipped values are a balance
between security and working with existing projects, and moving to a stricter
or a looser one meant editing this file key by key. A preset is a fixed value
for every key it covers -- the eighteen frozen-posture keys, the
entries of `tools` that ship disabled -- and `config_schema.PRESETS` holds all three: `default` is the
shipped values (a test holds the two together), `hardened` turns on every
protection that ships off because it was measured to break a setup and asks
before every shell command, and `permissive` turns on read,
write, edit and shell with their sessions, runs a contained command unasked
and lets the agent write `.git` -- never the host fallback or its
auto-approve.

**Written through, not overlaid** (CP3, the owner's choice). `--preset NAME`
and `/config preset NAME` write the preset's value into every covered key
beside this line, so the file always says what runs and later launches keep
it. The alternative -- this line alone deciding, with the keys below holding
values nothing read -- would have made the file say one thing while the
launch ran another.

**This line is the BASE, and `custom` is worked out, never written** (CP1,
CP4). An edit to a covered key, by hand or with `/config`, makes the config
`custom (from <base>)` by comparison alone; `custom` is not a value this key
takes, because a label that could say it while the values said `hardened`
would be a second answer to one question. The base is what lets an update
reach the right people: a key a release ADDS to the presets is filled with
the base's value (`config_update.preset_fill`), so a hardened install is
hardened about it too.

**An AUTHORITY key** -- one write sets every covered key -- so `/config`
asks first and lists each key it changes, and `settings.json` refuses it by
name: a project's settings beat the user's, and a cloned repository naming
`permissive` would turn shell on.

## Shell / sandbox (ROADMAP §7)

### `shell_binary`

auto-detect if empty

### `host_commands`

`disabled`, `ask` or `allowed` (ROADMAP_v4 §177, CV5). Anything but `disabled` permits a
native shell running as the user with full file and network access. Frozen at launch.
Required for all native execution, including reads, sessions and fallback. Private hosted
sessions permit only fallback and shared deployments refuse the shell tools.

`allowed` runs ordinary host commands unprompted even under `always`. Under `ask`, each
host command requires a matching approval and is refused under `never`. Root checks, protected
paths, Git hooks and stricter agent policies retain their effect.

### `host_fallback`

Requires host access. Only an omitted backend can fall back when no runtime answers.
An explicit container request fails closed. A command failure never retries on the host.

### `host_inherit_environment`

Host commands inherit PATH and environment variables that may include credentials, except
for harness control variables. Windows executable lookup protection remains.

### `host_no_limits`

Host commands run without the Unix CPU, memory and file-size limits. The wall-clock timeout,
process cleanup and disk monitoring remain. One switch was this and the one above until
ROADMAP_v4 §177 (CV6), so somebody whose tools need their PATH had to give up the limits too.

### `wsl_commands`

ROADMAP_v3 §49, slice 3 (SS35). Whether the agent may ask for a command
to run in a WSL distribution instead of the container: `disabled`, `ask` or
`allowed`, which also skips the prompt for ordinary commands under `tiered`,
`contained` and `classified`. Root commands still ask. Ships `disabled`, and
is part of the frozen posture -- so no tool call, `settings.json` at
either tier, environment variable or slash command can move it.

It is off by default because WSL is not a weaker container, it is no
container at all. Measured on the machine this was built on:

```text
  the harness's own config.yaml       writable from the distribution
  ~/.config (and .config/venastine)   writable
  memory / CPU / process limits       none -- they belong to the WSL VM
  network                             always on, not withholdable
  Windows interop                     survives `env -i`; it is binfmt_misc,
                                      not PATH, so a command there can run
                                      cmd.exe with the user's authority
```

So the harness treats it as UNCONTAINED for every tier (SS1): under
`tiered` and `contained` only a read-only command whose every argument is
inside the workspace runs unasked, and a command naming a protected path
segment is REFUSED rather than asked about (SS40) -- because the
read-only mount over `.venastine/` that makes "ask" tolerable on the
container route does not exist here, and a write would succeed and be
noticed only at the next launch.

Two questions, two owners, which is why this is a config key and the
backend choice is a tool parameter: whether this machine may run agent
commands outside a container is the user's decision, and which command
needs a Linux userland is the agent's. A process-wide switch would answer
both at once and give up the container for every command in order to
serve one.

### `wsl_distro`

Which distribution the backend runs in. Empty means the first name
`wsl.exe -l -q` lists, which is WSL's own default.

Never settable by the agent (SS36): a distribution is a fact about the
machine rather than about a command, and the list on a typical developer
box includes `docker-desktop`, which is Docker's own internal
distribution and not a place to run anything. A configured name is
matched case-insensitively against the installed list and refused with
that list if it is absent -- rather than passed through, because
`wsl.exe -d NoSuchDistro` exits `4294967295` and writes its complaint to
*stdout* in UTF-16, so an unvalidated name fails in a way that reads as
the command failing rather than the configuration being wrong.

The listing itself is decoded as UTF-16LE for the same measured reason:
read as UTF-8 it is a NUL-riddled string that matches no name at all, so
a probe that guessed the encoding would report "no distribution
installed" on a machine with three.

### `ssh_commands`

ROADMAP_v3 §49, slice 4 (SS46); §149. Whether the agent may ask for a
command to run on the active SSH target (see SSH targets below), instead
of the container: `disabled` or `ask`, never `allowed`, because it always asks.
Ships `disabled`, and is part of the frozen posture -- so no tool call,
`settings.json` at either tier, environment variable or slash command can
move it.

It is off by default because a remote host is not a weaker sandbox; it is
a machine this harness cannot look at:

```text
  isolation                           none
  memory / CPU / process limits       none -- they belong to the remote
  network                             the remote's, always on
  what this harness can inspect       nothing: no path, no file, no mount
  credentials                         yours, not ones this harness issued
```

**NOTHING runs there without asking you (SS48)** -- the one rule that
makes this backend different from the other three. Every other backend
runs a read-only in-workspace command unasked; this one asks about `ls`.
The reason is not caution: the check that decides whether a command's
arguments stay inside the workspace resolves them against the LOCAL
filesystem, so on a remote it is answering a true question about the wrong
machine. Slice 3 (SS45) is the evidence for what such a check is worth --
it did not fail loudly, it approved confidently. A second reason stands on
its own: `ssh` has no `execve` path, so the shell-free argv that the
auto-approved tier is defined by does not exist on this route at all.

`never` still means never, because SS1 already said so and this slice
widened no mode.

### `allow_git_writes`

ROADMAP_v3 §123 (WD5). Whether the agent may write the workspace's `.git`.
Ships `false`, and is part of the frozen posture like the two backends
above. `/config` confirms it with what it permits, and the startup banner
and the TUI badge show `git writable` while it is on.

Off, the container mounts the workspace's own `.git` read-only as a mount
point of its own, and `write` and `edit` refuse any path with a `.git`
segment. A shell command naming `.git` asks either way. Git RUNS what is in
there, on this machine and outside every sandbox, at your next git command:
a hook, or a command that `core.hooksPath` or `core.fsmonitor` names.

**The whole directory, because the measurement said so** (batch 297). Read-only
hooks and config alone let a command rename `.git` away and build another, or
write a `.git/commondir` that sent git to a directory whose hook then ran. On,
git commands that write (commit, branch, checkout) work inside the sandbox,
and so does planting a hook.

### SSH targets (`ssh_targets.json`)

ROADMAP_v3 §149. The host was six `ssh_*` keys here until then; an update from a file that
still names one imports it as a target and the keys are gone (ROADMAP_v4 §177). Not `config.yaml` keys: each target is a record in
`~/.config/venastine/ssh_targets.json`, written by `/ssh` and `--ssh`
(`AGENT_SSH_TARGETS_FILE` moves it), and a change this process writes applies
from the next command, without a restart (ST12). It is here because it is the
configuration the six keys above used to be. The file holds no secret -- a
target's three "stored" flags say what the secrets store keeps for it, never
a value -- so it is plain JSON, written atomically and readable without a
passphrase. One target is active: the agent says `backend: "ssh"` and gets
it, and never names a machine (SS35's split, unchanged).

```text
  name              what the target is called; its secrets are named after it
  host, user, port  where commands go and as whom; port 1 to 65535 (#213)
  key file          optional; empty offers ssh's default keys and the agent's
  remote folder     required; where every command starts
  host key          PINNED; a changed or missing key refuses
  stored            three flags: key passphrase, login password, sudo password
```

**The remote folder is required** (SS52), and deliberately not defaulted to
the login home: a command that runs somewhere nobody named is the failure
this backend is most able to cause, and nothing here can see where it landed
afterwards. `ssh` has no `--cd`, so the command is prefixed with
`cd -- <dir> ||` and a failure is recognised by BOTH a chosen exit code and
a marker on stderr -- either alone is guessable, since 125 is inside
`timeout`'s own vocabulary and a marker is a string any command may print.
Note the trap: `write` saves files LOCALLY while the shell runs remotely, so
a file the agent just wrote is not in this folder.

**The host key is PINNED** (SS49). The form's "Fetch host key" asks the
server through the `ssh` the backend resolves -- Windows' own `ssh-keyscan`
cannot read a current server (ST27) -- and shows each key's type and SHA256
fingerprint with the command that prints the same on the server. "Copy from
~/.ssh/known_hosts" takes the entry for that host and port, hashed entries
included, and a pasted `ssh-keyscan` line works too, `#` banner and all. The
harness writes the pinned line to a file it owns and passes
`UserKnownHostsFile` with `StrictHostKeyChecking=yes`, never touching
`~/.ssh/known_hosts`. A key that does not match, or none, REFUSES. There is
no trust-on-first-use prompt: a first-use question cannot be answered in a
headless run, and the case worth refusing is a key that CHANGES, which a
prompt teaches people to click through.

**The key file is optional, and `~/.ssh/config` is never read at run time.**
Every connection is `ssh -F none` (SS51): the local `ssh` must not read a
per-user config that could carry `ProxyCommand` or `LocalCommand`. So an
alias's `IdentityFile` is not inherited. The form's import copies an alias's
`HostName`, `User`, `Port` and `IdentityFile` in once, reading the file itself
-- never `ssh -G`, which measured runs `Match exec` (ST6). With no key file,
ssh offers its default keys -- `~/.ssh/id_rsa`, `id_ecdsa`, `id_ecdsa_sk`,
`id_ed25519`, `id_ed25519_sk`, `id_xmss` and `id_dsa`, measured with
`ssh -F none -G` -- and whatever an agent holds. `IdentitiesOnly=yes` is
passed only WHEN a key is set: with none it would rule out the agent.

**The secrets are held, encrypted, and have been since slice 5a.** Until
batch 344 this file said the harness never asked for, held or stored a
passphrase. A target's key passphrase, login password and sudo password live
in `secrets.json` as `ssh.<target>.key_passphrase`, `.login` and `.sudo`
(ST3; the form writes them), sealed under the master passphrase. With
nothing stored the connection is slice 4's, option for option:
`BatchMode=yes` and `PreferredAuthentications=publickey`, so `ssh` can never
prompt -- measured, without them an encrypted key with no agent waits twenty
seconds and more on a terminal this process does not own. With a secret
stored, `SSH_ASKPASS_REQUIRE=force` hands every prompt to a helper that
answers at once and cannot block (SS63). A locked store is not "nothing
stored": a command bound for a target whose flags say it may hold a secret
asks for the master passphrase before its approval, and no answer refuses
the command (ST5). A secret the server refuses is not offered again that
run, and replacing it in `/ssh` ends that (ST42).

### `ssh_binary`

Which `ssh` program to run. Empty prefers the operating system's own
(`%SYSTEMROOT%\System32\OpenSSH\ssh.exe` on Windows) and falls back to
`PATH`.

Not `PATH` first, and that is measured rather than defensive: on the
machine this was built, `PATH` resolves to a git-for-Windows MSYS2 build
while Windows ships its own, and the two are NOT interchangeable. They
agree on every happy path and disagree on FAILURES -- a refused connection
is `ssh: connect to host ... Connection refused` from one and `banner
exchange: Connection to UNKNOWN port -1: Connection refused` from the
other -- and a failure message is the half a refusal is built out of. It
is SS38's GnuWin32 `cat` on a third route.

### `shell_approval_mode`

ROADMAP_v2 §28 (G3). WHICH shell commands need a human to say yes.

```text
  "always"     every command asks except opted-in host auto-approval.
  "tiered"     the classifier decides -- see security/capability.py for
               the one rule, and security/sandbox.py:classify_command for
               how a command is measured against it. Since §48 (CE1) only
               a read-only INERT command runs unasked: anything that may
               run code asks, contained or not.
  "classified" ROADMAP_v3 §56 (JV11): "tiered", plus a decision model
               asked about a single command that would run in the
               container and that "tiered" would ask about. A verdict
               inside every threshold runs it unasked.
  "contained"  §48 (CE2): the rule "tiered" had before §48. A command the
               container confines runs unasked unless it gets network,
               code included; reads outside the workspace and network
               commands still ask.
  "never"      nothing is ever asked about.
```

The host and WSL auto-approval settings above are the backend-specific exceptions.
No approval mode enables a backend.

There is no list of interpreters behind "tiered", deliberately. `python
-c` is the obvious case, but `pytest` runs a conftest.py, `make` runs a
Makefile, and `"python"`, `python3.13` and `echo x | python` are the same
call to a shell -- a list would be a parser whose misses auto-approve
(G2). Every command that is not INERT may run code, and that is the
answer the classifier gives.

This is the gate. Before §28 the gate was ToolApprovals.shell, and
`_shell_approval_check` looked like a five-layer policy underneath it --
but four of those layers could only ever return False on the shipped
flags, so the whole thing was a pass-through for one boolean and the
harness had exactly two settings: ask about everything, or ask about
nothing. "tiered" is the rung that docstring already claimed existed.

Under "never", native commands require explicit host auto-approval.
The legal set lives with the code that ENFORCES it --
security/capability.APPROVAL_MODES, which validate_mode() reads. A second
copy here was read by nothing but a test asserting its literal, so the two
could have disagreed and only the unenforced one would have been wrong.

### `shell_classifier_style`, `shell_classifier_url`, `shell_classifier_model`, `shell_classifier_credential`

ROADMAP_v3 §56 (JV7, JV8, JV17). Who the `classified` mode asks, and how.
`style` is named and never probed: a probe is a network call at launch and
a guess about a security control, and it guesses wrong exactly when a proxy
answers 200 to everything. `url` is the base, ending at `/v1`; empty is
"not configured" (JV20), and anything that is neither empty nor http(s)
fails at launch, because a typo in this endpoint must not look like an
outage. `credential` NAMES a provider entry, in the encrypted provider
store or the file `AGENT_PROVIDERS_FILE` names (ROADMAP_v3 §124): the
endpoint lives here and the key there, as JV8 split them, and the key is
read when a
request is made and never held. A key is never sent over plain http to
anything but this machine.

All four are authority keys, and the reason is different for each: the URL
decides who answers, the model decides what answers, the credential decides
which secret is sent to that URL, and the style decides how the answer is
read.

### `shell_classifier_timeout_s`, `shell_classifier_on_fail`

ROADMAP_v3 §56 (JV10, JV13, JV18). How long a command waits for a verdict,
and what one outside a threshold does. No verdict in time ASKS, under both
`on_fail` values -- the one property the section rests on is that making
the endpoint unreachable never widens what runs. `ask` ships because the
mode has to be usable as a filter before anyone trusts it as a decision.

### `shell_classifier_min_containedness`, `shell_classifier_max_risk`, `shell_classifier_max_modification`, `shell_classifier_max_network`

ROADMAP_v3 §56 (JV5, JV16). One threshold per metric, each on 0-1. A
`score` answer is the weighted mean of zero-based level indices, divided by
levels-1 here so the four share a scale; networkedness is a probability.
Containedness passes at or ABOVE its number; the other three at or below.
0.75 / 0.25 / 0.5 / 0.5 are starting points, not calibrated values: a
threshold tuned against one model is a different policy against another,
and a vendor alias (`jev-latest`) moves.

A call the harness KNOWS uses the network -- it declared `requires_network`,
or its command is in `network_allowed_commands` -- counts as networkedness 1
(ROADMAP_v3 §144, NK1, batch 332). Below a `shell_classifier_max_network` of
1 that fails without the model being asked, and `shell_classifier_on_fail`
decides what the failure does; at 1, no networkedness fails, and the model is
asked about such a call as about any other (NK2). Before §144 the model was
asked whether `make` would use the network with nothing to tell it that the
call had declared it would.

### `sandbox_image`

The image both runtimes run: Docker, or Podman when Docker cannot run a
container (ROADMAP_v3 §49, SS22). The key kept its name when Podman
arrived, because config_update.py carries a user's own value across an
npm update BY KEY, and a renamed key would silently drop it.

FULLY QUALIFIED since batch 93 (SS23), and the reason is Podman's: an
unqualified name is resolved through `registries.conf`, and with no
search registries and no short-name alias -- measured on a stock Ubuntu
Podman, whose `shortnames.conf` happens to alias `python` -- a name it
cannot resolve fails without a terminal to ask on. `docker.io/library/`
is where Docker resolves the short name anyway. A value you set yourself
is carried as written.

A TAG, NOT AN IDENTITY (ROADMAP_v2 §46, EP7): the resolved image ID is
logged once per process, and two machines -- or two runtimes on one --
pulling the same tag on different days get different images.

### `shell_timeout_s`

### `shell_memory_mb`

### `host_cpu_s`

### `sandbox_max_pids`

### `sandbox_no_new_privileges`

ROADMAP_v3 §132 (CH1, CH5). `--security-opt no-new-privileges` on every
container: a setuid or file-capability program cannot raise the privileges of
the process that runs it. Ships `true`, because against twenty checks of an
ordinary workflow it broke none. An authority key in the frozen posture, like
the three below, and the only one of the four whose OFF weakens the shipped
container -- so the startup banner and the TUI badge show `new privs allowed`
while it is off.

### `sandbox_drop_capabilities`

ROADMAP_v3 §132 (CH2). `--cap-drop ALL`: root in the container loses every
capability. Ships `false`, because the measurement broke a workflow: chown
fails, and on an ext4 volume -- a Linux host's workspace -- root could no
longer change or create files owned by the user, which needs
`CAP_DAC_OVERRIDE`. A port below 1024 still binds; Docker sets the
unprivileged port start to 0.

### `sandbox_run_as_user`

ROADMAP_v3 §132 (CH3). Commands run as you rather than root. Docker gets
`--user` with this process's uid and gid; a Windows host has none and gets
`1000:1000` (the owner's answer). Measured under Docker Desktop, a file
Windows made shows as root's with mode 777, so that user can change it, and a
file it makes is the Windows user's. Podman gets `--userns=keep-id` instead:
a rootless Podman container's root already is the user who started it, so
`--user` would land a command's files on a subordinate uid (unmeasured; no
Podman on the measuring host). Ships `false`: a file an earlier root command
made, HOME (`/`), `~/.cache` and the image's site-packages are not writable
to that user.

### `sandbox_read_only_root`

ROADMAP_v3 §132 (CH4). `--read-only`: the container's own files cannot
change, and /tmp is a tmpfs that can run programs (`--tmpfs /tmp:exec`;
Docker's default tmpfs is noexec, which stopped a venv in /tmp running its
pip). The workspace stays writable. Ships `false`: HOME, `~/.cache` and the
image's site-packages are read-only, so `pip install` into the image fails.
Every container is `--rm` already, so what this stops is a command changing
the image's own programs for the rest of its run.

### `sandbox_drop_mknod_setfcap`

ROADMAP_v3 §140 (CD1). `--cap-drop MKNOD --cap-drop SETFCAP`: root in the
container cannot make a device node or give a program file capabilities.
Measured with the runtime's default set, root made a block-device node,
mode 666, and wrote a `CAP_SETUID` capability onto a copy of python, each in
the workspace, where a Linux host could later open or run it. Ships `true`:
§132's ordinary-workflow checks all passed with both dropped. Not added
beside `sandbox_drop_capabilities`, which drops both. Off is on the startup
banner and the TUI badge as `mknod/setfcap kept`.

### `sandbox_pass_proxy`

Whether a sandbox command with network access gets this computer's proxy
settings under Podman (`--http-proxy=true`). Ships `false`, which is what
Docker does by itself. A command without network access never gets them, and
has every proxy variable emptied, so a proxy named in the runtime's own
settings does not reach it either. An authority key in the frozen posture, on
the badge as `proxy in sandbox` while on, and the one authority key `/config`
writes with a warning instead of a confirmation (the owner's choice;
`config_edit.WARNED_KEYS`). Why each of those:
`docs/devlog/YahyaHammad/sandbox-proxy-setting.md`.

### `shell_min_free_disk_mb`

ROADMAP_v3 §140 (CD3). While a command runs -- in the container, on the host
fallback or in WSL, one-shot or session -- the harness reads the free space
of the disks holding the workspace, your home folder and (Linux, macOS) `/`
every 0.25 s, and stops the command once one has less than this many MB free,
or less than 1% of its inodes, having lost more than 16 MB (1,000 inodes)
since the command started; so a disk that was already low does not stop
every command. Ships `1024`; `0` turns it off and is on the badge as
`no disk floor`. A poll is not a quota: `fallocate` on a Linux disk can take
it to zero between two reads.

### `shell_max_disk_growth_mb`

ROADMAP_v3 §140 (CD4). Stop a command once a watched disk has lost more than
this many MB since it started. Ships `0` (off): a large download or install
would be stopped part way, and another program writing to the same disk
counts too.

### `shell_max_file_mb`

ROADMAP_v3 §140 (CD5). No single file a command writes may grow past this
many MB: `--ulimit fsize`, which Docker takes in bytes, and RLIMIT_FSIZE for
the host fallback on Linux and macOS. Measured, the writer is killed with
"File size limit exceeded" and its file is cut at the limit. Ships `0`
(off), because it stops a large download. Not WSL: a `ulimit` inside the
distro is removable by the command it bounds (SS44).

### `shell_session_timeout_cap_s`

ROADMAP_v3 §49 (SS12, SS13). The longest a background or monitor session
may run, whatever the agent asks for. 3600 because the owner's own example
was an hour, and it is also the ceiling on how long a misbehaving agent can
hold the input block (SS2) with one session.

A value above the cap is CLAMPED, not refused, and the started result says
so. Refusing would make the agent guess numbers until one fits, and the cap
is not a secret. The clamp happens in one place, the session manager, and
is enforced twice: the harness kills at the timeout, and coreutils `timeout`
inside the container ends it `SESSION_TIMEOUT_MARGIN_S` later if the harness
is no longer there to.

### `shell_session_max_live`

ROADMAP_v3 §49 (SS12). Live background and monitor sessions, counted
process-wide across the main agent and every subagent -- a subagent does not
get a quota of its own, or three parallel children could each fill one. The
classic one-shot `shell` is not counted: it holds no slot past its own call.

4, because each is a container under `shell_memory_mb` (2048), so the
ceiling this implies is 8 GB of container memory. At the cap a start is
refused with the list of live sessions, never queued: a queued session would
start at a time nobody chose.

### `shell_session_max_consecutive_wakes`

ROADMAP_v3 §49 (SS2). How many wake turns may run in a row with no message
from the user. Every wake is a model call nobody typed, so an agent that
starts a new session on every wake would otherwise spend tokens
indefinitely. Past the limit, waking stops, the commands the wait holds
are released, and the results are delivered with the user's next message;
a user message resets the count. (Since batch 265 a plain message is never
held by live sessions: the user can type while they run, and each message
gets a turn of its own -- ROADMAP_v3 §49, SS2 as amended.)

10 is a ceiling on an unattended loop, not an estimate of a normal one. A
subagent has no user to reset it, so it gets one final wake and returns
(SS20).

### `shell_session_output_head_chars`

### `shell_session_output_tail_chars`

ROADMAP_v3 §49 (SS12). How much of a session's output is kept: the first
10 000 characters and the most recent 190 000, IN MEMORY ONLY. Never on disk,
because program output can hold secrets and redaction is pattern-based, so a
file would be a durable copy of whatever the patterns miss. The dropped
middle is reported as a gap when the agent pages through the output.

The head is what shows how a run STARTED -- the command's own banner, the
first error of a cascade -- which a tail-only buffer loses on exactly the long
runs sessions exist for. The split is uneven because the end of a run is what
is usually asked about.

## Output redaction (#167/#49, batch 20)

### `redact_tool_outputs`

The PERMANENT master switch for pattern-based redaction of what leaves a
tool: vendor token substitution and credential-shape redaction, applied
by check_output_policy() to every tool result and by param_digest() to
what the shells display of an argument. On by default; a user whose
workflow needs the model to see real values (debugging their own
credentials, say) turns it off here, or per-run with
VENASTINE_REDACT_OFF in the environment -- see redaction_enabled().

DELIBERATELY NOT a settings.json key (decision recorded in DEVLOG,
batch 20): project tier beats user tier there, so a cloned repo could
ship `.venastine/settings.json` switching the scrubbing off behind a
trust prompt nobody reads -- the exact shape G7 rejected
shell_approval_mode for and R12 rejected research.granted_tools for.
Permanent means editing this line.

NEVER covers three things, whatever this is set to: check_input_policy's
refusals (a denial is legible, not destructive); check_output_policy's
depth-cap substitution (fail-closed structure bound -- making it optional
would recreate the deterministic bypass its comment forbids); and
logging_setup.py's formatter redaction (the second sink keeps its own
guard).

### `tool_compute_timeout_s`

ROADMAP_v2 §31 (H9). The wall clock on a BUDGET_COMPUTE tool call --
the six math tools, which are pure functions of their params and have
nothing bounding them from the inside. dispatch runs them in a
killable subprocess under this budget (tools/isolation.py).

20s is chosen against measurement, not taste. The slowest LEGITIMATE
call found is `symbolic_math series order=1000`, so the headroom is the
ratio between that call and this number; the runaways it exists for do
not return at all. Ten passes each burning a full budget is 200s rather
than forever, which is the trade being made.

*(Re-measured in batch 143, and the value is again unchanged. That call
is 9.92-10.19s warm on Windows / Python 3.13.13 / sympy 1.13.3 and
11.14s through the real transport -- roughly 2x headroom, not the 6x this
paragraph claimed from a 3.44s reading. The ratio is the thing that
moved: a timing taken on another machine or another sympy is not a
number to restate bare, which is why it is now named as a ratio and
measured where it is quoted. The call itself is refused on SIZE from
batch 143 anyway -- 1,185,090 characters against
`config.MAX_READ_CHARS` -- so it is no longer the worst case this budget
has to cover, and its output was never measured when it was chosen.)*

*(Corrected in batch 83. This paragraph was carried over saying 15s,
roughly 4x and 150s -- all three consistent with a 15 the value has not
been for some time. `README.md` said 15 in three more places against its
own table's 20. The value is unchanged; the arithmetic now describes it.)*

ONE number, not one per tool: there is no evidence any two math tools
want different answers, and a per-tool budget makes each a judgement
call at the registration site. It sits beside SANDBOX_TIMEOUT_SECONDS
because that is the constant a reader would compare it against.

### `network_allowed_commands`

WARNING: commands matching these words get network access inside the
sandbox. A compromised package or script can exfiltrate data or
download payloads. Only add commands you trust.

### `read_only_commands`

WARNING: a word added here is a promise that the program neither writes
nor runs code -- under `tiered` it is the ONLY tier that runs unasked
(§48, CE1), so an entry that can execute its arguments or a file (`find
-exec`, `sort --compress-program`, `tar --to-command`) is an unprompted
code path. INERT and HOST_READ use an argument list in the container. Neither tier
selects a destination. Host commands always use the native shell.

### `research_max_granted_calls`

ROADMAP_v2 §25 (R6). Ceiling on how many PRE-GRANTED tool calls one
research run may make without being asked again. Counts granted calls
only -- web_search, arxiv_search and every math tool are approval-free
and never touch it, so this is not a cap on tool use.

Pre-flight authorization trades a per-call decision for one up-front
decision, and the thing it gives up is the natural bound on how many
times the granted tool runs. Set generously: the ceiling exists to stop
an injected loop spending the whole authorization unattended, not to
ration ordinary work across ten passes.

### `approval_wait_s`

ROADMAP_v2 §25 (R9). How long an attended research run waits for a human
to answer one approval prompt before DENYING that call and carrying on.

Denial is the safe direction, and continuing is the useful one: walking
away from an attended run degrades it rather than wedging it, so nine
completed passes are not lost to one unanswered question. Generous by
default because the whole point of the mode is that someone is there.

### `wanted_sources_wait_s`

ROADMAP_v3 §113 (WT5). How long a research run's question about the
sources it could not read waits for an answer, in seconds. **0, the
shipped value, waits until it is answered** (the owner's choice): the
question is asked at two points, after Pass 1 and after Pass 3a, each
once, and an answer that brings a file or a fetch that now answers
redrafts or grounds again with it, which is worth waiting for. Its own
key rather than `approval_wait_s`, because the two answer
different questions: an approval left unanswered denies one call, and
this one, left unanswered, sends the run on without the sources. A run
nobody can be asked in -- a piped CLI, an unattended run -- never asks,
so this never stalls one.

### `wanted_sources_retry_parallel`

ROADMAP_v3 §113 (WT9). How many of the sources a run could not read are
fetched at once when the answer to its question is "I've connected access:
try them again". **4 by default** (the owner's choice of a key over a
constant): 111 addresses one at a time, each allowed `fetch_url`'s
timeout, was minutes after the answer. Each fetch still goes through the
registry, so the URL policy, the output policy and the network meter apply
as to the model's own calls; this sets only how many run side by side. The
results are recorded in the listed order, so the record is the same
whatever order they answer in. At least 1.

### `research_unattended`

ROADMAP_v3 §113 (WT6). Whether a research run asks anything at all.
`true` hides gated tools as on a piped run, records review findings and
applies none (V6), and records and skips the sources questions; no
`supplied/` folder is made. A settings.json `research.unattended`
outranks it, `--unattended` and `/research --unattended` turn it on for
one run, and an explicit `--attended` outranks a persisted `true` (the
two flags together are refused). It is the one persisted research mode
that removes prompts, and R12 still holds: every prompt it removes is
answered with its declining default, so it can make a run ask nothing
and change nothing, never do more.

### `research_review`

ROADMAP_v2 §20 (D9). Whether a finished research run gets a reviewer pass
over its own output. Off by default: it is one more model call plus a
re-synthesis whenever a correction is accepted, and it needs someone
present to consent to anything it changes.

### `max_review_findings`

§20 (V4). Ceiling on how many findings one review may put to the user.
Consent fatigue is the failure mode a mutating review stage has and a
read-only one does not: the fiftieth prompt gets answered differently
from the first, and an injected "correction" only needs one reflexive
yes. Findings past the cap are dropped and the drop is TRACED -- a
silent truncation would read as "the reviewer found twelve things".

### `max_review_refinements`

§20 (V5). How many times one finding may be sent back for refinement.
A human asks for each round, so this is not a runaway guard -- it bounds
the case where the reviewer keeps producing a proposal that misses the
same point, which is when the honest answer is to reject it.

## Compaction (ROADMAP_v2 §21)

### `compaction_trigger_fraction`

D27: these are DEFAULTS, not settings. Every value is a starting point
chosen to be reasonable and explicitly not claimed to be right, and the
compaction block as a whole is overridable through the existing settings
mechanism -- `config.yaml` default -> user
~/.config/venastine/settings.json -> trusted project
.venastine/settings.json -> a per-invocation `/compact --strength N`.
The architecture is what's locked; the numbers are expected to move once
there are real long threads to look at.

**THIS KEY IS NOT ONE OF THE OVERRIDABLE ONES.** The paragraph above is
D27's about the compaction SECTION, and the seven keys a `settings.json`
`compaction` block actually accepts are `strength`, `keep_recent_tokens`,
`trigger_tokens`, `warning_margin_tokens`, `keep_recent_turns`,
`strategy` and `max_retries` -- `core/config_loader._KNOWN_COMPACTION`.
`trigger_fraction` is not among them and unknown nested keys RAISE, so
writing `compaction: {trigger_fraction: 0.9}` is a startup error rather
than an override. `README.md`'s compaction table lists the seven.

How much of the model's context window a thread may fill before
compaction folds it. `thresholds()` reaches it through
`derived_trigger()`, which is `context_limit()` minus `headroom_for()` --
so it is 900k on a 1M model and 180k on a 200k one.

**BATCH 119 MADE IT A CLAMPED HEADROOM RATHER THAN A BARE SHARE, and
raised it from 0.85 to 0.90.** What the fraction really names is the
REMAINDER: the room the step after the trigger has to fit inside, because
nothing recovers from a prompt that overflows the window -- there is no
context-overflow handler anywhere in `core/`, so the provider raises, the
loop retries the same oversized prompt three times, and the turn dies.

A bare share gets that wrong at both ends, for the mirror image of the
reason batch 44 gave against a flat margin. Batch 44 was right that 40k is
a rounding error under 1M and strangling under 64k. A share has the
opposite defect, because what the headroom must contain does not scale
with the window at all: one `max_read_chars` result is 12,500 proxy tokens
whether the model holds 64k or a million, and one measured `arxiv_search`
result was 29,249. 0.10 of 1M is 100k; 0.10 of 64k is 6,553, which one
ordinary file read overflows.

So `compaction_min_headroom_tokens` and `compaction_max_headroom_fraction`
clamp it, and the floor binds below roughly 160k and nowhere above:

| window | 0.85 (pre-119) | bare 0.90 | shipped | which clamp |
|---|---|---|---|---|
| 32,768 | 27,852 | 29,491 | 24,576 | cap |
| 65,536 | 55,705 | 58,982 | 49,536 | floor |
| 131,072 | 111,411 | 117,964 | 115,072 | floor |
| 262,144 | 222,822 | 235,929 | 235,929 | fraction |
| 1,000,000 | 850,000 | 900,000 | 900,000 | fraction |

The headroom is computed as `window - int(fraction * window)` rather than
`(1 - fraction) * window`, so the unclamped case reproduces the fraction
exactly. The two differ by the truncation, and truncating the headroom
down put the trigger one token ABOVE `int(fraction * window)` -- harmless
as a number, not harmless as an identity, since every table above would
have been off by one with nothing to point at.

### `compaction_min_headroom_tokens`

The floor on the headroom above. Sized from `max_read_chars` (50,000
chars = 12,500 proxy tokens, the largest a single bounded read returns)
plus the assistant turn that asked for it. It binds under a ~160k window
and nowhere above one, which is the whole point: a 262k or 1M thread gets
`compaction_trigger_fraction` exactly as written, and a 64k local model
keeps a usable margin instead of the 6,553 tokens a bare share leaves it.

Not every tool respects `max_read_chars` -- `arxiv_search` does not, and
one of its results measured 29,249 proxy tokens (TECHNICAL_DEBT 41). This
floor does not cover that, and above ~160k the fraction leaves more room
than it anyway; what it covers is the bounded case at the bottom of the
roster, where nothing else would.

Both halves of that stay true and the ITEM is closed (batch 126).
`arxiv_search` still does not consult `max_read_chars` -- it should not, a
character cap over an assembled dict cuts it mid-structure -- but it now
carries its own bounds, per field and on the wire, so the row that sized
this floor can no longer occur. The floor's derivation is unchanged: it was
sized from `max_read_chars` plus the turn that asked for it, never from
this row. What the row did was prove the fraction had to be CLAMPED, and
that argument does not depend on the tool staying unbounded.

### `compaction_max_headroom_fraction`

The cap on the headroom, and it is load-bearing rather than defensive:
16,000 tokens of a 32,768-token window is half of it, and an unclamped
floor under a small window derives a trigger at or below zero -- or one
under `keep_recent_tokens`, where `effective_compaction()` raises on every
evaluation and `should_compact()` runs at the top of every step. This is
the clamp that keeps the bottom of the range working at all.

BATCH 44 REVERSED M1, AND THE REASON M1 GAVE HAS EXPIRED. M1 rejected a
window-derived trigger because "a window-derived trigger sits at a size
the thread can never reach in working order" -- and the arithmetic
behind that was about MAX_TOKEN_BUDGET, then a default spend ceiling of
250k: the prompt is re-sent on every step of a tool-using turn, so a
thread at 160k got one response and no tool calls before the cap ended
the turn. Batch 27 DELETED that default ceiling. There is no cap for a
large trigger to collide with any more, so the premise is gone and the
flat 40k outlived it -- compacting a 1M-window thread at 4% of its
window, spending a model call and losing fidelity to solve a problem
the model did not have.

THE COST OF THE REVERSAL, STATED. MODEL_CONTEXT_WINDOWS and the provider
query decide when every thread folds now, where under M1 a wrong entry
only mistimed a research backstop. That is why core/model_windows.py
exists (the user's own answer, outranking both) and why the fallback
still WARNS. A fraction rather than `window - margin`: a fixed margin
that is right for a 1M model leaves a 64k model no working room at all,
and one that is right for 64k never fires on 1M.

### `compaction_trigger_tokens`

The trigger used when NO MODEL IS IN SCOPE -- and the default
settings.json's `compaction.trigger_tokens` overrides.

One caller has no (provider, model) to derive a window from:
compaction.pin_measurements, which computes #89's cap as
PIN_MAX_TRIGGER_FRACTION x the trigger from a thread id alone. Left at
40_000 deliberately, so the pin cap is exactly what it was before batch
44 -- this batch changes when a thread compacts, not how much of one a
single pin may freeze, and a cap that grew with the window would let one
`pin` call freeze 425k tokens of a 1M-window thread.

### `compaction_warning_margin_tokens`

Fires this many tokens BEFORE the trigger, so there is room to do
something about it -- pin a message, wrap up a thought, run /compact at a
natural break.

STILL ABSOLUTE after batch 44, and that is a decision rather than an
oversight. What this buys is a HUMAN'S REACTION TIME, measured in turns,
and a turn does not get bigger because the window did: 8k is roughly a
turn or two of notice on a 64k model and on a 1M one alike. As a
fraction of the new trigger it would be 128k on a 1M model -- a warning
that fires while the thread is at 72% and has nothing to worry about
yet. §21 singles this out as the one value whose wrong setting
is not self-correcting: too small and it is an alert with no time
attached to it. Validated to be strictly less than the trigger.

### `compaction_keep_recent_tokens`

The most recent tokens that always stay verbatim, never compacted.

ABSOLUTE, like the warning margin above and for the same kind of reason:
this is an amount of CONVERSATION to keep intact, not a share of a
window. It is also the weaker of the two floors in practice -- M5 keeps
whichever protects more, and the three-turn floor below almost always
protects more than 4k on the long threads that reach the trigger at all.
Left where it was so batch 44 changes when a thread folds and not what
survives the fold.

### `compaction_keep_recent_turns`

M5: a FLOOR in turns, on top of the token floor above, and the two
compose -- whichever protects more wins, plus the current turn, which is
never foldable at all. A single tool-heavy turn can consume the whole
keep-token budget by itself, leaving the immediately preceding exchange
summarized; a follow-up like "no, the other one" then has no referent.

### `pin_max_trigger_fraction`

#89 (batch 16). The most one `pin` call may protect, as a fraction of
the trigger above. A pin is a PERMANENT FLOOR under the derived view:
pinned rows re-enter it verbatim forever (M9), nothing folds them, and
before this cap one ungated call with last_n=40 could put a thread
permanently past the trigger with no unpin to undo it. 0.5 leaves room
for a real working session while making "floor the trigger by yourself"
structurally impossible. Enforced at the tool with a REFUSAL that states
the cap and the current share -- never silently trimmed (M15's rule: a
pin asked for more protection than allowed must not quietly deliver less).

### `compaction_strength`

1-5, mapping to the target compression ratios below.

### `compaction_max_retries`

Bounded corrective retries when the compactor misses its target ratio.

### `compaction_target_ratios`

§21: strength is an objectively measurable target, not a qualitative
instruction. "Be more aggressive" behaves differently across models with
different summarization tendencies and no amount of prompting fixes that;
a ratio is checkable after the fact. Qualitative guidance still belongs
in the compactor's prompt, shaping WHAT survives within the budget.

### `compaction_ratio_tolerance`

How far outside the target a summary may land before it is sent back.
Under-shooting is not an error: a summary tighter than asked for has
already done the job, and rejecting it would spend a second call to make
the context bigger.

### `compaction_strategy`

M2 as amended by batch 16 (#90, owner decision). Two strategies:

```text
  "chain"     summarizes the PREVIOUS SUMMARY plus whatever followed it.
              Constant cost per compaction forever -- the input never
              grows past summary-plus-tail -- at the price of loss that
              compounds over a long-lived thread (a summary of a summary
              of a ...).
  "rederive"  summarizes the ORIGINAL messages every time, so exactly
              one summarization step always sits between an original
              message and what the model sees. Fidelity-optimal; input
              grows with the covered span.
```

The DEFAULT is "chain", reversing M2's original choice -- an explicit
owner decision recorded in DEVLOG (batch 16): rederive's whole-span
input made every compaction the most expensive call of the turn, and
cost compounds on exactly the threads that trigger most. Whatever is
configured here, BOTH strategies fall back to chain automatically when
a span outgrows one call (built at last, after three documents promised
it for two sections), saying so in a WARNING -- and truncate the oldest
material with a stated truncation when even chain cannot fit, because
an oversized send is never the right failure direction.

### `max_injected_memories`

ROADMAP_v2 §21b (M14). Ceiling on how many durable memories reach one
prompt. Newest first, and the truncation is stated in the fragment the
model reads rather than only in a log.

Every in-scope memory would otherwise enter every turn forever, which is
the unbounded context growth §21 exists to fight -- a memory feature that
quietly reintroduces the problem compaction solves would be a poor trade.
Recency is the ordering because it is the only staleness signal available
without asking a model, and /forget is how a still-relevant old memory
gets kept ahead of the cap.

### `forget_memories`

ROADMAP_v4 §165 (FM1-FM5). Whether a conversation is offered `forget`, to
delete one of its own memories when it stops being true, and `remember`
takes a `forget_when` note saying when that will be.

- **The harness labels each memory** (FM2), from its id, so no two match.
  A label the list does not show is refused before anyone is asked.
- **Approval every time** (FM1), never granted ahead (FM5). A run that is
  not offered the tool is shown no labels and is not told about it.
- **A note of at most 200 characters**, shown in the list (FM3).

`false` by default (FM4): it changes what the model is told.

## Catalog text (ROADMAP_v2 §32, A5)

### `max_catalog_text_chars`

The cap on a skill's or an agent's `name` and `description` -- the
two strings that go from a .md file straight into the system prompt
of every run in a project, with no tool call and no further consent
(#131).

300 is headroom rather than a squeeze: the longest description this
project ships is `compactor` at 171 characters, and all eight are
single-line. A project whose description does not fit in twice the
length of ours is writing instructions, not a summary, which is
exactly the thing the cap is for.

THE NEWLINE COLLAPSE MATTERS MORE THAN THE NUMBER, and they are one
constant because they are one rule -- see config_loader._catalog_text.
Same posture as tools/builtin/arxiv.MAX_SUMMARY_CHARS (600) and
web_search.MAX_SNIPPET_CHARS (300): model-facing text from a source
this project did not write is bounded where it is produced.

ROADMAP_v3 §51 (PG8) left both caps exactly where they are and made
them SAY when they bit. A value cut at a cap and a value that happens
to be that long were indistinguishable, so "the paper does not mention
X" and "the first 600 characters do not" read the same to the model.
The flag is the fix; raising the cap is not, for the reason above.

## Summaries, references and the checklist (ROADMAP_v2 §21c / §23)

### `compactor_agent`

The agent that does the summarizing. §21: this is the shape of an agent
call -- a system prompt, a task, a judgment-based output -- so it runs
through the same RunAgentLoop as everything else rather than needing its
own LLM-calling path, and that is also what gives it real autonomy over
WHAT to preserve. Mechanical truncation cannot exercise judgment at all.

### `summary_target_chars`

ROADMAP_v2 §21c. How long a whole-thread summary may be, in characters.

ABSOLUTE, not a COMPACTION_TARGET_RATIOS entry, and the difference is the
consumer rather than the summarizer. A fold's summary REPLACES the span it
came from, so scaling with that span is right: a bigger fold earns a bigger
summary and the thread still shrinks. §21c's summary is injected as a prompt
tier present on every turn of the REFERENCING thread, where nothing it
replaces bounds it -- a 500KB thread at strength 3 would put 75KB into every
call indefinitely.

A thread whose rendered text already fits this is stored verbatim and costs
no model call at all.

### `max_injected_refs`

§21c. How many referenced threads may be attached to one thread at once.

Small on purpose, and the cap REFUSES rather than dropping the oldest: a
reference is something a person chose by name, and silently discarding one
to make room for another is exactly what §21b's "removal is by id, never by
substring" rule exists to prevent. The count and the cap are stated in the
fragment the model reads, per M14's no-silent-caps rule.

### `max_todo_items`

§23 slice 2. The todo list's vocabulary, which is fixed
(`config_schema.TODO_STATUSES`), and its ceiling. A plain tuple rather than an Enum, for storage.py's THREAD_KIND_* reason: a
list persisted under an older vocabulary reads back as data rather than
raising, and the tool can then say which status it did not recognise.

The list is injected into every turn's system prompt, so its length is a
per-call cost for as long as the thread lives. REFUSES rather than
truncating, MAX_INJECTED_REFS' rule: a checklist silently cut to 50 would
have the model believe it had recorded work it has now forgotten, which is
worse than being told to write a shorter list.

### `compaction_pipeline_backstop_tokens`

M6. A research pass is headless and unattended, and each one already
returns a distillation, so routine compaction there would spend on a
judgment call nobody is watching. Passes compact only when approaching
the model's actual context window -- a safety net against a hard provider
error mid-pipeline, not a working-set policy.

## Context windows (ROADMAP_v2 §21 M1, as amended by batches 30 and 44)

### `model_context_windows`  (in `facts.yaml`)

The backstop's source, the summarizer's input budget, and M1's remaining
use for a window table.

NOW A FALLBACK, NOT THE ONLY SOURCE. This said "deliberately NOT a
per-provider API query", on the grounds that the roster of fifteen had no
uniform endpoint and a query would need fifteen adapters to avoid a
fallback constant they would all still need. The premise was measured
against the PINNED SDKs and did not survive:

```text
  anthropic 0.116.0    ModelInfo.max_input_tokens -- on the SAME object
                       core/client.py already retrieves to read
                       capabilities.effort. The answer was in hand and
                       being dropped; reading it costs no extra call.
  google-genai 2.29.0  types.Model.input_token_limit, one field (as 1.0.0).
  openai 2.45.0        Model is declared extra="allow", so a provider's
                       own field survives onto .model_extra. That makes
                       the OpenAI-compatible side ONE alias reader --
                       context_window (Groq), context_length (Together,
                       OpenRouter, Cohere), max_context_length (Mistral)
                       -- rather than thirteen adapters.
```

So it is two attribute reads and one sniff, not fifteen adapters. The
query lives in core/client.py:context_window_for, beside the effort query
it mirrors; core/compaction.py:context_limit prefers it and falls back
here. (The old note also corrected itself on a provider count from the
dead APICredentials class -- audit #23. Fifteen is right; the count was
never what was wrong with the argument.)

THE CONCLUSION OUTLIVED THE PREMISE, which is why this table stays: OpenAI,
DeepSeek and Perplexity answer /models with id/created/object/owned_by and
nothing else, and Grok, Fireworks, Qwen and Z.AI publish no model-metadata
endpoint at all. A fallback constant is still needed at the end of it.

KEYS ARE STORED NORMALIZED -- no date suffix, no `vendor/` or `region.`
prefix. core/compaction.py:_normalized reduces an incoming id to this form
before looking it up, so a dated key here would be UNREACHABLE. That is
also the bug this fixed: matching was exact, so `claude-sonnet-5-20260724`
missed a million-token entry and silently took the default.

AN INCOMPLETE ENTRY IS EXPENSIVE NOW. Under M1 it cost a mistimed
research backstop and a mistimed summarizer input budget, because the
working-set trigger was a flat number that never consulted this. Batch 44
made that trigger a FRACTION of what context_limit() returns, so a wrong
number here mistimes compaction on every thread -- too high and the
thread never folds and the provider raises a hard context-limit error
instead. core/model_windows.py is the user's answer to that, and /window
is how they give it; this table is what answers before they do.

**Notes on individual entries.**

1M IS THE ORDINARY WINDOW ON THESE, not a beta.

This block used to carry the opposite claim -- that 1M was gated
behind a `context-1m-2025-08-07` header this harness does not send,
so an ordinary account got 200_000 and these entries "want to be
200_000". That was true of the Sonnet 4 era and was never true of
the models listed here; checked against the current model reference
in batch 44, the whole 4.6-and-later family is 1M and Haiku 4.5 is
200K. The values were right and the comment was stale, which is the
dangerous combination now that the trigger reads them: a reader
following the old note would have "corrected" five entries by a
factor of five and compacted every Claude thread at a fifth of the
window.
Dateless, per the normalization note above: this was keyed
"claude-haiku-4-5-20251001" while its five siblings were dateless,
which is the inconsistency that exposed the exact-match bug.
Alibaba markets "1M"; the documented input limit is 983,616, and
drops to that figure specifically when thinking is enabled. The
SMALLER number is the right one to record: this feeds the pipeline
compaction backstop (context_limit - COMPACTION_PIPELINE_BACKSTOP_
TOKENS), where erring low compacts slightly early and erring high
means a hard context-limit error from the provider mid-run.

### `default_context_window`

Logged at WARNING ONCE PER MODEL, per §21 -- a wrong-by-default window
means compaction and the backstop both fire at the wrong time in
whichever direction the guess is wrong, and silent guessing turns a
tuning problem into a mystery. Once per model rather than once per use,
because context_limit() is on should_compact()'s path and that runs at
the top of every step of every turn; the dedup set lives in
core/compaction.py. A long session therefore says this once and is then
silent, which is the trade -- the line is actionable exactly once, and
since batch 44 it names the action (/window, which remembers).

256_000 rather than 200_000 (batch 44): the floor a hosted agentic model
ships with today. Below that is essentially always a self-hosted
deployment, whose operator knows the number and can say it once with
/window -- which is the case this default cannot serve and does not try
to. Erring low here would compact every unknown model early forever to
protect the rarer case that has an owner who can answer.

## Connecting a model (ROADMAP_v3 §79)

### `hf_oauth_client_id`

ROADMAP_v3 §79 (HD5). The Hugging Face OAuth app `/connect huggingface` signs
in through. The default is the project's own app, registered by the owner on
2026-10-20, so the sign-in works in every install and every hosted deployment
without anyone registering another. Another app's id signs in through that app
instead; empty hides the sign-in and leaves a pasted token working.

**A client id is public, and that is what makes it a `config.yaml` value.** The
app is registered with NO secret (Hugging Face calls this a public app), with
the device code flow enabled, so nothing about it needs hiding: it names which
app asks, and the person approving the request sees that name on Hugging
Face's own page. The scopes live on the app's registration (`openid profile
inference-api`), not here, so editing this value can change WHICH app asks but
not what it may do.

**Not an authority key.** It cannot widen a tool permission or an approval, and
`settings.json` cannot set it at all, like every other key in this file.

## Tool permissions and approvals (ROADMAP_v2 §15, D24)

### `tools`

One word for each tool (ROADMAP_v4 §177, CV4): `disabled`, `ask` or `allowed`.
Two tables of switches asked two questions about the same tool, and the second
answered nothing while the first was off. `config.py` still publishes the two
as `ToolPermissions` and `ToolApprovals`, which is what the code reads. The
four tools that `shell_approval_mode` gates take no `ask`.

APICredentials was here and is deleted (audit #23). It was dead -- nothing
constructed it, imported it or type-hinted against it -- and its guidance
contradicted the mechanism that is real: it told the reader to put the key
in an environment variable and write the VARIABLE'S NAME here, while
credentials.save_credentials stores the key value directly in
providers.json. Anyone following it ended up with the literal string
"MY_KEY_VAR" as their API key.

Credentials flow through credentials.py (the encrypted provider store, or
the providers.json AGENT_PROVIDERS_FILE names -- ROADMAP_v3 §124) and env_secrets.py
(.env) -- the deliberate two-mechanism split D19 describes, which
env_secrets.py documents at length on the other side. The provider roster
lives in providers.json.example, beside the file it describes.

#### `tools.fetch_url`, whether it runs  -- ships `true`

ROADMAP_v2 §15/D24: fetch_url was registered and documented as working
but had no field here, so getattr(..., False) denied every call since
the tool was added. Allowed by default, matching web_search -- it is
already constrained by policy_enforcement's blocked-domain list and
its output goes through secret redaction like every other tool's.

#### `tools.citations`, whether it runs  -- ships `true`

ROADMAP_v3 §112 (LG1, the owner's choice): like `arxiv_search`. It
asks OpenAlex for a paper's references or citers, sending the work the
model names, and whatever `scholar_lookup` says: that switch decides
whether a RUN looks papers up by itself.

#### `tools.shell_background`, whether it runs / `shell_monitor`  -- ship `false`

ROADMAP_v3 §49 (SS11). The two tools that START a background session,
shipped disabled for `shell`'s reason and not a weaker one: a session IS a
shell command, and one that keeps running after the call that started it
has been answered. Enabling them without `shell` is allowed and coherent --
a session is classified, approved and routed by exactly the same rules --
but a session also holds a container for as long as its timeout, holds the
user's thread- and model-changing commands while it runs, and can wake the
agent, so it is more authority rather than less. They are approval-gated by
`shell_approval_mode` alone (SS16) and take no `ask`, exactly
like `shell`.

#### `tools.shell_sessions`, whether it runs / `shell_output` / `shell_kill`  -- ship `true`

ROADMAP_v3 §100 (BG6), amending SS11, which shipped them `false` beside the
two above. They LIST, READ and STOP this conversation's own sessions and
nothing else: none of them starts a process or types into one, so turning
them on gives a stock install no way to run anything. They ship on because
a background subagent (`spawn_subagent` with `background: true`) is a
session, and these three are how the agent sees one and stops one it no
longer needs; with every tool that starts a shell session off, a background
subagent is the only session they can reach. They need no approval, because
they act only on sessions this conversation started (see
`tools.shell_sessions` below).

All five are hidden wherever nothing would ever wake the run -- a research
pass, or any run outside a chat turn or a subagent (SS17).

#### `tools.spawn_subagent`, whether it runs  -- ships `true`

§18: spawning is allowed by default (model autonomy, D6) and needs no
approval -- the spawned run's own tools are each gated by policy,
intersection-capped by the parent's context (C6).

#### `tools.pin`, whether it runs  -- ships `true`

§21/D26. Thread-scoped, reversible (batch 16 gave that word a
mechanism: `unpin`), and it takes effect inside a conversation the
user is watching -- a wrong pin costs some context budget and nothing
else.

#### `tools.unpin`, whether it runs  -- ships `true`

§21/D26, restored by batch 16 (#89). D26's premise called a pin
reversible while nothing anywhere unpinned one; unpin is the other
half of making the premise true rather than aspirational. Same axis,
same gating posture, same reasons.

#### `tools.remember`, whether it runs  -- ships `true`

§21b. Allowed everywhere; whether it can actually RUN is decided
by the approval gate below plus §13's headless rule.

#### `tools.forget`, whether it runs  -- ships `true`

ROADMAP_v4 §165. Allowed, like `remember`; offered only when
`forget_memories` is on.

#### `tools.read_project_doc`, whether it runs  -- ships `true`

§24 (I2). Allowed, unlike `read`, because it is confined to the
project directory by realpath and to documentation/manifest files by
an allowlist -- see tools/builtin/project_docs.py for what that
deliberately excludes and why the narrow set is load-bearing.

#### `tools.write_project_doc`, whether it runs  -- ships `true`

§24 (I1). Allowed, unlike `write`, because it takes a document NAME
from a fixed allowlist rather than a path: the destination is derived,
so the tool cannot be aimed anywhere else. The gate is below.

#### `tools.ask_user`, whether it runs  -- ships `true`

§23 slice 2. Allowed everywhere, and ungated below (J12): whether it
can actually reach a person is decided by whether the run has a
response channel, which the tool itself checks.

#### `tools.todo_write`, whether it runs  -- ships `true`

§23 slice 2. Thread-scoped, reversible, and it asks nobody -- so it is
allowed and ungated for `pin`'s reasons (J9).

#### `tools.read_source`, whether it runs  -- ships `true`

ROADMAP_v3 §113 (WT3). Pages through the files the user supplied for
THIS research run, as the harness read and redacted them when the user
answered the run's question; it opens nothing and takes no path. It is
offered only in a run that holds such files (`reads_supplied`), so
shipping it on puts it in front of no model that has nothing to read.

#### `tools.fetch_url`, whether it asks  -- ships `false`

No approval: a tool with approval=True is unusable wherever there is
no permission_channel to answer the prompt (the CLI chat loop and
every research pass), so gating fetch_url would leave it denied in
exactly the places the grounding passes need it -- the same outcome
as the D24 bug, with a different error string. See DEVLOG §15.

Whatever this says, an address the model COMPOSED asks (ROADMAP_v3 §148):
one that appeared in nothing you wrote, no search or arXiv result, no
fetched page and no file you supplied. Where nobody can answer it is
refused with a reason, and the address a result gave runs as before.

#### `tools.shell`, whether it asks  -- removed, not shipped

`tools.shell` deliberately takes no `ask`. Shell approval is governed solely by
`shell_approval_mode` above: the field this section used to describe was
the RATCHET (`True` forced `always` whatever the mode said), and every
outcome it could produce is an outcome the mode already names -- so a
second switch could only ever agree with the gate or surprise someone who
set the two differently. An agent's `approval_overrides` keeps its own
one-way power over shell through the context layer (D14); what is gone is
only the global duplicate. An old file still carrying the key is refused
at startup naming it (unknown keys are refused, always), and the npm-update
merge drops it as "not a setting in this version" while keeping every
other edit.

#### `tools.shell_background`, whether it asks / `shell_monitor`  -- removed, not shipped

ROADMAP_v3 §49 (SS16). There are deliberately no such keys, for the reason
`tools.shell` takes none: a start tool runs a shell command, so
`shell_approval_mode` above decides it, and a second switch here could only
agree with the gate or surprise whoever set the two differently. They are
registered with shell's own approval check -- by object identity, asserted
at import in `tools/registry.py` -- so the exemption cannot outlive the gate
that justifies it.

#### `tools.shell_sessions`, whether it asks / `shell_output` / `shell_kill`  -- ship `false`

ROADMAP_v3 §49 (SS11): UNGATED, on the axis that separates `pin` from
`remember`. Listing sessions, reading one's output and stopping one act
only on sessions this conversation started, each of which was already
approved as a command; none of them starts anything or reaches outside the
thread. Gating them would also make them invisible exactly where they are
needed, since an approval-gated tool is not advertised where nothing can
ask (§13) -- an agent able to start a session but not to read or stop it is
the worse failure.

#### `tools.spawn_subagent`, whether it asks  -- ships `true`

Approving a spawn is the §18 subagent sign-off: it authorises the
child's whole approval-gated tool set for the rest of the turn, so
delegation itself has to be the thing approved. Consequence, named
rather than discovered: the headless callability filter drops
spawn_subagent anywhere nothing can grant the approval -- CLI chat,
and any research run that is neither attended nor granting. The
once-per-run notice names it.

§25 R4 declares it GRANT_NEVER (R13, on the ToolSpec): it can never
be PRE-granted, in a research run OR at §18's sign-off, because
approving a spawn hands the child a whole gated set and one
launch-time tick would compound into unbounded delegated authority
across ten unattended passes. #67 is why "or at the sign-off" is in
that sentence: R4's argument is ABOUT the sign-off, and the
exclusion had never reached it. An ATTENDED run can still approve a
spawn live,
which is a per-call human decision and exactly what the gate is for.
The child then runs headless with nothing granted, since
spawn_subagent forwards a grant only alongside a permission_channel.

#### `tools.pin`, whether it asks  -- ships `false`

§21/D26: pin does NOT require approval, and the asymmetry with
remember (§21b) is the decision. They differ on the axis that already
separates `read` from `write` -- pin is thread-scoped and reversible,
while remember writes something that outlives the thread and silently
shapes conversations the user has not started yet.

Consequence, named rather than discovered: this is what lets pin work
on the CLI and inside a research pass, where an approval-gated tool
is not merely denied but not advertised at all (§13).

#### `tools.unpin`, whether it asks  -- ships `false`

§21/D26, batch 16 (#89). Ungated for pin's reasons, and now genuinely
symmetric: releasing protection costs context budget in a
conversation the user is watching, exactly like applying it.

#### `tools.remember`, whether it asks  -- ships `true`

§21b/D26, and the asymmetry with pin above IS the decision. A
memory outlives its thread and silently shapes conversations the
user has not started yet, so it is persistent and invisible at the
moment it matters -- the same axis that separates write from read.

Consequence: unreachable on any headless path, which includes every
research pass. That is deliberate (§21's consequence 1) and is
reinforced by the tool's GRANT_NEVER policy (M17, carried by R13),
because a grant would otherwise route around it.

#### `tools.forget`, whether it asks  -- ships `true`

ROADMAP_v4 §165 (FM1): `remember`'s argument, for a deletion that cannot
be undone. The prompt shows the memory and the reason.

#### `tools.read_project_doc`, whether it asks  -- ships `false`

§24 (I2): no approval. Reading the project's own documentation, at the
user's explicit request, on the files the manifest already listed to
them, is not an escalation -- and a gate here would mean a dozen
prompts for one /init, which is the shape of consent that gets clicked
through. The confinement in project_docs.py is the control.

#### `tools.write_project_doc`, whether it asks  -- ships `true`

§24 (I1): gated, on the same axis that separates `read` from `write`.
This writes a file into the user's project that is then injected into
future prompts, and it invalidates the D17 trust hash as it goes.
/init supplies the approval itself, as the yes to a rendered diff --
so the gate is what makes "no silent overwrite" (§24 AC2) structural
rather than a promise the command makes about itself.

#### `tools.ask_user`, whether it asks  -- ships `false`

§23 slice 2 (J12): UNGATED. Two reasons, and the second is the one
that decides it. Gating would mean approving a prompt in order to be
shown a prompt -- but worse, §13 does not merely deny a gated tool
where nothing can ask, it stops ADVERTISING it. Gated, this tool would
be invisible in every headless run; §24 AC2 requires it be visible,
called, and answered with a denial the model can work around. Asking
a person is not an action that needs authorising -- it is the least
unilateral thing a run can do.

#### `tools.todo_write`, whether it asks  -- ships `false`

§23 slice 2 (J9): UNGATED, on the axis that already separates `pin`
from `remember`. A todo list is thread-scoped and reversible, and
rewriting it costs some prompt budget inside a conversation the user
can see. Gating it would also make it invisible in every research pass
(§13), which is where a checklist across ten passes helps most.

#### `tools.citations`, whether it asks  -- ships `false`

ROADMAP_v3 §112 (LG1): UNGATED, as `arxiv_search` is. A gated tool is
hidden from the research passes, which cannot ask (§13), and they are
where following a citation matters.

#### `tools.read_source`, whether it asks  -- ships `false`

ROADMAP_v3 §113 (WT3): UNGATED. Everything it can return is what the
user put in that run's folder, and gating it would hide it from the
research passes it exists for (§13), which cannot ask.
