"""The benchmark posture cannot be reached from the harness itself.

The runner (bench/, ROADMAP_v4, the benchmark runner's section) runs the
harness with every tool on and nothing asking, the owner's choice for a
throwaway task container. These tests hold the four things that keep
that posture inside the container and out of reach of an agent working
in a normal session:

  1. Nothing in the harness knows the posture exists: no module outside
     bench/ names the runner, its key variable or its setup script, so
     there is no flag, variable or setting to find and flip.
  2. The posture is only ordinary config.yaml values: applied to the
     shipped file it validates, changes only the keys it lists, and the
     shipped file is not in that posture.
  3. No settings.json or project file can carry it: every key it sets is
     one the settings loaders refuse.
  4. The setup script acts only on the copy the adapter unpacks: pointed
     at this repository, at any git checkout, at a folder with no
     config.yaml, or at any folder but ~/.venastine-bench/harness -- an
     installed harness among them -- it changes nothing, and it writes
     the key file nowhere but ~/.venastine-bench/state.
"""

import io
import json
import os
import stat
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
if str(REPO / "bench") not in sys.path:
    sys.path.insert(0, str(REPO / "bench"))

from venastine_bench import container_setup  # noqa: E402

#: Everything that names the runner from the inside.
_RUNNER_NAMES = ("venastine_bench", container_setup.KEY_ENV,
                 "container_setup", "VENASTINE_BENCH")
_SKIP_DIRS = {".git", "bench", "tests", "node_modules", "__pycache__",
              ".venv", "venv", ".mypy_cache", ".ruff_cache", ".pytest_cache"}


def _yaml_text():
    return (REPO / "config.yaml").read_text(encoding="utf-8")


def _leaves(node, prefix=""):
    if isinstance(node, dict):
        out = {}
        for key, value in node.items():
            out.update(_leaves(value, f"{prefix}{key}."))
        return out
    return {prefix[:-1]: node}


def _load(text):
    from ruamel.yaml import YAML
    return json.loads(json.dumps(YAML(typ="safe").load(io.StringIO(text))))


class TestTheHarnessDoesNotKnowThePosture:

    def test_no_module_outside_bench_names_the_runner(self):
        found = []
        for path in REPO.rglob("*.py"):
            parts = set(path.relative_to(REPO).parts[:-1])
            if parts & _SKIP_DIRS:
                continue
            text = path.read_text(encoding="utf-8", errors="replace")
            found += [f"{path.relative_to(REPO)}: {name}"
                      for name in _RUNNER_NAMES if name in text]
        assert not found, ("the harness reads something of the benchmark "
                           f"runner's, so an agent could reach it: {found}")

    def test_the_search_above_reads_the_harness(self):
        """Positive half: the walk reaches main.py and the shell tool, so an
        empty result is not an empty search."""
        seen = {path.relative_to(REPO).as_posix() for path in REPO.rglob("*.py")
                if not set(path.relative_to(REPO).parts[:-1]) & _SKIP_DIRS}
        assert {"main.py", "tools/builtin/shell.py",
                "core/usage_export.py"} <= seen

    def test_the_shipped_config_is_not_in_the_posture(self):
        wrong = container_setup.check_posture(_yaml_text())
        assert "shell_approval_mode" in wrong
        assert "host_fallback" in wrong and "host_commands" in wrong


class TestThePostureIsOrdinaryConfig:

    def test_applied_to_the_shipped_config_it_validates(self, tmp_path):
        import config_schema
        target = tmp_path / "config.yaml"
        target.write_text(container_setup.apply_posture(
            _yaml_text(), shell_timeout=600, max_iterations=150),
            encoding="utf-8")
        cfg = config_schema.validate(config_schema.read_document(str(target)),
                                     source=str(target))
        assert cfg.shell_approval_mode == "never"
        assert cfg.shell_timeout_s == 600
        assert cfg.max_steps == 150
        assert container_setup.check_posture(
            target.read_text(encoding="utf-8")) == []

    def test_it_changes_only_the_keys_it_names(self):
        before = _leaves(_load(_yaml_text()))
        after = _leaves(_load(container_setup.apply_posture(
            _yaml_text(), shell_timeout=600, max_iterations=150)))
        assert set(before) == set(after), "the posture added or removed a key"
        changed = {key for key in before if before[key] != after[key]}
        allowed = (set(container_setup.POSTURE)
                   | {container_setup.SHELL_TIMEOUT_KEY,
                      container_setup.STEP_CAP_KEY}
                   | {key for key in before
                      if key.startswith(container_setup.TOOLS + ".")
                      and before[key] == container_setup.ASK})
        assert changed <= allowed, changed - allowed
        assert "shell_approval_mode" in changed

    def test_no_tool_is_left_asking(self):
        shipped = _load(_yaml_text())[container_setup.TOOLS]
        assert container_setup.ASK in shipped.values()
        tools = _load(container_setup.apply_posture(_yaml_text()))[
            container_setup.TOOLS]
        assert tools and container_setup.ASK not in tools.values()

    def test_a_tool_shipped_disabled_and_not_named_stays_disabled(self):
        text = _yaml_text().replace("  read_source: allowed",
                                    "  read_source: disabled", 1)
        tools = _load(container_setup.apply_posture(text))[
            container_setup.TOOLS]
        assert tools["read_source"] == "disabled"

    def test_the_host_fallback_runs_only_where_host_commands_allow_it(self):
        """host_fallback does nothing while host_commands is disabled, and
        under `never` only `allowed` runs: the two go together."""
        assert container_setup.POSTURE["host_fallback"] is True
        assert container_setup.POSTURE["host_commands"] == "allowed"
        for key in ("host_inherit_environment", "host_no_limits"):
            assert key not in container_setup.POSTURE

    def test_a_key_the_config_lost_is_an_error_not_an_addition(self):
        text = _yaml_text().replace("allow_git_writes:", "renamed_git_writes:", 1)
        with pytest.raises(KeyError, match="allow_git_writes"):
            container_setup.apply_posture(text)

    def test_the_two_ask_or_refuse_answers_are_refuse(self):
        """With nobody to ask, `ask` would be a refusal nobody chose, and an
        escape out of the workspace is never wanted in a scored run."""
        assert container_setup.POSTURE["file_link_escape"] == "refuse"
        assert container_setup.POSTURE["file_hook_write"] == "refuse"


class TestNoSettingsFileCarriesIt:

    def test_no_posture_key_is_a_settings_key(self):
        """A settings.json or a cloned project's file cannot set any key the
        posture sets, so the posture cannot arrive with a repository."""
        from core.config_loader import _KNOWN_SETTINGS, _KNOWN_TUI
        top = {key.split(".")[0] for key in container_setup.POSTURE}
        top.add(container_setup.TOOLS)
        assert not (top & set(_KNOWN_SETTINGS))
        assert not (top & set(_KNOWN_TUI))

    def test_never_is_still_refused_from_settings(self):
        from core.config_loader import _validate_settings
        with pytest.raises(ValueError, match="deliberately not supported"):
            _validate_settings({"shell_approval_mode": "never"}, "test")


@pytest.fixture
def home(tmp_path, monkeypatch):
    """A home folder of the test's own, where the adapter's copy goes."""
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
    return home


def _copy(at):
    at.mkdir(parents=True)
    (at / "config.yaml").write_text(_yaml_text(), encoding="utf-8")
    return at


class TestTheSetupScriptRefusesARealCheckout:

    def test_this_repository_is_refused(self, home):
        before = (REPO / "config.yaml").read_bytes()
        assert container_setup.main(["posture", str(REPO)]) == 2
        assert (REPO / "config.yaml").read_bytes() == before

    def test_any_git_checkout_is_refused(self, home):
        root = _copy(home / container_setup.COPY_PATH)
        (root / ".git").mkdir()
        assert container_setup.main(["posture", str(root)]) == 2
        assert container_setup.check_posture(
            (root / "config.yaml").read_text(encoding="utf-8"))

    def test_a_folder_without_config_is_refused(self, home):
        root = home / container_setup.COPY_PATH
        root.mkdir(parents=True)
        assert container_setup.main(["posture", str(root)]) == 2

    @pytest.mark.parametrize("where", [
        ".local/share/venastine/app",          # what an installer makes
        "node_modules/venastine",              # what npm makes
        "project",                             # a folder an agent works in
        ".venastine-bench",                    # the copy's parent
        ".venastine-bench/harness/sub",        # inside the copy
    ])
    def test_an_installed_copy_anywhere_else_is_refused(self, home, where):
        """An install has a config.yaml and no .git, so without this rule
        the script would set the posture on a user's own harness."""
        root = _copy(home / where)
        before = (root / "config.yaml").read_bytes()
        assert container_setup.main(["posture", str(root)]) == 2
        assert (root / "config.yaml").read_bytes() == before

    def test_a_link_to_the_copy_path_from_elsewhere_is_refused(self, home):
        if os.name == "nt":
            pytest.skip("symlinks need privileges on Windows")
        real = _copy(home / "install")
        (home / ".venastine-bench").mkdir()
        (home / container_setup.COPY_PATH).symlink_to(real)
        before = (real / "config.yaml").read_bytes()
        assert container_setup.main(
            ["posture", str(home / container_setup.COPY_PATH)]) == 2
        assert (real / "config.yaml").read_bytes() == before

    def test_a_symlinked_config_yaml_is_refused(self, home):
        if os.name == "nt":
            pytest.skip("symlinks need privileges on Windows")
        real = _copy(home / "install")
        root = home / container_setup.COPY_PATH
        root.mkdir(parents=True)
        (root / "config.yaml").symlink_to(real / "config.yaml")
        before = (real / "config.yaml").read_bytes()
        assert container_setup.main(["posture", str(root)]) == 2
        assert (real / "config.yaml").read_bytes() == before

    def test_the_unpacked_copy_is_set(self, home):
        root = _copy(home / container_setup.COPY_PATH)
        assert container_setup.main(["posture", str(root), "--shell-timeout",
                                     "300"]) == 0
        assert container_setup.check_posture(
            (root / "config.yaml").read_text(encoding="utf-8")) == []


class TestTheProvidersFile:

    def _example(self, tmp_path):
        path = tmp_path / "example.json"
        path.write_text((REPO / "providers.json.example").read_text(
            encoding="utf-8"), encoding="utf-8")
        return path

    def test_it_holds_one_entry_with_the_key_and_is_private(
            self, tmp_path, monkeypatch, home):
        monkeypatch.setenv(container_setup.KEY_ENV, "sk-test-not-real")
        out = home / container_setup.STATE_PATH / "provider-entry.json"
        assert container_setup.main(
            ["providers", str(self._example(tmp_path)), str(out), "DEEPSEEK",
             "--base-url", "http://127.0.0.1:9/v1"]) == 0
        data = json.loads(out.read_text(encoding="utf-8"))
        assert list(data) == ["DEEPSEEK"]
        assert data["DEEPSEEK"]["API_KEY"] == "sk-test-not-real"
        assert data["DEEPSEEK"]["API_URL"] == "http://127.0.0.1:9/v1"
        if os.name != "nt":
            assert stat.S_IMODE(out.stat().st_mode) == 0o600

    def test_an_old_file_is_made_private_too(self, tmp_path, monkeypatch, home):
        if os.name == "nt":
            pytest.skip("POSIX modes")
        monkeypatch.setenv(container_setup.KEY_ENV, "sk-test-not-real")
        out = home / container_setup.STATE_PATH / "provider-entry.json"
        out.parent.mkdir(parents=True)
        out.write_text("{}", encoding="utf-8")
        out.chmod(0o644)
        container_setup.main(["providers", str(self._example(tmp_path)),
                              str(out), "OPENAI"])
        assert stat.S_IMODE(out.stat().st_mode) == 0o600

    def test_it_never_writes_through_a_link(self, tmp_path, monkeypatch, home):
        if os.name == "nt":
            pytest.skip("symlinks need privileges on Windows")
        monkeypatch.setenv(container_setup.KEY_ENV, "sk-test-not-real")
        target = tmp_path / "elsewhere"
        target.write_text("untouched", encoding="utf-8")
        link = home / container_setup.STATE_PATH / "provider-entry.json"
        link.parent.mkdir(parents=True)
        link.symlink_to(target)
        with pytest.raises(OSError):
            container_setup.main(["providers", str(self._example(tmp_path)),
                                  str(link), "OPENAI"])
        assert target.read_text(encoding="utf-8") == "untouched"

    def test_no_key_writes_nothing(self, tmp_path, monkeypatch, home):
        monkeypatch.delenv(container_setup.KEY_ENV, raising=False)
        out = home / container_setup.STATE_PATH / "provider-entry.json"
        assert container_setup.main(["providers", str(self._example(tmp_path)),
                                     str(out), "OPENAI"]) == 1
        assert not out.exists()

    def test_keyless_custom_base_url_is_allowed(self, tmp_path, monkeypatch, home):
        monkeypatch.delenv(container_setup.KEY_ENV, raising=False)
        out = home / container_setup.STATE_PATH / "provider-entry.json"
        assert container_setup.main(
            ["providers", str(self._example(tmp_path)), str(out), "OPENAI",
             "--base-url", "http://127.0.0.1:11434/v1"]) == 0
        data = json.loads(out.read_text(encoding="utf-8"))
        assert data["OPENAI"]["API_KEY"] == ""
        assert data["OPENAI"]["API_URL"] == "http://127.0.0.1:11434/v1"

    def test_an_unknown_provider_is_an_error(self, tmp_path, monkeypatch, home):
        monkeypatch.setenv(container_setup.KEY_ENV, "sk-test-not-real")
        out = home / container_setup.STATE_PATH / "provider-entry.json"
        with pytest.raises(KeyError):
            container_setup.main(["providers", str(self._example(tmp_path)),
                                  str(out), "NOPE"])

    @pytest.mark.parametrize("where", [
        "providers.json",                      # the home folder itself
        ".config/venastine/providers.json",    # a user's own store's folder
        ".venastine-bench/harness/config.yaml",  # the copy's config
    ])
    def test_a_file_anywhere_else_is_refused(self, tmp_path, monkeypatch,
                                             home, where):
        monkeypatch.setenv(container_setup.KEY_ENV, "sk-test-not-real")
        out = home / where
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text("untouched", encoding="utf-8")
        assert container_setup.main(["providers", str(self._example(tmp_path)),
                                     str(out), "OPENAI"]) == 2
        assert out.read_text(encoding="utf-8") == "untouched"
