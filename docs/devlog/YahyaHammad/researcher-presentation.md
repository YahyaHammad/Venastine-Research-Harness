# The README and docs set out for researchers

2026-12-12, brought up to date with 0.3.78 on 2026-12-27. This entry was batch 359 in `docs/DEVLOG.md` until that file
closed with #394.

**Found.** The README opened with its badges, a demo picture and the premise, then went to *Try it online* and *Setup*.
Nothing near the top told a researcher what the harness gives them, how to test it in their own field, or where to share
a result, and its Status section was one paragraph of over 2,000 words. The pipeline diagram drew §10's ensemble penalty,
which §90 retired, and its D1 branch routed only LOW and UNVERIFIED claims, though D1 has also routed contested ones
since §90. Bringing it up to 0.3.78 found two more lines of the diagram behind the code: Pass 6a has asked about the
flagged claims 20 at a time since batch 350, not in one call, and since §105 a claim that runs out of rounds keeps the
tier Pass 6b gave it, where the diagram still said it was forced to UNVERIFIED.

**Decided:**

- **The README opens with what the pipeline does**, then *What it gives a researcher*, a quickstart ending with a line
  asking for a star, the pipeline diagram, and *For researchers*. Each claim in those sections is one the README's
  reference sections or the code already make. Research suites, a benchmark runner and handing over a whole experiment
  are named as planned and not built, because none is on `main`.
- **Nothing moves.** `docs/*.md` paths are named about 80 times across code, tests, AGENTS.md and llms.txt, and the
  README's reference sections stay where they are because tests parse them. The owner's choice.
- **The Status section moved to `docs/STATUS.md`**, unchanged but for its links, and README's Status points at it. The
  tests that held README's Status to the roadmap index and the debt register read it there, and a third holds README's
  pointer.
- **`docs/README.md` indexes the docs by reader:** using the harness, judging the method, working on the code. This goes
  the other way from batch 89 in `docs/DEVLOG.md`, which added no such index because it would be a second hand-kept copy
  of the README's own list. Most of `docs/` is long working records, the roadmaps, the devlogs and the debt register,
  and a researcher who opens the folder looking for the method could get lost there. The owner chose to keep it. No
  test holds it to the README's *Documentation* section, so a document added to `docs/` needs a line in both.
- **CONTRIBUTING's *Ways to contribute*** gives a study's four steps, and says benchmark adapters and research suites
  are coming.
- **Study results are shared in GitHub Discussions**, and on LinkedIn by tagging the project or its author. The owner's
  choice, with LinkedIn badges beside the others.
- **The README shows a copy of the diagram**, because GitHub draws a `mermaid` block and not a `.mermaid` file.
  `test_readme_pipeline_diagram_is_the_asset_file` holds the copy to the file.
- **CONTRIBUTING's link to the license** points at the root's `LICENSE` again. It pointed at `docs/LICENSE`, which does
  not exist, since the guide moved into `docs/`.
- **Four keywords**, `claim-verification`, `provenance`, `grounding` and `reproducibility`, in package.json,
  pyproject.toml and CITATION.cff alike.

**Rejected:**

- **Moving documents into folders by reader.** It would break the links above for an index that does the same job.
- **Shortening the README's reference sections.** About 20 tests parse them, and the wiki and AGENTS.md point into them.
- **Example output now.** A comment marks where it goes. It waits for a real run, because an invented one would be the
  first thing a researcher checked and found wrong.
- **Asking contributors to star the repository.** A star asked of someone who has just given their time reads as a
  price. One line in the Quickstart, for people who found it useful, asks nobody in particular.
