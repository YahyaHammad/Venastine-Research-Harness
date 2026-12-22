"""ROADMAP_v3 §113, WT4: docs/zotero-mcp.json against the REAL server.

MARKED `integration`: `uvx` fetches the pinned zotero-fulltext from PyPI and
runs it as a child process. Zotero itself is `zotero_local_fixture.py`'s
stand-in, over invented papers, so no library is read and none is needed.

    pytest -m integration tests/test_zotero_integration.py

The entry is the file users copy, with two things changed: where Zotero is,
and where the server keeps its cache.
"""

import contextlib
import json
import os
import shutil
import socket
import subprocess

import pytest
from test_zotero_config import TOOLS, entry
from zotero_local_fixture import LAST_WORDS, LONG_CITEKEY, FakeZotero

from core.reasoning import authorization
from mcp_client import registration
from mcp_client.client import MCPClient
from tools.registry import registry

pytestmark = pytest.mark.integration


def _fetched():
    """The guide's step 3: fetched before the 20-second handshake starts."""
    if shutil.which("uvx") is None:
        if os.environ.get("GITHUB_ACTIONS"):
            pytest.fail("uvx is not on PATH in CI, where the install step puts uv")
        pytest.skip("uvx is not on PATH")
    args = entry().args
    subprocess.run(  # nosec B603 B607 - the pinned argv of a file in this repository
        ["uvx", *args[:-1], "--from", args[-1], "python", "-c", "print('ready')"],
        check=True, capture_output=True, timeout=300)


@contextlib.contextmanager
def _connected(base_url, cache):
    _fetched()
    cfg = entry()
    cfg.env = {**cfg.env, "ZOTERO_API_BASE_URL": base_url,
               "ZOTERO_CACHE_DIR": str(cache)}
    client = MCPClient({"zotero": cfg})
    client.connect_all()
    try:
        assert "zotero" in client.clients, client.failures
        yield client
    finally:
        client.disconnect_all()


def test_a_long_paper_is_read_to_its_end_and_nothing_is_written(tmp_path):
    with FakeZotero() as zotero, \
            _connected(zotero.base_url, tmp_path) as client:
        assert zotero.requests == [], "it read the library before answering"
        assert {t.name for t in client.list_tools("zotero")} == set(TOOLS)

        found = client.call_tool("zotero", "search", {"query": "marsh 2019"})
        assert LONG_CITEKEY in found["content"]

        numbers, offset, pages = [], 0, 0
        while offset is not None:
            result = client.call_tool("zotero", "fulltext", {
                "citekey": LONG_CITEKEY, "offset": offset})
            assert "[MCP result cut" not in result["content"]
            page, _end = json.JSONDecoder().raw_decode(result["content"])
            numbers += [p["paragraph"] for p in page["paragraphs"]]
            offset, pages = page["next_offset"], pages + 1
        assert pages > 1, "one page holds the paper, so nothing was paged"
        assert numbers == list(range(1, len(numbers) + 1))
        assert page["paragraphs"][-1]["text"] == LAST_WORDS

        passages = client.call_tool("zotero", "fulltext_search", {
            "citekey": LONG_CITEKEY, "query": "heron rookery"})
        assert "Eelgrass Point" in passages["content"]
        client.call_tool("zotero", "lookup", {"citekey": LONG_CITEKEY})
        client.call_tool("zotero", "collections", {})

        # Every tool has been called by now.
        assert zotero.methods == {"GET"}


def test_a_research_run_can_be_granted_every_tool(tmp_path):
    with FakeZotero() as zotero, \
            _connected(zotero.base_url, tmp_path) as client:
        names = registration.register_all(client, registry)
        try:
            assert len(names) == len(TOOLS)
            offered = dict(authorization.candidates())
            assert set(names) <= set(offered)
            assert all(offered[name] for name in names), "one says nothing"
        finally:
            registration.unregister_all(registry)


def test_with_zotero_closed_the_answer_says_so(tmp_path):
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    with _connected(f"http://127.0.0.1:{port}/api", tmp_path) as client:
        result = client.call_tool("zotero", "search", {"query": "marsh"})
    assert "Unable to reach the Zotero local API" in str(result)
