"""ROADMAP_v4 §177 (CV22 to CV24): an edited file from before the settings
changed their names, carried over with every value kept.

`config_0_4_2.yaml` is what 0.4.2 shipped, values only. What these hold:

- unedited, it runs the harness exactly as 0.4.2 did
- edited, each value is under its new name after an update, the file is this
  release's own with only those lines different, and the report says so
- a launch that stops part way through that update loses nothing at the next
- a whole old file put back by hand is moved the same way
- in a checkout, where nothing rewrites the file, it is read as it stands
"""

import difflib
import json
import os
import shutil
from types import SimpleNamespace

import pytest

import config_edit
import config_moves
import config_schema
import config_update
from tests.test_config_merge_and_confirm import STOPS, _disk_fills_writing
from tests.test_config_update import _read, _set_scalar, _write

OLD_FILE = os.path.join(os.path.dirname(__file__), "config_0_4_2.yaml")


def _facts() -> dict:
    return config_schema.read_document(config_schema.FACTS_PATH)


def _old() -> dict:
    """With the one value the file leaves out, which never changed."""
    return {**config_schema.read_document(OLD_FILE), "hf_oauth_client_id":
            config_schema.read_document()["hf_oauth_client_id"]}


#: The tools added since the old file, which it therefore cannot name.
NEW_TOOLS = ("forget",)


def _plain(value):
    """A constant's value as plain dicts and lists, in no order where the
    code reads it as a set."""
    if hasattr(value, "model_dump"):
        value = value.model_dump()
    if isinstance(value, dict):
        return {key: _plain(entry) for key, entry in value.items()}
    if isinstance(value, (set, frozenset)):
        return sorted(value)
    if isinstance(value, (list, tuple)):
        return [_plain(entry) for entry in value]
    return value


# ---------------------------------------------------------------------------
# ---- The moves themselves -------------------------------------------------
# ---------------------------------------------------------------------------

class TestAnUneditedFileMeansWhatItMeant:

    def test_it_becomes_the_file_this_release_ships(self):
        moved = config_moves.upgrade(_old(), _facts(), _old())
        shipped = config_schema.read_document()
        # The new keys that no old file could hold are the only ones missing,
        # and the tools added since: an update writes an old file's values
        # onto the shipped one, which has them (ROADMAP_v4 §165).
        assert not set(moved.document) - set(shipped)
        for tool in NEW_TOOLS:
            assert tool not in moved.document["tools"]
            del shipped["tools"][tool]
        for name, value in moved.document.items():
            assert value == shipped[name], name
        assert moved.notes == () and moved.ssh == {}

    def test_every_constant_the_code_reads_is_what_it_was(self):
        """Read against the OLD names, so a setting moved to the wrong place
        cannot vouch for itself."""
        now = config_schema.as_module_namespace(
            config_schema.validate(config_schema.read_document()))
        gone = {"allow_unisolated_host_commands", *config_moves.RETIRED_SSH,
                *config_moves.OLD_TOOL_TABLES}
        for name, value in _old().items():
            if name in gone:
                continue
            here = _plain(now[name.upper()])
            if name == "models_rejecting_sampling_params":
                here, value = sorted(here), sorted(value)
            assert here == value, name
        assert now["HOST_INHERIT_ENVIRONMENT"] is False
        assert now["HOST_NO_LIMITS"] is False

    def test_a_file_under_the_new_names_comes_back_equal(self):
        shipped = config_schema.read_document()
        moved = config_moves.upgrade(shipped, _facts())
        assert moved == config_moves.Moved(shipped)

    def test_no_new_name_is_an_old_one_and_every_target_exists(self):
        fields = set(config_schema.HarnessConfig.model_fields)
        for old in _old():
            names = config_moves.new_names(old)
            assert set(names) <= fields, old
            if names:
                assert old not in fields, old
            else:
                assert (old in fields or old in config_moves.GONE
                        or old in config_moves.RETIRED_SSH), old

    def test_the_old_names_of_a_setting_are_the_ones_that_became_it(self):
        for old in _old():
            for name in config_moves.new_names(old):
                assert old in config_moves.old_names(name)


class TestOneWordForTwoSwitches:

    @pytest.mark.parametrize("allow, unasked, word", [
        (False, False, "disabled"), (False, True, "disabled"),
        (True, False, "ask"), (True, True, "allowed")])
    @pytest.mark.parametrize("name", ["host_commands", "wsl_commands"])
    def test_every_pair(self, name, allow, unasked, word):
        switch, free = config_moves.PAIRED[name]
        moved = config_moves.upgrade(
            {**_old(), switch: allow, free: unasked}, _facts(), _old())
        assert moved.document[name] == word
        assert bool(moved.notes) is (unasked and not allow)

    @pytest.mark.parametrize("allow, ask, word", [
        (False, False, "disabled"), (False, True, "disabled"),
        (True, True, "ask"), (True, False, "allowed")])
    def test_every_tool(self, allow, ask, word):
        old = _old()
        old["tool_permissions"]["read"] = allow
        old["tool_approvals"]["read"] = ask
        moved = config_moves.upgrade(old, _facts(), _old())
        assert moved.document["tools"]["read"] == word
        # An `ask` on a tool that is off has no word, so it is said.
        assert any("tools.read" in note for note in moved.notes) is (
            ask and not allow)

    @pytest.mark.parametrize("tool", config_moves.ASKED_BY_MODE)
    def test_a_tool_that_shell_approval_mode_asks_about(self, tool):
        old = _old()
        old["tool_permissions"][tool] = True
        moved = config_moves.upgrade(old, _facts(), _old())
        assert moved.document["tools"][tool] == "allowed"
        assert not moved.notes

    def test_a_value_that_is_not_a_plain_true_is_the_stricter_word(self):
        assert config_moves.word("yes", True) == "disabled"
        assert config_moves.word(True, "yes") == "ask"

    def test_ssh_still_asks_before_every_command(self):
        moved = config_moves.upgrade(
            {**_old(), "allow_ssh_backend": True}, _facts(), _old())
        assert moved.document["ssh_commands"] == "ask"


class TestOneSettingThatBecameTwo:

    @pytest.mark.parametrize("old, value", [
        ("sandbox_memory_mb", 4096),
        ("allow_unisolated_host_commands", True),
        ("max_read_chars", 60000)])
    def test_both_take_its_value(self, old, value):
        moved = config_moves.upgrade({**_old(), old: value}, _facts(), _old())
        for name in config_moves.SPLIT[old]:
            assert moved.document[name] == value

    def test_max_read_chars_in_a_new_file_is_only_itself(self):
        """It kept its name, so splitting it again would undo a choice."""
        shipped = config_schema.read_document()
        moved = config_moves.upgrade(
            {**shipped, "max_read_chars": 60000}, _facts())
        assert moved.document["max_tool_output_chars"] == \
            shipped["max_tool_output_chars"]


class TestTheTablesOfFacts:

    def test_only_what_you_changed_becomes_an_entry(self):
        old = _old()
        old["model_context_windows"]["my-model"] = 64000
        old["domain_authority_suffixes"]["mylab.org"] = 0.8
        moved = config_moves.upgrade(old, _facts(), _old())
        assert moved.document["models"] == {
            "my-model": {"context_window": 64000}}
        assert moved.document["sites"]["domains"] == {"mylab.org": 0.8}

    def test_an_entry_you_took_out_stays_out(self):
        old = _old()
        site = next(iter(old["domain_authority_suffixes"]))
        del old["domain_authority_suffixes"][site]
        moved = config_moves.upgrade(old, _facts(), _old())
        assert moved.document["sites"]["domains"] == {site: None}
        shipped = config_schema.read_document()
        cfg = config_schema.validate(
            {**shipped, **moved.document,
             "tools": {**shipped["tools"], **moved.document["tools"]}})
        assert site not in config_schema.effective_facts(cfg)[
            "domain_authority_suffixes"]

    def test_a_fact_this_release_corrected_is_not_taken_for_yours(self):
        """What the old file SHIPPED with is what says which are yours."""
        facts = _facts()
        model = next(iter(_old()["model_context_windows"]))
        facts["model_context_windows"][model] = 1
        moved = config_moves.upgrade(_old(), facts, _old())
        assert moved.document["models"] == {}

    def test_a_model_you_marked_as_refusing_temperature(self):
        old = _old()
        old["models_rejecting_sampling_params"].append("my-model")
        moved = config_moves.upgrade(old, _facts(), _old())
        assert moved.document["models"] == {
            "my-model": {"sampling_params": False}}


class TestAFileWithBothNames:
    """CV23. A security setting takes the stricter of the two; any other takes
    the one under the new name. The launch says so either way."""

    def _both(self, **typed):
        return config_moves.upgrade(
            {**config_schema.read_document(), **typed}, _facts())

    def test_the_new_name_wins(self):
        moved = self._both(max_tokens=20000, max_output_tokens=30000)
        assert moved.document["max_output_tokens"] == 30000
        assert "Remove max_tokens" in moved.notes[0]

    @pytest.mark.parametrize("typed, name, value", [
        ({"allow_host_backend": True, "auto_approve_host_commands": True,
          "host_commands": "disabled"}, "host_commands", "disabled"),
        ({"allow_host_backend": False, "host_commands": "allowed"},
         "host_commands", "disabled"),
        ({"sandbox_max_file_mb": 100, "shell_max_file_mb": 0},
         "shell_max_file_mb", 100),
        ({"sandbox_max_file_mb": 0, "shell_max_file_mb": 100},
         "shell_max_file_mb", 100),
        ({"allow_unisolated_host_commands": True,
          "host_no_limits": False}, "host_no_limits", False)])
    def test_a_security_setting_takes_the_stricter(self, typed, name, value):
        moved = self._both(**typed)
        assert moved.document[name] == value
        assert any("the stricter value" in note for note in moved.notes)

    def test_a_tool_takes_the_stricter_word(self):
        shipped = config_schema.read_document()
        moved = self._both(
            tools={**shipped["tools"], "read": "ask"},
            tool_permissions={"read": True}, tool_approvals={"read": False})
        assert moved.document["tools"]["read"] == "ask"
        assert any("tools for read" in note for note in moved.notes)

    def test_half_a_pair_typed_into_a_new_file_turns_nothing_on(self):
        moved = self._both(tool_approvals={"write": False})
        assert moved.document["tools"]["write"] == "disabled"


# ---------------------------------------------------------------------------
# ---- An update across the change ------------------------------------------
# ---------------------------------------------------------------------------

#: What a user changed in 0.4.2's file, and the same thing under the names
#: this release has.
EDITS = {
    "max_tokens": 20000,
    "allow_host_backend": "true",
    "tool_permissions.read": "true",
    "max_read_chars": 60000,
    "scholar_mailto": "me@example.org",
}
CARRIED = {
    "max_output_tokens": 20000,
    "host_commands": "ask",
    "tools.read": "allowed",
    "max_read_chars": 60000,
    "max_tool_output_chars": 60000,
    "scholar_mailto": "me@example.org",
}


@pytest.fixture
def box(tmp_path, monkeypatch):
    """An install of 0.4.2, edited, whose files npm has just replaced with
    this release's. `run` is the launch after it."""
    root = tmp_path / "package"
    root.mkdir()
    live = root / "config.yaml"
    shipped = _read(config_schema.CONFIG_PATH)
    shutil.copyfile(OLD_FILE, live)
    monkeypatch.setattr(config_schema, "CONFIG_PATH", str(live))
    monkeypatch.setattr(config_update, "LIVE", str(live))
    monkeypatch.setattr(config_update, "CONFIG_HOME",
                        str(tmp_path / "config-home"))
    state = config_update.state_dir(str(live))

    def bump(version):
        (root / "package.json").write_text(
            json.dumps({"version": version}), encoding="utf-8")

    def run():
        config_edit.forget_document()
        return config_update.reconcile(live=str(live))

    def edit(**edits):
        for name, value in edits.items():
            _set_scalar(str(live), name, value)

    def update():
        """The session that made the edits ends, and the release lands."""
        assert config_update.mirror(live=str(live)).action == "mirrored"
        box.edited = _read(live)
        _write(live, shipped)
        bump("0.5.0")

    # 0.4.2 adopted its own file with its own code, which kept these three.
    os.makedirs(state)
    for name in (config_update.SHIPPED_FILE, config_update.YOURS_FILE):
        shutil.copyfile(OLD_FILE, os.path.join(state, name))
    _write(os.path.join(state, config_update.VERSION_FILE), "0.4.2")
    bump("0.4.2")

    box = SimpleNamespace(live=live, state=state, run=run, edit=edit,
                          bump=bump, update=update, shipped=shipped)
    yield box
    config_edit.forget_document()


def _held(path) -> dict:
    return config_update.leaves(config_schema.read_document(str(path)))


class TestAnUpdateAcrossTheChange:

    def test_every_edit_is_under_its_new_name(self, box):
        box.edit(**EDITS)
        box.update()
        report = box.run()
        assert report.action == "updated"
        assert report.dropped == []
        held = _held(box.live)
        assert {name: held[name] for name in CARRIED} == CARRIED

    def test_the_file_is_this_release_s_with_only_those_lines_changed(
            self, box):
        """Every comment, group and new setting arrives."""
        box.edit(**EDITS)
        box.update()
        box.run()
        changed = [line for line in difflib.unified_diff(
            box.shipped.split("\n"), _read(box.live).split("\n"),
            lineterm="", n=0) if line[0] == "+" and line[:3] != "+++"]
        assert len(changed) == len(CARRIED), changed

    def test_an_unedited_file_changes_nothing_and_drops_nothing(self, box):
        box.update()
        report = box.run()
        assert _read(box.live) == box.shipped
        assert report.dropped == [] and report.restored == []

    def test_the_report_says_the_old_name_and_where_the_old_file_is(
            self, box):
        box.edit(**EDITS)
        box.update()
        said = "\n".join(box.run().lines())
        assert "max_output_tokens" in said and "max_tokens" in said
        kept = os.path.join(box.state, "before-0.4.2.yaml")
        assert kept in said
        assert _read(kept) == box.edited

    def test_the_next_update_carries_them_again(self, box):
        box.edit(**EDITS)
        box.update()
        box.run()
        _write(box.live, box.shipped)
        box.bump("0.5.1")
        assert box.run().dropped == []
        held = _held(box.live)
        assert {name: held[name] for name in CARRIED} == CARRIED

    def test_a_trigger_that_did_nothing_does_not_start_to(self, box):
        """`compaction_trigger_tokens` had no effect in config.yaml before
        this release. Carrying the number would change when chats condense."""
        box.edit(compaction_trigger_tokens=90000)
        box.update()
        report = box.run()
        assert _held(box.live)["compaction_trigger_tokens"] == "auto"
        assert any("90000" in note for note in report.notes)

    def test_the_ssh_keys_are_kept_aside_for_the_launch(self, box):
        box.edit(ssh_host="lab.example", ssh_port=2222)
        box.update()
        report = box.run()
        assert report.dropped == []
        assert config_update.carried_ssh(str(box.live)) == {
            "ssh_host": "lab.example", "ssh_port": 2222}
        config_update.forget_carried_ssh(str(box.live))
        assert config_update.carried_ssh(str(box.live)) == {}

    def test_a_hardened_install_stays_hardened(self, box):
        """Judged by the preset's own list, under the new names."""
        old = _old()
        for name, value in {
                "preset": "hardened", "shell_approval_mode": "always",
                "sandbox_drop_capabilities": "true",
                "sandbox_run_as_user": "true",
                "sandbox_read_only_root": "true",
                "sandbox_max_disk_growth_mb": 4096,
                "sandbox_max_file_mb": 1024,
                "tool_approvals.write": "true",
                "tool_approvals.edit": "true",
                "file_link_escape": "refuse",
                "file_outside_warning": "true",
                "file_hook_write": "refuse"}.items():
            assert name.partition(".")[0] in old
            box.edit(**{name: value})
        box.update()
        assert box.run().dropped == []
        assert config_schema.preset_state(
            config_schema.read_document(str(box.live))) == \
            config_schema.PresetState(base="hardened")

    @pytest.mark.parametrize("stop", list(STOPS))
    def test_a_launch_that_stopped_part_way_loses_nothing(
            self, box, monkeypatch, stop):
        box.edit(**EDITS, ssh_host="lab.example")
        box.update()
        with _disk_fills_writing(monkeypatch, STOPS[stop]):
            assert box.run().action == "failed"
        box.run()
        held = _held(box.live)
        assert {name: held[name] for name in CARRIED} == CARRIED
        assert config_update.carried_ssh(str(box.live))["ssh_host"] == \
            "lab.example"
        assert _read(os.path.join(box.state, "before-0.4.2.yaml")) == \
            box.edited


class TestAnOldFilePutBackByHand:
    """CV24: the kept copy is the way back, so it has to work as one."""

    def test_its_values_go_onto_this_release_s_file(self, box):
        box.edit(**EDITS)
        box.update()
        box.run()
        _write(box.live, box.edited)
        report = box.run()
        assert report.action == "refiled"
        held = _held(box.live)
        assert {name: held[name] for name in CARRIED} == CARRIED
        assert "tool_permissions" not in _read(box.live)
        assert box.run().action != "refiled", "moved twice"


class TestACheckout:
    """Nothing rewrites the file there, so it has to be read as it is."""

    def test_old_names_typed_into_the_new_file_are_read(self, tmp_path):
        """What a merge of somebody's own branch, or an old guide, leaves."""
        target = tmp_path / "config.yaml"
        shipped = _read(config_schema.CONFIG_PATH)
        assert shipped.count("\nmax_output_tokens: 32000\n") == 1
        _write(target, shipped.replace("\nmax_output_tokens: 32000\n",
                                       "\nmax_tokens: 20000\n"))
        assert config_schema.load(path=str(target)).max_output_tokens == 20000
        assert "max_tokens: 20000" in _read(target)

    def test_a_whole_old_file_says_what_to_do(self, tmp_path, monkeypatch):
        """It lacks every setting added since, and nothing here knows which
        of its values are yours."""
        monkeypatch.setattr(config_schema, "CONFIG_PATH", OLD_FILE)
        monkeypatch.setattr(config_schema, "_cached", None)
        with pytest.raises(ValueError) as caught:
            config_schema.load(force=True)
        said = str(caught.value)
        assert "from before the settings were renamed" in said
        assert "git checkout" in said and "/config" in said
