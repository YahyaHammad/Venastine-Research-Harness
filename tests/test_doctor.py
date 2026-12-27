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
        shipped = config_schema.tool_table(
            config_schema.validate(config_schema.read_document(),
                                   source="shipped").tools, "permission")
        assert dict(config_schema.SHIPPED_TOOL_PERMISSIONS) == shipped

    def test_shipped_tool_approvals_match_config_yaml(self):
        shipped = config_schema.tool_table(
            config_schema.validate(config_schema.read_document(),
                                   source="shipped").tools, "approval")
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
        assert "facts.yaml" in origin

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
        assert "default levels, from facts.yaml" in origin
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
        assert origin == "facts.yaml"

        # Session cache beats static table
        core_client._effort_levels_cache[("OPENAI", model)] = ["medium"]
        levels, origin, known = core_client.describe_effort_levels("OPENAI", model)
        assert (levels, known) == (["medium"], True)
        assert "cached" in origin

    def test_describe_effort_levels_matches_local_resolver_rules(
        self, monkeypatch
    ):
        model = "doctor-lockstep-model"
        monkeypatch.setattr(
            config, "MODEL_EFFORT_LEVELS", {model: ["low", "high", "ultra"]}
        )

        # Uncached live-queried providers (ANTHROPIC, CHATGPT) are never
        # marked `known=True` from the static table alone because the live
        # query is authoritative (and a failed query returns authoritative=False).
        levels_ant, origin_ant, known_ant = core_client.describe_effort_levels(
            "ANTHROPIC", model
        )
        assert levels_ant == ["low", "high", "ultra"]
        assert known_ant is False
        assert "first send" in origin_ant

        levels_cg, origin_cg, known_cg = core_client.describe_effort_levels(
            "CHATGPT", model
        )
        assert levels_cg == ["low", "high"]
        assert known_cg is False
        assert "first send" in origin_cg

        # Matches `_effort_levels` fallback when the live lookup fails
        class _BoomModels:
            def retrieve(self, *_a, **_kw):
                raise RuntimeError("offline")

        class _BoomClient:
            models = _BoomModels()

        real_ant, auth_ant = core_client._effort_levels(
            _BoomClient(), "ANTHROPIC", model
        )
        assert (real_ant, auth_ant) == (levels_ant, False)

        monkeypatch.setattr(
            core_client,
            "_chatgpt_listing",
            lambda _c: (_ for _ in ()).throw(RuntimeError("offline")),
        )
        real_cg, auth_cg = core_client._effort_levels(object(), "CHATGPT", model)
        assert (real_cg, auth_cg) == (levels_cg, False)

        # Matches `_effort_levels` on non-live provider
        real_oa, auth_oa = core_client._effort_levels(object(), "OPENAI", model)
        desc_oa, _orig, known_oa = core_client.describe_effort_levels(
            "OPENAI", model
        )
        assert (real_oa, auth_oa) == (desc_oa, True)
        assert known_oa is True

    def test_provider_store_metadata_readonly_uri_never_creates_on_race(
        self, tmp_path, monkeypatch
    ):
        missing = tmp_path / "vanished with space#1.db"
        # Simulate a TOCTOU race where the file vanishes after `exists()` returns True.
        monkeypatch.setattr(provider_store, "exists", lambda _p=None: True)
        assert provider_store.store_metadata(str(missing)) == {}
        assert not missing.exists()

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

    def test_accepts_images_string_false_matches_runtime_in_flags_and_tools(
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
                        "accepts_images": "false",
                    }
                }
            ),
            encoding="utf-8",
        )
        monkeypatch.setattr(credentials, "LLM_PROVIDERS_FILE", str(pfile))
        perms = config.ToolPermissions()
        perms.view_image = True
        monkeypatch.setattr(config, "ToolPermissions", lambda: perms)

        text = "\n".join(
            doctor.report_lines(_ctx(provider="OPENROUTER", model="deepseek/r1"))
        )
        assert "accepts_images: False —" in text
        assert "view_image=allowed(hidden: accepts_images=False)" in text

    def test_effort_warning_distinguishes_live_api_pending_from_known_drop(
        self, monkeypatch
    ):
        model = "claude-future-9"
        monkeypatch.setattr(config, "MODEL_EFFORT_LEVELS", {})
        monkeypatch.setattr(config, "DEFAULT_EFFORT_LEVELS", ["low", "high"])

        # Uncached ANTHROPIC with no table entry: live API decides on first send
        ant_default = "\n".join(
            doctor.report_lines(
                _ctx(provider="ANTHROPIC", model=model, effort="xhigh")
            )
        )
        assert "may be dropped (provider API decides on first send)" in ant_default
        assert "will be dropped" not in ant_default

        # Uncached ANTHROPIC even WITH a static table entry: live API still decides
        monkeypatch.setattr(
            config, "MODEL_EFFORT_LEVELS", {model: ["low", "high"]}
        )
        ant_table = "\n".join(
            doctor.report_lines(
                _ctx(provider="ANTHROPIC", model=model, effort="xhigh")
            )
        )
        assert "may be dropped (provider API decides on first send)" in ant_table
        assert "will be dropped" not in ant_table

        # Once cached, ANTHROPIC is authoritative and WILL drop unsupported effort
        core_client._effort_levels_cache[("ANTHROPIC", model)] = ["low", "high"]
        ant_cached = "\n".join(
            doctor.report_lines(
                _ctx(provider="ANTHROPIC", model=model, effort="xhigh")
            )
        )
        assert "is not in this list and will be dropped" in ant_cached

        # Non-live provider on default_effort_levels: effort_for really drops it
        monkeypatch.setattr(config, "MODEL_EFFORT_LEVELS", {})
        oa_assumed = "\n".join(
            doctor.report_lines(
                _ctx(provider="OPENAI", model="custom-oa-model", effort="xhigh")
            )
        )
        assert (
            "will be dropped unless added with /config"
            in oa_assumed
        )

    def test_connected_mcp_server_name_with_double_underscore_is_not_split(
        self, tmp_path, monkeypatch
    ):
        from mcp_client import config as mcp_config
        from mcp_client import registration as mcp_registration
        from security import permissions
        from tools.base import BUDGET_IO, GRANT_ANYWHERE, ToolSpec
        from tools.registry import registry

        tool_name = "mcp__fs__legacy__search"
        registry.register(
            ToolSpec(
                tool_name,
                {
                    "name": tool_name,
                    "description": "search",
                    "input_schema": {"type": "object"},
                },
                lambda params: {},
                grant_policy=GRANT_ANYWHERE,
                budget=BUDGET_IO,
            )
        )
        permissions.set_dynamic_approval_default(tool_name, True)
        try:
            # Path 1: authoritative registration table in mcp_client/registration.py
            monkeypatch.setitem(
                mcp_registration._registered, "fs__legacy", [tool_name]
            )
            text_reg = "\n".join(
                doctor.report_lines(_ctx(surface="cli", mcp_connected=True))
            )
            assert (
                "MCP servers connected: fs__legacy (1 tools, 1 approval-gated)"
                in text_reg
            )

            # Path 2: without `_registered`, longest-prefix match against mcp.json
            monkeypatch.delitem(mcp_registration._registered, "fs__legacy")
            ven = tmp_path / ".venastine"
            ven.mkdir()
            (ven / "mcp.json").write_text(
                json.dumps(
                    {
                        "mcpServers": {
                            "fs": {"command": "echo", "args": ["a"]},
                            "fs__legacy": {"command": "echo", "args": ["b"]},
                        }
                    }
                ),
                encoding="utf-8",
            )
            monkeypatch.setattr(
                mcp_config,
                "user_config_path",
                lambda: str(tmp_path / "no-user-mcp.json"),
            )
            text_cfg = "\n".join(
                doctor.report_lines(
                    _ctx(
                        surface="cli",
                        project_path=str(tmp_path),
                        project_trusted=True,
                        has_project_content=True,
                        mcp_connected=True,
                    )
                )
            )
            assert (
                "MCP servers connected: fs__legacy (1 tools, 1 approval-gated)"
                in text_cfg
            )
        finally:
            registry.unregister(tool_name)
            permissions.clear_dynamic_approval_defaults(tool_name)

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
                "Host backend: off. Omitted-backend fallback: off",
            ),
            (
                (None, "daemon down", False),
                True,
                False,
                "Host commands run as you",
            ),
            (
                (None, "daemon down", False),
                True,
                True,
                "unprompted even under always",
            ),
        ],
    )
    def test_reports_sandbox_runtime_and_fallback_in_plain_words(
        self, monkeypatch, rt_tuple, fallback, auto_fb, expected
    ):
        monkeypatch.setattr(sandbox, "runtime_status", lambda probe=True: rt_tuple)
        with posture.override_for_tests(
            allow_host_backend=fallback, allow_insecure_fallback=fallback,
            auto_approve_host_commands=auto_fb,
        ):
            text = "\n".join(doctor.report_lines(_ctx(probe_sandbox=True)))
        assert expected in text

    @pytest.mark.parametrize("runtime", [None, "docker"])
    def test_disk_bounds_distinguish_the_host_and_container_file_caps(
        self, monkeypatch, runtime
    ):
        monkeypatch.setattr(sandbox, "runtime_status",
                            lambda probe=True: (runtime, "", False))
        with posture.override_for_tests(
            allow_host_backend=True, allow_insecure_fallback=True, host_inherit_environment=True, host_no_limits=True,
            disk_bounds=posture.DiskBounds(
                max_file_mb=512, min_free_mb=1024, max_growth_mb=2048),
        ):
            lines = doctor.report_lines(_ctx(probe_sandbox=True))
        bounds = next(line for line in lines if "Disk bounds:" in line)
        assert "min_free=1024 MB" in bounds and "max_growth=2048 MB" in bounds
        assert "container max_file=512 MB" in bounds
        assert "host max_file=off (host_no_limits)" in bounds

    def test_file_cap_on_ordinary_host_fallback_depends_on_platform(self, monkeypatch):
        monkeypatch.setattr(sandbox, "runtime_status",
                            lambda probe=True: (None, "", False))
        with posture.override_for_tests(
            allow_host_backend=True, allow_insecure_fallback=True, host_inherit_environment=False, host_no_limits=False,
            disk_bounds=posture.DiskBounds(max_file_mb=512),
        ):
            for system, expected in (("Linux", "512 MB"), ("Windows", "off (Windows)")):
                monkeypatch.setattr(sandbox.platform, "system", lambda: system)
                bounds = next(line for line in doctor._section_sandbox(_ctx())
                              if "Disk bounds:" in line)
                assert f"host max_file={expected}" in bounds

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

    def test_shared_hosted_redacts_store_problem_read_error_and_operator_api_url(
        self, tmp_path, monkeypatch
    ):
        monkeypatch.setattr(hosted, "MODE", hosted.SHARED)
        monkeypatch.setattr(hosted, "CONFINEMENT", "")
        monkeypatch.delenv("OPENALEX_API_KEY", raising=False)

        # 1. Closed provider store with a server path in store_problem()
        db = tmp_path / "providers.db"
        provider_store.create(
            passphrase="shared-passphrase-123", path=str(db), use_keystore=False
        )
        provider_store.put(
            "GATEWAY",
            {
                "API_URL": "http://internal-gw.corp.local:8080/v1",
                "is_v1_compatible": True,
                "supports_stream_usage": True,
            },
            key="sk-operator-secret",
            path=str(db),
        )
        provider_store.close_all()
        monkeypatch.setattr(credentials, "LLM_PROVIDERS_FILE", None)
        monkeypatch.setattr(provider_store, "store_path", lambda: str(db))
        monkeypatch.setattr(
            credentials,
            "_store_problem",
            f"There is no provider store at {db}. Provider keys are not "
            "available this session; name a plaintext file with "
            "AGENT_PROVIDERS_FILE to run without the store.",
        )

        text_closed = "\n".join(
            doctor.report_lines(_ctx(provider="GATEWAY", shared_hosted=None))
        )
        assert "API key unavailable (provider store is closed)" in text_closed
        assert "Endpoint: configured (redacted in shared demo)" in text_closed
        assert str(tmp_path) not in text_closed
        assert "providers.db" not in text_closed
        assert "AGENT_PROVIDERS_FILE" not in text_closed
        assert "internal-gw.corp.local" not in text_closed
        assert "sk-operator-secret" not in text_closed
        assert "set OPENALEX_API_KEY in env or .env" not in text_closed

        # 2. Session-connected (/connect) provider DOES show its public endpoint
        credentials.set_session_provider(
            "OPENROUTER",
            {
                "API_URL": "https://openrouter.ai/api/v1",
                "API_KEY": "sk-visitor-session-key",
                "is_v1_compatible": True,
                "supports_stream_usage": True,
            },
        )
        try:
            text_session = "\n".join(
                doctor.report_lines(
                    _ctx(provider="OPENROUTER", shared_hosted=None)
                )
            )
            assert "Endpoint: https://openrouter.ai/api/v1" in text_session
            assert "API key present" in text_session
            assert "sk-visitor-session-key" not in text_session
        finally:
            credentials.clear_session_providers()

        # 3. Read failure exception carrying a server path is redacted too
        monkeypatch.setattr(
            credentials,
            "load_provider_data",
            lambda: (_ for _ in ()).throw(
                OSError("/srv/secret-host/providers.json unreadable")
            ),
        )
        text_err = "\n".join(
            doctor.report_lines(_ctx(provider="GATEWAY", shared_hosted=None))
        )
        assert "could not read provider configuration" in text_err
        assert "/srv/secret-host" not in text_err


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
            "_stage_preset",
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

    def test_tui_launch_passes_distinct_provider_model_and_effort_origins(
        self, tmp_path, tmp_path_factory, monkeypatch
    ):
        import main
        import tui.app

        home = tmp_path_factory.mktemp("doctor_tui_origins_home")
        user_cfg = home / ".config" / "venastine"
        user_cfg.mkdir(parents=True)
        (user_cfg / "settings.json").write_text(
            json.dumps(
                {
                    "default_provider": "ANTHROPIC",
                    "tui": {"effort": "high"},
                }
            ),
            encoding="utf-8",
        )
        monkeypatch.setenv("HOME", str(home))
        monkeypatch.setenv("USERPROFILE", str(home))
        monkeypatch.chdir(tmp_path)
        monkeypatch.setattr(config, "WORKSPACE_DIR", ".")
        monkeypatch.setattr(main, "configure_logging", lambda *_a, **_kw: None)
        monkeypatch.setattr(main, "create_db_and_tables", lambda: None)
        monkeypatch.setattr(main, "_classify_legacy_threads", lambda: None)
        monkeypatch.setattr(main, "setup_mcp", lambda *_a, **_kw: None)
        monkeypatch.setattr(main, "teardown_mcp", lambda *_a, **_kw: None)
        monkeypatch.setattr(main, "_release_terminal", lambda: True)
        monkeypatch.setattr(credentials, "prepare_store", lambda **_kw: [])

        handed: list[dict] = []
        monkeypatch.setattr(
            tui.app, "run", lambda *_a, **kw: handed.append(kw) or None
        )

        # --model alone: model is flagged, provider is NOT
        main.main(["--tui", "--model", "gpt-5.1"])
        assert handed[-1]["cli_pinned"] is True
        assert handed[-1]["model_origin"] == "--model flag"
        assert "settings.json default_provider" in handed[-1]["provider_origin"]
        assert handed[-1]["provider_origin"] != "--provider flag"
        assert "settings.json tui.effort" in handed[-1]["effort_origin"]

        # --provider alone: provider is flagged, model is NOT
        main.main(["--tui", "--provider", "OPENAI"])
        assert handed[-1]["provider_origin"] == "--provider flag"
        assert handed[-1]["model_origin"] != "--model flag"

        # --effort auto overrides tui.effort and reports --effort flag
        main.main(["--tui", "--effort", "auto"])
        assert handed[-1]["effort"] is None
        assert handed[-1]["effort_pinned"] is True
        assert handed[-1]["effort_origin"] == "--effort flag"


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

    @pytest.mark.asyncio
    async def test_tui_slash_doctor_provenance_single_flag_effort_auto_and_drop(
        self, monkeypatch
    ):
        from tui.app import EffortLevelsReady, VenastineApp

        monkeypatch.setattr(
            sandbox, "runtime_status", lambda probe=True: ("docker", "", False)
        )

        # 1. cli_pinned=True from --model alone must NOT attribute provider to --provider flag
        app = VenastineApp(
            "ANTHROPIC",
            "gpt-5.1",
            {"default_provider": "ANTHROPIC", "tui": {"effort": "high"}},
            cli_pinned=True,
            effort=None,
            effort_pinned=True,
            model_origin="--model flag",
        )
        async with app.run_test(size=(100, 30)) as pilot:
            await pilot.pause()
            app.query_one("#prompt").value = "/doctor"
            await pilot.press("enter")
            assert await settle(
                pilot,
                lambda: "Credential stores:" in app.query_one("#transcript").as_text(),
            )
            text = app.query_one("#transcript").as_text()
            assert "Provider: ANTHROPIC (settings.json default_provider" in text
            assert "--provider flag" not in text
            assert "Model: gpt-5.1 (--model flag)" in text
            assert "Effort: auto (no level sent) (--effort flag)" in text

            # 2. Effort validation fallback records the same origin as the CLI
            app.effort = "high"
            app._effort_origin = "session /effort"
            app._apply_effort_validation(
                EffortLevelsReady(["low"], None, None, validate_only=True)
            )
            app.query_one("#prompt").value = "/doctor"
            await pilot.press("enter")
            assert await settle(
                pilot,
                lambda: app.query_one("#transcript").as_text().count("Credential stores:") >= 2,
            )
            text2 = app.query_one("#transcript").as_text()
            assert (
                "Effort: auto (no level sent) "
                "(auto (previous level unsupported by model))" in text2
            )
