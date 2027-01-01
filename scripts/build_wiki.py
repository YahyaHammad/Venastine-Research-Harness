#!/usr/bin/env python3
r"""scripts/build_wiki.py -- the GitHub wiki's pages, stamped for a release.

The wiki's source lives in docs/wiki/, reviewed in pull requests like any
other document, because a wiki edited only on github.com drifted from the
code it describes with nothing to tell anyone: by release 0.3.47 it still
named settings keys the harness had retired. Each page ends with one stamp
line saying which release it was checked against. In the source that line
carries two placeholders, `{release}` and `{commit}`, and this script is
the one place they are filled, so a page can never claim a release it was
not built from.

    python scripts/build_wiki.py --tag v0.3.47 --commit <sha> --out <dir>

WHAT IT REFUSES, and why each is a refusal rather than a warning:

  - a tag that is not `v` and a three-part version, or that differs from
    package.json's version. The prepublish check refuses the same mismatch
    for npm (A78); a wiki stamped with a release the code does not carry is
    the drift this file exists to end.
  - a commit that is not 7 to 40 hex digits. The stamp shows the first 7.
  - a page whose stamp line is missing, appears twice, or is not the exact
    placeholder form. A hand-typed stamp in the source would be published
    as if it had been checked.
  - an output folder that is not empty. It writes into a fresh folder and
    nowhere else; copying into the wiki's own clone, and deleting a page
    the source no longer has, is the publishing step's job.

It reads nothing but docs/wiki/ and package.json, writes nothing but the
output folder, and makes no network call.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "docs" / "wiki"
PACKAGE_JSON = ROOT / "package.json"

#: The stamp as the source must carry it: a line of its own, in italics,
#: opening with exactly this text. What follows the placeholders is the
#: page's own pointer to its reference and is left as it is.
STAMP_PREFIX = "*Checked against release {release} (commit `{commit}`)"
STAMP_LINE = re.compile(r"^\*Checked against release .*$", re.MULTILINE)

TAG = re.compile(r"^v(\d+\.\d+\.\d+)$")
COMMIT = re.compile(r"^[0-9a-f]{7,40}$")


class BuildError(Exception):
    """A reason the pages were not built. Nothing was written."""


def release_from_tag(tag: str, package_json: Path = PACKAGE_JSON) -> str:
    """The version a tag names, once package.json is shown to say the same."""
    match = TAG.match(tag)
    if not match:
        raise BuildError(f"tag {tag!r} is not v and a three-part version, "
                         f"such as v0.3.47")
    release = match.group(1)
    try:
        version = json.loads(package_json.read_text(encoding="utf-8"))["version"]
    except (OSError, ValueError, KeyError) as exc:
        raise BuildError(f"package.json's version could not be read: {exc}") from exc
    if version != release:
        raise BuildError(f"tag {tag} names {release}, but package.json says "
                         f"{version}; the pages would claim a release this "
                         f"commit is not")
    return release


def short_commit(commit: str) -> str:
    commit = commit.strip().lower()
    if not COMMIT.match(commit):
        raise BuildError(f"commit {commit!r} is not 7 to 40 hex digits")
    return commit[:7]


def check_stamp(name: str, text: str) -> None:
    """One stamp line per page, in the placeholder form."""
    lines = STAMP_LINE.findall(text)
    if len(lines) != 1:
        raise BuildError(f"{name} has {len(lines)} stamp lines; it needs "
                         f"exactly one")
    if not lines[0].startswith(STAMP_PREFIX):
        raise BuildError(f"{name}'s stamp is not the placeholder form "
                         f"{STAMP_PREFIX!r}; the build fills it, a page "
                         f"does not")


def pages(source: Path = SOURCE) -> list[Path]:
    """Every page the wiki publishes, the sidebar included."""
    found = sorted(source.glob("*.md"))
    if not found:
        raise BuildError(f"no pages in {source}")
    return found


def render(text: str, release: str, commit: str) -> str:
    stamped = STAMP_PREFIX.format(release=release, commit=commit)
    return text.replace(STAMP_PREFIX, stamped, 1)


def build(out: Path, release: str, commit: str,
          source: Path = SOURCE) -> list[str]:
    """Write every page to `out`, stamped. Checks every page before writing
    any, so a refusal leaves `out` as it was."""
    if out.exists() and any(out.iterdir()):
        raise BuildError(f"{out} is not empty")
    rendered = {}
    for page in pages(source):
        text = page.read_text(encoding="utf-8")
        if not page.name.startswith("_"):
            check_stamp(page.name, text)
            text = render(text, release, commit)
        elif STAMP_LINE.search(text):
            raise BuildError(f"{page.name} is navigation and carries no stamp")
        rendered[page.name] = text
    out.mkdir(parents=True, exist_ok=True)
    for name, text in rendered.items():
        (out / name).write_text(text, encoding="utf-8", newline="\n")
    return sorted(rendered)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--tag", required=True, help="the release tag, vX.Y.Z")
    parser.add_argument("--commit", required=True, help="the tagged commit")
    parser.add_argument("--out", required=True, type=Path,
                        help="an empty or missing folder to write into")
    args = parser.parse_args(argv)
    try:
        written = build(args.out, release_from_tag(args.tag),
                        short_commit(args.commit))
    except BuildError as exc:
        print(f"build_wiki: {exc}", file=sys.stderr)
        return 1
    print(f"build_wiki: {len(written)} pages written to {args.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
