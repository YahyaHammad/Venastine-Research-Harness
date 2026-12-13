"""A scripted OpenAI-compatible model, for the end-to-end check.

It answers /v1/chat/completions the way one well-behaved model would on a
one-step task: the first time it is asked, it calls the `shell` tool with
the command it was started with; once the conversation holds a tool
result, it says it is done. It streams when asked to, sends the usage
chunk the harness asks for, and serves /v1/models.

Every request is appended to a JSON-lines log (`--log`) with the bearer
token it carried, so the check can see that the key reached the model and
the command reached the shell.

    python bench/e2e/mock_model.py --port 8765 --log requests.jsonl \\
        --command "printf 'Hello, world!\\n' > hello.txt"

Stdlib only: the check runs it with whatever Python is on the host.
"""

from __future__ import annotations

import argparse
import hmac
import json
import os
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

MODEL = "mock-model"
USAGE = {"prompt_tokens": 120, "completion_tokens": 30, "total_tokens": 150}
MAX_BODY_BYTES = 4 * 1024 * 1024


def reply(body: dict, command: str) -> dict:
    """The assistant message for this request."""
    messages = body.get("messages") or []
    if any(m.get("role") == "tool" for m in messages):
        return {"role": "assistant", "content": "Done: the file is written."}
    return {"role": "assistant", "content": None, "tool_calls": [{
        "id": "call_1", "type": "function",
        "function": {"name": "shell", "arguments": json.dumps(
            {"command": command, "rationale": "write the file"})}}]}


def _chunks(message: dict):
    base = {"id": "mock", "object": "chat.completion.chunk", "created": 0,
            "model": MODEL}
    if message.get("tool_calls"):
        call = message["tool_calls"][0]
        delta = {"role": "assistant", "tool_calls": [{
            "index": 0, "id": call["id"], "type": "function",
            "function": call["function"]}]}
        finish = "tool_calls"
    else:
        delta = {"role": "assistant", "content": message["content"]}
        finish = "stop"
    yield {**base, "choices": [{"index": 0, "delta": delta,
                                "finish_reason": None}]}
    yield {**base, "choices": [{"index": 0, "delta": {},
                                "finish_reason": finish}]}
    yield {**base, "choices": [], "usage": USAGE}


class Handler(BaseHTTPRequestHandler):
    shell_command = "true"
    log_path = None
    expected_token = None
    lock = threading.Lock()

    def log_message(self, *_args):  # quiet
        pass

    def _authorized(self) -> bool:
        if not self.expected_token:
            return True
        auth = self.headers.get("Authorization", "")
        if not auth.startswith("Bearer "):
            return False
        token = auth.removeprefix("Bearer ")
        return hmac.compare_digest(token, self.expected_token)

    def _send_json(self, status: int, payload: dict) -> None:
        data = json.dumps(payload).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _record(self, body) -> None:
        if not self.log_path:
            return
        auth = self.headers.get("Authorization", "")
        entry = {"path": self.path, "auth": auth.removeprefix("Bearer "),
                 "body": body}
        with self.lock, open(self.log_path, "a", encoding="utf-8") as log:
            log.write(json.dumps(entry) + "\n")

    def do_GET(self):  # noqa: N802 - the stdlib's name
        if not self._authorized():
            self._send_json(401, {"error": {"message": "unauthorized"}})
            return
        self._record(None)
        if self.path.rstrip("/").endswith("/models"):
            self._send_json(200, {"object": "list", "data": [
                {"id": MODEL, "object": "model", "owned_by": "mock"}]})
        else:
            self._send_json(404, {"error": {"message": "not found"}})

    def do_POST(self):  # noqa: N802 - the stdlib's name
        if not self._authorized():
            self._send_json(401, {"error": {"message": "unauthorized"}})
            return
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            self._send_json(400, {"error": {"message": "bad content-length"}})
            return
        if length < 0:
            self._send_json(400, {"error": {"message": "bad content-length"}})
            return
        if length > MAX_BODY_BYTES:
            self._send_json(413, {"error": {"message": "body too large"}})
            return
        try:
            body = json.loads(self.rfile.read(length) or b"{}")
        except ValueError:
            body = {}
        self._record(body)
        if not self.path.rstrip("/").endswith("/chat/completions"):
            self._send_json(404, {"error": {"message": "not found"}})
            return
        message = reply(body, self.shell_command)
        if not body.get("stream"):
            self._send_json(200, {
                "id": "mock", "object": "chat.completion", "created": 0,
                "model": MODEL, "usage": USAGE,
                "choices": [{"index": 0, "message": message,
                             "finish_reason": "tool_calls"
                             if message.get("tool_calls") else "stop"}]})
            return
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Cache-Control", "no-cache")
        self.end_headers()
        for chunk in _chunks(message):
            self.wfile.write(f"data: {json.dumps(chunk)}\n\n".encode())
        self.wfile.write(b"data: [DONE]\n\n")
        self.wfile.flush()
        self.close_connection = True


def main(argv=None) -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--log")
    parser.add_argument("--command", default="true")
    args = parser.parse_args(argv)
    Handler.shell_command = args.command
    Handler.log_path = args.log
    Handler.expected_token = os.environ.get("MOCK_MODEL_TOKEN") or None
    server = ThreadingHTTPServer((args.host, args.port), Handler)
    print(f"mock model on http://{args.host}:{server.server_port}/v1",
          flush=True)
    server.serve_forever()


if __name__ == "__main__":
    main()
