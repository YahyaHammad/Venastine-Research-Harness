# Running a study

Is the research pipeline better than one agent given the same tools and the
same budget? A study answers that for your own questions. You write a case
file. The harness runs each case under the pipeline and under an agent
baseline matched to what the pipeline spent. It then makes a packet a
grader can be sent, with which answer came from where hidden, reads the
grades back, and reports them by arm.

| `--study` action | what it does |
|---|---|
| `run <case-file>` | runs every cell not yet complete |
| `status <case-file>` | says what has run and what has not |
| `packet <case-file>` | writes the next grading packet |
| `grades <case-file> <grades.csv>` | reads a filled-in grades file back |
| `results <case-file>` | reports the grades and the spend by arm |

In the TUI each is `/research --study <action> ...`. `run` makes model
calls; the other four read and write the study's own record and send
nothing.

This is ROADMAP_v3 §115's third instrument (ME3). It covers the case file,
the runner, the agent baselines, the arms that remove one pass at a time
(ME5-ME9), the arms that add one proposed change (ME10-ME14), and blind
grading. Not built yet: a model that grades.

## The case file

A YAML file you keep, anywhere outside the harness's folder.
[study-example.yaml](study-example.yaml) is an invented example to copy.

```yaml
name: my-study               # optional; the file's name otherwise
arms: [pipeline, agent]      # optional; these two otherwise
cases:
  - id: roofs-vs-trees       # letters, digits, '.', '_' and '-'
    question: Do green roofs cool a street more than street trees do?
    criteria: Separates roof-level from street-level effects.
  - id: glacier-retreat
    question: What sets the retreat rate of a marine-terminating glacier?
    held_out: true
```

- **`question`** is asked exactly as written. A question changed after its
  cells ran is refused: give the new question an id of its own.
- **`criteria`** is what a referee would look for. It goes to the grader
  in the packet, and to nothing that answers.
- **`held_out: true`** puts a case in the held-out half (below).
- An unknown key is refused by name rather than ignored.

### Arms

| arm | what answers |
|---|---|
| `pipeline` | the research pipeline, as a research run |
| `agent` | one agent loop with the same model, effort and research tools, capped at the tokens that case's pipeline run spent |
| `agent-pushed` | the same agent, asked after each answer to check and improve it, while another round fits in the budget |

`agent-pushed` is off unless `arms` names it. The agent arms need
`pipeline`, because their budget is what its run spent.

#### Knock-out arms: the pipeline without one pass

Each of these is a research run with one model pass removed, to see
whether a grader can tell the difference. Each is off unless `arms` names
it, and each needs `pipeline`.

| arm | the pipeline without |
|---|---|
| `without-plan` | Pass 0, the preliminary plan |
| `without-grounding` | Pass 3a, which researches each factual claim and checks it against sources |
| `without-critique` | Pass 3b, which checks the factual claims for contradictions and fallacies |
| `without-completeness` | Pass 3c, which looks for what the answer leaves out |
| `without-assumptions` | Pass 4, the assumption audit |
| `without-revision` | the revision loop, Passes 6a and 6b: a flagged claim keeps the tier Pass 5 gave it |
| `without-synthesis` | the final synthesis: the report is the annotated draft |

Pass 1, the draft, and Pass 2, which takes the claims from it, are not
arms: everything after them reads what they wrote.

```yaml
arms: [pipeline, without-grounding, without-revision]
```

#### Trial arms: the pipeline with one proposed change

Each of these is a research run with one change added that the project has
proposed and does not ship on, to see whether a grader can tell the
difference. No other run has any of them, unless you turn on the setting
that gives every run the same change (below). Each is off unless `arms` names it,
and each needs `pipeline`, which is the arm to read it against.

| arm | what it adds | to |
|---|---|---|
| `with-wider-queries` | the plan also writes three to six searches in the words another field would use, and the draft is told to try them | Passes 0 and 1 |
| `with-whole-sources` | the draft is told to read whole sources, asking for a long document's pages together, and to search for a citation rather than recall it; once written, it is asked once for the documents it did not finish, and written again | Pass 1 |
| `with-pages-at-once` | the passes that read sources are told to ask for a long document's pages in one reply, not one page a reply | Passes 1, 3a and 6b |
| `with-lineage` | the completeness pass is given the run's citation lineage and asked what is missing from it | Pass 3c |
| `with-rechecked-conclusions` | once the revisions are over, a conclusion that rests on a claim left `LOW` or `UNVERIFIED` is revised and checked once more, told which | a round of Passes 6a and 6b |
| `with-outline` | the final synthesis is given the draft's headings, with the claims made under each | Final synthesis |

`with-lineage` needs `scholar_lookup: true` in `config.yaml`, because a run
builds its lineage only while that is on.

Each arm has a setting in `config.yaml` that gives every run what the arm
tries, each off as shipped:

| arm | setting | its words, in `prompts/` |
|---|---|---|
| `with-wider-queries` | `plan_wider_queries` | `preliminary_plan_wider_queries.md`, `initial_generation_wider_queries.md` |
| `with-whole-sources` | `read_whole_sources` | `initial_generation_whole_sources.md`, and `initial_generation_unread_pages.md` for what is asked after the draft |
| `with-pages-at-once` | `read_pages_together` | `reading_pages_together.md` |
| `with-lineage` | `completeness_lineage` | `completeness_lineage.md` |
| `with-rechecked-conclusions` | `recheck_conclusions` | `revise_weak_premises.md` |
| `with-outline` | `synthesis_outline` | `final_synthesis_outline.md` |

Leave an arm's setting off for a study that names it: with it on, the
pipeline run beside the arm would be the same run, so the study is refused
before anything runs. A case whose pipeline run already had the change, for
all of a pass or some of it, is graded without that arm.

`with-whole-sources` tells the draft to ask for a document's pages together, as
`with-pages-at-once` tells three passes to. A study that names both cannot say
which of the two an improved draft comes from.

```yaml
arms: [pipeline, with-pages-at-once, with-outline]
```

### The rubric

Leave `rubric` out for these four questions:

| id | question | answers |
|---|---|---|
| `correct` | Is the answer correct? | 0 wrong, 1 partly correct, 2 correct |
| `overreach` | Does it claim more than its evidence supports? | no, yes |
| `missed_literature` | Does it miss literature an expert would expect it to use? | no, yes |
| `would_cite` | Would you cite it, or rely on it in your own work? | no, yes |

Or give your own: each question an `id`, a `question` and a `scale`, the
answers a grader may give as a list or as a mapping from each answer to
what it means. Quote `"yes"` and `"no"`: unquoted, YAML reads them as true
and false. A scale of numbers gets a mean in the results.

## Running it

```
venastine --study run my-cases.yaml
```

In the TUI, `/research --study run my-cases.yaml`. Put a path with a space
in it in double quotes.

Every cell not yet complete runs, case by case and each case's pipeline
first, printed as a research run prints. The study's record is a folder
beside the case file, `my-cases.study/`. Stop it whenever you like: the
same command goes on from where it stopped.

- **A `pipeline` cell is an ordinary research run**, stored with the rest,
  its files written, comparable with `--compare-runs`. It runs unattended,
  with nothing granted and no review, so every case runs the same way
  whoever is watching. One that failed or was stopped is resumed, not
  started again.
  Its answer, for grading, is the run's final report, whatever
  `report_style` shows you: the annotated draft marks every claim, which
  no grader could miss.
- **An `agent` cell** uses the main provider, model and effort its case's
  pipeline run recorded, whatever the session is set to now. Its budget is
  the input and output tokens that run's calls reported, and its own spend
  is counted the same way. The cap is checked after each call, so a cell
  can end one call past it. It stops when the model answers. An agent cell
  stopped part way runs again from the start.
- **An `agent-pushed` cell** sends one fixed follow-up
  (`prompts/agent_baseline_push.md`) after each answer. It stops when the
  next round would not fit in what is left, when a round comes back
  unchanged, when a round does not finish (the answer before it is kept),
  or after 10 rounds.
- An agent cell is skipped, with the reason, when its pipeline run has not
  finished, recorded no token counts, or ran on more than one main model.
- **A knock-out cell** is a research run too, stored, written and resumed
  as a `pipeline` cell is, on the main provider, model and effort its
  case's pipeline run recorded. It **branches from that run**: a
  `pipeline` cell keeps a save point in `my-cases.study/points/` at each
  stage boundary an arm can start from, and the knock-out run starts from
  the last one before its pass, so the draft and the claims are the
  pipeline run's own and only what comes after runs again. Without a point
  -- `without-plan`, whose pass is the first, or a pipeline run from before
  this -- it is a fresh run. The line it starts with says which.
- **Every pass after the removed one is told.** Its input ends with a
  line such as "This run was made without Pass 3a, grounding: ...". So a
  knock-out arm measures the pass and the telling together, and a model
  that was told may say so in its report (see blinding, below).
- **A trial cell** runs by the same rules: on its pipeline run's setup,
  branched from that run's last save point before the first pass it
  changes, resumed when stopped. `with-wider-queries` changes the first
  pass, so it is always a fresh run.
- **No pass is told it is on trial**, unlike a knock-out: only the passes in
  the table are given anything, and what they are given is what they would
  be given if the change shipped.
- `with-lineage` has nothing to add where the pipeline run has no citation
  lineage: OpenAlex may have no record of a paper that run read or cited.
  Its cell is then **not applicable**. No run is made, and the case is
  graded without it. A study that names this arm while `scholar_lookup` is
  off is refused before anything runs, unless every pipeline cell has
  already started.
- `with-rechecked-conclusions` starts where its pipeline run's revisions
  ended, so the round it adds and the synthesis after it are all it runs.
  Where no conclusion of that run rests on a claim it left `LOW` or
  `UNVERIFIED`, its cell is not applicable too.
- A knock-out or trial cell is skipped, with the reason, when its pipeline
  run has not finished, is gone from the run store, or ran on more than one
  main model.

The agent baseline's prompt is `prompts/agent_baseline.md`. Each cell
records a digest of the prompts it ran with.

`venastine --study status my-cases.yaml` says what has run.

## Grading

```
venastine --study packet my-cases.yaml
```

This writes `my-cases.study/packet-1/`. Send the grader that folder and
nothing else in the study's folder: the key from each answer's code to its
arm stays in `state.json`.

- One folder per question, one file per answer, named by a random code.
  The order within a question is shuffled, and codes are new in every
  packet.
- `README.md` holds the rubric and each question with its criteria.
- `grades.csv` has a row per answer for the grader to fill in. A cell left
  empty is not graded; `note` is free text.
- A case goes in a packet whole, every arm at once, once every arm has
  run. A case whose answers have all been graded is not sent again. An arm
  that does not apply to a case is not waited for.

**Blinding is partial.** The packet removes what the harness adds to a
pipeline report: the "Where the evidence is thin" and "Sources it could
not read" sections, the lineage's sections when `scholar_lookup` was on,
and confidence tags written as `[HIGH]`. From a
`without-synthesis` report it removes what the annotated draft adds -- the
claim marks, the list of claims and the heading -- leaving the draft Pass 1
wrote. It removes the line a knock-out run's passes were told wherever a
model copied it word for word. Confidence a model wrote into its own
prose stays, a model that put the told line in its own words gives its
arm away, and an answer's shape can too. The same removal runs on every
arm's answers.

When the grades come back:

```
venastine --study grades my-cases.yaml grades.csv
```

A value off its question's scale, a code no packet has, or a row whose
case is not its code's refuses the whole file, naming the row. Grades read
again for an answer replace the earlier ones.

## Results

```
venastine --study results my-cases.yaml
```

By arm: cells run and graded, each rubric question's answers counted (and
a mean for a numeric scale), the tokens a cell spent, for the agent arms
the share of the matched budget spent and how each ended, and for a
knock-out or trial arm how many of its cells branched. A branched cell's
tokens are only what it spent after the branch. Nothing is sent.

So a trial arm has one more line, which does compare: **the same passes**.
It gives the input and output tokens the arm's cells spent, beside what
their pipeline runs spent on those same passes. For `with-pages-at-once`,
which is meant to cost less, that line is the result as much as the grades
are. For `with-rechecked-conclusions` it sets the added round and the
synthesis beside the pipeline run's synthesis alone, because that run's
revisions were over before the arm began, and the line says so.

A knock-out or trial run is kept out of what reads every run:
`--compare-runs` refuses to set it beside a full run, the model table
leaves it out, and so does the confidence sweep unless you name it. Each
says how many it left out.

## The held-out half

A case set tuned against stops measuring. So the cases marked `held_out`
are left out of packets and results until you pass `--held-out` to
`packet` or `results`. Each time you do, the study records it, and the
results report says how many times the held-out half has been shown. Keep
it for the end.

## What a study costs

Every case runs the whole pipeline, which can take hours, and each agent
arm can spend as much again. A knock-out arm that branches costs only the
stages after its pass's boundary: `without-synthesis` makes no model call
at all, and `without-grounding` runs nearly the whole pipeline again. Of the
trial arms, `with-outline` makes one model call, `with-rechecked-conclusions`
makes about three, `with-lineage` runs from Pass 3c on, and the other three run the draft again, which is where most of a
run's cost is. Questions whose answers predate the model's training measure
its memory, not its research.
