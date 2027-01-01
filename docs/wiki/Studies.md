# Studies

Is the research pipeline better than one agent given the same tools and the same budget, on your questions? A study answers that. You write the questions in a case file. The harness runs each one through the pipeline and through an agent capped at what the pipeline spent, then makes a packet for a grader with the answers' sources hidden, and reports the grades by arm.

## The steps

1. **Write a case file.** It's a YAML file you keep outside the harness's folder. [study-example.yaml](https://github.com/YahyaHammad/Venastine-Research-Harness/blob/main/docs/study-example.yaml) is an invented example to copy.

   ```yaml
   name: my-study
   cases:
     - id: roofs-vs-trees
       question: Do green roofs cool a street more than street trees do?
       criteria: Separates roof-level from street-level effects.
   ```

   `criteria` goes to whoever grades, never to anything that answers. `held_out: true` keeps a case back for the end.
2. **Run it:** `venastine --study run my-cases.yaml`. Every case runs through each arm, and the record is a folder beside the case file, `my-cases.study/`. Stop whenever you like: the same command carries on.
3. **Make a packet:** `venastine --study packet my-cases.yaml` writes `my-cases.study/packet-1/`. Send the grader that folder and nothing else, because the key from each answer to its arm stays in `state.json`.
4. **Read the grades back:** `venastine --study grades my-cases.yaml grades.csv`. A value off the scale, or a code no packet has, refuses the whole file and names the row.
5. **See the results:** `venastine --study results my-cases.yaml` counts each rubric answer by arm, with the tokens each arm spent.

`venastine --study status my-cases.yaml` says what has run. In the TUI, each step is `/research --study <step> <case-file>`. Only `run` and [`judge`](#a-model-that-grades-too) call a model; the other steps read and write the study's own folder and send nothing.

## The arms

| Arm | What answers |
|---|---|
| `pipeline` | The research pipeline, as an ordinary research run, unattended, with no grants and no review |
| `agent` | One agent with the same model, effort and research tools, capped at the tokens that case's pipeline run spent |
| `agent-pushed` | The same agent, asked after each answer to check and improve it while another round fits the budget. It's off unless your case file's `arms` names it |
| `without-plan`, `without-grounding`, `without-critique`, `without-completeness`, `without-assumptions`, `without-revision`, `without-synthesis` | The pipeline with one pass removed, to see whether a grader can tell the difference. Each is off unless `arms` names it, and each needs `pipeline` |

The arms that add a proposed change are under [Trial arms](#trial-arms).

**A knock-out arm starts from the pipeline run's own work.** The `pipeline` cell saves its place before each pass an arm can remove, and the knock-out run picks up from the last save before its pass, so the draft and the claims are the same and only what follows runs again. Every pass after the removed one is told it was removed, so an arm measures the missing pass and the telling together. A knock-out cell is skipped, with the reason, when its pipeline run hasn't finished, is gone, or ran on more than one main model.

The default rubric asks the grader whether each answer is correct, claims more than its evidence supports, misses literature an expert would expect, and would be worth citing. A case file can give its own.

### Trial arms

Each of these is the pipeline with one change the project has proposed and does not ship on. Each is off unless `arms` names it, and each needs `pipeline`, the arm to read it against. No pass is told that it is on trial.

| Arm | What it adds | The setting that gives every run the same |
|---|---|---|
| `with-wider-queries` | Searches in other fields' words | `plan_wider_queries` |
| `with-whole-sources` | The draft reads its sources whole | `read_whole_sources` |
| `with-pages-at-once` | A long document's pages asked for in one reply | `read_pages_together` |
| `with-lineage` | The completeness pass is given the citation lineage. Needs `scholar_lookup: true` | `completeness_lineage` |
| `with-rechecked-conclusions` | A conclusion that rests on a weak claim is revised once more | `recheck_conclusions` |
| `with-outline` | The synthesis follows the draft's headings | `synthesis_outline` |

[Research Runs](Research-Runs#settings-that-wait-for-evidence) says what each setting does. Leave an arm's setting off for a study that names it: with it on, the pipeline run would be the same run, so the study is refused before anything runs. A trial arm also starts from the pipeline run's last save before the first pass it changes, except `with-wider-queries`, which changes the first pass and is always a fresh run.

## A model that grades too

Name a model in the case file, and it can grade the answers beside a person:

```yaml
judge:
  provider: PROVIDER
  model: MODEL
```

`venastine --study judge my-cases.yaml` sends it each answer that is ready, one call each, with the question, your criteria and the rubric. The answers are blinded as a packet's are, it is not told that there are arms, and it has no tools, so it cannot look a source up.

- **It may not have written any answer it grades.** A judge that is one of your runs' models is refused before anything is sent. Models are compared by name, so the same model under two unrelated names is yours to avoid.
- **Its grades are kept apart from a person's.** `results` lists them on lines of their own and says how often the two agreed on the answers both graded.
- **Have a person grade a sample.** `venastine --study packet my-cases.yaml --sample 5` writes a packet of five questions chosen at random. Nothing else says how far to trust the model's grades.

## Before you run one

- **It costs a lot.** Every case runs the whole pipeline, which can take hours, and each agent arm can spend as much again.
- **Blinding is partial.** The packet strips what the harness adds to a report, such as its confidence tags and the line a knock-out run's passes were told, but an answer's style can still give its arm away, and so can a model that put that line in its own words.
- **Keep the held-out cases for the end.** Cases marked `held_out` are left out of packets, results and the judge's grading until you pass `--held-out`, and the study records each time you do.
- **Ask questions the model can't answer from memory.** A question whose answer predates the model's training measures what it remembers, not how it researches.

## How this works

The pipeline arm's answer for grading is the run's final report, whatever `report_style` shows you, because the annotated draft marks every claim and no grader could miss it. An agent cell uses the provider, model and effort its case's pipeline run recorded, whatever the session is set to now, and its cap is checked after each call, so it can end one call past it. [STUDIES.md](https://github.com/YahyaHammad/Venastine-Research-Harness/blob/main/docs/STUDIES.md) has the full case file format, the rubric, and what each step records.

*Checked against release {release} (commit `{commit}`). [STUDIES.md](https://github.com/YahyaHammad/Venastine-Research-Harness/blob/main/docs/STUDIES.md) is the reference.*
