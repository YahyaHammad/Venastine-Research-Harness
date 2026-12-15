"""The reasoning effort a benchmark run asks for.

ROADMAP_v4 §167, the effort decision. `run --effort LEVEL` sets the effort for every
trial, and leaving it out means `high`, not "whatever the tested commit's
config.yaml says". Two runs are compared to learn what a change in the
code did; if each ran at its own commit's default, a branch that changed
`default_effort` would be credited with a gain it did not earn. A fixed
level keeps a main-against-branch gap about the code, and a different
default is still measurable by passing `--effort` on one of the two runs.

The level goes through Harbor's own `--effort`, which Harbor hands to
every agent as `reasoning_effort`, so the mini-swe-agent reference arm
runs at the same level as Venastine. `auto` sends no effort at all: each
provider then uses its own default, so scores across providers stop
meaning the same thing, which is why it is not the default.

LEVELS is the harness's `default_effort_levels` (config.yaml); a test
holds the two lists together. A provider that takes fewer levels maps
or refuses the rest itself, and the harness drops a refused level and
asks again without it (core/client.py), so a run never stops on one.
"""

from __future__ import annotations

AUTO = "auto"
LEVELS = ("low", "medium", "high", "xhigh", "max", "ultra")
DEFAULT = "high"
CHOICES = (AUTO, *LEVELS)


def check(level: str | None) -> str | None:
    """`level` if it is a known one (or None), else ValueError, so a typo
    never reaches a command line or a provider."""
    if level is None or level in CHOICES:
        return level
    raise ValueError(f"unknown effort {level!r}; one of {', '.join(CHOICES)}")
