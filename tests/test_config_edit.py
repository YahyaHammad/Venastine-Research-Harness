"""
test_config_edit.py

Batch 84. The catalogue behind `/config`, the round-trip writer under it,
and the relaunch that applies a write.

THE LIVE `config.yaml` IS NEVER WRITTEN HERE. Every test that writes
redirects `config_schema.CONFIG_PATH` at a copy in tmp_path first, and
`test_the_shipped_file_is_untouched` is what notices a slip: it holds every
scalar in the live file against the model this process bound at import, and
those two disagree only if something in the run wrote the real file.
"""

import os
import pathlib
import re
import shutil
import tempfile

import pytest

import config_edit
import config_schema
import main


def _copy_config(tmp_path, monkeypatch):
    """Point the module at a throwaway copy and hand back its path."""
    target = tmp_path / "config.yaml"
    shutil.copyfile(config_schema.CONFIG_PATH, target)
    monkeypatch.setattr(config_schema, "CONFIG_PATH", str(target))
    return target


def _read(path) -> str:
    return open(path, encoding="utf-8", newline="").read()


def _settable_scalars() -> list:
    """The rows the round-trip sweep walks.

    ONE DEFINITION, because `test_the_documented_settable_scalar_count_
    is_the_one_the_test_walks` compares a figure in `docs/ARCHITECTURE.md`
    against this, and a second copy of the predicate would let that gate
    pass while the sentence described a different set of rows.
    """
    return [row for row in config_edit.catalogue()
            if row.settable and row.kind != "pair"]


def _scalarise(text: str, key: str) -> str:
    """`key:` and its indented block replaced by `key: off`.

    A table flattened by hand, which is what a half-finished edit or an
    editor's block-delete leaves. DROPPING THE CHILDREN MATTERS: leaving
    them indented under a scalar is a YAML syntax error, which is a
    DIFFERENT one of the four shapes, and the point of this one is the
    second subscript.
    """
    out, skipping = [], False
    for line in text.split("\n"):
        if line.startswith(key + ":"):
            out.append(key + ": off")
            skipping = True
            continue
        if skipping:
            if line.startswith(" ") or not line.strip():
                continue
            skipping = False
        out.append(line)
    return "\n".join(out)


class TestTheCatalogueCoversTheFile:
    """What `/config` offers has to be what `config.yaml` holds.

    A name missing here is a value nobody can reach from the shell; a name
    here that the file does not have is a row that fails when chosen.
    """

    def test_every_key_is_addressable_exactly_once(self):
        names = [row.name for row in config_edit.catalogue()]
        assert len(names) == len(set(names)), "a name is offered twice"
        fields = set(config_schema.HarnessConfig.model_fields)
        top = {name for name in names if "." not in name}
        assert top == fields, (
            "the catalogue and the schema disagree about the top-level keys")

    def test_the_tools_are_expanded_AND_listed(self):
        """One word for each tool (ROADMAP_v4 §177, CV4), a row for each, and
        a row for the table. Batch 87 gave the table its own: expanding it
        and emitting nothing for it meant asking about it answered "is not a
        key in config.yaml", which was false."""
        rows = {row.name: row for row in config_edit.catalogue()}
        assert rows["tools"].kind == "table"
        assert not rows["tools"].settable, "a whole table is not settable"
        assert rows["tools"].authority
        from security.permissions import APPROVAL_BY_SHELL_MODE

        tools = list(config_schema.ToolsModel.model_fields)
        assert len(tools) == 34
        for tool in tools:
            choices = rows[f"tools.{tool}"].choices
            assert ("ask" in choices) is (tool not in APPROVAL_BY_SHELL_MODE)
            assert {"disabled", "allowed"} <= set(choices)

    def test_the_order_is_the_files_order(self):
        """Not alphabetical. The schema declares fields in the order the
        document writes them, under the same section banners, so browsing
        the panel walks the file rather than interleaving the sandbox with
        the scholar lookup."""
        top = [row.name for row in config_edit.catalogue()
               if "." not in row.name]
        expected = list(config_schema.HarnessConfig.model_fields)
        assert top == expected

    def test_every_authority_key_has_a_sentence(self):
        """The gate is a modal that says what the key PERMITS, so a key
        without a sentence is a key with no working gate. Both directions:
        a sentence for something that is not an authority key would be a
        warning shown where it does not belong."""
        assert (set(config_edit.AUTHORITY_EFFECT)
                == set(config_schema.HARNESS_AUTHORITY_KEYS))

    def test_the_authority_rows_are_the_authority_keys(self):
        marked = {row.name for row in config_edit.catalogue() if row.authority}
        expected = set(config_schema.HARNESS_AUTHORITY_KEYS)
        leaves = {name for name in marked if "." in name}
        assert len(leaves) == 34, "one word for each tool"
        assert marked - leaves == expected

    def test_every_settings_override_names_something_real(self):
        """The one table in this module that is hand-written, so it is the
        one that can drift. A stale entry makes `/config` report the wrong
        winner, quietly, which is worse than not reporting one."""
        from core.config_loader import (
            _KNOWN_SETTINGS,
            _NESTED_SETTINGS,
        )

        fields = set(config_schema.HarnessConfig.model_fields)
        for field, path in config_edit.settings_overrides().items():
            assert field in fields, f"{field} is not a config.yaml key"
            section, _, key = path.partition(".")
            if key:
                assert section in _NESTED_SETTINGS, path
                assert key in _NESTED_SETTINGS[section], path
            else:
                assert section in _KNOWN_SETTINGS, path

    def test_the_env_overrides_are_marked(self):
        marked = {row.name: row.environment_variable
                  for row in config_edit.catalogue()
                  if row.environment_variable}
        expected = {key.lower(): variable
                    for key, variable in config_schema.ENV_OVERRIDES.items()}
        assert marked == expected

    def test_a_key_with_two_masters_names_both(self):
        """Batch 87. `default_model` loses to `$AGENT_MODEL` AND to
        `settings.json default_model`, and an `if/elif` reported only the
        first -- so the tier that arrives with a directory you cloned was
        the one never mentioned."""
        row = config_edit.find("default_model")
        assert row.environment_variable == "AGENT_MODEL"
        assert row.settings_key == "default_model"
        assert "$AGENT_MODEL" in row.outranked_by
        assert "settings.json default_model" in row.outranked_by

    def test_uppercase_key_names_work_in_authority_key_explain_and_propose(self):
        assert config_edit.authority_key("HOST_COMMANDS") == "host_commands"
        assert config_edit.authority_key("ALLOW_HOST_BACKEND") == "host_commands"
        assert config_edit.authority_key("TOOL_PERMISSIONS.SHELL") == "tools"
        assert config_edit.explain("HOST_COMMANDS") == config_edit.explain("host_commands")
        assert config_edit.explain("WORKSPACE_DIR") == config_edit.explain("workspace_dir")
        assert config_edit.propose("MAX_OUTPUT_TOKENS", 18000).name == "max_output_tokens"
        assert config_edit.propose("MAX_TOKENS", 18000).name == "max_output_tokens"


class TestTheDescriptionsComeFromTheSchema:
    """Generated, not written down. 132 rows and one function, so a range
    that changes in `config_schema.py` changes what `/config` offers with
    no second copy to update."""

    def test_a_closed_vocabulary_lists_its_words(self):
        assert config_edit.find("shell_approval_mode").values == (
            "always | tiered | classified | contained | never")
        assert config_edit.find("compaction_strategy").values == (
            "rederive | chain")

    def test_a_bool_is_true_or_false(self):
        assert config_edit.find("ensemble_mode").values == "true | false"
        assert config_edit.find("tools.shell").values == (
            "allowed | disabled")

    def test_the_ranges_are_read_off_the_constraints(self):
        assert config_edit.find("max_output_tokens").values == (
            "whole number, above 0")
        assert config_edit.find("max_injected_memories").values == (
            "whole number, 0 or more")
        assert config_edit.find("compaction_trigger_fraction").values == (
            "number from 0 to 1")

    def test_a_closed_range_and_a_non_empty_text_say_so(self):
        """#213's two shapes, read off the constraints like the rest: the
        panel offers what the schema now refuses, not a lax `int` or `text`."""
        assert config_edit.find("db_path").values == "text, not empty"
        assert config_edit.find("workspace_dir").values == "text"

    def test_a_table_says_so_and_its_entries_are_what_is_set(self):
        for name in config_schema.ENTRY_TABLES:
            row = config_edit.find(name)
            assert row.kind == "table"
            assert not row.settable
        assert config_edit.find("compaction_target_ratios.3").settable

    def test_the_model_pairs_take_the_critic_grammar(self):
        for name in ("critic_model", "embedder_model", "fallback_model"):
            row = config_edit.find(name)
            assert row.kind == "pair"
            assert row.settable


class TestTypedTextBecomesAValue:
    def test_a_string_field_takes_its_text_verbatim(self):
        """The reason this is not one `yaml.load` call. The shipped image
        tag has a colon in it, and a parser asked to guess would return a
        mapping for something nobody typed as one."""
        row = config_edit.find("sandbox_image")
        assert config_edit.parse_value(row, "python:3.13-slim") == (
            "python:3.13-slim")
        url = config_edit.find("scholar_api_url")
        assert config_edit.parse_value(url, "https://x.example/works?a=1") == (
            "https://x.example/works?a=1")

    def test_numbers_and_bools_parse_as_yaml(self):
        assert config_edit.parse_value(
            config_edit.find("max_output_tokens"), "18000") == 18000
        assert config_edit.parse_value(
            config_edit.find("compaction_trigger_fraction"), "0.5") == 0.5
        assert config_edit.parse_value(
            config_edit.find("ensemble_mode"), "true") is True

    def test_quotes_are_how_an_empty_string_is_typed(self):
        """`scholar_mailto` ships as `''`, so putting it back has to be
        expressible. Under the verbatim rule alone, `""` would set the
        two-character string `""` and the key meant to carry an email
        address would carry a pair of quotes."""
        row = config_edit.find("scholar_mailto")
        assert config_edit.parse_value(row, '""') == ""
        assert config_edit.parse_value(row, "''") == ""
        assert config_edit.parse_value(row, '"a@b.org"') == "a@b.org"
        # And a value that merely CONTAINS a quote is left alone.
        assert config_edit.parse_value(row, 'a"b') == 'a"b'

    def test_off_clears_an_optional(self):
        row = config_edit.find("effort")
        assert config_edit.parse_value(row, "off") is None
        assert config_edit.parse_value(row, "null") is None
        assert config_edit.parse_value(row, "high") == "high"

    def test_an_empty_value_says_what_the_key_takes(self):
        with pytest.raises(ValueError, match="whole number, above 0"):
            config_edit.parse_value(config_edit.find("max_output_tokens"), "   ")


class TestTheRoundTripIsLossless:
    """The write path's whole claim. `config.yaml` is 845 lines of which
    most are the comments saying what each value does and which keys are
    AUTHORITY; a writer that reformatted them would make every change
    unreviewable."""

    def test_loading_and_dumping_reproduces_the_file(self):
        text, _ = config_edit.read_text()
        assert config_edit._dump(config_edit.document()) == text

    def test_setting_every_leaf_to_its_own_value_changes_nothing(self):
        """The path-resolution check, over the WHOLE catalogue rather than
        a sample. A leaf written to the wrong place shows up here as a
        diff."""
        text, _ = config_edit.read_text()
        tree = config_edit.document()
        touched = 0
        for row in _settable_scalars():
            *path, leaf = config_schema.address(row.name)
            node = tree
            for part in path:
                node = node[part]
            node[leaf] = node[leaf]
            touched += 1
        # 115 since batch 91: `model_call_max_retries` and
        # `model_call_retry_base_delay_s`. 120 since batch 94: the five
        # background-session limits (ROADMAP_v3 §49, SS12).
        # 128 since batch 95: the five session tools' permission flags, and
        # approvals fields for the three of them the shell mode does not
        # gate (SS11, SS16).
        # 142 since batch 102: the SSH backend's one authority flag and
        # its seven host scalars (ROADMAP_v3 §49 slice 4, SS46).
        # 143 since batch 111: `workspace_is_project` (TECHNICAL_DEBT 28).
        # 145 since batch 119: `compaction_min_headroom_tokens` and
        # `compaction_max_headroom_fraction`, which clamp the headroom the
        # trigger fraction names (TECHNICAL_DEBT 39).
        # 149 since image input merged into this branch: 146 from batch
        # 163 (`hf_oauth_client_id`, ROADMAP_v3 §79, HD5) and §81's
        # three -- `max_image_bytes`, and `view_image`'s flag in each tool
        # table (IM1, IM7).
        # 150 since batch 208: `mcp_max_event_bytes`, the ceiling mcp 2.3.0
        # puts on one Streamable HTTP event.
        # 152 since batch 221: `init_max_hub_chars` and
        # `init_diff_shown_lines`, /init's bounds on the existing hub (#226).
        # 156 since batch 239: ROADMAP_v3 §53's window and its three meter
        # ceilings (IO8, IO9). 158 since batch 240: fetch_url's two read
        # bounds, `fetch_max_html_mb` and `fetch_max_pdf_mb`. 168 since
        # batch 248: ROADMAP_v3 §56's ten `shell_classifier_*` keys.
        # 169 since batch 284: `model_call_read_timeout_s` (ROADMAP_v3
        # §102, MW2). 170 since batch 285: `report_style` (ROADMAP_v3
        # §110, AD2). 174 since batch 286: ROADMAP_v3 §113's
        # `wanted_sources_wait_s` and `research_unattended`, and
        # read_source's row in each tool table. 175 since batch 287:
        # `wanted_sources_retry_parallel` (§113, WT9). 176 since batch
        # 288: `scholar_retry_base_delay_s` (ROADMAP_v3 §107, OA3).
        # 181 since batch 307: the four `sandbox_*` container flags
        # (ROADMAP_v3 §132, CH5). 182 since batch 313:
        # `respect_robots_txt` (ROADMAP_v3 §136, RT2).
        # 186 since batch 322: ROADMAP_v3 §140 (CD6)'s four sandbox keys.
        # 187 since batch 323: `site_request_gap_s` (ROADMAP_v3
        # §107, OA2). 188 since batch 327: `preset` (ROADMAP_v3 §141, CP3).
        # 190 since batch 330: `file_link_escape` and `file_outside_warning`
        # (ROADMAP_v3 §142, LE2, LE4). 191 since batch 331:
        # `file_hook_write` (ROADMAP_v3 §143, HK2). 192:
        # `allow_unisolated_host_commands`. 201 since batch 351: ROADMAP_v3
        # §112's four `lineage_*` keys and `citations` in each tool table.
        # 203 since batch 355: `lineage_group_min_share` and
        # `lineage_group_min_works` (§112, LG14). 204 since batch 357:
        # `lineage_nearby_groups` (§112, LG18). 205 since batch 365:
        # `synthesis_outline` (§110, AD4). 207 since batch 368:
        # `plan_wider_queries` and `completeness_lineage` (§112, LG21). 208
        # since batch 370: `read_whole_sources` (§116, QA3). 209 since batch
        # 372: `read_pages_together` (§106, SO8). 210 since batch 374:
        # `recheck_conclusions` (§111, DG11).
        # 214 with ROADMAP_v4 §166's `plugins_enabled`, `plugin_marketplace`
        # and `plugin_tool_isolation` (PN10, PN11, PN25).
        # 212 with ROADMAP_v4 §177: one word for each tool where two tables
        # had 62 switches, three words for five switches, the retired SSH
        # keys gone, 16 of the 19 keys that only settings.json had, and the
        # ten entries of three fixed tables.
        # 214 with ROADMAP_v4 §165's `forget_memories` and `tools.forget`.
        assert touched == 214, f"{touched} settable scalars, expected 214"
        assert config_edit._dump(tree) == text

    def test_a_one_value_change_is_a_one_line_diff(self, tmp_path,
                                                   monkeypatch):
        _copy_config(tmp_path, monkeypatch)
        proposal = config_edit.propose("max_output_tokens", 18000)
        assert len(proposal.lines) == 1
        number, before, after = proposal.lines[0]
        assert before == "max_output_tokens: 32000"
        assert after == "max_output_tokens: 18000"

    def test_the_comments_survive_a_write(self, tmp_path, monkeypatch):
        target = _copy_config(tmp_path, monkeypatch)
        before = _read(target)
        proposal = config_edit.propose("max_output_tokens", 18000)
        config_edit.write(proposal.text, proposal.newline, expected=proposal.base)
        after = _read(target)
        assert after.count("# AUTHORITY --") == before.count("# AUTHORITY --")
        assert after.count("#") == before.count("#")
        assert len(after.split("\n")) == len(before.split("\n"))
        assert "max_output_tokens: 18000" in after

    def test_a_crlf_checkout_stays_crlf(self, tmp_path, monkeypatch):
        """`core.autocrlf=true` is how this repo is developed, so a
        worktree copy can be CRLF even where the index is LF. ruamel emits
        LF whatever it read, so a writer that did not put the convention
        back would rewrite all 845 lines to report a one-line change."""
        target = _copy_config(tmp_path, monkeypatch)
        text = _read(target)
        open(target, "w", encoding="utf-8", newline="").write(
            text.replace("\r\n", "\n").replace("\n", "\r\n"))

        proposal = config_edit.propose("max_output_tokens", 18000)
        assert proposal.newline == "\r\n"
        config_edit.write(proposal.text, proposal.newline, expected=proposal.base)
        written = _read(target)
        assert "\r\n" in written
        assert "\n" not in written.replace("\r\n", "")
        assert len(proposal.lines) == 1


class TestTheWriteKeepsTheProseAroundIt:
    """Batch 87. Rule 2 says the write preserves everything it did not
    change, and for the two pair keys it did not."""

    def test_setting_and_clearing_a_pair_keeps_every_comment(
            self, tmp_path, monkeypatch):
        """MEASURED, and it deleted an AUTHORITY warning. `/config
        critic_model OPENAI gpt-4o` then `/config critic_model off` removed
        `embedder_model`'s three-line `# AUTHORITY -- names a provider that
        receives claim text` block from the user's file. ruamel keeps the
        text following a scalar in the parent's comment slot 2 and moves it
        to slot 3 when the value becomes a block; going back it writes a
        scalar and slot 3 is never emitted."""
        target = _copy_config(tmp_path, monkeypatch)
        config_edit.forget_document()
        before = _read(target)

        pair = config_edit.propose(
            "critic_model", {"provider_name": "OPENAI", "model": "gpt-4o"})
        config_edit.write(pair.text, pair.newline, expected=pair.base)
        assert _read(target).count("#") == before.count("#")

        back = config_edit.propose("critic_model", None)
        config_edit.write(back.text, back.newline, expected=back.base)
        after = _read(target)
        assert after.count("#") == before.count("#")
        assert "# AUTHORITY -- names a provider that receives claim text" in \
            after
        assert after == before, "the round trip is not byte-exact"

    def test_a_container_keeps_the_section_that_follows_it(
            self, tmp_path, monkeypatch):
        """The other half, from batch 86: prose after a block SEQUENCE is
        anchored to the sequence's last index, not to the parent."""
        target = _copy_config(tmp_path, monkeypatch)
        config_edit.forget_document()
        before = _read(target)
        tree = config_edit.document(fresh=True)
        config_edit.place(tree, "read_only_commands", ["only"])
        after = config_edit._dump(tree)
        assert after.count("#") == before.count("#")
        assert "# AUTHORITY -- first words that make a sandboxed" in after


class TestWhatChangedIsReportedHonestly:

    def test_a_line_count_change_reports_only_what_moved(
            self, tmp_path, monkeypatch):
        """`zip(old, new)` mis-pairs every line after an edit that grows the
        file: measured at 707 of 847 lines for this one change, and it
        truncated at the shorter document so a removal under-reported."""
        _copy_config(tmp_path, monkeypatch)
        config_edit.forget_document()
        grown = config_edit.propose(
            "critic_model", {"provider_name": "OPENAI", "model": "gpt-4o"})
        assert len(grown.lines) == 3, grown.lines

    def test_a_one_line_change_is_one_line(self, tmp_path, monkeypatch):
        _copy_config(tmp_path, monkeypatch)
        config_edit.forget_document()
        one = config_edit.propose("max_output_tokens", 18000)
        text = _read(config_schema.CONFIG_PATH)
        line = text.split("\n").index("max_output_tokens: 32000") + 1
        assert [(n, a, b) for n, a, b in one.lines] == [
            (line, "max_output_tokens: 32000", "max_output_tokens: 18000")]


class TestTheTablesCanBeAskedAbout:
    """`/config tool_permissions`, `tools` now, used to answer "is not a key in
    config.yaml" -- false three times over."""

    def test_a_table_is_found_and_explained(self):
        row = config_edit.find("tools")
        assert row is not None
        assert "34 entries" in row.summary
        lines = " ".join(config_edit.explain("tools"))
        assert "not a key" not in lines
        assert "AUTHORITY" in lines

    def test_a_table_is_not_settable_from_here(self):
        assert not config_edit.find("tools").settable


class TestWhatOutranksAKeyIsReportedWhole:

    def test_a_settings_only_key_names_its_path(self):
        """`main.py:resolve_review` states `research.subagent_review >
        config.SUBAGENT_REVIEW`, and the table was missing the entry."""
        row = config_edit.find("research_review")
        assert row.settings_key == "research.subagent_review"
        assert any("settings.json" in line
                   for line in config_edit.explain("research_review"))

    def test_one_vocabulary_for_the_words_that_mean_nothing(self):
        """`tui/app._config_set` carried its own copy WITH `auto` while this
        one was without, so one word cleared one key and was refused on
        another."""
        assert "auto" in config_edit.NULL_WORDS
        for word in ("null", "none", "off", "clear"):
            assert word in config_edit.NULL_WORDS


class TestAChangeIsValidatedBeforeItIsWritten:
    def test_a_bad_value_is_refused_naming_the_key(self, tmp_path,
                                                   monkeypatch):
        _copy_config(tmp_path, monkeypatch)
        cases = [
            ("max_output_tokens", -5, "max_output_tokens"),
            ("max_steps", 0, "max_steps"),
            ("shell_approval_mode", "yolo", "shell_approval_mode"),
            ("compaction_trigger_fraction", float("nan"),
             "compaction_trigger_fraction"),
            ("compaction_trigger_fraction", 5.0,
             "compaction_trigger_fraction"),
            ("tools.shell", "yes", "tools.shell"),
            ("default_model", 123, "default_model"),
            ("shell_memory_mb", 0, "shell_memory_mb"),
        ]
        for name, value, named in cases:
            with pytest.raises(ValueError) as caught:
                config_edit.propose(name, value)
            assert named in str(caught.value), (
                f"the refusal for {name}={value!r} does not name the key")

    def test_nothing_is_written_when_a_value_is_refused(self, tmp_path,
                                                        monkeypatch):
        target = _copy_config(tmp_path, monkeypatch)
        before = _read(target)
        with pytest.raises(ValueError):
            config_edit.propose("max_output_tokens", -5)
        assert _read(target) == before

    def test_no_temp_file_is_left_behind(self, tmp_path, monkeypatch):
        _copy_config(tmp_path, monkeypatch)
        config_edit.propose("max_output_tokens", 18000)
        with pytest.raises(ValueError):
            config_edit.propose("max_output_tokens", -5)
        leftovers = [name for name in os.listdir(tmp_path)
                     if name != "config.yaml"]
        assert leftovers == []

    def test_the_whole_document_is_validated_not_the_one_field(
            self, tmp_path, monkeypatch):
        """A change is judged against the file it lands in. Break another
        key by hand and even a perfectly good `max_output_tokens` is refused --
        which is what stops `/config` from certifying a document that
        cannot start."""
        target = _copy_config(tmp_path, monkeypatch)
        text = _read(target)
        open(target, "w", encoding="utf-8", newline="").write(
            text.replace("max_steps: 250", "max_steps: 0"))
        with pytest.raises(ValueError, match="max_steps"):
            config_edit.propose("max_output_tokens", 18000)

    def test_an_unknown_key_is_refused(self):
        with pytest.raises(ValueError, match="not a key in config.yaml"):
            config_edit.propose("no_such_key", 1)

    def test_a_table_of_your_own_is_refused_with_how_to_set_an_entry(self):
        with pytest.raises(ValueError, match="/config sites.domains"):
            config_edit.propose("sites", {})

    def test_setting_a_value_to_what_it_already_is_changes_no_lines(
            self, tmp_path, monkeypatch):
        _copy_config(tmp_path, monkeypatch)
        assert config_edit.propose("max_output_tokens", 32000).lines == []


class TestTheGrammarReadsTypesNotPhrasing:
    """Batch 88. `parse_value` recovered two facts by reading the DISPLAY
    string back -- `values.startswith("text")` and `"null" in values` -- so
    a rendering detail decided how a field was parsed."""

    def test_the_facts_come_off_the_annotation(self):
        text_field = config_edit.find("sandbox_image")
        assert text_field.takes_text and not text_field.nullable
        plain_text = config_edit.find("scholar_mailto")
        assert plain_text.takes_text and not plain_text.nullable
        nullable_text = config_edit.find("effort")
        assert nullable_text.takes_text and nullable_text.nullable
        number = config_edit.find("max_output_tokens")
        assert not number.takes_text and not number.nullable

    def test_a_display_string_starting_with_text_does_not_make_it_text(self):
        """The trap the old branch was one schema change away from: a field
        whose rendered `values` happens to begin with `text` matched
        `values.startswith("text")` and silently stopped being parsed as
        YAML, while the panel went on offering it a closed vocabulary.

        The input has to be something the two branches DISAGREE about, or
        the test passes under both: `5` is the string "5" taken verbatim and
        the integer 5 parsed."""
        row = config_edit.KeyRow(
            name="retries", kind="scalar", values="text | 5",
            in_file=5, in_session=5, authority=False)
        assert config_edit.parse_value(row, "5") == 5

    def test_a_display_string_mentioning_null_does_not_make_it_nullable(self):
        row = config_edit.KeyRow(
            name="mode", kind="scalar", values="text, or null-ish",
            in_file="a", in_session="a", authority=False)
        assert config_edit.parse_value(row, "off") == "off"

    def test_a_null_word_clears_only_a_nullable_field(self):
        assert config_edit.parse_value(
            config_edit.find("effort"), "off") is None
        image = config_edit.find("sandbox_image")
        assert config_edit.parse_value(image, "off") == "off"


class TestAKeyIsFoundHoweverItIsTyped:
    """Batch 88. `config.py` publishes these names as `MAX_TOKENS` and the
    docs quote both spellings; two rows differing only in case cannot exist,
    because the schema's field names are the source of them."""

    def test_an_uppercase_name_resolves(self):
        assert config_edit.find("MAX_TOKENS").name == "max_output_tokens"
        assert config_edit.find("Tools.Shell").name == "tools.shell"

    def test_the_panel_completes_the_same_rows(self):
        assert ([row.name for row in config_edit.matching("MAX_")]
                == [row.name for row in config_edit.matching("max_")])


class TestAnUnwritableInstallIsAnOrdinaryInstall:
    """A global npm prefix owned by root. `/config` used to take the app
    down there rather than say the file could not be written."""

    def test_validation_falls_back_when_the_install_is_read_only(
            self, tmp_path, monkeypatch):
        _copy_config(tmp_path, monkeypatch)
        config_edit.forget_document()
        real = tempfile.mkstemp

        def refuse_the_install_directory(*args, **kwargs):
            if kwargs.get("dir"):
                raise OSError(13, "Permission denied")
            return real(*args, **kwargs)

        monkeypatch.setattr(tempfile, "mkstemp", refuse_the_install_directory)
        assert config_edit.propose("max_output_tokens", 18000).after == 18000

    def test_a_failed_write_leaves_no_rubble(self, tmp_path, monkeypatch):
        """The old fixed `config.yaml.tmp` survived a failed os.replace --
        on Windows, opening the temp succeeds where replacing a read-only
        target does not -- and sat in the install tree forever."""
        target = _copy_config(tmp_path, monkeypatch)
        config_edit.forget_document()
        text, newline = config_edit.read_text()
        monkeypatch.setattr(os, "replace", _boom)
        with pytest.raises(OSError):
            config_edit.write("max_output_tokens: 1\n", newline, expected=text)
        leftovers = [p for p in os.listdir(tmp_path)
                     if p != os.path.basename(str(target))]
        assert leftovers == [], leftovers


def _boom(*args, **kwargs):
    raise OSError(13, "Permission denied")


class TestTheFileAndTheSessionAreTwoThings:
    """Batch 85. `/config` wrote against the file and reported against the
    model bound at import, so the second change to a key in one session
    named the value it had at LAUNCH as the one being replaced.

    Nothing written was ever wrong. Only the reporting drifted, and only
    once someone did the thing `/config` exists for.
    """

    def test_a_write_is_visible_to_the_next_catalogue(self, tmp_path,
                                                      monkeypatch):
        _copy_config(tmp_path, monkeypatch)
        config_edit.forget_document()
        proposal = config_edit.propose("max_output_tokens", 18000)
        config_edit.write(proposal.text, proposal.newline, expected=proposal.base)

        row = config_edit.find("max_output_tokens")
        assert row.in_file == 18000
        assert row.in_session == 32000
        assert row.pending
        assert "now 18000" in row.summary
        assert "pending restart" in row.summary

    def test_the_second_edit_reports_the_first_as_its_before(self, tmp_path,
                                                             monkeypatch):
        """The defect, stated as a test. Two changes to one key in one
        session: the second is replacing the first, not the launch value."""
        _copy_config(tmp_path, monkeypatch)
        config_edit.forget_document()
        first = config_edit.propose("max_output_tokens", 18000)
        assert first.before == 32000
        config_edit.write(first.text, first.newline, expected=first.base)

        second = config_edit.propose("max_output_tokens", 20000)
        assert second.before == 18000, (
            "the second write reported the launch value as the one it was "
            "replacing, which is what batch 85 fixed")
        assert second.after == 20000

    def test_changes_accumulate_across_keys(self, tmp_path, monkeypatch):
        """The flow this round came from: several values, one restart."""
        _copy_config(tmp_path, monkeypatch)
        config_edit.forget_document()
        for name, value in (("max_output_tokens", 18000), ("max_steps", 60),
                            ("tools.read", "ask")):
            proposal = config_edit.propose(name, value)
            config_edit.write(proposal.text, proposal.newline, expected=proposal.base)

        pending = {row.name: (row.in_session, row.in_file)
                   for row in config_edit.pending_changes()}
        assert pending == {
            "max_output_tokens": (32000, 18000),
            "max_steps": (250, 60),
            "tools.read": ("disabled", "ask")}
        # And the document still validates as a whole, which is what makes
        # one restart at the end safe rather than hopeful.
        config_schema.load(path=str(tmp_path / "config.yaml"))

    def test_a_list_is_pending_by_what_it_holds(self, tmp_path, monkeypatch):
        """The raw document hands back the list YAML spells where the model
        holds something else, so comparing the objects would call every list
        pending from launch (ROADMAP_v4 §177, CV20)."""
        _copy_config(tmp_path, monkeypatch)
        config_edit.forget_document()
        lists = [row for row in config_edit.catalogue()
                 if row.kind in ("words", "ordered", "table")]
        assert len(lists) == 10
        assert not [row.name for row in lists if row.pending]

        row = config_edit.find("network_allowed_commands")
        proposal = config_edit.propose(
            row.name, config_edit.parse_value(row, "add uv"))
        config_edit.write(proposal.text, proposal.newline,
                          expected=proposal.base)
        assert [row.name for row in config_edit.pending_changes()] == [
            "network_allowed_commands"]

    def test_an_environment_override_is_not_pending(self, monkeypatch):
        """A difference explained by a variable is not a change waiting on a
        restart: the variable won when the file was read and will win again
        next time. Built directly rather than through the catalogue, because
        the alternative is re-loading the schema's global cache under a
        changed environment and leaving it there."""
        row = config_edit.KeyRow(
            name="default_model", kind="scalar", values="text",
            in_file="from-the-file", in_session="from-the-variable",
            authority=False, environment_variable="AGENT_MODEL")

        monkeypatch.setenv("AGENT_MODEL", "from-the-variable")
        assert not row.pending

        monkeypatch.delenv("AGENT_MODEL")
        assert row.pending, (
            "with the variable unset the two were equal at launch, so a "
            "difference now is a write waiting on a restart")

    def test_pending_lists_nothing_on_an_untouched_file(self):
        assert config_edit.pending_changes() == []


class TestTheLoaderCacheDoesNotLeakBetweenTests:
    """Batch 87. These two run in definition order, and the second is what
    the `restore_config_schema_cache` fixture in conftest exists for.

    The symptom, measured: `pytest tests/test_config_loader.py
    tests/test_config_edit.py` failed two of batch 85's tests, because a
    loader test re-read the live document with `APP_DB_PATH` set and
    monkeypatch then removed the variable without touching the cache. The
    file said `app.db`, the session said `from-the-shell.db`, nothing was
    overriding either, so `db_path` read as a pending restart. The full
    suite passed only because collection is alphabetical.
    """

    def test_one_leaves_an_environment_override_in_the_cache(self,
                                                             monkeypatch):
        monkeypatch.setenv("APP_DB_PATH", "from-the-shell.db")
        assert config_schema.load(force=True).db_path == "from-the-shell.db"

    def test_two_still_sees_the_document_this_process_started_on(self):
        assert config_schema.current().db_path != "from-the-shell.db"
        assert not [row for row in config_edit.pending_changes()
                    if row.name == "db_path"]


class TestTheDocumentIsCached:
    """`catalogue()` reads the file on every keystroke the panel sees, and
    parsing 845 lines costs ~70ms against the 0.7ms everything else in that
    path costs."""

    def _count_reads(self, monkeypatch):
        real = config_edit.read_text
        calls = []

        def counting():
            calls.append(1)
            return real()

        monkeypatch.setattr(config_edit, "read_text", counting)
        return calls

    def test_it_is_parsed_once_for_many_lookups(self, tmp_path, monkeypatch):
        _copy_config(tmp_path, monkeypatch)
        config_edit.forget_document()
        calls = self._count_reads(monkeypatch)
        for _ in range(6):
            config_edit.catalogue()
        assert len(calls) == 1, (
            f"the document was read {len(calls)} times for six catalogue "
            f"builds; the panel builds one per keystroke")

    def test_a_write_invalidates_it(self, tmp_path, monkeypatch):
        """Not left to the stamp: `max_output_tokens: 32000` and `18000` are the
        same SIZE, so mtime would be carrying the whole comparison and two
        writes inside one filesystem tick would be invisible."""
        _copy_config(tmp_path, monkeypatch)
        config_edit.forget_document()
        assert config_edit.find("max_output_tokens").in_file == 32000
        proposal = config_edit.propose("max_output_tokens", 18000)
        config_edit.write(proposal.text, proposal.newline, expected=proposal.base)
        assert config_edit.find("max_output_tokens").in_file == 18000

    def test_an_edit_from_outside_is_picked_up(self, tmp_path, monkeypatch):
        """The case `write()` cannot see: another window, while the harness
        is up. The replacement is the same length as the original, so this
        is the mtime half of the stamp on its own -- and mtime is set
        explicitly so the assertion does not depend on clock resolution."""
        target = _copy_config(tmp_path, monkeypatch)
        config_edit.forget_document()
        assert config_edit.find("max_output_tokens").in_file == 32000

        text = _read(target).replace("max_output_tokens: 32000", "max_output_tokens: 12345")
        assert len(text) == len(_read(target))
        with open(target, "w", encoding="utf-8", newline="") as handle:
            handle.write(text)
        stamp = os.stat(target).st_mtime_ns + 1_000_000_000
        os.utime(target, ns=(stamp, stamp))

        assert config_edit.find("max_output_tokens").in_file == 12345


class TestExplainSaysWhatTheValueIsSubjectTo:
    def test_an_authority_key_says_what_it_permits(self):
        lines = " ".join(config_edit.explain("shell_approval_mode"))
        assert "AUTHORITY" in lines
        assert "without asking" in lines
        assert "needs you" in lines.lower() or "asks first" in lines

    def test_an_environment_override_is_named(self, monkeypatch):
        monkeypatch.delenv("AGENT_MODEL", raising=False)
        assert any("AGENT_MODEL would override" in line
                   for line in config_edit.explain("default_model"))

    def test_a_set_environment_variable_says_it_is_winning(self,
                                                           monkeypatch):
        """The one case where the value in force and the value in the file
        are different things, so `/config` has to say both or mislead."""
        monkeypatch.setenv("AGENT_MODEL", "some-other-model")
        config_schema.load(force=True)
        try:
            lines = " ".join(config_edit.explain("default_model"))
            assert "AGENT_MODEL is set" in lines
            assert "config.yaml says" in lines
        finally:
            monkeypatch.delenv("AGENT_MODEL", raising=False)
            config_schema.load(force=True)

    def test_a_settings_key_that_outranks_is_named(self):
        lines = " ".join(config_edit.explain("compaction_trigger_tokens"))
        assert "settings.json" in lines

    @staticmethod
    def _speaking(monkeypatch, settings, sources):
        """A process whose settings files have already been merged.

        `_state` rather than the two accessors, because that is the one
        object both read and patching them separately is how they come to
        disagree in a test and nowhere else.
        """
        from core import config_loader

        monkeypatch.setattr(config_loader, "_state", {
            "project_path": "/somewhere",
            "trusted": True,
            "agents": {},
            "skills": {},
            "settings": settings,
            "settings_sources": sources,
            "context": None,
        })

    def test_a_settings_key_that_is_actually_winning_says_so(
            self, monkeypatch):
        """TECHNICAL_DEBT 12. The old sentence said a settings.json CAN
        win -- a static possibility, in a process that knows the answer.
        Now it names the tier, the value in force, and the fact that
        writing here will not move it."""
        self._speaking(monkeypatch,
                       {"compaction": {"trigger_tokens": 90210}},
                       {"compaction.trigger_tokens": "project"})

        lines = " ".join(config_edit.explain("compaction_trigger_tokens"))

        assert "This project's settings.json" in lines
        assert "90210" in lines, "the value in force is the useful half"
        assert "can win" not in lines

    def test_it_names_the_user_tier_when_that_is_the_one_speaking(
            self, monkeypatch):
        self._speaking(monkeypatch,
                       {"compaction": {"trigger_tokens": 4321}},
                       {"compaction.trigger_tokens": "user"})

        lines = " ".join(config_edit.explain("compaction_trigger_tokens"))

        assert "Your settings.json" in lines
        assert "project" not in lines.lower(), (
            "telling someone their PROJECT set a value their user file "
            "set sends them to edit the wrong file")

    def test_a_key_nothing_set_keeps_the_sentence_about_what_could(
            self, monkeypatch):
        """The old sentence is kept rather than dropped: with nothing
        speaking it is the whole truth, and the reason this key is
        overridable at all is not visible from the key."""
        self._speaking(monkeypatch, {"compaction": {"strength": 5}},
                       {"compaction.strength": "user"})

        lines = " ".join(config_edit.explain("compaction_trigger_tokens"))

        assert "can win over whatever is written here" in lines
        assert "is in force" not in lines

    def test_default_model_reports_settings_json_alongside_env_var(
            self, monkeypatch):
        monkeypatch.delenv("AGENT_MODEL", raising=False)
        self._speaking(monkeypatch,
                       {"default_model": "gpt-5.1"},
                       {"default_model": "project"})

        lines = " ".join(config_edit.explain("default_model"))

        assert "This project's settings.json sets default_model to gpt-5.1" in lines
        assert "AGENT_MODEL" in lines

    def test_default_model_mentions_settings_json_even_when_unset(
            self, monkeypatch):
        monkeypatch.delenv("AGENT_MODEL", raising=False)
        self._speaking(monkeypatch, {}, {})

        lines = " ".join(config_edit.explain("default_model"))

        assert "settings.json default_model" in lines
        assert "AGENT_MODEL" in lines

    def test_research_unattended_reports_settings_override(self, monkeypatch):
        row = config_edit.find("research_unattended")
        assert row.settings_key == "research.unattended"
        self._speaking(monkeypatch,
                       {"research": {"unattended": True}},
                       {"research.unattended": "project"})

        lines = " ".join(config_edit.explain("research_unattended"))

        assert "This project's settings.json sets research.unattended" in lines

    def test_the_sentence_is_not_only_for_compaction(self, monkeypatch):
        """`settings_overrides()` maps eleven rows and the lookup is one
        table, so restricting this to the seven compaction keys would
        have meant writing a second, narrower one to stay quiet about the
        rest."""
        self._speaking(monkeypatch, {"research": {"research_review": True}},
                       {"research.subagent_review": "project"})

        lines = " ".join(config_edit.explain("research_review"))

        assert "This project's settings.json" in lines
        assert "research.subagent_review" in lines

    def test_it_quotes_the_settings_value_and_not_the_imported_one(
            self, monkeypatch):
        """THE TRAP THIS AVOIDS. For a compaction key `row.in_session` is
        `config.COMPACTION_*` -- what config.yaml said, bound at import --
        because the settings merge happens inside `effective_compaction`
        and never reaches the `config` module. So `in_session` is the
        wrong one of three values to quote in a sentence about what is
        winning, and quoting it would produce a line asserting that the
        file's number is the settings file's."""
        import config

        self._speaking(monkeypatch,
                       {"compaction": {"trigger_tokens": 11111}},
                       {"compaction.trigger_tokens": "user"})

        lines = " ".join(config_edit.explain("compaction_trigger_tokens"))
        imported = config.COMPACTION_TRIGGER_TOKENS

        assert "11111" in lines
        assert imported != 11111, (
            "this test asserts a DIFFERENCE, so it is vacuous the moment "
            "config.yaml happens to ship 11111")
        assert f"sets compaction.trigger_tokens to {imported}" not in lines

    def test_a_container_lists_its_entries_capped(self):
        lines = config_edit.explain("read_only_commands")
        held = len(config_edit.file_value("read_only_commands"))
        assert any(f"and {held - 12} more" in line for line in lines)


class TestTheWorkspaceIsNotAutomaticallyTheProject:
    """TECHNICAL_DEBT 28, batch 111. Two keys, one question between them.

    WHAT WOULD MAKE THIS CLASS VACUOUS: asserting only that the sentences
    exist. The defect was never a missing sentence -- it was that writing
    one key and expecting both was the reasonable reading. So each test
    here pins a sentence that DIFFERS between the two states, and the
    shipped state (`false`, no variable) is asserted to say the negative
    out loud rather than saying nothing.
    """

    def test_the_path_key_says_it_is_not_the_project_by_itself(
            self, monkeypatch):
        monkeypatch.delenv("AGENT_WORKSPACE", raising=False)
        lines = " ".join(config_edit.explain("workspace_dir"))

        assert "workspace_is_project" in lines
        assert "is NOT the project in this session" in lines, (
            "the shipped state is the one that surprises people, so it is "
            "the one that has to be stated rather than implied")

    def test_the_path_key_says_it_IS_the_project_when_the_variable_speaks(
            self, monkeypatch):
        monkeypatch.setenv("AGENT_WORKSPACE", "/anywhere")
        lines = " ".join(config_edit.explain("workspace_dir"))

        assert "It IS the project in this session" in lines
        assert "$AGENT_WORKSPACE" in lines

    def test_the_declaration_key_lists_what_moves_with_it(self,
                                                          monkeypatch):
        monkeypatch.delenv("AGENT_WORKSPACE", raising=False)
        lines = " ".join(config_edit.explain("workspace_is_project"))

        assert "workspace trust" in lines
        assert "/init" in lines
        assert "memories" in lines
        assert "AGENT_WORKSPACE" in lines, (
            "someone reading this key needs to know the variable does the "
            "same thing, or they will set both and wonder which won")

    def test_the_declaration_key_says_the_two_routes_do_not_compete(
            self, monkeypatch):
        """There is no precedence between them and saying so is the point:
        an OR has no loser, and a reader who assumes one exists will go
        looking for a rule that was deliberately not written."""
        monkeypatch.setenv("AGENT_WORKSPACE", "/anywhere")
        lines = " ".join(config_edit.explain("workspace_is_project"))

        assert "already the project this session" in lines
        assert "no precedence" in lines

    def test_a_written_key_does_not_claim_the_session_already_moved(
            self, tmp_path, monkeypatch):
        """THE DISTINCTION THIS WHOLE MODULE IS ABOUT (batch 85), and the
        one a sentence added to it is most likely to break. `/config
        workspace_is_project true` writes the file and leaves the running
        process exactly where it was; a line reading `in_file` would
        announce that the project had moved when nothing had.
        """
        monkeypatch.delenv("AGENT_WORKSPACE", raising=False)
        target = _copy_config(tmp_path, monkeypatch)
        target.write_text(
            _read(target).replace("workspace_is_project: false",
                                  "workspace_is_project: true"),
            encoding="utf-8")

        lines = " ".join(config_edit.explain("workspace_dir"))

        assert "is NOT the project in this session" in lines
        assert "config.yaml now says workspace_is_project: true" in lines
        assert "The next launch will." in lines

    def test_nothing_is_said_about_a_difference_that_does_not_exist(
            self, tmp_path, monkeypatch):
        """The control. Without it the line above could be unconditional
        and every assertion in the sibling test would still pass."""
        monkeypatch.delenv("AGENT_WORKSPACE", raising=False)
        _copy_config(tmp_path, monkeypatch)

        lines = " ".join(config_edit.explain("workspace_dir"))

        assert "has not picked up" not in lines

    def test_neither_key_claims_to_be_authority(self, monkeypatch):
        """The negative that `tests/test_posture.py` argues and this one
        observes: nothing here says AUTHORITY, because neither key is."""
        monkeypatch.delenv("AGENT_WORKSPACE", raising=False)
        for name in ("workspace_dir", "workspace_is_project"):
            assert "AUTHORITY" not in " ".join(config_edit.explain(name))


class TestTheRelaunch:
    """`main.relaunch_argv` is pure so that what a restart consists of can
    be asserted without replacing the test process to find out."""

    def _request(self, **kwargs):
        return config_edit.RestartRequest(key="max_output_tokens", **kwargs)

    def test_the_thread_on_screen_replaces_any_that_was_passed(self):
        request = self._request(thread_id="new-id")
        assert main.relaunch_argv(request, ["main.py", "--tui"])[2:] == [
            "--tui", "--thread", "new-id"]
        assert main.relaunch_argv(
            request, ["main.py", "--tui", "--thread", "old-id"])[2:] == [
            "--tui", "--thread", "new-id"]

    def test_the_equals_spelling_is_dropped_too(self):
        """argparse takes `--thread=X` as readily as `--thread X`, so a
        relaunch that handled one spelling would pass both threads."""
        request = self._request(thread_id="new-id")
        rest = main.relaunch_argv(
            request, ["main.py", "--tui", "--thread=old-id"])[2:]
        assert rest.count("--thread") == 1
        assert "--thread=old-id" not in rest

    def test_other_arguments_are_carried_verbatim(self):
        request = self._request(thread_id="t")
        rest = main.relaunch_argv(
            request, ["main.py", "--tui", "--effort", "high"])[2:]
        assert rest[:3] == ["--tui", "--effort", "high"]

    def test_the_pair_is_named_only_when_the_launch_pinned_it(self):
        """Unpinned, the remembered choice in tui/preferences.py answers
        at the next launch exactly as it did at this one; writing a flag
        the user never typed would outrank it."""
        bare = main.relaunch_argv(
            self._request(thread_id="t"), ["main.py", "--tui"])
        assert "--model" not in bare and "--provider" not in bare

        pinned = main.relaunch_argv(
            self._request(thread_id="t", provider="ANTHROPIC",
                          model="claude-opus-5"),
            ["main.py", "--tui", "--model", "stale"])
        assert pinned[2:] == ["--tui", "--thread", "t",
                              "--provider", "ANTHROPIC",
                              "--model", "claude-opus-5"]

    def test_a_session_with_no_thread_asks_for_none(self):
        assert "--thread" not in main.relaunch_argv(
            self._request(), ["main.py", "--tui"])

    def test_references_are_not_attached_twice(self):
        """ROADMAP_v3 §101. --ref reaches the TUI now, and a reference is
        thread STATE: the thread the restart reopens already holds what the
        first launch attached. Carried, every source would be summarised
        again -- a model call apiece nobody asked for -- and after a /new
        attached to a conversation that never had them. Both spellings,
        every occurrence, for _drop_flag's reason."""
        rest = main.relaunch_argv(
            self._request(thread_id="t"),
            ["main.py", "--tui", "--ref", "a", "--ref=b", "--effort", "low"])[2:]
        assert rest == ["--tui", "--effort", "low", "--thread", "t"]

    @pytest.mark.parametrize("typed", [
        ["--preset", "permissive"], ["--preset=permissive"],
        ["--pres", "permissive"], ["--trust-project"], ["--trust"],
        ["--preset", "permissive", "--trust-project"]],
        ids=" ".join)
    def test_what_the_first_launch_settled_is_not_asked_again(self, typed):
        """The preset is in config.yaml, which the restart is there to read
        again, and the grant is in the trust store. Both spellings argparse
        takes: `--flag=value`, and a flag cut short."""
        rest = main.relaunch_argv(
            self._request(thread_id="t"),
            ["main.py", "--tui", *typed, "--effort", "low"])[2:]
        assert rest == ["--tui", "--effort", "low", "--thread", "t"]

    def test_a_value_or_a_longer_flag_is_not_taken_for_one(self):
        """`--project-config` shares a beginning with nothing dropped, and
        `--p` is no flag argparse would take."""
        rest = main.relaunch_argv(
            self._request(), ["main.py", "--tui", "--effort", "high"])[2:]
        assert rest == ["--tui", "--effort", "high"]
        assert main._drop_flag(["--p", "x", "--project-config"],
                               "--preset") == ["--p", "x", "--project-config"]

    def test_windows_waits_rather_than_orphaning_the_terminal(self,
                                                              mocker):
        """Windows has no exec: the C runtime emulates it by starting a
        new process and exiting, which gives the replacement a different
        pid. The npm launcher waits on THIS one with inherited stdio, so
        its wait would return and the shell prompt would come back over a
        terminal the replacement is still drawing in."""
        mocker.patch.object(os, "name", "nt")
        call = mocker.patch("subprocess.call", return_value=7)
        execv = mocker.patch.object(os, "execv")
        assert main.replace_process(["py", "main.py"]) == 7
        call.assert_called_once_with(["py", "main.py"])
        execv.assert_not_called()

    def test_posix_replaces_the_process(self, mocker):
        mocker.patch.object(os, "name", "posix")
        execv = mocker.patch.object(os, "execv")
        call = mocker.patch("subprocess.call")
        with pytest.raises(AssertionError):
            main.replace_process(["python", "main.py"])
        execv.assert_called_once_with("python", ["python", "main.py"])
        call.assert_not_called()


class TestRememberedPairIsSurfaced:
    """The `/model` memory and the `/config default_model` row are two tiers:
    the remembered whole-pair from ui_preferences.json and the harness
    default from config.yaml. The panel used to show only the file value
    as `now`, so a session running a remembered model read as running the
    file's -- while the remembered tier wins short of a --provider/--model
    flag."""

    pair = ("OPENROUTER", "nex-agi/nex-n2.5-pro:free")

    def test_the_panel_names_the_remembered_pair(self):
        row = config_edit.find("default_model", self.pair)
        assert (f"remembered {self.pair[0]} | {self.pair[1]}"
                in row.summary)
        assert "now " in row.summary  # the file value stays first

    def test_other_rows_carry_no_remembered_pair(self):
        row = config_edit.find("max_output_tokens", self.pair)
        assert row.remembered is None
        assert "remembered" not in row.summary

    def test_nothing_is_shown_when_nothing_is_remembered(self):
        row = config_edit.find("default_model")
        assert row.remembered is None
        assert "remembered" not in row.summary

    def test_explain_names_the_running_pair_when_it_is_in_force(self):
        lines = " ".join(config_edit.explain(
            "default_model", remembered=self.pair, session_pair=self.pair))
        assert f"running {self.pair[0]} | {self.pair[1]}" in lines
        assert "remembered with /model" in lines
        assert "still wins at the next launch" in lines

    def test_explain_says_when_a_remembered_pair_is_dormant(self):
        lines = " ".join(config_edit.explain(
            "default_model", remembered=self.pair,
            session_pair=("ANTHROPIC", "claude-sonnet-5")))
        assert "stored, but this session is not running it" in lines

    def test_explain_says_flags_outrank_a_remembered_pair(self):
        lines = " ".join(config_edit.explain(
            "default_model", remembered=self.pair, cli_pinned=True,
            session_pair=self.pair))
        assert "stored, but this session is not running it" in lines

    def test_explain_names_a_flag_pinned_session(self):
        lines = " ".join(config_edit.explain(
            "default_model", cli_pinned=True,
            session_pair=("OPENAI", "gpt-5.1")))
        assert "pinned with --provider/--model" in lines
        assert "running OPENAI | gpt-5.1" in lines

    def test_an_environment_claim_yields_to_an_active_remembered_pair(
            self, monkeypatch):
        monkeypatch.setenv("AGENT_MODEL", "from-the-variable")
        lines = " ".join(config_edit.explain(
            "default_model", remembered=self.pair, session_pair=self.pair))
        assert "outranks it this session" in lines
        assert "what this session is using" not in lines

    def test_an_environment_claim_stands_without_one(self, monkeypatch):
        monkeypatch.setenv("AGENT_MODEL", "from-the-variable")
        lines = " ".join(config_edit.explain("default_model"))
        assert "what this session is using" in lines

    def test_a_pending_write_names_the_running_pair(
            self, tmp_path, monkeypatch):
        monkeypatch.delenv("AGENT_MODEL", raising=False)
        _copy_config(tmp_path, monkeypatch)
        config_edit.forget_document()
        proposal = config_edit.propose("default_model", "other-model")
        config_edit.write(proposal.text, proposal.newline, expected=proposal.base)
        lines = " ".join(config_edit.explain(
            "default_model", session_pair=self.pair))
        assert ("still running OPENROUTER | "
                "nex-agi/nex-n2.5-pro:free" in lines)


def test_the_shipped_file_is_untouched():
    """The guard on every test above. `config_edit.write` writes the real
    `config.yaml` unless the path was redirected, and a test that forgot
    would otherwise change the developer's checkout and still pass.

    Held against the LOADED model rather than against a number typed here:
    the model was bound at import, so a stray write during this session
    makes the two disagree whatever the value was, and no expectation in
    this file goes stale the day a default legitimately changes.
    """
    config_edit.forget_document()
    for row in config_edit.catalogue():
        assert not row.pending, (
            f"config.yaml's {row.name} no longer matches the model this "
            f"process loaded, so something in this run wrote the real "
            f"file: it says {row.in_file!r} against {row.in_session!r}")


# ---------------------------------------------------------------------------
# ---- S08-02 (batch 155): a file edited under the session -------------------
# ---------------------------------------------------------------------------


class TestAFileEditedUnderTheSessionSaysSo:
    """`config.py` binds at import and nothing re-reads the file (UN1),
    while `explain()` tells every container row to "Edit it in
    config.yaml" -- so the documented workflow produces exactly this
    state: a process holding valid values over a file that has moved.

    FOUR SHAPES REACH THESE READERS and only one was a `ValueError`
    before batch 155. A deleted or renamed key is a `KeyError`; a table
    flattened to a scalar is a `TypeError` from the second subscript; a
    file that no longer parses is a ruamel `YAMLError`, which derives
    from `Exception` and nothing narrower; a file that is gone is an
    `OSError`. A shell can only say something about a shape it catches.

    THE CACHE IS BOUND BEFORE THE REDIRECT in every test here, which is
    the production state and the thing the review's first probe attempt
    got wrong: with `config` unimported, the schema validates the
    candidate and raises its OWN ValueError, so the reader's behaviour
    is invisible. `config_schema` is imported at the top of this module
    and `config` by the suite's conftest, so the cache is bound by
    collection.

    THESE ARE NOT ABOUT A CRASH. Batch 135 contains `dispatch()` at its
    call site, so every one of the four shapes already printed "/config
    failed. The error is in logs/app.log; the session is intact." -- true
    and not an answer to "I just edited that file". What is asserted
    here is that the exception carries the sentence instead.
    """

    def _broken(self, tmp_path, monkeypatch, transform):
        target = _copy_config(tmp_path, monkeypatch)
        # READ, THEN WRITE, in two statements. Written as one,
        # `open(target, "w")` truncates the file before the argument
        # expression runs, so `_read` returns "" and the whole class
        # measures `tree is None` instead of the shape it names.
        edited = transform(_read(target))
        with open(target, "w", encoding="utf-8", newline="") as handle:
            handle.write(edited)
        config_edit.forget_document()
        return target

    def test_a_removed_key_names_the_file_and_the_remedy(
            self, tmp_path, monkeypatch):
        target = self._broken(
            tmp_path, monkeypatch,
            lambda text: "\n".join(line for line in text.split("\n")
                                   if not line.startswith("max_output_tokens:")))

        with pytest.raises(ValueError) as caught:
            config_edit.catalogue()

        message = str(caught.value)
        assert str(target) in message
        assert "max_output_tokens" in message
        assert "relaunch" in message.lower()

    @pytest.mark.parametrize("table", ["tools", "models", "sites"])
    def test_a_flattened_table_names_the_file_and_the_remedy(
            self, tmp_path, monkeypatch, table):
        """The SECOND subscript, not the first: `tree["tools"]`
        answers with the scalar and `[tool]` raises `TypeError: string
        indices must be integers`. Not a ValueError and not an OSError --
        and this is the shape measurement found on top of the two the
        finding reported."""
        target = self._broken(tmp_path, monkeypatch,
                              lambda text: _scalarise(text, table))

        with pytest.raises(ValueError) as caught:
            config_edit.catalogue()

        message = str(caught.value)
        assert str(target) in message
        assert table in message
        assert "relaunch" in message.lower()

    def test_a_file_that_no_longer_parses_names_the_file_and_the_remedy(
            self, tmp_path, monkeypatch):
        """And says the diagnosis rather than guessing at it: the process
        could not have started if this file did not parse, so if it does
        not parse now it has been edited since."""
        target = self._broken(
            tmp_path, monkeypatch,
            lambda text: text.replace("max_output_tokens:", "max_output_tokens: : :", 1))

        with pytest.raises(ValueError) as caught:
            config_edit.catalogue()

        message = str(caught.value)
        assert str(target) in message
        assert "edited since" in message

    def test_every_reader_answers_the_same_way(self, tmp_path, monkeypatch):
        """Five entry points, one answer. `/config` reaches the document
        through `catalogue`, `find`, `matching`, `pending_changes` and
        `file_value`, and a shell that handles one shape per call site is
        a shell that handles three of five."""
        self._broken(
            tmp_path, monkeypatch,
            lambda text: "\n".join(line for line in text.split("\n")
                                   if not line.startswith("max_output_tokens:")))

        for read in (config_edit.catalogue,
                     lambda: config_edit.find("max_output_tokens"),
                     lambda: config_edit.matching("max_"),
                     config_edit.pending_changes,
                     lambda: config_edit.file_value("max_output_tokens")):
            with pytest.raises(ValueError):
                read()

    def test_an_untouched_copy_still_answers(self, tmp_path, monkeypatch):
        """The control, and it is not ceremony: every test above redirects
        CONFIG_PATH, so without this one they would all pass against a
        redirect that simply never worked."""
        _copy_config(tmp_path, monkeypatch)
        config_edit.forget_document()

        assert config_edit.find("max_output_tokens").in_file == 32000
        assert config_edit.file_value("tools.read") is not None
        assert len(config_edit.catalogue()) > 100



_DOCUMENTED_SCALARS = re.compile(r"all (\d+) settable scalars")


def test_the_documented_settable_scalar_count_is_the_one_the_test_walks():
    """A relation over two sentences, not a third assertion about either.

    THIS FIGURE HAS DRIFTED BEFORE AND SAYS SO IN THE SAME BREATH.
    `docs/ARCHITECTURE.md`'s own parenthesis reads "the figure was
    written as 113 in batch 84 and left there through five batches that
    added thirty keys; the test counts, this sentence did not" -- and by
    batch 155 it had drifted again, to 143 against the sweep's 145. A
    sentence that documents its own drift and then drifts is the
    argument for reading it rather than trusting it.

    `_settable_scalars` is shared with the sweep on purpose, so this
    cannot be satisfied by a figure that is right about a different set
    of rows.
    """
    text = (pathlib.Path(__file__).resolve().parents[1]
            / "docs" / "ARCHITECTURE.md").read_text(encoding="utf-8")
    figures = _DOCUMENTED_SCALARS.findall(text)

    assert len(figures) == 1, (
        f"expected exactly one \"all N settable scalars\" in "
        f"ARCHITECTURE.md, found {figures}")
    assert int(figures[0]) == len(_settable_scalars()), (
        f"ARCHITECTURE.md says {figures[0]} settable scalars; the "
        f"catalogue has {len(_settable_scalars())}")


# ---- Batch 257: what a person reads names config.yaml ----------------------

class TestWhatAPersonReadsNamesConfigYaml:
    """The owner's report: harness text still sent people to `config.py`.
    That module is the loader that publishes `config.yaml`'s values as
    UPPER-CASE attributes, not a file to edit, so a message naming it --
    or naming a value by its attribute spelling, which `config.yaml` does
    not contain -- points a reader at nothing they can change.

    Read off every production string literal that is NOT a docstring:
    log formats, exceptions, help texts, transcript lines and tool
    results, the f-string pieces among them. A docstring or a comment is
    for whoever reads the code, where `config.MAX_TOKENS` is the right
    spelling. `config.py` and `config_schema.py` are left out: they are
    the two places the attribute spelling is defined.

    A literal with no space in it is code more often than prose --
    `getattr(config, "PERSIST_SOURCE_TEXT", True)` -- so there only the
    dotted `config.NAME` form counts, which no `getattr` needs. That form
    is how the old /window line said where a window came from, and how
    the shell's mode check labelled its error.
    """

    _DEFINERS = ("config.py", "config_schema.py")

    @staticmethod
    def _literals():
        import ast

        from tests.test_docs_consistency import _production_modules

        root = pathlib.Path(__file__).resolve().parent.parent
        for rel in _production_modules():
            if not rel.endswith(".py") or rel in (
                    TestWhatAPersonReadsNamesConfigYaml._DEFINERS):
                continue
            tree = ast.parse((root / rel).read_text(encoding="utf-8"))
            docstrings = set()
            for node in ast.walk(tree):
                if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef,
                                     ast.AsyncFunctionDef)) and node.body:
                    first = node.body[0]
                    if isinstance(first, ast.Expr) and isinstance(
                            first.value, ast.Constant):
                        docstrings.add(id(first.value))
            for node in ast.walk(tree):
                if (isinstance(node, ast.Constant)
                        and isinstance(node.value, str)
                        and id(node) not in docstrings):
                    yield rel, node.lineno, node.value

    # Exact path-table entries (not reader-facing prose) that legitimately
    # name the repository file `config.py`.
    _PATH_ENTRIES = frozenset({
        ("scripts/plugin_ci.py", "config.py"),
    })

    def test_no_message_sends_a_reader_to_config_py(self):
        named = [f"{rel}:{line}: {text[:70]!r}"
                 for rel, line, text in self._literals()
                 if re.search(r"\bconfig\.py\b", text)
                 and (rel, text) not in self._PATH_ENTRIES]
        assert not named, (
            "these strings name config.py, which is the loader and not a "
            "file to edit -- name config.yaml:\n  " + "\n  ".join(named))

    def test_no_message_names_a_setting_by_its_attribute_spelling(self):
        """`max_injected_refs in config.yaml` rather than
        `config.MAX_INJECTED_REFS`: the second is a name the file a
        reader opens does not contain. Every attribute here is a key's
        upper-case form (`config_schema.as_module_namespace`), so the
        key is always the lower-case name."""
        named = [f"{rel}:{line}: {match.group(0)} in {text[:60]!r}"
                 for rel, line, text in self._literals()
                 for match in [self._attribute_spelling(text)] if match]
        assert not named, (
            "these strings name a setting the way config.py spells it; "
            "config.yaml has the lower-case key:\n  " + "\n  ".join(named))

    @staticmethod
    def _attribute_spelling(text):
        names = "|".join(sorted(name.upper() for name in
                                config_schema.HarnessConfig.model_fields))
        prefix = r"(?:config\.)?" if " " in text else r"config\."
        return re.search(rf"\b{prefix}(?:{names})\b", text)

    def test_the_scan_reads_messages_and_not_docstrings_or_keys(self):
        """The control. `main.py`'s banner is a literal this batch
        changed, and is read; a module docstring is not; a `getattr` key
        is read and passes, and the two spellings it must catch do not."""
        literals = {(rel, text) for rel, _line, text in self._literals()}
        assert ("main.py",
                "  !! REDUCED SECURITY POSTURE -- set in config.yaml") \
            in literals
        assert not any(rel == "tui/themes.py"
                       and text.lstrip().startswith("tui/themes.py")
                       for rel, text in literals)
        assert ("core/reasoning/output_writer.py",
                "PERSIST_SOURCE_TEXT") in literals
        assert not self._attribute_spelling("PERSIST_SOURCE_TEXT")
        assert self._attribute_spelling("config.SHELL_APPROVAL_MODE")
        assert self._attribute_spelling("Raise MAX_INJECTED_REFS first")


def test_authority_key_handles_split_alias_allow_unisolated_host_commands():
    assert config_edit.authority_key("allow_unisolated_host_commands") == "host_inherit_environment"
    assert config_edit.authority_key("ALLOW_UNISOLATED_HOST_COMMANDS") == "host_inherit_environment"
