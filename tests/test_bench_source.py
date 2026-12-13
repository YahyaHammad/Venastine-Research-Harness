"""bench/venastine_bench/source.py: which harness a benchmark run tests.

A run packs one commit of a GitHub repository with `git archive`. These
tests hold that the archive is exactly the commit's tracked files (no
edit in progress, no ignored file such as providers.json), that only a
github.com repository is read and never a local checkout, that a ref or
a URL is data and never reaches git as an option, that a commit hash is
fetched once and then read from the mirror, and that the cache stays
under XDG_CACHE_HOME.

The tests run real git against a repository in a temporary folder. Git's
own `url.<path>.insteadOf` setting, given through the environment, makes
the GitHub URL the runner fetches point at that folder, so no test needs
the network and the runner's code has no switch for tests.
"""

import subprocess  # nosec B404 - git against a temporary repository
import sys
import tarfile
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
if str(REPO / "bench") not in sys.path:
    sys.path.insert(0, str(REPO / "bench"))

from venastine_bench import source  # noqa: E402

URL = "https://github.com/someone/harness"


def _git(cwd, *args):
    return subprocess.run(  # nosec B603 B607 - git on a temporary repository
        ["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid",
         "-c", "commit.gpgsign=false", *args],
        cwd=cwd, check=True, capture_output=True, text=True).stdout.strip()


def _commit_file(root, name, text, message):
    (root / name).write_text(text, encoding="utf-8")
    _git(root, "add", name)
    _git(root, "commit", "-q", "-m", message)
    return _git(root, "rev-parse", "HEAD")


@pytest.fixture
def upstream(tmp_path, monkeypatch):
    """A repository that the GitHub URL `URL` is redirected to."""
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "cache"))
    root = tmp_path / "upstream"
    root.mkdir()
    _git(root, "init", "-q", "-b", "main")
    _git(root, "config", "uploadpack.allowAnySHA1InWant", "true")
    _git(root, "config", "uploadpack.allowFilter", "true")
    (root / ".gitignore").write_text("providers.json\n", encoding="utf-8")
    _git(root, "add", ".gitignore")
    _commit_file(root, "main.py", "print('committed')\n", "one")
    monkeypatch.setenv("GIT_CONFIG_COUNT", "2")
    monkeypatch.setenv("GIT_CONFIG_KEY_0", f"url.{root}.insteadOf")
    monkeypatch.setenv("GIT_CONFIG_VALUE_0", URL)
    monkeypatch.setenv("GIT_CONFIG_KEY_1", "protocol.file.allow")
    monkeypatch.setenv("GIT_CONFIG_VALUE_1", "always")
    return root


def _names(archive):
    with tarfile.open(archive) as tar:
        return {member.name for member in tar.getmembers()}


class TestThePackedArchive:

    def test_it_holds_the_commit_and_nothing_else(self, upstream):
        (upstream / "providers.json").write_text(
            '{"OPENAI": {"API_KEY": "sk"}}', encoding="utf-8")
        (upstream / "scratch.txt").write_text("untracked", encoding="utf-8")
        (upstream / "main.py").write_text("print('edited')\n", encoding="utf-8")
        packed = source.pack(URL, "main")
        assert _names(packed.archive) == {".gitignore", "main.py"}
        with tarfile.open(packed.archive) as tar:
            assert tar.extractfile("main.py").read() == b"print('committed')\n"

    def test_it_names_the_commit_and_is_reused(self, upstream):
        first = source.pack(URL, "main")
        again = source.pack(URL + ".git", "main")
        assert first.commit == _git(upstream, "rev-parse", "main")
        assert first.archive == again.archive
        assert first.archive.parent.parent == source.cache_root()
        assert source.cache_root().is_relative_to(upstream.parent / "cache")

    def test_a_branch_is_packed_as_its_own_commit(self, upstream):
        _git(upstream, "checkout", "-q", "-b", "feature")
        _commit_file(upstream, "new.py", "x = 1\n", "two")
        _git(upstream, "checkout", "-q", "main")
        main, feature = source.pack(URL, "main"), source.pack(URL, "feature")
        assert main.commit != feature.commit
        assert "new.py" in _names(feature.archive)
        assert "new.py" not in _names(main.archive)

    def test_a_branch_is_fetched_afresh(self, upstream):
        before = source.pack(URL, "main").commit
        after = _commit_file(upstream, "more.py", "y = 2\n", "two")
        assert source.pack(URL, "main").commit == after != before

    def test_a_tag_resolves_to_its_commit(self, upstream):
        _git(upstream, "tag", "v0.4.0")
        assert source.pack(URL, "v0.4.0").commit == _git(
            upstream, "rev-parse", "main")

    def test_a_tag_moved_upstream_is_followed(self, upstream):
        _git(upstream, "tag", "v0.4.0")
        first = source.pack(URL, "v0.4.0").commit
        moved = _commit_file(upstream, "fix.py", "f = 1\n", "two")
        _git(upstream, "tag", "-f", "v0.4.0")
        assert source.pack(URL, "v0.4.0").commit == moved != first

    def test_a_commit_on_no_branch_is_fetched_by_its_hash(self, upstream):
        source.pack(URL, "main")
        _git(upstream, "checkout", "-q", "--detach")
        loose = _commit_file(upstream, "pr.py", "z = 3\n", "merge commit")
        _git(upstream, "checkout", "-q", "main")
        packed = source.pack(URL, loose)
        assert packed.commit == loose and "pr.py" in _names(packed.archive)

    def test_a_known_hash_is_read_without_fetching(self, upstream, monkeypatch):
        commit = source.pack(URL, "main").commit
        real, calls = source._git, []

        def watched(args, cwd, **kw):
            calls.append(args[0])
            return real(args, cwd, **kw)
        monkeypatch.setattr(source, "_git", watched)
        source.resolve(URL, commit)
        assert "fetch" not in calls and "clone" not in calls

    def test_the_default_is_main_of_the_projects_repository(self, monkeypatch):
        seen = []
        monkeypatch.setattr(source, "_remote_mirror",
                            lambda url, refresh=True: seen.append(url) or Path("."))
        monkeypatch.setattr(source, "_commit", lambda where, ref: seen.append(ref) or "a" * 40)
        source.resolve(None, None)
        assert seen == [source.DEFAULT_REPO, "main"]
        assert source.DEFAULT_REPO == (
            "https://github.com/YahyaHammad/Venastine-Research-Harness")

    def test_an_unknown_ref_is_an_error(self, upstream):
        with pytest.raises(source.SourceError):
            source.pack(URL, "no-such-branch")

    def test_an_unknown_hash_is_an_error(self, upstream):
        with pytest.raises(source.SourceError):
            source.pack(URL, "0" * 40)


class TestOnlyGitHubIsRead:

    @pytest.mark.parametrize("repo", [
        ".", "/home/me/Venastine", "C:\\src\\Venastine", "../harness",
        "file:///etc", "http://github.com/o/r", "ssh://git@github.com/o/r",
        "git@github.com:o/r.git", "ext::sh -c id", "https://gitlab.com/o/r",
        "https://github.com.evil.example/o/r", "https://github.com/o",
        "https://github.com/o/r/tree/main", "https://token@github.com/o/r",
        "https://github.com:443/o/r", "https://github.com/o/r;id",
        "https://github.com/o/r --upload-pack=x", "https://github.com/o/..",
        "https://github.com/o/.", "https://github.com/-o/r?x=1", "", None])
    def test_anything_else_is_refused_before_git(self, repo, monkeypatch):
        calls = []
        monkeypatch.setattr(source, "_git", lambda *a, **k: calls.append(a))
        with pytest.raises(source.SourceError):
            source.pack(repo or "not a url", "main")
        assert calls == []

    @pytest.mark.parametrize("repo", [
        "https://github.com/YahyaHammad/Venastine-Research-Harness",
        "https://github.com/YahyaHammad/Venastine-Research-Harness.git",
        "https://github.com/someone/fork_of.harness/"])
    def test_a_github_repository_is_accepted(self, repo):
        assert source.check_repo(repo) == repo


class TestARefIsData:

    @pytest.mark.parametrize("ref", [
        "main", "HEAD", "HEAD~2", "origin/main", "v0.4.0", "feature/x-y_z",
        "0123456789abcdef0123456789abcdef01234567", "main@{1}"])
    def test_ordinary_refs_pass(self, ref):
        assert source.check_ref(ref) == ref

    @pytest.mark.parametrize("ref", [
        "", "-x", "--upload-pack=touch /tmp/p", "main..evil", "a b", "$(id)",
        "main;id", "`id`", "HEAD:secret", "a" * 201, "\nmain", None])
    def test_anything_else_is_refused(self, ref):
        with pytest.raises(source.SourceError):
            source.check_ref(ref)

    def test_a_refused_ref_runs_no_git(self, monkeypatch):
        calls = []
        monkeypatch.setattr(source, "_git", lambda *a, **k: calls.append(a))
        with pytest.raises(source.SourceError):
            source.pack(None, "--output=/tmp/x")
        assert calls == []


class TestTheMirror:

    def test_a_github_url_clones_into_the_cache_once(self, tmp_path, monkeypatch):
        monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path))
        calls = []

        def fake_git(args, cwd, **_):
            calls.append(args[0])
            if args[0] == "clone":
                Path(args[-1]).mkdir(parents=True)
            return ""
        monkeypatch.setattr(source, "_git", fake_git)
        url = "https://github.com/YahyaHammad/Venastine-Research-Harness"
        first = source._remote_mirror(url)
        second = source._remote_mirror(url.lower() + ".git/")
        assert first == second and first.is_relative_to(tmp_path)
        assert calls == ["clone", "fetch"]

    def test_git_disables_windows_cwd_executable_search(self, tmp_path, monkeypatch):
        captured = {}

        def fake_run(argv, **kwargs):
            captured["env"] = kwargs.get("env")
            return subprocess.CompletedProcess(argv, 0, stdout="ok\n", stderr="")

        monkeypatch.setattr(source, "_is_windows", lambda: True)
        monkeypatch.delenv("NoDefaultCurrentDirectoryInExePath", raising=False)
        monkeypatch.setattr(source.subprocess, "run", fake_run)
        assert source._git(["status"], cwd=tmp_path) == "ok\n"
        assert captured["env"]["NoDefaultCurrentDirectoryInExePath"] == "1"
