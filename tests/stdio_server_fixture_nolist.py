"""A real child process, spawned as an MCP stdio server, that answers the
handshake and then fails to list its tools. The third fixture of the
§17 AC8 integration tests, added for ROADMAP_v3 §120 MC3.

Deliberately NOT named test_*, for the reason its siblings give: pytest
must not collect it. It is argv, executed as
`python tests/stdio_server_fixture_nolist.py` by test_mcp_integration.py,
and its name begins with `stdio_server_fixture` so that file's process
scan sees it beside the other two.

Raw JSON-RPC over stdin and stdout rather than the SDK's server, because
the SDK's server always lists its tools, and a server that connects and
then cannot list them is the case MC3 is about: before §120 its
connection, and this process, stayed open until the harness quit.
"""

import json
import sys

if __name__ == "__main__":
    # On stderr, so it cannot be mistaken for a protocol reply on stdout.
    sys.stderr.write("stdio_server_fixture_nolist: up\n")
    sys.stderr.flush()
    for line in sys.stdin:
        try:
            message = json.loads(line)
        except ValueError:
            continue
        if "id" not in message:
            continue                      # a notification asks for nothing
        if message.get("method") == "initialize":
            params = message.get("params") or {}
            reply = {"jsonrpc": "2.0", "id": message["id"], "result": {
                "protocolVersion": params.get("protocolVersion", "2025-06-18"),
                "capabilities": {"tools": {}},
                "serverInfo": {"name": "nolist", "version": "1"}}}
        else:
            reply = {"jsonrpc": "2.0", "id": message["id"],
                     "error": {"code": -32603, "message": "listing broke"}}
        sys.stdout.write(json.dumps(reply) + "\n")
        sys.stdout.flush()
