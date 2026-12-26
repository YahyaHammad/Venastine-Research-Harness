"""ROADMAP_v3 §148 (UP8): a request goes to the address that was checked.

The first half drives the REAL httpx against a server on this machine, with
a certificate made for the test, because what matters is what arrives there:
the Host header, the TLS name and a certificate check that is the site's and
not the address's. `no_name_lookups` (conftest) fails any test here that
looks a name up, which is half of what these prove.
"""

import contextlib
import datetime
import importlib
import ipaddress
import socketserver
import ssl
import sys
import threading
import types
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from safety import policy_enforcement as policy
from tools.builtin import _net_common, _pinned, _robots, fetch_url

HERE = ("127.0.0.1",)
SITE = "site.example"
#: The real reader, taken before the conftest replaces it.
READ_ROBOTS = _robots._read


@pytest.fixture
def real_httpx(monkeypatch):
    """The genuine httpx for one test, as in test_fetch_url.py."""
    fake = sys.modules["httpx"]
    del sys.modules["httpx"]
    try:
        real = importlib.import_module("httpx")
    except ImportError:                                   # pragma: no cover
        sys.modules["httpx"] = fake
        pytest.skip("real httpx not installed")
    monkeypatch.setattr(fetch_url, "httpx", real)
    monkeypatch.setattr(_robots, "httpx", real)
    try:
        yield real
    finally:
        sys.modules["httpx"] = fake


@pytest.fixture
def no_proxy(monkeypatch):
    monkeypatch.setattr(_pinned, "getproxies", lambda: {})


def _certificate(folder, *names):
    """A self-signed certificate for *names*, as (path, path of its key)."""
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec

    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(x509.NameOID.COMMON_NAME, "test")])
    now = datetime.datetime.now(datetime.UTC)
    alternatives = []
    for each in names:
        try:
            alternatives.append(x509.IPAddress(ipaddress.ip_address(each)))
        except ValueError:
            alternatives.append(x509.DNSName(each))
    made = (x509.CertificateBuilder()
            .subject_name(name).issuer_name(name).public_key(key.public_key())
            .serial_number(x509.random_serial_number())
            .not_valid_before(now - datetime.timedelta(days=1))
            .not_valid_after(now + datetime.timedelta(days=1))
            .add_extension(x509.SubjectAlternativeName(alternatives), False)
            .add_extension(x509.BasicConstraints(ca=True, path_length=None),
                           True)
            .sign(key, hashes.SHA256()))
    cert, private = folder / "cert.pem", folder / "key.pem"
    cert.write_bytes(made.public_bytes(serialization.Encoding.PEM))
    private.write_bytes(key.private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption()))
    return cert, private


@contextlib.contextmanager
def _server(certificate=None):
    """A server on this machine. Yields (port, what each request said)."""
    seen = []

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            seen.append({"host": self.headers["Host"], "path": self.path,
                         "tls_name": names[-1] if names else None})
            moved = self.path == "/moved"
            body = b"" if moved else b"the page"
            self.send_response(302 if moved else 200)
            if moved:
                self.send_header("Location", "/new")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    class Quiet(ThreadingHTTPServer):
        def server_bind(self):
            # Not HTTPServer's, which also looks this machine's name up.
            socketserver.TCPServer.server_bind(self)
            self.server_name, self.server_port = self.server_address[:2]

        def handle_error(self, request, client_address):
            pass                    # a refused certificate ends in one

    names = []
    server = Quiet(("127.0.0.1", 0), Handler)
    if certificate is not None:
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.load_cert_chain(*map(str, certificate))
        context.sni_callback = lambda sock, name, ctx: names.append(name)
        server.socket = context.wrap_socket(server.socket, server_side=True)
    thread = threading.Thread(target=server.serve_forever, args=(0.01,),
                              daemon=True)
    thread.start()
    try:
        yield server.server_address[1], seen
    finally:
        server.shutdown()
        server.server_close()
        thread.join(5)


def _read(url, addresses=HERE):
    with _pinned.stream("GET", url, addresses, timeout=5) as response:
        response.read()
    return response


# ===========================================================================
# ---- What the site sees ---------------------------------------------------
# ===========================================================================

class TestOverHttp:

    def test_it_connects_to_the_address_and_names_the_site(self, real_httpx):
        with _server() as (port, seen):
            response = _read(f"http://{SITE}:{port}/a?b=c")
        assert response.text == "the page"
        assert seen == [{"host": f"{SITE}:{port}", "path": "/a?b=c",
                         "tls_name": None}]

    def test_the_client_keeps_the_sites_url(self, real_httpx):
        """fetch_url follows redirects from `next_request` and reports the
        URL, so neither may name the address."""
        with _server() as (port, _):
            response = _read(f"http://{SITE}:{port}/moved")
        assert str(response.request.url) == f"http://{SITE}:{port}/moved"
        assert str(response.next_request.url) == f"http://{SITE}:{port}/new"

    def test_a_redirect_is_the_callers_to_follow(self, real_httpx):
        with (pytest.raises(ValueError, match="redirect"),
              _pinned.stream("GET", "http://x.example/", HERE, timeout=5,
                             follow_redirects=True)):
            pass


class TestOverHttps:
    """The certificate is checked against the site's name, both ways."""

    def test_the_sites_own_certificate_is_accepted(self, real_httpx, tmp_path,
                                                   monkeypatch):
        certificate = _certificate(tmp_path, SITE)
        monkeypatch.setenv("SSL_CERT_FILE", str(certificate[0]))
        with _server(certificate) as (port, seen):
            assert _read(f"https://{SITE}:{port}/a").text == "the page"
        assert seen == [{"host": f"{SITE}:{port}", "path": "/a",
                         "tls_name": SITE}]

    @pytest.mark.parametrize("named", ["other.example", "127.0.0.1"])
    def test_any_other_certificate_is_refused(self, real_httpx, tmp_path,
                                              monkeypatch, named):
        """One for the address too: the address is where the request goes,
        never who it is for."""
        certificate = _certificate(tmp_path, named)
        monkeypatch.setenv("SSL_CERT_FILE", str(certificate[0]))
        with (_server(certificate) as (port, seen),
              pytest.raises(real_httpx.ConnectError, match="(?i)certificate")):
            _read(f"https://{SITE}:{port}/a")
        assert seen == []

    def test_a_certificate_nobody_vouches_for_is_refused(self, real_httpx,
                                                         tmp_path):
        with (_server(_certificate(tmp_path, SITE)) as (port, seen),
              pytest.raises(real_httpx.ConnectError, match="(?i)certificate")):
            _read(f"https://{SITE}:{port}/a")
        assert seen == []


# ===========================================================================
# ---- Which address --------------------------------------------------------
# ===========================================================================

@pytest.fixture
def wire(real_httpx, monkeypatch):
    """Real httpx with the last step before a socket replaced. `sent` holds
    (address, Host header, TLS name); `fails` maps an address to what a
    connection to it raises; `answers` maps a path to a response."""
    wire = types.SimpleNamespace(sent=[], fails={}, answers={})

    def handle(transport, request):
        address = request.url.host
        wire.sent.append((address, request.headers["host"],
                          request.extensions.get("sni_hostname")))
        if address in wire.fails:
            raise wire.fails[address]
        status, headers = wire.answers.get(request.url.path, (200, {}))
        return real_httpx.Response(status, headers=headers, text="the page")

    monkeypatch.setattr(real_httpx.HTTPTransport, "handle_request", handle)
    return wire


class TestTheAddresses:

    def test_the_next_one_is_tried_when_one_does_not_connect(
            self, wire, real_httpx):
        wire.fails = {"192.0.2.1": real_httpx.ConnectError("refused"),
                      "192.0.2.2": real_httpx.ConnectTimeout("slow")}
        _read(f"https://{SITE}/", ("192.0.2.1", "192.0.2.2", "192.0.2.3",
                                   "192.0.2.4"))
        assert [address for address, *_ in wire.sent] == [
            "192.0.2.1", "192.0.2.2", "192.0.2.3"]

    def test_the_last_ones_error_is_the_answer(self, wire, real_httpx):
        wire.fails = {"192.0.2.1": real_httpx.ConnectError("first"),
                      "192.0.2.2": real_httpx.ConnectError("second")}
        with pytest.raises(real_httpx.ConnectError, match="second"):
            _read(f"https://{SITE}/", ("192.0.2.1", "192.0.2.2"))

    def test_a_request_that_was_sent_is_not_sent_again(self, wire,
                                                       real_httpx):
        wire.fails = {"192.0.2.1": real_httpx.ReadTimeout("no answer")}
        with pytest.raises(real_httpx.ReadTimeout):
            _read(f"https://{SITE}/", ("192.0.2.1", "192.0.2.2"))
        assert len(wire.sent) == 1

    def test_an_ipv6_address(self, wire):
        _read(f"https://{SITE}:8443/", ("2001:db8::7",))
        assert wire.sent == [("2001:db8::7", f"{SITE}:8443", SITE)]


@pytest.fixture
def answers(monkeypatch):
    """What the resolver answers with, one list per lookup; the last one
    repeats. Returns that list and the names looked up."""
    queue, asked = [], []

    def lookup(host, port, *args, **kwargs):
        asked.append(host)
        now = queue.pop(0) if len(queue) > 1 else queue[0]
        return [(None, None, None, "", (address, 0)) for address in now]

    monkeypatch.setattr(policy.socket, "getaddrinfo", lookup)
    return queue, asked


class TestWhatThePolicySays:

    def test_every_address_once_in_the_resolvers_order(self, answers):
        answers[0].append(["93.184.216.35", "93.184.216.34",
                           "93.184.216.35"])
        assert policy.permitted_addresses(f"https://{SITE}/") == (
            None, ("93.184.216.35", "93.184.216.34"))

    def test_none_beside_a_refusal(self, answers):
        answers[0].append(["93.184.216.34", "10.0.0.7"])
        refusal, addresses = policy.permitted_addresses(f"https://{SITE}/")
        assert "non-public" in refusal and addresses == ()

    def test_an_address_written_as_one_is_its_own(self):
        assert policy.permitted_addresses("https://93.184.216.34/") == (
            None, ("93.184.216.34",))


# ===========================================================================
# ---- fetch_url and robots.txt ---------------------------------------------
# ===========================================================================

class TestTheTools:

    def test_the_address_checked_is_the_address_used(self, wire, answers,
                                                     no_proxy):
        """One lookup, though the name's next answer would be another."""
        answers[0].extend([["93.184.216.34"], ["93.184.216.99"]])
        result = fetch_url.run({"url": f"https://{SITE}/page"})
        assert result["content"] == "the page"
        assert result["url"] == f"https://{SITE}/page"
        assert wire.sent == [("93.184.216.34", SITE, SITE)]
        assert answers[1] == [SITE]

    def test_each_hop_goes_to_its_own_address(self, wire, answers, no_proxy):
        answers[0].extend([["93.184.216.34"], ["93.184.216.99"]])
        wire.answers["/page"] = (302, {"location": "https://b.example/new"})
        result = fetch_url.run({"url": f"https://{SITE}/page"})
        assert result["url"] == "https://b.example/new"
        assert wire.sent == [("93.184.216.34", SITE, SITE),
                             ("93.184.216.99", "b.example", "b.example")]

    def test_a_hop_the_check_refuses_is_not_sent(self, wire, answers,
                                                 no_proxy):
        answers[0].extend([["93.184.216.34"], ["10.0.0.7"]])
        wire.answers["/page"] = (302, {"location": "/again"})
        result = fetch_url.run({"url": f"https://{SITE}/page"})
        assert "non-public" in result["error"]
        assert len(wire.sent) == 1

    def test_robots_txt_goes_to_the_address_it_checked(self, wire, answers,
                                                       no_proxy):
        answers[0].append(["93.184.216.34"])
        assert READ_ROBOTS(f"https://{SITE}").rules is not None
        assert wire.sent == [("93.184.216.34", SITE, SITE)]
        assert answers[1] == [SITE]

    def test_behind_a_proxy_the_name_is_sent(self, wire, answers,
                                             monkeypatch):
        """The proxy connects, and some decide by name."""
        for name in ("HTTPS_PROXY", "https_proxy"):
            monkeypatch.setenv(name, "http://proxy.example:3128")
        for name in ("NO_PROXY", "no_proxy"):
            monkeypatch.delenv(name, raising=False)
        answers[0].append(["93.184.216.34"])
        fetch_url.run({"url": f"https://{SITE}/page"})
        assert wire.sent == [(SITE, SITE, None)]


class TestBehindAProxy:

    @pytest.mark.parametrize("proxies, url, expected", [
        ({}, "https://a.example/", False),
        ({"https": "http://p:1"}, "https://a.example/", True),
        ({"https": "http://p:1"}, "HTTPS://a.example/", True),
        ({"https": "http://p:1"}, "http://a.example/", False),
        ({"http": "http://p:1"}, "http://a.example/", True),
        ({"all": "socks5://p:1"}, "https://a.example/", True),
        ({"no": "a.example"}, "https://a.example/", False),
    ])
    def test_one_named_for_the_scheme(self, monkeypatch, proxies, url,
                                      expected):
        monkeypatch.setattr(_pinned, "getproxies", lambda: proxies)
        assert _pinned.behind_proxy(url) is expected


class TestTheMeter:

    def test_a_pinned_request_is_admitted_and_counted(self, wire, no_proxy,
                                                      monkeypatch):
        recorded = []
        monkeypatch.setattr(_net_common.TOOLS, "admit", lambda *a: None)
        monkeypatch.setattr(_net_common.TOOLS, "enabled", lambda: True)
        monkeypatch.setattr(_net_common.TOOLS, "record", recorded.append)
        with _net_common.stream("GET", f"https://{SITE}/", ("192.0.2.1",),
                                timeout=5) as response:
            response.read()
        assert len(recorded) == 1 and recorded[0] > 0
        assert wire.sent == [("192.0.2.1", SITE, SITE)]
