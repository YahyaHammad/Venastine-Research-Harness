"""
tools/builtin/_pinned.py

ROADMAP_v3 §148 (UP8). A request sent to an address that was already
checked.

`permitted_addresses` looks a host up and refuses it when any answer is not
a public address. The HTTP library then looked the same name up again for
itself, and nothing said the two answers were the same. A request opened
here connects to the addresses the check was given, in the order the
resolver gave them, and looks nothing up.

ONLY THE CONNECTION CHANGES. The rewrite is in the transport, below the
client, so the request the client keeps still names the host: the `Host`
header, a redirect's next address and an error's text are what they were.
The TLS name and the certificate check are the host's too, through httpx's
documented `sni_hostname` extension -- never the address's, which no
ordinary certificate names.

NOT BEHIND A PROXY. The proxy makes the connection and does its own lookup,
and an address in place of the name would defeat a proxy that decides by
name. So where the environment names a proxy for the scheme, the request is
sent as before (`behind_proxy`). `NO_PROXY` hosts are sent as before too:
httpx decides those by its own rules, and a second copy of them here could
send a request round the person's proxy.
"""

import contextlib
from collections.abc import Sequence
from urllib.parse import urlsplit
from urllib.request import getproxies


def behind_proxy(url: str) -> bool:
    """Whether the environment names a proxy for *url*'s scheme. The same
    source httpx reads: the variables, and on Windows and macOS the system's
    own settings."""
    proxies = getproxies()
    return bool(proxies.get(urlsplit(url).scheme.lower())
                or proxies.get("all"))


def _transport(addresses: Sequence[str]):
    import httpx

    class PinnedTransport(httpx.HTTPTransport):
        def handle_request(self, request):
            host = request.url.raw_host.decode("ascii")
            refused = None
            for address in addresses:
                sent = httpx.Request(
                    request.method, request.url.copy_with(host=address),
                    headers=request.headers, stream=request.stream,
                    extensions={**request.extensions, "sni_hostname": host})
                try:
                    return super().handle_request(sent)
                except (httpx.ConnectError, httpx.ConnectTimeout) as e:
                    # As a connection by name does: the next address the
                    # resolver gave. Nothing was sent on this one.
                    refused = e
            raise refused

    return PinnedTransport()


@contextlib.contextmanager
def stream(method: str, url: str, addresses: Sequence[str], *,
           timeout: float, follow_redirects: bool = False, headers=None):
    """`httpx.stream`, connected to one of *addresses*.

    A redirect is the caller's to follow: its host was not checked, so a
    client that followed one here would send it to this host's address."""
    import httpx

    if follow_redirects:
        raise ValueError("a pinned request cannot follow a redirect itself")
    with (httpx.Client(transport=_transport(addresses), timeout=timeout,
                       follow_redirects=False) as client,
          client.stream(method, url, headers=headers) as response):
        yield response
