# Asking it a research question

A research run (`venastine --mode research "<question>"`, or `/research <question>` in the TUI)
runs ten passes over one question: a plan, a draft that searches and reads, the draft taken apart
into claims, each factual claim checked against the sources it cites, a critic, a completeness
check against the plan, an assumption audit, a confidence tier for every claim, revision of the
weak ones, and a final report. [README.md](../README.md#how-the-research-pipeline-works) describes
the passes; this page is about the question you hand them.

It was written from what one researcher's runs showed (ROADMAP_v3 §116). The worked example below
is invented for this page.

## What it is good at

**It is strongest where the facts exist but are scattered**: across fields, venues and years, in
sources no single search returns. Each factual claim it makes is checked against a source the run
actually read, and the report says how well each one held.

**It is weakest where the answer is a new idea.** It will still write one, but a synthesis or a
speculation has no source to be checked against, so its score is capped below HIGH however
convincing it reads. Deciding what the findings mean for your work is judgement, and that
judgement stays yours.

## A question that works well names three things

Once a research run starts, nobody can ask you what you meant. These three things are what it
would have asked.

1. **The decision the answer will serve.** Pass 0 sees only your question and sketches what a
   complete answer should contain: the kinds of claim, the subjects, the sources, the gaps that
   are easy to miss. The completeness check (Pass 3c) and the assumption audit (Pass 4) later
   measure the draft against that sketch. A question that says what the answer is for lets the
   sketch predict what a complete answer must cover.
2. **Where the literature it should read begins and ends.** The fields, the period, the kinds of
   source, and what is out of scope. With no boundary, the draft follows the most-cited line of
   work and tends to miss neighbouring fields that study the same mechanism under other names.
   Naming those fields is the most direct way to get them read.
3. **What kind of answer would count.** A comparison with figures, a yes or no with the
   conditions it holds under, a list of methods with the evidence for each. Claims are extracted
   from the draft, so an answer of the right shape gives you claims of the right shape.

**The draft tends to follow the question's own structure.** Numbered sub-questions came back as the
draft's sections in the runs this page was written from, and `01_annotated_draft.md` keeps the
draft's order, with each claim's tier marked where it was made. So ask the parts in the order you
want to read them.

## A worked example

**Weak:**

> Tell me about green roofs and urban heat.

It names no decision, so the plan cannot tell a complete answer from a long one; no boundary, so the
draft reads whatever ranks first; and no shape, so the claims come back as a survey.

**Stronger:**

> I am advising a city council that must choose between subsidising green roofs and planting
> street trees to reduce summer heat in dense residential districts.
>
> 1. What cooling has each achieved in field measurements, at the surface and in the air at
>    pedestrian height, and under what conditions?
> 2. What does each cost to install and to maintain over twenty years, per square metre or per
>    tree?
> 3. Where do the two literatures disagree, and why?
>
> Scope: peer-reviewed field measurements and municipal reports from 2010 on, in temperate and
> Mediterranean climates. Leave out modelling-only studies unless no measurement exists. Look in
> building physics and public health as well as urban planning.
>
> A useful answer compares the two with figures and their sources, states the conditions each
> figure holds under, and says what would have to be true for the cheaper option to be the right
> one.

| part | what it does in the run |
|---|---|
| "advising a city council that must choose…" | the decision: Pass 0 plans for a choice between two options, and Pass 3c asks whether both were covered |
| the three numbered questions | become the draft's three sections, in that order |
| "Scope: … from 2010 on …" | the boundary: what to search for, and what to leave out |
| "building physics and public health" | neighbouring fields the most-cited work would not lead to |
| "A useful answer compares…" | the shape: figures with sources, and conditions, which the claims then carry |

## Before the full run: what it could not read

A run tells you which sources it could not get: paywalled papers, pages that refused it, citations
it found only as a snippet or an abstract. It asks you about them after Pass 1 and again after
Pass 3a, and you can put the files in the run's `supplied/` folder. `--scout` (or
`/research --scout`) runs the plan and the draft only, asks nothing, and ends with that list and
the command that resumes the run, so you can gather the papers at your own pace before the full
run. `--unattended` asks nothing at all, for a run left alone. README's
[What you get out](../README.md#what-you-get-out) covers `supplied/` and `wanted_sources.json`.

## Choosing a model

**This project names no model as suited to it.** It lists only what it has measured, and which
model suits depends on your provider and your questions. What it can show you is how each setup
has done in your own runs:

```bash
venastine --model-table        # or, in the TUI: /research --models
```

Each row is the setup a run started with: the main model and its effort, plus the critic when it
is a different model, and the Pass 1 ensemble when there is one. Every figure is for the whole run:
how many completed, where the others stopped, how many JSON corrections a run needed, and the tokens
a run used, as the provider reported them. Nothing is sent and nothing is written. A run resumed on
a different setup is left out, because its totals cannot be split between the two, and so is a run
saved before runs recorded their settings. The line under the table says how many of each.

What the passes ask of a model, so you know what the figures are measuring:

- **Pass 1 uses tools.** It searches, fetches pages and reads through long sources. A model that
  does not call tools well writes a draft from memory, and a claim recalled from memory is the kind
  the grounding pass cannot check. `read_whole_sources: true` in `config.yaml` tells it to read each
  source it relies on to its end, and never to cite from memory, and asks it once, when its draft is
  written, for what it opened and did not finish. It costs more, and it is off as shipped, because
  nobody has yet graded what it buys.
- **Eight passes answer in JSON** (0, 2, 3a, 3b, 3c, 4, 6a and 6b). An answer that does not parse
  is sent a correction and asked again, up to `max_json_retries` times (shipped 2), and the run
  stops if the last answer fails too. That is the table's "JSON corrections" figure.
- **Pass 3a answers for every factual claim in one reply.** `max_tokens` (shipped 32,000) bounds
  that reply, and on some providers it bounds thinking and text together, so a high effort leaves
  less room for the answer. A reply cut by the ceiling is used if it still parses; otherwise the run
  stops and names the setting, and resuming asks for the whole answer once. A question with many
  parts makes many claims.
- **A different model can check the first.** `critic_model` in `config.yaml`, or `/critic` in the
  TUI, runs Passes 3a, 3b and 6b on another model, so the answer is not checked by the model that
  wrote it.

## Effort

Effort asks a reasoning model how long to think. The level comes from `--effort`, else `effort` in
`settings.json`, else `default_effort` in `config.yaml` (shipped `high`); in the TUI, `/effort` sets
it. It rides every pass and every correction.

**`auto` sends no level**, so the provider's own default runs, and the harness never learns what
that was. Each run records the level it sent: `--research-settings <run-id>` (or
`/research --settings <run-id>`) prints it, and the model table shows `auto` as "auto (no level
sent)". When a provider refuses a level, the run records that too, and the table counts the runs it
happened in.

## Context window

The harness learns a model's input window from the provider where it can, from your own answer to
`/window`, or from `model_context_windows` in `config.yaml`, and it condenses a pass's context
before the window fills. A source is fetched once per run and held whole (up to 200,000
characters); later reads of it, by any pass, come from the run's copy. A larger window means a pass
condenses less often; it does not change what the run reads.

## Setup: the shell, and what the host fallback does

A research run reads the web and the files you supply. It does not need the shell tools, which ship
off (`tool_permissions.shell: false`). If you turn them on, the commands the agent runs go in a
container, from Docker or Podman, with networking off unless the command is one that needs it
(`network_allowed_commands`) or the call declares that it does.

**Host commands run directly on this machine, as you, with full file and network access.**
The agent can request them with `allow_host_backend: true` in `config.yaml`. Adding
`allow_insecure_sandbox_fallback: true` also permits fallback when the backend is omitted
and no container runtime answers. With `auto_approve_host_commands: true`, ordinary host
commands run without asking even under `always`. See [SECURITY.md](SECURITY.md) for the risk of that pair.
