"""How to ask the harness a research question, in brief (ROADMAP_v3 §116,
QA1).

The researcher put this gap first: nothing said what questions the harness
is good at, which models suit it or what effort to choose. The answer is
docs/ASKING.md. This module is its short form, printed by `/research
--help` in the TUI, and the path the CLI's `--mode` help names. A test
holds each point here to the guide's own wording, so the two say one
thing.

`/research --help` started a research run whose question was "--help"
before this existed (measured), because a leading token the flag splitter
did not know ended the flags and began the question.
"""

from __future__ import annotations

from pathlib import Path

#: The whole guide, as an absolute path a reader can open from any folder.
#: Shipped in the npm package (package.json `files`) for that reason.
GUIDE = Path(__file__).resolve().parents[2] / "docs" / "ASKING.md"

#: The tokens that ask `/research` for help instead of starting a run.
HELP_FLAGS = ("--help", "-h")

#: The guide's three points, as it words them.
POINTS = (
    "the decision the answer will serve",
    "where the literature it should read begins and ends",
    "what kind of answer would count",
)


def short_lines() -> list[str]:
    """What `/research --help` prints after its usage line."""
    return [
        "A research question that works well names three things:",
        *(f"  - {point}" for point in POINTS),
        ("The draft tends to follow the question's own structure, so ask "
         "its parts in the order you want to read them."),
        ("The harness is strongest where the facts exist but are scattered "
         "across fields, and weakest where the answer is a new idea: that "
         "judgement stays yours."),
        ("--scout runs the plan and the draft only, and lists the sources "
         "the run could not read, so you can supply them before the full "
         "run."),
        ("/research --models (or --model-table outside the TUI) shows how "
         "each setup has done in the runs on this machine."),
        f"The whole guide: {GUIDE}",
    ]
