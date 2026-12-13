"""
ROADMAP_v3 §130: the provider store's first launch (PL1-PL7).

PL1 a row whose key does not decrypt, or whose settings do not parse, loses
    that key or those settings, marked, and not every provider's -- so a
    launch with an old file beside it no longer fails every time;
PL2 two first launches in the same instant: the loser opens the winner's
    store, and the keystore entry it made is removed;
PL3 a store is made whole or not at all, and one an interrupted launch left
    before §130 -- nothing in it -- is made again;
PL4 `prepare_store` never raises: what the store or the import throws is
    named, and the launch goes on;
PL5 only a providers file is imported and deleted: every entry names a key,
    a URL or a flag; an empty file is left alone; a BOM is read;
PL6 a passphrase store made after the keystore failed to answer does not
    ask the keystore again;
PL7 a row that does not decrypt is named as that, at launch and in
    /providers, not as a store that was not unlocked.

Every test runs against `isolate_provider_store`'s store path and its
keystore in memory; none reaches the real one.
"""

import json
import os
import sqlite3

import pytest

import credentials
import provider_store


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


def _reopen():
    """What the next launch sees: nothing held in memory."""
    provider_store.close_all()


def _legacy(path, data, *, bom=False):
    raw = json.dumps(data).encode("utf-8")
    path.write_bytes((b"\xef\xbb\xbf" if bom else b"") + raw)
    return str(path)


def _move_key(source, target):
    """Copy *source*'s sealed key onto *target*'s row: a row changed or
    moved, whose key now fails its tag."""
    with sqlite3.connect(provider_store.store_path()) as conn:
        nonce, ct = conn.execute(
            "SELECT key_nonce, key_ct FROM providers WHERE name=?",
            (source,)).fetchone()
        conn.execute("UPDATE providers SET key_nonce=?, key_ct=? "
                     "WHERE name=?", (nonce, ct, target))


def _store_folder_names():
    return sorted(os.listdir(os.path.dirname(provider_store.store_path())))


# ===========================================================================
# ---- PL1: one bad row loses its own key --------------------------------------
# ===========================================================================

class TestOneBadRowLosesItsOwnKey:

    def test_the_other_rows_keep_theirs(self, keystore, caplog):
        provider_store.create()
        provider_store.put("A", {"API_URL": "a"}, key="key-of-a")
        provider_store.put("B", {"API_URL": "b"}, key="key-of-b")
        _move_key("A", "B")
        listed = provider_store.entries()
        assert listed["A"] == {"API_URL": "a", "API_KEY": "key-of-a"}
        assert listed["B"] == {"API_URL": "b", "API_KEY": "",
                               provider_store.KEY_UNREADABLE: True}
        assert "B's key in the provider store does not decrypt" in caplog.text

    def test_a_row_whose_settings_do_not_parse_refuses_its_key(self, keystore):
        """With schema v2 binding `fields` into the row AAD, corrupting or
        tampering with `fields` must invalidate the key's GCM tag rather than
        handing out the secret under missing/altered settings, while other
        rows stay unaffected."""
        provider_store.create()
        provider_store.put("A", {"API_URL": "a"}, key="key-of-a")
        provider_store.put("B", {"API_URL": "b"}, key="key-of-b")
        with sqlite3.connect(provider_store.store_path()) as conn:
            conn.execute("UPDATE providers SET fields='{not json' "
                         "WHERE name='B'")
        listed = provider_store.entries()
        assert listed["B"] == {"API_KEY": "", provider_store.KEY_UNREADABLE: True}
        assert listed["A"]["API_KEY"] == "key-of-a"

    def test_a_launch_with_an_old_file_beside_a_bad_row_goes_on(
            self, store_mode, keystore, tmp_path, monkeypatch):
        """The audit's crash loop: the import read every key, the bad row
        raised, and every launch ended there."""
        credentials.prepare_store(ask=None)
        provider_store.put("A", {"API_URL": "a"}, key="key-of-a")
        provider_store.put("B", {"API_URL": "b"}, key="key-of-b")
        _move_key("A", "B")
        _reopen()
        old = _legacy(tmp_path / "providers.json",
                      {"OPENAI": {"API_URL": "https://api/v1",
                                  "API_KEY": "sk-1"}})
        monkeypatch.setattr(credentials, "legacy_files", lambda: [old])
        (line,) = credentials.prepare_store(ask=None)
        assert line.startswith(f"[providers] imported 1 of 1 from {old}.")
        assert "the stored key of B does not decrypt" in line
        assert "the file is kept" in line and os.path.exists(old)
        assert credentials.store_problem() is None
        assert credentials.load_provider_data()["OPENAI"]["API_KEY"] == "sk-1"

    def test_a_file_naming_the_bad_row_does_not_write_over_it(
            self, store_mode, keystore, tmp_path):
        """The owner's rule: the bad row loses its key, the user enters it
        again, and the file is kept until then -- not quietly re-imported."""
        credentials.prepare_store(ask=None)
        provider_store.put("A", {"API_URL": "a"}, key="key-of-a")
        provider_store.put("B", {"API_URL": "b"}, key="key-of-b")
        _move_key("A", "B")
        old = _legacy(tmp_path / "providers.json", {
            "B": {"API_URL": "b", "API_KEY": "key-of-b"},
            "C": {"API_URL": "c", "API_KEY": "key-of-c"},
            "A": {"API_URL": "a", "API_KEY": "another"}})
        (line,) = credentials.migrate_legacy([old])
        assert "imported 1 of 3" in line
        assert "A differ from what the store already holds, and" in line
        assert "the stored key of B does not decrypt" in line
        assert os.path.exists(old)
        listed = provider_store.entries()
        assert listed["B"][provider_store.KEY_UNREADABLE] is True
        assert listed["C"]["API_KEY"] == "key-of-c"
        assert listed["A"]["API_KEY"] == "key-of-a"

    def test_once_the_key_is_entered_again_the_file_goes(
            self, store_mode, keystore, tmp_path):
        credentials.prepare_store(ask=None)
        provider_store.put("A", {"API_URL": "a"}, key="key-of-a")
        provider_store.put("B", {"API_URL": "b"}, key="key-of-b")
        _move_key("A", "B")
        old = _legacy(tmp_path / "providers.json",
                      {"B": {"API_URL": "b", "API_KEY": "key-of-b"}})
        credentials.migrate_legacy([old])
        credentials.update_provider("B", {"API_URL": "b"}, key="key-of-b")
        (line,) = credentials.migrate_legacy([old])
        assert "moved 0 providers" in line and not os.path.exists(old)

    def test_the_marker_and_has_key_are_not_fields(self):
        assert credentials._plain_fields({
            "API_URL": "u", "API_KEY": "k", "has_key": True,
            provider_store.KEY_UNREADABLE: True,
            "is_v1_compatible": True}) == {"API_URL": "u",
                                           "is_v1_compatible": True}

    def test_the_marker_is_never_written_as_a_field(self, keystore):
        provider_store.create()
        provider_store.put("X", {"API_URL": "u",
                                 provider_store.KEY_UNREADABLE: True,
                                 "has_key": True}, key="k")
        assert provider_store.entries()["X"] == {"API_URL": "u",
                                                 "API_KEY": "k"}


# ===========================================================================
# ---- PL7: named as what it is ------------------------------------------------
# ===========================================================================

class TestABadRowIsNamedAsOne:

    def test_the_launch_says_it_does_not_decrypt(self, store_mode, keystore):
        credentials.prepare_store(ask=None)
        provider_store.put("A", {"API_URL": "a"}, key="key-of-a")
        provider_store.put("B", {"API_URL": "b"}, key="key-of-b")
        _move_key("A", "B")
        (issue,) = credentials.provider_startup_issues("B")
        assert "B's key in" in issue and "does not decrypt" in issue
        assert "/providers" in issue
        assert "not unlocked" not in issue and "not open" not in issue
        assert credentials.provider_startup_issues("A") == []

    def test_the_picker_row_says_so(self):
        from tui.app import _provider_row

        row = _provider_row("B", {"API_URL": "b", "API_KEY": "",
                                  provider_store.KEY_UNREADABLE: True}, False)
        assert row.endswith("key does not decrypt")
        assert _provider_row("C", {"API_URL": "c", "API_KEY": ""},
                             False).endswith("no key")


# ===========================================================================
# ---- PL2: two first launches at once -----------------------------------------
# ===========================================================================

def _a_winner_appears(monkeypatch):
    """Another launch makes, fills and publishes its store while this one is
    building its own. Injected at `_create_file`, which this launch calls
    whether it builds under a temporary name or (before §130) the real one."""
    real = provider_store._create_file
    made = []

    def create_file(path):
        if made:
            real(path)
            return
        made.append(path)
        real(path)
        provider_store.create()
        provider_store.put("OPENAI", {"API_URL": "u"}, key="sk-winner")
        provider_store.close_all()

    monkeypatch.setattr(provider_store, "_create_file", create_file)


class TestTheLoserOpensTheWinnersStore:

    def test_create_says_another_launch_made_it(self, keystore, monkeypatch):
        _a_winner_appears(monkeypatch)
        with pytest.raises(provider_store.StoreExists,
                           match="another launch"):
            provider_store.create()
        assert len(keystore.entries) == 1, "the loser's key was not removed"
        assert _store_folder_names() == ["providers.db"]
        provider_store.open_store()
        assert provider_store.entries()["OPENAI"]["API_KEY"] == "sk-winner"

    def test_the_launch_opens_the_winners(self, store_mode, keystore,
                                          monkeypatch):
        _a_winner_appears(monkeypatch)
        assert credentials.prepare_store(ask=None) == []
        assert credentials.store_problem() is None
        assert credentials.load_provider_data()["OPENAI"]["API_KEY"] == \
            "sk-winner"

    def test_a_passphrase_loser_opens_the_winners_too(self, store_mode,
                                                     no_keystore, monkeypatch):
        real = provider_store._create_file
        made = []

        def create_file(path):
            if not made:
                made.append(path)
                real(path)
                provider_store.create("the winner's words")
                provider_store.close_all()
                return
            real(path)

        answers = iter(["the loser's words", "the loser's words",
                        "the winner's words"])
        monkeypatch.setattr(provider_store, "_create_file", create_file)
        assert credentials.prepare_store(ask=lambda p: next(answers)) == []
        assert provider_store.is_open()


# ===========================================================================
# ---- PL3: whole or not at all ------------------------------------------------
# ===========================================================================

class _FailsToFill:
    """A connection whose INSERT fails -- a full disk, or a launch killed
    between making the file and writing what opens it."""

    def __init__(self, conn):
        self._conn = conn

    def execute(self, *args):
        return self._conn.execute(*args)

    def executemany(self, *args):
        raise sqlite3.OperationalError("database or disk is full")

    def close(self):
        self._conn.close()


class TestAStoreIsMadeWholeOrNotAtAll:

    def test_an_interrupted_create_leaves_nothing(self, keystore,
                                                  monkeypatch):
        real = provider_store._connect
        monkeypatch.setattr(provider_store, "_connect",
                            lambda path: _FailsToFill(real(path)))
        with pytest.raises(sqlite3.OperationalError):
            provider_store.create()
        assert not provider_store.exists()
        assert _store_folder_names() == []
        assert keystore.entries == {}
        monkeypatch.setattr(provider_store, "_connect", real)
        assert provider_store.create() == provider_store.UNLOCK_KEYSTORE

    def test_a_partial_store_from_before_is_made_again(self, store_mode,
                                                       keystore):
        """What a create killed before §130 left: the file and its tables,
        and no row saying how it unlocks."""
        provider_store._create_file(provider_store.store_path())
        provider_store._connect(provider_store.store_path()).close()
        assert provider_store.is_partial()
        assert credentials.prepare_store(ask=None) == []
        assert credentials.store_problem() is None
        assert provider_store.unlock_method() == provider_store.UNLOCK_KEYSTORE

    def test_a_store_holding_providers_is_never_discarded(self, keystore):
        provider_store._create_file(provider_store.store_path())
        with sqlite3.connect(provider_store.store_path()) as conn:
            for statement in provider_store._SCHEMA:
                conn.execute(statement)
            conn.execute("INSERT INTO providers (name, fields) "
                         "VALUES ('OPENAI', '{}')")
        assert not provider_store.is_partial()
        with pytest.raises(provider_store.StoreError, match="it is kept"):
            provider_store.discard_partial()
        assert provider_store.exists()

    def test_a_filesystem_with_no_hard_links_still_gets_a_store(
            self, keystore, monkeypatch):
        def no_links(source, target):
            raise PermissionError(1, "Operation not permitted")

        monkeypatch.setattr(provider_store.os, "link", no_links)
        assert provider_store.create() == provider_store.UNLOCK_KEYSTORE
        assert _store_folder_names() == ["providers.db"]
        _reopen()
        provider_store.open_store()

    def test_with_no_hard_links_a_winner_is_still_not_replaced(
            self, keystore, monkeypatch):
        def no_links(source, target):
            raise PermissionError(1, "Operation not permitted")

        monkeypatch.setattr(provider_store.os, "link", no_links)
        _a_winner_appears(monkeypatch)
        with pytest.raises(provider_store.StoreExists):
            provider_store.create()
        provider_store.open_store()
        assert provider_store.entries()["OPENAI"]["API_KEY"] == "sk-winner"

    def test_a_made_store_is_not_partial(self, keystore):
        provider_store.create()
        assert not provider_store.is_partial()
        assert not provider_store.is_partial(
            os.path.join(os.path.dirname(provider_store.store_path()),
                         "absent.db"))


# ===========================================================================
# ---- PL4: the launch never raises --------------------------------------------
# ===========================================================================

class TestTheLaunchNeverRaises:

    def test_a_file_that_is_not_a_database(self, store_mode, keystore):
        path = provider_store.store_path()
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "wb") as handle:
            handle.write(b"this is not a database at all, not even close" * 4)
        (line, *_rest) = credentials.prepare_store(ask=None)
        assert "could not be opened (DatabaseError" in line
        assert "AGENT_PROVIDERS_FILE" in credentials.store_problem()
        assert os.path.exists(path)

    def test_a_file_that_is_not_a_database_is_not_held_open(self, keystore):
        """The connection a failed schema leaves is closed: on Windows an
        open one kept the user from deleting the file until the harness
        quit (WinError 32)."""
        path = provider_store.store_path()
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "wb") as handle:
            handle.write(b"this is not a database at all, not even close" * 4)
        with pytest.raises(sqlite3.DatabaseError):
            provider_store._connect(path)
        os.remove(path)
        assert not provider_store.exists()

    def test_a_keystore_entry_that_is_not_a_key(self, store_mode, keystore):
        provider_store.create()
        (account,) = keystore.entries
        keystore.entries[account] = "abcde"
        _reopen()
        (line,) = credentials.prepare_store(ask=None)
        assert "is not a key" in line
        assert credentials.store_problem() is not None

    def test_an_import_that_fails_part_way_keeps_the_file(
            self, store_mode, keystore, tmp_path, monkeypatch):
        credentials.prepare_store(ask=None)

        def full(*args, **kwargs):
            raise sqlite3.OperationalError("database or disk is full")

        monkeypatch.setattr(provider_store, "put", full)
        old = _legacy(tmp_path / "providers.json",
                      {"OPENAI": {"API_URL": "u", "API_KEY": "sk-1"}})
        monkeypatch.setattr(credentials, "legacy_files", lambda: [old])
        _reopen()
        (line,) = credentials.prepare_store(ask=None)
        assert f"could not import {old}" in line
        assert "OperationalError: database or disk is full" in line
        assert "the next launch tries again" in line
        assert os.path.exists(old)

    def test_a_sign_in_that_will_not_move_keeps_the_file(
            self, store_mode, keystore, tmp_path, monkeypatch):
        credentials.prepare_store(ask=None)
        old = _legacy(tmp_path / "providers.json",
                      {"OPENAI": {"API_URL": "u", "API_KEY": "sk-1"}})
        (tmp_path / "chatgpt_auth.json").write_text("{}", encoding="utf-8")

        def refused(source, target):
            raise PermissionError(13, "in use", source)

        monkeypatch.setattr(credentials.shutil, "move", refused)
        (line,) = credentials.migrate_legacy([old])
        assert "could not import" in line and "PermissionError" in line
        assert os.path.exists(old)

    def test_one_failing_file_does_not_stop_the_next(
            self, store_mode, keystore, tmp_path, monkeypatch):
        credentials.prepare_store(ask=None)
        first = tmp_path / "first"
        second = tmp_path / "second"
        first.mkdir()
        second.mkdir()
        bad = _legacy(first / "providers.json",
                      {"OPENAI": {"API_URL": "u", "API_KEY": "sk-1"}})
        good = _legacy(second / "providers.json",
                       {"GROQ": {"API_URL": "g", "API_KEY": "gk"}})
        real_put = provider_store.put

        def put(name, fields, **kwargs):
            if name == "OPENAI":
                raise sqlite3.OperationalError("database is locked")
            return real_put(name, fields, **kwargs)

        monkeypatch.setattr(provider_store, "put", put)
        lines = credentials.migrate_legacy([bad, good])
        assert len(lines) == 2
        assert "could not import" in lines[0] and os.path.exists(bad)
        assert "moved 1 provider" in lines[1] and not os.path.exists(good)


# ===========================================================================
# ---- PL5: only a providers file is imported and deleted ----------------------
# ===========================================================================

class TestOnlyAProvidersFileIsImported:

    def test_another_programs_file_is_left_alone(self, store_mode, keystore,
                                                 tmp_path):
        credentials.prepare_store(ask=None)
        old = _legacy(tmp_path / "providers.json",
                      {"unrelated-tool": {"some": "data", "value": 42}})
        (line,) = credentials.migrate_legacy([old])
        assert "is not a providers file this harness wrote" in line
        assert os.path.exists(old)
        assert provider_store.entries() == {}

    def test_one_foreign_entry_keeps_the_whole_file(self, store_mode,
                                                    keystore, tmp_path):
        credentials.prepare_store(ask=None)
        old = _legacy(tmp_path / "providers.json", {
            "OPENAI": {"API_URL": "u", "API_KEY": "sk-1"},
            "settings": {"theme": "dark"}})
        (line,) = credentials.migrate_legacy([old])
        assert "nothing in it is imported" in line and os.path.exists(old)
        assert provider_store.entries() == {}

    def test_an_entry_that_is_not_an_object_keeps_the_file(
            self, store_mode, keystore, tmp_path):
        credentials.prepare_store(ask=None)
        old = _legacy(tmp_path / "providers.json", {
            "OPENAI": {"API_URL": "u", "API_KEY": "sk-1"}, "note": "text"})
        (line,) = credentials.migrate_legacy([old])
        assert "nothing in it is imported" in line and os.path.exists(old)
        assert provider_store.entries() == {}

    def test_an_empty_file_is_left_and_not_mentioned(self, store_mode,
                                                     keystore, tmp_path):
        credentials.prepare_store(ask=None)
        old = _legacy(tmp_path / "providers.json", {})
        assert credentials.migrate_legacy([old]) == []
        assert os.path.exists(old)

    @pytest.mark.parametrize("entry", [
        {"API_KEY": "sk-1"}, {"API_URL": "u"}, {"is_v1_compatible": True},
        {"supports_stream_usage": False}])
    def test_each_provider_key_makes_an_entry_a_providers(
            self, store_mode, keystore, tmp_path, entry):
        credentials.prepare_store(ask=None)
        old = _legacy(tmp_path / "providers.json", {"X": entry})
        (line,) = credentials.migrate_legacy([old])
        assert "moved 1 provider" in line and not os.path.exists(old)

    def test_a_file_saved_with_a_bom_is_imported(self, store_mode, keystore,
                                                 tmp_path):
        credentials.prepare_store(ask=None)
        old = _legacy(tmp_path / "providers.json",
                      {"OPENAI": {"API_URL": "u", "API_KEY": "sk-1"}},
                      bom=True)
        (line,) = credentials.migrate_legacy([old])
        assert "moved 1 provider" in line and not os.path.exists(old)
        assert provider_store.entries()["OPENAI"]["API_KEY"] == "sk-1"

    def test_a_named_file_saved_with_a_bom_is_read(self, tmp_path,
                                                   monkeypatch):
        named = _legacy(tmp_path / "mine.json",
                        {"OPENAI": {"API_URL": "u", "API_KEY": "sk-1"}},
                        bom=True)
        monkeypatch.setattr(credentials, "LLM_PROVIDERS_FILE", named)
        assert credentials.load_credentials("OPENAI") == ("sk-1", "u")


# ===========================================================================
# ---- PL6: one deadline, not two ----------------------------------------------
# ===========================================================================

class _CountsAndRefuses(provider_store.Keystore):
    name = "a refusing keystore"
    sets = 0

    def get(self, account):
        return None

    def set(self, account, value):
        type(self).sets += 1
        raise provider_store.KeystoreUnavailable("refused")


class TestAPassphraseStoreAsksTheKeystoreOnce:

    def test_the_second_create_skips_the_keystore(self, store_mode,
                                                  monkeypatch):
        refusing = _CountsAndRefuses()
        _CountsAndRefuses.sets = 0
        monkeypatch.setattr(provider_store, "keystore_factory",
                            lambda: refusing)
        answers = iter(["chosen words!", "chosen words!"])
        assert credentials.prepare_store(ask=lambda p: next(answers)) == []
        assert provider_store.unlock_method() == \
            provider_store.UNLOCK_PASSPHRASE
        assert _CountsAndRefuses.sets == 1

    def test_create_without_the_keystore_never_calls_it(self, monkeypatch):
        def no_call():
            raise AssertionError("the keystore was asked")

        monkeypatch.setattr(provider_store, "keystore_factory", no_call)
        assert provider_store.create("chosen words!", use_keystore=False) == \
            provider_store.UNLOCK_PASSPHRASE
