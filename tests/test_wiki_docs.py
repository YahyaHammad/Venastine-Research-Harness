"""
test_wiki_docs.py

The GitHub wiki's source, docs/wiki/, held to the repository it describes.

The wiki used to be edited only on github.com, where nothing read it
against the code. By release 0.3.47 it named settings keys the harness had
retired and lacked the ones that replaced them, and no check could have
said so, because no check could see it. Moving the pages here makes them
reviewable; this file makes them checkable, offline and with no network:

  - every link between pages names a page that exists, and every anchor a
    heading on it;
  - every link into this repository names a tracked file, and every anchor
    a heading in it -- README's anchors move when its headings do, and a
    wiki page linking to a vanished one fails here rather than on a reader;
  - the sidebar reaches every page;
  - every page carries exactly one stamp, in the form scripts/build_wiki.py
    fills, so no page can claim a release it was not built from;
  - the shipped ceilings the pages state are config.yaml's;
  - and the build itself refuses what it says it refuses.

Deliberately not checked: whether a sentence is TRUE. That is review's job,
and the stamp is the record of when it was last done. The ceilings are the
exception, because they are plain figures and went stale while these pages
waited for review: the step ceiling read 50 on one and 100 on two others
after it became 250.
"""

from __future__ import annotations

import importlib.util
import json
import os
import re
import subprocess  # nosec B404 - `git ls-files` with a fixed argv
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
WIKI = ROOT / "docs" / "wiki"
REPO_URL = "https://github.com/YahyaHammad/Venastine-Research-Harness"

_spec = importlib.util.spec_from_file_location(
    "build_wiki", ROOT / "scripts" / "build_wiki.py")
build_wiki = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(build_wiki)

_LINK = re.compile(r"\]\(([^)\s]+)\)")
_HEADING = re.compile(r"^(#{1,6})\s+(.+?)\s*#*\s*$")
_HTML_ANCHOR = re.compile(r'<a\s+(?:id|name)="([^"]+)"')


def _pages() -> dict:
    return {p.stem: p.read_text(encoding="utf-8")
            for p in sorted(WIKI.glob("*.md"))}


def _slug(heading: str) -> str:
    """GitHub's heading anchor: markup dropped, lower case, punctuation
    other than `-` and `_` removed, each space a hyphen."""
    text = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", heading)  # [x](y) -> x
    text = re.sub(r"[`*]", "", text).strip().lower()
    text = re.sub(r"[^\w\- ]", "", text)
    return text.replace(" ", "-")


def _anchors(markdown: str) -> set:
    """Every anchor a rendered page offers: its headings outside fenced
    blocks, numbered on repeats as GitHub numbers them, and explicit
    `<a id>` targets."""
    found, seen, fenced = set(), {}, False
    for line in markdown.splitlines():
        if line.lstrip().startswith(("```", "~~~")):
            fenced = not fenced
            continue
        if fenced:
            continue
        match = _HEADING.match(line)
        if match:
            slug = _slug(match.group(2))
            n = seen.get(slug, 0)
            seen[slug] = n + 1
            found.add(slug if n == 0 else f"{slug}-{n}")
    found.update(_HTML_ANCHOR.findall(markdown))
    return found


def _links(markdown: str) -> list:
    """Link targets outside fenced blocks."""
    out, fenced = [], False
    for line in markdown.splitlines():
        if line.lstrip().startswith(("```", "~~~")):
            fenced = not fenced
            continue
        if not fenced:
            out.extend(_LINK.findall(line))
    return out


def _tracked() -> set:
    listed = subprocess.run(  # nosec B603, B607 - fixed argv
        ["git", "ls-files", "-z"], cwd=ROOT, capture_output=True,
        text=True, check=True, timeout=60).stdout
    return {p for p in listed.split("\0") if p}


def test_the_anchor_reader_numbers_repeats_and_skips_code():
    """The control for every anchor check below: a reader that found too
    much would pass links to headings that are not there."""
    text = ("# One `Two`\n## Sources\n```\n## Sources\n# Not real\n```\n"
            "## Sources\n## What's next?\n<a id=\"kept\"></a>\n")
    assert _anchors(text) == {"one-two", "sources", "sources-1",
                              "whats-next", "kept"}


def test_every_link_between_pages_resolves():
    pages = _pages()
    anchors = {name: _anchors(text) for name, text in pages.items()}
    broken = []
    for name, text in pages.items():
        for target in _links(text):
            if "://" in target or target.startswith("mailto:"):
                continue
            page, _, anchor = target.partition("#")
            page = page or name
            if page not in pages:
                broken.append(f"{name}: no page {page!r}")
            elif anchor and anchor not in anchors[page]:
                broken.append(f"{name}: {page} has no heading #{anchor}")
    assert not broken, "\n".join(broken)


def test_every_link_into_this_repository_resolves():
    tracked = _tracked()
    pages = _pages()
    prefixes = (f"{REPO_URL}/blob/main/", f"{REPO_URL}/tree/main/")
    broken, checked = [], 0
    for name, text in pages.items():
        for target in _links(text):
            if not target.startswith(prefixes):
                continue
            checked += 1
            path, _, anchor = target.split("/main/", 1)[1].partition("#")
            path = path.rstrip("/")
            if target.startswith(prefixes[1]):
                if not any(p.startswith(path + "/") for p in tracked):
                    broken.append(f"{name}: no tracked folder {path}")
                continue
            if path not in tracked:
                broken.append(f"{name}: no tracked file {path}")
            elif anchor:
                body = (ROOT / path).read_text(encoding="utf-8")
                if anchor not in _anchors(body):
                    broken.append(f"{name}: {path} has no heading #{anchor}")
    assert checked > 30, "the link reader found almost no repository links"
    assert not broken, (
        "\n".join(broken)
        + "\nA heading these pages link to was renamed or removed. Point the "
          "link at where the text went rather than at the top of the file.")


def _shipped() -> dict:
    import yaml  # the suite's own dependency, as test_docs_consistency uses

    return yaml.safe_load((ROOT / "config.yaml").read_text(encoding="utf-8"))


def test_the_ceilings_the_pages_state_are_the_shipped_ones():
    pages, shipped = _pages(), _shipped()
    table = pages["Usage-and-Limits"].split(
        "## Ceilings that are always on", 1)[1]
    rows = re.findall(r"^\| [^|]+ \| ([^|]+) \| `(\w+)` \|$", table, re.M)
    checked = 0
    for stated, key in rows:
        number = re.match(r"([\d,]+)( hour)?", stated)
        if number is None:  # a ceiling with no figure, described in words
            assert shipped[key] == 0, key
            continue
        value = int(number.group(1).replace(",", ""))
        assert shipped[key] == value * (3600 if number.group(2) else 1), key
        checked += 1
    assert checked > 10, "the table reader found almost no ceilings"

    for page, pattern in (
            ("How-It-Works", r"step ceiling \((\d+) by default\)"),
            ("Usage-and-Limits", r"It took (\d+) steps \(`max_iterations`"),
            ("Writing-Agents-and-Skills",
             r"\| `max_steps` \| [^|]+ \| (\d+) \|")):
        assert re.findall(pattern, pages[page]) == [
            str(shipped["max_iterations"])], page


def test_the_plugins_page_names_every_plugin_subcommand():
    """Its table is where a reader looks for a command, so one added to
    `/plugin` is added there, and one taken away leaves it."""
    from core import plugin_commands

    table = _pages()["Plugins"].split("## Every command", 1)[1]
    table = table.split("\n## ", 1)[0]
    named = set(re.findall(r"`/plugin (\w+)", table))
    assert named == set(plugin_commands.SUBCOMMANDS)


def test_the_sidebar_reaches_every_page():
    pages = _pages()
    linked = {t.partition("#")[0] for t in _links(pages["_Sidebar"])
              if "://" not in t}
    missing = sorted(set(pages) - linked - {"_Sidebar"})
    assert not missing, f"the sidebar does not link {missing}"


def test_every_page_carries_one_stamp_for_the_build_to_fill():
    """A typed release in the source would be published as checked."""
    for page in build_wiki.pages():
        text = page.read_text(encoding="utf-8")
        if page.name.startswith("_"):
            assert not build_wiki.STAMP_LINE.search(text), page.name
        else:
            build_wiki.check_stamp(page.name, text)


def test_the_build_fills_every_stamp(tmp_path):
    # A file of its own: a branch's package.json carries a beta identity
    # (scripts/version.py), which no release tag names.
    version = "0.3.47"
    package = tmp_path / "package.json"
    package.write_text(json.dumps({"version": version}), encoding="utf-8")
    out = tmp_path / "out"
    written = build_wiki.build(out, build_wiki.release_from_tag(
                                   f"v{version}", package),
                               build_wiki.short_commit("A9C9466" + "0" * 33))
    assert sorted(os.listdir(out)) == written == sorted(
        p.name for p in WIKI.glob("*.md"))
    for name in written:
        text = (out / name).read_text(encoding="utf-8")
        assert "{release}" not in text and "{commit}" not in text, name
        if not name.startswith("_"):
            assert (f"*Checked against release {version} (commit `a9c9466`)"
                    in text), name


@pytest.mark.parametrize("tag", ["0.3.47", "v0.3", "v0.3.47-rc1", "v9.9.9"])
def test_the_build_refuses_a_tag_this_commit_is_not(tag):
    with pytest.raises(build_wiki.BuildError):
        build_wiki.release_from_tag(tag)


@pytest.mark.parametrize("commit", ["", "a9c946", "a9c9466;rm", "g" * 7,
                                    "a" * 41])
def test_the_build_refuses_a_commit_that_is_not_one(commit):
    with pytest.raises(build_wiki.BuildError):
        build_wiki.short_commit(commit)


@pytest.mark.parametrize("body", [
    "# Page\n",
    "# Page\n*Checked against release {release} (commit `{commit}`).\n"
    "*Checked against release {release} (commit `{commit}`).\n",
    "# Page\n*Checked against release 0.3.47 (commit `a9c9466`).\n",
])
def test_the_build_refuses_a_page_without_one_placeholder_stamp(tmp_path, body):
    source = tmp_path / "src"
    source.mkdir()
    (source / "Good.md").write_text(
        "*Checked against release {release} (commit `{commit}`).\n",
        encoding="utf-8")
    (source / "Bad.md").write_text(body, encoding="utf-8")
    out = tmp_path / "out"
    with pytest.raises(build_wiki.BuildError):
        build_wiki.build(out, "0.3.47", "a9c9466", source=source)
    assert not out.exists(), "a refused build wrote pages anyway"


def test_the_build_writes_only_into_an_empty_folder(tmp_path):
    out = tmp_path / "out"
    out.mkdir()
    (out / "Home.md").write_text("someone else's", encoding="utf-8")
    with pytest.raises(build_wiki.BuildError):
        build_wiki.build(out, "0.3.47", "a9c9466")
    assert (out / "Home.md").read_text(encoding="utf-8") == "someone else's"


def test_the_command_line_reports_a_refusal_without_a_traceback(tmp_path,
                                                                capsys):
    assert build_wiki.main(["--tag", "v0.0.0", "--commit", "a9c9466",
                            "--out", str(tmp_path / "out")]) == 1
    assert "build_wiki:" in capsys.readouterr().err


# ---------------------------------------------------------------------------
# wiki.yml: the one job that publishes, and how narrowly it holds its token.
# The owner chose GitHub's built-in token in one job. GitHub has no
# wiki-only permission, so `contents: write` also reaches this repository
# while the job runs; these hold the order that keeps that small.
# ---------------------------------------------------------------------------

def _wiki_workflow() -> dict:
    import yaml  # the suite's own dependency, as test_docs_consistency uses

    with open(ROOT / ".github" / "workflows" / "wiki.yml",
              encoding="utf-8") as f:
        return yaml.safe_load(f)


def _on(doc: dict):
    # PyYAML reads the bare key `on` as True.
    return doc.get("on", doc.get(True))


def test_the_wiki_publishes_on_a_release_tag_and_nothing_else():
    """A tags-only trigger is what makes the stamp's release true."""
    assert _on(_wiki_workflow()) == {"push": {"tags": ["v*"]}}


def test_only_the_publishing_job_can_write():
    doc = _wiki_workflow()
    assert doc["permissions"] == {}
    assert list(doc["jobs"]) == ["publish"]
    assert doc["jobs"]["publish"]["permissions"] == {"contents": "write"}
    assert "github.repository ==" in doc["jobs"]["publish"]["if"]


def test_the_build_runs_before_any_credential_is_on_disk():
    """The repository's own code runs with no token persisted; the only
    checkout that keeps one is the wiki's, after the build."""
    steps = _wiki_workflow()["jobs"]["publish"]["steps"]
    checkouts = [i for i, s in enumerate(steps)
                 if s.get("uses", "").startswith("actions/checkout@")]
    build = next(i for i, s in enumerate(steps)
                 if "scripts/build_wiki.py" in s.get("run", ""))
    assert len(checkouts) == 2
    first, wiki = (steps[i] for i in checkouts)
    assert first["with"]["persist-credentials"] is False
    assert "repository" not in first["with"]
    assert wiki["with"]["repository"] == "${{ github.repository }}.wiki"
    assert checkouts[0] < build < checkouts[1]
    after = steps[checkouts[1] + 1:]
    assert after and all("python" not in s.get("run", "") and
                         "uses" not in s for s in after), (
        "something other than git runs after the token is on disk")
    assert all(s.get("working-directory") == "wiki" for s in after)
