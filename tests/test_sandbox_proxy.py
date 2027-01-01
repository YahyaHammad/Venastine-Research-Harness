"""
What a sandbox command is told about a proxy
(docs/devlog/YahyaHammad/sandbox-proxy-setting.md).

- `sandbox_pass_proxy` ships off: under Podman no command gets this
  computer's proxy settings. On, one with network access does.
- Docker has no such option and is never given one, while a `docker` command
  that is really Podman is.
- A command without network access gets every proxy variable empty, whatever
  the runtime's own settings name.
- It is an authority key like the other container keys, but `/config` warns
  about turning it on instead of asking.
"""

import json
import subprocess  # nosec B404 - for the fake's CompletedProcess; nothing is started

import pytest

import config
import config_edit
import config_schema
from core import config_loader
from security import posture, sandbox
from tests.conftest import set_posture

KEY = "sandbox_pass_proxy"

SHAPES = {
    "one-shot": {},
    "session": {"session_timeout_s": 600},
    "interactive": {"session_timeout_s": 600,
                    "prompt_token": "VEN0123abcd>"},
}


def _options(workspace, runtime, network, **shape):
    """The runtime's own options: everything before the image."""
    argv = sandbox._docker_argv("ls", str(workspace), network, False, runtime,
                                "n", **shape)
    return argv[:argv.index(config.SANDBOX_DOCKER_IMAGE)]


def _podman_flag(options):
    return [item for item in options if item.startswith("--http-proxy")]


def _blanked(options):
    """The variables the container is given with an empty value."""
    return [options[i + 1][:-1] for i, item in enumerate(options[:-1])
            if item == "-e" and options[i + 1].endswith("=")]


@pytest.fixture
def docker_is_podman(monkeypatch):
    """The podman-docker package: Podman, installed as `docker`."""
    monkeypatch.setattr(sandbox, "_runtime_probe",
                        sandbox.RuntimeProbe(sandbox.DOCKER, podman=True))


class TestPodman:

    @pytest.mark.parametrize("shape", SHAPES)
    @pytest.mark.parametrize("network", [False, True])
    def test_as_shipped_no_command_gets_the_proxy_settings(
            self, tmp_path, shape, network):
        options = _options(tmp_path, sandbox.PODMAN, network, **SHAPES[shape])
        assert _podman_flag(options) == ["--http-proxy=false"]

    @pytest.mark.parametrize("shape", SHAPES)
    def test_on_a_networked_command_gets_them(self, tmp_path, monkeypatch,
                                              shape):
        set_posture(monkeypatch, sandbox_pass_proxy=True)
        options = _options(tmp_path, sandbox.PODMAN, True, **SHAPES[shape])
        assert _podman_flag(options) == ["--http-proxy=true"]
        assert _blanked(options) == []

    @pytest.mark.parametrize("shape", SHAPES)
    def test_on_a_command_without_network_still_does_not(
            self, tmp_path, monkeypatch, shape):
        set_posture(monkeypatch, sandbox_pass_proxy=True)
        options = _options(tmp_path, sandbox.PODMAN, False, **SHAPES[shape])
        assert _podman_flag(options) == ["--http-proxy=false"]

    def test_podman_installed_as_docker_is_told_too(self, tmp_path,
                                                    docker_is_podman):
        options = _options(tmp_path, sandbox.DOCKER, True)
        assert _podman_flag(options) == ["--http-proxy=false"]


class TestDocker:

    @pytest.mark.parametrize("passed", [False, True])
    @pytest.mark.parametrize("network", [False, True])
    def test_it_is_never_given_an_option_it_does_not_have(
            self, tmp_path, monkeypatch, passed, network):
        """Docker refuses `--http-proxy` as an unknown flag, and with it the
        whole command."""
        monkeypatch.setattr(sandbox, "_runtime_probe",
                            sandbox.RuntimeProbe(sandbox.DOCKER))
        set_posture(monkeypatch, sandbox_pass_proxy=passed)
        assert _podman_flag(_options(tmp_path, sandbox.DOCKER, network)) == []


class TestTheRuntimesOwnSettings:
    """`proxies` in Docker's config.json and `env` in Podman's
    containers.conf name a proxy for containers."""

    @pytest.mark.parametrize("runtime", [sandbox.DOCKER, sandbox.PODMAN])
    @pytest.mark.parametrize("shape", SHAPES)
    def test_a_command_without_network_gets_each_variable_empty(
            self, tmp_path, runtime, shape):
        options = _options(tmp_path, runtime, False, **SHAPES[shape])
        assert sorted(_blanked(options)) == sorted([
            "HTTP_PROXY", "http_proxy", "HTTPS_PROXY", "https_proxy",
            "FTP_PROXY", "ftp_proxy", "ALL_PROXY", "all_proxy",
            "NO_PROXY", "no_proxy"])

    @pytest.mark.parametrize("runtime", [sandbox.DOCKER, sandbox.PODMAN])
    def test_a_networked_command_keeps_what_they_name(self, tmp_path,
                                                      runtime):
        assert _blanked(_options(tmp_path, runtime, True)) == []


class TestTheProbeSaysWhichProgramItIs:

    def _probe(self, monkeypatch, docker, podman=None):
        def info(argv):
            text = docker if argv[0] == sandbox.DOCKER else podman
            return None if text is None else \
                subprocess.CompletedProcess(argv, 0, text, "")
        monkeypatch.setattr(sandbox, "_run_info", info)
        probe = sandbox._probe_container_runtime()
        return probe.name, probe.podman

    PODMAN_INFO = json.dumps({"host": {
        "buildahVersion": "1.42.0", "security": {"rootless": False}}})

    def test_docker(self, monkeypatch):
        assert self._probe(monkeypatch, "Server Version: 29.10.2") == \
            (sandbox.DOCKER, False)

    def test_podman(self, monkeypatch):
        assert self._probe(monkeypatch, None, self.PODMAN_INFO) == \
            (sandbox.PODMAN, True)

    def test_podman_installed_as_docker(self, monkeypatch):
        assert self._probe(monkeypatch, self.PODMAN_INFO) == \
            (sandbox.DOCKER, True)


class TestItIsAnAuthorityKey:

    def test_it_ships_off(self):
        assert config.SANDBOX_PASS_PROXY is False
        assert posture.current().sandbox_pass_proxy is False

    def test_no_settings_file_or_environment_variable_sets_it(self):
        assert KEY in config_schema.HARNESS_AUTHORITY_KEYS
        assert KEY.upper() not in config_schema.ENV_OVERRIDES
        for tier in ("project", "user"):
            with pytest.raises(ValueError, match=KEY):
                config_loader._validate_settings({KEY: True}, tier)

    def test_the_key_reaches_the_posture(self, monkeypatch):
        monkeypatch.setattr(config, "SANDBOX_PASS_PROXY", True)
        assert posture._from_config().sandbox_pass_proxy is True

    def test_a_config_change_after_launch_moves_no_container(
            self, tmp_path, monkeypatch):
        before = _options(tmp_path, sandbox.PODMAN, True)
        monkeypatch.setattr(config, "SANDBOX_PASS_PROXY", True)
        assert _options(tmp_path, sandbox.PODMAN, True) == before

    def test_the_banner_and_the_badge_say_when_it_is_on(self, monkeypatch):
        set_posture(monkeypatch, sandbox_pass_proxy=True)
        reasons = dict(posture.current().unsafe_reasons())
        assert "sandbox_pass_proxy is on" in reasons["proxy in sandbox"]

    def test_its_explanation_says_it_warns(self):
        """`explain` is what a bare `/config sandbox_pass_proxy` prints."""
        said = " ".join(config_edit.explain(KEY))
        assert "warns you and does not ask first" in said
        assert "asks first" not in said


def test_the_keys_that_only_warn_are_the_ones_the_owner_named():
    """Every other authority key asks. One joins this set by the owner's
    choice for that key, so a name added here is a decision to look for."""
    assert config_edit.WARNED_KEYS == {KEY}
    assert config_edit.WARNED_KEYS <= config_schema.HARNESS_AUTHORITY_KEYS
