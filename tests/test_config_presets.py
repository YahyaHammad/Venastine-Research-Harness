"""
ROADMAP_v3 §141 (CP1-CP10): the three presets, the `custom` state worked out
from the values, the write-through, the update fill, and what a launch and a
failed command say.

THE DRIFT GUARD IS THE FIRST CLASS, and it is the reason this file exists
before anything else in it. The owner's hardened preset is "the security
measures that ship off by default", and that set grows: §132 added three,
§140 two more, each measured to break an ordinary workflow and so shipped off.
A knob added next batch would ship off and stay off under hardened, silently,
unless something made its author decide. So every authority key must be a
preset key or named in `OUTSIDE_PRESETS` with a reason, every posture field
must map to a preset key, every tool that ships off must be one, and hardened
must tighten every key that ships at its loose end unless
`HARDENED_LEAVES_LOOSE` says why not. `TestTheGuardBites` shows each check
failing on the shape it exists to catch.

Every write here goes to a copy of config.yaml in tmp_path: the shipped file
is read, never written.
"""

import dataclasses
import shutil
import typing

import pytest

import config
import config_edit
import config_schema
import config_update
from core import presets
from core import session_wake as sw
from core.shell_sessions import EXITED, KILL_DISK, KILLED, WakeEvent
from security import posture


def _copy_config(tmp_path, monkeypatch):
    """Point the schema at a throwaway copy and hand back its path."""
    target = tmp_path / "config.yaml"
    shutil.copyfile(config_schema.CONFIG_PATH, target)
    monkeypatch.setattr(config_schema, "CONFIG_PATH", str(target))
    config_edit.forget_document()
    return target


def _shipped() -> dict:
    """config.yaml as it ships, raw: what the default preset must equal."""
    return config_schema.read_document()


# ---------------------------------------------------------------------------
# ---- The drift guard (CP10) -----------------------------------------------
# ---------------------------------------------------------------------------

#: Posture field -> the config.yaml key it is bound from. Held against the
#: real binding below, so a wrong entry fails rather than vouching for itself.
_POSTURE_KEYS = {
    "shell_approval_mode": "shell_approval_mode",
    "allow_insecure_fallback": "host_fallback",
    "host_inherit_environment": "host_inherit_environment",
    "host_no_limits": "host_no_limits",
    "allow_git_writes": "allow_git_writes",
    "redact_tool_outputs": "redact_tool_outputs",
    "sandbox_pass_proxy": "sandbox_pass_proxy",
    # ROADMAP_v3 §142 (LE5).
    "file_link_escape": "file_link_escape",
    "file_outside_warning": "file_outside_warning",
    # ROADMAP_v3 §143 (HK2).
    "file_hook_write": "file_hook_write",
}
#: ROADMAP_v4 §177 (CV5). Two fields for one key: its word is `disabled` for
#: neither, `ask` for the first and `allowed` for both.
_WORD_KEYS = {
    "host_commands": ("allow_host_backend", "auto_approve_host_commands"),
    "wsl_commands": ("allow_wsl_backend", "auto_approve_wsl_commands"),
    "ssh_commands": ("allow_ssh_backend",),
}
_HARDENING_KEYS = {
    "no_new_privileges": "sandbox_no_new_privileges",
    "drop_capabilities": "sandbox_drop_capabilities",
    "run_as_user": "sandbox_run_as_user",
    "read_only_root": "sandbox_read_only_root",
    "drop_mknod_setfcap": "sandbox_drop_mknod_setfcap",
}
_DISK_KEYS = {
    "min_free_mb": "shell_min_free_disk_mb",
    "max_growth_mb": "shell_max_disk_growth_mb",
    "max_file_mb": "shell_max_file_mb",
}
#: Posture fields no preset sets, and why. `redact_off_env` is the
#: environment's, not a key; the classifier is `OUTSIDE_PRESETS`' first row.
_POSTURE_OUTSIDE = {"redact_off_env", "shell_classifier"}


def _rank(name: str, value) -> tuple:
    """A value's place on its key's scale, loosest lowest."""
    direction = config_schema.PRESET_DIRECTION[name]
    if direction == "on":
        return (int(bool(value)),)
    if direction == "off":
        return (int(not value),)
    if direction == "cap":
        return (0,) if value == 0 else (1, -value)
    if direction == "floor":
        return (0,) if value == 0 else (1, value)
    if direction == "order":
        return (config_schema.PRESET_ORDERS[name].index(value),)
    return (config_schema.SHELL_MODE_STRICTNESS.index(value),)


def _at_loose_end(name: str, value) -> bool:
    """Whether a value leaves room to tighten: off where on protects, on
    where off protects, a bound at 0, a mode short of `always`."""
    direction = config_schema.PRESET_DIRECTION[name]
    if direction == "on":
        return not value
    if direction == "off":
        return bool(value)
    if direction in ("cap", "floor"):
        return value == 0
    if direction == "order":
        return value != config_schema.PRESET_ORDERS[name][-1]
    return value != config_schema.SHELL_MODE_STRICTNESS[-1]


def _unplaced(authority, scalars, outside) -> set:
    """Authority keys neither a preset sets nor named outside them."""
    return set(authority) - set(scalars) - set(outside)


def _loose_in_hardened(presets_table, leaves_loose) -> list:
    """Keys the default ships loose that hardened did not tighten and no
    entry in `leaves_loose` explains."""
    default, hardened = presets_table["default"], presets_table["hardened"]
    return [name for name in config_schema.PRESET_LEAVES
            if _at_loose_end(name, default[name])
            and _rank(name, hardened[name]) <= _rank(name, default[name])
            and name not in leaves_loose]


class TestEveryKnobIsPlaced:
    """CP10. A new security knob cannot ship without a decision about
    hardened."""

    def test_every_authority_key_is_set_by_the_presets_or_named_outside(self):
        unplaced = _unplaced(config_schema.HARNESS_AUTHORITY_KEYS,
                             config_schema.PRESET_SCALARS,
                             config_schema.OUTSIDE_PRESETS)
        assert not unplaced, (
            f"{sorted(unplaced)} decide what this harness may do and no "
            f"preset sets them. Add each to PRESET_SCALARS with a value in "
            f"every preset -- hardened's the strict one -- or to "
            f"OUTSIDE_PRESETS with the reason no preset should touch it.")

    def test_the_outside_list_names_only_authority_keys_with_reasons(self):
        for key, reason in config_schema.OUTSIDE_PRESETS.items():
            assert key in config_schema.HARNESS_AUTHORITY_KEYS, key
            assert key not in config_schema.PRESET_SCALARS, key
            assert reason.strip(), key

    def test_every_preset_scalar_is_an_authority_key(self):
        """A preset writes them without asking each one separately, which
        is defensible only behind the authority gate `preset` itself has."""
        assert set(config_schema.PRESET_SCALARS) <= \
            config_schema.HARNESS_AUTHORITY_KEYS

    def test_every_posture_field_maps_to_a_preset_key(self):
        fields = {f.name for f in dataclasses.fields(posture.Posture)}
        assert fields == (set(_POSTURE_KEYS) | _POSTURE_OUTSIDE
                          | {field for pair in _WORD_KEYS.values()
                             for field in pair}
                          | {"container_hardening", "disk_bounds"}), (
            "the posture has a field this test does not place: map it to "
            "the config.yaml key it is bound from, and make that key a "
            "preset key or name it outside")
        assert {f.name for f in dataclasses.fields(
            posture.ContainerHardening)} == set(_HARDENING_KEYS)
        assert {f.name for f in dataclasses.fields(
            posture.DiskBounds)} == set(_DISK_KEYS)
        mapped = (set(_POSTURE_KEYS.values()) | set(_HARDENING_KEYS.values())
                  | set(_DISK_KEYS.values()) | set(_WORD_KEYS))
        assert mapped == set(config_schema.PRESET_SCALARS)

    def test_the_map_above_is_the_binding_posture_really_makes(
            self, monkeypatch):
        """The map is checked against the bound posture, not trusted: each
        key moved on `config` moves exactly the field it names."""
        default = config_schema.PRESETS["default"]
        for field, key in _HARDENING_KEYS.items():
            monkeypatch.setattr(config, config_schema.constant_name(key), not default[key])
            assert getattr(posture.hardening_from_config(), field) is \
                (not default[key]), key
        for field, key in _DISK_KEYS.items():
            monkeypatch.setattr(config, config_schema.constant_name(key), 777)
            assert getattr(posture.disk_bounds_from_config(), field) == 777
        for field, key in _POSTURE_KEYS.items():
            if key == "shell_approval_mode":
                value = "always"
            elif config_schema.PRESET_DIRECTION[key] == "order":
                # Any value but the default's, off its own scale.
                value = next(other for other in config_schema.PRESET_ORDERS[key]
                             if other != default[key])
            else:
                value = not default[key]
            monkeypatch.setattr(config, config_schema.constant_name(key), value)
            assert posture.config_fields()[field] == value, key
        for key, fields in _WORD_KEYS.items():
            for field, constant in zip(fields,
                                       config_schema.constant_names(key)):
                assert posture.config_fields()[field] is False
                monkeypatch.setattr(config, constant, True)
                assert posture.config_fields()[field] is True, key

    def test_every_tool_that_ships_off_is_a_preset_leaf(self):
        """A tool that ships off reads, writes or runs something here; the
        presets decide each of them, so a new one has to be placed."""
        shipped = _shipped()["tools"]
        off = {f"tools.{tool}" for tool, word in shipped.items()
               if word == "disabled"}
        assert off <= set(config_schema.PRESET_TOOL_LEAVES), sorted(
            off - set(config_schema.PRESET_TOOL_LEAVES))

    def test_every_preset_sets_exactly_the_preset_leaves(self):
        assert tuple(config_schema.PRESETS) == config_schema.PRESET_NAMES
        for name, values in config_schema.PRESETS.items():
            assert set(values) == set(config_schema.PRESET_LEAVES), name
        assert set(config_schema.PRESET_DIRECTION) == \
            set(config_schema.PRESET_LEAVES)

    def test_the_names_are_the_schema_s_own(self):
        assert typing.get_args(config_schema.PresetName) == \
            config_schema.PRESET_NAMES
        assert config_schema.CUSTOM not in config_schema.PRESET_NAMES
        assert set(config_schema.SHELL_MODE_STRICTNESS) == set(
            typing.get_args(config_schema.ShellApprovalMode))

    def test_the_default_preset_is_what_config_yaml_ships(self):
        document = _shipped()
        assert document[config_schema.PRESET_KEY] == "default"
        for name, value in config_schema.PRESETS["default"].items():
            assert config_schema.leaf_value(document, name) == value, name
        assert config_schema.preset_state(document) == \
            config_schema.PresetState(base="default")

    def test_hardened_is_never_looser_than_default(self):
        default = config_schema.PRESETS["default"]
        hardened = config_schema.PRESETS["hardened"]
        for name in config_schema.PRESET_LEAVES:
            assert _rank(name, hardened[name]) >= _rank(name, default[name]), \
                name

    def test_hardened_tightens_every_key_that_ships_loose(self):
        loose = _loose_in_hardened(config_schema.PRESETS,
                                   config_schema.HARDENED_LEAVES_LOOSE)
        assert not loose, (
            f"{loose} ship at their loose end and hardened leaves them "
            f"there. Tighten each in PRESETS['hardened'], or name it in "
            f"HARDENED_LEAVES_LOOSE with the reason.")
        for name, reason in config_schema.HARDENED_LEAVES_LOOSE.items():
            assert name in config_schema.PRESET_LEAVES and reason.strip()

    def test_hardened_is_the_owner_s_list(self):
        """CP5, value by value, so a change to the list is a change here."""
        hardened = config_schema.PRESETS["hardened"]
        moved = {name: value for name, value in hardened.items()
                 if value != config_schema.PRESETS["default"][name]}
        assert moved == {
            "shell_approval_mode": "always",
            "sandbox_drop_capabilities": True,
            "sandbox_run_as_user": True,
            "sandbox_read_only_root": True,
            "shell_max_disk_growth_mb": 4096,
            "shell_max_file_mb": 1024,
            # ROADMAP_v3 §142 (LE5), the owner's choice.
            "file_link_escape": "refuse",
            "file_outside_warning": True,
            # ROADMAP_v3 §143 (HK2), the owner's choice.
            "file_hook_write": "refuse",
        }

    def test_an_order_key_reads_its_values_from_the_schema(self):
        """LE5. `file_link_escape`'s scale is the schema's own Literal,
        loosest first, so the guard ranks `refuse` above `ask` without a
        second list to keep in step."""
        assert config_schema.PRESET_DIRECTION["file_link_escape"] == "order"
        assert config_schema.PRESET_ORDERS["file_link_escape"] == \
            typing.get_args(config_schema.LinkEscapeAnswer) == ("ask", "refuse")
        assert set(config_schema.PRESET_ORDERS) == {
            name for name, kind in config_schema.PRESET_DIRECTION.items()
            if kind == "order"}

    def test_permissive_never_turns_on_the_host_fallback(self):
        """CP6, the one thing the request named, and the backends that are
        not sandboxes at all."""
        permissive = config_schema.PRESETS["permissive"]
        for key in ("host_fallback", "host_inherit_environment",
                    "host_no_limits"):
            assert permissive[key] is False, key
        for key in _WORD_KEYS:
            assert permissive[key] == "disabled", key
        assert permissive["redact_tool_outputs"] is True
        default = config_schema.PRESETS["default"]
        for name in config_schema.PRESET_LEAVES:
            if name.startswith("sandbox_"):
                assert permissive[name] == default[name], name

    def test_permissive_is_the_owner_s_list(self):
        permissive = config_schema.PRESETS["permissive"]
        moved = {name: value for name, value in permissive.items()
                 if value != config_schema.PRESETS["default"][name]}
        assert moved == {
            "shell_approval_mode": "contained",
            "allow_git_writes": True,
            **{f"tools.{tool}": "allowed" for tool in (
                "read", "view_image", "write", "edit", "shell",
                "shell_background", "shell_monitor", "shell_interactive",
                "shell_input")},
        }


class TestTheGuardBites:
    """Each check above, failing on the shape it exists to catch."""

    def test_a_new_authority_key_is_reported(self):
        authority = set(config_schema.HARNESS_AUTHORITY_KEYS) | {
            "sandbox_new_knob"}
        assert _unplaced(authority, config_schema.PRESET_SCALARS,
                         config_schema.OUTSIDE_PRESETS) == {"sandbox_new_knob"}

    def test_a_knob_hardened_forgot_is_reported(self):
        table = {name: dict(values)
                 for name, values in config_schema.PRESETS.items()}
        table["hardened"]["sandbox_read_only_root"] = False
        assert _loose_in_hardened(table, {}) == ["sandbox_read_only_root"]
        assert _loose_in_hardened(
            table, {"sandbox_read_only_root": "a reason"}) == []


# ---------------------------------------------------------------------------
# ---- The state, worked out from the values (CP4) --------------------------
# ---------------------------------------------------------------------------

def _document(base: str, **changes) -> dict:
    """A raw document holding `base`'s values, with dotted `changes`."""
    document = _shipped()
    document = {**document, "tools": dict(document["tools"])}
    values = {**config_schema.PRESETS[base],
              **{name.replace("__", "."): value
                 for name, value in changes.items()}}
    for name, value in values.items():
        if "." in name:
            table, leaf = name.split(".", 1)
            document[table][leaf] = value
        else:
            document[name] = value
    document[config_schema.PRESET_KEY] = base
    return document


class TestTheStateIsWorkedOutFromTheValues:

    @pytest.mark.parametrize("name", config_schema.PRESET_NAMES)
    def test_a_file_holding_a_preset_is_that_preset(self, name):
        state = config_schema.preset_state(_document(name))
        assert state == config_schema.PresetState(base=name)
        assert state.name == name and state.describe() == name

    def test_one_edit_makes_it_custom_from_its_base(self):
        state = config_schema.preset_state(
            _document("hardened", tools__shell="allowed"))
        assert state.name == config_schema.CUSTOM
        assert state.differs == ("tools.shell",)
        assert state.describe() == (
            "custom (from hardened: 1 key differs -- tools.shell)")

    def test_a_long_list_is_cut(self):
        state = config_schema.preset_state(_document(
            "default", **{name.replace(".", "__"): value for name, value in
                          config_schema.PRESETS["hardened"].items()}))
        # 9 since ROADMAP_v4 §177: a tool's word holds no answer for a tool
        # that is off, so write and edit are not in it.
        assert len(state.differs) == 9
        assert state.describe().endswith(", and 5 more)")

    def test_the_validated_config_answers_as_the_document_does(self):
        cfg = config_schema.validate(_document(
            "permissive", sandbox_run_as_user=True))
        state = config_schema.preset_state(cfg)
        assert (state.base, state.differs) == (
            "permissive", ("sandbox_run_as_user",))

    def test_a_file_from_before_presets_reads_against_default(self):
        document = _document("default", allow_git_writes=True)
        del document[config_schema.PRESET_KEY]
        assert config_schema.preset_state(document) == \
            config_schema.PresetState(base="default",
                                      differs=("allow_git_writes",))

    def test_custom_is_not_a_value_the_line_takes(self):
        document = _document("default")
        document[config_schema.PRESET_KEY] = "custom"
        with pytest.raises(ValueError, match="preset"):
            config_schema.validate(document)


# ---------------------------------------------------------------------------
# ---- Applying one writes every key it covers (CP3) ------------------------
# ---------------------------------------------------------------------------

class TestApplyingAPresetWritesEveryKey:

    @pytest.mark.parametrize("name", ("hardened", "permissive"))
    def test_the_line_and_the_values_are_written_together(
            self, name, tmp_path, monkeypatch):
        path = _copy_config(tmp_path, monkeypatch)
        proposal = config_edit.propose("preset", name)
        moved = {leaf for leaf, value in config_schema.PRESETS[name].items()
                 if value != config_schema.PRESETS["default"][leaf]}
        assert {leaf for leaf, _, _ in proposal.also} == moved
        # One line for `preset:` and one per key, and nothing else in a
        # 1,400-line file moves.
        assert len(proposal.lines) == 1 + len(moved)
        config_edit.commit(proposal)
        written = config_schema.load(path=str(path))
        assert config_schema.preset_state(written) == \
            config_schema.PresetState(base=name)

    def test_applying_it_again_puts_an_edited_key_back(
            self, tmp_path, monkeypatch):
        path = _copy_config(tmp_path, monkeypatch)
        config_edit.commit(config_edit.propose("preset", "hardened"))
        config_edit.commit(config_edit.propose("sandbox_run_as_user", False))
        state = config_schema.preset_state(config_schema.load(path=str(path)))
        assert state.differs == ("sandbox_run_as_user",)
        again = config_edit.propose("preset", "hardened")
        assert again.also == (("sandbox_run_as_user", False, True),)
        config_edit.commit(again)
        assert not config_schema.preset_state(
            config_schema.load(path=str(path))).differs

    def test_the_preset_already_in_force_writes_nothing(
            self, tmp_path, monkeypatch):
        _copy_config(tmp_path, monkeypatch)
        proposal = config_edit.propose("preset", "default")
        assert proposal.lines == [] and proposal.also == ()

    def test_an_unknown_name_is_refused_by_the_schema(
            self, tmp_path, monkeypatch):
        _copy_config(tmp_path, monkeypatch)
        with pytest.raises(ValueError, match="preset"):
            config_edit.propose("preset", "custom")

    def test_a_covered_key_that_moved_while_it_waited_stops_the_write(
            self, tmp_path, monkeypatch):
        """UC1's rule, over the whole list the confirmation showed."""
        path = _copy_config(tmp_path, monkeypatch)
        proposal = config_edit.propose("preset", "hardened")
        text = path.read_text(encoding="utf-8")
        assert text.count("\nallow_git_writes: false\n") == 1
        path.write_text(text.replace("\nallow_git_writes: false\n",
                                     "\nallow_git_writes: true\n"),
                        encoding="utf-8")
        with pytest.raises(config_edit.KeyMoved) as moved:
            config_edit.commit(proposal)
        assert moved.value.name == "allow_git_writes"
        assert "\nallow_git_writes: true\n" in path.read_text(encoding="utf-8")

    def test_an_unrelated_edit_while_it_waited_is_kept(
            self, tmp_path, monkeypatch):
        path = _copy_config(tmp_path, monkeypatch)
        proposal = config_edit.propose("preset", "hardened")
        text = path.read_text(encoding="utf-8")
        assert text.count("\nmax_output_tokens: 32000\n") == 1
        path.write_text(text.replace("\nmax_output_tokens: 32000\n",
                                     "\nmax_output_tokens: 31000\n"),
                        encoding="utf-8")
        written = config_edit.commit(proposal)
        assert written is not proposal
        result = config_schema.load(path=str(path))
        assert result.max_output_tokens == 31000
        assert config_schema.preset_state(result).name == "hardened"


class TestConfigSaysWhatThePresetSays:
    """CP7's /config half: read from the file, which is what /config edits."""

    def test_the_preset_row_names_the_state_and_each_preset(
            self, tmp_path, monkeypatch):
        _copy_config(tmp_path, monkeypatch)
        config_edit.commit(config_edit.propose("preset", "hardened"))
        config_edit.commit(config_edit.propose("tools.read", "ask"))
        lines = config_edit.explain("preset")
        assert ("This config is custom (from hardened: 1 key differs -- "
                "tools.read).") in lines
        assert any(line.startswith("  hardened: shell_approval_mode always")
                   for line in lines)
        assert "  default: the values config.yaml ships with" in lines
        assert any("AUTHORITY. This decides every security and tool key"
                   in line for line in lines)

    def test_a_covered_key_says_what_its_preset_sets(
            self, tmp_path, monkeypatch):
        _copy_config(tmp_path, monkeypatch)
        config_edit.commit(config_edit.propose("preset", "hardened"))
        assert ("Preset: hardened sets this to true, and config.yaml still "
                "holds it.") in config_edit.explain("sandbox_run_as_user")
        config_edit.commit(config_edit.propose("sandbox_run_as_user", False))
        assert any("so this config is custom (from hardened); /config "
                   "preset hardened puts it back." in line
                   for line in config_edit.explain("sandbox_run_as_user"))

    def test_a_key_no_preset_covers_says_nothing_about_one(
            self, tmp_path, monkeypatch):
        _copy_config(tmp_path, monkeypatch)
        assert not any("reset" in line.lower() or "Preset:" in line
                       for line in config_edit.explain("max_output_tokens"))


# ---------------------------------------------------------------------------
# ---- An update carries the preset to the keys it adds (CP4) ---------------
# ---------------------------------------------------------------------------

def _without(document: dict, name: str) -> dict:
    """`document` as an older release shipped it, before `name` existed."""
    table, leaf = name.split(".", 1) if "." in name else (None, name)
    copy = {**document, "tools": dict(document["tools"])}
    if table:
        del copy[table][leaf]
    else:
        del copy[leaf]
    return copy


class TestAnUpdateCarriesThePreset:

    def test_a_key_the_release_adds_takes_the_base_preset_s_value(self):
        theirs = _shipped()
        was = _without(_without(theirs, "file_hook_write"),
                       "shell_max_file_mb")
        base, filled = config_update.preset_fill(
            {"preset": "hardened"}, was, theirs)
        assert base == "hardened"
        assert filled == {"file_hook_write": "refuse",
                          "shell_max_file_mb": 1024}

    @pytest.mark.parametrize("mine", [{"preset": "default"}, {},
                                      {"preset": "nonsense"}])
    def test_default_and_a_file_without_a_base_get_the_shipped_value(
            self, mine):
        theirs = _shipped()
        assert config_update.preset_fill(
            mine, _without(theirs, "tools.edit"), theirs) == ("", {})

    def test_the_adoption_fallback_fills_nothing(self):
        assert config_update.preset_fill(
            {"preset": "hardened"}, None, _shipped()) == ("", {})

    def test_the_report_names_them_apart_from_the_user_s_own(self):
        report = config_update.Report(
            action="updated", detail="0.3.42 -> 0.3.43",
            preset_filled=[("shell_max_file_mb", 1024)],
            preset_base="hardened", added=["shell_max_file_mb"])
        assert not report.quiet
        lines = report.lines()
        assert ("  preset  : 1 new setting(s) set as the hardened preset "
                "sets them") in lines
        assert "    shell_max_file_mb = 1024   [AUTHORITY]" in lines
        assert any("unless the preset set them: shell_max_file_mb" in line
                   for line in lines)


def test_a_settings_file_cannot_name_a_preset():
    """R12's rule: a project's settings.json beats the user's."""
    from core import config_loader

    with pytest.raises(ValueError, match="preset is deliberately not"):
        config_loader._validate_settings({"preset": "permissive"}, "here")


# ---------------------------------------------------------------------------
# ---- What a launch says (CP7) ---------------------------------------------
# ---------------------------------------------------------------------------

class TestWhatALaunchSays:

    def test_hardened_says_what_it_breaks_with_the_preset_s_figures(self):
        line = presets.launch_line(config_schema.PresetState(base="hardened"))
        assert line.startswith("[preset] hardened: every shell command asks")
        assert "chown" in line and "installing into the image fail" in line
        assert "4,096 MB of disk" in line and "1,024 MB" in line

    def test_default_says_how_to_switch(self):
        line = presets.launch_line(config_schema.PresetState(base="default"))
        assert line.startswith("[preset] default:")
        assert "--preset hardened or --preset permissive" in line

    def test_permissive_says_the_fallback_stays_off(self):
        line = presets.launch_line(
            config_schema.PresetState(base="permissive"))
        assert "The host fallback stays off." in line

    def test_custom_names_its_base_its_keys_and_the_way_back(self):
        line = presets.launch_line(config_schema.PresetState(
            base="hardened", differs=("tools.shell",)))
        assert line == (
            "[preset] custom (from hardened: 1 key differs -- "
            "tools.shell). config.yaml is run as it stands; "
            "--preset hardened puts every one of those keys back.")

    def test_the_shipped_config_launches_as_default(self):
        assert presets.state() == config_schema.PresetState(base="default")

    @pytest.mark.parametrize("state, lines", [
        (config_schema.PresetState(base="default"), []),
        (config_schema.PresetState(base="hardened"), ["preset: hardened"]),
        (config_schema.PresetState(base="permissive",
                                   differs=("allow_git_writes",)),
         ["preset: custom", "  from permissive"]),
    ])
    def test_the_sidebar_lines(self, state, lines):
        assert presets.badge_lines(state) == lines


class TestTheSidebarBadge:

    @pytest.mark.asyncio
    @pytest.mark.parametrize("lines, shown", [
        ([], False), (["preset: hardened"], True)])
    async def test_hidden_for_default_and_drawn_otherwise(self, lines, shown):
        from textual.app import App

        from tui.widgets import PresetBadge

        class _Host(App):
            def compose(self):
                yield PresetBadge(lines, id="preset-badge")

        app = _Host()
        async with app.run_test():
            badge = app.query_one(PresetBadge)
            assert badge.display is shown
            if shown:
                assert "preset: hardened" in str(badge.render())


# ---------------------------------------------------------------------------
# ---- A failed command names the protection that may explain it (CP8) ------
# ---------------------------------------------------------------------------

def _result(stderr: str, code: int = 1, ran_on: str = "container") -> dict:
    return {"stdout": "", "stderr": stderr, "return_code": code,
            "ran_on": ran_on, "tier": "SANDBOXED"}


class TestAFailedCommandNamesTheProtection:

    def test_a_read_only_image_is_named_with_the_way_to_relax_it(
            self, monkeypatch):
        monkeypatch.setattr(presets, "state", lambda: config_schema.PresetState(
            base="hardened"))
        with posture.override_for_tests(
                container_hardening=posture.ContainerHardening(
                    read_only_root=True)):
            result = presets.note_failure(_result(
                "pip: [Errno 30] Read-only file system: '/usr/local/lib'"))
        last = result["stderr"].splitlines()[-1]
        assert last == (
            "Hardening may explain this: sandbox_read_only_root is on (the "
            "hardened preset sets it), so the container's own files are "
            "read-only, so installing into the image and writing the home "
            "folder fail; write in the workspace or /tmp instead -- a venv "
            "there works. To relax it, set sandbox_read_only_root: false in "
            "config.yaml (in the TUI, /config sandbox_read_only_root false) "
            "and relaunch.")

    def test_nothing_is_said_when_the_protection_is_off(self):
        with posture.override_for_tests(
                container_hardening=posture.ContainerHardening()):
            stderr = "touch: Read-only file system"
            assert presets.note_failure(_result(stderr))["stderr"] == stderr

    def test_nothing_is_said_about_a_command_that_succeeded(self):
        with posture.override_for_tests(
                container_hardening=posture.ContainerHardening(
                    run_as_user=True)):
            assert presets.note_failure(_result(
                "Permission denied", code=0))["stderr"] == "Permission denied"

    def test_an_error_result_ran_nothing_and_is_left_alone(self):
        assert presets.note_failure({"error": "refused"}) == {
            "error": "refused"}

    def test_a_container_flag_is_not_blamed_for_the_host(self):
        with posture.override_for_tests(
                container_hardening=posture.ContainerHardening(
                    drop_capabilities=True)):
            assert presets.failure_hints("Operation not permitted",
                                         "host") == []
            assert presets.failure_hints("Operation not permitted",
                                         "container")

    def test_the_file_cap_reaches_the_host_fallback_and_says_its_size(self, monkeypatch):
        monkeypatch.setattr("security.sandbox.platform.system", lambda: "Linux")
        with posture.override_for_tests(
                disk_bounds=posture.DiskBounds(max_file_mb=1024)):
            (hint,) = presets.failure_hints("File size limit exceeded",
                                            "host")
        assert "shell_max_file_mb is 1,024" in hint
        assert "no file a command writes may grow past 1,024 MB" in hint
        assert "set shell_max_file_mb: 0 in config.yaml" in hint

    def test_windows_host_never_claims_a_unix_file_cap(self, monkeypatch):
        monkeypatch.setattr("security.sandbox.platform.system", lambda: "Windows")
        with posture.override_for_tests(
                disk_bounds=posture.DiskBounds(max_file_mb=1024)):
            assert not presets.failure_hints("File size limit exceeded", "host")
            assert presets.failure_hints("File size limit exceeded", "container")

    def test_the_file_cap_is_not_blamed_on_unisolated_host_fallback(self):
        with posture.override_for_tests(
                allow_host_backend=True, allow_insecure_fallback=True,
                host_inherit_environment=True, host_no_limits=True,
                disk_bounds=posture.DiskBounds(
                    max_file_mb=1024, max_growth_mb=4096)):
            assert presets.failure_hints("File size limit exceeded",
                                         "host") == []
            assert presets.failure_hints("File size limit exceeded",
                                         "container")
            assert presets.failure_hints(
                "shell_max_disk_growth_mb", "host")

    def test_a_value_set_by_hand_names_no_preset(self, monkeypatch):
        monkeypatch.setattr(presets, "state", lambda: config_schema.PresetState(
            base="default", differs=("sandbox_run_as_user",)))
        with posture.override_for_tests(
                container_hardening=posture.ContainerHardening(
                    run_as_user=True)):
            (hint,) = presets.failure_hints("Permission denied", "container")
        assert "preset" not in hint.split(", so")[0]

    def test_the_shell_tool_s_own_result_carries_it(self, monkeypatch):
        """The wiring, not just the function: `shell.run` hands back what
        `run_sandboxed` returned with the line added."""
        from tools.builtin import shell

        monkeypatch.setattr(shell, "is_docker_available", lambda: True)
        monkeypatch.setattr(shell, "run_sandboxed", lambda **kwargs: _result(
            "ERROR: Read-only file system: '/usr/local/lib/python3.13'"))
        with posture.override_for_tests(
                container_hardening=posture.ContainerHardening(
                    read_only_root=True)):
            result = shell.run({"command": "pip install numpy",
                                "rationale": "install it"})
        assert result["stderr"].splitlines()[-1].startswith(
            "Hardening may explain this: sandbox_read_only_root is on")

    def test_a_failed_session_s_wake_says_it_too(self):
        event = WakeEvent(session_id="s4", call_id="c1", kind="background",
                          command="pip install numpy", shape=EXITED,
                          return_code=1, elapsed_s=3.0, ran_on="container",
                          output_tail="OSError: Read-only file system\n")
        with posture.override_for_tests(
                container_hardening=posture.ContainerHardening(
                    read_only_root=True)):
            text, _ = sw.build_wake([event])
            clean, _ = sw.build_wake([dataclasses.replace(
                event, return_code=0)])
        assert "sandbox_read_only_root is on" in text
        assert "sandbox_read_only_root" not in clean

    def test_a_disk_stop_on_a_session_says_how_to_lift_the_cap(self):
        event = WakeEvent(
            session_id="s5", call_id="c2", kind="background",
            command="curl -O big.iso", shape=KILLED, kill_reason=KILL_DISK,
            kill_detail="it used 4.1 GB of the disk holding the workspace "
                        "since it started, more than "
                        "shell_max_disk_growth_mb (4,096 MB)",
            ran_on="container", output_tail="")
        with posture.override_for_tests(
                disk_bounds=posture.DiskBounds(max_growth_mb=4096)):
            text, _ = sw.build_wake([event])
        assert "set shell_max_disk_growth_mb: 0 in config.yaml" in text
