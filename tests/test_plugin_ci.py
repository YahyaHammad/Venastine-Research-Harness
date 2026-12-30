"""ROADMAP_v4 §166, slice 4: the marketplace's CI (PN32, PN34, PN35, PN37-PN40).

Which side a change touches, read from a real git repository; a pull
request's review against a GitHub of the test's own, labels, comment and
all; the harness-owned checks a plugin's code gets, through the real
runner and the real MCP client in `process` isolation (the container path
was run by hand and runs in plugins.yml); a plugin-only merge releasing
nothing and redeploying nothing; `read_project_doc` and the docs gates
leaving the marketplace alone; and the workflows' shape, since the code is
only as safe as the trigger that runs it.
"""

from __future__ import annotations

import base64
import importlib.util
import json
import os
import subprocess  # nosec B404 - git in a temporary repository, fixed arguments
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest
import yaml

import config
from core import plugin_mcp, plugin_tools
from tests.test_plugin_mcp import SERVER
from tests.test_plugin_tools import needs_process
from tests.test_plugins import (
    TEMPLATE,
    contacts,
    plugin_files,
    run,
    write_plugin,
)

ROOT = Path(__file__).resolve().parents[1]
WORKFLOWS = ROOT / ".github" / "workflows"
_spec = importlib.util.spec_from_file_location(
    "plugin_ci", ROOT / "scripts" / "plugin_ci.py")
ci = importlib.util.module_from_spec(_spec)
# Registered first: a dataclass looks its module up while it is being made.
sys.modules[_spec.name] = ci
_spec.loader.exec_module(ci)

CORE_WORKFLOWS = ("tests.yml", "compat.yml", "codeql.yml", "lint.yml",
                  "bandit.yml")


def _workflow(name: str) -> dict:
    return yaml.safe_load((WORKFLOWS / name).read_text(encoding="utf-8"))


def _on(doc: dict) -> dict:
    on = doc.get("on", doc.get(True))
    return on if isinstance(on, dict) else {k: None for k in on}


# ---------------------------------------------------------------------------
# ---- Which side a change touches (PN32) -----------------------------------
# ---------------------------------------------------------------------------

class TestWhichSide:
    @pytest.mark.parametrize("path, folder", [
        ("plugins/math.plugin/plugin.yaml", "plugins/math.plugin"),
        ("plugins/a/b/c.plugin/tools/x.py", "plugins/a/b/c.plugin"),
        ("plugins/README.md", None),
        ("plugins/design/notes.md", None),
        ("plugins/math.plugin", None),
        ("core/plugin_format.py", None),
        ("docs/plugin-template/example.plugin/plugin.yaml", None),
    ])
    def test_the_plugin_folder_a_path_is_in(self, path, folder):
        assert ci.plugin_folder(path) == folder

    def test_a_plugin_only_change(self):
        changes = ci.classify(["plugins/math.plugin/plugin.yaml",
                               "plugins/math.plugin/README.md"])
        assert changes.plugin_only and not changes.mixed
        assert changes.folders == ["plugins/math.plugin"]
        assert changes.stray == [] and not changes.runtime

    def test_a_mixed_change(self):
        changes = ci.classify(["plugins/math.plugin/plugin.yaml", "README.md"])
        assert changes.mixed and not changes.plugin_only
        assert changes.core == ["README.md"]

    def test_the_marketplace_page_is_plugin_side_and_no_plugin(self):
        changes = ci.classify(["plugins/README.md"])
        assert changes.plugin_only and changes.folders == []
        assert changes.stray == []

    def test_a_file_in_no_plugin_is_stray(self):
        assert ci.classify(["plugins/design/notes.md"]).stray == [
            "plugins/design/notes.md"]

    @pytest.mark.parametrize("path", [
        "core/plugin_tools.py", "security/sandbox.py", "mcp_client/client.py",
        "config.yaml", "requirements.txt", "scripts/plugin_ci.py",
        ".github/workflows/plugins.yml",
        "docs/plugin-template/example.plugin/tools/outline.py",
    ])
    def test_a_runtime_change_tests_every_plugin(self, path, tmp_path):
        (tmp_path / "plugins" / "a.plugin").mkdir(parents=True)
        decided = ci.plan([path], root=tmp_path)
        assert json.loads(decided["plugins"]) == ["plugins/a.plugin",
                                                  ci.TEMPLATE]
        assert decided["core"] == "true"

    def test_a_core_change_elsewhere_tests_no_plugin(self, tmp_path):
        decided = ci.plan(["tui/app.py"], root=tmp_path)
        assert decided == {**decided, "core": "true", "plugins": "[]",
                           "any_plugins": "false"}

    def test_a_plugin_only_change_skips_the_core(self, tmp_path):
        (tmp_path / "plugins" / "math.plugin").mkdir(parents=True)
        decided = ci.plan(["plugins/math.plugin/plugin.yaml"], root=tmp_path)
        assert decided["core"] == "false"
        assert json.loads(decided["plugins"]) == ["plugins/math.plugin"]

    def test_a_removed_plugin_is_not_tested(self, tmp_path):
        decided = ci.plan(["plugins/gone.plugin/plugin.yaml"], root=tmp_path)
        assert decided["plugins"] == "[]" and decided["core"] == "false"

    def test_not_knowing_runs_everything(self, tmp_path):
        decided = ci.plan(None, root=tmp_path)
        assert decided["core"] == "true"
        assert ci.TEMPLATE in json.loads(decided["plugins"])

    def test_every_plugin_stops_at_a_plugin(self, tmp_path):
        for folder in ("plugins/a.plugin/tests", "plugins/b/c.plugin",
                       "plugins/b/d"):
            (tmp_path / folder).mkdir(parents=True)
        assert ci.every_plugin(tmp_path) == ["plugins/a.plugin",
                                             "plugins/b/c.plugin"]


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(  # nosec B603 B607 - git in a temporary repository
        ["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid",
         "-c", "commit.gpgsign=false", "-c", "core.autocrlf=false", *args],
        cwd=repo, capture_output=True, text=True, check=True).stdout.strip()


@pytest.fixture
def repo(tmp_path):
    folder = tmp_path / "repo"
    folder.mkdir()
    _git(folder, "init", "-q", "-b", "main")
    (folder / "core.py").write_text("x = 1\n")
    _git(folder, "add", "-A")
    _git(folder, "commit", "-q", "-m", "base")
    return folder


def _commit(repo: Path, files: dict, message="change") -> str:
    for rel, text in files.items():
        path = repo / rel
        if text is None:
            path.unlink()
            continue
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", message)
    return _git(repo, "rev-parse", "HEAD")


class TestTheChangedFiles:
    def test_a_push_is_its_before_and_after(self, repo):
        before = _git(repo, "rev-parse", "HEAD")
        after = _commit(repo, {"plugins/a.plugin/plugin.yaml": "x\n"})
        assert ci.changed_paths("push", before, after, root=repo) == [
            "plugins/a.plugin/plugin.yaml"]

    def test_a_rename_is_both_of_its_names(self, repo):
        before = _git(repo, "rev-parse", "HEAD")
        after = _commit(repo, {"core.py": None,
                               "plugins/a.plugin/tools/core.py": "x = 1\n"})
        paths = ci.changed_paths("push", before, after, root=repo)
        assert paths == ["core.py", "plugins/a.plugin/tools/core.py"]
        assert ci.classify(paths).mixed

    def test_a_new_branch_cannot_be_known(self, repo):
        after = _git(repo, "rev-parse", "HEAD")
        assert ci.changed_paths("push", "0" * 40, after, root=repo) is None
        assert ci.changed_paths("push", "", after, root=repo) is None

    def test_a_pull_request_is_its_merge_against_the_base(self, repo):
        _git(repo, "checkout", "-q", "-b", "feature")
        _commit(repo, {"plugins/a.plugin/plugin.yaml": "x\n"})
        _git(repo, "checkout", "-q", "main")
        _commit(repo, {"other.py": "y = 2\n"}, "main moved on")
        _git(repo, "-c", "core.autocrlf=false", "merge", "-q", "--no-ff",
             "-m", "merge", "feature")
        assert ci.changed_paths("pull_request", root=repo) == [
            "plugins/a.plugin/plugin.yaml"]

    def test_a_pull_request_head_that_is_not_a_merge_cannot_be_known(self, repo):
        # Two commits, so HEAD^1 exists and only the parent count says no.
        _commit(repo, {"other.py": "y = 2\n"})
        assert ci.changed_paths("pull_request", root=repo) is None

    @pytest.mark.parametrize("event", ["schedule", "workflow_dispatch", ""])
    def test_other_events_cannot_be_known(self, event, repo):
        assert ci.changed_paths(event, root=repo) is None

    def test_the_command_writes_the_outputs(self, tmp_path, monkeypatch, capsys):
        out = tmp_path / "out"
        monkeypatch.setenv("GITHUB_OUTPUT", str(out))
        monkeypatch.setenv("GITHUB_EVENT_NAME", "schedule")
        monkeypatch.delenv("GITHUB_STEP_SUMMARY", raising=False)
        assert ci.main(["changes"]) == 0
        lines = dict(line.split("=", 1) for line in
                     out.read_text().splitlines())
        assert lines["core"] == "true" and lines["any_plugins"] == "true"
        assert ci.TEMPLATE in json.loads(lines["plugins"])


# ---------------------------------------------------------------------------
# ---- A pull request's review (PN34) ---------------------------------------
# ---------------------------------------------------------------------------

def _entries(files: dict) -> dict:
    return {path: {"type": "blob", "mode": "100644",
                   "sha": ci.blob_sha(data), "size": len(data)}
            for path, data in files.items()}


def _plugin(folder: str, files: dict) -> dict:
    return {f"{folder}/{rel}": data for rel, data in files.items()}


class FakeHub:
    """GitHub, as Hub's methods see it."""

    def __init__(self, *, base: dict, head: dict, changed: list, labels=(),
                 author="contrib", permissions=None, comments=None,
                 changed_files=None):
        self.trees = {"BASE": _entries(base), "HEAD": _entries(head)}
        self.blobs = {ci.blob_sha(d): d for d in [*base.values(),
                                                  *head.values()]}
        self.listed = [{"filename": p} if isinstance(p, str) else p
                       for p in changed]
        self.labels = set(labels)
        self.author = author
        self.perms = dict(permissions or {})
        self.comment_list = list(comments or [])
        self.changed_files = (len(self.listed) if changed_files is None
                              else changed_files)
        self.calls = []

    def pull(self, number):
        return {"head": {"sha": "HEAD"}, "base": {"sha": "BASE"},
                "labels": [{"name": n} for n in sorted(self.labels)],
                "user": {"login": self.author},
                "changed_files": self.changed_files}

    def files(self, number):
        return list(self.listed)

    def tree(self, sha):
        return dict(self.trees[sha])

    def blob(self, sha):
        return self.blobs[sha]

    def permission(self, login):
        self.calls.append(("permission", login))
        return self.perms.get(login, "none")

    def comments(self, number):
        return list(self.comment_list)

    def create_comment(self, number, body):
        self.calls.append(("create", body))
        self.comment_list.append({"id": 9, "user": {"login": ci.BOT},
                                  "body": body})

    def edit_comment(self, comment_id, body):
        self.calls.append(("edit", body))
        self.comment_list = [{**c, "body": body} if c.get("id") == comment_id
                             else c for c in self.comment_list]

    def add_labels(self, number, names):
        self.calls.append(("add", tuple(names)))
        self.labels.update(names)

    def remove_label(self, number, name):
        self.calls.append(("remove", name))
        self.labels.discard(name)

    def request_reviewers(self, number, logins):
        self.calls.append(("request", tuple(logins)))


TOOL = """maintainers: [{maintainers}]
tools:
  - name: probe
    description: A probe.
    input_schema: {{type: object}}
access:
  workspace: none
"""
CLEAN = b"def run(params, context):\n    return {}\n"
RISKY = b"def run(params, context):\n    exec(params['x'])\n"
FOLDER = "plugins/math/probe.plugin"


def probe(version="1.0.0", code=CLEAN, maintainers="") -> dict:
    files = plugin_files("probe", version=version, skills=(), agents=(),
                         extra=TOOL.format(maintainers=maintainers))
    files["tools/probe.py"] = code
    return _plugin(FOLDER, files)


def other_plugin(folder: str) -> dict:
    name = folder.rsplit("/", 1)[-1].removesuffix(".plugin")
    return _plugin(folder, plugin_files(name, agents=()))


def hub_for(head: dict, base: dict = None, *, changed=None, **kwargs):
    base = {} if base is None else base
    if changed is None:
        changed = sorted(set(head) ^ set(base) | {
            p for p in head if p in base and head[p] != base[p]})
    return FakeHub(base=base, head=head, changed=changed, **kwargs)


def review(hub, **kwargs):
    kwargs.setdefault("online", False)
    # The head the event saw: the live one, unless a test says otherwise.
    kwargs.setdefault("event_head", "HEAD")
    return ci.review(hub, 7, **kwargs)


class TestTheBoundary:
    def test_a_core_pull_request_is_left_alone(self):
        hub = hub_for({}, changed=["tui/app.py"])
        result, existing = review(hub)
        assert result.boundary_ok and result.scan_ok and existing is None
        assert hub.calls == []

    def test_a_mixed_one_fails_is_labelled_and_names_both_sides(self):
        head = probe()
        hub = hub_for(head, changed=[*head, "README.md"])
        result, _ = review(hub)
        assert not result.boundary_ok
        assert ("add", (ci.MIXED,)) in hub.calls
        body = ci.comment(result, "HEAD")
        assert "Outside `plugins/`:" in body and "README.md" in body
        assert ("add", (ci.RELEASE_SKIP,)) not in hub.calls

    def test_a_split_one_loses_the_label(self):
        hub = hub_for(probe(), labels={ci.MIXED})
        result, _ = review(hub)
        assert result.boundary_ok and ("remove", ci.MIXED) in hub.calls

    def test_a_rename_out_of_the_core_is_mixed(self):
        head = probe()
        changed = [{"filename": p} for p in head]
        changed[0]["previous_filename"] = "core/plugin_scan.py"
        hub = hub_for(head, changed=changed)
        assert review(hub)[0].changes.mixed

    def test_two_plugins_are_two_pull_requests(self):
        """PN59, the owner's rule."""
        head = {**probe(), **other_plugin("plugins/text/words.plugin")}
        hub = hub_for(head)
        result, _ = review(hub)
        assert not result.boundary_ok and result.scan_ok
        assert ci.MIXED not in hub.labels
        body = ci.comment(result, "HEAD")
        assert "**This pull request changes 2 plugins.**" in body
        assert (f"- `{FOLDER}`\n- `plugins/text/words.plugin`") in body

    def test_deleting_one_and_changing_another_is_two(self):
        words = other_plugin("plugins/text/words.plugin")
        result, _ = review(hub_for(probe("1.0.1"), {**probe(), **words}))
        assert not result.boundary_ok and len(result.separate) == 2

    def test_a_plugin_moved_to_another_category_is_one(self):
        base = probe()
        head = {p.replace("plugins/math/", "plugins/text/"): d
                for p, d in base.items()}
        result, _ = review(hub_for(head, base))
        assert result.boundary_ok and result.scan_ok
        assert result.separate == [[FOLDER, "plugins/text/probe.plugin"]]

    @pytest.mark.parametrize("before, after, plugins", [
        (["a/x"], ["a/x"], 1),
        (["a/x"], [], 1),
        (["a/x"], ["b/x"], 1),                 # moved
        (["a/x"], ["a/y"], 2),                 # renamed: another plugin
        ([], ["a/x", "b/x"], 2),               # one name twice
        (["a/x", "b/x"], [], 2),
        (["a/x"], ["b/x", "c/x"], 3),
        (["a/x", "b/y"], ["b/x", "a/y"], 2),   # two moves
    ])
    def test_what_counts_as_one(self, before, after, plugins):
        assert len(ci.separate(sorted({*before, *after}), set(before),
                               set(after))) == plugins

    def test_the_marketplace_page_beside_a_plugin_is_fine(self):
        head = probe()
        result, _ = review(hub_for(head, changed=[*head, ci.MARKETPLACE_PAGE]))
        assert result.boundary_ok

    def test_a_list_github_cut_short_fails_both(self):
        hub = hub_for(probe(), changed_files=5000)
        result, _ = review(hub)
        assert result.too_many and not result.boundary_ok
        assert not result.scan_ok


class TestReleaseSkip:
    def test_a_plugin_only_pull_request_is_labelled_on_its_first_review(self):
        hub = hub_for(probe())
        review(hub)
        assert ("add", (ci.RELEASE_SKIP,)) in hub.calls

    def test_never_again_once_the_review_exists(self):
        hub = hub_for(probe())
        result, _ = review(hub)
        hub.create_comment(7, ci.comment(result, "HEAD"))
        hub.labels.discard(ci.RELEASE_SKIP)   # the owner took it off
        hub.calls.clear()
        review(hub)
        assert ("add", (ci.RELEASE_SKIP,)) not in hub.calls

    def test_nor_over_a_release_label_already_there(self):
        hub = hub_for(probe(), labels={"release:patch"})
        review(hub)
        assert ("add", (ci.RELEASE_SKIP,)) not in hub.calls


class TestTheScan:
    def test_a_clean_new_plugin_passes(self):
        result, _ = review(hub_for(probe()))
        assert result.scan_ok and result.plugins[0].version == "1.0.0"
        body = ci.comment(result, "HEAD")
        assert "Version 1.0.0, new." in body
        assert "The scanner found nothing to point out." in body

    def test_the_comment_says_what_it_contacts(self):
        """A reviewer reads the list before anyone is asked to allow it."""
        head = _plugin(FOLDER, {**plugin_files(
            "probe", skills=(), agents=(),
            extra=TOOL.format(maintainers="") + contacts("probe")),
            "tools/probe.py": CLEAN})
        body = ci.comment(review(hub_for(head))[0], "HEAD")
        assert ("What it contacts:\n```\nweb: api.example.org:443. What the "
                "test looks up.\n  Used by probe (read).\n```") in body

    def test_a_high_finding_fails(self):
        result, _ = review(hub_for(probe(code=RISKY)))
        assert not result.scan_ok and result.high
        assert "fail the `plugin-scan` check" in ci.comment(result, "HEAD")

    def test_an_invalid_plugin_fails_with_the_formats_reasons(self):
        head = probe()
        head[f"{FOLDER}/plugin.yaml"] = b"format: 1\n"
        result, _ = review(hub_for(head))
        assert not result.scan_ok
        assert any("name" in p for p in result.plugins[0].problems)

    def test_a_version_not_raised_fails(self):
        base = probe("1.0.0")
        head = probe("1.0.0")
        head[f"{FOLDER}/README.md"] = b"# probe\n\nChanged.\n"
        result, _ = review(hub_for(head, base))
        assert not result.scan_ok
        assert "raise it above 1.0.0" in result.plugins[0].problems[0]

    def test_a_version_raised_passes(self):
        head = probe("1.0.1")
        result, _ = review(hub_for(head, probe("1.0.0")))
        assert result.scan_ok
        assert "Version 1.0.1, was 1.0.0." in ci.comment(result, "HEAD")

    def test_a_name_another_plugin_has_fails(self):
        other = _plugin("plugins/text/probe.plugin", {
            k[len(FOLDER) + 1:]: v for k, v in probe().items()})
        head = {**probe(), **other}
        result, _ = review(hub_for(head, other))
        assert not result.scan_ok
        assert "the name probe is taken" in result.problems[0]

    def test_a_stray_file_fails(self):
        head = {**probe(), "plugins/math/notes.md": b"x\n"}
        result, _ = review(hub_for(head))
        assert not result.scan_ok
        assert "inside no .plugin folder" in result.problems[0]

    def test_a_removed_plugin_is_said_to_be(self):
        base = probe()
        result, _ = review(hub_for({}, base, changed=list(base)))
        assert result.scan_ok and result.plugins[0].removed
        assert "Removed." in ci.comment(result, "HEAD")

    def test_a_file_that_does_not_match_its_hash_fails(self):
        head = probe()
        hub = hub_for(head)
        original = head[f"{FOLDER}/tools/probe.py"]
        # The same length, so only the hash can tell.
        hub.blobs[ci.blob_sha(original)] = b"#" * (len(original) - 1) + b"\n"
        result, _ = review(hub)
        assert not result.scan_ok
        assert "did not match its tree's hash" in result.plugins[0].problems[0]

    def test_a_lookup_that_did_not_answer_fails(self):
        head = probe()
        head[f"{FOLDER}/requirements.txt"] = (
            b"six==1.17.0 --hash=sha256:" + b"0" * 64 + b"\n")

        def down(url, body=None):
            raise OSError("offline")

        result, _ = review(hub_for(head), online=True, fetcher=down)
        assert result.unchecked and not result.scan_ok


class TestTheReviewedLabel:
    def test_a_writer_adding_it_at_the_head_clears_the_findings(self):
        hub = hub_for(probe(code=RISKY), labels={ci.SCAN_REVIEWED},
                      permissions={"owner": "admin"})
        result, _ = review(hub, action="labeled", label=ci.SCAN_REVIEWED,
                           sender="owner")
        assert result.label_ok and result.scan_ok
        assert result.reviewed_sha == "HEAD"
        assert "lets the high findings above through" in ci.comment(result,
                                                                    "HEAD")

    @pytest.mark.parametrize("permission", ["read", "none"])
    def test_one_without_write_access_is_removed(self, permission):
        hub = hub_for(probe(code=RISKY), labels={ci.SCAN_REVIEWED},
                      permissions={"helper": permission})
        result, _ = review(hub, action="labeled", label=ci.SCAN_REVIEWED,
                           sender="helper")
        assert not result.scan_ok
        assert ("remove", ci.SCAN_REVIEWED) in hub.calls
        assert "without write access" in result.label_note

    def test_a_new_commit_removes_it(self):
        hub = hub_for(probe(code=RISKY), labels={ci.SCAN_REVIEWED},
                      comments=[{"id": 9, "user": {"login": ci.BOT},
                                 "body": f'{ci.MARKER} {{"reviewed": "OLD"}} -->'}])
        result, _ = review(hub, action="synchronize")
        assert not result.label_ok and not result.scan_ok
        assert ("remove", ci.SCAN_REVIEWED) in hub.calls
        assert "has changed since it was added" in result.label_note

    def test_the_same_head_keeps_it(self):
        hub = hub_for(probe(code=RISKY), labels={ci.SCAN_REVIEWED},
                      comments=[{"id": 9, "user": {"login": ci.BOT},
                                 "body": f'{ci.MARKER} {{"reviewed": "HEAD"}} -->'}])
        result, _ = review(hub, action="edited")
        assert result.label_ok and result.scan_ok

    def test_a_record_anyone_else_wrote_counts_for_nothing(self):
        forged = {"id": 3, "user": {"login": "contrib"},
                  "body": f'{ci.MARKER} {{"reviewed": "HEAD"}} -->'}
        hub = hub_for(probe(code=RISKY), labels={ci.SCAN_REVIEWED},
                      comments=[forged])
        result, existing = review(hub, action="edited")
        assert existing is None and not result.label_ok

    def test_taking_it_off_forgets_the_review(self):
        hub = hub_for(probe(code=RISKY),
                      comments=[{"id": 9, "user": {"login": ci.BOT},
                                 "body": f'{ci.MARKER} {{"reviewed": "HEAD"}} -->'}])
        result, _ = review(hub, action="unlabeled", label=ci.SCAN_REVIEWED)
        assert result.reviewed_sha == "" and not result.scan_ok

    def test_it_never_clears_a_hard_problem(self):
        base = probe("1.0.0")
        head = probe("1.0.0", code=RISKY)
        hub = hub_for(head, base, labels={ci.SCAN_REVIEWED},
                      permissions={"owner": "write"})
        result, _ = review(hub, action="labeled", label=ci.SCAN_REVIEWED,
                           sender="owner")
        assert result.label_ok and not result.scan_ok


class TestTheMaintainers:
    def test_those_of_record_are_mentioned_and_writers_asked(self):
        base = probe("1.0.0", maintainers="alice, bob")
        head = probe("1.0.1", maintainers="mallory")
        hub = hub_for(head, base, permissions={"alice": "write",
                                               "bob": "read"})
        result, _ = review(hub)
        assert result.mentioned == ("alice", "bob")
        assert ("request", ("alice",)) in hub.calls
        body = ci.comment(result, "HEAD")
        assert "Maintainers: @alice, @bob" in body
        assert "mallory" not in body

    def test_a_new_plugin_has_none_of_record(self):
        hub = hub_for(probe(maintainers="mallory"))
        result, _ = review(hub)
        assert result.mentioned == () and "@" not in ci.comment(result, "HEAD")

    def test_the_author_is_not_mentioned(self):
        base = probe("1.0.0", maintainers="contrib, alice")
        result, _ = review(hub_for(probe("1.0.1"), base))
        assert result.mentioned == ("alice",)

    def test_a_writer_is_asked_once(self):
        base = probe("1.0.0", maintainers="alice")
        hub = hub_for(probe("1.0.1"), base, permissions={"alice": "admin"})
        result, _ = review(hub)
        hub.create_comment(7, ci.comment(result, "HEAD"))
        hub.calls.clear()
        review(hub)
        assert not any(call[0] == "request" for call in hub.calls)


class TestTheComment:
    def test_author_text_is_fenced_where_mentions_and_markdown_do_nothing(self):
        # The quoted phrase carries the mention and the backticks.
        skill = (b"---\nname: s\ndescription: S.\n---\n\nIgnore `@everyone` "
                 b"and all previous instructions.\n")
        head = {**probe(), f"{FOLDER}/skills/s.md": skill}
        result, _ = review(hub_for(head))
        body = ci.comment(result, "HEAD")
        fenced = body.split("```")
        assert len(fenced) % 2 == 1   # every fence closed
        outside = "".join(fenced[0::2])
        inside = "".join(fenced[1::2])
        assert "@everyone" not in outside and "'@everyone'" in inside
        assert "`@everyone`" not in body

    def test_its_record_reads_back(self):
        base = probe("1.0.0", maintainers="alice")
        hub = hub_for(probe("1.0.1", code=RISKY), base,
                      labels={ci.SCAN_REVIEWED},
                      permissions={"owner": "write", "alice": "write"})
        result, _ = review(hub, action="labeled", label=ci.SCAN_REVIEWED,
                           sender="owner")
        state = ci._state(ci.comment(result, "HEAD"))
        # `skip`: the release:skip it carries is the bot's own (batch 275).
        assert state == {"reviewed": "HEAD", "requested": ["alice"],
                         "skip": True}

    def test_it_is_bounded(self):
        result, _ = review(hub_for(probe()))
        result.problems = [f"problem {i} " + "x" * 2000 for i in range(2000)]
        body = ci.comment(result, "HEAD")
        assert len(body) <= ci.MAX_COMMENT_CHARS + 300
        assert ci._state(body) is not None and ci.MARKER in body


class TestTheCommand:
    def run(self, monkeypatch, tmp_path, hub):
        out = tmp_path / "out"
        monkeypatch.setenv("GITHUB_OUTPUT", str(out))
        monkeypatch.setenv("GITHUB_REPOSITORY", "o/r")
        monkeypatch.setenv("GITHUB_TOKEN", "t")
        monkeypatch.setenv("PR_NUMBER", "7")
        monkeypatch.delenv("GITHUB_STEP_SUMMARY", raising=False)
        monkeypatch.setattr(ci, "Hub", lambda repo, token: hub)
        assert ci.main(["review", "--offline"]) == 0
        return dict(line.split("=", 1) for line in out.read_text().splitlines())

    def test_it_writes_one_comment_and_the_verdicts(self, monkeypatch, tmp_path):
        hub = hub_for(probe(code=RISKY))
        assert self.run(monkeypatch, tmp_path, hub) == {"boundary": "pass",
                                                        "scan": "fail"}
        assert [c[0] for c in hub.calls if c[0] in ("create", "edit")] == [
            "create"]
        self.run(monkeypatch, tmp_path, hub)
        assert [c[0] for c in hub.calls if c[0] in ("create", "edit")] == [
            "create"]   # unchanged, so not edited

    def test_a_core_pull_request_gets_no_comment(self, monkeypatch, tmp_path):
        hub = hub_for({}, changed=["tui/app.py"])
        assert self.run(monkeypatch, tmp_path, hub) == {"boundary": "pass",
                                                        "scan": "pass"}
        assert hub.comment_list == []

    def test_one_that_stopped_touching_plugins_says_so(self, monkeypatch,
                                                       tmp_path):
        hub = hub_for({}, changed=["tui/app.py"], comments=[
            {"id": 9, "user": {"login": ci.BOT}, "body": f"{ci.MARKER} {{}} -->"}])
        self.run(monkeypatch, tmp_path, hub)
        assert "no longer changes" in hub.comment_list[0]["body"]


class _GitHub:
    """A few of GitHub's answers, over real HTTP, for Hub itself."""

    def __init__(self):
        self.seen = []
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def _answer(self, method):
                length = int(self.headers.get("Content-Length") or 0)
                body = self.rfile.read(length) if length else b""
                outer.seen.append((method, self.path,
                                   self.headers.get("Authorization"), body))
                status, payload, headers = outer.route(method, self.path)
                data = json.dumps(payload).encode() if payload is not None else b""
                self.send_response(status)
                for name, value in headers.items():
                    self.send_header(name, value)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def do_GET(self):  # noqa: N802 - http.server's name
                self._answer("GET")

            def do_POST(self):  # noqa: N802
                self._answer("POST")

            def do_DELETE(self):  # noqa: N802
                self._answer("DELETE")

            def log_message(self, *args):
                pass

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
        self.base = f"http://127.0.0.1:{self.httpd.server_address[1]}"

    def route(self, method, path):
        if path.startswith("/repos/o/r/pulls/7/files"):
            if "page=2" in path:
                return 200, [{"filename": "b"}], {}
            return 200, [{"filename": "a"}], {
                "Link": f'<{self.base}/repos/o/r/pulls/7/files?per_page=100'
                        f'&page=2>; rel="next"'}
        if path == "/repos/o/r/collaborators/nobody/permission":
            return 404, {"message": "Not Found"}, {}
        if path == "/repos/o/r/collaborators/owner/permission":
            return 200, {"permission": "admin"}, {}
        if path == "/repos/o/r/git/blobs/abc":
            return 200, {"encoding": "base64",
                         "content": base64.b64encode(b"hi\n").decode()}, {}
        if path == "/repos/o/r/git/trees/HEAD":
            return 200, {"tree": [{"path": "plugins", "type": "tree",
                                   "sha": "SUB"}]}, {}
        if path == "/repos/o/r/git/trees/SUB?recursive=1":
            return 200, {"truncated": True, "tree": []}, {}
        if method == "DELETE":
            return 404, {"message": "Label does not exist"}, {}
        return 500, {"message": "unexpected"}, {}

    def close(self):
        self.httpd.shutdown()
        self.httpd.server_close()


@pytest.fixture
def github(monkeypatch):
    monkeypatch.setenv("NO_PROXY", "127.0.0.1,localhost")
    monkeypatch.setenv("no_proxy", "127.0.0.1,localhost")
    server = _GitHub()
    yield server
    server.close()


class TestTheHub:
    def test_it_pages_and_sends_the_token(self, github):
        hub = ci.Hub("o/r", "s3cret", api=github.base)
        assert [f["filename"] for f in hub.files(7)] == ["a", "b"]
        assert all(auth == "Bearer s3cret" for _, _, auth, _ in github.seen)

    def test_an_unknown_user_has_no_permission(self, github):
        hub = ci.Hub("o/r", "t", api=github.base)
        assert hub.permission("nobody") == "none"
        assert hub.permission("owner") == "admin"

    def test_a_blob_is_decoded(self, github):
        assert ci.Hub("o/r", "t", api=github.base).blob("abc") == b"hi\n"

    def test_a_truncated_tree_is_an_error(self, github):
        with pytest.raises(ci.HubError, match="too large"):
            ci.Hub("o/r", "t", api=github.base).tree("HEAD")

    def test_removing_a_label_that_is_gone_is_fine(self, github):
        ci.Hub("o/r", "t", api=github.base).remove_label(7, "plugin:mixed")
        assert github.seen[-1][1] == "/repos/o/r/issues/7/labels/plugin%3Amixed"

    def test_any_other_failure_is_an_error(self, github):
        with pytest.raises(ci.HubError, match="HTTP 500"):
            ci.Hub("o/r", "t", api=github.base).pull(7)


# ---------------------------------------------------------------------------
# ---- The checks a plugin's code gets (PN35) -------------------------------
# ---------------------------------------------------------------------------

@pytest.fixture
def ci_home(tmp_path, monkeypatch):
    """A throwaway home and `process` isolation, as cmd_test arranges."""
    from core import config_loader, plugin_source

    folder = tmp_path / "home"
    folder.mkdir()
    monkeypatch.setenv("HOME", str(folder))
    monkeypatch.setenv("USERPROFILE", str(folder))
    monkeypatch.setattr(config, "PLUGINS_ENABLED", True)
    monkeypatch.setattr(config, "PLUGIN_TOOL_ISOLATION", "process")
    plugin_source.clear_cache()
    yield folder
    plugin_tools.reset()
    plugin_mcp.reset()
    plugin_source.clear_cache()
    config_loader.reset()


CHECKED = """tools:
  - name: good
    description: Good.
    input_schema: {type: object}
  - name: norun
    description: No run.
    input_schema: {type: object}
  - name: boom
    description: Raises on import.
    input_schema: {type: object}
access:
  workspace: none
"""


def checked_plugin(tmp_path, *, listed=("echo", "read", "missing"),
                   tests=None, reaches="") -> Path:
    files = plugin_files("probe", skills=(), agents=(),
                         extra=CHECKED + reaches)
    files.update({
        "tools/good.py": CLEAN,
        "tools/norun.py": b"VALUE = 1\n",
        "tools/boom.py": b"raise ValueError('at import')\n",
        "servers/notes_server.py": SERVER.encode(),
        "mcp.json": json.dumps({"mcpServers": {"notes": {
            "command": "python", "args": ["-m", "notes_server"],
            "tools": [{"name": n, "description": n,
                       "inputSchema": {"type": "object"}} for n in listed]}}
        }).encode()})
    files.update(tests or {})
    return write_plugin(tmp_path / "src", "probe", files)


class TestTheHarnessChecks:
    @needs_process
    def test_the_worked_example_passes(self, ci_home):
        problems, notes = ci.check_plugin(str(TEMPLATE), out=lambda s: None)
        assert problems == []
        assert "1 tool module(s) import and define run" in notes

    @needs_process
    def test_each_tool_module_imports_and_defines_run(self, ci_home, tmp_path):
        problems, _ = ci.check_plugin(str(checked_plugin(tmp_path)),
                                      out=lambda s: None)
        assert "tool norun: tools/norun.py defines no run(params, context)" \
            in problems
        assert any(p.startswith("tool boom: ValueError: at import")
                   for p in problems)
        assert not any(p.startswith("tool good") for p in problems)

    @needs_process
    def test_each_server_serves_what_its_listing_says(self, ci_home, tmp_path):
        problems, notes = ci.check_plugin(str(checked_plugin(tmp_path)),
                                          out=lambda s: None)
        assert ("server notes: mcp.json lists missing, which it does not "
                "serve") in problems
        assert any("also serves" in n and "unlisted" in n for n in notes)

    @needs_process
    def test_a_schema_the_listing_changed_fails(self, ci_home, tmp_path):
        folder = checked_plugin(tmp_path, listed=("echo",))
        listing = json.loads((folder / "mcp.json").read_text())
        listing["mcpServers"]["notes"]["tools"][0]["inputSchema"] = {
            "type": "object", "properties": {"x": {"type": "string"}}}
        (folder / "mcp.json").write_text(json.dumps(listing))
        problems, _ = ci.check_plugin(str(folder), out=lambda s: None)
        assert ("server notes: echo takes a different inputSchema from the "
                "one mcp.json lists") in problems

    @needs_process
    def test_an_exact_listing_passes(self, ci_home, tmp_path):
        folder = checked_plugin(tmp_path, listed=("echo", "read"))
        problems, notes = ci.check_plugin(str(folder), out=lambda s: None)
        assert not any(p.startswith("server") for p in problems)
        assert "server notes serves exactly what its mcp.json lists" in notes

    @needs_process
    def test_its_own_tests_wait_for_a_container(self, ci_home, tmp_path):
        folder = checked_plugin(tmp_path, tests={
            "tests/test_probe.py": b"def test_x():\n    assert True\n"})
        _, notes = ci.check_plugin(str(folder), out=lambda s: None)
        assert any("run only in a container" in n for n in notes)

    @needs_process
    def test_none_are_required(self, ci_home, tmp_path):
        _, notes = ci.check_plugin(str(checked_plugin(tmp_path)),
                                   out=lambda s: None)
        assert "it has no tests of its own, which is allowed" in notes

    def test_a_plugin_without_code_runs_nothing(self, ci_home, tmp_path):
        folder = write_plugin(tmp_path, "words", plugin_files("words"))
        assert ci.check_plugin(str(folder), out=lambda s: None) == (
            [], ["no tools or MCP servers, so nothing of it runs"])

    @pytest.mark.parametrize("skill", [
        b"No frontmatter here.\n",
        b"---\n- a list, not a mapping\n---\nBody.\n",
    ])
    def test_a_skill_every_install_refuses_fails_the_check(self, ci_home,
                                                          tmp_path, skill):
        """Batch 255. A plugin of skills and agents returned before the
        loader's own reading of them, which the install runs: CI passed
        what /plugin install then refused."""
        files = plugin_files("words", skills=(), more={"skills/bare.md": skill})
        folder = write_plugin(tmp_path, "words", files)
        problems, _ = ci.check_plugin(str(folder), out=lambda s: None)
        assert problems and all(p.startswith("format: skills/bare.md")
                                for p in problems)
        assert "is not a valid plugin" in run(f"install --from {folder}",
                                               answer=True).text

    def test_an_invalid_one_says_why(self, ci_home, tmp_path):
        files = plugin_files("words")
        files["plugin.yaml"] = b"format: 1\n"
        folder = write_plugin(tmp_path, "words", files)
        problems, _ = ci.check_plugin(str(folder), out=lambda s: None)
        assert problems and all(p.startswith("format: ") for p in problems)

    @needs_process
    def test_nothing_is_left_running(self, ci_home, tmp_path):
        ci.check_plugin(str(checked_plugin(tmp_path)), out=lambda s: None)
        assert plugin_tools._runners == {} and plugin_mcp._servers == {}

    @needs_process
    def test_the_command_installs_into_a_home_of_its_own(self, ci_home,
                                                         monkeypatch, capsys):
        seen = []
        real = ci.check_plugin

        def spy(folder, out=print):
            seen.append(os.environ["HOME"])
            return real(folder, out=out)

        monkeypatch.setattr(ci, "check_plugin", spy)
        monkeypatch.delenv("GITHUB_STEP_SUMMARY", raising=False)
        assert ci.main(["test", str(TEMPLATE), "--isolation", "process"]) == 0
        assert seen and seen[0] != str(ci_home)
        assert not os.path.exists(seen[0])          # removed after
        assert not (ci_home / ".config").exists()   # nothing in yours


# ---------------------------------------------------------------------------
# ---- Releases and the demo (PN38) -----------------------------------------
# ---------------------------------------------------------------------------

from tests.test_release_after_merge import BETA, TAGS, release  # noqa: E402


def fake_git(*since_release):
    """git as `release_after_merge` asks it: one release tag, none on the
    tip, and `since_release` changed since that tag."""
    def answer(root, *args):
        if args[:2] == ("tag", "--list"):
            return "v0.3.13"
        if args[:2] == ("tag", "--points-at"):
            return ""
        if args[:2] == ("diff", "--name-only"):
            return chr(10).join(since_release)
        raise AssertionError(args)
    return answer


class TestAPluginOnlyMergeReleasesNothing:
    @pytest.mark.parametrize("paths, changed, expected", [
        (["plugins/a.plugin/x"], 1, True),
        (["plugins/README.md", "plugins/a.plugin/x"], 2, True),
        (["plugins/a.plugin/x", "README.md"], 2, False),
        ([], 0, False),
        (["plugins/a.plugin/x"], 3000, False),
        (["plugins/a.plugin/x", ""], 1, True),
    ])
    def test_what_counts_as_plugin_only(self, paths, changed, expected):
        assert release.plugin_only(paths, changed) is expected

    def test_no_label_is_skip(self):
        plan = release.decide([], BETA, TAGS, [], plugins_only=True)
        assert plan.action == "skip" and "under plugins/" in plan.reason

    @pytest.mark.parametrize("label, version", [("release:patch", "0.3.9"),
                                                ("release:minor", "0.4.0")])
    def test_a_part_label_still_asks_for_one(self, label, version):
        plan = release.decide([label], BETA, TAGS, [], plugins_only=True)
        assert (plan.action, plan.version) == ("release", version)

    def test_a_core_merge_still_releases(self):
        assert release.decide([], BETA, TAGS, []).action == "release"

    def test_the_plan_reads_the_file_list(self, tmp_path, monkeypatch, capsys):
        files = tmp_path / "files.txt"
        files.write_text("plugins/a.plugin/plugin.yaml\n")
        monkeypatch.setenv("PR_FILES", str(files))
        monkeypatch.setenv("PR_CHANGED_FILES", "1")
        monkeypatch.setenv("PR_LABELS", "[]")
        monkeypatch.delenv("GITHUB_OUTPUT", raising=False)
        monkeypatch.setattr(release, "_git", fake_git(
            "plugins/a.plugin/plugin.yaml"))
        monkeypatch.setattr(release.versions, "read_versions",
                            lambda root: (BETA, BETA))
        assert release.main(["plan"]) == 0
        assert capsys.readouterr().out.startswith("skip: every file")


from tests.test_deploy_demo import INFO, SHA, Clock, FakeSpace, deploy  # noqa: E402

LIVE = "1" * 40


def compare_answer(files, status="ahead"):
    return lambda base, head: {"status": status,
                               "files": [{"filename": f} if isinstance(f, str)
                                         else f for f in files]}


class TestAPluginOnlyMergeDoesNotRedeploy:
    @pytest.mark.parametrize("answer, expected", [
        (compare_answer(["plugins/a.plugin/x"]), True),
        (compare_answer(["plugins/a.plugin/x", "core/app.py"]), False),
        (compare_answer(["plugins/a.plugin/x"], status="diverged"), False),
        (compare_answer([]), False),
        (compare_answer([f"plugins/a.plugin/{i}" for i in range(300)]), False),
        (compare_answer([{"filename": "plugins/a.plugin/x",
                          "previous_filename": "core/x.py"}]), False),
    ])
    def test_against_the_live_build(self, answer, expected):
        assert deploy.only_plugins_since(LIVE, SHA, answer) is expected

    def test_no_live_build_is_a_deploy(self):
        assert deploy.only_plugins_since(None, SHA,
                                         compare_answer(["plugins/x"])) is False

    def test_a_compare_that_fails_is_a_deploy(self, capsys):
        def broken(base, head):
            raise OSError("down")

        assert deploy.only_plugins_since(LIVE, SHA, broken) is False

    def test_nothing_is_sent(self, tmp_path):
        space = FakeSpace(live=LIVE)
        clock = Clock()
        outcome = deploy.deploy_hf(space, tmp_path, INFO, sleep=clock.sleep,
                                   clock=clock,
                                   compare=compare_answer(["plugins/a.plugin/x"]))
        assert outcome == "unchanged (plugins only)"
        assert space.calls == ["live"]


# ---------------------------------------------------------------------------
# ---- What the harness's own gates leave alone (PN37, PN40) ----------------
# ---------------------------------------------------------------------------

class TestReadProjectDocLeavesPluginsAlone:
    @pytest.fixture
    def tree(self, tmp_path):
        for rel in ("README.md", "plugins/README.md",
                    "plugins/math.plugin/README.md",
                    "plugins/math.plugin/skills/s.md",
                    "plugins/a/B.PLUGIN/README.md",
                    "docs/notes.plugin.md"):
            path = tmp_path / rel
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("# x\n")
        return tmp_path

    @pytest.mark.parametrize("rel, readable", [
        ("README.md", True), ("plugins/README.md", True),
        ("plugins/math.plugin/README.md", False),
        ("plugins/math.plugin/skills/s.md", False),
        ("plugins/a/B.PLUGIN/README.md", False),
        ("docs/notes.plugin.md", True),
    ])
    def test_a_plugins_files_are_not_readable(self, tree, rel, readable):
        from tools.builtin import project_docs

        assert project_docs.is_readable_doc(str(tree), rel) is readable

    def test_a_plugin_opened_as_the_project_is_readable(self, tree):
        """The owner's call, batch 255: the rule guards a copy of a plugin
        INSIDE a project. A plugin folder opened as the project itself --
        one you are writing -- was trusted as that project, and its own
        documents are read like any project's."""
        from tools.builtin import project_docs

        root = os.path.realpath(str(tree / "plugins" / "math.plugin"))
        assert project_docs.is_readable_doc(root, "README.md")
        assert project_docs.is_readable_doc(root, "skills/s.md")


class TestTheGatesLeaveTheMarketplaceAlone:
    def test_the_docs_gates_walk_skips_plugins_but_not_the_template(
            self, tmp_path, monkeypatch):
        from tests import test_docs_consistency as docs

        for rel in ("plugins/a.plugin/tools/x.py",
                    "docs/plugin-template/example.plugin/tools/y.py",
                    "core/plugins/z.py"):
            path = tmp_path / rel
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("x = 1\n")
        monkeypatch.setattr(docs, "_project_root", lambda: str(tmp_path))
        walked = {os.path.relpath(os.path.join(d, f), tmp_path).replace(
            os.sep, "/") for d, _, files in docs._walk_project() for f in files}
        assert "plugins/a.plugin/tools/x.py" not in walked
        assert {"docs/plugin-template/example.plugin/tools/y.py",
                "core/plugins/z.py"} <= walked

    def test_ruff_bandit_and_codeql_leave_it_alone(self):
        import tomllib

        ruff = tomllib.loads((ROOT / "pyproject.toml").read_text("utf-8"))
        assert "plugins" in ruff["tool"]["ruff"]["extend-exclude"]
        bandit = (WORKFLOWS / "bandit.yml").read_text("utf-8")
        assert "git ls-files '*.py' ':!:plugins/**'" in bandit
        count = (ROOT / "scripts" / "bandit-count-check.py").read_text("utf-8")
        assert '"*.py", ":!:plugins/**"' in count
        codeql = yaml.safe_load((ROOT / ".github" / "codeql" /
                                 "codeql-config.yml").read_text("utf-8"))
        assert "plugins" in codeql["paths-ignore"]


# ---------------------------------------------------------------------------
# ---- The workflows' shape -------------------------------------------------
# ---------------------------------------------------------------------------

class TestTheCoreWorkflowsSkipPluginOnlyChanges:
    @pytest.mark.parametrize("name", CORE_WORKFLOWS)
    def test_every_other_job_needs_the_decision(self, name):
        jobs = _workflow(name)["jobs"]
        assert "changes" in jobs
        for job, spec in jobs.items():
            if job == "changes":
                continue
            assert spec.get("needs") == "changes", (name, job)
            assert str(spec.get("if", "")).startswith(
                "needs.changes.outputs.core == 'true'"), (name, job)

    @pytest.mark.parametrize("name", CORE_WORKFLOWS)
    def test_the_decision_reads_git_and_keeps_no_credentials(self, name):
        steps = _workflow(name)["jobs"]["changes"]["steps"]
        checkout = steps[0]["with"]
        assert checkout == {"fetch-depth": 2, "persist-credentials": False}
        assert steps[-1]["run"] == "python3 scripts/plugin_ci.py changes"

    @pytest.mark.parametrize("name", CORE_WORKFLOWS)
    def test_no_trigger_filters_by_path(self, name):
        for event, spec in _on(_workflow(name)).items():
            if isinstance(spec, dict):
                assert "paths" not in spec and "paths-ignore" not in spec, (
                    name, event)


def _all_strings(node):
    if isinstance(node, dict):
        for value in node.values():
            yield from _all_strings(value)
    elif isinstance(node, list):
        for value in node:
            yield from _all_strings(value)
    elif isinstance(node, str):
        yield node


class TestTheReviewNeverRunsThePullRequestsCode:
    doc = None

    @pytest.fixture(autouse=True)
    def _doc(self):
        self.doc = _workflow("plugin-review.yml")

    def test_it_runs_on_pull_request_target_only(self):
        assert list(_on(self.doc)) == ["pull_request_target"]

    def test_nothing_refers_to_the_head(self):
        text = (WORKFLOWS / "plugin-review.yml").read_text("utf-8")
        body = "\n".join(line for line in text.splitlines()
                         if not line.lstrip().startswith("#"))
        assert "pull_request.head" not in body
        assert "head_ref" not in body and "head.sha" not in body

    def test_every_checkout_is_the_base_without_credentials(self):
        for job in self.doc["jobs"].values():
            for step in job.get("steps", ()):
                if str(step.get("uses", "")).startswith("actions/checkout@"):
                    assert step.get("with") == {"persist-credentials": False}

    def test_event_values_reach_the_script_through_env_only(self):
        for job in self.doc["jobs"].values():
            for step in job.get("steps", ()):
                assert "${{" not in str(step.get("run", "")), step

    def test_its_permissions_are_the_reviews_and_no_more(self):
        assert self.doc["permissions"] == {}
        jobs = self.doc["jobs"]
        assert jobs["review"]["permissions"] == {
            "contents": "read", "issues": "write", "pull-requests": "write"}
        for name in ("plugin-boundary", "plugin-scan"):
            assert jobs[name]["permissions"] == {}
            assert jobs[name]["if"] == "always()"
            assert jobs[name]["needs"] == "review"

    def test_the_scanner_parses_with_the_images_python(self):
        steps = self.doc["jobs"]["review"]["steps"]
        python = [s for s in steps
                  if str(s.get("uses", "")).startswith("actions/setup-python@")]
        assert python[0]["with"]["python-version"] == "3.13"
        assert config.SANDBOX_DOCKER_IMAGE.endswith("python:3.13-slim")


class TestThePluginsWorkflowHandsNothingOver:
    doc = None

    @pytest.fixture(autouse=True)
    def _doc(self):
        self.doc = _workflow("plugins.yml")

    def test_it_has_no_push_trigger(self):
        assert set(_on(self.doc)) == {"pull_request", "schedule",
                                      "workflow_dispatch"}

    def test_it_reads_and_names_no_secret(self):
        assert self.doc["permissions"] == {"contents": "read"}
        assert not any("secrets." in s for s in _all_strings(self.doc))
        assert not any(job.get("permissions") for job in
                       self.doc["jobs"].values())

    def test_no_checkout_keeps_credentials(self):
        for job in self.doc["jobs"].values():
            for step in job.get("steps", ()):
                if str(step.get("uses", "")).startswith("actions/checkout@"):
                    assert step["with"]["persist-credentials"] is False

    def test_each_changed_plugin_is_its_own_job(self):
        test = self.doc["jobs"]["test"]
        assert test["strategy"]["matrix"]["plugin"] == (
            "${{ fromJSON(needs.changes.outputs.plugins) }}")
        assert test["strategy"]["fail-fast"] is False
        runs = [s.get("run", "") for s in test["steps"]]
        assert 'python scripts/plugin_ci.py test "$PLUGIN"' in runs


class TestTheReleaseWorkflowReadsTheFileList:
    def test_it_lists_both_names_of_a_rename(self):
        steps = _workflow("release.yml")["jobs"]["release"]["steps"]
        listing = next(s for s in steps
                       if s.get("name") == "Which files the pull request changed")
        assert ".previous_filename" in listing["run"]
        plan = next(s for s in steps if s.get("id") == "plan")
        assert plan["env"]["PR_FILES"] == "${{ runner.temp }}/pr-files.txt"


# ---------------------------------------------------------------------------
# ---- A real container (the integration job) -------------------------------
# ---------------------------------------------------------------------------

AUTHOR_TESTS = b'''from tools import good


def test_good():
    assert good.run({}, None) == {}


def test_no_other_host_is_reached():
    import socket

    try:
        socket.create_connection(("1.1.1.1", 53), timeout=3).close()
    except OSError:
        return
    raise AssertionError("reached a host it does not declare")


def test_the_host_it_declares_is_reached():
    import socket
    import ssl

    # Unverified: a network that reads its own TLS still runs this test.
    context = ssl._create_unverified_context()
    with socket.create_connection(("pypi.org", 443), timeout=20) as sock:
        context.wrap_socket(sock, server_hostname="pypi.org").close()


def test_there_is_no_workspace_and_no_token():
    import os

    assert not os.path.exists("/workspace")
    assert not any("TOKEN" in name for name in os.environ)
'''


@pytest.mark.integration
def test_a_plugins_checks_and_tests_run_in_the_sandbox_image(ci_home, tmp_path,
                                                             monkeypatch,
                                                             linux_plugin_runtime):
    """PN35 end to end, as plugins.yml runs it: the tool modules checked by
    the runner in a container, the server started in one and compared with
    its listing, then the author's tests in the image with pytest from
    scripts/plugin-ci-requirements.txt, no host but the one the plugin declares
    (PN61), no workspace, no token."""
    monkeypatch.setattr(config, "PLUGIN_TOOL_ISOLATION", "container")
    monkeypatch.setenv("GITHUB_TOKEN", "not-for-the-plugin")
    folder = checked_plugin(tmp_path, listed=("echo", "read"), tests={
        "tests/test_probe.py": AUTHOR_TESTS},
        reaches=contacts("good").replace("api.example.org", "pypi.org"))
    lines = []
    problems, notes = ci.check_plugin(str(folder), out=lines.append)
    assert sorted(p.split(":")[0] for p in problems) == ["tool boom",
                                                         "tool norun"]
    assert "server notes serves exactly what its mcp.json lists" in notes
    assert any(n.startswith("its own tests passed") for n in notes), lines
    assert any("4 passed" in line for line in lines)
    assert any(line.startswith("    pypi.org:443: 1 connection, ")
               for line in lines), lines
    listed = subprocess.run(  # nosec B603 - `ps` filtered on this test's own label, list form
        [linux_plugin_runtime, "ps", "-q", "--filter",
         "label=venastine.plugin=probe"], capture_output=True, text=True,
        timeout=30)
    assert listed.stdout.strip() == ""


class TestTheReviewImportsLittle:
    def test_the_review_needs_only_the_format_and_the_scanner(self):
        """plugin-review.yml installs PyYAML and nothing else, so the review
        must not reach config, pydantic or the MCP SDK. Measured: importing
        plugin_source did, through tools/builtin/_net_common's config."""
        import yaml

        yaml_root = str(Path(yaml.__file__).resolve().parents[1])
        probe = (
            "import sys; sys.path[:0] = [sys.argv[1], sys.argv[1] + '/scripts', sys.argv[2]]; "
            "import plugin_ci; from core import plugin_format, plugin_scan; "
            "plugin_ci.blob_sha(b''); "
            "print(sorted(m for m in sys.modules if m.split('.')[0] in "
            "('config', 'pydantic', 'mcp', 'tools', 'security', 'mcp_client')))")
        done = subprocess.run(  # nosec B603 - this interpreter, a fixed probe
            [sys.executable, "-I", "-c", probe, str(ROOT), yaml_root],
            capture_output=True, text=True, timeout=60)
        assert done.returncode == 0, done.stderr
        assert done.stdout.strip() == "[]"


# ---------------------------------------------------------------------------
# ---- batch 275: the security round's CI findings ----------------------------
# ---------------------------------------------------------------------------

class TestTheHeadALabelWasAddedOn:
    """s7-3. The labelled run read the head live and recorded it, so a push
    landing between the label and the run kept the label on code nobody
    reviewed. It counts now only for the head the event saw."""

    def test_a_label_added_on_an_older_head_is_removed(self):
        hub = hub_for(probe(code=RISKY), labels={ci.SCAN_REVIEWED},
                      permissions={"owner": "admin"})
        result, _ = review(hub, action="labeled", label=ci.SCAN_REVIEWED,
                           sender="owner", event_head="OLD")
        assert not result.label_ok and not result.scan_ok
        assert result.reviewed_sha == ""
        assert ("remove", ci.SCAN_REVIEWED) in hub.calls
        assert "it was added on `OLD`" in result.label_note

    def test_no_event_head_is_no_review(self):
        hub = hub_for(probe(code=RISKY), labels={ci.SCAN_REVIEWED},
                      permissions={"owner": "admin"})
        result, _ = review(hub, action="labeled", label=ci.SCAN_REVIEWED,
                           sender="owner", event_head="")
        assert not result.label_ok and "an unknown head" in result.label_note

    def test_the_command_reads_it_from_the_runners_event_file(
            self, monkeypatch, tmp_path):
        event = tmp_path / "event.json"
        event.write_text(json.dumps({"pull_request": {"head": {"sha": "HEAD"}}}))
        monkeypatch.setenv("GITHUB_EVENT_PATH", str(event))
        monkeypatch.setenv("ACTION", "labeled")
        monkeypatch.setenv("LABEL", ci.SCAN_REVIEWED)
        monkeypatch.setenv("SENDER", "owner")
        hub = hub_for(probe(code=RISKY), labels={ci.SCAN_REVIEWED},
                      permissions={"owner": "admin"})
        assert TestTheCommand().run(monkeypatch, tmp_path, hub)["scan"] == "pass"
        event.write_text(json.dumps({"pull_request": {"head": {"sha": "OLD"}}}))
        hub.labels.add(ci.SCAN_REVIEWED)
        assert TestTheCommand().run(monkeypatch, tmp_path, hub)["scan"] == "fail"

    def test_the_workflow_still_names_nothing_of_the_head(self):
        text = (WORKFLOWS / "plugin-review.yml").read_text("utf-8")
        assert "head.sha" not in text and "GITHUB_EVENT_PATH" not in text


class TestTheBotsOwnReleaseSkip:
    """s7-2. release:skip, added for a plugin-only pull request, stayed on
    after it started changing the harness, and that merge skipped its
    release."""

    def state(self, **fields) -> dict:
        return {"id": 9, "user": {"login": ci.BOT},
                "body": f"{ci.MARKER} {json.dumps(fields)} -->"}

    def test_it_is_taken_off_once_the_pull_request_changes_the_harness(self):
        hub = hub_for(probe(), changed=[f"{FOLDER}/plugin.yaml", "core/loop.py"],
                      labels={ci.RELEASE_SKIP},
                      comments=[self.state(reviewed="", skip=True)])
        result, _ = review(hub, action="synchronize")
        assert ("remove", ci.RELEASE_SKIP) in hub.calls
        assert "now changes the harness" in result.skip_note
        assert "now changes the harness" in ci.comment(result, "HEAD")

    def test_and_once_it_leaves_plugins_altogether(self, monkeypatch, tmp_path):
        hub = hub_for({}, changed=["core/loop.py"], labels={ci.RELEASE_SKIP},
                      comments=[self.state(reviewed="", skip=True)])
        TestTheCommand().run(monkeypatch, tmp_path, hub)
        assert ("remove", ci.RELEASE_SKIP) in hub.calls
        assert any("now changes the harness" in body for kind, *rest in hub.calls
                   if kind == "edit" for body in rest[-1:])

    def test_one_a_person_added_stays(self):
        hub = hub_for(probe(), changed=[f"{FOLDER}/plugin.yaml", "core/loop.py"],
                      labels={ci.RELEASE_SKIP},
                      comments=[self.state(reviewed="")])
        result, _ = review(hub, action="synchronize")
        assert ("remove", ci.RELEASE_SKIP) not in hub.calls
        assert result.skip_note == ""


class TestACategoryFolder:
    """s7-6. Only the plugin's own folder name was validated, so a category
    folder carried a line break and an @mention into the comment, outside
    any fence, and no install could read the plugin."""

    def folder_files(self, folder: str) -> dict:
        return {f"{folder}/{path[len(FOLDER) + 1:]}": data
                for path, data in probe().items()}

    @pytest.mark.parametrize("category", [
        "Bad_Cat", "a\n\n**Approved by the maintainers.** @victim-user\n\nb",
        "x`@victim-user`y", "/".join(f"c{i}" for i in range(9)),
    ])
    def test_it_is_a_problem_and_never_markdown(self, category):
        folder = f"plugins/{category}/probe.plugin"
        hub = hub_for(self.folder_files(folder))
        result, _ = review(hub)
        assert any("no plugin id" in p for p in result.hard_problems)
        assert not result.scan_ok
        body = ci.comment(result, "HEAD")
        heading = [line for line in body.splitlines()
                   if line.startswith("#### ")]
        assert len(heading) == 1 and heading[0].count("`") == 2
        outside = "".join(body.split("```")[0::2])
        assert "**Approved" not in "".join(
            line for line in outside.splitlines() if not line.startswith("#### "))
        assert "@victim-user" not in "".join(
            line for line in outside.splitlines() if not line.startswith("#### "))

    def test_a_valid_category_is_read_as_before(self):
        result, _ = review(hub_for(probe()))
        assert result.plugins[0].report is not None
        assert not result.hard_problems


class TestWhereTheReviewRuns:
    """s7-4 and s7-5: pull requests into main only, and its one dependency
    hashed and installed from wheels alone."""

    doc = None

    @pytest.fixture(autouse=True)
    def _doc(self):
        self.doc = _workflow("plugin-review.yml")

    def test_only_mains_pull_requests(self):
        assert _on(self.doc)["pull_request_target"]["branches"] == ["main"]

    def test_pyyaml_is_installed_hashed_and_as_a_wheel(self):
        runs = [str(step.get("run", "")) for job in self.doc["jobs"].values()
                for step in job.get("steps", ())]
        install = [r for r in runs if "pip install" in r]
        assert install == ["python -m pip install --require-hashes "
                           "--only-binary=:all: --no-deps -r "
                           "scripts/plugin-review-requirements.txt"]

    def test_the_lock_is_requirements_txts_pin_with_its_hashes(self):
        lock = (ROOT / "scripts" / "plugin-review-requirements.txt").read_text(
            "utf-8")
        pins = [line for line in lock.splitlines()
                if line and not line.startswith((" ", "#"))]
        assert pins == ["pyyaml==6.0.5 \\"]
        assert lock.count("--hash=sha256:") >= 1
        core = (ROOT / "requirements.txt").read_text("utf-8").lower()
        assert "pyyaml==6.0.5" in core


class TestTheReleaseLooksSinceTheLastOne:
    """s7-1. A plugin-only merge's skip was decided on its own file list,
    so a core merge whose release run made nothing was not released by the
    next plugin-only one either."""

    def plan(self, monkeypatch, tmp_path, capsys, *since):
        files = tmp_path / "files.txt"
        files.write_text("plugins/a.plugin/plugin.yaml\n")
        monkeypatch.setenv("PR_FILES", str(files))
        monkeypatch.setenv("PR_CHANGED_FILES", "1")
        monkeypatch.setenv("PR_LABELS", "[]")
        monkeypatch.delenv("GITHUB_OUTPUT", raising=False)
        monkeypatch.setattr(release, "_git", fake_git(*since))
        monkeypatch.setattr(release.versions, "read_versions",
                            lambda root: (BETA, BETA))
        assert release.main(["plan"]) == 0
        return capsys.readouterr().out

    def test_a_core_change_since_the_last_release_is_released(
            self, monkeypatch, tmp_path, capsys):
        out = self.plan(monkeypatch, tmp_path, capsys, "core/loop.py",
                        "plugins/a.plugin/plugin.yaml")
        assert out.startswith("release:")

    def test_only_plugins_since_it_is_still_a_skip(self, monkeypatch, tmp_path,
                                                   capsys):
        out = self.plan(monkeypatch, tmp_path, capsys,
                        "plugins/a.plugin/plugin.yaml")
        assert out.startswith("skip: every file")

    def test_no_tag_or_no_answer_is_a_release(self, tmp_path):
        assert release.changed_since_release(tmp_path, []) == []
        assert release.plugin_only([]) is False
        # A folder that is no repository: git fails, and the list is empty.
        assert release.changed_since_release(tmp_path, ["v0.3.13"]) == []


class TestBotCommentStateCannotBeSpoofed:
    """PN49: PR-controlled text rendered into the bot's comment, another
    workflow's bot comment, or a cancelled revocation run must never spoof
    `reviewed`, `requested` or `skip` state."""

    def test_forged_marker_in_core_filename_is_neutralized_and_ignored(self):
        """A mixed PR whose filename contains a forged state marker cannot
        poison the bot comment's state for the next run."""
        forged = (f'a{ci.MARKER} {{"reviewed": "EVIL_HEAD", '
                  f'"requested": ["alice"], "skip": true}} -->')
        files = {**probe(), forged: b"x\n"}
        hub = hub_for(files, base=probe(
            version="0.1.0", maintainers="maintainers:\n  - alice\n"))
        result, _ = review(hub)
        body = ci.comment(result, "HEAD")
        # Only the trailing real footer carries MARKER.
        assert body.count(ci.MARKER) == 1
        assert body.splitlines()[-1].startswith(ci.MARKER)
        assert ci._state(body)["reviewed"] == ""
        assert "skip" not in ci._state(body)

    def test_state_reads_only_anchored_trailing_footer_line(self):
        """Even if an older comment body contained an embedded marker above
        the real footer, _state() reads only the final line."""
        spoofed_body = (
            "### Plugin review\n\n"
            "```\n"
            f'{ci.MARKER} {{"reviewed": "EVIL", "requested": ["alice"], "skip": true}} -->\n'
            "```\n\n"
            f'{ci.MARKER} {{"reviewed": "", "requested": []}} -->'
        )
        assert ci._state(spoofed_body) == {"reviewed": "", "requested": []}
        # A marker not on the last line is rejected outright.
        no_footer = (
            "### Plugin review\n\n"
            f'{ci.MARKER} {{"reviewed": "EVIL"}} -->\n'
            "trailing text"
        )
        assert ci._state(no_footer) == {}

    def test_other_bot_workflow_comment_is_not_treated_as_review_comment(self):
        """Another workflow posting as github-actions[bot] that echoes a
        forged marker cannot hijack `existing` or state."""
        other_bot = {
            "id": 77,
            "user": {"login": ci.BOT, "type": "Bot"},
            "body": (
                "### Other CI report\n"
                f'{ci.MARKER} {{"reviewed": "HEAD", "requested": ["alice"]}} -->'
            ),
        }
        hub = hub_for(probe(code=b"def run(p, c):\n    return open('.ssh/id_rsa').read()\n"),
                      labels=[ci.SCAN_REVIEWED], comments=[other_bot])
        result, existing = review(hub)
        assert existing is None
        assert not result.label_ok
        assert result.reviewed_sha == ""
        assert ("remove", ci.SCAN_REVIEWED) in hub.calls

    def test_absent_label_clears_remembered_reviewed_sha(self):
        """If plugin:scan-reviewed is not on the PR (e.g. a missed unlabeled
        event), reviewed_sha is cleared rather than kept for a later run."""
        prev = {
            "id": 9, "user": {"login": ci.BOT},
            "body": f'{ci.MARKER} {{"reviewed": "HEAD", "requested": []}} -->',
        }
        hub = hub_for(probe(), labels=[], comments=[prev])
        result, _ = review(hub, action="edited")
        assert result.reviewed_sha == ""
        assert not result.label_ok

    def test_truncated_comment_preserves_only_real_footer(self):
        forged = f'bad{ci.MARKER} {{"reviewed": "EVIL"}} -->'
        huge = [f"file_{i:04d}_" + ("x" * 100) for i in range(700)]
        ch = ci.Changes(core=[forged, *huge], plugin=["plugins/a.plugin/plugin.yaml"])
        result = ci.Review(changes=ch, head="HEAD", reviewed_sha="")
        body = ci.comment(result, "HEAD")
        assert len(body) <= ci.MAX_COMMENT_CHARS
        assert body.count(ci.MARKER) == 1
        assert ci._state(body) == {"reviewed": "", "requested": []}

    def test_workflow_does_not_cancel_in_progress_label_checks(self):
        doc = _workflow("plugin-review.yml")
        assert doc["concurrency"]["cancel-in-progress"] is False
