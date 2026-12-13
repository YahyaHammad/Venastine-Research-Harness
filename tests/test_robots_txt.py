"""
tests/test_robots_txt.py

ROADMAP_v3 §136 (RT1-RT2), batch 313, the owner's choice: `fetch_url` asks a
site's robots.txt before every request it sends there, follows RFC 9309
rather than `urllib.robotparser`, and `respect_robots_txt: false` in
config.yaml turns the check off.

The conftest's `robots_txt_not_asked` makes every robots.txt read as a 404
for the rest of the suite; the `web` fixture here puts the real reader back
and answers each URL from a table, so a test says which robots.txt a site
serves and reads back every URL that was asked.
"""

from __future__ import annotations

import pytest

import config
import config_schema
from core.reasoning import wanted_sources
from tools.builtin import _net_common, _robots, fetch_url

# The real reader, taken before any fixture replaces it.
READ = _robots._read

PAGE = "<html><body><p>The page text.</p></body></html>"
BOM = chr(0xFEFF)
E_ACUTE = chr(0xE9)


@pytest.fixture(autouse=True)
def _public_dns(monkeypatch):
    """`is_url_permitted` resolves; every name answers one public address,
    as in test_fetch_url.py."""
    import safety.policy_enforcement as policy
    monkeypatch.setattr(policy, "BLOCKED_DOMAINS", {"blocked.example"})
    monkeypatch.setattr(
        policy.socket, "getaddrinfo",
        lambda host, port, *a, **kw: [(None, None, None, "",
                                       ("93.184.216.34", 0))])


class _Web:
    """Answers each URL from a table; anything not in it is a 404."""

    def __init__(self, httpx):
        self.httpx = httpx
        self.table: dict = {}
        self.asked: list = []

    def serve(self, url, text="", status=200, headers=None):
        self.table[url] = (status, dict(headers or {}), text)

    def redirect(self, url, to, status=301):
        self.table[url] = (status, {"location": to}, "")

    def fail(self, url, exc):
        self.table[url] = exc

    def stream(self, method, url, **kwargs):
        self.asked.append(url)
        found = self.table.get(url, (404, {}, "not found"))
        if isinstance(found, BaseException):
            raise found
        status, headers, text = found
        response = self.httpx.Response(text=text, status_code=status,
                                       url=url, headers=headers)

        class _Streamed:
            def __enter__(inner):
                return response

            def __exit__(inner, *exc):
                return False

        return _Streamed()


class _Clock:
    """`_net_common`'s `time` module with a wall clock that moves only when
    told to, which is what its caches read."""

    def __init__(self, real):
        self._real = real
        self.now = 1_000_000.0

    def time(self):
        return self.now

    def __getattr__(self, name):
        return getattr(self._real, name)


@pytest.fixture
def web(monkeypatch):
    import httpx
    fake = _Web(httpx)
    monkeypatch.setattr(httpx, "stream", fake.stream)
    monkeypatch.setattr(_robots, "_read", READ)
    _robots.clear()
    return fake


def _refused(url):
    """The robots.txt refusal fetch_url gave for `url` -- not any error,
    since an unserved page is an error too."""
    result = fetch_url.run({"url": url})
    assert result.get("error", "").startswith(_robots.REFUSAL_PREFIX), result
    return result["error"]


def _rules(text):
    return _robots.rules_for(text, _robots.PRODUCT_TOKEN)


def _allowed(text, path):
    return _robots.verdict(_rules(text), path).allowed


# ---------------------------------------------------------------------------
# ---- RFC 9309's matching -----------------------------------------------------
# ---------------------------------------------------------------------------

def test_the_longest_rule_wins_whatever_the_file_order():
    """§2.2.2, and the reason the standard library is not used: its answer
    here depends on the Python release. 3.13.13 and 3.14.4 take the first
    rule that matches and refuse every page under /public/; 3.13.18, on CI,
    takes the longest (batch 317, which removed the assertion that it
    refuses). So the harness's answer is its own on every release."""
    text = "User-agent: *\nDisallow: /\nAllow: /public/\n"
    assert _allowed(text, "/public/paper.html")
    assert not _allowed(text, "/private/x")


def test_allow_wins_a_tie_in_either_order():
    assert _allowed("User-agent: *\nAllow: /page\nDisallow: /page\n", "/page")
    assert _allowed("User-agent: *\nDisallow: /page\nAllow: /page\n", "/page")


def test_a_star_matches_anything_and_a_dollar_ends_the_path():
    text = "User-agent: *\nDisallow: /*.pdf$\nDisallow: /*?sort=\n"
    assert not _allowed(text, "/papers/a.pdf")
    assert _allowed(text, "/papers/a.pdf?download=1")
    assert not _allowed(text, "/list?sort=asc")
    assert _allowed(text, "/list?page=2")


def test_a_rule_matches_from_the_start_of_the_path():
    assert _allowed("User-agent: *\nDisallow: /private\n", "/docs/private")
    assert not _allowed("User-agent: *\nDisallow: /private\n", "/privately")
    assert _allowed("User-agent: *\nDisallow: /private\n", "/privacy")


def test_the_harness_group_beats_the_star_group():
    text = ("User-agent: *\nDisallow: /\n\n"
            "User-agent: venastine-research-harness\nAllow: /\n"
            "Disallow: /drafts/\n")
    rules = _rules(text)
    assert rules.agent == _robots.PRODUCT_TOKEN
    assert _robots.verdict(rules, "/paper").allowed
    assert not _robots.verdict(rules, "/drafts/x").allowed


def test_groups_for_one_agent_are_merged_and_the_name_is_case_blind():
    text = ("User-agent: Venastine-Research-Harness/1.0\nDisallow: /a/\n\n"
            "User-agent: other-bot\nDisallow: /\n\n"
            "User-agent: VENASTINE-RESEARCH-HARNESS\nDisallow: /b/\n")
    assert not _allowed(text, "/a/x")
    assert not _allowed(text, "/b/x")
    assert _allowed(text, "/c/x")


def test_several_user_agent_lines_share_the_rules_after_them():
    text = ("User-agent: other-bot\nUser-agent: *\nCrawl-delay: 10\n"
            "Disallow: /search\nSitemap: https://example.com/s.xml\n")
    assert not _allowed(text, "/search?q=x")


def test_no_group_for_this_harness_or_star_disallows_nothing():
    rules = _rules("User-agent: other-bot\nDisallow: /\n")
    assert rules.agent is None
    assert _robots.verdict(rules, "/anything").allowed


def test_an_empty_disallow_a_stray_rule_and_comments_disallow_nothing():
    text = (BOM + "Disallow: /stray\n"           # before any user-agent
            "# Disallow: /commented\n"
            "User-agent: *   # everyone\n"
            "Disallow:\n")
    assert _allowed(text, "/stray")
    assert _allowed(text, "/commented")
    assert _allowed(text, "/x")


def test_a_leading_byte_order_mark_is_not_part_of_the_first_line():
    assert not _allowed(BOM + "User-agent: *\nDisallow: /x\n", "/x/y")


def test_a_comment_after_a_value_is_not_part_of_it():
    text = "User-agent: * # all\nDisallow: /x # private\n"
    assert not _allowed(text, "/x/y")


def test_robots_txt_itself_is_always_allowed():
    assert _allowed("User-agent: *\nDisallow: /\n", "/robots.txt")


def test_escapes_and_non_ascii_compare_octet_for_octet():
    assert not _allowed("User-agent: *\nDisallow: /%7Ejoe/\n", "/~joe/x")
    assert not _allowed("User-agent: *\nDisallow: /~joe/\n", "/%7ejoe/x")
    assert not _allowed("User-agent: *\nDisallow: /caf%c3%a9\n",
                        "/caf" + E_ACUTE + "/menu")
    assert not _allowed("User-agent: *\nDisallow: /caf" + E_ACUTE + "\n",
                        "/caf%C3%A9/menu")


def test_the_product_token_is_the_user_agent_this_harness_sends():
    assert _robots.PRODUCT_TOKEN == "venastine-research-harness"
    assert _net_common.USER_AGENT.startswith(_robots.PRODUCT_TOKEN + " ")


def test_wildcard_matching_is_linear_on_adversarial_patterns():
    """M-08: repeated `*` wildcards in untrusted remote robots.txt rules
    must not trigger catastrophic regex backtracking."""
    import time

    pattern = "/" + "*a" * 30 + "b$"
    path = "/" + "a" * 60
    start = time.monotonic()
    assert _robots._matches(pattern, path) is False
    elapsed = time.monotonic() - start
    assert elapsed < 0.2, f"wildcard match took {elapsed:.3f}s (backtracking)"
    assert _robots._matches("/*.php$", "/.php") is True
    assert _robots._matches("/a*a$", "/a") is False
    assert _robots._matches("/a*a$", "/aa") is True
    assert _robots._matches("/**a**b*", "/xxayybzz") is True


# ---------------------------------------------------------------------------
# ---- fetch_url asks before it fetches (RT1) ----------------------------------
# ---------------------------------------------------------------------------

def test_a_disallowed_page_is_refused_naming_the_file_the_rule_and_the_key(
        web):
    web.serve("https://example.com/robots.txt",
              "User-agent: *\nDisallow: /members/\n")
    web.serve("https://example.com/members/paper", PAGE)
    result = fetch_url.run({"url": "https://example.com/members/paper"})
    assert web.asked == ["https://example.com/robots.txt"]
    error = result["error"]
    assert error.startswith(_robots.REFUSAL_PREFIX)
    assert "https://example.com/robots.txt" in error
    assert "`Disallow: /members/`" in error
    assert "every crawler (User-agent: *)" in error
    assert "respect_robots_txt: false" in error and "config.yaml" in error


def test_a_rule_for_this_harness_is_named_as_such(web):
    web.serve("https://example.com/robots.txt",
              "User-agent: venastine-research-harness\nDisallow: /\n")
    error = fetch_url.run({"url": "https://example.com/x"})["error"]
    assert "this harness (User-agent: venastine-research-harness)" in error


def test_an_allowed_page_is_fetched_after_robots_txt(web):
    web.serve("https://example.com/robots.txt",
              "User-agent: *\nDisallow: /members/\n")
    web.serve("https://example.com/open/paper", PAGE)
    result = fetch_url.run({"url": "https://example.com/open/paper"})
    assert "The page text." in result["content"]
    assert web.asked == ["https://example.com/robots.txt",
                         "https://example.com/open/paper"]


@pytest.mark.parametrize("status", [401, 403, 404, 410, 429])
def test_a_robots_txt_answering_4xx_disallows_nothing(web, status):
    """§2.3.1.3: "unavailable", so a crawler may fetch anything."""
    web.serve("https://example.com/robots.txt", "nope", status=status)
    web.serve("https://example.com/paper", PAGE)
    assert "content" in fetch_url.run({"url": "https://example.com/paper"})


@pytest.mark.parametrize("status", [500, 503])
def test_a_robots_txt_answering_5xx_disallows_the_whole_site(web, status):
    """§2.3.1.4: "unreachable", and the crawler MUST assume complete
    disallow. The page is not asked for."""
    web.serve("https://example.com/robots.txt", "down", status=status)
    web.serve("https://example.com/paper", PAGE)
    error = fetch_url.run({"url": "https://example.com/paper"})["error"]
    assert web.asked == ["https://example.com/robots.txt"]
    assert error.startswith(_robots.REFUSAL_PREFIX)
    assert f"answered {status}" in error and "RFC 9309" in error
    assert "respect_robots_txt: false" in error


def test_a_robots_txt_that_cannot_be_reached_disallows_the_site(web):
    import httpx
    web.fail("https://example.com/robots.txt", httpx.HTTPError("timed out"))
    web.serve("https://example.com/paper", PAGE)
    error = fetch_url.run({"url": "https://example.com/paper"})["error"]
    assert web.asked == ["https://example.com/robots.txt"]
    assert "could not be read" in error and "timed out" in error


def test_robots_txt_is_read_once_per_site(web):
    web.serve("https://example.com/robots.txt", "User-agent: *\nDisallow:\n")
    for path in ("/a", "/b", "/c"):
        web.serve("https://example.com" + path, PAGE)
        fetch_url.run({"url": "https://example.com" + path})
    assert web.asked.count("https://example.com/robots.txt") == 1


def test_a_scheme_a_host_or_a_port_is_another_site():
    """§2.3: robots.txt speaks for one scheme, host and port."""
    assert _robots.origin_of("https://Example.COM/a?b") == \
        "https://example.com"
    assert _robots.origin_of("https://example.com:443/a") == \
        "https://example.com"
    assert _robots.origin_of("http://example.com/a") == "http://example.com"
    assert _robots.origin_of("https://example.com:8443/a") == \
        "https://example.com:8443"
    assert _robots.origin_of("https://sub.example.com/a") == \
        "https://sub.example.com"
    assert _robots.origin_of("https://[2001:db8::1]/a") == \
        "https://[2001:db8::1]"
    assert _robots.origin_of("ftp://example.com/a") is None


def test_each_site_is_asked_for_its_own(web):
    web.serve("https://a.example/robots.txt", "User-agent: *\nDisallow: /\n")
    web.serve("https://a.example/paper", PAGE)
    web.serve("https://b.example/paper", PAGE)
    _refused("https://a.example/paper")
    assert "content" in fetch_url.run({"url": "https://b.example/paper"})
    assert "https://b.example/robots.txt" in web.asked


def test_a_redirect_is_checked_against_the_robots_txt_of_where_it_leads(web):
    """Every hop is asked before it is sent, so a page that redirects into a
    disallowed path is refused there and the path is never requested."""
    web.redirect("https://a.example/go", "https://b.example/members/paper")
    web.serve("https://b.example/robots.txt",
              "User-agent: *\nDisallow: /members/\n")
    web.serve("https://b.example/members/paper", PAGE)
    error = fetch_url.run({"url": "https://a.example/go"})["error"]
    assert "https://b.example/robots.txt" in error
    assert "https://b.example/members/paper" not in web.asked


def test_a_robots_txt_redirect_is_followed(web):
    web.redirect("http://example.com/robots.txt",
                 "https://example.com/robots.txt")
    web.serve("https://example.com/robots.txt",
              "User-agent: *\nDisallow: /members/\n")
    _refused("http://example.com/members/x")
    assert web.asked == ["http://example.com/robots.txt",
                         "https://example.com/robots.txt"]


def test_more_than_five_robots_txt_redirects_disallow_nothing(web):
    """§2.3.1.2: past five, a crawler may take robots.txt as unavailable."""
    for hop in range(_robots.MAX_ROBOTS_REDIRECTS + 1):
        web.redirect("https://example.com/robots.txt" if hop == 0
                     else f"https://example.com/r{hop}",
                     f"https://example.com/r{hop + 1}")
    web.serve("https://example.com/paper", PAGE)
    assert "content" in fetch_url.run({"url": "https://example.com/paper"})
    assert web.asked.count("https://example.com/paper") == 1
    assert f"https://example.com/r{_robots.MAX_ROBOTS_REDIRECTS + 1}" \
        not in web.asked


def test_five_robots_txt_redirects_are_followed(web):
    for hop in range(_robots.MAX_ROBOTS_REDIRECTS):
        web.redirect("https://example.com/robots.txt" if hop == 0
                     else f"https://example.com/r{hop}",
                     f"https://example.com/r{hop + 1}")
    web.serve(f"https://example.com/r{_robots.MAX_ROBOTS_REDIRECTS}",
              "User-agent: *\nDisallow: /\n")
    _refused("https://example.com/paper")
    assert "https://example.com/paper" not in web.asked


def test_a_robots_txt_redirect_to_a_refused_address_is_not_followed(web):
    web.redirect("https://example.com/robots.txt",
                 "https://blocked.example/robots.txt")
    error = fetch_url.run({"url": "https://example.com/paper"})["error"]
    assert "https://blocked.example/robots.txt" not in web.asked
    assert error.startswith(_robots.REFUSAL_PREFIX)
    assert "URL policy" in error


def test_a_site_whose_robots_txt_failed_is_asked_again_after_a_minute(
        web, monkeypatch):
    """A robots.txt that could not be read is held for ROBOTS_RETRY_S, not
    the hour a read one is: "unreachable" is usually a moment."""
    clock = _Clock(_net_common.time)
    monkeypatch.setattr(_net_common, "time", clock)
    web.serve("https://example.com/robots.txt", "down", status=503)
    fetch_url.run({"url": "https://example.com/paper"})
    clock.now += _robots.ROBOTS_RETRY_S / 2
    fetch_url.run({"url": "https://example.com/paper"})
    assert web.asked.count("https://example.com/robots.txt") == 1
    clock.now += _robots.ROBOTS_RETRY_S
    web.serve("https://example.com/robots.txt", "User-agent: *\nDisallow:\n")
    web.serve("https://example.com/paper", PAGE)
    assert "content" in fetch_url.run({"url": "https://example.com/paper"})
    assert web.asked.count("https://example.com/robots.txt") == 2
    clock.now += _robots.ROBOTS_TTL_S / 2
    fetch_url.run({"url": "https://example.com/paper"})
    assert web.asked.count("https://example.com/robots.txt") == 2
    clock.now += _robots.ROBOTS_TTL_S
    fetch_url.run({"url": "https://example.com/paper"})
    assert web.asked.count("https://example.com/robots.txt") == 3


def test_the_holding_times_are_inside_the_rfcs_day():
    assert 0 < _robots.ROBOTS_RETRY_S < _robots.ROBOTS_TTL_S <= 24 * 3600
    assert _robots._read_cache.ttl_s == _robots.ROBOTS_TTL_S
    assert _robots._unread_cache.ttl_s == _robots.ROBOTS_RETRY_S


def test_robots_txt_is_read_to_its_limit_and_a_rule_cut_there_is_dropped(
        web):
    """§2.5: at least 500 KiB is read. A rule the limit cuts in half would
    be a shorter, wider one -- `Disallow: /priv` for `/private/` -- so it is
    dropped, a rule wholly inside the limit is kept, and one wholly past it
    is never read."""
    head = "User-agent: *\nDisallow: /kept/\n"
    filler = "# " + "x" * 97 + "\n"
    body = head + filler * ((_robots.MAX_ROBOTS_BYTES - len(head)) // 100)
    body += "#" * (_robots.MAX_ROBOTS_BYTES - len(body) - 15)
    body += "\nDisallow: /private/\n" + filler * 30 + "Disallow: /beyond/\n"
    assert body.index("/private/") < _robots.MAX_ROBOTS_BYTES \
        < body.index("/private/") + len("/private/")
    web.serve("https://example.com/robots.txt", body)
    web.serve("https://example.com/kept/x", PAGE)
    for path in ("/privacy", "/beyond/x"):
        web.serve("https://example.com" + path, PAGE)
        assert "content" in fetch_url.run(
            {"url": "https://example.com" + path}), path
    _refused("https://example.com/kept/x")


def test_the_policy_is_asked_before_robots_txt(web):
    """A refused address gets the policy's refusal, not a robots.txt one
    about the same address."""
    result = fetch_url.run({"url": "https://blocked.example/paper"})
    assert "blocked" in result["error"].lower()
    assert not result["error"].startswith(_robots.REFUSAL_PREFIX)
    assert web.asked == []


def test_a_held_page_asks_nothing(web):
    """A later page of a held document sends no request, so asks no
    robots.txt either -- even after the site's answer was forgotten."""
    web.serve("https://example.com/robots.txt", "User-agent: *\nDisallow:\n")
    web.serve("https://example.com/long", "x" * 20_000,
              headers={"content-type": "text/plain"})
    first = fetch_url.run({"url": "https://example.com/long"})
    assert first["truncated"] is True
    _robots.clear()
    asked = list(web.asked)
    fetch_url.run({"url": "https://example.com/long",
                   "offset": fetch_url.MAX_CONTENT_CHARS})
    assert web.asked == asked


def test_robots_txt_goes_through_the_network_meter(web, monkeypatch):
    """Counted like the page it guards (§53): a full tool meter stops the
    robots.txt request itself, and nothing about the site is remembered."""
    full = [True]
    admit = _net_common.TOOLS.admit

    def meter(outgoing=0):
        if full[0]:
            raise _net_common.NetworkLimitReached("full", "tools")
        return admit(outgoing)

    monkeypatch.setattr(_net_common.TOOLS, "admit", meter)
    web.serve("https://example.com/robots.txt", "User-agent: *\nDisallow: /\n")
    with pytest.raises(_net_common.NetworkLimitReached):
        fetch_url.run({"url": "https://example.com/paper"})
    assert web.asked == []
    full[0] = False
    _refused("https://example.com/paper")
    assert web.asked == ["https://example.com/robots.txt"]


def test_a_quoted_rule_is_bounded_and_printable(web):
    web.serve("https://example.com/robots.txt",
              "User-agent: *\nDisallow: /a\x07" + "b" * 250 + "\n")
    error = fetch_url.run({"url": "https://example.com/a%07" + "b" * 300}
                          )["error"]
    rule = error.split("`")[1]
    assert "\x07" not in rule and rule.endswith("...")
    assert len(rule) <= len("Disallow: ") + _robots._QUOTE_CHARS + 3


# ---------------------------------------------------------------------------
# ---- The key (RT2) -------------------------------------------------------------
# ---------------------------------------------------------------------------

def test_the_key_ships_on_and_is_not_an_authority_key():
    assert config.RESPECT_ROBOTS_TXT is True
    assert "respect_robots_txt" not in config_schema.HARNESS_AUTHORITY_KEYS


def test_with_the_key_off_robots_txt_is_not_asked(web, monkeypatch):
    monkeypatch.setattr(config, "RESPECT_ROBOTS_TXT", False)
    web.serve("https://example.com/robots.txt", "User-agent: *\nDisallow: /\n")
    web.serve("https://example.com/paper", PAGE)
    assert "content" in fetch_url.run({"url": "https://example.com/paper"})
    assert web.asked == ["https://example.com/paper"]


def test_a_refusal_is_a_source_the_user_may_supply():
    """The wanted-sources record names it, so the question can ask for the
    file -- not a timeout or an HTTP status its quoted reason happens to
    mention."""
    error = (_robots.REFUSAL_PREFIX + "https://example.com/robots.txt could "
             "not be read (it could not be reached: ReadTimeout timed out), "
             "and ... error '503 Service Unavailable' ...")
    assert wanted_sources.reason(error) == wanted_sources.ROBOTS_REASON
    assert wanted_sources.reason("Could not fetch URL: timed out") != \
        wanted_sources.ROBOTS_REASON


def test_a_research_run_records_the_key_and_a_comparison_holds_to_it(
        monkeypatch):
    """Batch 315, from the rebase onto §115's settings record: the key
    decides which pages a run can read, so two runs that differ in it read
    different sources, and `--compare-runs` must refuse them as runs with
    different settings rather than call their settings matching."""
    from core.reasoning import run_settings, run_variance

    def attempt():
        return run_settings.capture(
            model="example", provider="OPENAI", critic=("OPENAI", "example"),
            effort=None, roster=[], scorer=None, source_scoring={},
            confidence={}, scholar_enabled=False, authorization=None,
            review_enabled=False, review=None, ask=None, unattended=True,
            scout=False, resume_point=None, max_rounds=2, json_retries=2)

    honoured = attempt()
    monkeypatch.setattr(config, "RESPECT_ROBOTS_TXT", False)
    ignored = attempt()
    assert honoured["settings"]["source_policy"]["respect_robots_txt"] is True
    assert ignored["settings"]["source_policy"]["respect_robots_txt"] is False

    def run(number, settings):
        return {"id": number, "settings_history": [settings]}

    with pytest.raises(run_variance.ComparisonError, match="source_policy"):
        run_variance._configuration([run(1, honoured), run(2, ignored)], True)
    assert run_variance._configuration(
        [run(1, ignored), run(2, attempt())], False) == \
        "Matching settings recorded for every run."


# ---------------------------------------------------------------------------
# ---- Real httpx ----------------------------------------------------------------
# ---------------------------------------------------------------------------

@pytest.fixture
def real_httpx(monkeypatch):
    """The genuine httpx in front of both modules for one test, as in
    test_fetch_url.py: a fake written to match the code cannot show the code
    reads real redirects and statuses."""
    import importlib
    import sys

    fake = sys.modules["httpx"]
    del sys.modules["httpx"]
    try:
        real = importlib.import_module("httpx")
    except ImportError:                                   # pragma: no cover
        sys.modules["httpx"] = fake
        pytest.skip("real httpx not installed")
    monkeypatch.setattr(fetch_url, "httpx", real)
    monkeypatch.setattr(_robots, "httpx", real)
    monkeypatch.setattr(_robots, "_read", READ)
    try:
        yield real
    finally:
        sys.modules["httpx"] = fake


def _route(real, monkeypatch, routes):
    seen = []

    def handler(request):
        seen.append(str(request.url))
        status, headers, body = routes.get(str(request.url),
                                           (404, {}, "not found"))
        return real.Response(status, headers=headers, text=body)

    transport = real.MockTransport(handler)
    monkeypatch.setattr(
        real, "stream",
        lambda method, url, **kw: real.Client(
            transport=transport, **kw).stream(method, url))
    return seen


def test_real_httpx_a_redirected_robots_txt_and_a_disallowed_page(
        real_httpx, monkeypatch):
    seen = _route(real_httpx, monkeypatch, {
        "http://example.com/robots.txt":
            (301, {"location": "https://example.com/robots.txt"}, ""),
        "https://example.com/robots.txt":
            (200, {}, "User-agent: *\nDisallow: /members/\n"),
        "http://example.com/members/x": (200, {}, PAGE),
    })
    error = fetch_url.run({"url": "http://example.com/members/x"})["error"]
    assert "`Disallow: /members/`" in error
    assert seen == ["http://example.com/robots.txt",
                    "https://example.com/robots.txt"]


def test_real_httpx_a_503_robots_txt_refuses_and_a_404_allows(
        real_httpx, monkeypatch):
    seen = _route(real_httpx, monkeypatch, {
        "https://down.example/robots.txt": (503, {}, "busy"),
        "https://down.example/paper": (200, {}, PAGE),
        "https://open.example/paper": (200, {}, PAGE),
    })
    assert "answered 503" in fetch_url.run(
        {"url": "https://down.example/paper"})["error"]
    assert "The page text." in fetch_url.run(
        {"url": "https://open.example/paper"})["content"]
    assert "https://down.example/paper" not in seen
