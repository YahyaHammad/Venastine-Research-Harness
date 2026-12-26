"""
test_chatgpt_auth.py

ROADMAP_v3 §83 slice 1: the ChatGPT plan's credential -- the sign-in, the
token file and its lock, the refresh, and the sign-out (CG4-CG6, CG9, CG10,
CG12). ROADMAP_v3 §137 (MA1-MA5, batch 314): a registration per ChatGPT
account, each window keeping its own, and a version-1 file read as its one
account.

OpenAI is a FAKE TRANSPORT here, a `get` and a `post` that answer what
slice 0 measured, for `test_connect.py`'s reason: the root conftest stubs
`httpx`, and what is under test is the state machine. The ID tokens are
REAL: signed with an RSA key made at runtime and checked by real PyJWT,
because the check is the substance. The listener is a real socket on
127.0.0.1, driven with urllib.

Every token and code in this file is made at runtime, never written out,
so the secret scanner has nothing to match.
"""

import functools
import json
import os
import secrets
import subprocess  # nosec B404 - the lock test runs a second Python that holds the token file's lock
import sys
import textwrap
import time
import urllib.error
import urllib.request
from urllib.parse import parse_qsl, urlsplit

import pytest

import credentials
from core import chatgpt_auth, connect

ISSUER = chatgpt_auth.ISSUER
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


@functools.lru_cache(maxsize=1)
def _rsa_key():
    """One key per worker: making one costs tens of milliseconds."""
    from cryptography.hazmat.primitives.asymmetric import rsa

    return rsa.generate_private_key(public_exponent=65537, key_size=2048)


def _jwks(kid="key-1"):
    import jwt

    jwk = json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(
        _rsa_key().public_key()))
    jwk.update(kid=kid, use="sig", alg="RS256")
    return {"keys": [jwk]}


def _id_token(client_id, nonce, *, sub="user-fake-1", iss=ISSUER,
              aud=None, exp_in=3600, kid="key-1", alg="RS256", key=None,
              email=None):
    import jwt

    now = int(time.time())
    claims = {"iss": iss, "aud": aud or client_id, "sub": sub, "nonce": nonce,
              "iat": now, "exp": now + exp_in}
    if email is not None:
        claims["email"] = email
    return jwt.encode(claims, key or _rsa_key(), algorithm=alg,
                      headers={"kid": kid})


def _discovery():
    return {
        "issuer": ISSUER,
        "authorization_endpoint": f"{ISSUER}/api/accounts/authorize",
        "token_endpoint": f"{ISSUER}/api/accounts/oauth/token",
        "revocation_endpoint": f"{ISSUER}/api/accounts/oauth/revoke",
        "jwks_uri": f"{ISSUER}/.well-known/jwks.json",
    }


class FakeOpenAI:
    """OpenAI as slice 0 measured it: discovery, keys, the token endpoint
    for both grants, and revocation. Records every request."""

    def __init__(self):
        self.doc = _discovery()
        self.jwks = _jwks()
        self.issued = "oaiapp_" + secrets.token_hex(12)
        self.sub = "user-fake-1"
        self.email = None
        self.requests = []
        self.token_answers = []     # scripted (status, body) for the token URL
        self.revoke_answers = []
        self.id_token_override = None
        self.scope = chatgpt_auth.SCOPE
        self.secrets = set()

    def get(self, url):
        self.requests.append(("GET", url, None))
        if url.endswith("/.well-known/openid-configuration"):
            return 200, dict(self.doc)
        if url == self.doc["jwks_uri"]:
            return 200, self.jwks
        return 404, {}

    def tokens(self, client_id, nonce, **extra):
        access = "at-" + secrets.token_urlsafe(24)
        refresh = "rt-" + secrets.token_urlsafe(24)
        id_token = self.id_token_override or _id_token(
            client_id, nonce, sub=self.sub, email=self.email)
        self.secrets |= {access, refresh, id_token}
        body = {"access_token": access, "refresh_token": refresh,
                "id_token": id_token, "token_type": "Bearer",
                "expires_in": 3600, "scope": self.scope,
                "earliest_refresh_at": int(time.time()) + 3240}
        body.update(extra)
        return body

    def post(self, url, body):
        self.requests.append(("POST", url, dict(body)))
        for value in body.values():
            if isinstance(value, str) and len(value) > 20:
                self.secrets.add(value)
        if url == self.doc["token_endpoint"]:
            if self.token_answers:
                answer = self.token_answers.pop(0)
                return answer() if callable(answer) else answer
            return 200, self.tokens(body["client_id"], self._nonce)
        if url == self.doc["revocation_endpoint"]:
            if self.revoke_answers:
                answer = self.revoke_answers.pop(0)
                if isinstance(answer, Exception):
                    raise answer
                return answer
            return 200, {}
        return 404, {}

    _nonce = ""

    def callback(self, sign_in, **override):
        """The parameters OpenAI's redirect carries back."""
        self._nonce = sign_in.nonce
        code = "ac-" + secrets.token_urlsafe(16)
        self.secrets.add(code)
        params = {"code": code, "scope": self.scope, "state": sign_in.state,
                  "client_id": self.issued}
        params.update(override)
        return {k: v for k, v in params.items() if v is not None}


@pytest.fixture
def home(tmp_path, monkeypatch):
    """A providers.json path of the test's own; the token file lives
    beside it."""
    monkeypatch.setattr(credentials, "LLM_PROVIDERS_FILE",
                        str(tmp_path / "providers.json"))
    return tmp_path


@pytest.fixture
def openai():
    return FakeOpenAI()


def _sign_in(openai, account=None, **callback):
    # `account` passed only when named, so the helper reads as it did before
    # §137 for every test that does not name one.
    sign_in = (chatgpt_auth.start(get=openai.get) if account is None
               else chatgpt_auth.start(account=account, get=openai.get))
    try:
        params = openai.callback(sign_in, **callback)
        done = chatgpt_auth.complete(sign_in, params, post=openai.post,
                                     get=openai.get)
    finally:
        sign_in.close()
    return sign_in, done


def _stored():
    with open(chatgpt_auth.auth_path(), encoding="utf-8") as f:
        return json.load(f)


def _entry(account=None):
    """One account's entry in the file: this window's when unnamed."""
    data = _stored()
    return data["accounts"][account or data["active"]]


def _query(url):
    return dict(parse_qsl(urlsplit(url).query))


# ---------------------------------------------------------------------------

class TestDiscovery:
    def test_the_four_endpoints_come_back_checked(self, openai):
        assert chatgpt_auth.discover(openai.get) == {
            k: v for k, v in _discovery().items() if k != "issuer"}

    def test_another_issuer_is_refused(self, openai):
        openai.doc["issuer"] = "https://auth.example.com"
        with pytest.raises(chatgpt_auth.ChatGPTAuthError, match="another issuer"):
            chatgpt_auth.discover(openai.get)

    @pytest.mark.parametrize("url", [
        "https://evil.example.com/token",
        "http://auth.openai.com/api/accounts/oauth/token",
        "",
    ], ids=["other-host", "plain-http", "missing"])
    def test_an_endpoint_off_the_issuers_https_host_is_refused(self, openai,
                                                               url):
        openai.doc["token_endpoint"] = url
        with pytest.raises(chatgpt_auth.ChatGPTAuthError, match="token_endpoint"):
            chatgpt_auth.discover(openai.get)

    def test_a_failing_document_is_refused(self):
        with pytest.raises(chatgpt_auth.ChatGPTAuthError, match="HTTP 503"):
            chatgpt_auth.discover(lambda url: (503, {}))


class TestStartingASignIn:
    def test_a_first_sign_in_registers_with_the_apps_name(self, home, openai):
        sign_in = chatgpt_auth.start(get=openai.get)
        try:
            q = _query(sign_in.url)
        finally:
            sign_in.close()
        assert sign_in.url.startswith(_discovery()["authorization_endpoint"] + "?")
        assert q["client_id"] == "dynamic_agent_client"
        assert q["agent_name_hint"] == "Venastine Research Harness"
        assert q["ext_agent_host_id"].startswith("urn:uuid:")
        assert q["response_type"] == "code"
        assert q["scope"].split() == chatgpt_auth.SCOPE.split()
        assert q["resource"] == "https://api.openai.com/v1"
        assert q["code_challenge_method"] == "S256"
        assert q["state"] == sign_in.state and q["nonce"] == sign_in.nonce
        redirect = urlsplit(q["redirect_uri"])
        assert (redirect.scheme, redirect.hostname, redirect.path) == (
            "http", "127.0.0.1", "/auth/callback")
        assert redirect.port == sign_in.listener.port

    def test_the_challenge_is_the_verifiers_s256(self, home, openai):
        import base64
        import hashlib

        sign_in = chatgpt_auth.start(get=openai.get)
        sign_in.close()
        digest = hashlib.sha256(sign_in.verifier.encode()).digest()
        expected = base64.urlsafe_b64encode(digest).rstrip(b"=").decode()
        assert _query(sign_in.url)["code_challenge"] == expected
        assert 43 <= len(sign_in.verifier) <= 128

    def test_closing_it_does_not_keep_the_person_waiting(self, home, openai):
        """The listener's loop looks up every half second unless it is told
        otherwise, and closing waits for it. The quickest of three, so that a
        busy machine does not decide it."""
        def closing():
            sign_in = chatgpt_auth.start(get=openai.get)
            began = time.monotonic()
            sign_in.close()
            return time.monotonic() - began

        assert min(closing() for _ in range(3)) < 0.3

    def test_the_host_id_is_made_once_and_kept(self, home, openai):
        first = chatgpt_auth.start(get=openai.get)
        first.close()
        second = chatgpt_auth.start(get=openai.get)
        second.close()
        host = _query(first.url)["ext_agent_host_id"]
        assert _query(second.url)["ext_agent_host_id"] == host
        assert _stored()["host_id"] == host

    def test_a_later_sign_in_sends_the_saved_client_id(self, home, openai):
        _sign_in(openai)
        sign_in = chatgpt_auth.start(account=openai.sub, get=openai.get)
        sign_in.close()
        q = _query(sign_in.url)
        assert q["client_id"] == openai.issued
        assert "agent_name_hint" not in q

    def test_the_verifier_stays_out_of_its_repr(self, home, openai):
        """The URL is in the repr and carries `state` and `nonce`, as the
        browser's address bar does; the verifier is the one value that
        proves possession of the code, and it is never shown."""
        sign_in = chatgpt_auth.start(get=openai.get)
        sign_in.close()
        assert sign_in.verifier not in repr(sign_in)


def _hit(port, path):
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}{path}",  # nosec B310 - always http://127.0.0.1, the listener under test
                                    timeout=5) as response:
            return response.status
    except urllib.error.HTTPError as exc:
        return exc.code


class TestTheListener:
    def test_only_the_callback_path_with_this_state_answers(self, home,
                                                            openai):
        sign_in = chatgpt_auth.start(get=openai.get)
        port = sign_in.listener.port
        try:
            assert _hit(port, "/favicon.ico") == 404
            assert _hit(port, "/auth/callback?code=x&state=wrong") == 400
            assert sign_in.wait(0.05) is None
            assert _hit(port, f"/auth/callback?code=c1&state={sign_in.state}") == 200
            assert _hit(port, f"/auth/callback?code=c2&state={sign_in.state}") == 400
            assert sign_in.wait(1)["code"] == "c1"
        finally:
            sign_in.close()

    def test_the_request_line_is_never_logged(self, home, openai, capfd):
        """It carries the authorization code; BaseHTTPRequestHandler writes
        every request line to stderr unless told not to."""
        sign_in = chatgpt_auth.start(get=openai.get)
        code = "ac-" + secrets.token_urlsafe(16)
        try:
            _hit(sign_in.listener.port,
                 f"/auth/callback?code={code}&state={sign_in.state}")
            sign_in.wait(1)
        finally:
            sign_in.close()
        out, err = capfd.readouterr()
        assert code not in out + err

    def test_close_is_idempotent_and_frees_the_port(self, home, openai):
        sign_in = chatgpt_auth.start(get=openai.get)
        port = sign_in.listener.port
        sign_in.close()
        sign_in.close()
        with pytest.raises(OSError):
            urllib.request.urlopen(f"http://127.0.0.1:{port}/auth/callback",  # nosec B310 - as in _hit
                                   timeout=2)


class TestAPastedAddress:
    def test_the_redirect_it_ended_on_is_read(self, home, openai):
        sign_in = chatgpt_auth.start(get=openai.get)
        sign_in.close()
        params = chatgpt_auth.pasted_params(
            sign_in, f"  {sign_in.redirect_uri}?code=abc&state={sign_in.state}\n")
        assert params["code"] == "abc"

    @pytest.mark.parametrize("change", [
        lambda r: r.replace("127.0.0.1", "localhost"),
        lambda r: r.replace("/auth/callback", "/elsewhere"),
        lambda r: r.replace("http://", "https://"),
        lambda r: r.replace(":" + r.rsplit(":", 1)[1].split("/")[0], ":1"),
    ], ids=["host", "path", "scheme", "port"])
    def test_any_other_address_is_refused(self, home, openai, change):
        sign_in = chatgpt_auth.start(get=openai.get)
        sign_in.close()
        address = change(sign_in.redirect_uri) + f"?code=a&state={sign_in.state}"
        with pytest.raises(chatgpt_auth.ChatGPTAuthError, match="not the address"):
            chatgpt_auth.pasted_params(sign_in, address)

    def test_another_sign_ins_state_is_refused(self, home, openai):
        sign_in = chatgpt_auth.start(get=openai.get)
        sign_in.close()
        with pytest.raises(chatgpt_auth.ChatGPTAuthError, match="another sign-in"):
            chatgpt_auth.pasted_params(
                sign_in, f"{sign_in.redirect_uri}?code=a&state=other")


class TestCompletingASignIn:
    def test_the_exchange_sends_exactly_the_documented_fields(self, home,
                                                              openai):
        sign_in, _ = _sign_in(openai)
        exchange = [r for r in openai.requests
                    if r[0] == "POST" and r[1] == _discovery()["token_endpoint"]]
        assert len(exchange) == 1
        body = exchange[0][2]
        assert set(body) == {"grant_type", "client_id", "code",
                             "code_verifier", "redirect_uri", "resource"}
        assert body["grant_type"] == "authorization_code"
        assert body["client_id"] == openai.issued
        assert body["code_verifier"] == sign_in.verifier
        assert body["redirect_uri"] == sign_in.redirect_uri
        assert body["resource"] == "https://api.openai.com/v1"

    def test_the_session_and_registration_are_stored(self, home, openai):
        _, done = _sign_in(openai)
        data = _stored()
        assert data["version"] == chatgpt_auth.STORE_VERSION == 2
        assert data["active"] == openai.sub
        entry = data["accounts"][openai.sub]
        assert {k: v for k, v in entry.items() if k != "session"} == {
            "client_id": openai.issued, "email": "", "notice_shown": False}
        session = entry["session"]
        assert session["plan_usage"] is True and done.plan_usage
        assert abs(session["expires_at"] - (time.time() + 3600)) < 60
        assert session["earliest_refresh_at"] > time.time()
        assert "id_token" not in session, "kept nowhere: nothing reads it"
        assert set(data["endpoints"]) == {"authorization_endpoint",
                                          "token_endpoint",
                                          "revocation_endpoint", "jwks_uri"}

    @pytest.mark.skipif(sys.platform == "win32",
                        reason="POSIX mode bits; the ACL protects it on Windows")
    def test_the_token_file_is_owner_only(self, home, openai):
        _sign_in(openai)
        assert os.stat(chatgpt_auth.auth_path()).st_mode & 0o777 == 0o600

    def test_a_declined_sign_in_stores_nothing(self, home, openai):
        sign_in = chatgpt_auth.start(get=openai.get)
        sign_in.close()
        with pytest.raises(chatgpt_auth.ChatGPTAuthError, match="declined"):
            chatgpt_auth.complete(
                sign_in, {"error": "access_denied", "state": sign_in.state},
                post=openai.post, get=openai.get)
        assert not _stored().get("accounts")

    def test_an_answer_with_another_state_is_refused(self, home, openai):
        sign_in = chatgpt_auth.start(get=openai.get)
        sign_in.close()
        params = openai.callback(sign_in, state="other")
        with pytest.raises(chatgpt_auth.ChatGPTAuthError, match="another sign-in"):
            chatgpt_auth.complete(sign_in, params, post=openai.post,
                                  get=openai.get)

    def test_a_refused_exchange_stores_nothing(self, home, openai):
        openai.token_answers.append((400, {"error": "invalid_grant"}))
        with pytest.raises(chatgpt_auth.ChatGPTAuthError, match="invalid_grant"):
            _sign_in(openai)
        assert not _stored().get("accounts")

    def test_another_accounts_client_id_is_refused(self, home, openai):
        """CG12 as §137 amends it: a saved account's sign-in naming a
        client id other than that account's is refused, as OpenAI's page
        says, and nothing changes."""
        _sign_in(openai)
        saved = _stored()
        with pytest.raises(chatgpt_auth.ChatGPTAuthError,
                           match="different ChatGPT account"):
            _sign_in(openai, account=openai.sub,
                     client_id="oaiapp_" + secrets.token_hex(12))
        assert _stored() == saved

    def test_a_later_callback_without_a_client_id_uses_the_saved_one(
            self, home, openai):
        _sign_in(openai)
        _sign_in(openai, account=openai.sub, client_id=None)
        assert _entry()["client_id"] == openai.issued

    def test_a_second_sign_in_revokes_the_firsts_refresh_token(self, home,
                                                               openai):
        _sign_in(openai)
        first = _entry()["session"]["refresh_token"]
        _sign_in(openai)
        revoked = [r[2]["token"] for r in openai.requests
                   if r[1] == _discovery()["revocation_endpoint"]]
        assert revoked == [first]
        assert _entry()["session"]["refresh_token"] != first

    def test_without_the_plan_scope_the_sign_in_is_kept_but_unused(
            self, home, openai):
        openai.scope = "openid profile email offline_access"
        _, done = _sign_in(openai)
        assert done == chatgpt_auth.Completed(
            plan_usage=False, notice_due=False,
            label="account ..." + openai.sub[-6:])
        assert _entry()["session"]["plan_usage"] is False

    def test_the_notice_is_due_once_per_account(self, home, openai):
        """CG8: the first sign-in with plan usage, and not after."""
        assert _sign_in(openai)[1].notice_due is True
        chatgpt_auth.mark_notice_shown()
        assert _sign_in(openai)[1].notice_due is False
        chatgpt_auth.sign_out(forget=True, post=openai.post)
        openai.sub, openai.issued = "user-fake-2", "oaiapp_" + secrets.token_hex(12)
        assert _sign_in(openai)[1].notice_due is True


class TestTheIdToken:
    def _complete_with(self, openai, token_for):
        sign_in = chatgpt_auth.start(get=openai.get)
        sign_in.close()
        openai.id_token_override = token_for(sign_in)
        return chatgpt_auth.complete(sign_in, openai.callback(sign_in),
                                     post=openai.post, get=openai.get)

    def test_a_good_token_passes(self, home, openai):
        done = self._complete_with(
            openai, lambda s: _id_token(openai.issued, s.nonce))
        assert done.plan_usage

    @pytest.mark.parametrize("token_for,why", [
        (lambda o, s: _id_token(o.issued, s.nonce, aud="oaiapp_other"),
         "InvalidAudience"),
        (lambda o, s: _id_token(o.issued, s.nonce,
                                iss="https://auth.example.com"),
         "InvalidIssuer"),
        (lambda o, s: _id_token(o.issued, s.nonce, exp_in=-600),
         "ExpiredSignature"),
        (lambda o, s: _id_token(o.issued, "another-nonce"), "another sign-in"),
        (lambda o, s: _id_token(o.issued, s.nonce, kid="key-unknown"),
         "No published OpenAI key"),
    ], ids=["audience", "issuer", "expired", "nonce", "unknown-kid"])
    def test_a_token_that_is_not_this_sign_ins_is_refused(self, home, openai,
                                                          token_for, why):
        with pytest.raises(chatgpt_auth.ChatGPTAuthError, match=why):
            self._complete_with(openai, lambda s: token_for(openai, s))
        assert not _stored().get("accounts")

    def test_a_token_signed_by_another_key_is_refused(self, home, openai):
        from cryptography.hazmat.primitives.asymmetric import rsa

        stranger = rsa.generate_private_key(public_exponent=65537,
                                            key_size=2048)
        with pytest.raises(chatgpt_auth.ChatGPTAuthError,
                           match="InvalidSignature"):
            self._complete_with(
                openai, lambda s: _id_token(openai.issued, s.nonce,
                                            key=stranger))

    @pytest.mark.parametrize("alg", ["HS256", "none"])
    def test_an_algorithm_other_than_rs256_is_refused_before_any_key(
            self, home, openai, alg):
        """Pinned before a key is chosen, so an HMAC token cannot be checked
        against the public key used as a secret, and `none` is never
        accepted at all."""
        import jwt

        def forged(sign_in):
            claims = {"iss": ISSUER, "aud": openai.issued, "sub": "x",
                      "nonce": sign_in.nonce, "iat": int(time.time()),
                      "exp": int(time.time()) + 600}
            key = None if alg == "none" else "k" * 32
            return jwt.encode(claims, key, algorithm=alg,
                              headers={"kid": "key-1"})

        with pytest.raises(chatgpt_auth.ChatGPTAuthError, match="not RS256"):
            self._complete_with(openai, forged)


def _signed_in(openai, **session):
    _sign_in(openai)
    data = _stored()
    data["accounts"][data["active"]]["session"].update(session)
    chatgpt_auth._write(data)
    openai.requests.clear()


class TestStayingSignedIn:
    def test_a_token_that_is_not_due_is_returned_without_a_request(
            self, home, openai):
        _signed_in(openai)
        stored = _entry()["session"]["access_token"]
        assert chatgpt_auth.access_token(post=openai.post) == stored
        assert openai.requests == []

    @pytest.mark.parametrize("session", [
        {"earliest_refresh_at": time.time() - 1},
        {"earliest_refresh_at": None,
         "expires_at": time.time() + chatgpt_auth.REFRESH_MARGIN_S - 5},
    ], ids=["earliest-refresh-at", "near-expiry"])
    def test_a_due_token_is_refreshed_and_written_before_it_is_returned(
            self, home, openai, session):
        _signed_in(openai, **session)
        old = _entry()["session"]
        token = chatgpt_auth.access_token(post=openai.post)
        (_, url, body), = openai.requests
        assert url == _discovery()["token_endpoint"]
        assert body == {"grant_type": "refresh_token",
                        "client_id": openai.issued,
                        "refresh_token": old["refresh_token"],
                        "resource": "https://api.openai.com/v1"}
        new = _entry()["session"]
        assert token == new["access_token"] != old["access_token"]
        assert new["refresh_token"] != old["refresh_token"]
        assert new["earliest_refresh_at"] > time.time()

    @pytest.mark.parametrize("code", sorted(chatgpt_auth.UNUSABLE_REFRESH))
    def test_an_unusable_refresh_token_ends_the_session(self, home, openai,
                                                        code):
        _signed_in(openai, earliest_refresh_at=time.time() - 1)
        openai.token_answers.append((400, {"error": code}))
        with pytest.raises(chatgpt_auth.SignedOut, match=code):
            chatgpt_auth.access_token(post=openai.post)
        assert "session" not in _entry()
        assert _entry()["client_id"] == openai.issued

    @pytest.mark.parametrize("answer", [
        (503, {}), (500, {"error": "server_error"}),
        (400, {"error": "invalid_client"}),
        connect.ConnectError("Could not reach auth.openai.com: ConnectError."),
    ], ids=["503", "500", "other-code", "transport"])
    def test_a_passing_failure_keeps_every_token(self, home, openai, answer):
        _signed_in(openai, earliest_refresh_at=time.time() - 1)
        before = _stored()

        def failing():
            if isinstance(answer, Exception):
                raise answer
            return answer

        openai.token_answers.append(failing)
        with pytest.raises(chatgpt_auth.Transient):
            chatgpt_auth.access_token(post=openai.post)
        assert _stored() == before

    def test_not_signed_in_is_signed_out(self, home):
        with pytest.raises(chatgpt_auth.SignedOut, match="/connect chatgpt"):
            chatgpt_auth.access_token(post=lambda u, b: pytest.fail("posted"))

    def test_a_refused_token_is_refreshed_whatever_the_clock_says(self, home,
                                                                  openai):
        """Batch 188 (CG10): a 401 makes the refresh due, though neither
        `earliest_refresh_at` nor the expiry does."""
        _signed_in(openai)
        refused = _entry()["session"]["access_token"]
        token = chatgpt_auth.access_token(post=openai.post, replacing=refused)
        assert len(openai.requests) == 1
        assert token == _entry()["session"]["access_token"] != refused

    def test_a_token_already_replaced_is_returned_without_a_second_refresh(
            self, home, openai):
        """Two requests refused together spend ONE refresh between them: the
        second finds the file no longer holds the token it was refused with."""
        _signed_in(openai)
        refused = _entry()["session"]["access_token"]
        first = chatgpt_auth.access_token(post=openai.post, replacing=refused)
        second = chatgpt_auth.access_token(post=openai.post, replacing=refused)
        assert second == first
        assert len(openai.requests) == 1


_HOLDER = textwrap.dedent("""
    import sys, time
    sys.path.insert(0, {root!r})
    import credentials
    credentials.LLM_PROVIDERS_FILE = {providers!r}
    from core import chatgpt_auth
    with chatgpt_auth._locked():
        print("held", flush=True)
        time.sleep({hold})
        data = chatgpt_auth._read()
        data["accounts"][data["active"]]["session"].update(
                               access_token="at-from-the-other-process",
                               expires_at=time.time() + 3600,
                               earliest_refresh_at=time.time() + 3000)
        chatgpt_auth._write(data)
""")


def _hold_the_lock(home, hold):
    script = _HOLDER.format(root=ROOT, providers=credentials.LLM_PROVIDERS_FILE,
                            hold=hold)
    proc = subprocess.Popen([sys.executable, "-c", script],  # nosec B603 - this interpreter and a script this file wrote
                            stdout=subprocess.PIPE, text=True)
    assert proc.stdout.readline().strip() == "held"
    return proc


class TestTheLock:
    def test_a_refresh_waits_for_another_process_and_uses_its_token(
            self, home, openai):
        """CG4. The other process refreshed while this one waited, so this
        one must read the file AFTER the lock and not spend the rotated
        refresh token a second time."""
        _signed_in(openai, earliest_refresh_at=time.time() - 1)
        proc = _hold_the_lock(home, 1.0)
        try:
            token = chatgpt_auth.access_token(
                post=lambda u, b: pytest.fail("refreshed a second time"))
        finally:
            proc.wait(timeout=30)
        assert token == "at-from-the-other-process"

    def test_a_lock_held_too_long_is_transient(self, home, openai,
                                               monkeypatch):
        _signed_in(openai, earliest_refresh_at=time.time() - 1)
        monkeypatch.setattr(chatgpt_auth, "LOCK_WAIT_S", 0.3)
        proc = _hold_the_lock(home, 3.0)
        try:
            with pytest.raises(chatgpt_auth.Transient, match="holding"):
                chatgpt_auth.access_token(post=openai.post)
        finally:
            proc.wait(timeout=30)

    def test_the_lock_is_reentrant_within_a_thread(self, home):
        with chatgpt_auth._locked():
            with chatgpt_auth._locked():
                pass


class TestSigningOut:
    def test_a_confirmed_revocation_keeps_the_registration(self, home,
                                                           openai):
        _signed_in(openai)
        refresh = _entry()["session"]["refresh_token"]
        assert chatgpt_auth.sign_out(post=openai.post) is True
        (_, url, body), = openai.requests
        assert url == _discovery()["revocation_endpoint"]
        assert body == {"token": refresh, "token_type_hint": "refresh_token",
                        "client_id": openai.issued}
        entry = _entry()
        assert "session" not in entry
        assert entry["client_id"] == openai.issued
        assert _stored()["active"] == openai.sub

    def test_a_server_failure_is_retried(self, home, openai):
        _signed_in(openai)
        openai.revoke_answers = [(503, {}), connect.ConnectError("down"),
                                 (200, {})]
        pauses = []
        assert chatgpt_auth.sign_out(post=openai.post,
                                     sleep=pauses.append) is True
        assert pauses == [2, 5]

    @pytest.mark.parametrize("answers", [
        [(400, {"error": "invalid_request"})],
        [(503, {}), (503, {}), (503, {})],
    ], ids=["refused", "never-up"])
    def test_an_unconfirmed_revocation_still_clears_the_tokens(
            self, home, openai, answers):
        _signed_in(openai)
        openai.revoke_answers = list(answers)
        assert chatgpt_auth.sign_out(post=openai.post,
                                     sleep=lambda s: None) is False
        assert "session" not in _entry()

    def test_nothing_to_end_is_none_and_sends_nothing(self, home, openai):
        assert chatgpt_auth.sign_out(post=openai.post) is None
        assert openai.requests == []

    def test_forget_drops_the_registration_and_keeps_the_host(self, home,
                                                             openai):
        _signed_in(openai)
        host = _stored()["host_id"]
        chatgpt_auth.sign_out(forget=True, post=openai.post)
        data = _stored()
        assert data["accounts"] == {} and "active" not in data
        assert data["host_id"] == host


# ---------------------------------------------------------------------------
# ---- ROADMAP_v3 §137: several accounts ----------------------------------------
# ---------------------------------------------------------------------------

FIRST, SECOND = "user-fake-1", "user-fake-2"


def _second(openai):
    """OpenAI answering as another ChatGPT account, which registers a
    client of its own."""
    openai.sub, openai.issued = SECOND, "oaiapp_" + secrets.token_hex(12)


def _two(openai):
    """Two accounts signed in, the second in use in this window. Returns
    the first's client id."""
    _sign_in(openai)
    first = openai.issued
    _second(openai)
    _sign_in(openai)
    return first


def _revoked(openai):
    return [r[2] for r in openai.requests
            if r[1] == _discovery()["revocation_endpoint"]]


class TestSeveralAccounts:
    """MA2-MA5: a registration per account, never overwritten, kept at
    sign-out, and each window on its own account."""

    def test_another_account_is_registered_beside_the_first(self, home,
                                                             openai):
        _sign_in(openai)
        first = _entry(FIRST)
        _second(openai)
        sign_in = chatgpt_auth.start(get=openai.get)
        sign_in.close()
        q = _query(sign_in.url)
        assert q["client_id"] == "dynamic_agent_client"
        assert q["agent_name_hint"] == chatgpt_auth.AGENT_NAME
        openai.requests.clear()
        _sign_in(openai)
        data = _stored()
        assert data["accounts"][FIRST] == first, "the first was overwritten"
        assert data["accounts"][SECOND]["client_id"] == openai.issued
        assert data["accounts"][SECOND]["client_id"] != first["client_id"]
        assert data["active"] == SECOND
        assert _revoked(openai) == [], "the first account's sign-in was ended"

    def test_a_saved_accounts_sign_in_sends_its_own_client_id(self, home,
                                                              openai):
        first = _two(openai)
        sign_in = chatgpt_auth.start(account=FIRST, get=openai.get)
        sign_in.close()
        q = _query(sign_in.url)
        assert q["client_id"] == first and "agent_name_hint" not in q
        assert q["ext_agent_host_id"] == _stored()["host_id"]

    def test_an_account_not_saved_cannot_be_signed_in_to_again(self, home,
                                                                openai):
        with pytest.raises(chatgpt_auth.ChatGPTAuthError, match="not saved"):
            chatgpt_auth.start(account="user-nobody", get=openai.get)

    def test_a_saved_accounts_sign_in_answered_for_another_is_refused(
            self, home, openai):
        """Checked before it is made active, as the guide asks: the ID token
        names another account, so nothing is stored, and the tokens the
        exchange brought are revoked rather than left alive."""
        _sign_in(openai)
        before = _stored()
        openai.sub = SECOND
        openai.requests.clear()
        with pytest.raises(chatgpt_auth.ChatGPTAuthError,
                           match="different ChatGPT account"):
            _sign_in(openai, account=FIRST)
        assert _stored() == before
        (revoked,) = _revoked(openai)
        assert revoked["token"] not in json.dumps(before)
        assert revoked["client_id"] == before["accounts"][FIRST]["client_id"]

    def test_signing_out_keeps_the_registration_and_the_other_account(
            self, home, openai):
        _two(openai)
        other = _entry(FIRST)
        refresh = _entry(SECOND)["session"]["refresh_token"]
        openai.requests.clear()
        assert chatgpt_auth.sign_out(post=openai.post) is True
        (revoked,) = _revoked(openai)
        assert revoked["token"] == refresh
        assert revoked["client_id"] == openai.issued
        data = _stored()
        assert data["accounts"][FIRST] == other
        mine = data["accounts"][SECOND]
        assert "session" not in mine and mine["client_id"] == openai.issued
        assert data["active"] == SECOND

    def test_forget_removes_only_this_windows_account(self, home, openai):
        _two(openai)
        other = _entry(FIRST)
        chatgpt_auth.sign_out(forget=True, post=openai.post)
        data = _stored()
        assert data["accounts"] == {FIRST: other}
        assert "active" not in data
        state = chatgpt_auth.status()
        assert not state.registered and state.saved == 1

    def test_use_switches_this_window_and_where_a_new_one_starts(self, home,
                                                                  openai):
        _two(openai)
        chatgpt_auth.use(FIRST)
        assert _stored()["active"] == FIRST
        assert chatgpt_auth.access_token(post=openai.post) == \
            _entry(FIRST)["session"]["access_token"]
        assert [(row.account, row.here) for row in chatgpt_auth.accounts()] \
            == [(FIRST, True), (SECOND, False)]

    def test_use_refuses_a_signed_out_or_unknown_account(self, home, openai):
        _two(openai)
        chatgpt_auth.use(FIRST)
        chatgpt_auth.sign_out(post=openai.post)
        chatgpt_auth.use(SECOND)
        with pytest.raises(chatgpt_auth.SignedOut, match="signed out"):
            chatgpt_auth.use(FIRST)
        with pytest.raises(chatgpt_auth.ChatGPTAuthError, match="not saved"):
            chatgpt_auth.use("user-nobody")
        assert _stored()["active"] == SECOND

    def test_another_windows_switch_leaves_this_window_on_its_account(
            self, home, openai):
        """MA4, the owner's choice: the file's `active` moving -- another
        window switching -- does not move this one."""
        _two(openai)
        chatgpt_auth.use(FIRST)
        mine = _entry(FIRST)["session"]["access_token"]
        data = _stored()
        data["active"] = SECOND
        chatgpt_auth._write(data)
        assert chatgpt_auth.access_token(post=openai.post) == mine
        assert [row.here for row in chatgpt_auth.accounts()] == [True, False]

    def test_a_new_window_starts_on_the_last_account_chosen(self, home,
                                                            openai,
                                                            monkeypatch):
        _two(openai)
        chatgpt_auth.use(FIRST)
        monkeypatch.setattr(chatgpt_auth, "_window", None)
        assert [row.here for row in chatgpt_auth.accounts()] == [True, False]
        data = _stored()
        data["active"] = SECOND
        chatgpt_auth._write(data)
        monkeypatch.setattr(chatgpt_auth, "_window", None)
        assert [row.here for row in chatgpt_auth.accounts()] == [False, True]

    def test_a_refresh_and_its_end_touch_only_this_windows_account(
            self, home, openai):
        _two(openai)
        other = _entry(FIRST)

        def due():
            data = _stored()
            data["accounts"][SECOND]["session"]["earliest_refresh_at"] = (
                time.time() - 1)
            chatgpt_auth._write(data)

        due()
        openai.requests.clear()
        chatgpt_auth.access_token(post=openai.post)
        (_, _, body), = openai.requests
        assert body["client_id"] == openai.issued
        assert _entry(FIRST) == other
        due()
        openai.token_answers.append((400, {"error": "invalid_grant"}))
        with pytest.raises(chatgpt_auth.SignedOut):
            chatgpt_auth.access_token(post=openai.post)
        assert _entry(FIRST) == other
        assert "session" not in _entry(SECOND)

    def test_the_email_is_kept_and_names_the_account(self, home, openai):
        """MA3, the owner's choice: the email from OpenAI's ID token, kept
        in the 0600 file; without one, the end of the account id."""
        openai.email = "researcher@example.com"
        _, done = _sign_in(openai)
        assert done.label == "researcher@example.com"
        assert _entry()["email"] == "researcher@example.com"
        assert chatgpt_auth.status().email == "researcher@example.com"
        _second(openai)
        openai.email = None
        _, done = _sign_in(openai)
        assert done.label == "account ..." + SECOND[-6:]
        assert [row.label for row in chatgpt_auth.accounts()] == [
            "researcher@example.com", "account ..." + SECOND[-6:]]

    def test_a_long_email_is_cut_and_a_missing_one_keeps_the_saved(
            self, home, openai):
        openai.email = "x" * 400 + "@example.com"
        _sign_in(openai)
        assert len(_entry()["email"]) == chatgpt_auth.MAX_EMAIL_CHARS
        openai.email = "researcher@example.com"
        _sign_in(openai, account=FIRST)
        openai.email = None
        _sign_in(openai, account=FIRST)
        assert _entry()["email"] == "researcher@example.com"

    def test_the_notice_is_due_for_each_new_account_and_not_again(
            self, home, openai):
        assert _sign_in(openai)[1].notice_due
        chatgpt_auth.mark_notice_shown()
        first = openai.issued
        _second(openai)
        assert _sign_in(openai)[1].notice_due
        chatgpt_auth.mark_notice_shown()
        openai.sub, openai.issued = FIRST, first
        assert not _sign_in(openai, account=FIRST)[1].notice_due
        assert all(entry["notice_shown"]
                   for entry in _stored()["accounts"].values())


    def test_signing_out_ends_this_windows_account_not_the_files(
            self, home, openai):
        """Another window chose the second; this one signs out its own."""
        _two(openai)
        chatgpt_auth.use(FIRST)
        data = _stored()
        data["active"] = SECOND
        chatgpt_auth._write(data)
        chatgpt_auth.sign_out(post=openai.post)
        assert "session" not in _entry(FIRST)
        assert "session" in _entry(SECOND)
        assert not chatgpt_auth.status().signed_in

    def test_an_account_registered_again_has_its_old_sign_in_revoked(
            self, home, openai):
        """The same account through "add another", answered with a new
        client id: its entry takes the new one, and the sign-in it replaces
        is revoked under the client id it was issued to."""
        _sign_in(openai)
        old_client = openai.issued
        old_refresh = _entry()["session"]["refresh_token"]
        openai.issued = "oaiapp_" + secrets.token_hex(12)
        openai.requests.clear()
        _sign_in(openai)
        assert list(_stored()["accounts"]) == [FIRST]
        assert _entry()["client_id"] == openai.issued
        (revoked,) = _revoked(openai)
        assert (revoked["token"], revoked["client_id"]) == (old_refresh,
                                                            old_client)

    def test_an_account_removed_while_it_signed_in_is_not_stored(
            self, home, openai):
        _sign_in(openai)
        sign_in = chatgpt_auth.start(account=FIRST, get=openai.get)
        sign_in.close()
        chatgpt_auth.sign_out(forget=True, post=openai.post)
        with pytest.raises(chatgpt_auth.ChatGPTAuthError, match="removed"):
            chatgpt_auth.complete(sign_in, openai.callback(sign_in),
                                  post=openai.post, get=openai.get)
        assert _stored()["accounts"] == {}


class TestAVersionOneFile:
    """MA1: a file written before §137 is read as its one account, its
    tokens still usable and revocable under the client id they were issued
    to, and written as version 2 at the next change."""

    @pytest.fixture
    def old(self, home, openai, monkeypatch):
        _sign_in(openai)
        data = _stored()
        entry = data["accounts"][openai.sub]
        written = {"version": 1, "host_id": data["host_id"],
                   "endpoints": data["endpoints"],
                   "registration": {"client_id": entry["client_id"],
                                    "account": openai.sub,
                                    "notice_shown": True},
                   "session": entry["session"]}
        with open(chatgpt_auth.auth_path(), "w", encoding="utf-8") as f:
            json.dump(written, f)
        monkeypatch.setattr(chatgpt_auth, "_window", None)
        openai.requests.clear()
        return written

    def test_its_account_is_signed_in(self, old, openai):
        state = chatgpt_auth.status()
        assert state.signed_in and state.registered and state.saved == 1
        assert chatgpt_auth.access_token(post=openai.post) == \
            old["session"]["access_token"]
        (row,) = chatgpt_auth.accounts()
        assert (row.account, row.here, row.label) == (
            FIRST, True, "account ..." + FIRST[-6:])

    def test_a_refresh_uses_its_client_id_and_writes_version_2(self, old,
                                                               openai):
        data = json.loads(json.dumps(old))
        data["session"]["earliest_refresh_at"] = time.time() - 1
        with open(chatgpt_auth.auth_path(), "w", encoding="utf-8") as f:
            json.dump(data, f)
        chatgpt_auth.access_token(post=openai.post)
        (_, _, body), = openai.requests
        assert body["client_id"] == old["registration"]["client_id"]
        assert body["refresh_token"] == old["session"]["refresh_token"]
        stored = _stored()
        assert stored["version"] == 2 and stored["host_id"] == old["host_id"]
        assert stored["accounts"][FIRST]["notice_shown"] is True
        assert "registration" not in stored and "session" not in stored

    def test_signing_out_revokes_it(self, old, openai):
        assert chatgpt_auth.sign_out(post=openai.post) is True
        (revoked,) = _revoked(openai)
        assert revoked["token"] == old["session"]["refresh_token"]
        assert revoked["client_id"] == old["registration"]["client_id"]

    def test_a_file_with_only_a_host_id_keeps_it(self, home, openai,
                                                 monkeypatch):
        with open(chatgpt_auth.auth_path(), "w", encoding="utf-8") as f:
            json.dump({"version": 1, "host_id": "urn:uuid:kept"}, f)
        sign_in = chatgpt_auth.start(get=openai.get)
        sign_in.close()
        assert _query(sign_in.url)["ext_agent_host_id"] == "urn:uuid:kept"
        assert not chatgpt_auth.status().registered


class TestStatus:
    def test_it_follows_the_file(self, home, openai):
        assert chatgpt_auth.status() == chatgpt_auth.Status(False, False, False)
        _sign_in(openai)
        now = chatgpt_auth.status()
        assert now.signed_in and now.plan_usage and now.registered
        chatgpt_auth.sign_out(post=openai.post)
        assert chatgpt_auth.status() == chatgpt_auth.Status(False, False,
                                                            True, "", 1)

    def test_connected_providers_names_the_plan_while_signed_in(self, home,
                                                                openai):
        assert "CHATGPT" not in connect.connected_providers()
        _sign_in(openai)
        assert "CHATGPT" in connect.connected_providers()

    def test_the_file_sits_beside_providers_json(self, home):
        assert chatgpt_auth.auth_path() == os.path.join(str(home),
                                                        "chatgpt_auth.json")


def test_no_token_code_or_verifier_reaches_the_log(home, openai, caplog):
    """The slice 0 probe's guard, as an assertion: a whole sign-in, a
    refresh and a sign-out, logged at DEBUG, and none of the values that
    passed through them appears in the log."""
    caplog.set_level("DEBUG")
    sign_in, _ = _sign_in(openai)
    data = _stored()
    data["accounts"][data["active"]]["session"]["earliest_refresh_at"] = (
        time.time() - 1)
    chatgpt_auth._write(data)
    chatgpt_auth.access_token(post=openai.post)
    chatgpt_auth.sign_out(post=openai.post)
    values = openai.secrets | {sign_in.verifier, sign_in.state, sign_in.nonce}
    assert values, "nothing was collected, so this proves nothing"
    leaked = [v[:6] for v in values if v in caplog.text]
    assert not leaked
