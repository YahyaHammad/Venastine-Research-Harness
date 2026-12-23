"""ROADMAP_v3 §113, WT4: docs/zotero-mcp.json against the REAL server.

MARKED `integration`: `uvx` fetches the pinned zotero-fulltext from PyPI and
runs it as a child process. Zotero itself is `zotero_local_fixture.py`'s
stand-in, over invented papers, so no library is read and none is needed.

    pytest -m integration tests/test_zotero_integration.py

The entry is the file users copy, with three things changed: where Zotero is,
where the server keeps its cache, and where uv keeps what it downloads, which
on Linux is the home folder that no test may write to.
"""

import contextlib
import json
import os
import shutil
import socket
import subprocess  # nosec B404 - fetches the pinned server before the handshake is timed

import pytest
from test_zotero_config import TOOLS, entry
from zotero_local_fixture import LAST_WORDS, LONG_CITEKEY, FakeZotero

from core.reasoning import authorization
from mcp_client import registration
from mcp_client.client import MCPClient
from tools.registry import registry

pytestmark = pytest.mark.integration


@pytest.fixture(scope="module")
def uv_env(tmp_path_factory):
    """uv's own folders, one set for the file so the server is fetched once."""
    root = tmp_path_factory.mktemp("uv")
    return {"UV_CACHE_DIR": str(root / "cache"),
            "UV_TOOL_DIR": str(root / "tools")}


def _fetched(uv_env):
    """The guide's step 3: fetched before the 20-second handshake starts."""
    if shutil.which("uvx") is None:
        if os.environ.get("GITHUB_ACTIONS"):
            pytest.fail("uvx is not on PATH in CI, where the install step puts uv")
        pytest.skip("uvx is not on PATH")
    args = [arg for arg in entry().args if arg != "--offline"]
    subprocess.run(  # nosec B603 B607 - the pinned argv of a file in this repository
        ["uvx", *args[:-1], "--from", args[-1], "python", "-c", "print('ready')"],
        check=True, capture_output=True, timeout=300,
        env={**os.environ, **uv_env})


@contextlib.contextmanager
def _connected(base_url, cache, uv_env):
    _fetched(uv_env)
    cfg = entry()
    # In the entry's env too: a server does not inherit this process's.
    cfg.env = {**cfg.env, **uv_env, "ZOTERO_API_BASE_URL": base_url,
               "ZOTERO_CACHE_DIR": str(cache)}
    client = MCPClient({"zotero": cfg})
    client.connect_all()
    try:
        assert "zotero" in client.clients, client.failures
        yield client
    finally:
        client.disconnect_all()


def test_a_long_paper_is_read_to_its_end_and_nothing_is_written(tmp_path, uv_env):
    with FakeZotero() as zotero, \
            _connected(zotero.base_url, tmp_path, uv_env) as client:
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


def test_a_research_run_can_be_granted_every_tool(tmp_path, uv_env):
    with FakeZotero() as zotero, \
            _connected(zotero.base_url, tmp_path, uv_env) as client:
        names = registration.register_all(client, registry)
        try:
            assert len(names) == len(TOOLS)
            offered = dict(authorization.candidates())
            assert set(names) <= set(offered)
            assert all(offered[name] for name in names), "one says nothing"
        finally:
            registration.unregister_all(registry)


def test_with_zotero_closed_the_answer_says_so(tmp_path, uv_env):
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    with _connected(f"http://127.0.0.1:{port}/api", tmp_path, uv_env) as client:
        result = client.call_tool("zotero", "search", {"query": "marsh"})
    assert "Unable to reach the Zotero local API" in str(result)
