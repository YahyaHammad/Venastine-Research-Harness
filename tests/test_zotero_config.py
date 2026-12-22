"""ROADMAP_v3 §113, WT4: the Zotero config docs/ZOTERO.md hands out.

Offline. What the real server does under it is test_zotero_integration.py's.
"""

import json
import re
from pathlib import Path
from types import SimpleNamespace

import pytest

import config
from core.reasoning import authorization
from mcp_client import config as mcp_config
from mcp_client.client import _normalize
from mcp_client.registration import MAX_TOOL_NAME_CHARS, tool_name_for

ROOT = Path(__file__).resolve().parent.parent
EXAMPLE = ROOT / "docs" / "zotero-mcp.json"
GUIDE = (ROOT / "docs" / "ZOTERO.md").read_text(encoding="utf-8")

#: What the pinned server offers; test_zotero_integration.py asks it.
TOOLS = ("lookup", "search", "collections", "fulltext", "fulltext_search")
#: The most paragraphs the server puts in one page, whatever is asked.
MOST_PARAGRAPHS = 200


def entry():
    servers = mcp_config._read_file(str(EXAMPLE), "user")
    assert list(servers) == ["zotero"]
    return servers["zotero"]


def page(chars: int, paragraphs: int = MOST_PARAGRAPHS):
    """A result shaped as the server's: the page as JSON text and again as
    structured content, `next_offset` ahead of the paragraphs."""
    each = chars // paragraphs
    value = {"source": "zotero-local", "citekey": "marsh2019",
             "truncated": True, "next_offset": paragraphs,
             "paragraphs": [{"paragraph": n + 1, "text": "x" * each}
                            for n in range(paragraphs)]}
    text = json.dumps(value)
    return SimpleNamespace(
        content=[SimpleNamespace(type="text", text=text)],
        structured_content=value, is_error=False), text


class TestTheEntry:

    def test_the_harness_reads_it_as_a_local_command(self):
        cfg = entry()
        assert (cfg.transport, cfg.command, cfg.error) == ("stdio", "uvx", None)
        assert not cfg.disabled

    def test_it_leaves_every_call_asking(self):
        assert entry().auto_approve is False
        assert "autoApprove" not in entry().raw

    def test_the_server_and_what_it_depends_on_are_pinned(self):
        args = entry().args
        assert re.fullmatch(r"zotero-fulltext==\d+\.\d+\.\d+", args[-1])
        assert re.fullmatch(r"\d{4}-\d\d-\d\dT00:00:00Z",
                            args[args.index("--exclude-newer") + 1])

    def test_it_carries_no_key(self):
        """A key is what Zotero needs before it accepts a write."""
        assert not [name for name in entry().env if "KEY" in name.upper()]

    def test_the_library_is_not_read_before_the_server_answers(self):
        assert entry().env["ZOTERO_STARTUP_SYNC"] == "false"


class TestAPageFits:

    def test_the_largest_page_it_asks_for_arrives_whole(self):
        result, text = page(int(entry().env["ZOTERO_MAX_FULLTEXT_CHARS"]))
        content = _normalize(result, "fulltext")["content"]
        assert content.startswith(text)
        assert "[MCP result cut" not in content

    def test_the_servers_own_page_size_would_lose_paragraphs(self):
        """Why the setting is there: cut, and still pointing past the cut."""
        result, text = page(60_000)
        content = _normalize(result, "fulltext")["content"]
        assert "[MCP result cut" in content
        assert f'"next_offset": {MOST_PARAGRAPHS}' in content
        assert f'"paragraph": {MOST_PARAGRAPHS},' not in content

    def test_the_guide_gives_the_bound_that_ships(self):
        assert f"`max_read_chars` ({config.MAX_READ_CHARS:,})" in " ".join(
            GUIDE.split())


class TestTheGuide:

    def test_it_shows_the_file_as_it_is(self):
        block = re.search(r"```json\n(.*?)```", GUIDE, re.S).group(1)
        assert json.loads(block) == json.loads(
            EXAMPLE.read_text(encoding="utf-8"))

    def test_the_command_that_fetches_it_fetches_the_same_thing(self):
        command = next(line.split() for line in GUIDE.splitlines()
                       if line.strip().startswith("uvx "))
        args = entry().args
        assert command[1:3] == args[:2]
        assert command[command.index("--from") + 1] == args[-1]

    def test_it_names_every_setting_and_every_tool(self):
        for name in entry().env:
            assert f"| `{name}` |" in GUIDE, name
        rows = set(re.findall(r"^\| `(mcp__zotero__\w+)` \|", GUIDE, re.M))
        assert rows == {tool_name_for("zotero", tool) for tool in TOOLS}
        assert all(len(name) <= MAX_TOOL_NAME_CHARS for name in rows)

    def test_the_research_command_names_tools_a_run_can_be_granted(self):
        spec = re.search(r"--grant-tools (\S+)", GUIDE).group(1)
        offered = [(tool_name_for("zotero", tool), "") for tool in TOOLS]
        assert authorization.parse_grant_spec(spec, offered) == set(
            spec.split(","))

    @pytest.mark.parametrize("path", ["docs/ZOTERO.md", "docs/zotero-mcp.json"])
    def test_the_npm_package_ships_both(self, path):
        files = json.loads((ROOT / "package.json").read_text(
            encoding="utf-8"))["files"]
        assert path in files

    def test_the_readme_links_it(self):
        assert "docs/ZOTERO.md" in (ROOT / "README.md").read_text(
            encoding="utf-8")
