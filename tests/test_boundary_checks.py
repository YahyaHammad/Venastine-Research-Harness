"""
ROADMAP_v3 §131: four boundary checks an outside review found looser than
they read (SB1-SB4).

SB1 a line break is a shell metacharacter, and `_is_inert` refuses every
    whitespace character but space and tab, so the classifier's tokens are
    the executor's;
SB2 a workspace may not CONTAIN the user config directory;
SB3 an MCP tool's arguments may not name a cloud metadata service or a
    link-local address -- in a URL or as a bare host -- while loopback and
    private addresses, and every built-in tool, are as they were;
SB4 the execution routes that hand the command to a shell say so.
"""

import os
import random
import re
import shlex

import pytest

import config
from safety import policy_enforcement as policy
from security import protected_paths
from security.sandbox import (
    _SHELL_METACHARACTERS,
    INERT,
    _is_inert,
    classify_command,
    single_command,
)

VT, FF, US, NEL, NBSP = chr(0x0B), chr(0x0C), chr(0x1F), chr(0x85), chr(0xA0)
EM_SPACE, IDEO_SPACE = chr(0x2003), chr(0x3000)


# ===========================================================================
# ---- SB1: what the classifier refuses ----------------------------------------
# ===========================================================================

class TestALineBreakIsAMetacharacter:

    @pytest.mark.parametrize("command", ["cat a\nb", "ls\rrm -rf x",
                                         "cat a\r\nb"])
    def test_the_class_refuses_it(self, command):
        assert _SHELL_METACHARACTERS.search(command)

    @pytest.mark.parametrize("command", ["cat a\nb", "ls\nrm -rf x",
                                         "cat a\rb"])
    def test_a_two_line_command_is_not_inert(self, command, tmp_path):
        assert not _is_inert(command)
        assert classify_command(command, str(tmp_path)).tier != INERT

    @pytest.mark.parametrize("space", [VT, FF, US, NEL, NBSP, EM_SPACE,
                                       IDEO_SPACE])
    def test_whitespace_shlex_does_not_split_on_is_refused(self, space):
        command = f"cat a{space}b"
        assert command.split() != shlex.split(command), "not a divergence"
        assert not _is_inert(command)

    @pytest.mark.parametrize("space", [VT, FF, NEL, NBSP, IDEO_SPACE])
    def test_at_either_end_too(self, space):
        """`str.strip()` removes it and shlex keeps it: `cat a` plus a
        trailing vertical tab was classified as `cat a` and run as
        `['cat', 'a' + VT]`. The fuzz below found it."""
        command = f"cat a{space}"
        assert command.split() != shlex.split(command), "not a divergence"
        assert not _is_inert(command)
        assert not _is_inert(f"{space}cat a")

    @pytest.mark.parametrize("command", ["cat a b", "cat a\tb", "ls -la",
                                         "  ls  ", "ls -la\n", "ls\r\n",
                                         "\nls"])
    def test_space_tab_and_a_line_break_at_the_ends_still_are_not(
            self, command):
        """A model's command often ends in a line break, and it is
        whitespace to both tokenisers: it stays INERT."""
        assert command.split() == shlex.split(command)
        assert _is_inert(command)

    def test_single_command_already_refused_them(self):
        """A control: the decision model's gate refused a line break
        before §131, by its own printable rule."""
        assert not single_command("cat a\nb")
        assert not single_command(f"cat a{VT}b")


class TestTheTwoTokenisersAgreeOnEveryWhitespace:
    """`TestTheTwoTokenisersCannotDisagree` in test_shell.py, over an
    alphabet with every kind of whitespace in it: before §131 a vertical
    tab or a Unicode space made `.split()` and shlex read two lists."""

    ALPHABET = (list("abc-./=") + [" ", "\t", "\n", "\r", VT, FF, US, NEL,
                                   NBSP, EM_SPACE, IDEO_SPACE])

    def test_an_inert_command_tokenises_one_way(self):
        rng = random.Random(20261130)  # nosec B311 - a seeded rng, as in test_shell
        seen = 0
        for _ in range(20000):
            args = "".join(rng.choice(self.ALPHABET)
                           for _ in range(rng.randint(1, 12)))
            command = f"{rng.choice(config.INERT_COMMANDS)} {args}"
            if not _is_inert(command):
                continue
            seen += 1
            assert command.split() == shlex.split(command), repr(command)
        assert seen > 1000, "the corpus stopped reaching the inert tier"


# ===========================================================================
# ---- SB2: a workspace containing the user config directory -------------------
# ===========================================================================

@pytest.fixture
def home(tmp_path, monkeypatch):
    home = tmp_path / "home"
    (home / ".config" / "venastine").mkdir(parents=True)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
    return home


class TestAWorkspaceMayNotContainTheUserConfig:

    def test_the_config_folder_above_it_is_refused(self, home):
        reason = protected_paths.check_workspace(str(home / ".config"))
        assert reason and "contains the user config directory" in reason
        assert "provider store" in reason

    def test_the_directory_itself_is_refused_as_before(self, home):
        reason = protected_paths.check_workspace(
            str(home / ".config" / "venastine"))
        assert reason and "is the user config directory" in reason

    def test_a_project_beside_it_is_fine(self, home):
        project = home / "projects" / "mine"
        project.mkdir(parents=True)
        assert protected_paths.check_workspace(str(project)) is None

    def test_a_sibling_whose_name_starts_the_same_is_fine(self, home):
        """`_relation` compares with a separator: `.config-other` does not
        contain `.config/venastine`."""
        other = home / ".config-other"
        other.mkdir()
        assert protected_paths.check_workspace(str(other)) is None

    def test_a_config_directory_that_is_a_link_is_followed(self, home,
                                                           tmp_path):
        """Where the directory really is decides: a workspace containing
        the folder a link points at contains the directory."""
        real = tmp_path / "elsewhere" / "venastine-config"
        real.mkdir(parents=True)
        link = home / ".config" / "venastine"
        link.rmdir()
        try:
            os.symlink(str(real), str(link), target_is_directory=True)
        except (OSError, NotImplementedError):
            pytest.skip("no symbolic link can be made here")
        reason = protected_paths.check_workspace(str(tmp_path / "elsewhere"))
        assert reason and "contains the user config directory" in reason


# ===========================================================================
# ---- SB3: an MCP tool's arguments --------------------------------------------
# ===========================================================================

MCP = "mcp__browser__fetch"


def _refused(params, tool=MCP):
    return policy.check_input_policy(tool, params)


class TestAnMcpToolIsRefusedTheMetadataService:

    @pytest.mark.parametrize("url", [
        "http://169.254.169.254/latest/meta-data/iam/security-credentials/",
        "http://169.254.0.1:8080/",
        "http://[fe80::1]/",
        "http://[fe80::1%25eth0]/",
        "http://[::ffff:169.254.169.254]/",
        "http://[fd00:ec2::254]/latest/",
        "http://100.100.100.200/latest/meta-data/",
        "http://metadata.google.internal/computeMetadata/v1/",
        "http://METADATA.GOOGLE.INTERNAL./computeMetadata/v1/",
        "http://metadata.goog/",
        "http://metadata/computeMetadata/v1/",
        "http://instance-data/latest/",
        "http://instance-data.ec2.internal/latest/",
        "http://metadata.tencentyun.com/latest/",
        "http://2852039166/latest/",
        "http://0xa9fea9fe/latest/",
        "https://user:pass@169.254.169.254:443/x",
    ])
    def test_a_url_naming_it_is_refused(self, url):
        reason = _refused({"url": url})
        assert reason and "metadata service or a link-local address" in reason

    def test_a_url_inside_a_longer_argument(self):
        reason = _refused({"options": {"steps": [
            "open the page at http://169.254.169.254/latest and read it"]}})
        assert reason and "metadata" in reason

    def test_a_url_in_a_key(self):
        assert _refused({"http://169.254.169.254/": "x"})

    @pytest.mark.parametrize("host", [
        "169.254.169.254", "169.254.169.254:80", "169.254.169.254/latest",
        "fe80::1", "[fe80::1]:8080", "metadata.google.internal",
        "metadata.google.internal/computeMetadata", "2852039166"])
    def test_a_bare_host_is_refused(self, host):
        reason = _refused({"host": host})
        assert reason and "names a cloud metadata service" in reason

    @pytest.mark.parametrize("value", ["metadata", "instance-data",
                                       "metadata of the page", "fe80",
                                       "169.254", "a word"])
    def test_a_word_is_not_a_host(self, value):
        assert _refused({"field": value}) is None

    @pytest.mark.parametrize("url", [
        "http://127.0.0.1:8080/admin", "http://localhost:3000/",
        "http://[::1]/", "http://192.168.1.1/", "http://10.0.0.5/",
        "http://172.16.0.1/", "https://example.com/page",
        "http://metadata.example.com/", "http://not-metadata.goog.example/"])
    def test_loopback_private_and_public_stay_allowed(self, url):
        assert _refused({"url": url}) is None

    def test_a_long_argument_with_no_spaces_is_not_read_as_a_host(self):
        assert _refused({"blob": "a" * 600}) is None


class TestBuiltInToolsAreAsTheyWere:

    def test_a_search_may_mention_the_address(self):
        assert _refused({"query": "what answers at http://169.254.169.254/"},
                        tool="web_search") is None

    def test_fetch_url_refuses_it_itself(self):
        assert _refused({"url": "http://169.254.169.254/"},
                        tool="fetch_url") is None
        assert policy.is_url_permitted("http://169.254.169.254/",
                                       resolve=False)

    def test_a_blocked_domain_is_still_refused_for_every_tool(self):
        assert "blocked domain" in _refused(
            {"url": "https://exploit-db.com/x"}, tool="web_search")
        assert "blocked domain" in _refused(
            {"url": "https://exploit-db.com/x"})

    def test_the_numeric_spellings_still_refuse_in_is_url_permitted(self):
        """The parse moved into `_numeric_address`; #207's answers stay."""
        for url in ("http://2130706433/", "http://0x7f.0.0.1/",
                    "http://127.1/"):
            assert "non-public" in policy.is_url_permitted(url,
                                                           resolve=False)
        assert policy.is_url_permitted("https://example.com/",
                                       resolve=False) is None


# ===========================================================================
# ---- SB4: the routes say a shell reads the command ---------------------------
# ===========================================================================

class TestTheRoutesSayAShellReadsIt:

    def _nosec_lines(self):
        path = os.path.join(os.path.dirname(os.path.dirname(
            os.path.abspath(__file__))), "security", "sandbox.py")
        with open(path, encoding="utf-8") as handle:
            return [line for line in handle
                    if "nosec B603 - EXECUTION ROUTE" in line]

    def test_only_the_argv_route_says_there_is_no_shell(self):
        lines = self._nosec_lines()
        no_shell = [line for line in lines if "nothing to inject into" in line]
        assert len(no_shell) == 1 and "(ROUTE_INERT_HOST)" in no_shell[0]
        assert len(lines) == 6

    @pytest.mark.parametrize("route", [
        "the container one-shot", "the WSL one-shot", "the SSH one-shot",
        "the insecure host fallback", "a shell session"])
    def test_each_shell_route_names_its_shell(self, route):
        (line,) = [line for line in self._nosec_lines()
                   if line.rstrip().endswith(f"({route})")]
        assert re.search(r"reads it", line)
        assert "Python adds no shell of its own" in line
        # Batch 306 wrote the opening clause twice on all five lines;
        # batch 307 (ROADMAP_v3 §132) found and fixed it.
        assert line.count("carries the model's command by design") == 1
