"""
core/plugin_connector.py

ROADMAP_v4 §166 (PN61-PN66). What holds a plugin's code to the hosts it
declares. The plugin runs where there is no network at all, and each host it
declared is one address on that empty network's own loopback. Two programs
carry a connection made there to the real host, one at each end of a pipe:

  inside    listens on those addresses. It says "door 3" for a connection
            and passes bytes. It knows no more than the plugin does, and
            nothing here trusts what it says.
  outside   on your computer, a process of its own. The ONLY end that
            decides: door 3 is a host the harness wrote down before the
            plugin started, so no name or address the plugin chose is ever
            looked up or connected to. For each connection it looks the
            host up, judges every address, and connects to one it judged.

    python -I -S -B plugin_connector.py inside
    python -I -S -B plugin_connector.py outside
    python -I -S -B plugin_connector.py enclose <socket> -- <command> ...

`inside` is a container's program. `enclose` is the same thing for `process`
isolation on Linux: it moves itself into a network of its own, starts the
inside end there, and becomes <command>, which is the plugin's runner.

STANDALONE, as core/plugin_runner.py is, and mounted read-only into the
container like it: the standard library, and nothing of the harness or of the
plugin. Threads, not asyncio: the pipes are blocking ones, which is what a
pipe is on Windows.

THE PIPE. Frames of a kind, a connection's number and a body of at most
65,535 bytes. Each side may send WINDOW bytes of one connection before the
other says it has passed them on, so a slow host holds up nothing but its own
connection and nobody can make the other end hold more than that. A frame that
breaks these rules ends the whole link: the plugin loses its network, which is
all the inside end can cause.

WHAT THE HARNESS HEARS, one JSON object a line on the outside end's stdout:

    {"event": "ready"}
    {"event": "failed", "reason": "..."}      then it exits
    {"event": "undeclared", "name": "..."}    a name the plugin looked up
    {"event": "refused", "host": "api.example.org:443", "reason": "...",
     "private": bool}                         a connection that was not made
    {"event": "traffic", "hosts": {host: [connections, sent, received]}}
    {"event": "settled", "id": 7}             the answer to {"settle": 7}

Its stdin is one JSON line of configuration, then `settle` requests and a
{"begin": true} at each call, and its end is the harness's: at end of file the container is stopped and this exits.
"""

import base64
import ipaddress
import json
import os
import re
import selectors
import signal
import socket
import ssl
import struct
import subprocess  # nosec B404 - starts the container the harness's argv names, no shell
import sys
import threading
import time

#: What a frame is.
OPEN, DATA, EOF, RESET, CREDIT, READY, ASKED, PING, PONG = range(1, 10)
HEAD = struct.Struct("!BIH")
CHUNK = 60_000
#: Bytes of one connection sent and not yet passed on by the other end.
WINDOW = 1 << 18
#: Connections at once. A watched job can hold one for hours, so none of
#: them times out for being quiet.
MAX_CONNECTIONS = 64

CONNECT_TIMEOUT_S = 15
#: How long a connection whose site name is checked has to say it.
GREETING_TIMEOUT_S = 30
MAX_GREETING_BYTES = 1 << 16
MAX_PROXY_ANSWER = 1 << 14
#: Names the plugin looked up and does not declare, told once each. The
#: plugin chose the text, so there is a limit on how much of it is passed on.
MAX_UNDECLARED = 20
MAX_REFUSED = 100
MAX_NAME_CHARS = 100

TLS_ALWAYS, TLS_IF_USED, TLS_NONE = "always", "if-used", "none"


class LinkBroken(Exception):
    """The other end sent something this protocol does not allow."""


# ---- which addresses -------------------------------------------------------

#: Never, whoever wrote the host down: this computer, and what hands a
#: machine its own credentials (METADATA_NETWORKS in core/plugin_contacts.py,
#: which a test holds these to).
_NEVER = tuple(ipaddress.ip_network(net) for net in (
    "0.0.0.0/8", "127.0.0.0/8", "169.254.0.0/16", "100.100.100.200/32",
    "224.0.0.0/4", "240.0.0.0/4",
    "::/128", "::1/128", "fe80::/10", "ff00::/8", "fd00:ec2::254/128",
    # Tunnels nobody runs any more, which carry an IPv4 address too.
    "2001::/32", "2002::/16"))
#: IPv6 addresses that are an IPv4 one: what a gateway or the kernel turns
#: them into is the address that counts.
_CARRIES_V4 = tuple(ipaddress.ip_network(net) for net in (
    "::ffff:0:0/96", "64:ff9b::/96", "::/96"))

NEVER, PRIVATE, PUBLIC = "never", "private", "public"


def judge(address: str) -> str:
    """Where `address` is: `never` allowed, on your own network
    (`private`), or `public`."""
    found = ipaddress.ip_address(address.partition("%")[0])
    if (found.version == 6 and int(found) > 1
            and any(found in net for net in _CARRIES_V4)):
        found = ipaddress.ip_address(found.packed[-4:])
    if any(found.version == net.version and found in net for net in _NEVER):
        return NEVER
    if not found.is_global or getattr(found, "is_site_local", False):
        return PRIVATE
    return PUBLIC


def lookup(host: str, port: int) -> list:
    """Every address `host` has, in the resolver's order, once each."""
    found = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    return list(dict.fromkeys(info[4][0] for info in found))


# ---- the pipe ----------------------------------------------------------------

class Link:
    """One end of the pipe: `read` and `write` are what a blocking file's
    are. `send` may be called from any thread."""

    def __init__(self, reader, writer):
        self._reader = reader
        self._writer = writer
        self._lock = threading.Lock()

    def send(self, kind: int, number: int = 0, body: bytes = b"") -> None:
        data = memoryview(HEAD.pack(kind, number, len(body)) + body)
        with self._lock:
            while data:
                data = data[self._writer.write(data):]

    def _exactly(self, size: int):
        """`size` bytes, or None when the other end is gone first."""
        found = bytearray()
        while len(found) < size:
            part = self._reader.read(size - len(found))
            if not part:
                return None
            found += part
        return bytes(found)

    def frames(self):
        """(kind, number, body) until the other end is gone."""
        while True:
            head = self._exactly(HEAD.size)
            if head is None:
                return
            kind, number, size = HEAD.unpack(head)
            body = self._exactly(size)
            if body is None:
                return
            yield kind, number, body


class _SocketEnd:
    """A socket as the blocking file `Link` wants (`enclose`)."""

    def __init__(self, sock):
        self._sock = sock

    def read(self, size: int) -> bytes:
        return self._sock.recv(size)

    def write(self, data) -> int:
        return self._sock.send(data)


class Connection:
    """One TCP connection, carried. `feed`, `end`, `granted` and `cut` are
    called by the thread that reads the pipe, so none of them waits."""

    def __init__(self, link: Link, number: int):
        self.link = link
        self.number = number
        self.sock = None
        self.sent = self.received = 0     # out of the socket, into it
        self.is_cut = False
        # What the outside end keeps of it: which host, whether it was
        # made, and what was counted of it already.
        self.shown, self.is_made, self.counted = "", False, (0, 0, 0)
        self._writing = False
        self._waiting = bytearray()       # arrived, not taken yet
        self._held = 0                    # arrived, not passed on yet
        self._has_ended = False
        self._credit = WINDOW
        self._change = threading.Condition()

    # -- from the pipe's reader --------------------------------------------

    def feed(self, body: bytes) -> None:
        with self._change:
            self._held += len(body)
            if self._held > WINDOW:
                raise LinkBroken("more of a connection than was asked for")
            if self._has_ended:
                raise LinkBroken("more of a connection that had ended")
            self._waiting += body
            self._change.notify_all()

    def end(self) -> None:
        with self._change:
            self._has_ended = True
            self._change.notify_all()

    def granted(self, body: bytes) -> None:
        if len(body) != 4:
            raise LinkBroken("a credit that is not a number")
        with self._change:
            self._credit += struct.unpack("!I", body)[0]
            if self._credit > WINDOW:
                raise LinkBroken("more credit than was used")
            self._change.notify_all()

    def cut(self) -> None:
        """Stop both ways, now."""
        with self._change:
            self.is_cut = True
            self._change.notify_all()
        sock = self.sock
        if sock is not None:
            # Reading alone where that wakes the thread blocked in it and
            # nobody is blocked in a write: the peer has then been sent no
            # end, and the abrupt close reads as the error it is.
            how = (socket.SHUT_RD if sys.platform.startswith("linux")
                   and not self._writing else socket.SHUT_RDWR)
            try:
                sock.shutdown(how)
            except OSError:
                pass  # already closed, which is what was wanted

    # -- this connection's own threads -------------------------------------

    def take(self, timeout=None):
        """What has come from the other end, all of it; b"" when it will
        send no more. TimeoutError after `timeout`."""
        with self._change:
            if not self._change.wait_for(
                    lambda: self._waiting or self._has_ended or self.is_cut,
                    timeout):
                raise TimeoutError
            body = bytes(self._waiting)
            self._waiting.clear()
            return body

    def passed_on(self, size: int) -> None:
        with self._change:
            self._held -= size
        self.link.send(CREDIT, self.number, struct.pack("!I", size))

    def carry(self, sock, first: bytes = b"") -> None:
        """Both ways until both have ended. `first` came from the other end
        before there was a socket to give it to."""
        self.sock = sock
        if self.is_cut:
            _close(sock, abruptly=True)
            return
        outward = threading.Thread(target=self._outward, daemon=True)
        outward.start()
        try:
            if first:
                self._write(first)
            while True:
                body = self.take()
                if not body or self.is_cut:
                    break
                self._write(body)
                self.passed_on(len(body))
            if not self.is_cut:
                sock.shutdown(socket.SHUT_WR)
        except OSError:
            self._give_up()
        outward.join()
        _close(sock, abruptly=self.is_cut)

    def _write(self, body: bytes) -> None:
        with self._change:
            if self.is_cut:
                return
            self._writing = True
        try:
            self.sock.sendall(body)
        finally:
            self._writing = False
        self.received += len(body)

    def _outward(self) -> None:
        try:
            while True:
                with self._change:
                    while self._credit <= 0 and not self.is_cut:
                        self._change.wait()
                    size = min(CHUNK, self._credit)
                if self.is_cut:
                    return
                body = self.sock.recv(size)
                if not body:
                    if not self.is_cut:
                        self.link.send(EOF, self.number)
                    return
                with self._change:
                    self._credit -= len(body)
                self.sent += len(body)
                self.link.send(DATA, self.number, body)
        except (OSError, ValueError):
            self._give_up()

    def _give_up(self) -> None:
        """This side's socket broke: the other end's is to be cut too."""
        if self.is_cut:
            return
        self.cut()
        try:
            self.link.send(RESET, self.number)
        except (OSError, ValueError):
            pass  # the pipe is gone, and both ends with it


def _close(sock, abruptly: bool = False) -> None:
    """Close `sock`; `abruptly` so that its peer reads an error rather than
    the end of an answer that was in fact cut short."""
    try:
        if abruptly:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER,
                            struct.pack("ii" if os.name != "nt" else "hh",
                                        1, 0))
        sock.close()
    except OSError:
        pass  # nothing is left to close


def _dispatch(connections: dict, kind: int, number: int, body: bytes) -> None:
    """A frame about a connection that both ends know. One about any other
    is late, and nothing is waiting for it."""
    found = connections.get(number)
    if found is None:
        return
    if kind == DATA:
        found.feed(body)
    elif kind == EOF:
        found.end()
    elif kind == RESET:
        found.cut()
    elif kind == CREDIT:
        found.granted(body)


# ---- the inside end ----------------------------------------------------------

def _add_address(address: str) -> None:
    """`ip address add <address> dev lo`, asked of the kernel directly: the
    sandbox image has no `ip`. For a contact written as an address."""
    raw = ipaddress.ip_address(address).packed
    family = socket.AF_INET if len(raw) == 4 else socket.AF_INET6
    values = b"".join(struct.pack("=HH", 4 + len(raw), kind) + raw
                      for kind in (1, 2))              # IFA_ADDRESS, IFA_LOCAL
    message = struct.pack("=BBBBI", family, len(raw) * 8, 0x02, 254,
                          socket.if_nametoindex("lo")) + values
    with socket.socket(socket.AF_NETLINK, socket.SOCK_RAW, 0) as sock:
        sock.sendall(struct.pack("=IHHII", 16 + len(message), 20, 0x0605, 1,
                                 0) + message)         # RTM_NEWADDR, ack
        answer = sock.recv(4096)
    code = struct.unpack("=i", answer[16:20])[0]
    if code:
        raise OSError(-code, os.strerror(-code))


def _asked_name(packet: bytes) -> bytes:
    """The name a DNS question asks for, as it was sent."""
    labels, at = [], 12
    while at < len(packet) and packet[at]:
        size = packet[at]
        labels.append(packet[at + 1:at + 1 + size])
        at += size + 1
    return b".".join(labels)[:253]


def _no_such_name(packet: bytes) -> bytes:
    """NXDOMAIN for a DNS question. Every declared name is in the hosts
    file, which is read first, so only another one is ever asked here."""
    return (packet[:2] + b"\x81\x83" + packet[4:6] + b"\0" * 6 + packet[12:])


class Inside:
    def __init__(self, link: Link, doors: list, names: bool = True):
        self.link = link
        self.connections = {}
        self._number = 0
        self._ready = selectors.DefaultSelector()
        for index, (address, port, add) in enumerate(doors):
            if add:
                _add_address(address)
            sock = socket.socket(
                socket.AF_INET6 if ":" in address else socket.AF_INET)
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            # One address, spelled out: an empty one would mean them all.
            sock.bind((str(ipaddress.ip_address(address)), port))
            sock.listen(MAX_CONNECTIONS)
            self._ready.register(sock, selectors.EVENT_READ, index)
        if names:
            asked = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            asked.bind(("127.0.0.1", 53))
            self._ready.register(asked, selectors.EVENT_READ, None)

    def run(self) -> None:
        """Until the outside end is gone."""
        threading.Thread(target=self._listen, daemon=True).start()
        self.link.send(READY)
        for kind, number, body in self.link.frames():
            if kind == PING:
                # From a thread, since what reads the pipe never writes it.
                threading.Thread(target=self.link.send, args=(PONG, number),
                                 daemon=True).start()
            else:
                _dispatch(self.connections, kind, number, body)

    def _listen(self) -> None:
        while True:
            for key, _ in self._ready.select():
                try:
                    if key.data is None:
                        self._answer(key.fileobj)
                    else:
                        self._accept(key.fileobj, key.data)
                except OSError:
                    pass  # that one is gone; the others are still there

    def _answer(self, sock) -> None:
        packet, sender = sock.recvfrom(512)
        if len(packet) < 17:
            return
        # Before the answer, so the harness can know of it by the time the
        # plugin does.
        self.link.send(ASKED, 0, _asked_name(packet))
        sock.sendto(_no_such_name(packet), sender)

    def _accept(self, listening, index: int) -> None:
        sock, _ = listening.accept()
        if len(self.connections) >= MAX_CONNECTIONS:
            _close(sock, abruptly=True)
            return
        self._number = self._number % 0xFFFFFFFF + 1
        number = self._number
        sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        found = self.connections[number] = Connection(self.link, number)
        self.link.send(OPEN, number, struct.pack("!H", index))
        threading.Thread(target=self._carry, args=(found, sock),
                         daemon=True).start()

    def _carry(self, found: Connection, sock) -> None:
        try:
            found.carry(sock)
        finally:
            self.connections.pop(found.number, None)


def inside() -> int:
    """The network container's program."""
    link = Link(os.fdopen(os.dup(0), "rb", buffering=0),
                os.fdopen(os.dup(1), "wb", buffering=0))
    os.dup2(2, 1)
    end = Inside(link, _first_line(link)["doors"])
    end.run()
    return 0


def _first_line(link: Link) -> dict:
    """The configuration, which comes before the first frame and is read a
    byte at a time so that none of that frame is taken with it."""
    line = bytearray()
    while not line.endswith(b"\n"):
        byte = link._exactly(1)
        if byte is None:
            raise OSError("the harness closed the pipe before it began")
        line += byte
    return json.loads(line)


# ---- the outside end ---------------------------------------------------------

class Refused(Exception):
    """A connection that is not made, and why, in the harness's words."""

    def __init__(self, reason: str, private: bool = False):
        super().__init__(reason)
        self.private = private


def greeting_name(data: bytes) -> tuple:
    """(whether `data` is enough to say, the site a TLS client's greeting
    names, or None when it names none). Refused when it cannot be read.
    OpenSSL reads it, so no parser of ours meets bytes the plugin chose;
    nothing is answered and nothing is decrypted."""
    named = []

    def seen(_sock, name, _context):
        named.append(name)
        return ssl.ALERT_DESCRIPTION_CLOSE_NOTIFY

    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.sni_callback = seen
    arrived, answer = ssl.MemoryBIO(), ssl.MemoryBIO()
    arrived.write(data)
    try:
        context.wrap_bio(arrived, answer, server_side=True).do_handshake()
    except ssl.SSLWantReadError:
        return False, None
    except (ssl.SSLError, ValueError):
        pass  # the callback's own alert, or a greeting nobody could read
    if not named:
        raise Refused("the plugin's TLS greeting cannot be read")
    return True, named[0]


def _through_proxy(proxy: dict, host: str, port: int):
    """A connection your proxy makes, by name: it does its own lookup."""
    sock = socket.create_connection((proxy["host"], proxy["port"]),
                                    CONNECT_TIMEOUT_S)
    try:
        target = f"[{host}]:{port}" if ":" in host else f"{host}:{port}"
        lines = [f"CONNECT {target} HTTP/1.1", f"Host: {target}"]
        if proxy.get("login"):
            login = base64.b64encode(proxy["login"].encode()).decode()
            lines.append(f"Proxy-Authorization: Basic {login}")
        sock.sendall("\r\n".join([*lines, "", ""]).encode("latin-1"))
        answer = b""
        while not answer.endswith(b"\r\n\r\n"):
            byte = sock.recv(1)
            if not byte or len(answer) > MAX_PROXY_ANSWER:
                raise Refused("your proxy did not answer")
            answer += byte
        status = answer.split(None, 2)[1:2]
        if status != [b"200"]:
            code = status[0][:3].decode("ascii", "replace") if status else "?"
            raise Refused(f"your proxy refused it ({code})")
    except BaseException:
        sock.close()
        raise
    return sock


def _why(exc: OSError) -> str:
    if isinstance(exc, TimeoutError):
        return "it did not answer in time"
    return exc.strerror or type(exc).__name__


def _is_here(sock) -> bool:
    """Whether a connection was made to this computer itself: by its own
    address on your network, which no list of addresses could know."""
    return sock.getsockname()[0] == sock.getpeername()[0]


class Outside:
    """`doors` are the configuration's, `tell` takes an event."""

    def __init__(self, doors: list, tell, proxy=None, find=lookup):
        self.doors = doors
        self.tell = tell
        self.proxy = proxy
        self.find = find
        self.connections = {}
        self.traffic = {}
        self._traffic_lock = threading.Lock()
        self._undeclared = set()
        self._refused = set()
        self._settling = {}
        self.link = None

    # -- one connection ----------------------------------------------------

    def _connect(self, door: dict):
        host, port = door["host"], door["port"]
        try:
            addresses = self.find(host, port)
        except (OSError, UnicodeError) as exc:
            raise Refused(f"it could not be looked up "
                          f"({_why(exc) if isinstance(exc, OSError) else exc})"
                          ) from None
        # EVERY address, not the one that would be used: a name with one
        # allowed address and one that is not is how a check is got round.
        for address in addresses:
            where = judge(address)
            if where == NEVER:
                raise Refused("it leads to this computer, or to an address "
                              "no plugin may reach")
            if where == PRIVATE and not door["private"]:
                raise Refused("it leads into your own network now, which it "
                              "did not when it was allowed", private=True)
        if (self.proxy and door["proxy"]
                and all(judge(a) == PUBLIC for a in addresses)):
            return _through_proxy(self.proxy, host, port)
        failed = None
        for address in addresses:
            try:
                sock = socket.create_connection((address, port),
                                                CONNECT_TIMEOUT_S)
            except OSError as exc:
                failed = exc
                continue
            if door["named"] and _is_here(sock):
                sock.close()
                raise Refused("it leads to this computer, or to an address "
                              "no plugin may reach")
            return sock
        raise Refused(_why(failed) if failed else "it has no address")

    def _greeting(self, found: Connection, door: dict):
        """The client's first bytes, once the site they ask for is the one
        this door is for; None when it left without a word. Many sites
        share one address, and only the greeting says which is wanted."""
        first = b""
        limit = time.monotonic() + GREETING_TIMEOUT_S
        while True:
            try:
                more = found.take(max(0.01, limit - time.monotonic()))
            except TimeoutError:
                raise Refused("the plugin did not say which site it wants "
                              "in time") from None
            if not more:
                return None
            first += more
            found.passed_on(len(more))
            if first[:1] != b"\x16":
                if door["tls"] == TLS_IF_USED:
                    return first
                raise Refused("the plugin did not use TLS, which a contact "
                              "on port 443 is held to")
            enough, name = greeting_name(first)
            if enough:
                break
            if len(first) > MAX_GREETING_BYTES:
                raise Refused("the plugin's TLS greeting is too long to read")
        # A client that connects to an address names no site.
        fits = (name.lower().rstrip(".") == door["host"] if name
                else not door["named"])
        if not fits:
            raise Refused("the plugin asked its address for another site"
                          if name else "the plugin's TLS greeting names no "
                          "site")
        return first

    def _serve(self, found: Connection, door: dict) -> None:
        shown = found.shown
        try:
            first = b""
            if door["tls"] != TLS_NONE:
                first = self._greeting(found, door)
            if first is None:
                found.cut()
                self.link.send(RESET, found.number)
                return
            sock = self._connect(door)
            found.is_made = True
            sock.settimeout(None)
            sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_KEEPALIVE, 1)
            found.carry(sock, first)
        except (Refused, OSError, ValueError) as exc:
            reason = str(exc) if isinstance(exc, Refused) else (
                _why(exc) if isinstance(exc, OSError) else type(exc).__name__)
            self._say_refused(shown, reason, getattr(exc, "private", False))
            found.cut()
            try:
                self.link.send(RESET, found.number)
            except (OSError, ValueError):
                pass  # the pipe is gone, and the plugin's end with it
        finally:
            self.connections.pop(found.number, None)
            self._count(found)

    # -- what the harness hears --------------------------------------------

    def _say_refused(self, host: str, reason: str, private: bool) -> None:
        if ((host, reason) in self._refused
                or len(self._refused) >= MAX_REFUSED):
            return
        self._refused.add((host, reason))
        self.tell({"event": "refused", "host": host, "reason": reason,
                   "private": private})

    def _say_undeclared(self, body: bytes) -> None:
        name = re.sub(r"[^a-z0-9._-]", "?",
                      body.decode("ascii", "replace").lower())
        name = name[:MAX_NAME_CHARS]
        if not name or name.endswith((".in-addr.arpa", ".ip6.arpa")):
            return  # an address asked for its name, which libraries do
        if name in self._undeclared or len(self._undeclared) >= MAX_UNDECLARED:
            return
        self._undeclared.add(name)
        self.tell({"event": "undeclared", "name": name})

    def _count(self, found: Connection) -> None:
        """Add what `found` carried since it was last counted. What went
        into this end's socket is what the plugin sent."""
        with self._traffic_lock:
            made, sent, received = (int(found.is_made), found.received,
                                    found.sent)
            row = self.traffic.setdefault(found.shown, [0, 0, 0])
            for at, now in enumerate((made, sent, received)):
                row[at] += now - found.counted[at]
            found.counted = (made, sent, received)

    def say_traffic(self) -> None:
        for found in list(self.connections.values()):
            self._count(found)
        with self._traffic_lock:
            hosts = {h: row for h, row in self.traffic.items() if any(row)}
            self.traffic = {}
        if hosts:
            self.tell({"event": "traffic", "hosts": hosts})

    def begin(self) -> None:
        """A call is starting. What was refused before it is told again if
        it happens again, since each failed call says why."""
        self._refused.clear()
        self._undeclared.clear()

    def settle(self, number: int) -> None:
        """Say `settled` once all the plugin did before now has been told:
        the frames are in order, so the inside end's answer comes after
        them."""
        if self.link is None:
            return
        key = number & 0xFFFFFFFF
        self._settling[key] = number
        self.link.send(PING, key)

    # -- the pipe ----------------------------------------------------------

    def run(self, link: Link) -> None:
        """Until the inside end is gone. LinkBroken when it sent something
        it may not."""
        self.link = link
        for kind, number, body in link.frames():
            if kind == OPEN:
                self._open(number, body)
            elif kind == READY:
                self.tell({"event": "ready"})
            elif kind == ASKED:
                self._say_undeclared(body)
            elif kind == PONG:
                asked = self._settling.pop(number, None)
                if asked is not None:
                    self.say_traffic()
                    self.tell({"event": "settled", "id": asked})
            elif kind in (DATA, EOF, RESET, CREDIT):
                _dispatch(self.connections, kind, number, body)
            else:
                raise LinkBroken("a frame of no known kind")

    def _open(self, number: int, body: bytes) -> None:
        if (len(body) != 2 or number in self.connections
                or len(self.connections) >= 2 * MAX_CONNECTIONS):
            raise LinkBroken("a connection that cannot be opened")
        index = struct.unpack("!H", body)[0]
        if index >= len(self.doors):
            raise LinkBroken("a door there is none of")
        found = Connection(self.link, number)
        found.shown = self.doors[index]["shown"]
        self.connections[number] = found
        threading.Thread(target=self._serve, args=(found, self.doors[index]),
                         daemon=True).start()


def _last_words(stream, kept: list) -> None:
    for line in iter(lambda: stream.readline(4096), b""):
        kept.append(line.decode("utf-8", "replace").rstrip())
        del kept[:-20]


def outside() -> int:
    """The connector: a process of the harness's, on your computer."""
    commands = sys.stdin.buffer
    telling = threading.Lock()

    def tell(event: dict) -> None:
        with telling:
            try:
                sys.stdout.write(json.dumps(event) + "\n")
                sys.stdout.flush()
            except (OSError, ValueError):
                os._exit(0)  # the harness is gone

    setup = json.loads(commands.readline())
    end = Outside(setup["doors"], tell, setup.get("proxy"))
    child, kept = None, []

    def leave(code: int) -> None:
        if child is not None and child.poll() is None:
            child.kill()
        end.say_traffic()      # what was carried since the last count
        os._exit(code)

    def listen_to_harness() -> None:
        for line in iter(commands.readline, b""):
            try:
                asked = json.loads(line)
                if "settle" in asked:
                    end.settle(int(asked["settle"]))
                else:
                    end.begin()
            except (OSError, ValueError, KeyError, TypeError):
                pass  # the reader below is about to say why
        leave(0)

    # Before anything is waited for, so the harness can end it at any time.
    threading.Thread(target=listen_to_harness, daemon=True).start()
    try:
        if setup.get("command"):
            child = subprocess.Popen(  # nosec B603 - the harness's own container argv, no shell
                setup["command"], stdin=subprocess.PIPE,
                stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                env=setup.get("env"), bufsize=0)
            words = threading.Thread(target=_last_words,
                                     args=(child.stderr, kept), daemon=True)
            words.start()
            link = Link(child.stdout, child.stdin)
        else:
            with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as waiting:
                waiting.bind(setup["socket"])
                os.chmod(setup["socket"], 0o600)
                waiting.listen(1)
                tell({"event": "listening"})
                waiting.settimeout(setup.get("wait_s", 60))
                sock, _ = waiting.accept()
            os.unlink(setup["socket"])
            sock.settimeout(None)
            both = _SocketEnd(sock)
            link = Link(both, both)
        first = json.dumps(setup["inside"]).encode() + b"\n"
        with link._lock:
            rest = memoryview(first)
            while rest:
                rest = rest[link._writer.write(rest):]
    except (OSError, ValueError) as exc:
        tell({"event": "failed", "reason": f"{type(exc).__name__}: {exc}"})
        leave(1)

    def count() -> None:
        while True:
            time.sleep(2)
            end.say_traffic()

    reason = ""
    threading.Thread(target=count, daemon=True).start()
    try:
        end.run(link)
    except LinkBroken as exc:
        reason = f"it broke the harness's protocol ({exc})"
    except (OSError, ValueError) as exc:
        reason = type(exc).__name__
    if child is not None:
        try:
            child.wait(timeout=1)
            words.join(timeout=1)
        except subprocess.TimeoutExpired:
            pass  # `leave` kills it
    said = " | ".join(line for line in kept[-5:] if line)
    tell({"event": "failed",
          "reason": reason or said or "its network ended"})
    leave(1)
    return 1


# ---- `process` isolation on Linux ----------------------------------------------

_CLONE_NEWNS, _CLONE_NEWUSER, _CLONE_NEWNET = 0x20000, 0x10000000, 0x40000000
_MS_BIND, _MS_REC, _MS_PRIVATE = 0x1000, 0x4000, 0x40000
_PR_SET_PDEATHSIG, _PR_CAPBSET_DROP, _PR_SET_NO_NEW_PRIVS = 1, 24, 38
_SIOCGIFFLAGS, _SIOCSIFFLAGS, _IFF_UP = 0x8913, 0x8914, 0x1


def _libc():
    import ctypes
    return ctypes.CDLL(None, use_errno=True)


def _checked(result: int, doing: str) -> None:
    if result != 0:
        import ctypes
        code = ctypes.get_errno()
        raise OSError(code, f"{doing}: {os.strerror(code)}")


def _own_network(hosts_file: str, names_file: str) -> None:
    """Move this process into a network with nothing in it but loopback,
    without being root: a user namespace gives it the right to make one.
    Single-threaded only."""
    libc = _libc()
    user, group = os.getuid(), os.getgid()
    _checked(libc.unshare(_CLONE_NEWUSER | _CLONE_NEWNET | _CLONE_NEWNS),
             "a network of its own")
    for path, text in (("setgroups", "deny"), ("uid_map", f"{user} {user} 1"),
                       ("gid_map", f"{group} {group} 1")):
        with open(f"/proc/self/{path}", "w", encoding="ascii") as handle:
            handle.write(text)
    import fcntl
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        asked = struct.pack("16sh14x", b"lo", 0)
        flags = struct.unpack("16sh14x", fcntl.ioctl(
            sock, _SIOCGIFFLAGS, asked))[1]
        fcntl.ioctl(sock, _SIOCSIFFLAGS,
                    struct.pack("16sh14x", b"lo", flags | _IFF_UP))
    _checked(libc.mount(None, b"/", None, _MS_REC | _MS_PRIVATE, None),
             "its own view of the files")
    for source, target in ((hosts_file, b"/etc/hosts"),
                           (names_file, b"/etc/resolv.conf")):
        if target == b"/etc/resolv.conf" and not os.path.exists(target):
            continue  # a resolver with no file asks 127.0.0.1, as ours says
        _checked(libc.mount(os.fsencode(source), target, None, _MS_BIND, None),
                 f"its own {target.decode()}")


def _drop_everything() -> None:
    """Give up what making the network took, for this process and whatever
    it becomes."""
    import ctypes
    libc = _libc()
    with open("/proc/sys/kernel/cap_last_cap", encoding="ascii") as handle:
        last = int(handle.read())
    for cap in range(last + 1):
        _checked(libc.prctl(_PR_CAPBSET_DROP, cap, 0, 0, 0),
                 "giving up its rights")
    _checked(libc.prctl(_PR_SET_NO_NEW_PRIVS, 1, 0, 0, 0),
             "giving up its rights")
    header = struct.pack("=II", 0x20080522, 0)
    _checked(libc.capset(ctypes.create_string_buffer(header),
                         ctypes.create_string_buffer(24)),
             "giving up its rights")


def enclose(path: str, command: list) -> int:
    """Become `command` in a network of its own, whose other end is the
    connector listening at `path`. Nothing runs if any step fails."""
    try:
        sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        sock.connect(path)
        both = _SocketEnd(sock)
        link = Link(both, both)
        setup = _first_line(link)
        _own_network(setup["hosts_file"], setup["names_file"])
        end = Inside(link, setup["doors"])
        going, gone = os.pipe()
        worker = os.fork()
        if worker == 0:
            code = 1
            try:
                null = os.open(os.devnull, os.O_RDWR)
                for descriptor in (0, 1, 2):
                    os.dup2(null, descriptor)
                _drop_everything()
                _libc().prctl(_PR_SET_PDEATHSIG, signal.SIGKILL, 0, 0, 0)
                os.close(going)
                os.write(gone, b"1")
                os.close(gone)
                end.run()
                code = 0
            finally:
                os._exit(code)
        os.close(gone)
        if os.read(going, 1) != b"1":
            raise OSError("the network's own program did not start")
        _drop_everything()
    except (OSError, ValueError, KeyError) as exc:
        print(f"venastine: this computer does not let it have a network of "
              f"its own, which is what holds it to its hosts ({exc}). Set "
              f"plugin_tool_isolation: container", file=sys.stderr,
              flush=True)
        return 3
    os.execv(command[0], command)  # nosec B606 - the harness's own runner, no shell


def main(argv: list) -> int:
    if argv == ["inside"]:
        return inside()
    if argv == ["outside"]:
        return outside()
    if len(argv) >= 4 and argv[0] == "enclose" and argv[2] == "--":
        return enclose(argv[1], argv[3:])
    print("usage: plugin_connector.py inside | outside | enclose <socket> "
          "-- <command> ...", file=sys.stderr)
    return 2


if __name__ == "__main__":
    code = main(sys.argv[1:])
    # Not sys.exit: threads may be blocked in a read of the pipe.
    os._exit(code)
