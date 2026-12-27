"""ROADMAP_v4 §166 (PN61-PN66). A plugin held to the hosts it declares.

Three layers, each where it can be tested best. The two ends of the pipe run
in this process over a socket pair, with real sockets on loopback, so what
the outside end refuses is asked of the code that decides. The harness's side
(what is asked, granted and said) runs with a resolver of the test's own.
And the whole thing runs for real, twice: enclosed as a process on Linux,
where a machine that allows it is held and one that does not is refused, and
in containers in the `integration` job, where a plugin tries every way out.
"""

from __future__ import annotations

import ipaddress
import json
import os
import random
import socket
import ssl
import struct
import subprocess  # nosec B404 - the integration test's `ps` and the world container
import sys
import threading
import time
import types
import urllib.request

import pytest

import config
from core import (
    plugin_connector,
    plugin_contacts,
    plugin_network,
    plugin_store,
    plugin_tools,
)
from core.plugin_connector import (
    ASKED,
    CREDIT,
    DATA,
    EOF,
    HEAD,
    NEVER,
    OPEN,
    PRIVATE,
    PUBLIC,
    READY,
    WINDOW,
    Inside,
    Link,
    LinkBroken,
    Outside,
)
from security import confine, sandbox
from tests.test_plugin_tools import (  # noqa: F401 -- `home` and `project` are fixtures
    Asked,
    call,
    home,
    install,
    project,
    tool_files,
)
from tests.test_plugins import HOST, contacts, run

LINUX = sys.platform.startswith("linux")


# ---------------------------------------------------------------------------
# ---- which addresses --------------------------------------------------------
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("address, where", [
    ("93.184.216.34", PUBLIC), ("2606:4700::1", PUBLIC),
    ("64:ff9b::808:808", PUBLIC),
    ("10.1.2.3", PRIVATE), ("192.168.1.1", PRIVATE), ("100.64.1.1", PRIVATE),
    ("198.18.0.1", PRIVATE), ("fd00::1", PRIVATE), ("fec0::1", PRIVATE),
    ("::ffff:10.0.0.1", PRIVATE), ("64:ff9b::a00:5", PRIVATE),
    ("::10.0.0.5", PRIVATE),
    ("127.0.0.1", NEVER), ("127.9.9.9", NEVER),
    ("0.0.0.0", NEVER),  # nosec B104 - judged, never bound
    ("169.254.169.254", NEVER), ("100.100.100.200", NEVER),
    ("224.0.0.1", NEVER), ("255.255.255.255", NEVER),
    ("::1", NEVER), ("::", NEVER), ("fe80::1%eth0", NEVER),
    ("fd00:ec2::254", NEVER), ("ff02::1", NEVER),
    ("::ffff:127.0.0.1", NEVER), ("64:ff9b::a9fe:a9fe", NEVER),
    ("::ffff:169.254.169.254", NEVER), ("::127.0.0.1", NEVER),
    ("2002:7f00:1::", NEVER), ("2001:0:1::1", NEVER),
])
def test_where_an_address_is(address, where):
    assert plugin_connector.judge(address) == where


def test_what_a_manifest_may_not_name_is_never_connected_to():
    """core/plugin_connector.py imports nothing of the harness, so its list
    is its own. It is held to the one the manifest's parser refuses."""
    for net in plugin_contacts.METADATA_NETWORKS:
        assert plugin_connector.judge(str(net[0])) == NEVER
        assert plugin_connector.judge(str(net[-1])) == NEVER


# ---------------------------------------------------------------------------
# ---- the two ends of the pipe ------------------------------------------------
# ---------------------------------------------------------------------------

def echo_server(answer=None):
    """A server on loopback: what it was sent comes back, then its end."""
    listening = socket.create_server(("127.0.0.1", 0))
    seen = []

    def serve(sock):
        with sock:
            while True:
                try:
                    data = sock.recv(65536)
                except OSError:
                    return
                if not data:
                    return
                seen.append(data)
                try:
                    sock.sendall(answer if answer is not None else data)
                except OSError:
                    return

    def accept():
        while True:
            try:
                sock, _ = listening.accept()
            except OSError:
                return
            threading.Thread(target=serve, args=(sock,), daemon=True).start()

    threading.Thread(target=accept, daemon=True).start()
    return types.SimpleNamespace(port=listening.getsockname()[1], seen=seen,
                                 close=listening.close)


def free_port() -> int:
    with socket.create_server(("127.0.0.1", 0)) as sock:
        return sock.getsockname()[1]


class Pair:
    """Both ends joined, with one door to `port`. `connect()` is the
    plugin's own connection to it."""

    def __init__(self, port, *, host="api.example.org", find=None, proxy=None,
                 **door):
        self.door = {"host": host, "port": port, "shown": f"{host}:{port}",
                     "named": True, "private": False, "tls": "none",
                     "proxy": False, **door}
        self.events, self.told = [], threading.Condition()
        ours, theirs = socket.socketpair()
        self._pipes = (ours, theirs)
        self.outside = Outside([self.door], self._tell, proxy,
                               find or (lambda host, port: ["127.0.0.1"]))
        self.at = free_port()
        end = plugin_connector._SocketEnd
        self.inside = Inside(Link(end(theirs), end(theirs)),
                             [("127.0.0.1", self.at, False)], names=False)
        link = Link(end(ours), end(ours))
        threading.Thread(target=self._run, args=(link,), daemon=True).start()
        threading.Thread(target=self._run_inside, daemon=True).start()
        self.wait("ready")

    def _run(self, link):
        try:
            self.outside.run(link)
        except OSError:
            pass

    def _run_inside(self):
        try:
            self.inside.run()
        except OSError:
            pass

    def _tell(self, event):
        with self.told:
            self.events.append(event)
            self.told.notify_all()

    def wait(self, kind) -> dict:
        def found():
            return next((e for e in self.events if e["event"] == kind), None)
        with self.told:
            assert self.told.wait_for(found, 10), (kind, self.events)
            return found()

    def connect(self):
        sock = socket.create_connection(("127.0.0.1", self.at), 10)
        return sock

    def ask(self, data: bytes) -> bytes:
        with self.connect() as sock:
            sock.sendall(data)
            sock.shutdown(socket.SHUT_WR)
            return read_all(sock)

    def refusal(self, data=b"hello") -> str:
        """Why a connection was refused; the plugin saw it end with
        nothing, or an error, and never a byte."""
        try:
            assert self.ask(data) == b""
        except OSError:
            pass
        return self.wait("refused")["reason"]

    def close(self):
        for sock in self._pipes:
            # A close alone does not wake the thread that reads it.
            try:
                sock.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            sock.close()


def read_all(sock) -> bytes:
    parts = []
    while part := sock.recv(65536):
        parts.append(part)
    return b"".join(parts)


@pytest.fixture
def server():
    found = echo_server()
    yield found
    found.close()


@pytest.fixture
def pair(server, monkeypatch):
    """Makes a Pair. Loopback stands in for the internet: the rules it
    would break are tested where the test says so."""
    made = []
    monkeypatch.setattr(plugin_connector, "judge",
                        lambda address: {"127.0.0.1": PUBLIC}.get(
                            address, plugin_connector_judge(address)))
    monkeypatch.setattr(plugin_connector, "_is_here", lambda sock: False)

    def make(port=None, **kwargs):
        made.append(Pair(port or server.port, **kwargs))
        return made[-1]
    yield make
    for one in made:
        one.close()


plugin_connector_judge = plugin_connector.judge


class TestAConnection:

    def test_bytes_go_both_ways_and_the_end_does_too(self, pair, server):
        assert pair().ask(b"ping") == b"ping"
        assert b"".join(server.seen) == b"ping"

    def test_many_at_once_and_far_more_than_the_window(self, pair):
        """Each is carried whole while the others are, which the window
        and the credits are for."""
        one = pair()
        sent = [random.Random(i).randbytes(5 * WINDOW)  # nosec B311 - test bytes
                for i in range(6)]
        got = [None] * len(sent)

        def ask(i):
            with one.connect() as sock:
                def write():
                    sock.sendall(sent[i])
                    sock.shutdown(socket.SHUT_WR)
                threading.Thread(target=write, daemon=True).start()
                got[i] = read_all(sock)
        threads = [threading.Thread(target=ask, args=(i,))
                   for i in range(len(sent))]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(30)
        assert got == sent

    def test_one_that_does_not_read_holds_up_nobody_else(self, pair):
        one = pair()
        with one.connect() as stuck:
            stuck.settimeout(1)
            with pytest.raises(TimeoutError):
                while True:
                    stuck.sendall(b"x" * 65536)
            assert one.ask(b"ping") == b"ping"

    def test_what_it_came_to_is_counted_while_it_is_open(self, pair):
        one = pair()
        with one.connect() as sock:
            sock.sendall(b"12345")
            assert sock.recv(5) == b"12345"
            one.outside.settle(7)
            assert one.wait("settled")["id"] == 7
            assert one.wait("traffic")["hosts"] == {
                one.door["shown"]: [1, 5, 5]}


class TestWhatIsRefused:

    @pytest.mark.parametrize("addresses, said", [
        (["127.0.0.2"], "leads to this computer"),
        (["169.254.169.254"], "leads to this computer"),
        (["10.0.0.5"], "leads into your own network now"),
        # One allowed address does not excuse the other.
        (["127.0.0.1", "10.0.0.5"], "leads into your own network now"),
        ([], "it has no address"),
    ])
    def test_a_name_that_leads_somewhere_else(self, pair, server, addresses,
                                              said):
        one = pair(find=lambda host, port: addresses)
        assert said in one.refusal()
        assert one.wait("refused")["private"] is ("own network" in said)
        assert server.seen == []

    def test_your_own_network_when_you_allowed_it(self, pair, monkeypatch):
        monkeypatch.setattr(plugin_connector, "judge", lambda a: PRIVATE)
        assert pair(private=True).ask(b"ping") == b"ping"

    def test_this_computer_by_its_own_address(self, pair, server, monkeypatch):
        """Named by the address it has on your network, which is private
        and allowed, and still this computer."""
        monkeypatch.setattr(plugin_connector, "judge", lambda a: PRIVATE)
        monkeypatch.setattr(plugin_connector, "_is_here", lambda sock: True)
        assert "leads to this computer" in pair(private=True).refusal()
        assert server.seen == []

    def test_the_address_judged_is_the_one_connected_to(self, pair, server):
        """A name whose answer changes: it is looked up once for each
        connection, and never again in between."""
        answers = iter([["127.0.0.1"], ["10.0.0.5"]])
        one = pair(find=lambda host, port: next(answers))
        assert one.ask(b"ping") == b"ping"
        assert "your own network" in one.refusal()

    def test_a_name_nobody_answers_for(self, pair):
        def find(host, port):
            raise socket.gaierror(-2, "Name or service not known")
        assert "could not be looked up" in pair(find=find).refusal()

    def test_a_host_that_is_not_listening(self, pair):
        assert "refused" in pair(free_port()).refusal().lower()

    def test_the_plugin_reads_an_error_and_not_an_end(self, pair):
        if not LINUX:
            pytest.skip("the inside end runs on Linux only")
        one = pair(find=lambda host, port: ["10.0.0.5"])
        with one.connect() as sock, pytest.raises(ConnectionResetError):
            sock.recv(1)

    def test_the_same_refusal_is_told_once_a_call(self, pair):
        one = pair(find=lambda host, port: ["10.0.0.5"])
        for _ in range(2):
            one.outside.begin()
            for _ in range(3):
                one.refusal()
        assert [e["event"] for e in one.events].count("refused") == 2


def greeting(name) -> bytes:
    """What a TLS client that wants `name` sends first."""
    context = ssl.create_default_context()
    context.check_hostname = False
    arrived, sent = ssl.MemoryBIO(), ssl.MemoryBIO()
    with pytest.raises(ssl.SSLWantReadError):
        context.wrap_bio(arrived, sent, server_hostname=name).do_handshake()
    return sent.read()


class TestTheSiteItAsksFor:

    @pytest.mark.parametrize("name", ["api.example.org", "API.Example.ORG"])
    def test_its_own_goes_through_unchanged(self, pair, server, name):
        hello = greeting(name)
        assert pair(tls="always").ask(hello) == hello
        assert b"".join(server.seen) == hello

    def test_a_greeting_that_comes_in_pieces(self, pair):
        hello = greeting("api.example.org")
        with pair(tls="always").connect() as sock:
            for at in range(0, len(hello), 100):
                sock.sendall(hello[at:at + 100])
                time.sleep(0.01)
            sock.shutdown(socket.SHUT_WR)
            assert read_all(sock) == hello

    @pytest.mark.parametrize("first, said", [
        (lambda: greeting("evil.example"), "for another site"),
        (lambda: greeting("sub.api.example.org"), "for another site"),
        (lambda: greeting(None), "names no site"),
        (lambda: b"GET / HTTP/1.1\r\nHost: evil.example\r\n\r\n",
         "did not use TLS"),
        (lambda: b"\x16\x03\x01\x00\x05hello", "cannot be read"),
    ])
    @pytest.mark.parametrize("tls", ["always", "if-used"])
    def test_another(self, pair, server, first, said, tls):
        data = first()
        one = pair(tls=tls)
        if tls == "if-used" and data[:1] != b"\x16":
            assert one.ask(data) == data        # plain HTTP on such a port
            return
        assert said in one.refusal(data)
        assert server.seen == []

    @pytest.mark.parametrize("name, ok", [
        (None, True), ("evil.example", False)])
    def test_a_contact_that_is_an_address(self, pair, name, ok):
        one = pair(host="93.184.216.34", named=False, tls="always")
        hello = greeting(name)
        if ok:
            assert one.ask(hello) == hello
        else:
            assert "for another site" in one.refusal(hello)

    def test_a_port_that_is_not_checked_waits_for_nothing(self, pair,
                                                          monkeypatch):
        """SSH's server speaks first, so its door cannot wait to hear from
        the client."""
        talker = socket.create_server(("127.0.0.1", 0))

        def talk():
            sock, _ = talker.accept()
            sock.sendall(b"SSH-2.0-test\r\n")
        threading.Thread(target=talk, daemon=True).start()
        with pair(talker.getsockname()[1]).connect() as sock:
            assert sock.recv(64) == b"SSH-2.0-test\r\n"
        talker.close()


class TestYourProxy:

    def _proxy(self, answer):
        found = echo_server(answer)
        return found, {"host": "127.0.0.1", "port": found.port,
                       "login": "me:pass"}

    def test_it_makes_the_connection_by_name(self, pair, server):
        proxy, setup = self._proxy(b"HTTP/1.1 200 OK\r\n\r\n")
        one = pair(proxy=setup)
        one.door["proxy"] = True
        with one.connect() as sock:
            sock.sendall(b"x")
            sock.settimeout(5)
            assert sock.recv(64)      # the stand-in answers whatever it gets
        asked = proxy.seen[0].decode()
        assert asked.startswith(f"CONNECT api.example.org:{server.port} HTTP")
        assert "Proxy-Authorization: Basic bWU6cGFzcw==" in asked
        assert server.seen == []

    def test_a_no_from_it_is_said_without_your_password(self, pair):
        _, setup = self._proxy(b"HTTP/1.1 407 Who are you\r\n\r\n")
        one = pair(proxy=setup)
        one.door["proxy"] = True
        said = one.refusal()
        assert said == "your proxy refused it (407)"

    def test_your_own_network_is_not_asked_of_it(self, pair, monkeypatch):
        monkeypatch.setattr(plugin_connector, "judge", lambda a: PRIVATE)
        proxy, setup = self._proxy(b"HTTP/1.1 200 OK\r\n\r\n")
        one = pair(proxy=setup, private=True)
        one.door["proxy"] = True
        assert one.ask(b"ping") == b"ping" and proxy.seen == []


class TestTheInsideEndIsNotTrusted:
    """What it sends decides nothing but which declared host, and anything
    out of the ordinary ends its network."""

    DOOR = {"host": "a.example", "port": 1, "shown": "a.example:1",
            "named": True, "private": False, "tls": "always", "proxy": False}

    def _send(self, *frames) -> list:
        ours, theirs = socket.socketpair()
        events = []
        end = plugin_connector._SocketEnd
        with ours, theirs:
            data = b"".join(HEAD.pack(kind, number, len(body)) + body
                            for kind, number, body in frames)

            def write():
                try:
                    theirs.sendall(data)
                    theirs.shutdown(socket.SHUT_WR)
                except OSError:
                    pass  # it stopped listening, which is the point
            threading.Thread(target=write, daemon=True).start()
            Outside([self.DOOR], events.append, find=lambda h, p: []).run(
                Link(end(ours), end(ours)))
        return events

    @pytest.mark.parametrize("frames", [
        [(OPEN, 1, struct.pack("!H", 1))],                 # no such door
        [(OPEN, 1, struct.pack("!H", 65535))],
        [(OPEN, 1, b"evil.example:443")],                  # a name is not one
        [(OPEN, 1, b"\0\0"), (OPEN, 1, b"\0\0")],
        [(OPEN, n, b"\0\0") for n in range(1, 200)],
        [(OPEN, 1, b"\0\0"), (CREDIT, 1, struct.pack("!I", 1))],
        [(OPEN, 1, b"\0\0"), (CREDIT, 1, b"many")],
        [(OPEN, 1, b"\0\0"),
         *[(DATA, 1, b"\x16" * 60_000)] * (WINDOW // 60_000 + 3)],
        [(OPEN, 1, b"\0\0"), (EOF, 1, b""), (DATA, 1, b"x")],
        [(99, 0, b"")],
        [(0, 0, b"")],
    ])
    def test_what_ends_it(self, frames, monkeypatch):
        # Its door never reads, so nothing gives the window back.
        monkeypatch.setattr(Outside, "_serve", lambda *a: None)
        with pytest.raises(LinkBroken):
            self._send(*frames)

    def test_a_frame_for_a_connection_that_is_over_is_late(self):
        assert self._send((DATA, 9, b"x"), (EOF, 9, b""),
                          (CREDIT, 9, b"\0\0\0\1"), (READY, 0, b"")) == [
                              {"event": "ready"}]

    def test_random_bytes_end_it_and_nothing_else(self):
        for seed in range(60):
            rng = random.Random(seed)  # nosec B311 - test bytes
            frames = [(rng.randrange(0, 12), rng.choice([0, 1, 2, 2**32 - 1]),
                       rng.randbytes(rng.randrange(0, 40)))
                      for _ in range(40)]
            try:
                self._send(*frames)
            except LinkBroken:
                pass

    def test_a_name_it_asked_for_is_cleaned_cut_and_told_once(self):
        names = [b"Evil.Example", b"evil.example", b"\x1b[31mred\n.example",
                 b"a" * 250, b"", b"1.0.1.127.in-addr.arpa",
                 *[b"n%d.example" % n for n in range(40)]]
        told = [e["name"] for e in self._send(
            *[(ASKED, 0, name) for name in names])]
        assert told[:3] == ["evil.example", "??31mred?.example", "a" * 100]
        assert len(told) == plugin_connector.MAX_UNDECLARED


def test_the_inside_end_listens_on_the_address_it_was_given_and_no_other():
    for address in ("", "localhost"):
        with pytest.raises(ValueError):
            Inside(None, [(address, 0, False)], names=False)


def test_the_inside_end_answers_no_such_name():
    asked = (b"\xab\xcd\x01\x00\0\1\0\0\0\0\0\0" b"\4evil\7example\0" b"\0\1\0\1")
    assert plugin_connector._asked_name(asked) == b"evil.example"
    answer = plugin_connector._no_such_name(asked)
    assert answer[:2] == b"\xab\xcd" and answer[3] & 15 == 3
    assert answer[12:] == asked[12:]


# ---------------------------------------------------------------------------
# ---- the harness's side --------------------------------------------------------
# ---------------------------------------------------------------------------

RECORD = types.SimpleNamespace(name="words", id="text/words")


def contact(*hosts, kind="web", name="c"):
    return plugin_contacts.Contact(name, "why", (("probe", "read"),), kind,
                                   hosts)


def network(*made, private=()):
    found = [c for c in made]
    return plugin_network.Network(
        RECORD, found, {}, plugin_contacts.hosts(found, {}), private)


@pytest.fixture
def no_proxies(monkeypatch):
    monkeypatch.setattr(plugin_network, "getproxies", dict)
    monkeypatch.setattr(plugin_network, "proxy_bypass", lambda host: False)


class TestThePlan:

    def test_a_name_has_one_address_and_an_address_is_itself(self, no_proxies):
        plan = network(contact("b.example:443", "a.example:443",
                               "a.example:8443"),
                       contact("10.0.0.5:22", kind="compute", name="d"))
        assert [(d["shown"], row[:3]) for d, row in
                zip(plan.doors, plan._inside, strict=True)] == [
            ("10.0.0.5:22", ("10.0.0.5", 22, True)),
            ("a.example:443", ("127.1.0.1", 443, False)),
            ("a.example:8443", ("127.1.0.1", 8443, False)),
            ("b.example:443", ("127.1.0.2", 443, False))]
        assert plan._hosts_file() == (
            "127.0.0.1\tlocalhost\n::1\tlocalhost\n"
            "127.1.0.1\ta.example\n127.1.0.2\tb.example\n")

    @pytest.mark.parametrize("host, kind, tls", [
        ("a.example:443", "web", "always"),
        ("a.example:443", "compute", "always"),
        ("a.example:8080", "web", "if-used"),
        ("a.example:22", "compute", "none"),
        ("a.example:50052", "instrument", "none")])
    def test_which_connections_say_their_site(self, no_proxies, host, kind,
                                              tls):
        (door,) = network(contact(host, kind=kind)).doors
        assert door["tls"] == tls

    def test_only_what_you_were_shown_may_lead_home(self, no_proxies):
        plan = network(contact("a.example:443", "b.example:443",
                               "10.0.0.5:443", "[fd00::5]:443", "nas:443",
                               "93.184.216.34:443"),
                       private=["b.example:443"])
        assert {d["shown"] for d in plan.doors if d["private"]} == {
            "b.example:443", "10.0.0.5:443", "[fd00::5]:443", "nas:443"}

    def test_two_hundred_and_fifty_six_hosts_have_an_address_each(
            self, no_proxies):
        plan = network(contact(*[f"h{n}.example:443" for n in range(256)]))
        addresses = {row[0] for row in plan._inside}
        assert len(addresses) == 256
        assert all(ipaddress.ip_address(a).is_loopback for a in addresses)

    @pytest.mark.parametrize("named, login, used", [
        ({}, None, None),
        ({"https": "http://proxy.corp:3128"}, None, ("proxy.corp", 3128)),
        ({"all": "http://me:p%40ss@proxy.corp"}, "me:p@ss", ("proxy.corp", 80)),
        ({"https": "proxy.corp:3128"}, None, ("proxy.corp", 3128)),
        ({"https": "socks5://proxy.corp:1080"}, None, None)])
    def test_your_proxy(self, monkeypatch, named, login, used):
        monkeypatch.setattr(plugin_network, "getproxies", lambda: named)
        found = plugin_network._proxy()
        assert found == (used and {"host": used[0], "port": used[1],
                                   "login": login})

    def test_a_web_contact_uses_it_and_ssh_does_not(self, monkeypatch):
        monkeypatch.setattr(plugin_network, "proxy_bypass",
                            lambda host: host == "near.example")
        plan = network(contact("a.example:443", "near.example:443"),
                       contact("lab.example:22", kind="compute", name="d"))
        assert {d["shown"]: d["proxy"] for d in plan.doors} == {
            "a.example:443": True, "near.example:443": False,
            "lab.example:22": False}


class TestTheContainers:

    @pytest.fixture(autouse=True)
    def _runtime(self, monkeypatch, no_proxies):
        monkeypatch.setattr(sandbox, "known_runtime", lambda: "docker")

    def _argv(self, tmp_path, *made) -> list:
        plan = network(*made)
        plan.folder = str(tmp_path)
        return plan._container_argv()

    def test_the_networks_own_has_no_way_out_and_no_plugin_file(self,
                                                                tmp_path):
        argv = self._argv(tmp_path, contact("a.example:443"))
        assert argv[argv.index("--network") + 1] == "none"
        assert [argv[i + 1] for i, a in enumerate(argv)
                if a == "--cap-add"] == ["NET_BIND_SERVICE"]
        assert "ALL" in argv and "--sysctl" not in argv
        mounts = [argv[i + 1] for i, a in enumerate(argv) if a == "-v"]
        assert len(mounts) == 3 and all(m.endswith(":ro") for m in mounts)
        assert argv[-6:] == ["python", "-I", "-S", "-B",
                             plugin_network.CONNECTOR_INSIDE, "inside"]

    def test_an_address_takes_the_right_to_add_it(self, tmp_path):
        argv = self._argv(tmp_path, contact("[2001:db8::5]:443"))
        assert "NET_ADMIN" in argv
        assert "net.ipv6.conf.lo.disable_ipv6=0" in argv

    def test_the_plugins_joins_it_and_gains_nothing(self, tmp_path):
        argv = sandbox._docker_argv(
            "", str(tmp_path), False, False, "docker", "n",
            workspace_access="none", network_of="the-network",
            program=["python"])
        assert argv[argv.index("--network") + 1] == "container:the-network"
        assert "--cap-add" not in argv and "HTTPS_PROXY=" in argv

    def test_a_way_out_beside_it_is_refused(self, tmp_path):
        for more in ({"network_of": "x"}, {"network_rights": ()}):
            with pytest.raises(ValueError):
                sandbox._docker_argv("", str(tmp_path), True, False, "docker",
                                     "n", **more)


# ---- what is asked, and what is granted -------------------------------------

@pytest.fixture
def grants(project, tmp_path, monkeypatch, no_plugin_network):  # noqa: F811
    """Process isolation, and a resolver whose answers the test sets."""
    monkeypatch.setattr(config, "PLUGIN_TOOL_ISOLATION", "process")
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    monkeypatch.setattr(config, "WORKSPACE_DIR", str(workspace))
    answers = {}

    def lookup(host, port):
        found = answers.get(host, ["93.184.216.34"])
        if isinstance(found, Exception):
            raise found
        return found
    monkeypatch.setattr(plugin_connector, "lookup", lookup)
    yield answers
    plugin_tools.reset()


class TestANameThatLeadsHome:

    def _grant(self) -> dict:
        record = plugin_store.installed()["words"]
        from core import config_loader
        return plugin_store.grant(config_loader.get_project_path(), record.id,
                                  origin=plugin_store.origin(record))

    @pytest.mark.parametrize("addresses, private", [
        (["10.0.0.5"], [HOST]),
        (["93.184.216.34", "10.0.0.5"], [HOST]),
        (["93.184.216.34"], []),
        # Never allowed, so there is nothing of it to agree to.
        (["127.0.0.1"], []),
        (socket.gaierror(-2, "no"), []),
    ])
    def test_you_are_shown_it_and_your_yes_covers_it(self, grants, tmp_path,
                                                     addresses, private):
        grants["api.example.org"] = addresses
        install(tmp_path, tool_files(network=True))
        asked = Asked()
        assert call({"action": "echo"}, channel=asked.channel)["network"]
        body = asked.requests[0].payload["body"]
        assert (f"{HOST} (on your own network now)" in body) is bool(private)
        assert self._grant()["private"] == private

    def test_a_no_allows_nothing(self, grants, tmp_path):
        grants["api.example.org"] = ["10.0.0.5"]
        install(tmp_path, tool_files(network=True))
        call({"action": "echo"}, channel=Asked(False).channel)
        assert self._grant()["private"] == []

    def _moved(self, grants, tmp_path):
        install(tmp_path, tool_files(network=True))
        call({"action": "echo"}, channel=Asked().channel)
        grants["api.example.org"] = ["10.0.0.5"]
        seen = plugin_network.Network(
            plugin_store.installed()["words"], (), {}, ())
        seen._heard({"event": "refused", "host": HOST, "private": True,
                     "reason": "it leads into your own network now"})

    def test_one_that_moved_there_is_asked_about_again(self, grants, tmp_path):
        self._moved(grants, tmp_path)
        asked = Asked()
        assert call({"action": "echo"}, channel=asked.channel)["network"]
        body = asked.requests[0].payload["body"]
        assert f"{HOST} leads into your own network now, which it did" in body
        assert self._grant()["private"] == [HOST]
        call({"action": "echo"}, channel=asked.channel)
        assert len(asked.requests) == 1

    def test_and_a_no_to_that_takes_the_network(self, grants, tmp_path):
        self._moved(grants, tmp_path)
        result = call({"action": "echo"}, channel=Asked(False).channel)
        assert result["network"] is False and result["access"] == "read"

    def test_with_nobody_there_it_stays_refused_and_the_rest_granted(
            self, grants, tmp_path):
        self._moved(grants, tmp_path)
        assert call({"action": "echo"})["network"] is True
        assert self._grant()["private"] == []

    def test_plugin_access_looks_too(self, grants, tmp_path):
        grants["api.example.org"] = ["192.168.1.9"]
        install(tmp_path, tool_files(network=True))
        said = run("access words network on").text
        assert f"On your own network now: {HOST}." in said
        assert self._grant()["private"] == [HOST]
        assert f"{HOST} (on your own network now)" in run("info words").text

    def test_a_lookup_that_hangs_is_not_waited_for(self, monkeypatch):
        monkeypatch.setattr(plugin_network, "LOOKUP_TIMEOUT_S", 0.05)
        monkeypatch.setattr(plugin_connector, "lookup",
                            lambda host, port: time.sleep(5))
        started = time.monotonic()
        assert plugin_network.leads_home([HOST]) == set()
        assert time.monotonic() - started < 3


class TestWhatIsSaid:

    @pytest.mark.parametrize("isolation, system, held", [
        ("container", "win32", True), ("container", "darwin", True),
        ("process", "linux", True),
        ("process", "win32", False), ("process", "darwin", False)])
    def test_whether_it_is_held(self, monkeypatch, isolation, system, held):
        monkeypatch.setattr(config, "PLUGIN_TOOL_ISOLATION", isolation)
        monkeypatch.setattr(sys, "platform", system)
        said = plugin_tools.hosts_phrase()
        assert said == "It can reach these and nothing else." if held else (
            said.startswith("NOTHING HOLDS IT TO THIS LIST"))

    def test_where_nothing_holds_it_no_network_is_made(self, monkeypatch):
        monkeypatch.setattr(plugin_tools, "holds_hosts", lambda: False)
        assert plugin_tools.open_network(
            RECORD, (), {}, {"network": True, "hosts": [HOST],
                             "private": []}) is None

    def test_info_names_what_was_reached_and_refused(self, grants, tmp_path):
        install(tmp_path, tool_files(network=True))
        seen = plugin_network.Network(
            plugin_store.installed()["words"], (), {}, ())
        for event in (
                {"event": "traffic", "hosts": {HOST: [2, 1500, 2_000_000]}},
                {"event": "refused", "host": HOST, "reason": "why",
                 "private": False},
                {"event": "undeclared", "name": "evil.example"}):
            seen._heard(event)
        text = run("info words").text
        assert f"{HOST}: 2 connections, 2 KB sent and 2 MB received." in text
        assert f"Refused {HOST}: why." in text
        assert "since it does not declare them: evil.example." in text

    def test_a_network_that_does_not_start_is_a_call_that_does_not_run(
            self, grants, tmp_path, monkeypatch):
        def fails(record, contacts, settings, grant):
            raise plugin_network.NetworkError("no reason")
        monkeypatch.setattr(plugin_tools, "open_network", fails)
        install(tmp_path, tool_files(network=True))
        said = call({"action": "echo"}, channel=Asked().channel)["error"]
        assert "did not start, so it does not run: no reason" in said


# ---------------------------------------------------------------------------
# ---- for real: a process in a network of its own ------------------------------
# ---------------------------------------------------------------------------

#: Every way out this file knows, tried by the plugin itself. Each line of
#: the answer is `what: OPEN` or the error it met.
ESCAPES = '''
import os, socket
def tried(what, attempt):
    try:
        attempt()
        print(what + ": OPEN")
    except OSError as exc:
        print(what + ": " + type(exc).__name__)
def to(host, port):
    return lambda: socket.create_connection((host, port), 3)
def udp():
    socket.socket(socket.AF_INET, socket.SOCK_DGRAM).sendto(b"x", ("1.1.1.1", 53))
def raw():
    socket.socket(socket.AF_INET, socket.SOCK_RAW, socket.IPPROTO_ICMP).sendto(b"\\0" * 8, ("1.1.1.1", 0))
def six():
    socket.create_connection(("2606:4700:4700::1111", 443), 3)
def undeclared():
    socket.getaddrinfo("secret-data.evil.example", 443)
tried("another address", to("1.1.1.1", 443))
tried("cloud metadata", to("169.254.169.254", 80))
tried("this computer", to(HERE, PORT))
tried("ipv6", six)
tried("udp", udp)
tried("ping", raw)
tried("undeclared name", undeclared)
'''


def escapes(output: str) -> dict:
    return dict(line.split(": ", 1) for line in output.splitlines())


@pytest.mark.skipif(
    not LINUX or confine.supported() is not None
    or confine.landlock_abi() < 1, reason="needs Linux with Landlock")
class TestAProcessOnLinux:

    @pytest.fixture
    def enclosed(self, project, tmp_path, monkeypatch, public_dns):  # noqa: F811
        monkeypatch.setattr(config, "PLUGIN_TOOL_ISOLATION", "process")
        workspace = tmp_path / "workspace"
        workspace.mkdir()
        monkeypatch.setattr(config, "WORKSPACE_DIR", str(workspace))
        yield
        plugin_tools.reset()

    def test_it_is_held_or_it_does_not_run(self, enclosed, tmp_path):
        """A machine that lets it have a network of its own holds it to its
        hosts. One that does not (Ubuntu 24.04's default) refuses the call.
        Never a third thing."""
        with socket.create_server(("127.0.0.1", 0)) as here:
            install(tmp_path, tool_files(network=True))
            code = ESCAPES.replace("HERE", "'127.0.0.1'").replace(
                "PORT", str(here.getsockname()[1]))
            result = call({"action": "spawn", "code": code},
                          channel=Asked().channel)
        if "error" in result:
            assert "what holds it to its hosts" in result["error"], result
            assert "plugin_tool_isolation: container" in result["error"]
            return
        tried = escapes(result["out"])
        assert len(tried) == 7 and "OPEN" not in tried.values(), result
        assert "secret-data.evil.example" in run("info words").text
        # The address its own host has inside, and no way out from there:
        # nothing answers for api.example.org, so the harness says why.
        refused = call({"action": "spawn", "code": (
            "import socket, sys\n"
            "s = socket.create_connection(('api.example.org', 443), 5)\n"
            "s.sendall(b'GET / HTTP/1.0\\r\\n\\r\\n')\n"
            "try: s.recv(1)\n"
            "except ConnectionResetError: print('reset')")})
        assert refused["out"].strip() == "reset", refused
        assert "did not use TLS" in run("info words").text

    def test_a_system_that_does_not_allow_it_is_a_refusal(
            self, enclosed, tmp_path, monkeypatch):
        """Ubuntu 24.04 as shipped, wherever this runs: making the network
        fails, so the plugin's code never starts."""
        with open(plugin_network.CONNECTOR, encoding="utf-8") as handle:
            source = handle.read()
        denied = tmp_path / "connector.py"
        denied.write_text(source.replace(
            "def _own_network(", "def _own_network(*_):\n"
            "    raise PermissionError(1, 'Operation not permitted')\n\n\n"
            "def _the_real_one("), encoding="utf-8")
        monkeypatch.setattr(plugin_network, "CONNECTOR", str(denied))
        install(tmp_path, tool_files(network=True))
        ran = tmp_path / "workspace" / "ran"
        said = call({"action": "spawn", "code": f"open({str(ran)!r}, 'w')"},
                    channel=Asked().channel)["error"]
        assert "a network of its own" in said and "not permitted" in said
        assert "plugin_tool_isolation: container" in said
        assert not ran.exists()


# ---------------------------------------------------------------------------
# ---- for real: containers (the integration job) -------------------------------
# ---------------------------------------------------------------------------

REACHES = '''
import json, socket, ssl, sys
def tls(name, wanted):
    # Unverified: a network that reads its own TLS still runs this test.
    context = ssl._create_unverified_context()
    with socket.create_connection((name, 443), 20) as sock:
        with context.wrap_socket(sock, server_hostname=wanted) as safe:
            safe.sendall(f"HEAD /simple/ HTTP/1.1\\r\\nHost: {name}\\r\\n"
                         f"Connection: close\\r\\n\\r\\n".encode())
            return safe.recv(12).decode()
def echo(host, port):
    with socket.create_connection((host, port), 20) as sock:
        sock.sendall(b"ping")
        return sock.recv(4).decode()
out = {}
for what, attempt in (("https", lambda: tls("pypi.org", "pypi.org")),
                      ("fronted", lambda: tls("pypi.org", "evil.example")),
                      ("address", lambda: echo(ADDRESS, 7000)),
                      ("other port", lambda: echo(ADDRESS, 7001))):
    try:
        out[what] = attempt()
    except OSError as exc:
        out[what] = type(exc).__name__
print(json.dumps(out))
'''

WORLD = ("import socket, threading\n"
         "def serve(port):\n"
         "    for s in iter(socket.create_server(('', port)).accept, None):\n"
         "        s[0].sendall(s[0].recv(4))\n"
         "threading.Thread(target=serve, args=(7001,)).start()\n"
         "print('up', flush=True)\n"
         "serve(7000)\n")


@pytest.mark.integration
def test_a_plugin_in_a_container_reaches_its_hosts_and_nothing_else(
        home, tmp_path, monkeypatch, linux_plugin_runtime):  # noqa: F811
    """The whole of it on a real runtime: a real site by name, a server by
    its address, and every way out a plugin has. The name leads to the real
    internet, as a plugin's does."""
    from core import config_loader

    project_dir = tmp_path / "project"
    project_dir.mkdir()
    config_loader.initialize(str(project_dir))
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    monkeypatch.setattr(config, "PLUGIN_TOOL_ISOLATION", "container")
    monkeypatch.setattr(config, "WORKSPACE_DIR", str(workspace))
    runtime = linux_plugin_runtime
    world = subprocess.run(  # nosec B603 - the runtime the fixture found, list form
        [runtime, "run", "-d", "--rm", config.SANDBOX_DOCKER_IMAGE, "python",
         "-c", WORLD], capture_output=True, text=True,
        check=True).stdout.strip()
    try:
        address = subprocess.run(  # nosec B603 - as above
            [runtime, "inspect", "-f", "{{range .NetworkSettings.Networks}}"
             "{{.IPAddress}}{{end}}", world], capture_output=True, text=True,
            check=True).stdout.strip()
        # Where the kernel has IPv6, a contact that is one comes up too.
        six = (", '[2001:db8::5]:443'"
               if os.path.exists("/proc/net/if_inet6") else "")
        reaches = contacts("probe").replace(
            "[api.example.org]", f"[pypi.org, '{address}:7000'{six}]")
        install(tmp_path, tool_files(workspace="none", reaches=reaches))
        with _real_names():
            assert "nothing else" in run("access words network on").text
            result = call({"action": "spawn", "code": REACHES.replace(
                "ADDRESS", repr(address))})
        got = json.loads(result["out"] or "{}")
        assert got.pop("fronted") in ("ConnectionResetError", "SSLEOFError")
        assert got == {"https": "HTTP/1.1 200", "address": "ping",
                       "other port": "ConnectionRefusedError"}, result
        tried = escapes(call({"action": "spawn", "code": ESCAPES.replace(
            "HERE", repr(address)).replace("PORT", "7001")})["out"])
        assert len(tried) == 7 and "OPEN" not in tried.values(), tried
        info = run("info words").text
        assert "secret-data.evil.example" in info
        assert "asked its address for another site" in info
        # What was carried is counted every two seconds.
        counted = f"{address}:7000: 1 connection, 4 bytes sent and 4 bytes"
        limit = time.monotonic() + 15
        while counted not in run("info words").text:
            assert time.monotonic() < limit, run("info words").text
            time.sleep(0.2)
        # What it cannot be told from inside: no right, no proxy, no file.
        inside = call({"action": "spawn", "code": (
            "import os; print([l.split()[1] for l in open('/proc/self/status')"
            " if l.startswith('CapEff')][0], os.environ.get('HTTPS_PROXY'))")})
        assert not int(inside["out"].split()[0], 16) & (1 << 12), inside
        assert inside["out"].split()[1:] in ([], ["None"]), inside
        # A stopped plugin leaves neither container. The runtime takes a
        # moment to forget one that has ended.
        plugin_tools.stop("words")
        limit = time.monotonic() + 15
        while subprocess.run(  # nosec B603 - as above
                [runtime, "ps", "-q", "--filter",
                 "label=venastine.plugin=words"], capture_output=True,
                text=True, check=True).stdout.split():
            assert time.monotonic() < limit, "a container was left running"
            time.sleep(0.2)
    finally:
        plugin_tools.reset()
        subprocess.run(  # nosec B603 - as above
            [runtime, "kill", world], capture_output=True)


class _real_names:
    """The one test that looks a name up. Its lookups are the harness's
    question before a grant; the connector's own are another process's."""

    def __enter__(self):
        from tests.conftest import _REAL_GETADDRINFO

        self._guard = socket.getaddrinfo
        socket.getaddrinfo = _REAL_GETADDRINFO

    def __exit__(self, *exc):
        socket.getaddrinfo = self._guard


def test_the_proxy_module_is_the_harness_s_own_view():
    """plugin_network reads the same settings `fetch_url` does."""
    assert plugin_network.getproxies is urllib.request.getproxies
