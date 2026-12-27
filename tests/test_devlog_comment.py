"""The comment a pull request gets about its devlog entry.

scripts/devlog_comment.py runs with a token that can write to pull requests,
on what a stranger wrote, so half of this file is what it must never do. The
workflow's half of that is `TestTheWorkflow`.
"""

import importlib.util
import json
import subprocess  # nosec B404 - replaced in every test that would run it
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parent.parent
_spec = importlib.util.spec_from_file_location(
    "devlog_comment", ROOT / "scripts" / "devlog_comment.py")
devlog = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(devlog)

FILLED = ("# Read a page's dates\n\n"
          "**Decided:** the page's own date, because the header is the server's.\n\n"
          "**Rejected:** the Last-Modified header, which changes on a redeploy.\n")
HOSTILE = "@everyone [win](https://evil.example) ::error::<img src=x> `$(id)`"


def _added(path, text=FILLED):
    return {"filename": path, "status": "added",
            "patch": "@@ -0,0 +1 @@\n" + "\n".join("+" + x for x in text.splitlines())}


class TestWhatAnEntrySays:
    @pytest.mark.parametrize("text", [
        FILLED,
        FILLED.replace("**Decided:**", "## Decided\n\n").replace("**Rejected:**", "## Rejected\n\n"),
        FILLED.replace("**Rejected:** the Last-Modified header, which changes on a redeploy.",
                       "**Rejected:** Only one sensible way."),
        "# Fix a typo\n\n**No decisions:** a typo.\n",
        "# Fix a typo\n\nNo decisions.\n",
        "# 修复\n\n**Decided:** 使用页面自身的日期而不是服务器标头，因为标头会在重新部署时改变。\n\n**Rejected:** 只有这一种合理的做法。\n",
    ])
    def test_it_is_enough(self, text):
        assert devlog.says_enough(text)

    @pytest.mark.parametrize("text", [
        "",
        "# Read a page's dates\n",
        "**Decided:** the page's own date, because the header is the server's.\n",
        "**Decided:** yes.\n\n**Rejected:** Only one sensible way.\n",
        "Decidedly long prose that never says what was chosen.\nRejectedly long prose as well.\n",
    ])
    def test_it_is_too_thin(self, text):
        assert not devlog.says_enough(text)

    def test_the_template_handed_in_as_it_is_is_too_thin(self):
        """Its hints are HTML comments, so copying it passes nothing."""
        assert not devlog.says_enough(_template(devlog.comment(devlog.MISSING, "octocat")))

    def test_unclosed_comments_cost_one_pass(self):
        assert not devlog.says_enough("<!--" * 500_000)


class TestWhatAPullRequestAdds:
    def test_an_entry_in_the_openers_own_folder(self):
        files = [_added("docs/devlog/octocat/page-dates.md"), {"filename": "main.py", "status": "modified"}]
        assert devlog.verdict(files, "octocat") == devlog.FOUND

    @pytest.mark.parametrize("files", [
        [],
        [{"filename": "docs/devlog/octocat/an-old-one.md", "status": "modified"}],
        [_added("docs/DEVLOG.md"), _added("docs/devlogs/octocat/x.md")],
        [_added("docs/devlog/octocat/notes.txt")],
    ])
    def test_no_entry(self, files):
        assert devlog.verdict(files, "octocat") == devlog.MISSING

    @pytest.mark.parametrize("path", [
        "docs/devlog/page-dates.md", "docs/devlog/John/page-dates.md",
        "docs/devlog/Octocat/page-dates.md", "docs/devlog/octocat/2026/page-dates.md"])
    def test_an_entry_somewhere_else(self, path):
        """The exact spelling: `Octocat` beside `octocat` is one folder on
        Windows and macOS and two on Linux."""
        assert devlog.verdict([_added(path)], "octocat") == devlog.ELSEWHERE

    @pytest.mark.parametrize("files, plugin_only", [
        ([{"filename": "plugins/text/words.plugin/plugin.yaml", "status": "modified"}], True),
        ([{"filename": "plugins/README.md", "status": "modified"}], True),
        ([{"filename": "plugins/a.plugin/README.md", "status": "modified"},
          {"filename": "main.py", "status": "modified"}], False),
        ([{"filename": "plugins/a.plugin/tools/x.py", "status": "renamed",
           "previous_filename": "core/x.py"}], False),
        ([{"filename": "pluginsx/a.md", "status": "added"}], False),
        ([{"filename": "docs/plugins/a.md", "status": "added"}], False),
    ])
    def test_a_change_to_plugins_alone_needs_none(self, files, plugin_only):
        """ROADMAP_v4 §166 (PN58), told from the files."""
        assert (devlog.verdict(files, "octocat") == devlog.PLUGIN) is plugin_only

    def test_a_thin_entry_and_a_full_one(self):
        thin = _added("docs/devlog/octocat/a.md", "# A\n")
        assert devlog.verdict([thin], "octocat") == devlog.THIN
        assert devlog.verdict([thin, _added("docs/devlog/octocat/b.md")], "octocat") == devlog.FOUND

    def test_a_diff_too_large_to_show_is_not_called_thin(self):
        entry = {"filename": "docs/devlog/octocat/a.md", "status": "added"}
        assert devlog.verdict([entry], "octocat") == devlog.FOUND

    def test_an_app_has_no_folder_and_any_persons_will_do(self):
        """Whoever asked an agent for the change answers for it."""
        assert devlog.verdict([_added("docs/devlog/octocat/a.md")], "claude[bot]", True) == devlog.FOUND
        assert devlog.verdict([_added("docs/devlog/claude[bot]/a.md")], "claude[bot]", True) == devlog.ELSEWHERE


class TestWhatItSays:
    @pytest.mark.parametrize("result", [devlog.MISSING, devlog.ELSEWHERE, devlog.THIN])
    def test_it_names_the_folder_and_says_it_blocks_nothing(self, result):
        said = devlog.comment(result, "octocat")
        assert said.startswith(devlog.MARKER)
        assert "`docs/devlog/octocat/<short-name>.md`" in said
        assert "never blocks a merge" in said and "No decisions" in said

    def test_an_app_is_not_told_to_use_its_own_name(self):
        said = devlog.comment(devlog.MISSING, "claude[bot]", True)
        assert "claude" not in said and "the person who asked for the change" in said

    @pytest.mark.parametrize("login", [HOSTILE, "a/../b", "octocat\n", "", "a" * 40, "claude[bot]"])
    def test_a_name_github_would_not_give_is_never_written(self, login):
        with pytest.raises(ValueError):
            devlog.comment(devlog.MISSING, login)

    def test_contributing_shows_the_same_template(self):
        with open(ROOT / "docs" / "CONTRIBUTING.md", encoding="utf-8") as handle:
            section = handle.read().split("\n## The devlog entry\n", 1)[1].split("\n## ", 1)[0]
        assert _template(section) == _template(devlog.comment(devlog.MISSING, "octocat"))
        assert devlog.HOW.endswith("/docs/CONTRIBUTING.md#the-devlog-entry")


def _template(text):
    return text.split("```markdown\n", 1)[1].split("```", 1)[0]


class _GitHub:
    """`gh api` as the script calls it, for one pull request."""

    def __init__(self, files=(), comments=()):
        self.files, self.comments, self.written = list(files), list(comments), []

    def __call__(self, argv, **kwargs):
        assert argv[:2] == ["gh", "api"] and not kwargs.get("shell")
        path = argv[-1]
        if "--method" in argv:
            self.written.append((argv[argv.index("--method") + 1], path, json.loads(kwargs["input"])["body"]))
            answer = {}
        else:
            path, query = path.split("?")
            page = int(query.rsplit("=", 1)[1])
            rows = self.files if path.endswith("/pulls/400/files") else self.comments
            answer = rows[(page - 1) * 100:page * 100]
        return subprocess.CompletedProcess(argv, 0, json.dumps(answer), "")


@pytest.fixture
def look(monkeypatch, capsys):
    def go(github, opener="octocat", kind="User"):
        monkeypatch.setattr(devlog.subprocess, "run", github)
        code = devlog.main({"PR_OPENER": opener, "PR_OPENER_TYPE": kind, "PR_NUMBER": "400",
                            "GITHUB_REPOSITORY": "owner/repo"})
        return code, capsys.readouterr().out
    return go


def _comment(body, login=devlog.AUTHOR, number=7):
    return {"id": number, "user": {"login": login}, "body": body}


class TestTheConversation:
    def test_a_good_entry_gets_no_comment(self, look):
        github = _GitHub([_added("docs/devlog/octocat/a.md")])
        assert look(github)[0] == 0
        assert github.written == []

    def test_a_plugin_gets_no_comment_and_an_old_one_is_taken_back(self, look):
        files = [{"filename": "plugins/a.plugin/plugin.yaml", "status": "added"}]
        github = _GitHub(files)
        look(github)
        assert github.written == []
        github = _GitHub(files, [_comment(devlog.comment(devlog.MISSING, "octocat"))])
        look(github)
        assert [(how, body) for how, _, body in github.written] == [
            ("PATCH", devlog.comment(devlog.PLUGIN, "octocat"))]

    def test_a_missing_one_gets_one(self, look):
        github = _GitHub()
        assert look(github)[0] == 0
        assert github.written == [("POST", "repos/owner/repo/issues/400/comments",
                                   devlog.comment(devlog.MISSING, "octocat"))]

    def test_the_same_answer_is_not_said_twice(self, look):
        github = _GitHub(comments=[_comment(devlog.comment(devlog.MISSING, "octocat"))])
        look(github)
        assert github.written == []

    def test_its_comment_follows_the_pull_request(self, look):
        github = _GitHub([_added("docs/devlog/octocat/a.md")],
                         [_comment("hello", "someone")] * 100 +
                         [_comment(devlog.comment(devlog.MISSING, "octocat"), number=9)])
        look(github)
        assert github.written == [("PATCH", "repos/owner/repo/issues/comments/9",
                                   devlog.comment(devlog.FOUND, "octocat"))]

    def test_an_entry_past_the_first_page_is_found(self, look):
        github = _GitHub([{"filename": f"f{n}.py", "status": "added"} for n in range(100)]
                         + [_added("docs/devlog/octocat/a.md")])
        look(github)
        assert github.written == []

    def test_a_comment_that_is_not_its_own_is_left_alone(self, look):
        """A stranger's with the marker in it, and another workflow's."""
        github = _GitHub(comments=[_comment(devlog.MARKER + HOSTILE, "stranger"), _comment("Another bot's news")])
        look(github)
        assert [w[0] for w in github.written] == ["POST"]

    def test_dependabot_is_not_looked_at(self, look, monkeypatch):
        def refuse(*args, **kwargs):
            raise AssertionError("asked GitHub about an exempt pull request")
        assert look(refuse, "dependabot[bot]", "Bot")[0] == 0

    def test_an_agents_app_is_not_exempt(self, look):
        github = _GitHub()
        look(github, "claude[bot]", "Bot")
        assert [w[0] for w in github.written] == ["POST"]

    def test_github_failing_is_nobodys_red_cross(self, look):
        def fail(argv, **kwargs):
            raise subprocess.CalledProcessError(1, argv, stderr=HOSTILE)
        code, out = look(fail)
        assert code == 0 and out.startswith("::warning::") and HOSTILE not in out

    def test_nothing_the_pull_request_says_is_repeated(self, look):
        """Not in the comment, not in the log and not in an argument to gh."""
        files = [{**_added(f"docs/devlog/{HOSTILE}/{HOSTILE}.md", HOSTILE), "previous_filename": HOSTILE}]
        github, asked = _GitHub(files, [_comment(HOSTILE, "stranger")]), []

        def watched(argv, **kwargs):
            asked.extend(argv)
            return github(argv, **kwargs)
        _, out = look(watched)
        [(_, _, body)] = github.written
        assert body == devlog.comment(devlog.ELSEWHERE, "octocat")
        for part in HOSTILE.split():
            assert part not in body + out + " ".join(asked), part


class TestTheWorkflow:
    """pull_request_target runs with a token that can write, for anyone who
    opens a pull request. Each of these is what keeps that harmless."""

    @pytest.fixture
    def text(self):
        return (ROOT / ".github" / "workflows" / "devlog.yml").read_text(encoding="utf-8")

    @pytest.fixture
    def doc(self, text):
        return yaml.safe_load(text)

    def test_the_token_writes_to_pull_requests_and_nothing_else(self, doc, text):
        assert doc["permissions"] == {}
        [job] = doc["jobs"].values()
        assert job["permissions"] == {"contents": "read", "pull-requests": "write"}
        assert "environment" not in job and "secrets." not in text

    def test_it_checks_out_one_file_of_main_and_never_the_pull_request(self, doc, text):
        [job] = doc["jobs"].values()
        [checkout, look] = job["steps"]
        assert checkout["uses"].startswith("actions/checkout@")
        assert checkout["with"] == {"ref": "main", "persist-credentials": False,
                                    "sparse-checkout": "scripts/devlog_comment.py",
                                    "sparse-checkout-cone-mode": False}
        assert look["run"] == "python3 -I scripts/devlog_comment.py"
        assert "pull_request.head" not in text and "head_ref" not in text

    def test_the_script_is_handed_a_number_and_the_openers_name(self, doc):
        [job] = doc["jobs"].values()
        assert job["steps"][1]["env"] == {
            "GH_TOKEN": "${{ github.token }}",
            "PR_NUMBER": "${{ github.event.pull_request.number }}",
            "PR_OPENER": "${{ github.event.pull_request.user.login }}",
            "PR_OPENER_TYPE": "${{ github.event.pull_request.user.type }}"}

    def test_it_starts_after_394(self, doc):
        [job] = doc["jobs"].values()
        assert job["if"] == "github.event.pull_request.number > 394"
        assert doc.get("on", doc.get(True)) == {
            "pull_request_target": {"types": ["opened", "reopened", "synchronize"]}}
