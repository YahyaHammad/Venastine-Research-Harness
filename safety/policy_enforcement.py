"""
safety/policy_enforcement.py

Content-level policy, applied AFTER a tool runs, to its output — NOT
access control (that's security/permissions.py's job, applied BEFORE a
tool runs, deciding whether it runs at all). registry.py's dispatch()
calls check_output_policy() on every tool result, regardless of which
tool produced it.

Three responsibilities:
1. Centralized URL policy — is_url_permitted() answers "may this URL be
   requested at all", composing the blocked-domain list with a
   non-public-address guard. web_search.py and fetch_url.py both call
   it, so a URL cannot be permitted for one and refused by the other.
   is_domain_blocked() remains the domain half on its own.
2. Secret redaction — defense-in-depth: if a tool's output accidentally
   contains something that looks like a leaked API key, it is replaced
   with [REDACTED] before the content reaches storage or the model.
3. Argument policy (§25) — the symmetric half of (2), applied BEFORE a
   tool runs, to what it was asked to do rather than to what it returned.
   Refuses rather than redacts, and refuses on the blocked-domain list
   too, which until then only the two tools that opted in enforced.

(1) and (3) overlap deliberately: (3) is the choke point every tool
passes through, (1) is what a tool checks about a value only it can
interpret. Neither makes the other redundant.
"""

from __future__ import annotations

import ipaddress
import json
import logging
import re
import socket
from urllib.parse import urlparse

# safety -> security, and never the reverse. `security.posture` imports
# `config` and the stdlib only, so this adds no cycle -- which is exactly
# why batch 37 kept `logging_setup` OUT of `security/`: that one pulls in
# this module, and the edge only stays acyclic while it runs one way.
from security import posture
from security import secrets as harness_secrets

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# ---- Blocked domains ------------------------------------------------------
# ---------------------------------------------------------------------------

# Centralized blocked-domain list. web_search.py and fetch_url.py import
# is_domain_blocked() to enforce this. Add domains hosting malware,
# phishing, or other harmful content based on your threat model.
#
# MAINTENANCE: domains change ownership, get taken down, or are repurposed.
# Review this list periodically. Remove domains that are no longer harmful;
# add new ones as threats emerge. An empty set disables domain filtering.
BLOCKED_DOMAINS: set[str] = {
    # Well-known harmful domains — examples only, maintain as needed.
    "malware-traffic-analysis.net",  # malware sample distribution
    "exploit-db.com",               # exploit code repository
    "packetstormsecurity.com",      # exploit/tool archive
}


def _hostname(url: str) -> str:
    """The host of a full URL or a bare domain, normalised for comparison.

    ONE normaliser, because the two branches below had drifted apart and
    the difference was a bypass (#48). `.hostname` already lowercases,
    strips the port and strips userinfo; the bare-domain branch did none
    of that except by accident, so `exploit-db.com:443` passed it while
    the URL form of the same host was caught.

    The trailing dot defeated BOTH branches. `exploit-db.com.` is a legal,
    resolvable FQDN naming exactly the same host, `urlparse` keeps the
    dot, and no amount of lowercasing makes the strings equal. Stripped
    here rather than at each call site, since every caller compares.
    """
    if "://" in url:
        try:
            host = urlparse(url).hostname or ""
        except Exception:
            host = url
    else:
        # Strip path, then userinfo, then port -- the three things
        # .hostname does for the URL branch and this one used not to.
        host = url.split("/")[0]
        host = host.rpartition("@")[2]
        if host.startswith("["):                    # [::1]:8080
            host = host.partition("]")[0].lstrip("[")
        else:
            host = host.partition(":")[0]
    return host.lower().rstrip(".")


def is_domain_blocked(url: str) -> bool:
    """Return True if the URL's host is in, or under, BLOCKED_DOMAINS.

    Handles full URLs (https://example.com/path) and bare domains
    (example.com), through one normaliser -- see `_hostname`.

    Subdomains ARE matched: blocking ``evil.com`` also blocks
    ``sub.evil.com``. This reverses a documented carve-out, and the
    reversal is the point. A blocklist an attacker leaves by prepending
    one label is close to decorative, and the old docstring's advice
    ("block ``evil.com`` explicitly if you also want ``sub.evil.com``")
    asked a maintainer to enumerate an infinite set. Matching a suffix
    can only ever block MORE than the list's author wrote down, and this
    list's whole purpose is refusal, so over-blocking is the safe
    direction to be wrong in.

    The match is label-wise (`host == blocked` or `host` ends with
    `"." + blocked`), never a bare string suffix: `notevil.com` must not
    match `evil.com`.
    """
    if not BLOCKED_DOMAINS:
        return False
    host = _hostname(url)
    return any(host == blocked or host.endswith("." + blocked)
               for blocked in (b.lower().rstrip(".") for b in BLOCKED_DOMAINS))


def is_url_permitted(url: str, resolve: bool = True) -> str | None:
    """Refusal reason for a URL, or None if it may be requested.

    ONE checker, two callers -- `fetch_url` before every hop it issues,
    and `web_search` over the results it is about to hand the model. They
    were asking different questions about the same policy, which is how
    #53 and #54 stayed open while #48 looked like the whole of it.

    Three gates, cheapest first:

    1. Scheme. http/https only. Moved here from fetch_url so the answer
       does not depend on which caller asked.
    2. `is_domain_blocked`.
    3. Address. Rejects anything that is not a GLOBAL address --
       loopback, private, link-local, reserved and multicast in one
       predicate. `169.254.169.254` is the one that matters most: on a
       cloud instance with IMDSv1 it returns role credentials, and the
       route to it is a fetched page saying "for full details see
       <that URL>" to a grounding pass that obliges.

    `resolve=False` answers from the literal text only -- an IP literal
    is still checked, in every spelling the platform's resolver reads as
    a number (#207: `2130706433` and `0x7f.0.0.1` too, not only dotted
    quads), and a NAME is taken on trust. That is for `web_search`,
    which filters results rather than fetching them: a DNS lookup per
    search hit is real latency for a check whose failure mode is "the
    model is shown a URL that fetch_url will refuse anyway". The caller
    that actually opens a socket always resolves.

    A caller that sends the request itself asks `permitted_addresses`,
    which also says which addresses were checked.
    """
    return _check(url, resolve)[0]


def permitted_addresses(url: str) -> tuple[str | None, tuple[str, ...]]:
    """`is_url_permitted`'s refusal, and the addresses it looked the host
    up as, in the resolver's order: `(None, ("93.184.216.34",))`.

    For a caller about to connect (ROADMAP_v3 §148, UP8). Given to
    `_net_common.stream`, they are what the request connects to, so the
    address checked is the address used. The HTTP library would otherwise
    look the name up again, and a record that changed in between would take
    the request to an address nothing had checked.

    Empty beside a refusal. An address written as one is its own answer, so
    that two parsers that read the URL's host differently cannot send the
    request somewhere else either. LIMIT: behind a proxy the proxy does the
    lookup, and this check then says only what this machine was told.
    """
    return _check(url, True)


def _check(url: str, resolve: bool) -> tuple[str | None, tuple[str, ...]]:
    if not (url.startswith("http://") or url.startswith("https://")):
        return "URL must start with http:// or https://", ()

    if is_domain_blocked(url):
        return f"Domain is blocked by policy: {url}", ()

    host = _hostname(url)
    if not host:
        return f"URL has no host: {url}", ()

    try:
        literal = ipaddress.ip_address(host)
    except ValueError:
        literal = None

    if literal is None and not resolve:
        literal = _numeric_address(host)

    if literal is not None:
        addresses = [literal]
    elif resolve:
        try:
            addresses = [
                ipaddress.ip_address(info[4][0])
                for info in socket.getaddrinfo(host, None)
            ]
        except (socket.gaierror, ValueError) as e:
            # Fail CLOSED. A name we cannot resolve is one we cannot
            # clear, and httpx would only fail on it a moment later --
            # refusing here costs nothing and keeps "unchecked" from
            # ever meaning "allowed".
            return (f"Could not resolve host for policy check: {host} ({e})",
                    ())
    else:
        addresses = []

    # ANY, not all. A name resolving to one public and one private
    # address is the rebinding shape, and taking the first answer or
    # requiring unanimity would both let it through.
    for address in addresses:
        if not address.is_global:
            return (f"URL resolves to a non-public address, which this "
                    f"harness will not fetch: {host} -> {address}"), ()

    # The resolver repeats an address once per socket type.
    return None, tuple(dict.fromkeys(str(a) for a in addresses))


def _numeric_address(host: str):
    """The address *host* spells as a NUMBER, or None for a name.

    #207, batch 213. `ipaddress` reads dotted quads and IPv6 only, so
    `2130706433`, `0x7f.0.0.1` and `127.1` -- all 127.0.0.1 to the
    platform's resolver -- were taken on trust as NAMES, and only fetch_url
    refused them. AI_NUMERICHOST asks that resolver to read the text as a
    number and never to look anything up, so it costs no network, which was
    the whole reason for resolve=False. Measured on Windows and in WSL: the
    same spellings parse, and a name fails with gaierror. One copy for
    `is_url_permitted` and `metadata_target` (§131).
    """
    try:
        return ipaddress.ip_address(socket.getaddrinfo(
            host, None, flags=socket.AI_NUMERICHOST)[0][4][0])
    except (OSError, ValueError, IndexError, UnicodeError):
        return None


# ---------------------------------------------------------------------------
# ---- Metadata services and link-local addresses (ROADMAP_v3 §131) --------
# ---------------------------------------------------------------------------
#
# SB3. `check_input_policy` refused a BLOCKED DOMAIN in any tool's arguments
# and never an ADDRESS, so an MCP server's fetch or browser tool could be
# handed `http://169.254.169.254/...` -- a cloud instance's metadata
# service, which answers with the instance's role credentials -- and nothing
# here refused it. `fetch_url` refuses every non-public address before each
# hop; an MCP tool is not `fetch_url`. The owner's rule: an `mcp__` tool's
# arguments may not name a link-local address or a metadata service.
# Loopback and private addresses stay allowed -- an MCP server on this
# machine or the LAN is often the point -- and built-in tools are left as
# they were: `fetch_url` guards itself, and refusing a search query that
# MENTIONS an address would refuse research about it.

#: The names cloud platforms give their instance metadata service. Taken
#: on their name: resolving them here would cost a lookup per argument.
METADATA_HOSTS = frozenset({
    "metadata", "metadata.google.internal", "metadata.goog",
    "instance-data", "instance-data.ec2.internal",
    "metadata.tencentyun.com",
})
#: Link-local, where most platforms put the service, and the two metadata
#: addresses that sit outside it.
METADATA_NETWORKS = tuple(ipaddress.ip_network(net) for net in (
    "169.254.0.0/16", "fe80::/10", "fd00:ec2::254/128",
    "100.100.100.200/32"))


def _metadata_address(host: str) -> bool:
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        address = _numeric_address(host)
    if address is None:
        return False
    mapped = getattr(address, "ipv4_mapped", None)
    if mapped is not None:
        address = mapped
    return any(address.version == net.version and address in net
               for net in METADATA_NETWORKS)


def metadata_target(host: str) -> bool:
    """Whether *host* -- as `_hostname` gives it -- names a metadata
    service or a link-local address, in any spelling the resolver reads as
    a number, or an IPv4 address mapped into IPv6 (§131, SB3)."""
    host = host.lower().rstrip(".")
    return host in METADATA_HOSTS or _metadata_address(host)


def _bare_host(text: str) -> str:
    """The host of an argument that is a bare host, `host:port` or
    `host/path` -- a bare IPv6 address included, which `_hostname` would
    cut at its first colon."""
    head = text.split("/", 1)[0]
    try:
        return str(ipaddress.ip_address(head))
    except ValueError:
        return _hostname(text)


# ---------------------------------------------------------------------------
# ---- Secret redaction -----------------------------------------------------
# ---------------------------------------------------------------------------

# A PEM body's line break: a real one, or the two-character escape a JSON
# string carries -- a cloud service-account key file is exactly that shape.
# Unambiguous on purpose: every repetition holds a mandatory break, so the
# spaces between two breaks belong to exactly one repetition and a body
# that fails to close backtracks in linear time, not exponential.
_PEM_BREAK = r"(?:[ \t]*(?:\r?\n|\\r\\n|\\n))"
_PEM_SEP = _PEM_BREAK + r"+[ \t]*"
# One body line: base64, at least 16 characters, so a word of prose after a
# quoted header is not one; or the two RFC 1421 headers a legacy encrypted
# key carries before its base64.
_PEM_UNIT = r"(?:[A-Za-z0-9+/=]{16,}|(?:Proc-Type|DEK-Info):[^\r\n\\]*)"

# A token character that CLOSES AN ESCAPE, so a pattern that refuses to start
# after a token character still starts here: the second hex digit of `%3D`
# in a URL-encoded value, and the letter of `\n`, `\r` or `\t` in a
# JSON-escaped one. Batch 260 wrote it for GitHub's stateless form. Batch 268
# measured the same miss in every other pattern anchored that way: `hf_`,
# `ms-` and the JWT each passed whole after `%3D`, `\n` and `\t`, and the
# `Authorization` header after `\n`. They share this one copy. Each such
# start sits two characters after a `%` or a `\`, which none of their runs
# contains, so a pattern that was linear stays linear.
_AFTER_ESCAPE = r"(?<=%[0-9A-Fa-f]{2})|(?<=\\[nrt])"

_SECRET_PATTERNS = [
    # OpenAI-style keys
    re.compile(r"sk-[a-zA-Z0-9]{20,}"),
    # Anthropic-style keys
    re.compile(r"sk-ant-[a-zA-Z0-9\-]{20,}"),
    # GitHub personal access tokens
    re.compile(r"ghp_[a-zA-Z0-9]{36}"),
    # AWS access key IDs
    re.compile(r"AKIA[0-9A-Z]{16}"),
    # Google API keys
    re.compile(r"AIza[0-9A-Za-z\-_]{35}"),
    # Slack tokens
    re.compile(r"xox[baprs]-[0-9A-Za-z\-]{10,}"),
    # PEM private keys: the header, and the WHOLE BLOCK when it is there
    # (TECHNICAL_DEBT 52, batch 160). This used to be the header line alone,
    # so the base64 body -- the key material -- survived verbatim under a
    # `[REDACTED]` that read as the key having been removed. The body is
    # OPTIONAL in the pattern on purpose: `_input_leaf` uses `.search()`,
    # and anything carrying the header still matches, so input refusals are
    # exactly what they were. The body is LINES, each after a line break:
    # a block with its END line goes whole, and one a cut ended goes as far
    # as its lines do. Lines rather than "anything up to END" because prose
    # quotes both markers -- "starts with -----BEGIN ... and ends with
    # -----END ..." -- and a lazy match took the sentence between them.
    # Measured: that sentence now loses its two markers and keeps its words.
    re.compile(
        r"-----BEGIN [A-Z ]*PRIVATE KEY-----"
        r"(?:(?:" + _PEM_SEP + _PEM_UNIT + r")*"
        r"(?:" + _PEM_SEP + r"[A-Za-z0-9+/=]{1,15})?"
        r"(?:" + _PEM_BREAK + r"*[ \t]*)-----END [A-Z ]*PRIVATE KEY-----"
        r"|(?:" + _PEM_SEP + _PEM_UNIT + r")*)"),
    # --- Batch 160, TECHNICAL_DEBT 52: the CURRENT siblings of the vendor
    # --- formats above, each of which the older pattern beside it misses
    # --- by a character class -- a `_` or a second `-` the 2024 shapes
    # --- never had. Measured through the real `redact_output_text` before
    # --- this: every one survived. They refuse inputs too, as `ghp_` and
    # --- `sk-` always have; one vendor list, one vocabulary.
    # GitHub fine-grained PATs, the format `ghp_` is being retired for
    re.compile(r"github_pat_[A-Za-z0-9_]{22,}"),
    # GitHub's STATELESS tokens (batch 260): `ghs_APPID_JWT`, a JWT after
    # the prefix, about 520 characters with two dots where the classic
    # shape below is 40 with none. GitHub's docs and changelog say every
    # installation token minted since its rollout finished on 2026-10-02
    # has this form, Actions' GITHUB_TOKEN included, and the classic
    # pattern stops at the first underscore. Measured before this: a fake
    # passed `redact_output_text` whole and refused no input.
    # Three base64url runs of at least 20 characters, joined by the two
    # dots GitHub says tell the forms apart. Nothing about the JWT's
    # contents, which GitHub says clients must not rely on, and no dot in
    # the runs, so a sentence's final period stays (GitHub's own
    # suggestion, `ghs_` and 36 of `[A-Za-z0-9._-]`, redacted 3 of 8
    # lines of code and prose that merely name something `ghs_`). All
    # four prefixes, the owner's choice: GitHub has changed `ghs_` and
    # says user-to-server tokens are next.
    # The lookbehind keeps it linear. Without it, every `ghs_` inside one
    # long run is a start that scans to the run's end: measured quadratic,
    # 99 s on a hostile megabyte against 0.03 s with it. A token character
    # is allowed before the prefix only where it closes an escape, `%3D`
    # or `\n` (`_AFTER_ESCAPE`), since a URL-encoded or JSON-escaped token
    # is still a token, and the classic pattern catches those. Each of those
    # starts sits two characters after a `%` or a `\`, which no run
    # contains, so the scan stays linear.
    # This pattern runs BEFORE the classic one, because a 36-character
    # alphanumeric run inside a segment would otherwise take a piece of
    # the token and leave the rest standing.
    re.compile(r"(?:(?<![A-Za-z0-9_-])|" + _AFTER_ESCAPE + r")"
               r"gh[ousr]_[A-Za-z0-9_-]{20,}\.[A-Za-z0-9_-]{20,}"
               r"\.[A-Za-z0-9_-]{20,}"),
    # GitHub OAuth, user-to-server, server-to-server and refresh tokens
    re.compile(r"gh[ousr]_[A-Za-z0-9]{36}"),
    # OpenAI project, service-account and admin keys: `sk-proj-...`
    re.compile(r"sk-(?:proj|svcacct|admin)-[A-Za-z0-9_\-]{20,}"),
    # Stripe live secret and restricted keys
    re.compile(r"[sr]k_live_[A-Za-z0-9]{16,}"),
    # npm access tokens
    re.compile(r"npm_[A-Za-z0-9]{36}"),
    # --- ROADMAP_v3 §79 (HD5): the three credentials `/connect` hands the
    # --- harness that no pattern above can see. A sign-in puts them in a
    # --- session the model shares, so they are redacted and refused like
    # --- the rest of the list.
    # Hugging Face user access tokens and OAuth access tokens. An
    # identifier like `hf_hub_download` breaks the run of word characters
    # at its second underscore and is not matched. An escape's closing
    # character may come before the prefix (`_AFTER_ESCAPE`, batch 268):
    # before that, `%3Dhf_...` and `\nhf_...` were neither redacted nor
    # refused.
    re.compile(r"(?:(?<![A-Za-z0-9])|" + _AFTER_ESCAPE + r")"
               r"hf_(?:oauth_)?[A-Za-z0-9]{30,}"),
    # OpenRouter keys, which `sk-` above misses at the second hyphen
    re.compile(r"sk-or-v1-[A-Za-z0-9]{32,}"),
    # ModelScope access tokens in their prefixed form: `ms-` and a UUID. A
    # bare UUID is NOT matched -- thread ids are UUIDs -- and neither is one
    # that merely ENDS a word like `items-<uuid>`. An escape's closing
    # character is not a word (`_AFTER_ESCAPE`, batch 268), so `%3Dms-...`
    # and `\nms-...` are matched, as `hf_` is.
    re.compile(r"(?:(?<![A-Za-z0-9])|" + _AFTER_ESCAPE + r")"
               r"ms-[0-9a-f]{8}-[0-9a-f]{4}"
               r"-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}"),
]


#: What this module puts where a secret was. Named in batch 65 rather
#: than written out at each of the four substitutions, because a second
#: module now has to RECOGNISE it: `tui/markdown.py` refuses to arm a
#: URL wearing this mark for a click, since a redacted address is a real
#: one and simply not the one that was fetched. That module is pure and
#: may not import policy, so it keeps its own copy and
#: `tests/test_markdown_render.py` holds the two against each other --
#: one string, two readers, and a check rather than a hope.
REDACTION_MARKER = "[REDACTED]"


def redact_secrets(text: str) -> str:
    """Replace strings matching known secret patterns with [REDACTED]."""
    for pattern in _SECRET_PATTERNS:
        text = pattern.sub(REDACTION_MARKER, text)
    return text


# ---------------------------------------------------------------------------
# ---- Credential shapes (#167, batch 20) ------------------------------------
# ---------------------------------------------------------------------------
#
# The patterns above are VENDOR TOKENS -- every one has a prefix some
# company mints, so a match is high-confidence and a bare `[REDACTED]` loses
# nothing structural. A credential that is just a password in a field has no
# prefix, and nothing matched it (#167): batch 14 added five build manifests
# to read_project_doc's allowlist (#94), whose credential conventions are
# exactly the three unscrubbed shapes below.
#
# These are CONTEXT shapes, not tokens: each anchors on a credential FIELD
# NAME (or URL userinfo), so an auth error code, a stack frame or an ARN
# does not match, and the replacement is SURGICAL -- tag names, field names,
# usernames and hosts survive, only the value goes. That structure is why
# the false-positive cost is acceptable: documentation quoting an example
# keeps its shape and loses only its example value.
#
# OUTPUT REDACTION ONLY. These never feed check_input_policy: refusing a
# call because its arguments mention `password = "..."` would break every
# legitimate call that carries build-file content the user asked for --
# _SECRET_PATTERNS stay the input side's whole vocabulary. And the keyword
# set is password|passwd ONLY, deliberately not token/secret/key: those
# appear constantly in ordinary prose ("token bucket", JWT discussion) and
# would redact aggressively.

# Template placeholders survive untouched: `${PASSWORD}`, `$DB_PASS`,
# `{{ secrets.DB_PW }}`, `<your-password-here>` name where a credential
# WOULD go; they are what docs and templates contain, and redacting them
# destroys the example while protecting nothing.
_TEMPLATE_VALUE_RE = re.compile(
    r"^(?:"
    r"\$\{[^}]*\}"                 # ${PASSWORD}, ${secrets.DB}
    r"|\$[A-Za-z_][A-Za-z0-9_]*"   # $PASSWORD
    r"|\{\{[^}]*\}\}"              # {{ secrets.DB_PW }}
    r"|<[^<>]+>"                   # <your-password-here>
    r")$")

# scheme://user:secret@host -> scheme://user:[REDACTED]@host. Credentials
# in a URL's userinfo are never anything else, which makes this the cheapest
# of the three; anchoring on `//` keeps bare `user:pass@host` fragments in
# prose alone, and excluding `/ \s : @` from both sides means a host:port
# path (`https://example.com:8080/x`) cannot masquerade as userinfo.
_URL_USERINFO_RE = re.compile(r"(//[^/\s:@]+:)([^/\s@]+)(@)")

# <password>s3cr3t</password> -> <password>[REDACTED]</password>, POM and
# settings.xml convention. The backreference keeps the closing tag honest;
# the value excludes `<`, so nested markup cannot be swallowed. Groups:
# 1 opening tag, 2 tag name, 3 value.
_XML_PASSWORD_RE = re.compile(
    r"(?i)(<(password|passwd)>)([^<]{4,200})(</\2>)")

# password = "hunter2" / password: "hunter2" / password "hunter2" ->
# the value becomes [REDACTED] inside its quotes. The separator accepts
# `=`, `:` AND Gradle's bare-space credentials-block form -- which is the
# issue's own headline case and which a `[=:]`-only sketch misses. Quoted
# values only, minimum 4 chars: unquoted .properties-style values are out
# of scope by decision, and the value excludes newlines so a quote further
# down a file cannot close a match opened lines above. Groups: 1 keyword,
# 2 separator, 3 opening quote, 4 value.
_ASSIGNMENT_RE = re.compile(
    r"(?i)\b(password|passwd)\b(\s*(?:[=:][ \t]*|[ \t]))"
    r"([\"'])([^\"'\n]{4,200})\3")

# --- Batch 160, TECHNICAL_DEBT 52: three STRUCTURAL shapes, output only by
# --- owner ruling. Each carries a credential with no vendor prefix, and
# --- each anchors on structure a security paper does not produce by
# --- accident, which is the false-positive argument the password shapes
# --- above already make.

# Authorization: Bearer abc... -> Authorization: Bearer [REDACTED]. Anchored
# on the HEADER NAME, never on the scheme word: "Bearer tokens expire" is
# prose and must survive, and that is the keyword-widening the comment above
# refuses. The separator admits a header line, a JSON or dict key (`"..":`)
# and `=`, so a curl line, a captured request and a logged dict all match.
# The value's alphabet has no `$ < > { } [`, so `Bearer $TOKEN`,
# `Bearer <token>` and an already-redacted value never match, and
# `Digest username=...`, whose secret is not one value, is left alone. A
# value with NO scheme word must also be 16 characters and carry a digit,
# because API documentation writes "Authorization: required" and a bare
# 8-character floor redacted the word. The header may follow an escape's
# closing character (`_AFTER_ESCAPE`, batch 268), case-sensitively, since
# `\b` fails between the `n` of a JSON-escaped `\n` and the header name: a
# captured request's `\nAuthorization: Bearer ...` passed whole before it.
# Groups: 1 header name, 2 separator, 3 scheme (or None).
_AUTH_HEADER_RE = re.compile(
    r"(?i)(?:\b|(?-i:" + _AFTER_ESCAPE + r"))"
    r"((?:proxy-)?authorization)([\"']?\s*[:=]\s*[\"']?)"
    r"(?:((?:bearer|basic|token)\s+)[A-Za-z0-9._~+/=\-]{8,}"
    r"|(?=[A-Za-z._~+/=\-]*[0-9])[A-Za-z0-9._~+/=\-]{16,})")

# A JSON Web Token, whole: three base64url segments, the first two of
# which open with `eyJ` because both are JSON objects (`{"`). A bearer
# credential wherever it appears, and the shape `_AUTH_HEADER_RE` cannot
# reach when the token is pasted without its header. It may follow an
# escape's closing character (`_AFTER_ESCAPE`, batch 268), where `\b` fails:
# `%3DeyJ...` and `\neyJ...` passed whole before that.
_JWT_RE = re.compile(
    r"(?:\b|" + _AFTER_ESCAPE + r")"
    r"eyJ[A-Za-z0-9_-]{10,}\.eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}")

# The END of a PEM key block whose BEGIN is not in this string: the footer
# and the run of base64 lines above it. The vendor pattern takes a block
# from its header; this is the other half, for text a cut started in the
# middle of a block -- a page, a session's tail as its start sweeps through
# the output. Found as a literal and walked BACKWARDS in code, because a
# regex that has to start at the first body line is tried at every line
# start of a long base64 blob and is quadratic on one with no footer.
_PEM_END_RE = re.compile(r"-----END [A-Z ]*PRIVATE KEY-----")
_PEM_BODY_CHARS = frozenset(
    "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/=")


def _before_pem_break(text: str, i: int):
    """The index before the line break(s) ending at *i*, or None.

    `_PEM_SEP` read backwards: spaces, then one or more breaks (real, or
    the JSON escape), each with its own spaces."""
    k = i
    while k and text[k - 1] in " \t":
        k -= 1
    seen = False
    while True:
        if k and text[k - 1] == "\n":
            k -= 1
            if k and text[k - 1] == "\r":
                k -= 1
        elif k >= 2 and text[k - 2:k] == "\\n":
            k -= 2
            if k >= 2 and text[k - 2:k] == "\\r":
                k -= 2
        else:
            break
        seen = True
        while k and text[k - 1] in " \t":
            k -= 1
    return k if seen else None


def _redact_pem_tails(text: str) -> str:
    """Replace each orphan footer, and the base64 lines above it, whole.

    Linear: each walk stops at the first character outside the body
    alphabet, and a footer's own `-` is one, so no two walks share text."""
    pieces, last = [], 0
    for m in _PEM_END_RE.finditer(text):
        start = i = m.start()
        while True:
            k = _before_pem_break(text, i)
            if k is None:
                break
            r = k
            while r > last and text[r - 1] in _PEM_BODY_CHARS:
                r -= 1
            if r == k:
                break
            start = i = r
        pieces.append(text[last:start])
        pieces.append(REDACTION_MARKER)
        last = m.end()
    pieces.append(text[last:])
    return "".join(pieces)


def _redact_credential_shapes(text: str) -> str:
    """Apply the context and structural shapes, preserving surrounding
    structure.

    Each replacer checks the captured VALUE against the placeholder shapes
    before substituting -- a template reference is exactly what docs and
    build files are full of, and redacting it destroys the example while
    protecting nothing."""
    text = _URL_USERINFO_RE.sub(rf"\1{REDACTION_MARKER}\3", text)

    def _xml(m):
        if _TEMPLATE_VALUE_RE.match(m.group(3)):
            return m.group(0)
        return f"{m.group(1)}{REDACTION_MARKER}{m.group(4)}"

    text = _XML_PASSWORD_RE.sub(_xml, text)

    def _assign(m):
        if _TEMPLATE_VALUE_RE.match(m.group(4)):
            return m.group(0)
        return (f"{m.group(1)}{m.group(2)}{m.group(3)}"
                f"{REDACTION_MARKER}{m.group(3)}")

    text = _ASSIGNMENT_RE.sub(_assign, text)

    text = _AUTH_HEADER_RE.sub(
        lambda m: (f"{m.group(1)}{m.group(2)}{m.group(3) or ''}"
                   f"{REDACTION_MARKER}"), text)
    text = _JWT_RE.sub(REDACTION_MARKER, text)
    return _redact_pem_tails(text)


def redaction_enabled() -> bool:
    """Whether pattern-based redaction of tool output is active.

    Two switches, one question. config.REDACT_TOOL_OUTPUTS is the
    permanent answer; VENASTINE_REDACT_OFF weakens it for one run --
    a debugging session that needs the model to see real values --
    without editing anything persistent. The environment can only ever
    turn redaction OFF, never back on past the constant: an off-by-default
    protection an environment variable could silently re-enable would not
    be a switch but a coin flip.

    §40 (UN1): BOTH switches are now read from the frozen posture rather
    than live, and the environment half is the reason that mattered here.
    `config` binds at import so mutating the environment could never move
    the constant -- but `os.environ.get(...)` at call time followed a
    mutation, so this one function was a live in-process switch for
    redaction. The distinction above survives as two posture fields; only
    the moment of reading moved.

    What this does NOT govern, whichever way it reads: input refusals
    (_input_leaf -- a denial is legible, not destructive), the depth-cap
    substitution (fail-closed structural bound), and `redact_diagnostic_text`
    -- the harness's own diagnostics, which guard app.log, the transcript,
    `MessageLog.error` and a pipeline record regardless of this answer. That
    last clause used to name `logging_setup` alone and to be true only about
    the moment of reading: the formatter did run regardless, with a strictly
    SMALLER vocabulary than this function's, which is the gap batch 144
    closed. The two now differ in one respect and it is the one named here.
    """
    active = posture.current()
    if not active.redact_tool_outputs:
        return False
    return not active.redact_off_env


def redact_diagnostic_text(text: str) -> str:
    """The one redaction path the HARNESS'S OWN DIAGNOSTICS take.

    THE SAME VOCABULARY AS TOOL OUTPUT, which it was not until batch 144
    (batch 144). `redact_secrets` is the seven vendor-token patterns and
    nothing else. `_redact_credential_shapes` is the only thing in this
    project that matches a credential with NO vendor prefix -- a URL's
    userinfo, a `<password>` element, a quoted `password =` assignment --
    and it had exactly one caller, `redact_output_text`. So one string took
    two different vocabularies depending on which sink it reached. Driven
    through the real `configure_logging` with nothing monkeypatched, on
    issue #167's own seven cases:

        case                   app.log      transcript   tool output
        anthropic key          redacted     redacted     redacted
        openai key             redacted     redacted     redacted
        github pat             redacted     redacted     redacted
        aws access key id      redacted     redacted     redacted
        gradle password        LEAKED       LEAKED       redacted
        maven server password  LEAKED       LEAKED       redacted
        gem source url         LEAKED       LEAKED       redacted

    The four vendor rows are the control: they prove the formatter was
    attached and firing, so the three LEAKED rows were the vocabulary and
    not a probe that had stopped working. It needed no contrivance to
    reach: `fetch_url` logs the URL it failed on BY DESIGN and says so in
    a comment naming this redaction as the guard, and `core/loop.py` puts
    the same description in `MessageLog.error`, where it persists in
    `app.db` -- which `docs/PRIVACY.md` says is deleted by wiping the
    database rather than one thread.

    FIVE CALLERS, and the one-caller shape is what made the gap
    survivable: `logging_setup`'s formatter, `tui/app.py`'s
    `TranscriptLogHandler.emit` and its tool-error line, `core/loop.py`'s
    `mark_turn_failed`, and the orchestrator's pipeline event. Adding a
    pattern or a shape now reaches all five, and
    `tests/test_logging_setup.py`'s parity test is what fails if a sixth
    sink composes its own.

    UNCONDITIONAL, all three passes, and that is not an extension of the
    switch's reach but the removal of a difference. `redaction_enabled()`
    governs what the MODEL is shown, which a user may reasonably choose to
    see raw for one run; it has never governed what `app.log` keeps across
    runs, and the switch's own docstring already said so.

    LIVE VALUES FIRST, which is the finding rather than a preference
    (batch 144). `redact_live_values` matches a stored value by exact
    substring, so a pattern pass that has already rewritten part of one
    leaves the remainder standing. Measured, with a stored value that
    properly contains a vendor token: the log's old order returned
    `PREFIX-[REDACTED]-SUFFIX` and this one returns `[REDACTED]`. The repo
    has locked the general rule three times -- `fetch_url` redacts before
    it cuts, `param_digest` redacts before truncating, the diff block runs
    on whole texts -- and this is the same rule where the destroyer is a
    substitution rather than a cut.

    The cost is measured and is per log RECORD: 6.7 us -> 9.4 us on Linux,
    +40%, for three more regex passes over a line that already takes
    seven. Invisible at INFO, and under a millisecond per thousand records
    at DEBUG.
    """
    return _redact_credential_shapes(
        redact_secrets(harness_secrets.redact_live_values(text)))


def redact_output_text(text: str) -> str:
    """The one redaction path tool OUTPUT takes, under one switch.

    Vendor tokens first, then credential shapes on what survives. Both are
    substitutions of content the user chose to see raw when they flip the
    switch off -- so this is where VENASTINE_REDACT_OFF bites. The depth
    cap is NOT routed through here: it is structure, not content judgment,
    and stays fail-closed unconditionally.

    PUBLIC since batch 41 (X4). It was private while `param_digest` was
    its only caller outside this module's own dispatch path, and the §41
    diff is the second: a `write` renders the content the tool put on
    disk, which is tool output by any reading, and it replaces the very
    digest line that goes through here. `redact_secrets` alone would have
    redacted LESS than the line it replaced -- the vendor tokens but not
    the credential shapes -- which is a regression dressed as a feature.
    The docstring above already called this "the one path"; it now is one
    for both consumers.

    AND IT IS NOW `redact_diagnostic_text` UNDER THE SWITCH (batch 144),
    rather than its own copy of the same three passes. The two had drifted
    into different vocabularies AND different orders while reading as
    siblings, which is why the difference that is deliberate is now the
    only one there is."""
    # SS61: THE HARNESS'S OWN SECRETS COME OUT FIRST, AND UNCONDITIONALLY.
    # Above the switch on purpose, and still first inside the shared
    # composition below. `redact_tool_outputs` governs pattern GUESSES
    # about other people's credentials, and a user who turns it off has
    # chosen to see those raw. A value this harness put into a subprocess,
    # coming back out of one, is a different thing: passing it to the model
    # is the harness leaking its OWN secret, and no switch asks for that.
    # It sits beside the depth cap, which this module already keeps
    # fail-closed for the same shape of reason -- it is structure and
    # self-inflicted leakage, not content judgment.
    #
    # The VALUES never come here: security/secrets.py does the substitution
    # itself, so exactly one module holds plaintext and the redactor is not
    # it (fix at the producer).
    if not redaction_enabled():
        return harness_secrets.redact_live_values(text)
    return redact_diagnostic_text(text)


#: What a credential is spelled with: base64 and base64url, hex, and the
#: separators vendor tokens use. A run of these that a cut splits is the
#: fragment the cut drops, because the redactor runs after the cut and
#: cannot match half a token. Punctuation that no token contains -- quotes,
#: `:`, `@`, braces, commas -- ends a run, so a cut through minified JSON
#: costs one value and not the whole line. Three cuts take it: a shell
#: session's dropped middle (A72), and the bound on an MCP result (A79) and
#: on a plugin tool's (PN60).
TOKEN_CHARS = frozenset(
    "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789_-+/=.~")


def fragment_end(head: str) -> int:
    """Where the token-character run that ends *head* begins."""
    i = len(head)
    while i and head[i - 1] in TOKEN_CHARS:
        i -= 1
    return i


def fragment_start(tail: str) -> int:
    """Where the token-character run that starts *tail* ends."""
    i = 0
    while i < len(tail) and tail[i] in TOKEN_CHARS:
        i += 1
    return i


def cut_text(text: str, limit: int) -> str:
    """The first *limit* characters of *text*, less a word the cut split.

    The redactor cannot match half a credential. So when the character past
    the cut is a token character, the token-character run the cut ends
    inside goes too: the rule A72 made for a shell session's dropped middle.
    A cut that fell between two words drops nothing more.
    """
    if len(text) <= limit:
        return text
    kept = text[:limit]
    if text[limit] in TOKEN_CHARS:
        kept = kept[:fragment_end(kept)]
    return kept


# How much of one tool parameter reaches a digest, and how much of the whole
# digest reaches a consumer. A sidebar is 22 columns and a transcript line
# wraps; the point is to say WHICH url or WHICH query, not to reproduce the
# call.
_DIGEST_VALUE_CHARS = 60
_DIGEST_CHARS = 140

# A VALUE CARRYING A URL GETS ITS OWN, WIDER CAP, and the digest a wider
# total to hold one (batch 96).
#
# Batch 65 made a truncated URL clickable by carrying the whole one
# alongside the line, so the click has always opened the right page. What
# it could not fix is the TERMINAL: `https://host/a/b…` minus the ellipsis
# is itself a syntactically valid URL, so a terminal's own link detector
# sees a shorter address than the harness resolved and ctrl+click opens
# THAT -- measured, and reported as the click going somewhere wrong.
#
# The honest fix is to stop producing the mismatch: draw the whole URL, so
# the visible text is the target again and the two layers cannot disagree.
# `markdown.link_spans`' elision stays for anything past this cap, where
# the invariant is still "the visible text tells you the origin".
#
# BOTH CAPS MOVE OR NEITHER DOES. A 200-character value cut at a
# 140-character TOTAL is the same mismatch one line further down, which is
# why the total is raised only for a digest that actually holds a URL --
# every other digest keeps the width it has always had.
_DIGEST_URL_CHARS = 200
_DIGEST_URL_TOTAL = 240


def param_digest(params, omit=()) -> str:
    """A short, REDACTED description of what a tool was called with.

    REDACTED BEFORE TRUNCATION, not after. Truncating first can cut a
    credential in half and leave the surviving half unmatched by the pattern
    that would have caught it -- the redactor works on whole strings, so it
    has to see one. That ordering is the whole reason this function is
    shared rather than copied: §26 established it for the research view, and
    §27's replay renderer is its second caller. A second copy is how the
    ordering silently regresses in one of them, which is this project's
    canonical bug shape (fix at the producer, not the consumer).

    It lives HERE, beside redact_secrets, rather than in the orchestrator
    that first needed it: the rule it enforces is a content-policy rule,
    and this module is where post-call content policy lives.

    Tool arguments are the path that genuinely was not scanned: §25 R5 added
    check_input_policy(), but that REFUSES a call, it does not redact one,
    and dispatch()'s check_output_policy only ever saw results. A fetch_url
    whose url carries an API key would otherwise be printed verbatim in two
    shells and, since §27, replayed out of the archive into a third place.

    Values only, no keys: for the tools a pass actually reaches for -- one
    url, one query, one command -- the key is noise, and per-value
    truncation is what keeps a `write` call from pasting a file into the
    transcript.

    `omit` NAMES KEYS TO SKIP (§42, RA3), and it is a parameter rather
    than a rule because this module must not learn about the registry:
    it imports `config` and `security.posture` and nothing else, and
    which tool declares which param is the registry's knowledge.
    `registry.call_digest()` is the one caller that does the lookup.

    It exists for `shell`'s `rationale`, which is prose written for a
    person to read and would otherwise take sixty of the digest's one
    hundred and forty characters. Key ORDER is the model's, so it
    lands first about half the time: measured, `ls -la dist/` became
    `I need to check whether the build artifacts directory still…  ls
    -la dist/` -- the command no longer the first thing a reader sees.
    """
    if not isinstance(params, dict) or not params:
        return ""
    parts = []
    widened = False
    for key, value in params.items():
        if key in omit:
            continue
        text = value if isinstance(value, str) else json.dumps(value, default=str)
        # The same redaction tool output takes -- shapes included (#167),
        # so a fetch_url whose url carries userinfo does not print its
        # password into the transcript, the CLI and (since §27) the
        # replayed archive. Under VENASTINE_REDACT_OFF this shows raw,
        # like every other pattern substitution; it stays display-only
        # and never logs, whatever the switch reads.
        text = redact_output_text(text)
        # ONE LINE, and the collapse happens BEFORE the truncation so that
        # sixty characters means sixty VISIBLE ones (batch 96). A digest is
        # drawn as a single row -- `▸ shell  <digest>` -- and nothing
        # downstream re-flows it, so a multi-line command (a heredoc, an
        # inline `python3 - <<EOF`) drew its remaining lines at column 0
        # underneath, outside the indent and outside the tool's line. The
        # transcript, `core/replay.py` and the research pass trace all read
        # this one producer, so all three drew it.
        #
        # AFTER the redaction, which is the ordering this function exists
        # to hold: the redactor works on whole strings, and collapsing
        # first would not change what it matches, but doing it after keeps
        # the rule "redact, THEN shorten" true of every step below it.
        text = " ".join(text.split())
        # `http` is a FILTER, not a grammar: which substrings are URLs is
        # `tui/markdown.py`'s question, asked there against one definition.
        # This only declines to widen a value that cannot contain one --
        # the same test, and the same reasoning, as `redacted_values`.
        has_url = "http" in text
        widened = widened or has_url
        cap = _DIGEST_URL_CHARS if has_url else _DIGEST_VALUE_CHARS
        if len(text) > cap:
            text = text[:cap - 1] + "…"
        parts.append(text)
    digest = "  ".join(p for p in parts if p)
    total = _DIGEST_URL_TOTAL if widened else _DIGEST_CHARS
    if len(digest) > total:
        digest = digest[:total - 1] + "…"
    return digest


def redacted_values(params, omit=()) -> tuple:
    """The same values `param_digest` summarises, UNTRUNCATED (batch 65).

    The transcript arms a URL in a tool line for ctrl+click, and the
    line it draws is a digest: the 60-character value cap above turns
    most real documentation URLs into `https://…/pa…`, which cannot be
    clicked because it is not the URL. These are the candidates a
    truncated span resolves against.

    IT LIVES HERE, beside param_digest, and it is the redaction that
    puts it here rather than tidiness. A click hands its target to the
    platform's browser, so a target taken from the RAW params would
    send the `?api_key=…` this module deliberately kept out of the
    transcript -- #167's protection defeated at the one place it was
    designed to hold, by a feature whose whole subject is the same
    string.

    A VALUE THE REDACTOR CHANGED IS DROPPED ENTIRELY. Redacting and
    then offering the result would arm a link to somewhere that does
    not exist -- `https://user:[REDACTED]@host/…` is a real URL, it is
    simply not the one that was fetched. Refusing the value is the
    honest answer: nothing was hidden from the reader, and nothing
    invented is offered to the browser. (`markdown.clickable` refuses
    that particular shape a second time, at the point of action, for
    the reason every check in this project is asked twice.)

    Values only and `omit` skipped, both matching param_digest exactly:
    the two functions describe ONE call, and a candidate the line does
    not draw is a target nothing can resolve to.

    The `http` test is a filter and not a grammar. Which substrings are
    URLs is `tui/markdown.py`'s question and is asked there against one
    definition; this only declines to carry values that cannot possibly
    contain one, so a `write` call's file content never reaches the
    renderer.
    """
    if not isinstance(params, dict) or not params:
        return ()
    values = []
    for key, value in params.items():
        if key in omit:
            continue
        text = value if isinstance(value, str) \
            else json.dumps(value, default=str)
        if "http" not in text:
            continue
        redacted = redact_output_text(text)
        if redacted != text:
            continue
        values.append(redacted)
    return tuple(dict.fromkeys(values))


# ---------------------------------------------------------------------------
# ---- Shared scan traversal ------------------------------------------------
# ---------------------------------------------------------------------------

# THERE IS NO KEY ALLOWLIST ANY MORE (#47). There used to be:
#
#     _SCANNED_KEYS = ("content", "result", "stdout", "stderr", "error")
#
# and `check_output_policy` tested exact membership. Both search tools
# return their payload under `results` -- plural -- which is not `result`,
# so the output of the two tools whose content is ENTIRELY third-party
# text was the output nothing redacted. Verified end to end: a planted
# key survived into the persisted archive and into what the model was
# sent the next turn.
#
# The allowlist grew correctly each time someone noticed a gap ("error"
# was added because an MCP server reports a failed call in band, often
# quoting the credential that was rejected), and that is the problem: it
# re-created the defect for every tool added after it, and it did so
# SILENTLY. mcp_client/client.py's _normalize was written to satisfy this
# set deliberately, treating membership as a guarantee -- so the contract
# was real and known, and the two oldest built-ins never satisfied it.
#
# Scanning every key is the producer-side fix this project's own
# convention names ("a per-case branch added to a normalizer usually
# means the fix belongs one layer down"). A tool that returns text now
# has that text scanned because it is text, not because someone
# remembered to name its key.


# How deep to descend into nested values. Bounded so a pathological or
# hostile structure can't turn a scan into a stack overflow -- this walks
# output from code the user didn't write, and arguments chosen by a model
# that has been reading attacker-controlled web pages.
_MAX_SCAN_DEPTH = 12


class _PolicyRefusal(Exception):
    """Internal control flow: a leaf handler rejecting what it was given.

    Never escapes this module -- check_input_policy() converts it to a
    reason string, and the redaction path's leaf handler never raises.
    """


def _walk(value, leaf, on_cap, depth: int = 0, scan_keys: bool = False):
    """Depth-bounded traversal of a JSON-shaped value.

    ONE traversal, two callers. `leaf` maps a str to its replacement (and
    may raise `_PolicyRefusal`); `on_cap` decides what happens when the
    depth bound is reached. Redaction and argument scanning differ ONLY in
    those two behaviours, and writing the walk twice is how the two drift
    -- the §17 hole existed because `structured_content` was nested and
    the scan was not, and a second copy would reintroduce exactly that
    class of gap on the input side.

    ADDED IN §17 (as `_redact_value`), and it closed a real hole rather
    than generalising for its own sake. The original scanned only
    TOP-LEVEL strings, which was sufficient while every tool returned
    `{"result": "<some string>"}`. MCP breaks that assumption:
    `structured_content` is arbitrary JSON from a third-party server, and
    it arrives under `result` as a dict -- so the output most likely to
    contain a leaked credential was the one output that was never
    scanned. Caught by an end-to-end test, not by reading the code.

    Fixed here rather than in mcp_client/, because the producer of the
    unscanned shape isn't MCP -- it's any tool returning nested data under
    a scanned key, which `discrete_math` and `probability_stats` already
    can. A special case at the MCP boundary would have left those.

    scan_keys is False for redaction and True for argument scanning. The
    asymmetry is deliberate: rewriting a result's dict KEYS would change
    the shape a tool's consumer sees, while a secret sitting in an
    argument key (`{"sk-ant-...": "x"}`) is a plausible way to smuggle one
    past a values-only scan.
    """
    if isinstance(value, str):
        return leaf(value)
    if depth >= _MAX_SCAN_DEPTH:
        # Fail CLOSED. Returning the container untouched made the depth
        # bound a deterministic bypass: a server placing a credential 13
        # levels down under a scanned key passed straight through, and
        # third-party structured_content is precisely the threat this
        # function's docstring names. The cap exists to stop a hostile
        # structure exhausting the stack, so refusing to descend must
        # mean refusing to emit, not emitting unchecked.
        return on_cap()
    if isinstance(value, dict):
        return {
            (leaf(k) if scan_keys and isinstance(k, str) else k):
                _walk(v, leaf, on_cap, depth + 1, scan_keys)
            for k, v in value.items()
        }
    if isinstance(value, (list, tuple)):
        return type(value)(
            _walk(v, leaf, on_cap, depth + 1, scan_keys) for v in value
        )
    return value


# ---------------------------------------------------------------------------
# ---- Output policy check --------------------------------------------------
# ---------------------------------------------------------------------------

def check_output_policy(tool_name: str, result: dict) -> dict:
    """Apply content-level policy to a tool's output.

    Called once, centrally, by registry.dispatch() after every tool
    call — not something individual tool files call themselves.
    Mutates *result* in place and returns it.

    EVERY value is scanned, not an allowlist of keys (#47) — see the
    note above `_walk`. `scan_keys=False` still, so a result's dict KEYS
    are left alone: rewriting them would change the shape a tool's
    consumer sees, and a tool result's keys are harness- or
    server-declared names rather than free text. That asymmetry with
    `check_input_policy` is deliberate and predates this change.

    NOTHING THIS FUNCTION DOES IS SILENT ANY MORE (#49). Every
    alteration — a redacted value, a depth-cap substitution — produces
    exactly ONE warning naming the tool, what was altered and how many
    values were touched (and WHICH top-level key sat over a capped
    container). The matched content is never echoed: this function
    exists because something credential-shaped was found, so quoting it
    to say so would leak it into app.log, the TUI transcript and every
    place a WARNING travels — the same reasoning _input_leaf's refusal
    already states. Before #49 the depth cap replaced a whole nested
    container with a sentence and logged nothing, leaving truncated
    output indistinguishable from complete output; `registry.schemas`
    states the rule this was violating ("no quiet invisibility").
    """
    redacted_values = 0
    capped_keys = []

    def _leaf(text: str) -> str:
        nonlocal redacted_values
        replacement = redact_output_text(text)
        if replacement != text:
            redacted_values += 1
        return replacement

    for key in list(result):
        hit_cap = []
        result[key] = _walk(
            result[key],
            _leaf,
            lambda: (hit_cap.append(key),
                     "[REDACTED: nested beyond scan depth]")[1],
        )
        if hit_cap:
            capped_keys.append(key)

    if redacted_values or capped_keys:
        parts = []
        if redacted_values:
            parts.append(f"{redacted_values} value(s) had credentials "
                         f"replaced")
        if capped_keys:
            parts.append("nested content beyond scan depth was substituted "
                         "under key(s): " + ", ".join(map(repr, capped_keys)))
        logger.warning("Output policy altered %s result: %s.",
                       tool_name, "; ".join(parts))
    return result


# ---------------------------------------------------------------------------
# ---- Input policy check ---------------------------------------------------
# ---------------------------------------------------------------------------
#
# ROADMAP_v2 §25 (R5). The symmetric half of check_output_policy, and it
# closes two holes that predate the research-pipeline work:
#
#   1. Results were scanned for secrets; ARGUMENTS never were. A tool the
#      user approved can be called with text drawn from context, so the
#      argument list is an egress path and nothing was watching it.
#   2. BLOCKED_DOMAINS was opt-in PER TOOL -- only web_search.py and
#      fetch_url.py import is_domain_blocked(). Any other tool taking a
#      URL (every MCP tool that fetches anything) bypassed the list
#      entirely, which is the `fetch_url` defect shape again: a control
#      that exists, is documented, and does not cover what it claims to.
#
# Enforced at dispatch() so it covers every tool in every mode, rather
# than at the pipeline boundary that prompted it.

# A URL is recognised by its scheme, not by looking like a hostname. A
# BARE domain is deliberately NOT refused here: this harness researches
# security topics, so "exploit-db.com" appears in legitimate queries,
# claims and reports constantly, and refusing every mention would make the
# blocklist unusable while blocking nothing an attacker couldn't rephrase.
# fetch_url.py keeps its own bare-domain check for the value it is given.
#
# The scan starts once per RUN of scheme characters (TECHNICAL_DEBT 117,
# batch 268). It used to be `[a-zA-Z][a-zA-Z0-9+.\-]*://...`, tried at every
# letter, and on one long run of letters and digits each try scanned to the
# run's end before failing to find `://`. That was quadratic: 4.8 s at
# 100 KB and 441 s at a megabyte, before the handler ran. Now the lookbehind
# refuses every start inside a run, the run's leading digits and `+.-` are
# skipped, and the group captures from the run's first letter, which is
# where the old pattern's leftmost match began. So `findall`, which returns
# that one group, gives exactly the list it gave before (`0https://h` still
# gives `https://h`), and the blocklist reads the same strings. Measured:
# 0.05 s or less on each of ten hostile megabytes, and the old pattern's
# list on 303,000 random strings. The shape the register recorded, a scheme
# bounded to 32 characters, was linear too, but it found nothing in `a` and
# 40 digits before `://evil.com`, where today's scan finds the host.
_URL_RE = re.compile(
    r"(?<![a-zA-Z0-9+.\-])[0-9+.\-]*([a-zA-Z][a-zA-Z0-9+.\-]*://[^\s\"'<>]+)")


def _check_input_text(text: str, *, check_metadata: bool = False) -> str:
    """Refuse a string carrying a credential or a blocked (or metadata) URL."""
    for pattern in _SECRET_PATTERNS:
        if pattern.search(text):
            # The matched text is NOT echoed. A refusal reason travels
            # into model context, the TUI transcript and the persisted
            # MessageLog -- quoting the credential to explain that a
            # credential leaked would leak it three more places.
            raise _PolicyRefusal(
                "an argument contains what looks like a credential")
    urls = _URL_RE.findall(text)
    for url in urls:
        if is_domain_blocked(url):
            raise _PolicyRefusal(f"an argument targets a blocked domain: {url}")
    if check_metadata:
        for url in urls:
            if metadata_target(_hostname(url)):
                raise _PolicyRefusal(
                    f"an argument targets a cloud metadata service or a "
                    f"link-local address: {url}")
    return text


def _input_leaf(text: str) -> str:
    """Refuse a string carrying a credential or a blocked URL."""
    return _check_input_text(text)


#: The longest argument read as a bare host. A host is short; this bounds
#: the resolver call on a long argument that has no whitespace in it.
_BARE_HOST_LIMIT = 512


def _mcp_input_leaf(text: str) -> str:
    """`_input_leaf`, and no metadata service or link-local address
    (ROADMAP_v3 §131, SB3): in a URL anywhere in the argument, or as the
    whole argument -- `169.254.169.254`, `fe80::1`, `host:port/path` --
    which a tool that takes a host and builds the URL itself is handed. A
    bare NAME is refused only with a dot in it: `metadata` alone is a word
    an argument may well be."""
    _check_input_text(text, check_metadata=True)
    bare = text.strip()
    if (bare and len(bare) <= _BARE_HOST_LIMIT and "://" not in bare
            and not any(ch.isspace() for ch in bare)):
        host = _bare_host(bare)
        if ((host in METADATA_HOSTS and "." in host)
                or (host and _metadata_address(host))):
            raise _PolicyRefusal(
                f"an argument names a cloud metadata service or a "
                f"link-local address: {bare}")
    return text


def check_input_policy(tool_name: str, params: dict) -> str | None:
    """Content-level policy on a tool's ARGUMENTS. Returns a refusal
    reason, or None to proceed.

    Called by registry.dispatch() before the handler runs. REFUSES rather
    than redacting: silently rewriting an argument changes what the call
    does, so a tool would run with parameters neither the model nor the
    user chose and report success. A denial is legible to both -- the same
    reasoning D24 settled for uncallable tools.
    """
    # §131 (SB3): an MCP tool's arguments are also refused a metadata
    # service or a link-local address.
    leaf = _mcp_input_leaf if tool_name.startswith("mcp__") else _input_leaf
    try:
        _walk(
            params,
            leaf,
            lambda: _raise_refusal("arguments nested beyond the scan depth"),
            scan_keys=True,
        )
    except _PolicyRefusal as e:
        return f"{tool_name} call refused by policy: {e}"
    return None


def _raise_refusal(reason: str):
    """`lambda: raise` is not valid syntax; this is the on_cap callback."""
    raise _PolicyRefusal(reason)
