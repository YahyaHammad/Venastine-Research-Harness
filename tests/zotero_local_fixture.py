"""A stand-in for Zotero's local API (ROADMAP_v3 §113, WT4).

The five read endpoints `zotero-fulltext` uses, over invented papers, on a
loopback port of its own. It RECORDS every request, method included, which
is the point of it: "read-only" is asserted from what the server was seen
to send, not from its README.

Shapes follow https://www.zotero.org/support/dev/web_api/v3/local_api and
the Web API pages it defers to. No real library was read to write it.
"""

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

VERSION = 7

LONG_KEY = "LONGPAPR"
LONG_CITEKEY = "marsh2019"
#: Said once, in the last paragraph: only a reader that pages gets to it.
LAST_WORDS = "The final sentence names the heron rookery at Eelgrass Point."


def long_text(paragraphs: int = 150, chars: int = 900) -> str:
    """About 135,000 characters, nearly three times `max_tool_output_chars`, with
    the quotes, backslashes and accents that JSON makes longer."""
    filler = 'The "tidal" creek\\marsh étude measured sediment again. '
    body = [(f"Paragraph {n}. " + filler * 40)[:chars].strip()
            for n in range(1, paragraphs + 1)]
    return "\n\n".join(body + [LAST_WORDS])


def _item(key, title, surname, year, citekey):
    return {"key": key, "version": VERSION, "data": {
        "key": key, "version": VERSION, "itemType": "journalArticle",
        "title": title, "date": str(year), "citationKey": citekey,
        "creators": [{"creatorType": "author", "firstName": "A.",
                      "lastName": surname}],
        "DOI": f"10.5555/{citekey}", "tags": [], "collections": []}}


def _pdf(key, parent):
    return {"key": key, "version": VERSION, "data": {
        "key": key, "version": VERSION, "itemType": "attachment",
        "parentItem": parent, "title": "Full Text PDF",
        "contentType": "application/pdf", "linkMode": "imported_file"}}


class FakeZotero:
    """`with FakeZotero() as z:` serves; `z.requests` is what it was asked."""

    def __init__(self, item_delay: float = 0.0):
        self.item_delay = item_delay
        self.requests: list = []
        self.items = [
            _item("PARENT01", "Sediment in tidal creeks", "Marsh", 2019,
                  LONG_CITEKEY),
            _pdf(LONG_KEY, "PARENT01"),
            _item("PARENT02", "A paper with no file", "Reed", 2021,
                  "reed2021"),
        ]
        self.fulltext = {LONG_KEY: long_text()}
        self._stop = threading.Event()
        self._server = ThreadingHTTPServer(("127.0.0.1", 0), self._handler())
        self._server.daemon_threads = True

    @property
    def base_url(self) -> str:
        return f"http://127.0.0.1:{self._server.server_address[1]}/api"

    @property
    def methods(self) -> set:
        return {method for method, _path in self.requests}

    def __enter__(self):
        threading.Thread(target=self._server.serve_forever,
                         args=(0.01,),
                         daemon=True).start()
        return self

    def __exit__(self, *exc):
        self._stop.set()
        self._server.shutdown()
        self._server.server_close()

    def answer(self, path: str, query: dict):
        """(status, JSON value) for one GET."""
        prefix = "/api/users/0"
        if not path.startswith(prefix):
            return 404, None
        parts = [p for p in path[len(prefix):].split("/") if p]
        if parts == ["items"]:
            self._stop.wait(self.item_delay)
            if query.get("format") == ["versions"]:
                return 200, {}
            found = self.items
            if "itemKey" in query:
                wanted = query["itemKey"][0].split(",")
                found = [i for i in found if i["key"] in wanted]
            if "q" in query:
                words = query["q"][0].lower().split()
                found = [i for i in found
                         if all(w in json.dumps(i).lower() for w in words)]
            start = int(query.get("start", ["0"])[0])
            return 200, found[start:]
        if len(parts) == 3 and parts[0] == "items":
            if parts[2] == "fulltext" and parts[1] in self.fulltext:
                return 200, {"content": self.fulltext[parts[1]],
                             "indexedPages": 40, "totalPages": 40}
            if parts[2] == "children":
                return 200, [i for i in self.items
                             if i["data"].get("parentItem") == parts[1]]
        if parts == ["collections"]:
            return 200, []
        if parts == ["fulltext"]:
            return 200, {}
        return 404, None

    def _handler(fake):
        class Handler(BaseHTTPRequestHandler):
            def _serve(self):
                url = urlsplit(self.path)
                fake.requests.append((self.command, url.path))
                status, value = ((405, None) if self.command != "GET" else
                                 fake.answer(url.path, parse_qs(url.query)))
                body = b"" if value is None else json.dumps(value).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Last-Modified-Version", str(VERSION))
                self.send_header("Zotero-Server-ID", "FAKEZOTERO01")
                self.end_headers()
                self.wfile.write(body)

            do_GET = do_POST = do_PUT = do_PATCH = do_DELETE = _serve
            do_HEAD = do_OPTIONS = _serve

            def log_message(self, *args):
                """Quiet: pytest's output is not a server log."""

        return Handler
