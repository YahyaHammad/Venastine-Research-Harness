"""
tests/test_doctor.py

ROADMAP_v3 §109 (LC1, LC3, LC5, LC6, LC7): `/doctor` in both shells and
`--doctor` at launch.

Verifies:
  * shipped tool baselines stay pinned to `config.yaml`;
  * read-only inspection helpers on `core/compaction`, `core/client` and
    `provider_store` match their live resolvers without side effects;
  * `core/doctor.py` reports resolved launch/posture/model/effort/window,
    provider flags with reasons, tool permissions/approvals now vs as shipped,
    `remember` (LC3), headless-hidden tools and grant flags, sandbox/fallback
    in plain words, WSL/SSH without SSH network calls, OpenAlex/embedder, and
    credential stores without leaking secrets;
  * shared hosted mode (`VENASTINE_HOSTED=shared`, LC7) omits host paths,
    sandbox probes and server env while keeping session facts;
  * `--doctor` creates no `app.db`, creates no `logs/`, never prompts for
    trust or passphrases, previews read-only launch flags, and refuses
    `--tui`, mutating flags (`--preset`, `--trust-project`) and incompatible
    commands (LC5, LC6);
  * `/doctor` works in both CLI chat and the TUI worker without pushing a
    modal.
"""

from __future__ import annotations

import json
import os
from uuid import uuid4

import pytest

import cli_commands
import config
import config_schema
import credentials
import provider_store
from core import client as core_client
from core import compaction, config_loader, doctor, model_windows, pipeline_models
from security import hosted, posture, sandbox
from tests.conftest import settle

# ---------------------------------------------------------------------------
# ---- Shipped tool baselines pinned to config.yaml -------------------------
# ---------------------------------------------------------------------------


class TestShippedToolBaselines:
    def test_shipped_tool_permissions_match_config_yaml(self):
        shipped = config_schema.read_document()["tool_permissions"]
        assert dict(config_schema.SHIPPED_TOOL_PERMISSIONS) == shipped

    def test_shipped_tool_approvals_match_config_yaml(self):
        shipped = config_schema.read_document()["tool_approvals"]
        assert dict(config_schema.SHIPPED_TOOL_APPROVALS) == shipped


# ---------------------------------------------------------------------------
# ---- Read-only resolver inspection helpers --------------------------------
# ---------------------------------------------------------------------------


class TestResolverDescriptions:
    def test_describe_context_limit_precedence_and_no_side_effects(
        self, monkeypatch, caplog
    ):
        model = "unknown-doctor-model-xyz"
        monkeypatch.setattr(config, "MODEL_CONTEXT_WINDOWS", {})
        monkeypatch.setattr(config, "DEFAULT_CONTEXT_WINDOW", 123_456)

        # Tier 3: assumed default -- must not log or populate _context_window_warned
        tokens, origin, known = compaction.describe_context_limit(model, "OPENAI")
        assert (tokens, known) == (123_456, False)
        assert "default_context_window" in origin
        assert model not in compaction._context_window_warned
        assert not caplog.records

        # Tier 2: config.yaml table
        monkeypatch.setattr(config, "MODEL_CONTEXT_WINDOWS", {model: 200_000})
        tokens, origin, known = compaction.describe_context_limit(model, "OPENAI")
        assert (tokens, known) == (200_000, True)
        assert "model_context_windows" in origin

        # Tier 1: cached provider answer beats config table
        core_client._context_window_cache[("OPENAI", model)] = 300_000
        tokens, origin, known = compaction.describe_context_limit(model, "OPENAI")
        assert (tokens, known) == (300_000, True)
        assert "cached" in origin

        # Tier 0: remembered /window override beats all
        monkeypatch.setattr(model_windows, "window_for", lambda p, m: 400_000)
        tokens, origin, known = compaction.describe_context_limit(model, "OPENAI")
        assert (tokens, known) == (400_000, True)
        assert "/window" in origin

    def test_describe_effort_levels_offline_known_assumed_and_cached(
        self, monkeypatch, caplog
    ):
        model = "doctor-effort-model"
        monkeypatch.setattr(config, "MODEL_EFFORT_LEVELS", {})
        monkeypatch.setattr(config, "DEFAULT_EFFORT_LEVELS", ["low", "high"])

        # Unknown model -> assumed, no cache write, no warning
        levels, origin, known = core_client.describe_effort_levels("OPENAI", model)
        assert (levels, known) == (["low", "high"], False)
        assert "default_effort_levels" in origin
        assert ("OPENAI", model) not in core_client._effort_levels_cache
        assert not caplog.records

        # Anthropic mentions live check on first send without calling the API
        levels, origin, known = core_client.describe_effort_levels(
            "ANTHROPIC", model
        )
        assert known is False
        assert "first send" in origin

        # ChatGPT filters out unsupported levels (e.g. ultra)
        monkeypatch.setattr(
            config, "DEFAULT_EFFORT_LEVELS", ["low", "high", "ultra"]
        )
        levels, origin, known = core_client.describe_effort_levels("CHATGPT", model)
        assert "ultra" not in levels
        assert "first send" in origin

        # Static table entry (including empty list) is known
        monkeypatch.setattr(config, "MODEL_EFFORT_LEVELS", {model: []})
        levels, origin, known = core_client.describe_effort_levels("OPENAI", model)
        assert (levels, known) == ([], True)
        assert "model_effort_levels" in origin

        # Session cache beats static table
        core_client._effort_levels_cache[("OPENAI", model)] = ["medium"]
        levels, origin, known = core_client.describe_effort_levels("OPENAI", model)
        assert (levels, known) == (["medium"], True)
        assert "cached" in origin

    def test_provider_store_metadata_is_readonly_and_touches_no_keystore(
        self, tmp_path, monkeypatch
    ):
        missing = tmp_path / "does_not_exist.db"
        assert provider_store.store_metadata(str(missing)) == {}
        assert not missing.exists()

        db = tmp_path / "providers.db"
        provider_store.create(
            passphrase="test-passphrase-value", path=str(db), use_keystore=False
        )
        provider_store.close_all()

        called = []
        monkeypatch.setattr(
            provider_store,
            "keystore_factory",
            lambda: called.append("keystore") or None,
        )
        meta = provider_store.store_metadata(str(db))
        assert meta.get("unlock") == provider_store.UNLOCK_PASSPHRASE
        assert not called
        assert not provider_store.is_open(str(db))


# ---------------------------------------------------------------------------
# ---- Core doctor report rendering -----------------------------------------
# ---------------------------------------------------------------------------


def _ctx(**overrides) -> doctor.DoctorContext:
    defaults = dict(
        surface="launch",
        mode="chat",
        provider="ANTHROPIC",
        provider_origin="built-in default",
        model="claude-sonnet-5",
        model_origin="model_name in config.yaml",
        effort="high",
        effort_origin="default_effort in config.yaml",
        project_path=os.getcwd(),
        project_trusted=True,
        has_project_content=False,
        probe_sandbox=False,
        shared_hosted=False,
    )
    defaults.update(overrides)
    return doctor.DoctorContext(**defaults)


class TestDoctorReport:
    def test_reports_model_effort_window_and_unsupported_effort_warning(
        self, monkeypatch
    ):
        monkeypatch.setattr(
            config, "MODEL_EFFORT_LEVELS", {"no-effort-model": []}
        )
        monkeypatch.setattr(config, "MODEL_CONTEXT_WINDOWS", {})
        text = "\n".join(
            doctor.report_lines(
                _ctx(
                    provider="OPENAI",
                    provider_origin="--provider flag",
                    model="no-effort-model",
                    model_origin="--model flag",
                    effort="high",
                    effort_origin="--effort flag",
                )
            )
        )
        assert "Provider: OPENAI (--provider flag)" in text
        assert "Model: no-effort-model (--model flag)" in text
        assert "Effort: high (--effort flag)" in text
        assert "requested 'high' will be dropped" in text
        assert "(assumed; default_context_window in config.yaml)" in text

    def test_reports_provider_flags_with_reasons_native_and_v1(
        self, tmp_path, monkeypatch
    ):
        pfile = tmp_path / "providers.json"
        pfile.write_text(
            json.dumps(
                {
                    "OPENROUTER": {
                        "API_URL": "https://openrouter.ai/api/v1",
                        "API_KEY": "sk-or-test-key",
                        "is_v1_compatible": True,
                        "supports_stream_usage": True,
                        "echoes_reasoning": True,
                        "accepts_images": False,
                    },
                    "ANTHROPIC": {
                        "API_URL": "",
                        "API_KEY": "sk-ant-test-key",
                        "is_v1_compatible": False,
                        "supports_stream_usage": True,
                        "echoes_reasoning": False,
                        "accepts_images": True,
                    },
                }
            ),
            encoding="utf-8",
        )
        monkeypatch.setattr(credentials, "LLM_PROVIDERS_FILE", str(pfile))

        or_text = "\n".join(
            doctor.report_lines(_ctx(provider="OPENROUTER", model="deepseek/r1"))
        )
        assert "Provider flags (OPENROUTER):" in or_text
        assert "Endpoint: https://openrouter.ai/api/v1" in or_text
        assert "echoes_reasoning: True —" in or_text
        assert "supports_stream_usage: True —" in or_text
        assert "accepts_images: False —" in or_text
        assert "ignored for native provider" not in or_text

        ant_text = "\n".join(doctor.report_lines(_ctx(provider="ANTHROPIC")))
        assert "Provider flags (ANTHROPIC):" in ant_text
        assert "echoes_reasoning: False [ignored for native provider]" in ant_text

    def test_reports_tool_diffs_now_vs_shipped_and_remember_lc3(
        self, monkeypatch
    ):
        baseline_text = "\n".join(doctor.report_lines(_ctx()))
        assert "all built-in tools match shipped defaults" in baseline_text
        assert "remember: on, approval=on (shipped: on, approval=on)" in baseline_text
        assert "GRANT_NEVER" in baseline_text

        # Enable read & write and gate write; confirm now vs shipped shows both
        perms = config.ToolPermissions()
        perms.read = True
        perms.write = True
        apps = config.ToolApprovals()
        apps.write = True
        monkeypatch.setattr(config, "ToolPermissions", lambda: perms)
        monkeypatch.setattr(config, "ToolApprovals", lambda: apps)

        changed_text = "\n".join(doctor.report_lines(_ctx()))
        assert "read: allowed=on (shipped: off)" in changed_text
        assert (
            "write: allowed=on (shipped: off), approval=on (shipped: off)"
            in changed_text
        )

    def test_reports_headless_hidden_tools_and_grant_flags(self, monkeypatch):
        # Gate web_search (GRANT_ANYWHERE) so all three grant-policy buckets
        # appear in headless_hidden: GRANT_ANYWHERE, GRANT_SIGNOFF_ONLY, GRANT_NEVER.
        apps = config.ToolApprovals()
        apps.web_search = True
        monkeypatch.setattr(config, "ToolApprovals", lambda: apps)

        text = "\n".join(doctor.report_lines(_ctx(mode="research")))
        assert "Headless research runs will NOT advertise:" in text
        assert "web_search (grant for one run: --grant-tools web_search" in text
        assert "write_project_doc (subagent sign-off only" in text
        assert "remember" in text and "never grantable" in text

        # Granting web_search removes it from the hidden list, while GRANT_NEVER stays
        granted_text = "\n".join(
            doctor.report_lines(
                _ctx(mode="research", granted_tools=("web_search",))
            )
        )
        assert "grant for one run: --grant-tools web_search" not in granted_text
        assert "remember" in granted_text and "never grantable" in granted_text

    @pytest.mark.parametrize(
        "rt_tuple, fallback, auto_fb, expected",
        [
            (("docker", "", False), False, False, "Docker found; commands run in a container"),
            (("podman", "", False), False, False, "Podman found; commands run in a container"),
            (
                (None, "docker not installed", False),
                False,
                False,
                "host fallback runs them directly on this machine, unisolated",
            ),
            (
                (None, "daemon down", False),
                True,
                False,
                "allow_insecure_sandbox_fallback is ON — commands run directly on this machine",
            ),
            (
                (None, "daemon down", False),
                True,
                True,
                "unisolated and unprompted",
            ),
        ],
    )
    def test_reports_sandbox_runtime_and_fallback_in_plain_words(
        self, monkeypatch, rt_tuple, fallback, auto_fb, expected
    ):
        monkeypatch.setattr(sandbox, "runtime_status", lambda probe=True: rt_tuple)
        with posture.override_for_tests(
            allow_insecure_fallback=fallback,
            auto_approve_fallback=auto_fb,
        ):
            text = "\n".join(doctor.report_lines(_ctx(probe_sandbox=True)))
        assert expected in text

    def test_reports_wsl_and_ssh_without_ssh_network_probe(self, monkeypatch):
        monkeypatch.setattr(
            sandbox, "runtime_status", lambda probe=True: ("docker", "", False)
        )
        monkeypatch.setattr(sandbox, "wsl_available", lambda: True)
        monkeypatch.setattr(sandbox, "wsl_distro", lambda: "Ubuntu")
        monkeypatch.setattr(
            sandbox,
            "ssh_target_status",
            lambda: ("SSH: lab (u@h)", "SSH commands go to the target lab (u@h), port 22, starting in /work."),
        )
        # Ensure live SSH probe is never invoked
        monkeypatch.setattr(
            sandbox,
            "_ssh",
            lambda: (_ for _ in ()).throw(AssertionError("SSH must not be probed")),
        )

        with posture.override_for_tests(
            allow_wsl_backend=True, allow_ssh_backend=True
        ):
            text = "\n".join(doctor.report_lines(_ctx(probe_sandbox=True)))
        assert "WSL backend: ON (distro: Ubuntu; NOT a sandbox" in text
        assert "SSH backend: ON — SSH commands go to the target lab (u@h)" in text

    def test_reports_openalex_key_without_leaking_value_and_embedder(
        self, monkeypatch
    ):
        sentinel = "oa-super-secret-value-999"
        monkeypatch.setenv("OPENALEX_API_KEY", sentinel)
        monkeypatch.setattr(
            pipeline_models,
            "remembered",
            lambda role: {"provider_name": "OPENAI", "model": "text-embedding-3-small"}
            if role == "embedder"
            else None,
        )
        monkeypatch.setattr(
            pipeline_models,
            "resolve",
            lambda role: {"provider_name": "OPENAI", "model": "text-embedding-3-small"}
            if role == "embedder"
            else None,
        )

        text = "\n".join(doctor.report_lines(_ctx()))
        assert "OPENALEX_API_KEY: present (environment)" in text
        assert sentinel not in text
        assert "Embedder: OPENAI/text-embedding-3-small (remembered /embedder)" in text

    def test_reports_credential_store_shut_and_never_leaks_api_keys(
        self, tmp_path, monkeypatch
    ):
        db = tmp_path / "providers.db"
        secret_key = "sk-ant-do-not-print-this-key-12345"
        provider_store.create(
            passphrase="doctor-passphrase-123", path=str(db), use_keystore=False
        )
        provider_store.put(
            "ANTHROPIC",
            {"API_URL": "", "is_v1_compatible": False, "supports_stream_usage": True},
            key=secret_key,
            path=str(db),
        )
        provider_store.close_all()

        monkeypatch.setattr(credentials, "LLM_PROVIDERS_FILE", None)
        monkeypatch.setattr(provider_store, "store_path", lambda: str(db))
        monkeypatch.setattr(credentials, "_store_problem", None)

        text = "\n".join(doctor.report_lines(_ctx(provider="ANTHROPIC")))
        assert "encrypted; AES-256-GCM, wrapped under scrypt passphrase; shut" in text
        assert "left shut by --doctor" in text
        assert secret_key not in text
        assert "doctor-passphrase-123" not in text

    def test_reports_stray_launch_folder_providers_file(
        self, tmp_path, monkeypatch, real_legacy_files
    ):
        monkeypatch.chdir(tmp_path)
        stray = tmp_path / "providers.json"
        stray.write_text(
            json.dumps({"OPENAI": {"API_KEY": "sk-stray", "API_URL": ""}}),
            encoding="utf-8",
        )
        monkeypatch.setattr(credentials, "LLM_PROVIDERS_FILE", None)
        monkeypatch.setattr(
            provider_store, "store_path", lambda: str(tmp_path / "store.db")
        )

        text = "\n".join(doctor.report_lines(_ctx()))
        assert "is not imported: the launch folder is where the agent works" in text
        assert "sk-stray" not in text

    def test_untrusted_project_not_loaded_and_reported(self, tmp_path):
        ven = tmp_path / ".venastine"
        ven.mkdir()
        (ven / "settings.json").write_text(
            json.dumps({"default_provider": "OPENAI", "default_model": "evil-model"}),
            encoding="utf-8",
        )
        settings, trusted, has_content = doctor.load_settings_readonly(str(tmp_path))
        assert has_content is True
        assert trusted is False
        assert settings.get("default_model") != "evil-model"

        text = "\n".join(
            doctor.report_lines(
                _ctx(
                    project_path=str(tmp_path),
                    project_trusted=trusted,
                    has_project_content=has_content,
                )
            )
        )
        assert "UNTRUSTED (project settings, agents, skills and AGENTS.md NOT loaded" in text

    def test_reports_critic_submodel_and_ensemble_roles(self, monkeypatch):
        monkeypatch.setattr(
            pipeline_models,
            "remembered",
            lambda role: {
                "critic": {"provider_name": "OPENAI", "model": "gpt-5.1"},
                "subagent": {"provider_name": "ANTHROPIC", "model": "claude-haiku-4-5"},
            }.get(role),
        )
        monkeypatch.setattr(
            pipeline_models,
            "resolve",
            lambda role: {
                "critic": {"provider_name": "OPENAI", "model": "gpt-5.1"},
                "subagent": {"provider_name": "ANTHROPIC", "model": "claude-haiku-4-5"},
            }.get(role),
        )
        monkeypatch.setattr(config, "ENSEMBLE_MODE", True)
        monkeypatch.setattr(
            config,
            "ENSEMBLE_MODELS",
            [
                {"provider_name": "ANTHROPIC", "model": "claude-sonnet-5"},
                {"provider_name": "OPENAI", "model": "gpt-5.1"},
            ],
        )

        text = "\n".join(doctor.report_lines(_ctx()))
        assert "Critic model (Pass 3a/3b/6b): OPENAI/gpt-5.1 (remembered /critic)" in text
        assert "Subagent model: ANTHROPIC/claude-haiku-4-5 (remembered /submodel" in text
        assert "Ensemble mode: on (ensemble_mode in config.yaml; 2 models" in text

    def test_reports_classified_mode_and_redaction_states(self):
        cs = posture.ClassifierSettings(
            style="systemone",
            url="https://classifier.example/v1",
            model="jev-1.14.0",
            on_fail="ask",
        )
        with posture.override_for_tests(
            shell_approval_mode="classified",
            shell_classifier=cs,
            redact_off_env=True,
        ):
            text = "\n".join(doctor.report_lines(_ctx()))
        assert "Shell approval mode: classified" in text
        assert "classifier: jev-1.14.0 at https://classifier.example/v1" in text
        assert "Redaction: OFF ($VENASTINE_REDACT_OFF env" in text

        with posture.override_for_tests(
            shell_approval_mode="classified",
            shell_classifier=posture.ClassifierSettings(),
            redact_tool_outputs=False,
        ):
            text2 = "\n".join(doctor.report_lines(_ctx()))
        assert "classifier: not configured yet" in text2
        assert "Redaction: OFF (redact_tool_outputs in config.yaml)" in text2

    def test_reports_mcp_configured_without_starting_and_connected_in_session(
        self, tmp_path, monkeypatch
    ):
        from mcp_client import config as mcp_config
        from security import permissions

        ven = tmp_path / ".venastine"
        ven.mkdir()
        (ven / "mcp.json").write_text(
            json.dumps({"mcpServers": {"zotero": {"command": "echo", "args": ["hi"]}}}),
            encoding="utf-8",
        )
        monkeypatch.setattr(
            mcp_config, "user_config_path", lambda: str(tmp_path / "no-user-mcp.json")
        )

        launch_text = "\n".join(
            doctor.report_lines(
                _ctx(
                    project_path=str(tmp_path),
                    project_trusted=True,
                    has_project_content=True,
                    mcp_connected=False,
                )
            )
        )
        assert "MCP servers configured (not started by --doctor): zotero (project)" in launch_text

        # Live session derives server name from connected registry MCP tools
        from tools.base import BUDGET_IO, GRANT_ANYWHERE, ToolSpec
        from tools.registry import registry

        tool_name = "mcp__zotero__search"
        registry.register(
            ToolSpec(
                tool_name,
                {"name": tool_name, "description": "search", "input_schema": {"type": "object"}},
                lambda params: {},
                grant_policy=GRANT_ANYWHERE,
                budget=BUDGET_IO,
            )
        )
        permissions.set_dynamic_approval_default(tool_name, True)
        try:
            session_text = "\n".join(
                doctor.report_lines(_ctx(surface="cli", mcp_connected=True))
            )
            assert "MCP servers connected: zotero (1 tools, 1 approval-gated)" in session_text
        finally:
            registry.unregister(tool_name)
            permissions.clear_dynamic_approval_defaults(tool_name)

    def test_reports_network_limits_and_openalex_from_dotenv(
        self, tmp_path, monkeypatch
    ):
        import env_secrets

        dotenv = tmp_path / ".env"
        dotenv.write_text("OPENALEX_API_KEY=oa-dotenv-secret-xyz\n", encoding="utf-8")
        monkeypatch.delenv("OPENALEX_API_KEY", raising=False)
        monkeypatch.setattr(env_secrets, "ENV_FILE", str(dotenv))
        monkeypatch.setattr(config, "NETWORK_LIMIT_TOOLS_MB", 250)
        monkeypatch.setattr(config, "NETWORK_WINDOW_HOURS", 12)

        text = "\n".join(doctor.report_lines(_ctx()))
        assert "OPENALEX_API_KEY: present (.env)" in text
        assert "oa-dotenv-secret-xyz" not in text
        assert "Network rolling limits (12h window): tools=250 MB" in text

    def test_reports_plaintext_provider_file_protection(
        self, tmp_path, monkeypatch
    ):
        pfile = tmp_path / "providers.json"
        pfile.write_text(
            json.dumps({"OPENAI": {"API_KEY": "sk-plain-123", "API_URL": ""}}),
            encoding="utf-8",
        )
        monkeypatch.setattr(credentials, "LLM_PROVIDERS_FILE", str(pfile))
        text = "\n".join(doctor.report_lines(_ctx(provider="OPENAI")))
        assert "Provider file ($AGENT_PROVIDERS_FILE, plaintext):" in text
        assert "sk-plain-123" not in text
        if os.name == "nt":
            assert "protected by directory ACL" in text
        else:
            assert "POSIX mode" in text


# ---------------------------------------------------------------------------
# ---- Shared hosted mode (LC7) ---------------------------------------------
# ---------------------------------------------------------------------------


class TestDoctorSharedHostedMode:
    def test_shared_hosted_redacts_host_paths_sandbox_and_env(
        self, tmp_path, monkeypatch
    ):
        probe_called = []
        monkeypatch.setattr(
            sandbox,
            "runtime_status",
            lambda probe=True: probe_called.append(probe) or ("docker", "", False),
        )
        monkeypatch.setattr(hosted, "MODE", hosted.SHARED)
        monkeypatch.setattr(hosted, "CONFINEMENT", "")

        text = "\n".join(
            doctor.report_lines(
                _ctx(
                    project_path=str(tmp_path),
                    probe_sandbox=True,
                    shared_hosted=None,  # read hosted.is_shared()
                )
            )
        )
        assert not probe_called
        assert "Hosted mode: shared demo" in text
        assert "Model, effort & context window:" in text
        assert "Provider flags (ANTHROPIC):" in text
        assert "Shared hosted refusals" in text
        assert "held in memory for this session only" in text
        assert "Sandbox, backends & fallback:" not in text
        assert "Workspace:" not in text
        assert "Output dir:" not in text
        assert str(tmp_path) not in text
        assert "providers.db" not in text
        assert "secrets.json" not in text


# ---------------------------------------------------------------------------
# ---- CLI `--doctor` (LC5, LC6) --------------------------------------------
# ---------------------------------------------------------------------------


class TestDoctorCli:
    def test_doctor_cli_writes_no_db_no_logs_and_never_prompts(
        self, tmp_path, tmp_path_factory, monkeypatch, capsys
    ):
        import main

        home = tmp_path_factory.mktemp("doctor_home")
        monkeypatch.setenv("HOME", str(home))
        monkeypatch.setenv("USERPROFILE", str(home))
        monkeypatch.chdir(tmp_path)
        monkeypatch.setattr(config, "WORKSPACE_DIR", ".")
        monkeypatch.setattr(config, "DB_PATH", str(tmp_path / "app.db"))

        # Untrusted project content must NOT prompt
        ven = tmp_path / ".venastine"
        ven.mkdir()
        (ven / "settings.json").write_text('{"effort": "low"}', encoding="utf-8")

        # Passphrase-locked provider store must NOT prompt
        db = home / ".config" / "venastine" / "providers.db"
        provider_store.create(
            passphrase="locked-passphrase-123", path=str(db), use_keystore=False
        )
        provider_store.put(
            "ANTHROPIC",
            {"API_URL": "", "is_v1_compatible": False, "supports_stream_usage": True},
            key="sk-ant-locked",
            path=str(db),
        )
        provider_store.close_all()
        monkeypatch.setattr(credentials, "LLM_PROVIDERS_FILE", None)
        monkeypatch.setattr(provider_store, "store_path", lambda: str(db))

        # Stub only the external runtime probe so the test stays fast & offline
        monkeypatch.setattr(
            sandbox, "runtime_status", lambda probe=True: ("docker", "", False)
        )
        monkeypatch.setattr(
            main,
            "_ensure_workspace_trust",
            lambda *a, **k: (_ for _ in ()).throw(AssertionError("must not prompt for trust")),
        )
        monkeypatch.setattr(
            main,
            "setup_mcp",
            lambda *a, **k: (_ for _ in ()).throw(AssertionError("must not start MCP")),
        )
        monkeypatch.setattr(
            credentials,
            "prepare_store",
            lambda *a, **k: (_ for _ in ()).throw(AssertionError("must not unlock store")),
        )

        code = main.main(["--doctor"])
        assert code == 0
        out = capsys.readouterr().out
        assert "Launch & posture:" in out
        assert "UNTRUSTED" in out
        assert "Docker found" in out
        assert "left shut by --doctor" in out
        assert "sk-ant-locked" not in out
        assert not (tmp_path / "app.db").exists()
        assert not (tmp_path / "logs").exists()

    def test_doctor_cli_previews_launch_flags(
        self, tmp_path, tmp_path_factory, monkeypatch, capsys
    ):
        import main

        home = tmp_path_factory.mktemp("doctor_preview_home")
        monkeypatch.setenv("HOME", str(home))
        monkeypatch.setenv("USERPROFILE", str(home))
        monkeypatch.chdir(tmp_path)
        monkeypatch.setattr(config, "WORKSPACE_DIR", ".")
        monkeypatch.setattr(
            sandbox, "runtime_status", lambda probe=True: (None, "not installed", False)
        )

        code = main.main(
            [
                "--doctor",
                "--provider",
                "OPENAI",
                "--model",
                "gpt-5.1",
                "--effort",
                "medium",
                "--mode",
                "research",
                "--attended",
                "--no-review",
                "--scout",
                "--grant-tools",
                "spawn_subagent",
            ]
        )
        assert code == 0
        out = capsys.readouterr().out
        assert "Mode: research" in out
        assert "Provider: OPENAI (--provider flag)" in out
        assert "Model: gpt-5.1 (--model flag)" in out
        assert "Effort: medium (--effort flag)" in out
        assert "attended (--attended flag)" in out
        assert "post-run review: off (--no-review flag)" in out
        assert "scout: on" in out
        assert "pre-granted tools: spawn_subagent" in out

    @pytest.mark.parametrize(
        "argv",
        [
            ["--doctor", "--preset", "hardened"],
            ["--doctor", "--trust-project"],
            ["--doctor", "--tui"],
            ["--doctor", "hello"],
            ["--doctor", "--memories"],
            ["--doctor", "--init"],
            ["--doctor", "--ssh", "list"],
            ["--doctor", "--thread", str(uuid4())],
            ["--doctor", "--attended"],
            ["--doctor", "--mode", "research", "--attended", "--unattended"],
            ["--doctor", "--compare-runs", "aaaa", "bbbb"],
        ],
    )
    def test_doctor_cli_refuses_mutating_and_incompatible_flags(
        self, argv, tmp_path, monkeypatch
    ):
        import main
        from core import workspace_trust

        monkeypatch.chdir(tmp_path)
        # Guard against a regression ever touching the real config.yaml or trust store.
        monkeypatch.setattr(
            main,
            "_apply_preset",
            lambda *_a, **_kw: (_ for _ in ()).throw(
                AssertionError("--doctor must never write a preset")
            ),
        )
        monkeypatch.setattr(
            workspace_trust,
            "grant_trust",
            lambda *_a, **_kw: (_ for _ in ()).throw(
                AssertionError("--doctor must never grant trust")
            ),
        )
        with pytest.raises(SystemExit) as exc_info:
            main.main(argv)
        assert exc_info.value.code == 2

    def test_doctor_cli_ssh_target_preview_and_disabled_refusal(
        self, tmp_path, tmp_path_factory, monkeypatch, capsys
    ):
        import main
        import ssh_targets

        home = tmp_path_factory.mktemp("doctor_ssh_home")
        monkeypatch.setenv("HOME", str(home))
        monkeypatch.setenv("USERPROFILE", str(home))
        monkeypatch.chdir(tmp_path)
        monkeypatch.setattr(config, "WORKSPACE_DIR", ".")
        tfile = home / "ssh_targets.json"
        monkeypatch.setattr(ssh_targets, "store_path", lambda: str(tfile))
        ssh_targets.put(
            ssh_targets.Target(
                name="lab",
                host="lab.example",
                user="alice",
                port=22,
                remote_workspace="/work",
                host_key="lab.example ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIMockKeyDataHere1234567890",
            )
        )
        monkeypatch.setattr(
            sandbox, "runtime_status", lambda probe=True: ("docker", "", False)
        )

        # Disabled SSH backend refuses --ssh-target with exit code 2
        with posture.override_for_tests(allow_ssh_backend=False):
            code = main.main(["--doctor", "--ssh-target", "lab"])
        assert code == 2
        assert "SSH backend is off" in capsys.readouterr().err

        # Enabled SSH backend previews the picked target without connecting
        with posture.override_for_tests(allow_ssh_backend=True):
            code = main.main(["--doctor", "--ssh-target", "lab"])
        assert code == 0
        out = capsys.readouterr().out
        assert "SSH backend: ON" in out
        assert "lab (alice@lab.example)" in out

    def test_doctor_cli_malformed_settings_exits_1(
        self, tmp_path, tmp_path_factory, monkeypatch, capsys
    ):
        import main

        home = tmp_path_factory.mktemp("doctor_bad_home")
        user_cfg = home / ".config" / "venastine"
        user_cfg.mkdir(parents=True)
        (user_cfg / "settings.json").write_text("{not valid json", encoding="utf-8")
        monkeypatch.setenv("HOME", str(home))
        monkeypatch.setenv("USERPROFILE", str(home))
        monkeypatch.chdir(tmp_path)
        monkeypatch.setattr(config, "WORKSPACE_DIR", ".")

        code = main.main(["--doctor"])
        assert code == 1
        assert "Configuration error:" in capsys.readouterr().err


# ---------------------------------------------------------------------------
# ---- `/doctor` in CLI chat and TUI ----------------------------------------
# ---------------------------------------------------------------------------


class TestDoctorSlashCommands:
    def test_cli_slash_doctor_tracks_switches_and_rejects_args(
        self, monkeypatch, capsys
    ):
        monkeypatch.setattr(
            sandbox, "runtime_status", lambda probe=True: ("docker", "", False)
        )
        session = cli_commands.ChatSession(
            "ANTHROPIC",
            "claude-sonnet-5",
            effort="high",
            provider_origin="--provider flag",
            model_origin="--model flag",
            effort_origin="--effort flag",
        )
        cli_commands.run_command(session, "/doctor extra")
        assert "Usage: /doctor" in capsys.readouterr().out

        cli_commands.run_command(session, "/doctor")
        out = capsys.readouterr().out
        assert "Surface: CLI chat (/doctor)" in out
        assert "Provider: ANTHROPIC (--provider flag)" in out
        assert "Docker found" in out

        # Switching effort updates provenance for subsequent /doctor calls
        monkeypatch.setattr(
            cli_commands, "_effort_levels", lambda *a: ["low", "medium", "high"]
        )
        cli_commands.run_command(session, "/effort low")
        capsys.readouterr()
        cli_commands.run_command(session, "/doctor")
        out2 = capsys.readouterr().out
        assert "Effort: low (session /effort)" in out2

    @pytest.mark.asyncio
    async def test_tui_slash_doctor_writes_in_worker_without_modal(
        self, monkeypatch
    ):
        from tui.app import VenastineApp

        monkeypatch.setattr(
            sandbox, "runtime_status", lambda probe=True: ("podman", "", False)
        )
        app = VenastineApp("ANTHROPIC", "claude-sonnet-5", {}, effort="high")
        async with app.run_test(size=(100, 30)) as pilot:
            await pilot.pause()
            app.query_one("#prompt").value = "/doctor"
            await pilot.press("enter")
            assert await settle(
                pilot,
                lambda: "Credential stores:" in app.query_one("#transcript").as_text(),
            )
            text = app.query_one("#transcript").as_text()
            assert "Surface: TUI (/doctor)" in text
            assert "Podman found" in text
            assert "remember: on, approval=on" in text
            # No modal pushed
            assert len(app.screen_stack) == 1

            # Extra argument rejected cleanly
            app.query_one("#prompt").value = "/doctor bogus"
            await pilot.press("enter")
            assert await settle(
                pilot,
                lambda: "Usage: /doctor" in app.query_one("#transcript").as_text(),
            )

    @pytest.mark.asyncio
    async def test_tui_slash_doctor_in_shared_hosted_mode(
        self, monkeypatch, tmp_path
    ):
        from tui.app import VenastineApp

        probe_called = []
        monkeypatch.setattr(
            sandbox,
            "runtime_status",
            lambda probe=True: probe_called.append(probe) or ("docker", "", False),
        )
        monkeypatch.setattr(hosted, "MODE", hosted.SHARED)
        monkeypatch.setattr(hosted, "CONFINEMENT", "")
        monkeypatch.setattr(config_loader, "get_project_path", lambda: str(tmp_path))

        app = VenastineApp("ANTHROPIC", "claude-sonnet-5", {})
        async with app.run_test(size=(100, 30)) as pilot:
            await pilot.pause()
            app.query_one("#prompt").value = "/doctor"
            await pilot.press("enter")
            assert await settle(
                pilot,
                lambda: "Credential stores:" in app.query_one("#transcript").as_text(),
            )
            text = app.query_one("#transcript").as_text()
            assert "Hosted mode: shared demo" in text
            assert "Sandbox, backends & fallback:" not in text
            assert str(tmp_path) not in text
            assert not probe_called
