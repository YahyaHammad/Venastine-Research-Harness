# Documentation

The documents here are of three kinds: guides for using the harness, the
material a researcher needs to judge and test its method, and the project's
own working record. They are sorted below by who they are for. Nothing in
this folder is read by the harness's code, and nothing has moved: every
link elsewhere to a file here still works. Only the tests and
`scripts/change_ledger.py` read `changes/`, and only the tests and
`scripts/build_wiki.py` read `wiki/`.

## Using the harness

- **[README](../README.md)**: what the harness is, installing and running it,
  the research pipeline, the security model, and every setting.
- **[ASKING.md](ASKING.md)**: how to ask it a research question, with a
  worked example, and choosing a model, effort and context window.
- **[STUDIES.md](STUDIES.md)**: running a study on your own questions.
- **[PLUGINS.md](PLUGINS.md)**: installing a plugin and what it may touch, and
  writing one of your own.
- **[ZOTERO.md](ZOTERO.md)**: letting the model search and read your own
  Zotero library, read-only.
- **[CONFIG_ARCHITECTURE.md](../CONFIG_ARCHITECTURE.md)**: why each value in
  `config.yaml` is what it is.
- **[PRIVACY.md](PRIVACY.md)**: what is stored on your machine, what leaves
  it and who receives it, and how to delete it.
- **[SECURITY.md](SECURITY.md)**: how to report a vulnerability privately.
- **[The wiki](https://github.com/YahyaHammad/Venastine-Research-Harness/wiki)**:
  the README arranged by task. Where the two disagree, the README is right.
  Its pages are in [wiki/](wiki/): edit them there, never on github.com,
  because each release publishes that folder over the wiki.

## Judging and testing the method

- **[How the research pipeline works](../README.md#how-the-research-pipeline-works)**:
  each pass, the confidence tiers, how a source is scored, and what a run
  writes to disk.
- **[The pipeline diagram](assets/research-mode-birds-eye.mermaid)**: the
  same pipeline drawn as one flowchart, also shown in the README.
- **[STUDIES.md](STUDIES.md)**: a study answers each of your questions with
  the pipeline and with one agent given the same model, tools and token
  budget, then has the answers graded blind, by you and, if you name one, by
  a model. It can also run the pipeline with one pass removed. It is how to
  find out whether the pipeline helps on your own questions.
- **[ROADMAP_v3.md](ROADMAP_v3.md) §115**: the measurement rules a change
  that moves a score has to meet: run-to-run variance, sensitivity to the
  scoring constants, and the matched-budget agent baseline.
- **[changes/](changes/)**: for each change to what a research run sends or
  how it scores, what it was expected to do and what was measured.
  `python scripts/change_ledger.py list` shows what still rests on nothing
  measured.
- **[ROADMAP_v3_researcher_feedback.md](ROADMAP_v3_researcher_feedback.md)**:
  sections proposed from a researcher's report on using the harness. These
  are proposals, not decisions.
- **[CITATION.cff](../CITATION.cff)**: how to cite the project.

## Working on the code

Start with **[AGENTS.md](../AGENTS.md)**. It records the design decisions
that are locked, and says which of the documents below to read for what.

- **[CONTRIBUTING.md](CONTRIBUTING.md)**: the license of contributions, the
  setup and test loop, the issue and pull request format, and the ways to
  contribute.
- **[ARCHITECTURE.md](ARCHITECTURE.md)**: what is built, file by file, what
  belongs in each file and what does not, and the known gotchas.
- **[STATUS.md](STATUS.md)**: which roadmap sections are built and which are
  left, which known issues are open, and where the code audits stand.
- **[ROADMAP.md](ROADMAP.md)**, **[ROADMAP_v2.md](ROADMAP_v2.md)**,
  **[ROADMAP_v3.md](ROADMAP_v3.md)** and **[ROADMAP_v4.md](ROADMAP_v4.md)**:
  the implementation specifications and the Design Decisions Record. Section
  numbers run on across the four. The last also lists every section whose
  pull request is still open.
- **[devlog/](devlog/)**: why each pull request after #394 made the choices
  it did, one file each, in a folder named by the GitHub username that
  opened it. [CONTRIBUTING.md](CONTRIBUTING.md#the-devlog-entry) says how to
  write one.
- **[DEVLOG.md](DEVLOG.md)**: the same record up to #394, by section and
  batch, now closed.
- **[TECHNICAL_DEBT.md](TECHNICAL_DEBT.md)**: the register of what reviews
  found and what was deliberately left, each item open or closed.
- **[REVIEW_MARATHON.md](REVIEW_MARATHON.md)**: the review scopes that cover
  every production module, and the format their findings use.
- **[tests/BREAKING_CHANGES.md](../tests/BREAKING_CHANGES.md)**: which test
  fails for which change, and how to fix it.
- **[THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)**: the license of every
  dependency and of the third-party text the repository reproduces.
- **[CODE_OF_CONDUCT.md](CODE_OF_CONDUCT.md)**: the Contributor Covenant 3.0,
  and how to report a violation privately.

The roadmaps, the devlogs, TECHNICAL_DEBT and REVIEW_MARATHON are long working
records, written for maintainers and coding agents. You do not need them to
use the harness or to judge its results.
