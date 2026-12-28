"""
core/plugin_contacts.py

ROADMAP_v4 §166 (PN53-PN56). What a plugin's code reaches outside its
container, declared in `plugin.yaml` under `contacts`: each host, why, which
tools use it, what a call of each can do there, and the key it signs in with.
It replaced one `network: true`, which said none of that.

    contacts:
      - name: openalex
        kind: web
        hosts: [api.openalex.org]
        reason: Looks up papers and their citations.
        tools: {search: read, cite: read}
        credential:
          name: openalex_key
          description: Your OpenAlex API key.
          required: false
      - name: cluster
        kind: compute
        host_setting: submit_host
        reason: Submits jobs to your cluster.
        tools: {submit: costly}

PURE, as core/plugin_format.py is, whose helpers it uses: no network, no
harness state, and no name is looked up. So a name that RESOLVES to an
address refused here is not refused here: core/plugin_connector.py, which
connects, judges every address again.
"""

import ipaddress
import re
from dataclasses import dataclass
from typing import Optional

from core import plugin_format

#: What is on the other end. `web` is any service; the other three are the
#: resources the resource adapters of a later version are for, named now so
#: a plugin written before them is not read as an ordinary web one.
KINDS = ("web", "compute", "instrument", "range")
#: What a call can do there, lowest first. `read` changes nothing, `costly`
#: spends something that can be counted, `hazardous` is everything else.
LEVELS = ("read", "costly", "hazardous")
#: On these a call either reads or acts on something physical or on somebody's
#: machine, so there is nothing between the two.
NO_COSTLY = ("instrument", "range")

DEFAULT_PORT = 443
MAX_CONTACTS = 16
MAX_HOSTS = 16
MAX_HOST_CHARS = 253
MAX_REASON_CHARS = 200

_NAME = re.compile(r"[a-z][a-z0-9]*(?:[-_][a-z0-9]+)*")
_CREDENTIAL_NAME = re.compile(r"[a-z][a-z0-9_]{0,39}")
_LABEL = re.compile(r"[a-z0-9_](?:[a-z0-9_-]{0,61}[a-z0-9_])?")
_NUMBER = re.compile(r"(?:[0-9]+|0x[0-9a-f]*)")
_FIELDS = ("name", "kind", "hosts", "host_setting", "reason", "tools",
           "credential")

#: Cloud platforms' names and addresses for the service that hands a machine
#: its own credentials. safety/policy_enforcement.py has the same two lists
#: and imports the harness, so a test holds these to them.
METADATA_HOSTS = frozenset({
    "metadata", "metadata.google.internal", "metadata.goog",
    "instance-data", "instance-data.ec2.internal",
    "metadata.tencentyun.com",
})
METADATA_NETWORKS = tuple(ipaddress.ip_network(net) for net in (
    "169.254.0.0/16", "fe80::/10", "fd00:ec2::254/128",
    "100.100.100.200/32"))


@dataclass(frozen=True)
class Credential:
    """A key a contact signs in with. The value is yours, in the encrypted
    secrets store; this is only its name and what it is."""

    name: str
    description: str
    required: bool = True


@dataclass(frozen=True)
class Contact:
    """One thing a plugin's code reaches. `hosts` are canonical `host:port`;
    `host_setting` names the setting that holds the one host instead."""

    name: str
    reason: str
    tools: tuple                     # ((tool, level), ...)
    kind: str = "web"
    hosts: tuple = ()
    host_setting: Optional[str] = None
    credential: Optional[Credential] = None

    def level(self, tool: str) -> Optional[str]:
        return dict(self.tools).get(tool)

    def reaches(self, settings: dict) -> tuple:
        """The hosts it reaches with your `settings`. Empty while the
        setting that holds its host is empty."""
        if self.host_setting is None:
            return self.hosts
        try:
            return (canonical(settings.get(self.host_setting) or ""),)
        except ValueError:
            return ()


# ---- one host ------------------------------------------------------------

def _address(host: str):
    """`host` as an IP address, or None for a name. ValueError for a number
    no reader would take for the address it is: `127.1` and `0x7f000001` are
    both 127.0.0.1 to a resolver."""
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        if _NUMBER.fullmatch(host.rsplit(".", 1)[-1]):
            raise ValueError("write an IP address as four numbers, as in "
                             "192.0.2.10") from None
        return None
    if getattr(address, "scope_id", None):
        raise ValueError("an address with a zone (%) names one machine's "
                         "network card")
    return getattr(address, "ipv4_mapped", None) or address


def canonical(text) -> str:
    """`text`, one host with or without a port, as `host:port`. ValueError
    saying what is wrong with it otherwise."""
    if not isinstance(text, str) or not text.strip():
        raise ValueError("a host, as in api.example.org or 10.0.0.5:8080")
    text = text.strip().lower()
    if "*" in text:
        raise ValueError("a plugin names each host in full, so * is not one")
    if "/" in text or "@" in text or "?" in text or "#" in text:
        raise ValueError("the host alone, without https://, a path or a "
                         "user name")
    if text.startswith("["):
        host, bracket, rest = text[1:].partition("]")
        port = rest[1:] if rest.startswith(":") else None
        if not bracket or (rest and port is None):
            raise ValueError("an IPv6 address goes in brackets, as in "
                             "[2001:db8::1]:443")
    elif text.count(":") > 1:
        raise ValueError("an IPv6 address goes in brackets, as in "
                         "[2001:db8::1]:443")
    else:
        host, colon, port = text.partition(":")
        port = port if colon else None
    if port is None:
        number = DEFAULT_PORT
    elif re.fullmatch(r"[0-9]{1,5}", port) and 1 <= int(port) <= 65535:
        number = int(port)
    else:
        raise ValueError("a port is a number from 1 to 65535")
    address = _address(host)
    if address is None:
        if (len(host) > MAX_HOST_CHARS
                or not all(_LABEL.fullmatch(p) for p in host.split("."))):
            raise ValueError("a host name is letters, digits, dots and "
                             "hyphens; write one with other characters in "
                             "its xn-- form")
        if host == "localhost" or host.endswith(".localhost"):
            raise ValueError("localhost is the plugin's own container, which "
                             "needs no contact")
        if host in METADATA_HOSTS:
            raise ValueError("a cloud metadata service hands out the "
                             "machine's own credentials")
        return f"{host}:{number}"
    if address.is_loopback or address.is_unspecified:
        raise ValueError("a loopback address is the plugin's own container, "
                         "which needs no contact")
    if any(address.version == net.version and address in net
           for net in METADATA_NETWORKS):
        raise ValueError("a link-local address or a cloud metadata service "
                         "hands out the machine's own credentials")
    if address.is_multicast or str(address) == "255.255.255.255":
        raise ValueError("an address of many machines is not one host")
    shown = f"[{address}]" if address.version == 6 else str(address)
    return f"{shown}:{number}"


def is_address(host: str) -> bool:
    """Whether a host without its port is an address, not a name."""
    try:
        ipaddress.ip_address(host)
    except ValueError:
        return False
    return True


def is_private(host: str) -> bool:
    """Whether a canonical host is written as an address on your own
    network, or as a name with no dot, which only your network answers."""
    name = host.rsplit(":", 1)[0].strip("[]")
    try:
        return not ipaddress.ip_address(name).is_global
    except ValueError:
        return "." not in name


# ---- the block -----------------------------------------------------------

def _is(names: list) -> str:
    return "is" if len(names) == 1 else "are"


def parse(raw, settings: tuple, problems: list) -> tuple:
    """`contacts:` from a manifest whose settings are `settings`. What is
    wrong goes in `problems`. Whether the tools exist is `check_tools`'
    question, since an MCP server's are in mcp.json."""
    if not isinstance(raw, list) or not raw or len(raw) > MAX_CONTACTS:
        problems.append(f"contacts: a list of 1 to {MAX_CONTACTS}, each with a "
                        f"name, hosts, a reason and the tools that use it; "
                        f"leave it out if nothing here uses the network")
        return ()
    out, names, keys = [], set(), set()
    for index, spec in enumerate(raw):
        contact = _parse_one(index, spec, settings, problems)
        if contact is None:
            continue
        where = f"contacts.{contact.name}"
        if contact.name in names:
            problems.append(f"{where}: declared twice")
        names.add(contact.name)
        if contact.credential:
            key = contact.credential.name
            if key in keys:
                problems.append(f"{where}.credential.name: {key} is another "
                                f"contact's; hosts that take one key go in "
                                f"one contact")
            keys.add(key)
        out.append(contact)
    return tuple(out)


def _parse_one(index: int, spec, settings: tuple, problems: list):
    where = f"contacts[{index}]"
    if not isinstance(spec, dict):
        problems.append(f"{where}: a mapping with a name, hosts, a reason and "
                        f"the tools that use it")
        return None
    count = len(problems)
    unknown = sorted(str(k) for k in spec if k not in _FIELDS)
    if unknown:
        problems.append(f"{where}: {', '.join(unknown)} {_is(unknown)} not a "
                        f"field of a contact")
    name = spec.get("name")
    if (not isinstance(name, str) or not _NAME.fullmatch(name)
            or len(name) > plugin_format.MAX_NAME_CHARS):
        problems.append(f"{where}.name: lowercase letters and digits, words "
                        f"joined by single '-' or '_', starting with a "
                        f"letter, at most {plugin_format.MAX_NAME_CHARS} "
                        f"characters")
        return None
    where = f"contacts.{name}"
    kind = spec.get("kind", "web")
    if kind not in KINDS:
        problems.append(f"{where}.kind: one of {', '.join(KINDS)}")
        kind = "web"
    reason = plugin_format._line(spec.get("reason"), MAX_REASON_CHARS)
    if reason is None:
        problems.append(f"{where}.reason: one line of at most "
                        f"{MAX_REASON_CHARS} characters saying what it is "
                        f"for; you are shown it before you say yes")
    hosts, setting = _parse_hosts(where, spec, settings, problems)
    tools = _parse_levels(where, kind, spec.get("tools"), problems)
    credential = None
    if "credential" in spec:
        credential = _parse_credential(where, spec["credential"], problems)
    if len(problems) > count:
        return None
    return Contact(name=name, reason=reason, tools=tools, kind=kind,
                   hosts=hosts, host_setting=setting, credential=credential)


def _parse_hosts(where: str, spec: dict, settings: tuple,
                 problems: list) -> tuple:
    """(hosts, the setting that holds the host), one of them empty."""
    if ("hosts" in spec) == ("host_setting" in spec):
        problems.append(f"{where}: either hosts, a list you write, or "
                        f"host_setting, the setting that holds an address "
                        f"only the person installing it knows")
        return (), None
    if "host_setting" in spec:
        key = spec["host_setting"]
        setting = next((s for s in settings if s.key == key), None)
        if setting is None or setting.type != "string":
            problems.append(f"{where}.host_setting: the name of one of this "
                            f"plugin's string settings")
            return (), None
        if setting.default:
            try:
                canonical(setting.default)
            except ValueError as exc:
                problems.append(f"settings.{key}.default: is the host "
                                f"{where} reaches, so {exc}; or leave it "
                                f"empty")
        return (), key
    raw = spec["hosts"]
    if not isinstance(raw, list) or not raw or len(raw) > MAX_HOSTS:
        problems.append(f"{where}.hosts: a list of 1 to {MAX_HOSTS} hosts")
        return (), None
    hosts = []
    for item in raw:
        try:
            host = canonical(item)
            if "." not in host and not host.startswith("["):
                raise ValueError("a name with no dot means a different "
                                 "machine on every network; use "
                                 "host_setting for one")
        except ValueError as exc:
            problems.append(f"{where}.hosts: "
                            f"{plugin_format._shown_key(item)}: {exc}")
            continue
        if host in hosts:
            problems.append(f"{where}.hosts: {host} is listed twice")
        hosts.append(host)
    return tuple(hosts), None


def _parse_levels(where: str, kind: str, raw, problems: list) -> tuple:
    if not isinstance(raw, dict) or not raw:
        problems.append(f"{where}.tools: each tool that uses it, with what a "
                        f"call can do there: {', '.join(LEVELS)}, as in "
                        f"{{search: read}}")
        return ()
    out = []
    for tool, level in raw.items():
        shown = plugin_format._shown_key(tool)
        if not isinstance(tool, str) or level not in LEVELS:
            problems.append(f"{where}.tools.{shown}: one of "
                            f"{', '.join(LEVELS)}")
        elif level == "costly" and kind in NO_COSTLY:
            problems.append(f"{where}.tools.{shown}: on "
                            f"{'an' if kind[0] in 'aeiou' else 'a'} {kind}, a "
                            f"call is read or hazardous")
        else:
            out.append((tool, level))
    return tuple(out)


def _parse_credential(where: str, raw, problems: list):
    where += ".credential"
    if not isinstance(raw, dict):
        problems.append(f"{where}: a mapping with a name and a description. "
                        f"Never the key itself: whoever installs the plugin "
                        f"gives theirs with /plugin key")
        return None
    count = len(problems)
    unknown = sorted(plugin_format._shown_key(k) for k in raw
                     if k not in ("name", "description", "required"))
    if unknown:
        problems.append(f"{where}: {', '.join(unknown)} {_is(unknown)} not a "
                        f"field of a credential")
    name = raw.get("name")
    if not isinstance(name, str) or not _CREDENTIAL_NAME.fullmatch(name):
        problems.append(f"{where}.name: a lowercase letter, then letters, "
                        f"digits or underscores, at most 40 characters")
    description = plugin_format._line(raw.get("description"),
                                      plugin_format.MAX_DESCRIPTION_CHARS)
    if description is None:
        problems.append(f"{where}.description: one line of at most "
                        f"{plugin_format.MAX_DESCRIPTION_CHARS} characters, "
                        f"saying which key it is and where to get one")
    required = raw.get("required", True)
    if not isinstance(required, bool):
        problems.append(f"{where}.required: true or false")
    if len(problems) > count:
        return None
    return Credential(name=name, description=description, required=required)


def check_tools(manifest, servers: tuple) -> list:
    """What `contacts` and the plugin's tools must agree on: each tool a
    contact lists is one, and a server that reaches anything lists all of
    its tools, because one process serves them and nothing can hold a tool
    of it to less than the others have."""
    problems = []
    own = {t.name for t in manifest.tools}
    served = {t.name: s for s in servers for t in s.tools}
    listed = {}
    for contact in manifest.contacts:
        for tool, _ in contact.tools:
            if tool not in own and tool not in served:
                problems.append(f"contacts.{contact.name}.tools."
                                f"{plugin_format._shown_key(tool)}: the plugin "
                                f"has no tool of that name")
            listed.setdefault(tool, contact)
    for server in servers:
        reached = [listed[t.name] for t in server.tools if t.name in listed]
        for tool in server.tools:
            if reached and tool.name not in listed:
                problems.append(
                    f"mcpServers.{server.name}.tools.{tool.name}: another "
                    f"tool of this server uses {reached[0].name}, and one "
                    f"process serves both, so this one needs a line under "
                    f"contacts too")
        names = {c.credential.name for c in reached if c.credential}
        for key in sorted(server.credentials):
            if key not in names:
                problems.append(
                    f"mcpServers.{server.name}.env: ${{{key}}} is not a "
                    f"credential of a contact this server's tools use")
    return problems


# ---- questions about a whole manifest --------------------------------------

def for_tools(manifest, tools) -> tuple:
    """The contacts any of `tools` uses, in the manifest's order."""
    wanted = set(tools)
    return tuple(c for c in manifest.contacts
                 if wanted.intersection(t for t, _ in c.tools))


def level(manifest, tool: str) -> Optional[str]:
    """What a call of `tool` can do outside: the highest level any contact
    gives it, or None when it contacts nothing."""
    found = [c.level(tool) for c in manifest.contacts if c.level(tool)]
    return max(found, key=LEVELS.index, default=None)


def hosts(contacts, settings: dict) -> list:
    """Every host `contacts` reach, sorted, once each."""
    return sorted({host for c in contacts for host in c.reaches(settings)})


def credentials(contacts) -> list:
    """The credentials `contacts` declare, in order."""
    return [c.credential for c in contacts if c.credential]


def lines(contacts, settings: dict, leads_home=()) -> list:
    """What `contacts` say, in the words the trust modal, the first-run
    question, /plugin info and a pull request's review all use. `leads_home`
    is the names that were just looked up and lead into your own network."""
    out = []
    for contact in contacts:
        reached = contact.reaches(settings)
        where = ", ".join(
            host + (" (on your own network now)" if host in leads_home
                    else " (on your own network)" if is_private(host)
                    else "")
            for host in reached) or (
                f"nowhere until you set {contact.host_setting} with /plugin "
                f"config")
        kind = "" if contact.kind == "web" else f" [{contact.kind}]"
        out.append(f"{contact.name}{kind}: {where}. {contact.reason}")
        out.append("  Used by " + ", ".join(
            f"{tool} ({level})" for tool, level in contact.tools) + ".")
        if contact.credential:
            need = "Needs" if contact.credential.required else "Can use"
            out.append(f"  {need} your key {contact.credential.name}: "
                         f"{contact.credential.description}")
    return out


def setting_problem(manifest, key: str, value) -> Optional[str]:
    """Why `value` cannot be the setting `key` when a contact takes its host
    from it, or None. An empty one is allowed: it reaches nothing."""
    if not value or all(c.host_setting != key for c in manifest.contacts):
        return None
    try:
        canonical(value)
    except ValueError as exc:
        return f"is a host this plugin reaches: {exc}"
    return None
