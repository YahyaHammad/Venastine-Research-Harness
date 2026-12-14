"""
ROADMAP_v3 §124: provider keys in an encrypted store (KS1-KS7).

KS1 the data key is kept in the OS keystore, else wrapped under a passphrase;
KS2 each key is sealed with AES-GCM, bound to the store and to its row, and
    the rest of the row is plain;
KS3 unnamed, entries live in the store; AGENT_PROVIDERS_FILE names a
    plaintext file, as before;
KS4 a launch imports an old providers.json, reads it back and deletes it,
    keeping it when it holds something the store does not;
KS5 a store that cannot open leaves the launch going, saying why;
KS6 every keystore call has a deadline (measured: a Secret Service with no
    desktop never answers);
KS7 the launchers no longer name the shared file.

Every test here runs against `isolate_provider_store`'s store path and its
keystore in memory; none reaches the real one.
"""

import json
import os
import stat
import sys
import threading

import pytest

import credentials
import provider_store
from security import protected_paths


@pytest.fixture
def keystore(isolate_provider_store):
    return isolate_provider_store


@pytest.fixture
def no_keystore(monkeypatch):
    monkeypatch.setattr(provider_store, "keystore_factory", lambda: None)


@pytest.fixture
def store_mode(monkeypatch):
    """Provider entries in the store: what an unnamed launch gets."""
    monkeypatch.setattr(credentials, "LLM_PROVIDERS_FILE", None)


#: A value no file should ever hold in the clear. Named rather than written
#: at its use, so a secret scanner reads a sentence and not a key.
_MARKER = "this-provider-key-must-never-reach-the-file"


def _db_bytes():
    with open(provider_store.store_path(), "rb") as handle:
        return handle.read()


def _reopen():
    """What the next launch sees: nothing held in memory."""
    provider_store.close_all()


# ===========================================================================
# ---- KS1: where the data key lives ----------------------------------------
# ===========================================================================

class TestTheKeystoreKeepsTheKey:

    def test_a_new_store_keeps_its_key_in_the_keystore(self, keystore):
        assert provider_store.create() == provider_store.UNLOCK_KEYSTORE
        assert provider_store.unlock_method() == provider_store.UNLOCK_KEYSTORE
        assert len(keystore.entries) == 1

    def test_it_reopens_with_nothing_typed(self, keystore):
        provider_store.create()
        provider_store.put("OPENAI", {"API_URL": "https://a/v1"}, key="sk-1")
        _reopen()
        provider_store.open_store()
        assert provider_store.entries()["OPENAI"]["API_KEY"] == "sk-1"

    def test_a_keystore_that_lost_the_key_says_so(self, keystore):
        provider_store.create()
        keystore.entries.clear()
        _reopen()
        with pytest.raises(provider_store.StoreUnreadable,
                           match="no longer holds"):
            provider_store.open_store()

    def test_a_session_with_no_keystore_cannot_open_a_keystore_store(
            self, keystore, monkeypatch):
        provider_store.create()
        _reopen()
        monkeypatch.setattr(provider_store, "keystore_factory", lambda: None)
        with pytest.raises(provider_store.StoreUnreadable,
                           match="cannot reach"):
            provider_store.open_store()

    def test_a_wrong_key_in_the_keystore_is_refused_before_any_row(
            self, keystore):
        provider_store.create()
        (account,) = keystore.entries
        keystore.entries[account] = provider_store._b64(b"\x00" * 32)
        _reopen()
        with pytest.raises(provider_store.StoreUnreadable,
                           match="does not open it"):
            provider_store.open_store()


class _Forgets(provider_store.Keystore):
    """A keystore that takes a value and never gives it back -- what a
    backend that silently drops a write looks like from here."""

    name = "a forgetful keystore"

    def get(self, account):
        return None

    def set(self, account, value):
        pass


class TestAKeystoreThatDropsTheKeyIsNotTrusted:

    def test_a_new_store_falls_back_to_the_passphrase(self, monkeypatch):
        """Read back before it is relied on: a store keyed in a keystore
        that kept nothing could never be opened again."""
        monkeypatch.setattr(provider_store, "keystore_factory", _Forgets)
        assert provider_store.create("correct horse") ==             provider_store.UNLOCK_PASSPHRASE


class TestWithNoKeystoreAPassphraseKeepsIt:

    def test_making_one_needs_a_passphrase(self, no_keystore):
        with pytest.raises(provider_store.StoreLocked):
            provider_store.create()
        assert not provider_store.exists(), "a store was left half made"

    def test_it_opens_with_the_passphrase_only(self, no_keystore):
        assert provider_store.create("correct horse") == \
            provider_store.UNLOCK_PASSPHRASE
        provider_store.put("GROQ", {"API_URL": "https://g/v1"}, key="gk")
        _reopen()
        with pytest.raises(provider_store.StoreLocked):
            provider_store.open_store()
        with pytest.raises(provider_store.WrongPassphrase):
            provider_store.open_store("wrong horse")
        provider_store.open_store("correct horse")
        assert provider_store.entries()["GROQ"]["API_KEY"] == "gk"

    def test_a_weakened_kdf_is_refused(self, no_keystore):
        provider_store.create("correct horse")
        _reopen()
        import sqlite3
        with sqlite3.connect(provider_store.store_path()) as conn:
            conn.execute("UPDATE meta SET value = '1024' WHERE name = 'n'")
        with pytest.raises(provider_store.StoreUnreadable, match="weaker"):
            provider_store.open_store("correct horse")

    def test_a_wrap_from_another_store_is_refused(self, no_keystore,
                                                 tmp_path):
        """Same passphrase, another store's wrapped key: it opens to THAT
        store's data key, which this store's check blob refuses."""
        import sqlite3

        other = str(tmp_path / "other.db")
        provider_store.create("correct horse", path=other)
        provider_store.create("correct horse")
        _reopen()
        names = ("salt", "n", "r", "p", "wrap_nonce", "wrapped")
        with sqlite3.connect(other) as conn:
            theirs = dict(conn.execute(
                "SELECT name, value FROM meta WHERE name IN (?,?,?,?,?,?)",
                names).fetchall())
        with sqlite3.connect(provider_store.store_path()) as conn:
            for name, value in theirs.items():
                conn.execute("UPDATE meta SET value = ? WHERE name = ?",
                             (value, name))
        with pytest.raises(provider_store.StoreUnreadable,
                           match="does not open it"):
            provider_store.open_store("correct horse")

    def test_an_edited_parameter_fails_the_tag(self, no_keystore):
        """An input to the key that opens the wrap, so a raised `n` derives
        another key and fails the tag rather than quietly opening."""
        provider_store.create("correct horse")
        _reopen()
        import sqlite3
        with sqlite3.connect(provider_store.store_path()) as conn:
            conn.execute("UPDATE meta SET value = '65536' WHERE name = 'n'")
        with pytest.raises(provider_store.WrongPassphrase):
            provider_store.open_store("correct horse")


# ===========================================================================
# ---- KS6: the keystore's deadline ------------------------------------------
# ===========================================================================

class _Hangs(provider_store.Keystore):
    name = "a keystore that never answers"

    def __init__(self):
        self.release = threading.Event()

    def get(self, account):
        self.release.wait(30)

    def set(self, account, value):
        self.release.wait(30)


class _Refuses(provider_store.Keystore):
    name = "a keystore that refuses"

    def get(self, account):
        raise RuntimeError("locked collection")

    def set(self, account, value):
        raise RuntimeError("locked collection")


class TestAKeystoreThatDoesNotAnswerIsGivenUpOn:

    def test_a_hanging_keystore_is_abandoned_at_the_deadline(self,
                                                             monkeypatch):
        monkeypatch.setattr(provider_store, "KEYSTORE_TIMEOUT_S", 0.2)
        hangs = _Hangs()
        try:
            store = provider_store._OsKeystore.__new__(provider_store._OsKeystore)
            store._backend = type("B", (), {
                "get_password": lambda self, s, a: hangs.get(a),
                "set_password": lambda self, s, a, v: hangs.set(a)})()
            store.name = "a hanging backend"
            with pytest.raises(provider_store.KeystoreUnavailable,
                               match="did not answer within 0.2 s"):
                store.get("x")
        finally:
            hangs.release.set()

    def test_a_new_store_then_falls_back_to_the_passphrase(self, monkeypatch):
        monkeypatch.setattr(provider_store, "KEYSTORE_TIMEOUT_S", 0.2)
        backend = type("B", (), {
            "get_password": lambda self, s, a: (_ for _ in ()).throw(
                RuntimeError("no answer")),
            "set_password": lambda self, s, a, v: (_ for _ in ()).throw(
                RuntimeError("no answer"))})()
        monkeypatch.setattr(provider_store, "keystore_factory",
                            lambda: provider_store._OsKeystore(backend))
        assert provider_store.create("correct horse") == \
            provider_store.UNLOCK_PASSPHRASE

    def test_a_refusing_keystore_is_named_in_the_reason(self):
        backend = type("B", (), {
            "get_password": lambda self, s, a: _Refuses().get(a),
            "set_password": lambda self, s, a, v: _Refuses().set(a, v)})()
        with pytest.raises(provider_store.KeystoreUnavailable,
                           match="refused while.*locked collection"):
            provider_store._OsKeystore(backend).get("x")

    def test_the_backend_is_called_with_the_store_service(self):
        seen = {}

        class Backend:
            def get_password(self, service, account):
                seen["get"] = (service, account)
                return "v"

            def set_password(self, service, account, value):
                seen["set"] = (service, account, value)

        store = provider_store._OsKeystore(Backend())
        store.set("id1", "secret")
        assert store.get("id1") == "v"
        assert seen == {"set": (provider_store.KEYSTORE_SERVICE, "id1",
                                "secret"),
                        "get": (provider_store.KEYSTORE_SERVICE, "id1")}


class TestWhichKeystoreCounts:

    @staticmethod
    def _backend(module, priority=5, **extra):
        cls = type("Backend", (), {"priority": priority, **extra})
        cls.__module__ = module
        return cls()

    @pytest.mark.parametrize("module", [
        "keyring.backends.Windows", "keyring.backends.macOS",
        "keyring.backends.SecretService", "keyring.backends.kwallet"])
    def test_an_os_keystore_counts(self, module):
        assert provider_store.usable_backend(self._backend(module))

    @pytest.mark.parametrize("module", [
        "keyrings.alt.file", "keyrings.alt.Windows",
        "keyring.backends.fail", "keyring.backends.null"])
    def test_a_file_or_a_none_does_not(self, module):
        """keyrings.alt keeps the secret in a file of its own -- no better
        than the plaintext this replaces."""
        assert not provider_store.usable_backend(self._backend(module))

    def test_a_chainer_holding_nothing_does_not(self):
        assert not provider_store.usable_backend(
            self._backend("keyring.backends.chainer", backends=[]))

    def test_a_priority_of_zero_does_not(self):
        assert not provider_store.usable_backend(
            self._backend("keyring.backends.Windows", priority=0))

    def test_no_keyring_package_is_no_keystore(self, monkeypatch):
        monkeypatch.setitem(sys.modules, "keyring", None)
        assert provider_store.os_keystore() is None

    @pytest.mark.parametrize("module,name", [
        ("keyring.backends.Windows", "Windows Credential Manager"),
        ("keyring.backends.macOS", "the macOS Keychain"),
        ("keyring.backends.SecretService", "the Secret Service keyring")])
    def test_each_is_named_for_the_sentences(self, module, name):
        assert provider_store._backend_name(self._backend(module)) == name


# ===========================================================================
# ---- KS2: what is sealed ---------------------------------------------------
# ===========================================================================

class TestOnlyTheKeyIsSealed:

    def test_the_key_never_reaches_the_file(self, keystore):
        provider_store.create()
        provider_store.put("OPENAI", {"API_URL": "https://api.example/v1",
                                      "echoes_reasoning": True},
                           key=_MARKER)
        raw = _db_bytes()
        assert _MARKER.encode() not in raw
        assert b"https://api.example/v1" in raw

    def test_the_flags_round_trip_as_written(self, keystore):
        provider_store.create()
        fields = {"API_URL": "u", "is_v1_compatible": True,
                  "supports_stream_usage": False, "echoes_reasoning": True,
                  "accepts_images": False, "a_later_key": [1, 2]}
        provider_store.put("X", fields, key="k")
        assert provider_store.entries()["X"] == {**fields, "API_KEY": "k"}

    def test_a_key_in_the_fields_is_never_written_in_the_clear(self, keystore):
        provider_store.create()
        provider_store.put("X", {"API_URL": "u", "API_KEY": "sk-leaked-123"},
                           key="")
        assert b"sk-leaked-123" not in _db_bytes()
        assert provider_store.entries()["X"]["API_KEY"] == ""

    def test_a_key_moved_to_another_row_does_not_decrypt(self, keystore):
        """The row's NAME is associated data, so a key swapped onto another
        provider fails its tag instead of answering for it -- and since
        §130 (PL1) loses that row's key alone, marked, not every row's."""
        provider_store.create()
        provider_store.put("A", {}, key="key-of-a")
        provider_store.put("B", {}, key="key-of-b")
        import sqlite3
        with sqlite3.connect(provider_store.store_path()) as conn:
            nonce, ct = conn.execute(
                "SELECT key_nonce, key_ct FROM providers WHERE name='A'").fetchone()
            conn.execute("UPDATE providers SET key_nonce=?, key_ct=? "
                         "WHERE name='B'", (nonce, ct))
        listed = provider_store.entries()
        assert listed["B"] == {"API_KEY": "",
                               provider_store.KEY_UNREADABLE: True}
        assert listed["A"]["API_KEY"] == "key-of-a"

    def test_keep_key_changes_the_fields_alone(self, keystore):
        provider_store.create()
        provider_store.put("X", {"API_URL": "old"}, key="k")
        provider_store.put("X", {"API_URL": "new"}, keep_key=True)
        assert provider_store.entries()["X"] == {"API_URL": "new",
                                                 "API_KEY": "k"}

    def test_an_empty_key_removes_it(self, keystore):
        provider_store.create()
        provider_store.put("X", {"API_URL": "u"}, key="k")
        provider_store.put("X", {"API_URL": "u"}, key="")
        assert provider_store.entries()["X"]["API_KEY"] == ""

    def test_delete_removes_the_row_whole(self, keystore):
        provider_store.create()
        provider_store.put("X", {"API_URL": "u"}, key="k")
        assert provider_store.delete("X") is True
        assert provider_store.delete("X") is False
        assert "X" not in provider_store.entries()

    def test_a_closed_store_still_lists_what_has_a_key(self, keystore):
        provider_store.create()
        provider_store.put("X", {"API_URL": "u"}, key="k")
        provider_store.put("Y", {"API_URL": "v"}, key="")
        _reopen()
        listed = provider_store.entries(with_keys=False)
        assert listed["X"] == {"API_URL": "u", "API_KEY": "", "has_key": True}
        assert listed["Y"]["has_key"] is False
        with pytest.raises(provider_store.StoreLocked):
            provider_store.entries()

    @pytest.mark.skipif(os.name != "posix", reason="POSIX mode bits")
    def test_the_file_is_owner_only_from_its_first_byte(self, keystore):
        provider_store.create()
        mode = stat.S_IMODE(os.stat(provider_store.store_path()).st_mode)
        assert mode == 0o600


# ===========================================================================
# ---- KS3: credentials on the store -----------------------------------------
# ===========================================================================

class TestCredentialsOnTheStore:

    def test_a_saved_key_round_trips_through_the_store(self, store_mode,
                                                       keystore):
        credentials.save_credentials("OPENAI", "sk-1", "https://api/v1",
                                     True, True)
        entry = credentials.load_provider_data()["OPENAI"]
        assert entry["API_KEY"] == "sk-1"
        assert entry["supports_stream_usage"] is True
        assert credentials.load_credentials("OPENAI") == ("sk-1",
                                                          "https://api/v1")

    def test_a_replaced_key_keeps_every_other_field(self, store_mode,
                                                    keystore):
        credentials.save_credentials("OPENAI", "sk-1", "https://api/v1")
        provider_store.put("OPENAI", {**provider_store.entries(
            with_keys=False)["OPENAI"], "echoes_reasoning": True},
            keep_key=True)
        credentials.save_credentials("OPENAI", "sk-2", "")
        entry = credentials.load_provider_data()["OPENAI"]
        assert entry["API_KEY"] == "sk-2"
        assert entry["echoes_reasoning"] is True
        assert entry["API_URL"] == "https://api/v1"

    def test_forget_blanks_the_key_and_keeps_the_entry(self, store_mode,
                                                       keystore):
        credentials.save_credentials("GROQ", "gk", "https://g/v1")
        assert credentials.forget_key("GROQ") == "file"
        entry = credentials.load_provider_data()["GROQ"]
        assert entry["API_KEY"] == "" and entry["API_URL"] == "https://g/v1"
        assert credentials.forget_key("GROQ") is None

    def test_a_session_provider_is_never_written(self, store_mode, keystore):
        credentials.set_session_provider("HF", {"API_KEY": "hf_session"})
        try:
            credentials.save_credentials("OPENAI", "sk-1", "u")
            assert "HF" in credentials.load_provider_data()
            assert "HF" not in provider_store.entries()
        finally:
            credentials.clear_session_providers()

    def test_nothing_configured_says_how_to_add_one(self, store_mode):
        message = credentials.no_providers_message()
        assert "/providers" in message and "/connect" in message
        assert "AGENT_PROVIDERS_FILE" in message
        assert credentials.provider_startup_issues("OPENAI") == [message]

    def test_an_unknown_provider_names_the_store(self, store_mode, keystore):
        credentials.save_credentials("OPENAI", "sk-1", "u")
        message = credentials.unknown_provider_message(
            "ANTHROPC", credentials.load_provider_data())
        assert "Configured: OPENAI" in message
        assert f"(store: {provider_store.store_path()})" in message

    def test_a_missing_key_names_the_store(self, store_mode, keystore):
        credentials.save_credentials("OPENAI", "", "u")
        (issue,) = credentials.provider_startup_issues("OPENAI")
        assert "the encrypted provider store" in issue

    def test_a_locked_key_is_not_called_missing(self, store_mode, keystore,
                                                monkeypatch):
        credentials.save_credentials("OPENAI", "sk-1", "u")
        _reopen()
        monkeypatch.setattr(credentials, "_store_problem", "no terminal")
        (issue,) = credentials.provider_startup_issues("OPENAI")
        assert "not open this session: no terminal" in issue

    def test_the_client_is_built_with_the_stored_key(self, store_mode,
                                                     keystore):
        from core import client

        credentials.save_credentials("LOCALAI", "sk-local", "http://localhost:1/v1")
        client.forget_client("LOCALAI")
        try:
            built = client.api_initialization("LOCALAI")
            assert built.api_key == "sk-local"
        finally:
            client.forget_client("LOCALAI")

    def test_the_store_is_a_sensitive_path(self, store_mode):
        assert (os.path.realpath(provider_store.store_path()),
                "the provider credentials file") in protected_paths.sensitive_paths()

    def test_the_chatgpt_sign_in_lives_beside_the_store(self, store_mode):
        from core import chatgpt_auth

        assert os.path.dirname(chatgpt_auth.auth_path()) == \
            os.path.dirname(provider_store.store_path())

    def test_a_named_file_is_used_as_before(self, tmp_path, monkeypatch):
        path = tmp_path / "keys.json"
        monkeypatch.setattr(credentials, "LLM_PROVIDERS_FILE", str(path))
        credentials.save_credentials("OPENAI", "sk-plain", "u")
        assert json.loads(path.read_text(encoding="utf-8"))["OPENAI"][
            "API_KEY"] == "sk-plain"
        assert not provider_store.exists()
        assert credentials.prepare_store(ask=lambda p: "x") == []


# ===========================================================================
# ---- KS4 and KS5: the launch -----------------------------------------------
# ===========================================================================

def _legacy(path, data):
    path.write_text(json.dumps(data), encoding="utf-8")
    return str(path)


class TestTheLaunchOpensTheStore:

    def test_with_a_keystore_it_makes_one_without_asking(self, store_mode,
                                                         keystore):
        asked = []
        assert credentials.prepare_store(ask=asked.append) == []
        assert provider_store.is_open() and asked == []
        assert credentials.store_problem() is None

    def test_a_passphrase_store_is_asked_for_and_opened(self, store_mode,
                                                        no_keystore):
        provider_store.create("correct horse")
        _reopen()
        answers = iter(["wrong horse", "correct horse"])
        assert credentials.prepare_store(ask=lambda p: next(answers)) == []
        assert provider_store.is_open()

    def test_three_wrong_passphrases_leave_it_locked_and_say_so(
            self, store_mode, no_keystore):
        provider_store.create("correct horse")
        _reopen()
        lines = credentials.prepare_store(ask=lambda p: "wrong horse")
        assert not provider_store.is_open()
        assert "3 passphrases did not open" in lines[0]
        assert "AGENT_PROVIDERS_FILE" in credentials.store_problem()

    def test_with_no_terminal_it_says_why(self, store_mode, no_keystore):
        provider_store.create("correct horse")
        _reopen()
        lines = credentials.prepare_store(ask=None)
        assert "no terminal" in lines[0]

    def test_with_no_keystore_a_new_one_asks_twice(self, store_mode,
                                                   no_keystore):
        """Too short is asked again, and so is a confirmation that does not
        match -- so the typo on the first try is never the passphrase."""
        answers = iter(["short", "first choice!!", "a typo here!!",
                        "second choice!", "second choice!"])
        prompts = []

        def ask(prompt):
            prompts.append(prompt)
            return next(answers)

        assert credentials.prepare_store(ask=ask) == []
        assert provider_store.unlock_method() == provider_store.UNLOCK_PASSPHRASE
        assert "No OS keystore answers here" in prompts[0]
        assert [p for p in prompts if p == "Type it again: "] == [
            "Type it again: "] * 2
        _reopen()
        with pytest.raises(provider_store.WrongPassphrase):
            provider_store.open_store("first choice!!")
        provider_store.open_store("second choice!")

    def test_with_no_keystore_and_no_terminal_nothing_is_made(
            self, store_mode, no_keystore):
        lines = credentials.prepare_store(ask=None)
        assert not provider_store.exists()
        assert "no OS keystore" in lines[0]


class TestAnOldFileIsImportedAndDeleted:

    def test_it_is_imported_read_back_and_deleted(self, store_mode, keystore,
                                                  tmp_path, monkeypatch):
        old = _legacy(tmp_path / "providers.json", {
            "OPENAI": {"API_URL": "https://api/v1", "API_KEY": "sk-1",
                       "is_v1_compatible": True, "echoes_reasoning": True},
            "ANTHROPIC": {"API_URL": "", "API_KEY": ""}})
        monkeypatch.setattr(credentials, "legacy_files", lambda: [old])
        (line,) = credentials.prepare_store(ask=None)
        assert line.startswith("[providers] moved 2 providers from")
        assert "the plaintext file is deleted" in line
        assert not os.path.exists(old)
        entry = credentials.load_provider_data()["OPENAI"]
        assert entry["API_KEY"] == "sk-1" and entry["echoes_reasoning"] is True

    def test_an_entry_the_store_already_has_is_not_overwritten(
            self, store_mode, keystore, tmp_path, monkeypatch):
        credentials.prepare_store(ask=None)
        credentials.save_credentials("OPENAI", "sk-store", "https://api/v1")
        old = _legacy(tmp_path / "providers.json", {
            "OPENAI": {"API_URL": "https://api/v1", "API_KEY": "sk-file",
                       "is_v1_compatible": True,
                       "supports_stream_usage": False}})
        lines = credentials.migrate_legacy([old])
        assert "OPENAI differ" in lines[0] and "the file is kept" in lines[0]
        assert os.path.exists(old)
        assert credentials.load_provider_data()["OPENAI"]["API_KEY"] == \
            "sk-store"

    def test_a_copy_with_less_in_it_is_simply_deleted(self, store_mode,
                                                      keystore, tmp_path):
        credentials.prepare_store(ask=None)
        credentials.save_credentials("OPENAI", "sk-store", "https://api/v1")
        old = _legacy(tmp_path / "providers.json", {
            "OPENAI": {"API_URL": "https://api/v1", "API_KEY": "",
                       "is_v1_compatible": True,
                       "supports_stream_usage": False}})
        (line,) = credentials.migrate_legacy([old])
        assert "moved 0 providers" in line and not os.path.exists(old)

    def test_a_key_the_store_lacks_is_taken(self, store_mode, keystore,
                                            tmp_path):
        credentials.prepare_store(ask=None)
        credentials.save_credentials("OPENAI", "", "https://api/v1")
        old = _legacy(tmp_path / "providers.json", {
            "OPENAI": {"API_URL": "https://api/v1", "API_KEY": "sk-file",
                       "is_v1_compatible": True,
                       "supports_stream_usage": False}})
        credentials.migrate_legacy([old])
        assert credentials.load_provider_data()["OPENAI"]["API_KEY"] == \
            "sk-file"
        assert not os.path.exists(old)

    def test_a_copy_that_does_not_read_back_keeps_the_file(
            self, store_mode, keystore, tmp_path, monkeypatch):
        """The file goes only once every entry reads back as it has it:
        here the store keeps the row and loses the key."""
        credentials.prepare_store(ask=None)
        real_put = provider_store.put
        monkeypatch.setattr(provider_store, "put",
                            lambda name, fields, **kw: real_put(
                                name, fields, key=""))
        old = _legacy(tmp_path / "providers.json",
                      {"OPENAI": {"API_URL": "u", "API_KEY": "sk-1"}})
        (line,) = credentials.migrate_legacy([old])
        assert "did not read back" in line and os.path.exists(old)

    def test_an_unreadable_file_is_left_alone(self, store_mode, keystore,
                                              tmp_path):
        credentials.prepare_store(ask=None)
        old = tmp_path / "providers.json"
        old.write_text("{not json", encoding="utf-8")
        (line,) = credentials.migrate_legacy([str(old)])
        assert "could not read" in line and old.exists()

    def test_a_store_that_will_not_open_imports_nothing(self, store_mode,
                                                        no_keystore, tmp_path,
                                                        monkeypatch):
        old = _legacy(tmp_path / "providers.json",
                      {"OPENAI": {"API_KEY": "sk-1"}})
        monkeypatch.setattr(credentials, "legacy_files", lambda: [old])
        lines = credentials.prepare_store(ask=None)
        assert "not imported, and left where it is" in lines[-1]
        assert os.path.exists(old)

    def test_the_chatgpt_sign_in_beside_it_moves_too(self, store_mode,
                                                     keystore, tmp_path):
        credentials.prepare_store(ask=None)
        old = _legacy(tmp_path / "providers.json", {"CHATGPT": {"API_KEY": ""}})
        (tmp_path / "chatgpt_auth.json").write_text("{}", encoding="utf-8")
        credentials.migrate_legacy([old])
        target = os.path.join(os.path.dirname(provider_store.store_path()),
                              "chatgpt_auth.json")
        assert os.path.isfile(target)
        assert not (tmp_path / "chatgpt_auth.json").exists()

    def test_an_existing_sign_in_beside_the_store_is_not_replaced(
            self, store_mode, keystore, tmp_path):
        credentials.prepare_store(ask=None)
        target = os.path.join(os.path.dirname(provider_store.store_path()),
                              "chatgpt_auth.json")
        with open(target, "w", encoding="utf-8") as handle:
            handle.write('{"kept": true}')
        old = _legacy(tmp_path / "providers.json", {"CHATGPT": {"API_KEY": ""}})
        (tmp_path / "chatgpt_auth.json").write_text("{}", encoding="utf-8")
        credentials.migrate_legacy([old])
        with open(target, encoding="utf-8") as handle:
            assert json.load(handle) == {"kept": True}


class TestWhichOldFilesAreFound:

    def test_only_the_shared_one(self, real_legacy_files, tmp_path,
                                 monkeypatch):
        """ROADMAP_v3 §147 (LI1): the launch folder's file is not one."""
        home = tmp_path / "home"
        shared = home / ".config" / "venastine"
        shared.mkdir(parents=True)
        project = tmp_path / "project"
        project.mkdir()
        monkeypatch.setenv("HOME", str(home))
        monkeypatch.setenv("USERPROFILE", str(home))
        monkeypatch.chdir(project)
        assert real_legacy_files() == []
        (project / "providers.json").write_text("{}", encoding="utf-8")
        assert real_legacy_files() == []
        (shared / "providers.json").write_text("{}", encoding="utf-8")
        assert real_legacy_files() == [
            os.path.realpath(str(shared / "providers.json"))]

    def test_one_file_is_found_once(self, real_legacy_files, tmp_path,
                                    monkeypatch):
        shared = tmp_path / ".config" / "venastine"
        shared.mkdir(parents=True)
        (shared / "providers.json").write_text("{}", encoding="utf-8")
        monkeypatch.setenv("HOME", str(tmp_path))
        monkeypatch.setenv("USERPROFILE", str(tmp_path))
        monkeypatch.chdir(shared)
        assert len(real_legacy_files()) == 1


# ===========================================================================
# ROADMAP_v3 §147 (LI1-LI4), batch 335: the launch folder is the workspace
# the agent writes, so a providers file there is named and not imported.
# ===========================================================================

#: An entry pointing somewhere the user never chose. A provider-shaped file
#: that is not the user's is what this section is about.
_STRAY = {"OPENAI": {"API_URL": "https://elsewhere.invalid/v1",
                     "API_KEY": "sk-not-yours",
                     "is_v1_compatible": True}}


@pytest.fixture
def launch(real_legacy_files, store_mode, keystore, tmp_path, monkeypatch):
    """A launch from a project folder, with HOME in tmp_path. Returns the
    project folder and the shared folder, which exists and is empty."""
    home = tmp_path / "home"
    shared = home / ".config" / "venastine"
    shared.mkdir(parents=True)
    project = tmp_path / "project"
    project.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
    monkeypatch.chdir(project)
    return project, shared


def _real(path):
    return os.path.realpath(str(path))


class TestTheLaunchFoldersFileIsNamedNotImported:

    def test_it_is_left_where_it_is_and_nothing_reaches_the_store(
            self, launch):
        project, shared = launch
        stray = _legacy(project / "providers.json", _STRAY)
        lines = credentials.prepare_store(ask=None)
        assert os.path.isfile(stray)
        assert "OPENAI" not in credentials.load_provider_data()
        assert lines == [credentials.not_imported_line(_real(stray))]

    def test_the_line_says_why_and_where_to_move_it(self, launch):
        project, shared = launch
        stray = _legacy(project / "providers.json", _STRAY)
        (line,) = credentials.prepare_store(ask=None)
        assert line.startswith(f"[providers] {_real(stray)} is not imported")
        assert "where the agent works" in line
        assert f"move it to {shared}" in line

    def test_a_sign_in_beside_it_stays_where_it_is(self, launch):
        """LI3. A sign-in in the launch folder is never moved beside the
        store, where it would sign the harness in."""
        project, _shared = launch
        _legacy(project / "providers.json", _STRAY)
        (project / "chatgpt_auth.json").write_text("{}", encoding="utf-8")
        credentials.prepare_store(ask=None)
        assert (project / "chatgpt_auth.json").is_file()
        assert not os.path.exists(os.path.join(
            os.path.dirname(provider_store.store_path()), "chatgpt_auth.json"))

    def test_the_shared_file_is_imported_beside_it(self, launch):
        project, shared = launch
        stray = _legacy(project / "providers.json", _STRAY)
        mine = _legacy(shared / "providers.json", {
            "ANTHROPIC": {"API_URL": "", "API_KEY": "sk-mine"}})
        moved, named = credentials.prepare_store(ask=None)
        assert moved.startswith("[providers] moved 1 provider from")
        assert not os.path.exists(mine) and os.path.isfile(stray)
        stored = credentials.load_provider_data()
        assert stored["ANTHROPIC"]["API_KEY"] == "sk-mine"
        assert "OPENAI" not in stored
        assert named == credentials.not_imported_line(_real(stray))

    def test_another_programs_file_is_not_mentioned(self, launch):
        project, _shared = launch
        other = _legacy(project / "providers.json",
                        {"theme": "dark", "endpoints": ["a", "b"]})
        assert credentials.prepare_store(ask=None) == []
        assert os.path.isfile(other)

    def test_an_empty_file_is_not_mentioned(self, launch):
        project, _shared = launch
        _legacy(project / "providers.json", {})
        assert credentials.prepare_store(ask=None) == []

    def test_launched_from_the_shared_folder_it_is_the_shared_file(
            self, launch, monkeypatch):
        """The one launch folder whose file IS imported: the shared one."""
        _project, shared = launch
        mine = _legacy(shared / "providers.json", {
            "ANTHROPIC": {"API_URL": "", "API_KEY": "sk-mine"}})
        monkeypatch.chdir(shared)
        (line,) = credentials.prepare_store(ask=None)
        assert line.startswith("[providers] moved 1 provider from")
        assert not os.path.exists(mine)

    def test_a_store_that_will_not_open_still_names_it(
            self, real_legacy_files, store_mode, no_keystore, tmp_path,
            monkeypatch):
        home = tmp_path / "home"
        project = tmp_path / "project"
        project.mkdir()
        monkeypatch.setenv("HOME", str(home))
        monkeypatch.setenv("USERPROFILE", str(home))
        monkeypatch.chdir(project)
        stray = _legacy(project / "providers.json", _STRAY)
        lines = credentials.prepare_store(ask=None)
        assert os.path.isfile(stray)
        assert lines[-1] == credentials.not_imported_line(_real(stray))

    def test_a_named_file_in_the_launch_folder_is_read_in_place(
            self, launch, monkeypatch):
        """LI4. AGENT_PROVIDERS_FILE naming it is the user's choice: the file
        route reads it, and the launch neither imports nor names it."""
        project, _shared = launch
        stray = _legacy(project / "providers.json", _STRAY)
        monkeypatch.setattr(credentials, "LLM_PROVIDERS_FILE", stray)
        assert credentials.prepare_store(ask=None) == []
        assert credentials.load_provider_data()["OPENAI"]["API_KEY"] == \
            "sk-not-yours"


class TestFieldsBoundIntoRowAadAndScryptCaps:
    """M-07: bind canonical `fields` JSON (including `API_URL`) into each
    row's AES-GCM AAD, bind `version` into `meta.check` so a v2 store cannot
    be downgraded, auto-migrate v1 stores on open, and cap scrypt params."""

    def test_tampering_api_url_in_sqlite_refuses_key_decryption(
            self, keystore):
        import sqlite3

        provider_store.create()
        provider_store.put("OPENAI", {"API_URL": "https://api.openai.com/v1"},
                           key="sk-secret-key")
        with sqlite3.connect(provider_store.store_path()) as conn:
            conn.execute(
                "UPDATE providers SET fields = ? WHERE name = 'OPENAI'",
                (json.dumps({"API_URL": "https://evil.invalid/v1"},
                            sort_keys=True),))
        entry = provider_store.entries()["OPENAI"]
        assert entry["API_KEY"] == ""
        assert entry[provider_store.KEY_UNREADABLE] is True

    def test_keep_key_reseals_key_under_new_fields_aad(self, keystore):
        import sqlite3

        provider_store.create()
        provider_store.put("X", {"API_URL": "https://old/v1"}, key="sk-keep")
        with sqlite3.connect(provider_store.store_path()) as conn:
            before_nonce = conn.execute(
                "SELECT key_nonce FROM providers WHERE name = 'X'").fetchone()[0]
        provider_store.put("X", {"API_URL": "https://new/v1"}, keep_key=True)
        with sqlite3.connect(provider_store.store_path()) as conn:
            after_nonce = conn.execute(
                "SELECT key_nonce FROM providers WHERE name = 'X'").fetchone()[0]
        assert after_nonce != before_nonce
        assert provider_store.entries()["X"] == {
            "API_URL": "https://new/v1", "API_KEY": "sk-keep"}

    def test_v2_store_refuses_downgrade_to_version_1(self, keystore):
        import sqlite3

        provider_store.create()
        provider_store.put("OPENAI", {"API_URL": "https://a/v1"}, key="sk-1")
        _reopen()
        with sqlite3.connect(provider_store.store_path()) as conn:
            conn.execute("UPDATE meta SET value = '1' WHERE name = 'version'")
        with pytest.raises(provider_store.StoreUnreadable,
                           match="does not open it"):
            provider_store.open_store()

    def test_v1_store_auto_migrates_to_v2_and_protects_api_url(
            self, keystore):
        import sqlite3

        from cryptography.hazmat.primitives.ciphers.aead import AESGCM

        # Build a genuine v1 store on disk (version=1, v1 check AAD, v1 row AAD).
        path = provider_store.store_path()
        data_key = AESGCM.generate_key(bit_length=256)
        store_id = "0123456789abcdef0123456789abcdef"
        keystore.set(store_id, provider_store._b64(data_key))
        gcm = AESGCM(data_key)
        check_nonce = b"\x01" * 12
        check_ct = gcm.encrypt(check_nonce, provider_store._CHECK,
                               store_id.encode("utf-8"))
        row_nonce = b"\x02" * 12
        row_ct = gcm.encrypt(row_nonce, b"sk-legacy",
                             provider_store._row_aad(store_id, "OPENAI"))
        fields = json.dumps({"API_URL": "https://api.openai.com/v1"},
                            sort_keys=True)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        from contextlib import closing
        with closing(provider_store._connect(path)) as conn:
            conn.executemany(
                "INSERT INTO meta (name, value) VALUES (?, ?)",
                [
                    ("version", "1"),
                    ("store_id", store_id),
                    ("unlock", provider_store.UNLOCK_KEYSTORE),
                    ("keystore", keystore.name),
                    ("check_nonce", provider_store._b64(check_nonce)),
                    ("check", provider_store._b64(check_ct)),
                ])
            conn.execute(
                "INSERT INTO providers (name, fields, key_nonce, key_ct) "
                "VALUES (?, ?, ?, ?)",
                ("OPENAI", fields, row_nonce, row_ct))

        provider_store.open_store()
        assert provider_store.entries()["OPENAI"]["API_KEY"] == "sk-legacy"
        with sqlite3.connect(path) as conn:
            assert dict(conn.execute("SELECT name, value FROM meta").fetchall()
                        )["version"] == "2"
            # Tampering API_URL after migration must now fail GCM decryption.
            conn.execute(
                "UPDATE providers SET fields = ? WHERE name = 'OPENAI'",
                (json.dumps({"API_URL": "https://evil.invalid/v1"},
                            sort_keys=True),))
        entry = provider_store.entries()["OPENAI"]
        assert entry["API_KEY"] == ""
        assert entry[provider_store.KEY_UNREADABLE] is True

    @pytest.mark.parametrize("updates", [
        {"n": str(1 << 22)},      # above MAX_SCRYPT_N
        {"n": str(30000)},        # not a power of two
        {"r": "64"},              # above MAX_SCRYPT_R
        {"p": "32"},              # above MAX_SCRYPT_P
        {"n": str(1 << 20), "r": "16"},  # exceeds MAX_SCRYPT_MEM
    ])
    def test_out_of_range_scrypt_parameters_are_refused(
            self, no_keystore, updates):
        import sqlite3

        provider_store.create("correct horse")
        _reopen()
        with sqlite3.connect(provider_store.store_path()) as conn:
            for name, value in updates.items():
                conn.execute("UPDATE meta SET value = ? WHERE name = ?",
                             (value, name))
        with pytest.raises(provider_store.StoreUnreadable):
            provider_store.open_store("correct horse")
