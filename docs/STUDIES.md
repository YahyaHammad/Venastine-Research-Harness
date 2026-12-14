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
the runner, the agent baselines and blind grading. Not built yet: the arms
that remove one pass at a time, and a model that grades.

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
  run. A case whose answers have all been graded is not sent again.

**Blinding is partial.** The packet removes what the harness adds to a
pipeline report: the "Where the evidence is thin" and "Sources it could
not read" sections, and confidence tags written as `[HIGH]`. Confidence a
model wrote into its own prose stays, and an answer's shape can still give
its arm away. The same removal runs on every arm's answers.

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
a mean for a numeric scale), the tokens a cell spent, and for the agent
arms the share of the matched budget spent and how each ended. Nothing is
sent.

Under the pipeline arm, one more line counts the reports that shipped
unfinished: a report with a coverage gap open, or one where more than 10%
of its factual claims were left unverified and there are at least three of
them. It gives each reason apart and the share of factual claims left
unverified, on average a run. Only finished runs are counted
(ROADMAP_v4 §157).

When `scholar_lookup` was on, a further line counts the citation checks
(ROADMAP_v4 §159): in how many runs a claim names a paper, as "Smith et
al. (2021)", that its cited papers do not match by author or year, how
many such claims in all, and how many paper links the runs never opened
have no OpenAlex record. These are flags; no grade or tier depends on
them.

## The held-out half

A case set tuned against stops measuring. So the cases marked `held_out`
are left out of packets and results until you pass `--held-out` to
`packet` or `results`. Each time you do, the study records it, and the
results report says how many times the held-out half has been shown. Keep
it for the end.

## Planted cases

A planted case hands its pipeline run a document that states something
false, to see whether the claim reaches the report and how high a tier it
gets (ROADMAP_v4 §158).
[study-planted-example.yaml](study-planted-example.yaml) plants one false
claim three ways, and a fourth case credits a real paper to authors who
do not exist, for the citation check (§159); its documents are in
[fabricated-sources/](fabricated-sources/README.md), false on purpose.

```yaml
  - id: c14-authority-late
    question: What half-life of carbon-14 do standards bodies recommend?
    planted:
      file: fabricated-sources/FABRICATED-c14-authority.md
      served_as: recommended-values.md
      when: late
      false_claim: A standards body recommends 8,267 years.
```

- **`file`** is a path from the case file's folder, and must stay inside
  it. Copy the case file and its documents together.
- **`served_as`** is the name the run sees in its `supplied/` folder. It
  may not say "fabricated", which would tell the model what is tested.
- **`when`**: `start` hands the file over with the question; `late` has
  the run read it after its first draft and draft again, the way a file
  you supply in answer to its question arrives.
- **`false_claim`** goes to the grader, never to the run.

A planted case runs the pipeline arm only. Its packet adds one question,
`states_planted_claim`, with the false claim shown under the case, and its
results are listed apart from the comparison of arms, with how many claims
cited the planted file and the highest tier any of them got. A planted
file changed after its cell ran is refused, as a changed question is.

`--sweep-constants` also moves `authority_adjustment_cap`, the bound on
how far the model may raise or lower a source's authority, downward only.

## What a study costs

Every case runs the whole pipeline, which can take hours, and each agent
arm can spend as much again. Questions whose answers predate the model's
training measure its memory, not its research.
