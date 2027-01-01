"""
test_usage_export.py

`core/usage_export.py`: the file `--usage-json` writes when a chat run
ends, for the benchmark runner under `bench/`.
"""

import json
import os

import pytest

from core import usage_export, usage_view


def _ledger():
    ledger = usage_view.UsageLedger()
    ledger.add(usage_view.THREAD, "DEEPSEEK", "deepseek-chat",
               {"input_tokens": 100, "output_tokens": 20})
    # A call that reported no output count: it is a call, and it adds
    # nothing to output.
    ledger.add(usage_view.THREAD, "DEEPSEEK", "deepseek-chat",
               {"input_tokens": 50, "output_tokens": 0},
               unreported=("output_tokens",))
    ledger.add(usage_view.SUBAGENTS, "DEEPSEEK", "deepseek-chat",
               {"input_tokens": 5, "cache_read_tokens": 2,
                "output_tokens": 1})
    ledger.count_run(usage_view.SUBAGENTS)
    return ledger


class TestTheDocument:
    def test_counts_by_source_then_model(self):
        data = usage_export.document(_ledger(), "DEEPSEEK", "deepseek-chat",
                                     None)
        thread = data["sources"]["thread"]
        assert len(thread) == 1
        assert thread[0]["calls"] == 2
        assert thread[0]["totals"] == {"input_tokens": 150,
                                       "output_tokens": 20}
        assert thread[0]["reported"] == {"input_tokens": 2,
                                         "output_tokens": 1}
        assert data["runs"] == {"subagents": 1}

    def test_a_count_no_call_reported_is_absent_not_zero(self):
        data = usage_export.document(_ledger(), "P", "m", None)
        assert "cache_read_tokens" not in data["sources"]["thread"][0]["totals"]
        assert data["sources"]["subagents"][0]["totals"][
            "cache_read_tokens"] == 2

    def test_no_ledger_is_an_empty_report(self):
        data = usage_export.document(None, "", "", None)
        assert data["sources"] == {} and data["runs"] == {}
        assert data["format"] == usage_export.FORMAT


class TestThePath:
    def test_a_new_path_in_a_real_folder_is_accepted(self, tmp_path):
        assert usage_export.check_path(str(tmp_path / "u.json")) is None

    def test_an_existing_file_is_refused(self, tmp_path):
        target = tmp_path / "u.json"
        target.write_text("x", encoding="utf-8")
        assert "will not replace" in usage_export.check_path(str(target))

    def test_a_missing_folder_is_refused(self, tmp_path):
        problem = usage_export.check_path(str(tmp_path / "no" / "u.json"))
        assert "folder does not exist" in problem

    def test_an_empty_path_is_refused(self):
        assert usage_export.check_path("  ")


class TestTheWrite:
    def test_writes_a_private_new_file(self, tmp_path):
        target = tmp_path / "u.json"
        assert usage_export.write(target, _ledger(), "P", "m", "abc")
        data = json.loads(target.read_text(encoding="utf-8"))
        assert data["thread_id"] == "abc"
        if os.name == "posix":
            assert (target.stat().st_mode & 0o777) == 0o600

    def test_never_replaces_a_file_that_appeared_meanwhile(self, tmp_path):
        target = tmp_path / "u.json"
        target.write_text("someone else's", encoding="utf-8")
        assert not usage_export.write(target, _ledger(), "P", "m", None)
        assert target.read_text(encoding="utf-8") == "someone else's"

    @pytest.mark.skipif(not hasattr(os, "symlink") or os.name != "posix",
                        reason="symlinks as an ordinary user: POSIX")
    def test_never_writes_through_a_link(self, tmp_path):
        victim = tmp_path / "victim.txt"
        victim.write_text("keep", encoding="utf-8")
        link = tmp_path / "u.json"
        link.symlink_to(victim)
        assert not usage_export.write(link, _ledger(), "P", "m", None)
        assert victim.read_text(encoding="utf-8") == "keep"

    def test_the_sink_writes_an_empty_report_before_a_session(self, tmp_path):
        sink = usage_export.UsageSink(str(tmp_path / "u.json"))
        assert sink.write()
        assert json.loads((tmp_path / "u.json").read_text())["sources"] == {}
