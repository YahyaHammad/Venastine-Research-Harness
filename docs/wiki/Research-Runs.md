# Research Runs

Research mode answers one question with a ten-pass pipeline: it writes an answer, breaks it into claims, checks each claim against sources, critiques it, looks for what the answer assumed or left out, scores every claim by a fixed formula, and revises only the claims that came back flagged. This page covers running one, reading what it produces, what it does about sources it cannot read, picking up one that stopped, and comparing runs.

## Running one

```bash
venastine --mode research "does the claim about X hold up?"
```

In the TUI, type `/research <query>`. A run takes minutes. Flags go before the query, in either shell:

| Flag | Effect |
|---|---|
| `--attended` | Ask about every gated tool call as it happens. An unanswered prompt denies that one call after 600 seconds and the run continues |
| `--unattended` | Ask nothing, for a run you leave alone: tools that need approval stay hidden, the review's findings are recorded and none applied, and the questions about [sources it could not read](#sources-it-could-not-read) are skipped. Refused with `--attended` |
| `--grant`, `--grant-tools <names>` | Pre-approve chosen tools for this run only. See [Tool Permissions](Tool-Permissions#pre-granting-tools-for-an-unattended-research-run) |
| `--review`, `--no-review` | Turn the [review](#having-it-review-itself) at the end on or off for this run |
| `--scout` | Run Pass 0 and Pass 1 only, and stop on the list of sources the draft could not read. See [Scouting first](#scouting-first). Refused with `--resume` |

In the TUI the flags are written `/research --attended --grant=a,b <query>`. Without flags, `research.approval_mode`, `research.subagent_review` and `research.unattended` in `settings.json` apply, and an explicit `--attended` outranks a saved `research.unattended`. A run has no one at the keyboard for minutes at a time, so tools that need approval are hidden from it unless you attend it or grant them. `remember` and `spawn_subagent` can never be granted.

**How you ask matters.** [ASKING.md](https://github.com/YahyaHammad/Venastine-Research-Harness/blob/main/docs/ASKING.md) says what the harness is good at and what it is not, the three things a question that works well names (the decision the answer will serve, where the literature it should read begins and ends, and what kind of answer would count), a worked example, and how to choose a model, effort and context window. In the TUI, `/research --help` (or `-h`) prints it in brief and starts no run.

## The passes

Each pass runs in a fresh conversation and hands the next one a distilled result, never its raw history, so a later pass cannot be talked into agreeing with an earlier one by reading how it argued.

| Pass | What it does |
|---|---|
| 0, Plan | Works out what needs establishing |
| 1, Generate | Writes the first full answer |
| 2, Extract | Breaks the answer into claims that can each be checked |
| 3a, Ground | Checks each factual claim against real sources |
| 3b, Critique | Attacks each factual claim on its merits |
| 3c, Completeness | Finds what the answer never addressed |
| 4, Assumptions | Finds what the answer takes for granted without saying |
| 5, Tier | Scores and tiers every claim. **Code, no model** |
| 6a and 6b, Revise and re-validate | Rewrites only the flagged claims, then checks them again, at most twice |
| 6c, Annotate | Attaches each claim's tier label. **Code, no model** |
| Final, Synthesise | Writes the report from the tiered claims |

Six stages make no model call at all, including the scoring. The step that decides how confident to be is a formula you can read, not the model's opinion of its own work.

After Pass 1, and again after Pass 3a, a run that could not read some of its sources stops once to ask you about them, when there is someone to ask. See [Sources it could not read](#sources-it-could-not-read).

A pass whose answer is the wrong shape is sent back with the problem named, up to `research_format_retries` times (2), and if it is still wrong the run stops, saying which pass and which field. An empty answer from Pass 1 or the final synthesis is asked for again the same way.

**The claim passes ask about claims in batches.** Passes 3a, 3b, 4, 6a and 6b ask about up to `research_claims_per_call` claims in one call (20), grouped by the first thing each claim names, and the run saves its place after each batch, so a resume asks only for the claims left. A batch the output ceiling cuts is asked again as two halves, once. Any other JSON answer the ceiling cut off fails at once, saying to raise `max_output_tokens` in `config.yaml` (32,000), rather than asking twice more for the same answer at the same size. **A number with no finite value earns nothing**: a source scored `NaN` or `Infinity` counts as unusable, and a critic's severity written that way is asked for again.

## Tiers and scores

| Tier | Meaning |
|---|---|
| **HIGH** | score at least 0.8 |
| **MEDIUM** | score at least 0.55 |
| **LOW** | score at least 0.3 |
| **UNVERIFIED** | below 0.3, or any factual claim that could not be grounded, whatever its score |
| **UNVERIFIED_COVERAGE** | not a claim: something the answer never addressed |

For a factual claim the score is `0.5 × grounding + 0.35 × (1 − critic severity) − 0.15 per assumption flag`. A claim that is opinion, projection or definition has nothing to ground against, so it is capped at 0.65 and never reaches HIGH.

**A grounding is worth what its sources are worth.** Each source's authority comes from its domain, from government and university registries at the top down to social media and content farms, and the model may move that by at most 0.15 with a stated reason. Its relevance to the claim is the model's estimate, or a measured similarity when you set an [embedder](#different-models-checking-each-other). A claim whose only support is a weak source lands LOW and goes back for revision.

**The quote is checked against the page.** The words the model says it relied on are looked for in everything the run fetched, all of every page and not only the parts the model read. `quote_verified: false` means the run holds the whole page and the words are not in it, which is a fabricated citation; `null` means there was nothing whole to check against, such as a search snippet, an abstract or the unread end of a very long document.

**A run reads a page once.** A later pass that opens a page the run already fetched reads the run's own copy, which says how old it is and that nothing was sent. The model can ask for `fresh: true` when the page may have changed; if it did, both versions are kept, and a quote from either is found.

**A run fetches the addresses it was given.** An address that appeared in your question, a search or arXiv result, a page the run fetched or a file you supplied is fetched unasked. One the model composed itself needs your approval, so in a run that is not attended it is refused, and the model is told to fetch addresses exactly as a result or a page gave them. An attended run (`--attended`, or `research.approval_mode: attended`) asks you instead. See [Tool Permissions](Tool-Permissions#web-and-research-tools).

**A claim can cite a file in your project.** The harness reads the cited file itself, whatever tool the model read it with, and checks the quote on your machine; the file's text is not written to `sources/` or sent to the embedder. A file the run wrote or changed while it ran is never evidence for anything. A file that was there before the run grounds a claim about the project itself, its code, configuration, data or plan; for a claim about the outside world (a law, a price, a study) it is context only, and the claim still needs an outside source. The claims view, the annotated draft and the claim graph say which each workspace citation is, and a project file is never on the list of sources the run asks you to supply.

Every weight and threshold can be changed under `confidence` and `source_scoring` in `settings.json`; the README's [table of them](https://github.com/YahyaHammad/Venastine-Research-Harness/blob/main/README.md#what-a-source-is-worth-and-how-close-it-actually-is) gives each default.

### Claims that ran out of rounds

A claim still flagged after two rounds of revision stops there. It keeps the tier its last check gave it, so a partly supported claim stays LOW, and its tag says the rounds ran out and what held it back most:

```text
[LOW] Did not clear after 2 rounds of revision; limited by an assumption it rests on ("rests on one preprint").
```

The report then ends with a **Where the evidence is thin** section, built in code from every LOW and UNVERIFIED claim, grouped by that reason, with a revised claim's first wording beside it.

## Watching a run

Both shells report as the run goes: pass boundaries, the tools each pass calls, the code-only stages, tiers as they land, retry rounds and warnings.

**In the TUI**, the research panel lists the passes with a running tally of tiers. A running pass says how long it has run, what it is doing now (`waiting 1m05s` for the model's first byte, `fetch_url 12s`, `last byte 2s`), how much it has written and thought, and the tokens it has spent. **Click any pass, running or finished, to read it**: a running one streams its text and reasoning into the view as they arrive. Subagents work the same way, and the five most recent finished ones stay in the agent panel marked ☑ or ☒. Escape goes back to the conversation. `/claims` or **Ctrl+L** opens every claim with its tier, grounding, assumption flags and score breakdown, during the run as well as after.

**In the CLI**, a pass that has heard nothing from the model for a minute prints `.. waiting 1m00s for the model`.

**What each pass used** is a trace line when it ends, and the run's total follows the last one, in both shells and in `trace.md`:

```text
Pass 2 used 1 call, 12s; ANTHROPIC model-a: 12,000 in (4,000 cache read), 800 out.
```

The foot of the TUI's research panel shows the run's time, calls and tokens so far, one model at a time when it used several.

## What you get out

Every run writes `output/<run_id>/` in your project:

| File | Holds |
|---|---|
| `report.md` | The final report: the synthesis, or the [annotated draft](#the-draft-with-its-checks-on-it) under `report_style: draft-first`. `report.pdf` too when the `pdf` extra is installed |
| `00_plan.md`, `01_raw_response.md` | The plan and the first answer. In ensemble mode, `01_candidate_1.md`, `01_candidate_2.md` and so on |
| `01_annotated_draft.md` | The first answer with each claim's id and tier marked where it was made, and an entry for each claim after it |
| `claim_graph.html` | [What each claim rests on](#what-each-claim-rests-on), drawn with the sources beneath it |
| `02_claims.json` to `06_revisions.json` | Each pass's own output: claims, grounding, critique, completeness, assumptions, scores, revisions |
| `07_review.json` | The review's findings, when one ran |
| `report_synthesis.md` | The synthesis, under `report_style: draft-first` only |
| `lineage.json` | What the field cites beyond the run's papers, when `scholar_lookup` is on. See [Different models checking each other](#different-models-checking-each-other) |
| `wanted_sources.json` | The sources the run could not read, and the questions it asked about them, when there are any |
| `supplied/` | Where you put the files the run could not fetch. See [Putting files in supplied/](#putting-files-in-supplied) |
| `trace.md` | What happened, in order, with what each pass used |
| `granted_calls.json` | Every call a grant approved |
| `run_settings.json` | The settings the run started with and each resume's, refreshed when an attempt ends, failed ones included |
| `pass_threads.json` | The id of each pass's conversation, which `--thread` can open |
| `sources/` | What each cited page actually served, so a score can be checked after the fact |
| `confidence_chart.svg` | The tiers as a chart |

Set `persist_source_text: false` in `config.yaml` to keep the index of sources and drop their text. `report.pdf` is drawn without fetching anything the report names.

**A run folder is more than its report.** `sources/` holds the text of every page the run retrieved, and `supplied/` the files you gave it, whole. Being allowed to fetch a page, and sending it to a model provider, does not make it yours to redistribute, so leave both folders out of anything you publish (or set `persist_source_text: false` before the run) unless you hold the rights. The report may quote the pages it fetched, which stay subject to their sites' terms, so quote, paraphrase and cite rather than republishing long passages. How `fetch_url` keeps to a site's `robots.txt` is under [Tool Permissions](Tool-Permissions#web-and-research-tools).

### The draft with its checks on it

`01_annotated_draft.md` is the draft Pass 1 wrote, with each claim marked at the end of the sentence that made it: its id and its tier. After the draft comes an entry for every claim, in the order the draft made them: its score, what held it back, the rounds it took, what the critic found, what it rests on, the claims it uses as premises and the lowest tier beneath them, and its sources. It is written in code, with no model call, and the synthesis in `report.md` opens with a link to it. Part of one, from a made-up run:

```markdown
Sleep-deprived foragers signal the direction of food less precisely in their waggle dances. `c002 LOW` So a colony short of sleep finds food more slowly. `c003 MEDIUM`

---

## The claims, in the order they were made

- **c001 HIGH** (score 0.81, factual): "Foragers rest mostly at night."
    - grounding: grounded
    - sources: <https://example.org/bee-rest>
- **c002 LOW** (score 0.38, factual): "Sleep-deprived foragers dance less precisely."
    - limited by: sources that only partly support it
    - grounding: partial
    - rests on: "one laboratory colony stands for all foragers"
    - sources: <https://journal.example/articles/bee-sleep-2010> (not read: refused access (HTTP 403))
- **c003 MEDIUM** (score 0.62, factual): "A colony short of sleep finds food more slowly."
    - grounding: grounded
    - premises: c002 LOW
    - premise floor: LOW at c002; this claim is MEDIUM, above it
    - sources: <https://example.org/colony-foraging>
```

A claim whose wording cannot be found in the draft is listed at the end, under a count, rather than left out. In ensemble mode each candidate's draft is marked under its own heading. `01_raw_response.md` is the same draft without the marks.

**To read the draft as the report**, set `report_style: draft-first` in `config.yaml`, or type `/config report_style draft-first` in the TUI. The annotated draft is then `report.md`, what both shells show when a run ends and what `/copy report` copies, and the synthesis is kept as `report_synthesis.md`.

### What each claim rests on

Pass 2 records, for each claim, the other claims it uses as premises. `claim_graph.html` draws them: the sources in the first column, each claim to the right of the claims it rests on, coloured by tier, and a source the run cited and could not read drawn dashed, with why. Click a claim to light everything beneath it and, fainter, what rests on it.

**A claim tiered above the weakest claim anywhere beneath it is marked**, naming that claim, as `c003` is in the example above. `/claims` and the annotated draft say the same, and `02_claims.json` carries it as `premise_floor` and `rests_on_weaker`. It is shown, never scored: no tier is lowered for it, because the links are a model's reading of the draft, and when they were measured about one in five on a conclusion was wrong. `recheck_conclusions` has such a conclusion revised once more; see [Settings that wait for evidence](#settings-that-wait-for-evidence). Claims that rest on each other in a circle are named, and no floor is taken through them.

The page is drawn by code, with no model call. It opens offline, fetches nothing, and is dark unless you switch it to light. `report.md` and the annotated draft link to it.

## Sources it could not read

**Every run records what it could not read.** Each address a fetch never obtained, and each source a claim cites that the run never read in full (a failed fetch, a search snippet, an abstract, or nothing), goes into `wanted_sources.json`, with why in a few words, the passes that tried it and the claims that cite it. The ones claims cite are in the report too, after "Where the evidence is thin":

```markdown
## Sources it could not read

Claims in this report cite these sources, and the run could not read them in full.

- <https://journal.example/articles/bee-sleep-2010>: refused access (HTTP 403). Cited by c002.

1 other source the run could not read, which no claim cites, is listed in `wanted_sources.json`.
```

The annotated draft marks such a source "(not read: …)" where a claim cites it, and the trace ends with a line counting them. None of this changes a score.

### The run asks you

**After Pass 1, and again after Pass 3a, the run asks about them**, once at each point, and only when it has something to list. After Pass 1 it lists every source not obtained so far; after Pass 3a, only the ones claims cite. The list is grouped by host, the largest group first, with the addresses that answered 404 last, because a model can make an address up:

```text
The run could not read 2 sources
The first draft was written without these sources. Pass 1 can write it again with what you supply.

journal.example (1)
  https://journal.example/articles/bee-sleep-2010 -- refused access (HTTP 403); cited by c002
Not found: the address may be wrong (1)
  https://example.net/papers/made-up-2019

To supply one, save it (PDF, HTML or text) in:
  output/<run_id>/supplied
A file named after the address's last part, or holding its DOI or arXiv id, is matched to that address; any other is read as it is.
Then choose the first answer below.
```

There are three answers, and you can type your own:

| Answer | What the run does |
|---|---|
| I've put them in the run's supplied/ folder | Reads the folder. See [Putting files in supplied/](#putting-files-in-supplied) |
| I've connected access (a VPN, a proxy): try them again | Fetches every listed source again, `wanted_sources_retry_parallel` (4) at a time |
| Proceed without those sources | Goes on without them, as a run that cannot ask does |
| Anything you type | Passes it to the next attempt as a note |

The folder is read on every answer except proceed, so a file you saved before typing a note is read as well.

**An answer that brings something new is used straight away.** After Pass 1 the draft is written again with it. After Pass 3a only the claims that cite those sources are grounded again. An answer that brings nothing new lets the run go on.

In the TUI the question is a dialog: pick an answer, or type in the box and press **Answer**. Escape means proceed. In the CLI, type a number, or your own answer; a blank line means proceed. The question waits until you answer. Set `wanted_sources_wait_s` in `config.yaml` to give it a limit in seconds, after which the run proceeds; `0`, as shipped, is no limit. A resumed run never asks a question it has already asked.

**With nobody to ask, it asks nothing.** A piped run, or one launched `--unattended`, goes on without the sources, and `wanted_sources.json` records what it would have asked.

### Putting files in `supplied/`

The folder is `output/<run_id>/supplied/`, made as the run starts when it can ask you or is a scout, and the question names it. Save the sources you can get there as PDF, HTML or text files (Markdown, LaTeX, BibTeX, CSV, JSON and XML count as text), then answer.

**The harness reads the folder itself**, when you answer, and a file it has already read is read again only if it changed. A PDF's text is taken out in a separate process that can be stopped, as `fetch_url` does with a PDF it downloads. Nothing in a file is opened as a link, anything shaped like a key is redacted, and up to 200,000 characters of each file and 50 files are kept. A file it cannot read, such as a PDF with no text layer, is skipped, and `wanted_sources.json` says why.

**A pass reads them with `read_source`**, a page at a time. It reads only the files the harness read for this run and opens nothing else, and it is offered only to a run that has some.

**A file is matched to the address it stands for, by identifiers.** Name it after the address's last part, as `s41586-023-06291-2.pdf` for `https://www.nature.com/articles/s41586-023-06291-2`, or leave its name alone when its name or its first page carries the address's DOI or arXiv id. A browser's second download, `name (1).pdf`, counts as `name.pdf`. A last part such as `pdf`, `full` or `abstract` is passed over, and one shorter than six characters is not used.

- **A matched file is held under that address too**, so a claim citing the address is checked against your copy.
- **A file that matches two addresses, or one of two files that match the same address, is matched to neither**, because a wrong match would check a claim against the wrong paper.
- **A file that matches nothing is still read**, and cited by its name, as `supplied/<name>`.

## Scouting first

To learn what a run cannot read before it spends the rest of its passes, start it as a scout:

```bash
venastine --mode research --scout "does the claim about X hold up?"
```

In the TUI, `/research --scout <query>`. A scout runs Pass 0 and Pass 1, asks nothing, and ends `scouted`. Its report is what the draft could not read, where to put the files, and the command that goes on:

```markdown
# What the first draft could not read

This run was a scout: it stopped after Pass 1, and its draft is in the run's folder beside this report.

It could not read 2 sources.

**journal.example** (1)

- <https://journal.example/articles/bee-sleep-2010>: refused access (HTTP 403)

**Not found: the address may be wrong** (1)

- <https://example.net/papers/made-up-2019>

To go on, save what you can get (PDF, HTML or text) in:

    output/1a2b3c4d-.../supplied

A file named after the address's last part, or holding its DOI or arXiv id, is matched to that address; any other is read as it is.

Then resume the run: `venastine --resume 1a2b3c4d`, or `/research --resume 1a2b3c4d` in the TUI. Pass 1 is written again with what you supplied, and the rest of the run follows.
```

Gather what you can at your own pace, put it in the folder, and resume the run. The resume asks the after-Pass-1 question with what you put there, writes the draft again if the answer brought something, and runs the rest. A resume with nobody to ask, piped or `--unattended`, takes the folder's files as its answer.

A scout writes the plan, the draft, `wanted_sources.json`, `pass_threads.json`, `trace.md` and its report, and no claim files. The finished run's report replaces the scout's.

## Different models checking each other

A model checking its own output brings its own blind spots to the inspection, so a run can spread the work across models. [Models and Providers](Models-and-Providers#different-models-for-different-jobs) says how to set each.

- **A critic model** (`/critic`, or `critic_model` in `config.yaml`) runs the grounding, critique and re-validation passes (3a, 3b and 6b) on a different model from the one that wrote the answer.
- **A second model** (`/fallback`, or `fallback_model` in `config.yaml`) takes over a pass whose provider stopped its reply for its content. The report names the pass. [Models and Providers](Models-and-Providers#when-a-provider-stops-a-reply) has the details.
- **An ensemble** (`ensemble_models` in `config.yaml`, with `ensemble_mode` on) writes Pass 1 once per listed model and pools the claims. Fewer than two different models is refused. A factual claim no more than half the candidates made is marked contested and goes through revision to be checked.
- **An embedder** (`/embedder`) measures how closely each source matches its claim. Without one, the grounding model estimates it, and every run says so in its first trace line.
- **Scholarly lookup** (`scholar_lookup: true` in `config.yaml`) scores a cited arXiv or DOI paper on its venue, its citations within its own field and year, and its authors, using OpenAlex. It is off by default, because it is the one network call the harness makes outside its tools. Without a key it runs on OpenAlex's small daily budget (measured at $0.10 a day, about a thousand counting queries; each paper takes a few), and a free OpenAlex key in `OPENALEX_API_KEY`, in the environment or `.env`, raises that to $1. The key is sent only to OpenAlex, as a header and never in a URL. A DOI OpenAlex does not index is asked once and the lookup carries on, a rate limit is waited out as the server says, and once the day's budget is spent the run stops looking papers up and its trace says when it resets, at 00:00 UTC. Papers not looked up keep their domain's score.
- **What the field cites beyond these sources.** While `scholar_lookup` is on, a Lineage stage after Pass 1 takes the papers the run read or cited, and any the question names, asks OpenAlex for each one's references and its 20 best citing works, and lists the works those citing works cite most that none of the run's papers do: often a field's landmark, or a neighbouring field's. They are in `lineage.json` and the report's last section. Nothing is scored from it, because a citation count says what to read, not what to believe, and no pass reads it unless you turn on `completeness_lineage`, [below](#settings-that-wait-for-evidence). `lineage_max_seeds`, `lineage_citers_per_seed`, `lineage_field_works` and `lineage_field_min_citers` in `config.yaml` set its reach.
- **Whether these sources are one literature.** The same stage groups the run's papers by how much the citations around them overlap. One group means every source came from one connected body of work, so a parallel line it never cites would not show. Several means separate literatures on the question, or a paper that is not about it, and the report lists each group and the works between them. When a group holds together only through one work, the report names that work. `lineage_group_min_share` and `lineage_group_min_works` are measured values, not preferences: outside the range `config.yaml` gives, the groups stop being reliable.
- **Lines of work around these sources.** The report also lists groups of works around the run's papers that cite the same literature, each named by its OpenAlex topic and shown by the three works it cites most, and says which ones the run read nothing in. It makes no extra request. A run that read other papers would see other lines, so treat it as what to read next, not a map of the field. `lineage_nearby_groups` is how many it lists (12), and 0 turns it off.

## Settings that wait for evidence

Six settings in `config.yaml` change how a run works. Each ships off, because no graded study has shown the answers are better for it. Turn one on with `/config <key> true`, or [run a study](Studies#trial-arms) with its arm to see what it does on your own questions.

| Setting | On, it means | What it costs |
|---|---|---|
| `plan_wider_queries` | The plan also writes three to six searches in the words other fields use for the same problem, and the draft is told to try them | Those searches, and what they lead Pass 1 to read |
| `read_whole_sources` | The draft is told to read the whole of each source it relies on, and to search for a citation rather than write one from memory. Once written, it is asked once for the documents it opened and did not finish, and written again from what that reads | More reading in Pass 1, and one more draft |
| `read_pages_together` | The passes that read sources (1, 3a and 6b) are told to ask for all the pages they need of a long document in one reply | Fewer replies, but often more pages, so a run is not sure to cost less |
| `recheck_conclusions` | After the usual revisions, a conclusion that rests on a LOW or UNVERIFIED claim is revised once more, told which. Its tier is not lowered for the premise | One more revision round, in a run that has such a conclusion |
| `synthesis_outline` | The model writing the synthesis is given the draft's headings, with the claims made under each, and told to follow them | Next to nothing |
| `completeness_lineage` | Pass 3c is given the run's citation lineage and asked what is missing from it. It does nothing while `scholar_lookup` is off | No extra OpenAlex request |

## Having it review itself

```bash
venastine --mode research --review "some query"
```

A reviewer agent reads the finished run and proposes corrections, and **each one is offered to you on its own**: accept, reject, refine, or reject everything. There is deliberately no "accept all". With nothing to ask you, as in a piped run or one launched `--unattended`, the review still records its findings but applies none.

## Picking up a run that stopped

A run that fails, or that you quit, keeps every pass it finished, and its last line says how to pick it up. So does a scout:

```bash
venastine --resume 1a2b3c4d        # the run's id, or its first eight characters
venastine --resume                 # list the runs that can be resumed
```

In the TUI, `/research --resume <id>`, or bare `/research --resume` for a picker. Both list the failed, abandoned and scouted runs.

- **Completed passes are not run again.** The pass that stopped carries on in its own conversation with its research kept: an answer it had already written is checked first, with no model call, and a request it stopped on is sent again.
- **Fetched pages are read back** from the stored tool results, so sources are scored as they would have been. The files you supplied are read again from the folder; one that changed or went missing since the run read it is named in the trace and left out.
- **It runs on the session's current model**, and takes `--attended` or `--unattended`, `--review` and `--grant` again, because a grant is never stored.

In the CLI, **Ctrl+C** stops a run. In the TUI, Escape stops a chat turn but not a research run; quitting the TUI ends it, and it can be resumed.

## Comparing runs and checking the scoring

Each run records the settings it started with, and each resume's, in the database: the models, the effort, the connected MCP tools and whether they ask, and any effort or output ceiling a provider made it change. Every command below reads runs stored on your machine.

| CLI | TUI | What it shows |
|---|---|---|
| `--research-settings <run-id>` | `/research --settings <run-id>` | The settings a run recorded |
| `--compare-runs <id> <id> [...]` | `/research --compare <id> <id> [...]` | How far completed runs of the same question, on matching settings, agree: claim overlap, tier agreement among matched claims, and the claims fewer than half of them found |
| `--sweep-constants [run-id ...]` | `/research --sweep [run-id ...]` | How much the tiers depend on Pass 5's hand-set constants: each one moved alone by ±0.05, ±0.10 and ±0.15, the claims re-scored with Pass 5's own formula, and the tiers that change counted |
| `--model-table` | `/research --models` | How each research setup (model, effort, critic, ensemble) has done in your runs: how many completed, where the others stopped, the JSON corrections they needed and the tokens they used |
| `--study <step> <case-file>` | `/research --study <step> <case-file>` | A study: see [Studies](Studies) |

**Comparing matches claims by meaning**, so it sends their text, redacted and with URL queries removed, to your embedder. When the runs recorded a different embedder, or none, both shells ask first, and a non-interactive CLI comparison needs `--allow-embedding`. `--min-similarity` changes the 0.85 cutoff, and `--same-config` compares runs whose settings history is incomplete when you know they used the same settings. The sweep and the model table send nothing anywhere. The project ships no table of models of its own, so none is recommended from anecdote.

**A study** runs your own questions through the pipeline and through one agent matched to what the pipeline spent, then has the answers graded blind. [Studies](Studies) walks through one.

## What a run costs

There is no default spend ceiling. `max_token_budget` in `settings.json` caps each pass, not the whole run, so ten passes can bill up to ten times that figure. `/usage --run <id>` shows a stored run's figures pass by pass, and bare `/usage --run` lists the runs. See [Usage and Limits](Usage-and-Limits).

*Checked against release {release} (commit `{commit}`). The README's [How the research pipeline works](https://github.com/YahyaHammad/Venastine-Research-Harness/blob/main/README.md#how-the-research-pipeline-works) section is the reference.*
