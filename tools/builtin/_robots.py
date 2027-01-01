"""
tools/builtin/_robots.py

ROADMAP_v3 §136 (RT1-RT4), batch 313, the owner's choice: `fetch_url`
honours a site's robots.txt before every request it sends there, and
`respect_robots_txt: false` in config.yaml turns the check off.

RFC 9309 IS FOLLOWED RATHER THAN `urllib.robotparser`, and the difference was
read, not assumed: the standard library of Python 3.13.13 and 3.14.4 takes
the FIRST rule in file order that matches a path, where RFC 9309 §2.2.2
takes the MOST SPECIFIC one (the longest pattern), with Allow winning a tie.
On `Disallow: /` then `Allow: /public/` the two disagree about every page
under /public/. That standard library also ignores `$` and treats `*` only
at the end. Python 3.13.18 answers that file the RFC's way (measured on CI,
batch 317), so the standard library's reading changes with the patch
release -- and a refusal has to mean the same thing on every one.

WHAT THE RFC SAYS ABOUT A robots.txt THAT DID NOT ANSWER 2xx, and what this
module does with each (§2.3.1):

  * 4xx, "unavailable": nothing is disallowed. A 403 is a 4xx.
  * 5xx, or no answer at all (a timeout, a refused connection, a name that
    does not resolve): "unreachable", and the RFC says a crawler MUST then
    assume COMPLETE DISALLOW. So a site whose robots.txt cannot be read is
    not fetched from, and the refusal says why. That is held for
    ROBOTS_RETRY_S, not the full hour, so a passing outage passes.
  * Redirects are followed, at least five (§2.3.1.2), each through the URL
    policy like any hop; more than five counts as unavailable.

Fetching robots.txt goes through `_net_common.stream`, so it is admitted and
counted against the tool meter (§53) like the page it guards, and through
`permitted_addresses` before every hop, like every request fetch_url sends.

Crawl-delay is not part of RFC 9309 and is not read (§136's gap register).
"""

from __future__ import annotations

import logging
import re
import string
from dataclasses import dataclass
from typing import Optional
from urllib.parse import quote, urlsplit

import httpx

from safety.policy_enforcement import permitted_addresses
from tools.builtin import _net_common, _pace
from tools.builtin._net_common import TTLCache

logger = logging.getLogger(__name__)

# RFC 9309 §2.5: a crawler MUST parse at least the first 500 KiB.
MAX_ROBOTS_BYTES = 512_000

# §2.3.1.2: follow at least five consecutive redirects.
MAX_ROBOTS_REDIRECTS = 5

# §2.4: a crawler SHOULD NOT use a cached robots.txt for more than 24 hours.
# An hour, because a research run lasts minutes to hours and asks one site
# for many pages; one read per site per hour is nothing next to them.
ROBOTS_TTL_S = 3600.0

# How long a robots.txt that could not be read keeps its site refused before
# it is asked again. Short, because "unreachable" is usually a moment.
ROBOTS_RETRY_S = 60.0

REQUEST_TIMEOUT_S = 8.0

# The product token RFC 9309 §2.2.1 matches a group's user-agent line
# against: the first word of the User-Agent this harness sends.
PRODUCT_TOKEN = _net_common.USER_AGENT.split(" ", 1)[0]

# The start of every refusal, so a reader of fetch_url's error text --
# `wanted_sources.reason` -- can name it without parsing the rest.
REFUSAL_PREFIX = "Not fetched, by the site's robots.txt: "

TURN_OFF = "`respect_robots_txt: false` in config.yaml turns this check off."

# How much of one rule a refusal quotes. robots.txt is a stranger's file.
_QUOTE_CHARS = 200


@dataclass(frozen=True)
class Rule:
    allow: bool
    pattern: str          # normalised, what is matched
    written: str = ""     # as the file wrote it, what a refusal quotes

    def text(self) -> str:
        shown = "".join(c if c.isprintable() else "?"
                        for c in (self.written or self.pattern))
        if len(shown) > _QUOTE_CHARS:
            shown = shown[:_QUOTE_CHARS] + "..."
        return f"{'Allow' if self.allow else 'Disallow'}: {shown}"


@dataclass(frozen=True)
class Rules:
    """The rules one product token is held to, and which group gave them:
    PRODUCT_TOKEN, "*", or None when no group applied."""
    agent: Optional[str]
    rules: tuple = ()


@dataclass(frozen=True)
class Verdict:
    allowed: bool
    rule: Optional[Rule]  # None: no rule matched, so allowed


@dataclass(frozen=True)
class Site:
    """What one origin's robots.txt says. `rules` is None when it could not
    be read, which disallows everything (§2.3.1.4); `why` says what was
    seen."""
    robots_url: str
    rules: Optional[Rules]
    why: str = ""


ALLOW_ALL = Rules(None, ())

_BOM = chr(0xFEFF)
_LINE = re.compile(r"^\s*([A-Za-z-]+)\s*:\s*(.*?)\s*$")
_ESCAPE = re.compile(r"%([0-9A-Fa-f]{2})")
_UNRESERVED = frozenset(string.ascii_letters + string.digits + "-._~")


def _normalise(text: str) -> str:
    """A pattern or a path in one spelling, so the two compare octet for
    octet (§2.2.2): an escaped unreserved character is unescaped, other
    escapes are upper-cased, and anything that is not printable ASCII is
    percent-encoded as UTF-8."""
    def unescape(match):
        char = chr(int(match.group(1), 16))
        return char if char in _UNRESERVED else "%" + match.group(1).upper()

    text = _ESCAPE.sub(unescape, text)
    return "".join(c if 0x20 < ord(c) < 0x7F else quote(c, safe="")
                   for c in text)


def rules_for(text: str, token: str = PRODUCT_TOKEN) -> Rules:
    """The rules robots.txt gives `token`: every group whose user-agent line
    names it, merged; else every `*` group, merged; else none (§2.2.1).

    A group is one or more user-agent lines and the rules after them; a
    user-agent line after a rule starts the next group. Lines that are
    neither (Sitemap, Crawl-delay, anything unknown) end nothing. A rule
    before any user-agent line belongs to no group. An empty Disallow is no
    rule at all: it disallows nothing."""
    groups: list = []
    agents: list = []
    rules: list = []
    in_rules = False
    for raw in text.lstrip(_BOM).splitlines():
        match = _LINE.match(raw.split("#", 1)[0])
        if not match:
            continue
        key, value = match.group(1).lower(), match.group(2)
        if key == "user-agent":
            if in_rules:
                groups.append((agents, rules))
                agents, rules, in_rules = [], [], False
            agents.append(value.split("/", 1)[0].strip().lower())
        elif key in ("allow", "disallow"):
            if not agents:
                continue
            in_rules = True
            if value:
                rules.append(Rule(key == "allow", _normalise(value), value))
    if agents:
        groups.append((agents, rules))
    wanted = token.lower()
    if any(wanted in names for names, _ in groups):
        return Rules(token, tuple(r for names, rs in groups
                                  if wanted in names for r in rs))
    if any("*" in names for names, _ in groups):
        return Rules("*", tuple(r for names, rs in groups
                                if "*" in names for r in rs))
    return ALLOW_ALL


def _matches(pattern: str, path: str) -> bool:
    """Linear-time RFC 9309 wildcard matcher (`*` and trailing `$`).

    Avoids regex compilation/backtracking on untrusted remote `robots.txt`
    rules (M-08): greedy earliest-match for each `*`-delimited literal piece
    is exact for `p0 .* p1 .* ... .* pk ($)` and runs in O(|path| + |pattern|).
    """
    anchored = pattern.endswith("$")
    body = pattern[:-1] if anchored else pattern
    parts = body.split("*")
    if len(parts) == 1:
        return path == parts[0] if anchored else path.startswith(parts[0])
    if not path.startswith(parts[0]):
        return False
    pos = len(parts[0])
    for piece in parts[1:-1]:
        if not piece:
            continue
        idx = path.find(piece, pos)
        if idx == -1:
            return False
        pos = idx + len(piece)
    last = parts[-1]
    if not last:
        return True
    if anchored:
        return len(path) - pos >= len(last) and path.endswith(last)
    return path.find(last, pos) != -1


def verdict(rules: Rules, path: str) -> Verdict:
    """Whether `path` (path and query, as requested) may be fetched: the
    longest matching pattern decides, and Allow wins a tie (§2.2.2).
    /robots.txt itself is always allowed."""
    path = _normalise(path or "/")
    if path == "/robots.txt":
        return Verdict(True, None)
    best: Optional[Rule] = None
    for rule in rules.rules:
        if not _matches(rule.pattern, path):
            continue
        if best is None or len(rule.pattern) > len(best.pattern) or (
                len(rule.pattern) == len(best.pattern) and rule.allow):
            best = rule
    return Verdict(best is None or best.allow, best)


# ---- Reading a site's robots.txt -------------------------------------------

# Keyed by origin. A robots.txt that was read, or answered 4xx, is held for
# ROBOTS_TTL_S; one that could not be read, for ROBOTS_RETRY_S.
_read_cache = TTLCache(ROBOTS_TTL_S)
_unread_cache = TTLCache(ROBOTS_RETRY_S)


def clear() -> None:
    """Forget every site. For tests, like every module cache here."""
    _read_cache.clear()
    _unread_cache.clear()


def origin_of(url: str) -> Optional[str]:
    """scheme://host[:port] -- the authority robots.txt speaks for (§2.3) --
    or None for a URL that has none (which the URL policy refuses)."""
    try:
        parts = urlsplit(url)
        port = parts.port
    except ValueError:
        return None
    scheme = (parts.scheme or "").lower()
    host = (parts.hostname or "").lower()
    if scheme not in ("http", "https") or not host:
        return None
    if ":" in host:
        host = f"[{host}]"
    default = 80 if scheme == "http" else 443
    return f"{scheme}://{host}" + (f":{port}" if port and port != default
                                    else "")


def _path_of(url: str) -> str:
    parts = urlsplit(url)
    return (parts.path or "/") + (f"?{parts.query}" if parts.query else "")


def _body(response) -> str:
    chunks, total = [], 0
    for chunk in response.iter_bytes():
        chunks.append(chunk)
        total += len(chunk)
        if total > MAX_ROBOTS_BYTES:
            raw = b"".join(chunks)[:MAX_ROBOTS_BYTES]
            # A rule cut in half is a different, shorter rule; drop it.
            raw = raw[:raw.rfind(b"\n") + 1]
            return raw.decode("utf-8", errors="replace")
    return b"".join(chunks).decode("utf-8", errors="replace")


def _read(origin: str) -> Site:
    """Ask `origin` for its robots.txt. The suite replaces this (conftest's
    `robots_txt_not_asked`); tests/test_robots_txt.py puts it back."""
    asked = url = origin + "/robots.txt"
    for _ in range(MAX_ROBOTS_REDIRECTS + 1):
        refusal, addresses = permitted_addresses(url)
        if refusal:
            return Site(asked, None, f"the URL policy refused {url}: "
                                     f"{refusal}")
        try:
            with _net_common.stream(
                    "GET", url, addresses, timeout=REQUEST_TIMEOUT_S,
                    follow_redirects=False,
                    headers={"User-Agent": _net_common.USER_AGENT,
                             "Accept": "text/plain, */*;q=0.5"}) as response:
                if response.is_redirect and response.next_request is not None:
                    url = str(response.next_request.url)
                    continue
                status = response.status_code
                if 400 <= status < 500:
                    return Site(asked, ALLOW_ALL, f"answered {status}")
                if not 200 <= status < 300:
                    return Site(asked, None, f"it answered {status}")
                return Site(asked, rules_for(_body(response)))
        except httpx.HTTPError as e:
            return Site(asked, None,
                        f"it could not be reached: {type(e).__name__}"
                        + (f" {e}" if str(e) else ""))
        except _pace.PaceBusy:
            # ROADMAP_v3 §107 (OA2). Read as no answer, which RFC 9309
            # makes a site refused for a minute: nothing was sent.
            return Site(asked, None,
                        f"its turn to be asked did not come within "
                        f"{_pace.PACE_WAIT_S:.0f} s")
    return Site(asked, ALLOW_ALL,
                f"more than {MAX_ROBOTS_REDIRECTS} redirects")


def site(url: str) -> Optional[Site]:
    """What robots.txt says for `url`'s origin, read once and held."""
    origin = origin_of(url)
    if origin is None:
        return None
    known = _read_cache.get(origin) or _unread_cache.get(origin)
    if known is not None:
        return known
    known = _read(origin)
    if known.rules is None:
        logger.info("robots.txt of %s could not be read (%s); nothing there "
                    "is fetched for %.0f s", origin, known.why,
                    ROBOTS_RETRY_S)
        _unread_cache.set(origin, known)
    else:
        _read_cache.set(origin, known)
    return known


def refusal(url: str) -> Optional[str]:
    """None when robots.txt lets this harness fetch `url`, else the sentence
    that says which file and which rule do not."""
    known = site(url)
    if known is None:
        return None
    if known.rules is None:
        return (f"{REFUSAL_PREFIX}{known.robots_url} could not be read "
                f"({known.why}), and RFC 9309 treats a robots.txt that "
                f"cannot be read as disallowing everything, so nothing on "
                f"that site is fetched until it can be. {TURN_OFF}")
    found = verdict(known.rules, _path_of(url))
    if found.allowed:
        return None
    whom = ("this harness (User-agent: " + PRODUCT_TOKEN + ")"
            if known.rules.agent == PRODUCT_TOKEN
            else "every crawler (User-agent: *)")
    return (f"{REFUSAL_PREFIX}{known.robots_url} disallows {url} for {whom} "
            f"with the rule `{found.rule.text()}`. {TURN_OFF}")
