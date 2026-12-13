"""
test_skill_usage.py

ROADMAP_v4 §155 (SU1-SU6): the skill usage ledger. What a line holds and
never holds, where it is written and how (0600, no link followed), that a
write failure never breaks a use, the 1 MiB rotation keeping one old file,
the reader's tolerance of torn lines, the summary's suggestions, and the
three call sites: `load_skill` (through the registry's `memory`
injection) and `/skill` in both shells.
"""

import json
import logging
import os
import stat
import types
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest

from skills import usage

NOW = datetime(2026, 12, 13, 12, 0, tzinfo=UTC)


def _skill(name="tidy", tier="user", category="", description="tidies"):
    return types.SimpleNamespace(name=name, tier=tier, category=category,
                                 description=description,
                                 additional_tools=[], body="BODY " + name)


def _lines(path):
    with open(path, encoding="utf-8") as f:
        return [json.loads(line) for line in f]


@pytest.fixture
def ledger(tmp_path):
    return str(tmp_path / "skill_usage.jsonl")


# ---- record ---------------------------------------------------------------

class TestRecord:
    def test_a_line_holds_name_tier_source_time_and_thread(self, ledger):
        thread = uuid4()
        assert usage.record("tidy", "user", "model", thread,
                            path=ledger, now=NOW)
        assert _lines(ledger) == [{
            "skill": "tidy", "tier": "user", "source": "model",
            "at": "2026-12-13T12:00:00+00:00", "thread": str(thread)}]

    def test_no_thread_is_null(self, ledger):
        usage.record("tidy", "user", "person", None, path=ledger, now=NOW)
        assert _lines(ledger)[0]["thread"] is None

    def test_record_use_reads_the_skill_and_tolerates_no_tier(self, ledger):
        usage.record_use(types.SimpleNamespace(name="bare"), "person",
                         path=ledger, now=NOW)
        assert _lines(ledger)[0]["tier"] == ""

    def test_lines_append(self, ledger):
        usage.record("a", "user", "model", path=ledger, now=NOW)
        usage.record("b", "user", "person", path=ledger, now=NOW)
        assert [line["skill"] for line in _lines(ledger)] == ["a", "b"]

    def test_an_unknown_source_is_a_caller_bug(self, ledger):
        with pytest.raises(ValueError):
            usage.record("a", "user", "subagent", path=ledger)

    @pytest.mark.skipif(os.name == "nt", reason="POSIX modes")
    def test_the_file_is_created_owner_only(self, ledger):
        old = os.umask(0o022)
        try:
            usage.record("a", "user", "model", path=ledger)
        finally:
            os.umask(old)
        assert stat.S_IMODE(os.stat(ledger).st_mode) == 0o600

    @pytest.mark.skipif(not hasattr(os, "O_NOFOLLOW"), reason="no O_NOFOLLOW")
    def test_a_link_at_the_path_is_not_followed(self, tmp_path, ledger):
        target = tmp_path / "elsewhere.txt"
        target.write_text("keep\n", encoding="utf-8")
        os.symlink(target, ledger)
        assert usage.record("a", "user", "model", path=ledger) is False
        assert target.read_text(encoding="utf-8") == "keep\n"

    def test_a_write_failure_is_logged_and_never_raised(self, tmp_path,
                                                        caplog):
        missing = str(tmp_path / "no-such-dir" / "skill_usage.jsonl")
        with caplog.at_level(logging.INFO, logger="skills.usage"):
            assert usage.record("a", "user", "model", path=missing) is False
        assert "Skill usage not recorded for 'a'" in caplog.text

    def test_the_default_path_sits_beside_the_database(self, monkeypatch,
                                                       tmp_path):
        import config
        monkeypatch.setattr(config, "DB_PATH",
                            str(tmp_path / "data" / "app.db"))
        assert usage.beside_database() == str(
            tmp_path / "data" / "skill_usage.jsonl")


# ---- rotation -------------------------------------------------------------

class TestRotation:
    def test_a_full_file_becomes_dot_one(self, ledger, monkeypatch):
        monkeypatch.setattr(usage, "MAX_BYTES", 200)
        for i in range(3):
            usage.record(f"s{i}", "user", "model", path=ledger, now=NOW)
        assert os.path.exists(ledger + ".1")
        assert os.path.getsize(ledger) < 200

    def test_only_one_old_file_is_kept(self, ledger, monkeypatch):
        monkeypatch.setattr(usage, "MAX_BYTES", 120)
        for i in range(12):
            usage.record(f"s{i}", "user", "model", path=ledger, now=NOW)
        assert not os.path.exists(ledger + ".2")
        assert os.path.exists(ledger + ".1")

    def test_the_reader_reads_both_files(self, ledger, monkeypatch):
        monkeypatch.setattr(usage, "MAX_BYTES", 200)
        for i in range(3):
            usage.record(f"s{i}", "user", "model", path=ledger,
                         now=NOW + timedelta(minutes=i))
        assert [u.skill for u in usage.read_all(ledger)] == ["s0", "s1", "s2"]


# ---- read_all -------------------------------------------------------------

class TestReadAll:
    def test_no_file_is_no_use(self, ledger):
        assert usage.read_all(ledger) == []

    def test_torn_and_foreign_lines_are_skipped(self, ledger):
        usage.record("good", "user", "model", path=ledger, now=NOW)
        with open(ledger, "a", encoding="utf-8") as f:
            f.write('{"skill": "bad", "tier": "user", "source": "x", '
                    '"at": "2026-12-13T12:00:00+00:00"}\n')
            f.write("not json\n")
            f.write('{"skill": "torn", "ti')
        assert [u.skill for u in usage.read_all(ledger)] == ["good"]

    def test_uses_come_back_oldest_first(self, ledger):
        usage.record("late", "user", "model", path=ledger, now=NOW)
        usage.record("early", "user", "model", path=ledger,
                     now=NOW - timedelta(days=1))
        assert [u.skill for u in usage.read_all(ledger)] == ["early", "late"]

    @pytest.mark.skipif(not hasattr(os, "symlink"), reason="no symlinks")
    def test_a_link_is_not_read(self, tmp_path, ledger):
        real = tmp_path / "real.jsonl"
        usage.record("x", "user", "model", path=str(real), now=NOW)
        os.symlink(real, ledger)
        assert usage.read_all(ledger) == []


# ---- summary --------------------------------------------------------------

def _use(skill, source="model", days_ago=0, thread="t1"):
    return usage.Use(skill=skill, tier="user", source=source,
                     at=NOW - timedelta(days=days_ago), thread=thread)


class TestSummary:
    def test_loads_and_activations_are_counted_apart(self):
        result = usage.summary(
            [_skill("a")],
            [_use("a"), _use("a", "person", thread="t2"), _use("a")],
            now=NOW)
        row, = result["rows"]
        assert (row.loads, row.activations, len(row.threads)) == (2, 1, 2)
        assert row.last_used == NOW

    def test_a_skill_no_line_names_is_never_used(self):
        result = usage.summary([_skill("a"), _skill("b")], [_use("a")],
                               now=NOW)
        assert result["never_used"] == ["b"]

    def test_a_removed_skill_keeps_its_row(self):
        result = usage.summary([], [_use("gone")], now=NOW)
        assert [r.name for r in result["rows"]] == ["gone"]

    def test_only_learned_skills_go_quiet(self):
        learned = _skill("old", tier="project", category="learned")
        plain = _skill("plain", tier="project", category="")
        result = usage.summary(
            [learned, plain],
            [_use("old", days_ago=31), _use("plain", days_ago=90)], now=NOW)
        assert result["quiet_learned"] == ["old"]

    def test_a_learned_skill_used_this_month_is_not_quiet(self):
        learned = _skill("new", tier="project", category="learned/web")
        result = usage.summary([learned], [_use("new", days_ago=29)],
                               now=NOW)
        assert result["quiet_learned"] == []

    def test_is_learned_covers_the_project_and_user_tiers(self):
        """§156: the owner chose to flag user-tier learned skills too."""
        assert usage.is_learned(_skill(tier="project", category="learned"))
        assert usage.is_learned(_skill(tier="user", category="learned"))
        assert not usage.is_learned(_skill(tier="harness",
                                           category="learned"))
        assert not usage.is_learned(_skill(tier="project",
                                           category="learnedx"))

    def test_rows_are_busiest_first(self):
        result = usage.summary([], [_use("a"), _use("b"), _use("b")],
                               now=NOW)
        assert [r.name for r in result["rows"]] == ["b", "a"]


class TestReportLines:
    def test_nothing_at_all(self):
        assert usage.report_lines([], [], now=NOW) == [
            "No skills discovered and no skill use recorded."]

    def test_never_used_is_only_a_suggestion(self):
        lines = usage.report_lines([_skill("a")], [], now=NOW)
        assert lines[0] == "No skill use recorded yet."
        assert "Never used (a suggestion, nothing is removed): a." in lines

    def test_a_row_names_both_counts(self):
        lines = usage.report_lines([_skill("a")],
                                   [_use("a"), _use("a", "person")], now=NOW)
        assert lines[1].startswith("  a: 1 / 1, last ")
        assert lines[1].endswith(", 1 thread(s)")


# ---- the call sites -------------------------------------------------------

class TestLoadSkill:
    def test_the_registry_hands_load_skill_its_memory(self):
        from tools.registry import registry
        assert "memory" in registry._injectable["load_skill"]

    def test_a_load_is_recorded_with_its_thread(self, monkeypatch,
                                                isolated_skill_usage):
        from core import config_loader
        from tools.builtin import load_skill
        monkeypatch.setattr(config_loader, "get_skill",
                            lambda name: _skill(name) if name == "a" else None)
        thread = uuid4()
        result = load_skill.run({"name": "a"},
                                memory=types.SimpleNamespace(thread_id=thread))
        assert result == {"result": "BODY a"}
        line, = _lines(isolated_skill_usage)
        assert (line["skill"], line["source"], line["thread"]) == (
            "a", "model", str(thread))

    def test_an_unknown_skill_records_nothing(self, monkeypatch,
                                              isolated_skill_usage):
        from core import config_loader
        from tools.builtin import load_skill
        monkeypatch.setattr(config_loader, "get_skill", lambda name: None)
        assert "error" in load_skill.run({"name": "zz"})
        assert not os.path.exists(isolated_skill_usage)

    def test_a_failed_write_still_returns_the_body(self, monkeypatch,
                                                   tmp_path):
        from core import config_loader
        from tools.builtin import load_skill
        monkeypatch.setattr(config_loader, "get_skill", lambda name: _skill())
        monkeypatch.setattr(usage, "ledger_path",
                            lambda: str(tmp_path / "missing" / "x.jsonl"))
        assert load_skill.run({"name": "tidy"}) == {"result": "BODY tidy"}


@pytest.fixture
def one_skill(mocker):
    from skills.manager import manager
    found = {"tidy": _skill()}
    mocker.patch.object(manager, "get", side_effect=found.get)
    mocker.patch.object(manager, "names", return_value=sorted(found))
    mocker.patch.object(manager, "all", return_value=found)
    mocker.patch.object(manager, "missing_tools", return_value=[])
    return manager


class TestCliShell:
    def _session(self, **kwargs):
        from cli_commands import ChatSession
        return ChatSession(provider_name="ANTHROPIC", model="m", **kwargs)

    def test_activation_is_recorded_once(self, one_skill,
                                         isolated_skill_usage):
        from cli_commands import run_command
        thread = uuid4()
        session = self._session(thread_id=thread)
        run_command(session, "/skill tidy")
        run_command(session, "/skill tidy")  # already active: no new use
        line, = _lines(isolated_skill_usage)
        assert (line["source"], line["thread"]) == ("person", str(thread))

    def test_usage_prints_the_report(self, one_skill, isolated_skill_usage,
                                     capsys):
        from cli_commands import run_command
        usage.record("tidy", "user", "model")
        run_command(self._session(), "/skill usage")
        out = capsys.readouterr().out
        assert "tidy: 1 / 0, last " in out
        assert "Activated" not in out


class TestTuiShell:
    def _app(self, thread=None):
        class _T:
            def __init__(self):
                self.system = []
                self.errors = []

            def write_system(self, text):
                self.system.append(text)

            def write_error(self, text):
                self.errors.append(text)

        return types.SimpleNamespace(_transcript=_T(), active_agent=None,
                                     active_skills=[], _session_thread=thread)

    def test_activation_is_recorded_with_the_thread(self, one_skill,
                                                    isolated_skill_usage):
        from skills.tui_commands import _cmd_skill
        thread = uuid4()
        _cmd_skill(self._app(thread), "tidy")
        line, = _lines(isolated_skill_usage)
        assert (line["skill"], line["source"], line["thread"]) == (
            "tidy", "person", str(thread))

    def test_usage_writes_the_report(self, one_skill, isolated_skill_usage):
        from skills.tui_commands import _cmd_skill
        app = self._app()
        _cmd_skill(app, "usage")
        assert app._transcript.system == [
            "No skill use recorded yet.\n"
            "Never used (a suggestion, nothing is removed): tidy."]
        assert app.active_skills == []
