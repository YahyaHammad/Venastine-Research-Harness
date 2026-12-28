"""
core/plugin_network.py

ROADMAP_v4 §166 (PN61-PN66). The harness's side of holding a plugin to the
hosts it declares: what each granted host becomes inside, the container that
has the empty network, the connector process that is the only way out, and
what `/plugin info` says of the two. core/plugin_connector.py is the program
at both ends and says how a connection is carried.

HOW A PLUGIN'S CODE IS HELD, by where it runs:

  container            A `Network` starts first: a container of the harness's
                       own with no network, in which the connector's inside
                       end listens on one loopback address per host. The
                       plugin's container joins that network and gets no
                       right the shell's lacks.
  process, on Linux    The same empty network, made without root by a user
                       namespace, or the call is refused (PN65). Never the
                       computer's own network instead.
  process, elsewhere   Nothing holds it, and every prompt says so in
                       capitals, as for the workspace (PN25).

A name in a hosts file is why a library needs to know nothing of this: the
plugin connects to `api.example.org:443` as it always did, and TLS is between
it and the site.

YOUR OWN NETWORK (PN63). A name that leads there is looked up when you are
asked, and shown to you. `leads_home` is that lookup. One that was public
when you said yes and leads there later is refused by the connector, which is
how `moved` knows to put the question again.
"""

import collections
import json
import logging
import os
import secrets
import shutil
import subprocess  # nosec B404 - starts the harness's own connector, list form
import sys
import tempfile
import threading
import time
from urllib.parse import unquote, urlsplit
from urllib.request import getproxies, proxy_bypass

from core import plugin_connector, plugin_contacts
from security import sandbox

logger = logging.getLogger(__name__)

CONNECTOR = os.path.abspath(plugin_connector.__file__)
CONNECTOR_INSIDE = "/venastine/plugin_connector.py"

START_TIMEOUT_S = 60
#: How long a call that failed waits to be told what was refused.
SETTLE_TIMEOUT_S = 2
#: How long the lookups before a question may take, all of them together.
LOOKUP_TIMEOUT_S = 5
#: The resolver's file inside. The one name server is the inside end, which
#: answers that there is no such name.
NAMES_FILE = "nameserver 127.0.0.1\noptions attempts:1 timeout:2\n"


class NetworkError(Exception):
    """A plugin's network that did not start, and why."""


# ---- where a name leads (PN63) -------------------------------------------

def _split(host: str) -> tuple:
    """A canonical `host:port` as (name or address, port, whether it is a
    name)."""
    name, _, port = host.rpartition(":")
    bare = name.strip("[]")
    return bare, int(port), not plugin_contacts.is_address(bare)


def leads_home(hosts) -> set:
    """Which of `hosts` are names that lead into your own network now. One
    that cannot be looked up in time is not in it, so the connector refuses
    it there if that is where it turns out to lead."""
    found = set()
    names = {}
    for host in hosts:
        bare, port, named = _split(host)
        if named and not plugin_contacts.is_private(host):
            names.setdefault(bare, (port, []))[1].append(host)

    def ask(bare, port, same) -> None:
        try:
            addresses = plugin_connector.lookup(bare, port)
        except (OSError, UnicodeError):
            return
        if any(plugin_connector.judge(a) == plugin_connector.PRIVATE
               for a in addresses):
            found.update(same)

    threads = [threading.Thread(target=ask, args=(bare, port, same),
                                daemon=True)
               for bare, (port, same) in names.items()]
    limit = time.monotonic() + LOOKUP_TIMEOUT_S
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(max(0, limit - time.monotonic()))
    return set(found)


# ---- what happened, for /plugin info ----------------------------------------

class _Seen:
    """What one plugin's connections came to this session."""

    def __init__(self):
        self.traffic = {}          # host -> [connections, sent, received]
        self.undeclared = []       # names it looked up and does not declare
        self.refused = []          # (host, reason), in the harness's words
        self.moved = set()         # hosts that lead into your network now


_seen: dict = {}          # plugin name -> _Seen
_seen_lock = threading.Lock()


def _of(plugin_name: str) -> _Seen:
    return _seen.setdefault(plugin_name, _Seen())


def moved(plugin_name: str) -> set:
    """Its hosts that were refused because they lead into your own network
    now, and you have not been asked about since."""
    with _seen_lock:
        found = _seen.get(plugin_name)
        return set(found.moved) if found else set()


def asked_again(plugin_name: str) -> None:
    with _seen_lock:
        if plugin_name in _seen:
            _seen[plugin_name].moved.clear()


def _size(count: int) -> str:
    for unit in ("bytes", "KB", "MB"):
        if count < 1000 or unit == "MB":
            return f"{count:,.0f} {unit}"
        count /= 1000
    return ""


def lines(plugin_name: str) -> list:
    """What `/plugin info` says of this session's connections."""
    with _seen_lock:
        found = _seen.get(plugin_name)
        if found is None:
            return []
        out = [f"{host}: {made} connection{'' if made == 1 else 's'}, "
               f"{_size(sent)} sent and {_size(received)} received."
               for host, (made, sent, received)
               in sorted(found.traffic.items())]
        out += [f"Refused {host}: {reason}." for host, reason in found.refused]
        if found.undeclared:
            out.append(f"Refused, since it does not declare them: "
                       f"{', '.join(found.undeclared)}.")
        return out


def reset() -> None:
    """Nothing seen: tests/conftest.py's reset."""
    with _seen_lock:
        _seen.clear()


# ---- how the connector gets out ------------------------------------------

def _proxy():
    """The proxy your own environment names for https, as the connector
    takes it, or None. Only a plain http proxy: it is asked to CONNECT."""
    url = getproxies().get("https") or getproxies().get("all")
    if not url:
        return None
    parts = urlsplit(url if "://" in url else f"http://{url}")
    if parts.scheme != "http" or not parts.hostname:
        logger.warning("Plugins connect directly: the proxy your environment "
                       "names is %s, and only an http one can be used.",
                       parts.scheme or "not an address")
        return None
    login = None
    if parts.username is not None:
        login = f"{unquote(parts.username)}:{unquote(parts.password or '')}"
    return {"host": parts.hostname, "port": parts.port or 80, "login": login}


# ---- one plugin's network --------------------------------------------------

class Network:
    """The empty network one runner or server of a plugin runs in, with a
    local address for each of `hosts`, and its connector."""

    def __init__(self, record, contacts, settings: dict, hosts, private=()):
        self.plugin_name = record.name
        self.plugin_id = record.id
        self.enclosed = False
        self.container = None
        self.folder = None
        self.proc = None
        self.doors, self._inside = self._plan(contacts, settings, hosts,
                                              set(private))
        self._events = collections.deque(maxlen=200)
        self._change = threading.Condition()
        self._ready = False
        self._ended = None
        self._settled = 0
        self._listener = None
        self._next = 0

    # -- what is behind each address ---------------------------------------

    @staticmethod
    def _plan(contacts, settings: dict, hosts, private: set) -> tuple:
        """(the connector's doors, the inside end's), in one order."""
        web = {h for c in contacts if c.kind == "web"
               for h in c.reaches(settings)}
        doors, inside, given = [], [], {}
        for host in sorted(hosts):
            bare, port, named = _split(host)
            if named:
                at = given.setdefault(bare, len(given) + 1)
                address = f"127.1.{at >> 8}.{at & 255}"
            else:
                address = bare
            is_web = host in web
            doors.append({
                "host": bare, "port": port, "shown": host, "named": named,
                "private": (host in private
                            or plugin_contacts.is_private(host)),
                "tls": (plugin_connector.TLS_ALWAYS
                        if port == plugin_contacts.DEFAULT_PORT
                        else plugin_connector.TLS_IF_USED if is_web
                        else plugin_connector.TLS_NONE),
                # As the programs that speak each would: a web library uses
                # your proxy, an SSH client or an instrument's does not.
                "proxy": is_web and not proxy_bypass(bare)})
            inside.append((address, port, not named, bare))
        return doors, inside

    def _hosts_file(self) -> str:
        rows = ["127.0.0.1\tlocalhost", "::1\tlocalhost"]
        rows += dict.fromkeys(f"{address}\t{bare}" for address, _, added, bare
                              in self._inside if not added)
        return "\n".join(rows) + "\n"

    def _write(self, name: str, text: str) -> str:
        path = os.path.join(self.folder, name)
        with open(path, "w", encoding="ascii", newline="\n") as handle:
            handle.write(text)
        os.chmod(path, 0o644)      # the container's user reads it
        return path

    @property
    def mounts(self) -> tuple:
        """The two files that say what a name means, for each container in
        this network. Both runtimes would write their own otherwise, and
        Podman's would not be the joined network's."""
        return ((os.path.join(self.folder, "hosts"), "/etc/hosts", "ro"),
                (os.path.join(self.folder, "names"), "/etc/resolv.conf",
                 "ro"))

    def _container_argv(self) -> list:
        self.container = (f"venastine-plugin-{self.plugin_name}-network-"
                          f"{secrets.token_hex(4)}")
        added = [address for address, _, add, _ in self._inside if add]
        return sandbox._docker_argv(
            "", os.getcwd(), False, False, sandbox.known_runtime(),
            self.container, workspace_access="none", keep_stdin=True,
            mounts=((CONNECTOR, CONNECTOR_INSIDE, "ro"), *self.mounts),
            program=["python", "-I", "-S", "-B", CONNECTOR_INSIDE, "inside"],
            labels=(f"venastine.plugin={self.plugin_name}",),
            network_rights=("NET_BIND_SERVICE",
                            *(("NET_ADMIN",) if added else ())),
            ipv6=any(":" in address for address in added))

    # -- lifecycle ---------------------------------------------------------

    def start(self, enclosed: bool = False) -> None:
        """Up and ready for the plugin to join; `enclosed` for a process on
        this computer rather than a container. NetworkError, and nothing
        left running, when it does not come up."""
        self.enclosed = enclosed
        self.folder = tempfile.mkdtemp(prefix="venastine-net-")
        try:
            self._start()
        except BaseException:
            self.stop()
            raise

    def _start(self) -> None:
        hosts_file = self._write("hosts", self._hosts_file())
        names_file = self._write("names", NAMES_FILE)
        setup = {"doors": self.doors, "proxy": _proxy(),
                 "inside": {"doors": [row[:3] for row in self._inside],
                            "hosts_file": hosts_file,
                            "names_file": names_file}}
        if self.enclosed:
            setup["socket"] = os.path.join(self.folder, "link")
            setup["wait_s"] = START_TIMEOUT_S
        else:
            argv = self._container_argv()
            argv[0] = shutil.which(argv[0]) or argv[0]
            # The runtime's client gets this process's environment, as the
            # shell's does; the connector's own is scrubbed.
            setup.update(command=argv, env=dict(os.environ))
        try:
            self.proc = subprocess.Popen(  # nosec B603 - the harness's own connector, by this interpreter; no shell
                [sys.executable, "-I", "-S", "-B", CONNECTOR, "outside"],
                stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL, cwd=self.folder,
                env=sandbox._scrubbed_env())
            self._listener = threading.Thread(
                target=self._listen, args=(self.proc.stdout,), daemon=True)
            self._listener.start()
            self._say(setup)
        except OSError as exc:
            raise NetworkError(f"its connector did not start: {exc}") from exc
        self._wait(lambda: self._ready, START_TIMEOUT_S)
        if not self._ready:
            raise NetworkError(self._ended or "its connector did not answer")

    def join(self, command: list) -> list:
        """`command`, to be started in this network on this computer."""
        return [sys.executable, "-I", "-S", "-B", CONNECTOR, "enclose",
                os.path.join(self.folder, "link"), "--", *command]

    def alive(self) -> bool:
        return (self.proc is not None and self.proc.poll() is None
                and self._ended is None)

    def stop(self) -> None:
        proc, self.proc = self.proc, None
        if proc is not None:
            try:
                proc.stdin.close()
            except OSError:
                pass  # it is gone already
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=5)
            # Its last words are what the connections came to.
            self._listener.join(timeout=2)
        container, self.container = self.container, None
        if container is not None and proc is not None:
            # Ending its client ends it; this is for the client that was
            # killed before it had started one.
            sandbox._kill_container(sandbox.known_runtime(), container)
        folder, self.folder = self.folder, None
        if folder:
            shutil.rmtree(folder, ignore_errors=True)

    # -- what the connector says -------------------------------------------

    def _say(self, message: dict) -> None:
        self.proc.stdin.write((json.dumps(message) + "\n").encode())
        self.proc.stdin.flush()

    def _wait(self, done, timeout: float) -> None:
        with self._change:
            self._change.wait_for(lambda: done() or self._ended is not None,
                                  timeout)

    def _listen(self, stream) -> None:
        for line in iter(stream.readline, b""):
            try:
                event = json.loads(line)
                self._heard(event)
            except (ValueError, KeyError, TypeError):
                logger.debug("A connector said %r", line[:200])
        with self._change:
            self._ended = self._ended or "its network ended"
            self._change.notify_all()

    def _heard(self, event: dict) -> None:
        kind = event["event"]
        with _seen_lock:
            seen = _of(self.plugin_name)
            if kind == "traffic":
                for host, row in event["hosts"].items():
                    total = seen.traffic.setdefault(host, [0, 0, 0])
                    for at, count in enumerate(row):
                        total[at] += count
            elif kind == "refused":
                row = (event["host"], event["reason"])
                if row not in seen.refused:
                    seen.refused.append(row)
                    del seen.refused[:-plugin_connector.MAX_REFUSED]
                if event["private"]:
                    seen.moved.add(event["host"])
            elif (kind == "undeclared"
                  and event["name"] not in seen.undeclared
                  and len(seen.undeclared) < plugin_connector.MAX_UNDECLARED):
                seen.undeclared.append(event["name"])
        with self._change:
            if kind in ("refused", "undeclared"):
                self._events.append(event)
            elif kind == "ready" or (kind == "listening" and self.enclosed):
                self._ready = True
            elif kind == "failed":
                self._ended = str(event["reason"])
            elif kind == "settled":
                self._settled = max(self._settled, int(event["id"]))
            self._change.notify_all()

    def begin(self) -> None:
        """A call is starting: what was refused before it is not its."""
        with self._change:
            self._events.clear()
        try:
            self._say({"begin": True})
        except (OSError, ValueError, AttributeError):
            pass  # it is gone, and `alive` says so

    def note(self) -> str:
        """Why the call that just failed may have: what was refused since
        `begin`, in the harness's words, or "". A name the plugin made up is
        counted here and named only by `/plugin info`."""
        if not self.alive():
            return ""
        self._next += 1
        wanted = self._next
        try:
            self._say({"settle": wanted})
        except (OSError, ValueError):
            return ""
        self._wait(lambda: self._settled >= wanted, SETTLE_TIMEOUT_S)
        with self._change:
            events, said = list(self._events), []
            self._events.clear()
        for event in events:
            if event["event"] == "refused":
                said.append(f"{event['host']}: {event['reason']}")
        if any(event["event"] == "undeclared" for event in events):
            said.append(f"it tried a host it does not declare, which /plugin "
                        f"info {self.plugin_id} names")
        return "; ".join(dict.fromkeys(said))
