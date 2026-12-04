"""
tests/test_host_pacing.py

ROADMAP_v3 §107 (OA2), batch 323: requests paced per host across the whole
run -- every pass, every subagent, every harness window on this machine and
every session of a hosted deployment, which share a pace directory (§135).

The owner's answers: one second between two requests' STARTS to any host
with no documented limit; the starts are spaced and the requests overlap,
so a slow page does not hold up the next one to its host; the gap is
`network_host_min_interval_s`, which 0 turns off; a documented limit is a
constant no key lowers -- OpenAlex, 10 a second with no key and 30 with
one, counted per address and per key; and robots.txt's Crawl-delay is
still not read (§136).

The suite's conftest stubs `_net_common._take` for every other test, since
each fakes its transport and a robots.txt and a page, or two hops of a
redirect, would otherwise wait a real second; the tests here put it back
where they mean the pace.
"""

from __future__ import annotations

import threading

import httpx
import pytest

import config
import config_schema
from tools.builtin import _net_common, _pace, _robots, fetch_url, web_search
from tools.builtin._net_common import NetworkLimitReached

REAL_TAKE = _net_common._take
REAL_READ = _robots._read
WAIT = 10.0


class _Clock:
    def __init__(self, now: float = 1_000.0) -> None:
        self.now = now
        self.slept: list = []

    def __call__(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.slept.append(round(seconds, 6))
        self.now += seconds


@pytest.fixture
def clock(monkeypatch):
    fake = _Clock()
    monkeypatch.setattr(_pace, "_clock", fake)
    monkeypatch.setattr(_pace, "_sleep", fake.sleep)
    return fake


@pytest.fixture
def taken(monkeypatch):
    """Every turn asked for, in order, and nothing waited."""
    turns: list = []
    monkeypatch.setattr(_net_common, "_take",
                        lambda name, interval: turns.append((name, interval)))
    return turns


@pytest.fixture
def busy(monkeypatch):
    """Every turn is held elsewhere for longer than the wait."""

    def refuse(name, interval):
        raise _pace.PaceBusy(name)

    monkeypatch.setattr(_net_common, "_take", refuse)


@pytest.fixture(autouse=True)
def _public_dns(monkeypatch):
    """`is_url_permitted` resolves; every name answers one public address,
    as in test_robots_txt.py."""
    import safety.policy_enforcement as policy
    monkeypatch.setattr(
        policy.socket, "getaddrinfo",
        lambda host, port, *a, **kw: [(None, None, None, "",
                                       ("93.184.216.34", 0))])


def _response(status=200, url="https://a.example/", text="ok", headers=None):
    """The suite's httpx stand-in's response (the root conftest)."""
    return httpx.Response(text=text, status_code=status, url=url,
                          headers=headers or {})


# ===========================================================================
# ---- A turn spaces starts and is not held ------------------------------------
# ===========================================================================

class TestATurnSpacesStarts:

    def test_the_first_waits_for_nothing(self, clock):
        _pace.take_turn("host-a.example", 1.0)
        assert clock.slept == []

    def test_the_next_waits_out_the_rest_of_the_gap(self, clock):
        _pace.take_turn("host-a.example", 1.0)
        clock.now += 0.3
        _pace.take_turn("host-a.example", 1.0)
        assert clock.slept == [0.7]

    def test_the_gap_counts_from_the_last_start(self, clock):
        """The request after the turn is not part of it: a turn taken five
        seconds after the last one waits for nothing, however long the
        request it started took."""
        _pace.take_turn("host-a.example", 1.0)
        clock.now += 5
        _pace.take_turn("host-a.example", 1.0)
        assert clock.slept == []

    def test_two_hosts_do_not_wait_on_each_other(self, clock):
        _pace.take_turn("host-a.example", 1.0)
        _pace.take_turn("host-b.example", 1.0)
        assert clock.slept == []

    def test_a_request_in_flight_does_not_hold_the_turn(self):
        """The owner's choice over arXiv's rule: the next request to the
        host starts while the first is still running."""
        started, release = threading.Event(), threading.Event()
        second = threading.Event()

        def first():
            _pace.take_turn("host-slow.example", 0)
            started.set()
            release.wait(WAIT)      # the request, still running

        thread = threading.Thread(target=first)
        thread.start()
        try:
            assert started.wait(WAIT)
            done = threading.Thread(target=lambda: (
                _pace.take_turn("host-slow.example", 0), second.set()))
            done.start()
            assert second.wait(WAIT)
        finally:
            release.set()
            thread.join(WAIT)

    def test_a_turn_held_past_the_wait_is_busy(self):
        holding, release = threading.Event(), threading.Event()

        def hold():
            with _pace.paced("host-held.example", 0):
                holding.set()
                release.wait(WAIT)

        thread = threading.Thread(target=hold)
        thread.start()
        try:
            assert holding.wait(WAIT)
            with pytest.raises(_pace.PaceBusy):
                _pace.take_turn("host-held.example", 0, wait_s=0.1)
        finally:
            release.set()
            thread.join(WAIT)


# ===========================================================================
# ---- Which pace a request takes -----------------------------------------------
# ===========================================================================

class TestWhichPace:

    def test_the_shipped_gap_is_a_second(self):
        assert config.NETWORK_HOST_MIN_INTERVAL_S == 1.0
        assert _net_common.host_pace("https://a.example/page") == (
            "host-a.example", 1.0)

    def test_the_key_sets_the_gap(self, monkeypatch):
        monkeypatch.setattr(config, "NETWORK_HOST_MIN_INTERVAL_S", 2.5)
        assert _net_common.host_pace("https://a.example/") == (
            "host-a.example", 2.5)

    def test_zero_turns_it_off(self, monkeypatch):
        monkeypatch.setattr(config, "NETWORK_HOST_MIN_INTERVAL_S", 0)
        assert _net_common.host_pace("https://a.example/") is None

    def test_openalex_keyless_is_its_documented_ten_a_second(self):
        assert _net_common.host_pace("https://api.openalex.org/works/x") == (
            "host-api.openalex.org", 0.1)

    @pytest.mark.parametrize("header", ["Authorization", "authorization"])
    def test_openalex_with_a_key_is_thirty_a_second_on_its_own_count(
            self, header):
        """With a key OpenAlex counts per key, not per address, so the
        keyed requests are a pace of their own."""
        assert _net_common.host_pace(
            "https://api.openalex.org/works/x",
            {header: "Bearer k", "User-Agent": "u"}) == (
            "host-api.openalex.org-key", 1 / 30)

    def test_a_key_to_another_host_changes_nothing(self):
        assert _net_common.host_pace(
            "https://a.example/", {"Authorization": "Bearer k"}) == (
            "host-a.example", 1.0)

    def test_openalex_is_paced_when_the_key_is_zero(self, monkeypatch):
        """A documented limit is a constant no key lowers."""
        monkeypatch.setattr(config, "NETWORK_HOST_MIN_INTERVAL_S", 0)
        assert _net_common.host_pace("https://api.openalex.org/works/x") == (
            "host-api.openalex.org", 0.1)

    @pytest.mark.parametrize("url", [
        "https://A.Example./x", "https://a.example:8443/y",
        "http://a.example/z?q=1"])
    def test_one_host_however_it_is_written(self, url):
        assert _net_common.host_pace(url)[0] == "host-a.example"

    @pytest.mark.parametrize("url", ["", "not a url", "file:///etc/hosts"])
    def test_no_host_no_pace(self, url):
        assert _net_common.host_pace(url) is None

    def test_an_ipv6_host_makes_a_file_name(self):
        name, _ = _net_common.host_pace("http://[::1]:8080/")
        assert name == "host-__1"

    def test_a_long_host_is_cut_and_told_apart(self):
        stem = "a" * 60 + "."
        one, _ = _net_common.host_pace(f"https://{stem * 3}one.example/")
        two, _ = _net_common.host_pace(f"https://{stem * 3}two.example/")
        assert one != two
        assert len(one) <= 100 and len(two) <= 100
        assert set(one) <= set("abcdefghijklmnopqrstuvwxyz0123456789.-_")

    def test_the_schema_wants_a_number_of_zero_or_more(self):
        data = dict(config_schema.read_document())
        for value in (-1, "1", True):
            data["network_host_min_interval_s"] = value
            with pytest.raises(ValueError,
                               match="network_host_min_interval_s"):
                config_schema.validate(data)
        data["network_host_min_interval_s"] = 0
        config_schema.validate(data)


# ===========================================================================
# ---- Every tool request takes its host's turn ----------------------------------
# ===========================================================================

class TestTheCallsTakeTheirTurn:

    def test_a_get_takes_its_host_turn_before_it_is_sent(self, taken,
                                                         monkeypatch):
        sent = []

        def get(url, **kwargs):
            sent.append(list(taken))
            return _response(url=url)

        monkeypatch.setattr(httpx, "get", get)
        _net_common.get("https://a.example/x", headers={"User-Agent": "u"})
        assert sent == [[("host-a.example", 1.0)]]

    def test_a_get_hands_its_headers_to_the_pace(self, taken, monkeypatch):
        monkeypatch.setattr(httpx, "get", lambda url, **k: _response(url=url))
        _net_common.get("https://api.openalex.org/works/x",
                        headers={"Authorization": "Bearer k"})
        assert taken == [("host-api.openalex.org-key", 1 / 30)]

    def test_a_stream_takes_its_host_turn_before_it_is_sent(self, taken,
                                                            monkeypatch):
        sent = []

        class Opened:
            def __init__(self, method, url, **kwargs):
                sent.append(list(taken))

            def __enter__(self):
                return _response()

            def __exit__(self, *exc):
                return False

        monkeypatch.setattr(httpx, "stream", Opened)
        with _net_common.stream("GET", "https://b.example/y"):
            pass
        assert sent == [[("host-b.example", 1.0)]]

    def test_a_request_the_meter_refuses_takes_no_turn(self, taken,
                                                       monkeypatch):
        def refuse(outgoing=0):
            raise NetworkLimitReached("full", "tools")

        monkeypatch.setattr(_net_common.TOOLS, "admit", refuse)
        with pytest.raises(NetworkLimitReached):
            _net_common.get("https://a.example/x")
        assert taken == []

    def test_a_busy_host_sends_nothing(self, busy, monkeypatch):
        sent = []
        monkeypatch.setattr(httpx, "get",
                            lambda url, **k: sent.append(url))
        with pytest.raises(_pace.PaceBusy):
            _net_common.get("https://a.example/x")
        assert sent == []

    def test_the_real_turn_reaches_the_pace_directory(self, monkeypatch,
                                                      isolate_request_pacing):
        monkeypatch.setattr(_net_common, "_take", REAL_TAKE)
        monkeypatch.setattr(httpx, "get", lambda url, **k: _response(url=url))
        _net_common.get("https://a.example/x")
        assert (isolate_request_pacing / "host-a.example.last").exists()


class TestTheToolsSayABusyHost:

    def test_fetch_url_says_so_and_sends_nothing(self, busy, monkeypatch):
        sent = []
        monkeypatch.setattr(httpx, "stream",
                            lambda *a, **k: sent.append(a))
        result = fetch_url.run({"url": "https://a.example/page"})
        assert sent == []
        assert "a.example" in result["error"]
        assert "nothing was sent" in result["error"]

    def test_robots_txt_reads_as_unreadable(self, busy, monkeypatch):
        sent = []
        monkeypatch.setattr(httpx, "stream",
                            lambda *a, **k: sent.append(a))
        site = REAL_READ("https://a.example")
        assert sent == []
        assert site.rules is None
        assert "turn" in site.why

    def test_web_search_takes_its_own_turn(self, taken, monkeypatch):
        class Client:
            def __init__(self, timeout=None):
                pass

            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return False

            def text(self, query, max_results, page):
                return [{"title": "t", "href": "https://a.example/",
                         "body": "b"}]

        monkeypatch.setattr(web_search, "DDGS", Client)
        web_search._cache.clear()
        web_search.run({"query": "pacing", "num_results": 1})
        assert taken == [("service-web_search", 1.0)]

    def test_web_search_off_takes_no_turn(self, taken, monkeypatch):
        monkeypatch.setattr(config, "NETWORK_HOST_MIN_INTERVAL_S", 0)
        assert _net_common.service_turn("web_search") is None
        assert taken == []

    def test_web_search_busy_says_so_and_searches_nothing(self, busy,
                                                          monkeypatch):
        searched = []

        class Client:
            def __init__(self, timeout=None):
                searched.append(1)

        monkeypatch.setattr(web_search, "DDGS", Client)
        web_search._cache.clear()
        result = web_search.run({"query": "pacing busy", "num_results": 1})
        assert searched == []
        assert "nothing was sent" in result["error"]
