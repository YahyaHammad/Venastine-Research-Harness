"""
core/doctor.py

ROADMAP_v3 §109 (LC1, LC3, LC5, LC6, LC7): read-only inspection of the
resolved launch, security posture, model/provider setup, tool permissions,
sandbox backends, research services, and credential stores.

ONE PRODUCER, THREE ENTRY POINTS. `--doctor` at launch, `/doctor` in the CLI,
and `/doctor` in the TUI all call `report_lines(DoctorContext(...))`. Every
fact comes from the real resolvers (`config_schema`, `core/config_loader`,
`core/client`, `core/compaction`, `core/pipeline_models`, `security/posture`,
`security/permissions`, `security/sandbox`, `security/hosted`, `credentials`,
`provider_store`, `tools/registry`) rather than a second reading of config.

SIDE-EFFECT RULES (LC5):
  * Zero network calls: never queries provider APIs, never opens an SSH
    connection, never starts MCP servers.
  * Zero interactive prompts: never prompts for workspace trust, a provider
    store passphrase, or the harness secrets master passphrase.
  * Zero writes: creates no database, no store file, and edits no config.
  * Local sandbox probes only: when `probe_sandbox=True` and not in a shared
    hosted session, calls `sandbox.runtime_status(probe=True)` (Docker/Podman,
    cached once per process) and `sandbox.wsl_available()` only when
    `wsl_commands` is on.

SHARED HOSTED MODE (LC7): when `hosted.is_shared()` is true, returns a
redacted session view covering model, effort, context window, provider flags,
effective tools (with hosted refusals), and research services -- omitting host
paths, sandbox runtimes, SSH/WSL details, and server environment variables.
"""

from __future__ import annotations

import os
import stat
from dataclasses import dataclass
from typing import Optional

import config
import config_schema
import credentials
import env_secrets
import provider_store
from core import client as core_client
from core import (
    compaction,
    config_loader,
    connect,
    pipeline_models,
    workspace_trust,
)
from core.reasoning import scholar
from safety.policy_enforcement import redact_diagnostic_text
from security import hosted, posture, sandbox, secrets
from security.permissions import APPROVAL_BY_SHELL_MODE, is_tool_allowed
from tools.base import GRANT_ANYWHERE, GRANT_NEVER, GRANT_SIGNOFF_ONLY

#: Providers routed by name to a native SDK rather than the OpenAI-compatible
#: `/v1` wire. Kept in sync with `core/client.py`.
NATIVE_PROVIDERS = frozenset({"ANTHROPIC", "OPENAI", "GOOGLE", "CHATGPT"})

#: Per-provider boolean flags and the one-line reason each exists (LC1).
PROVIDER_FLAG_HELP = (
    (
        "is_v1_compatible",
        "routes through the OpenAI-compatible /v1 wire instead of a native "
        "SDK (ANTHROPIC, OPENAI, GOOGLE and CHATGPT are routed by name)",
    ),
    (
        "supports_stream_usage",
        "asks streaming responses to report token counts; when false, usage "
        "lines and compaction fall back to character estimates",
    ),
    (
        "echoes_reasoning",
        "sends the model's prior reasoning back on the next step (for "
        "OpenAI-compatible reasoning endpoints that expect it across tool calls)",
    ),
    (
        "accepts_images",
        "lets view_image attach images to chat turns (never in research "
        "passes); when false, view_image is hidden even if allowed",
    ),
)

#: Key file/web/shell/memory tools highlighted in the permissions summary.
_FILE_TOOLS = ("read", "view_image", "write", "edit")
_SHELL_START_TOOLS = (
    "shell",
    "shell_background",
    "shell_monitor",
    "shell_interactive",
    "shell_input",
)
_SHELL_OBSERVE_TOOLS = ("shell_sessions", "shell_output", "shell_kill")


@dataclass(frozen=True)
class DoctorContext:
    """Resolved launch or live-session inputs handed to `report_lines()`."""

    surface: str                    # "launch" | "cli" | "tui"
    mode: str                       # "chat" | "research"
    provider: str
    provider_origin: str
    model: str
    model_origin: str
    effort: Optional[str]
    effort_origin: str
    project_path: Optional[str] = None
    project_trusted: Optional[bool] = None
    has_project_content: bool = False
    active_agent: Optional[str] = None
    active_skills: tuple[str, ...] = ()
    # Research preview options (used by `--doctor --mode research` or defaults)
    attended: Optional[bool] = None
    attended_origin: Optional[str] = None
    unattended: Optional[bool] = None
    unattended_origin: Optional[str] = None
    review: Optional[bool] = None
    review_origin: Optional[str] = None
    scout: bool = False
    granted_tools: tuple[str, ...] = ()
    grant_picker_requested: bool = False
    # Live session state
    connected_mcp_servers: tuple[str, ...] = ()
    mcp_connected: bool = False
    probe_sandbox: bool = True
    shared_hosted: Optional[bool] = None


def _fmt_bool(value: bool) -> str:
    return "on" if value else "off"


def _fmt_effort(value: Optional[str]) -> str:
    return "auto (no level sent)" if not value else value


def _safe(text: str) -> str:
    return redact_diagnostic_text(str(text))


def _is_shared(ctx: DoctorContext) -> bool:
    return hosted.is_shared() if ctx.shared_hosted is None else ctx.shared_hosted


def _provider_entries_readonly() -> tuple[dict, bool, Optional[str]]:
    """Return `(entries, keys_loaded, read_error)` without unlocking or
    prompting for a passphrase (LC5)."""
    try:
        if credentials.using_store():
            opened = provider_store.is_open()
            data = credentials.load_provider_data()
            return data, opened, None
        data = credentials.load_provider_data()
        return data, True, None
    except Exception as exc:  # noqa: BLE001 -- reported as a doctor diagnostic
        return {}, False, _safe(f"{type(exc).__name__}: {exc}")


def _credential_status_line(
    provider: str,
    entries: dict,
    keys_loaded: bool,
    read_error: Optional[str],
    shared: bool,
) -> str:
    if read_error:
        if shared:
            return "could not read provider configuration"
        return f"could not read provider store ({read_error})"
    if not entries and not credentials.source_exists():
        if shared:
            return "no provider connected yet; use /connect"
        return "no providers configured yet (use /providers or /connect in the TUI)"
    if provider not in entries:
        known = ", ".join(sorted(entries)) or "none"
        return f"NOT configured (configured: {known})"
    entry = entries[provider]
    if provider == "CHATGPT":
        from core import chatgpt_auth

        if hosted.is_hosted():
            return "unavailable on hosted deployments (local installs only)"
        status = chatgpt_auth.status()
        if status.signed_in:
            who = f" ({status.email})" if status.email else ""
            return f"ChatGPT plan signed in{who}"
        return "ChatGPT plan not signed in (use /connect chatgpt)"
    if entry.get("API_KEY"):
        return "API key present"
    if entry.get(provider_store.KEY_UNREADABLE):
        if shared:
            return "API key unavailable; reconnect with /connect"
        return (
            "API key in store does not decrypt (row changed or moved); "
            "re-enter it with /providers"
        )
    if entry.get("has_key"):
        if shared:
            return "API key unavailable (provider store is closed)"
        if credentials.using_store() and not keys_loaded:
            problem = credentials.store_problem()
            if problem:
                return f"API key stored, but store is closed ({_safe(problem)})"
            meta = provider_store.store_metadata()
            method = meta.get("unlock")
            if method == provider_store.UNLOCK_KEYSTORE:
                where = meta.get("keystore") or "the OS keystore"
                how = f"unlocked via {where} on a real launch"
            elif method == provider_store.UNLOCK_PASSPHRASE:
                how = "unlocked by passphrase on a real launch"
            else:
                how = "unlocked on a real launch"
            return f"API key stored in encrypted store (left shut by --doctor; {how})"
        return "API key stored, store not open"
    return "no API key (ok only for a local endpoint that requires none)"


def _section_launch(ctx: DoctorContext, shared: bool) -> list[str]:
    lines = ["Launch & posture:"]
    if shared:
        lines.append(
            "  Hosted mode: shared demo (host paths, sandbox runtimes and "
            "server environment are omitted)"
        )
    elif hosted.is_hosted():
        lines.append(f"  Hosted mode: {hosted.mode()}")

    surface = {
        "launch": "CLI preview (--doctor)",
        "cli": "CLI chat (/doctor)",
        "tui": "TUI (/doctor)",
    }.get(ctx.surface, ctx.surface)
    lines.append(f"  Surface: {surface}  |  Mode: {ctx.mode}")

    if ctx.active_agent:
        lines.append(f"  Active agent: {ctx.active_agent}")
    elif ctx.surface in ("cli", "tui"):
        lines.append("  Active agent: default")
    if ctx.active_skills:
        lines.append(f"  Active skills: {', '.join(ctx.active_skills)}")

    if ctx.mode == "research":
        parts = []
        if ctx.unattended:
            src = f" ({ctx.unattended_origin})" if ctx.unattended_origin else ""
            parts.append(f"unattended{src}")
        elif ctx.attended:
            src = f" ({ctx.attended_origin})" if ctx.attended_origin else ""
            parts.append(f"attended{src}")
        else:
            parts.append("headless (gated tools hidden unless granted)")
        if ctx.review is not None:
            src = f" ({ctx.review_origin})" if ctx.review_origin else ""
            parts.append(f"post-run review: {_fmt_bool(ctx.review)}{src}")
        if ctx.scout:
            parts.append("scout: on (stops after Pass 1 on wanted sources)")
        if ctx.grant_picker_requested:
            parts.append("grants: interactive --grant picker on real launch")
        elif ctx.granted_tools:
            parts.append(f"pre-granted tools: {', '.join(ctx.granted_tools)}")
        lines.append("  Research launch: " + "; ".join(parts))

    if shared:
        return lines

    env_overrides = config_schema.active_env_overrides()
    ws_origin = (
        f"${env_overrides['workspace_dir']} env"
        if "workspace_dir" in env_overrides
        else "workspace_dir in config.yaml"
    )
    ws_real = os.path.realpath(config.WORKSPACE_DIR)
    ws_note = ""
    if "workspace_dir" not in env_overrides and os.path.normpath(config.WORKSPACE_DIR) == ".":
        ws_note = " (launch folder; a subfolder such as ./workspace keeps reach narrower)"
    lines.append(f"  Workspace: {ws_real} ({ws_origin}){ws_note}")

    out_origin = (
        "$AGENT_OUTPUT_DIR env"
        if "AGENT_OUTPUT_DIR" in os.environ
        else "derived from workspace"
    )
    lines.append(f"  Output dir: {os.path.realpath(config.OUTPUT_DIR)} ({out_origin})")

    if ctx.project_path:
        if not ctx.has_project_content:
            trust_text = "no .venastine/ or AGENTS.md found"
        elif ctx.project_trusted:
            trust_text = "trusted (project settings, agents, skills and AGENTS.md loaded)"
        else:
            trust_text = (
                "UNTRUSTED (project settings, agents, skills and AGENTS.md NOT "
                "loaded; run normally to review or pass --trust-project)"
            )
        lines.append(f"  Project: {ctx.project_path} — {trust_text}")

    preset = config_schema.preset_state(config_schema.current())
    lines.append(f"  Preset: {preset.describe()}")

    current_posture = posture.current()
    if current_posture.redact_off_env:
        lines.append(
            "  Redaction: OFF ($VENASTINE_REDACT_OFF env — overrides "
            "redact_tool_outputs for this process)"
        )
    elif not current_posture.redact_tool_outputs:
        lines.append("  Redaction: OFF (redact_tool_outputs in config.yaml)")
    else:
        lines.append("  Redaction: on (shipped default)")

    reasons = current_posture.unsafe_reasons()
    if reasons:
        lines.append("  Posture weakenings from shipped defaults:")
        for label, detail in reasons:
            lines.append(f"    - {label}: {detail}")
    else:
        lines.append("  Posture: no weakenings from shipped defaults")
    return lines


def _describe_model_effort_window(
    provider: str, model: str, effort: Optional[str]
) -> tuple[str, str]:
    levels, effort_origin, effort_known = core_client.describe_effort_levels(
        provider, model
    )
    known_tag = "known" if effort_known else "assumed"
    live_pending = (
        not effort_known and provider in core_client.LIVE_EFFORT_PROVIDERS
    )
    if not levels:
        levels_desc = f"none ({known_tag}; {effort_origin})"
        if effort:
            if live_pending:
                levels_desc += (
                    f" — requested {effort!r} may be dropped "
                    "(provider API decides on first send)"
                )
            elif not effort_known:
                levels_desc += (
                    f" — requested {effort!r} will be dropped unless added "
                    "with /config"
                )
            else:
                levels_desc += f" — requested {effort!r} will be dropped"
    else:
        levels_desc = f"{', '.join(levels)} ({known_tag}; {effort_origin})"
        if effort and effort not in levels:
            if live_pending:
                levels_desc += (
                    f" — requested {effort!r} is not in this fallback list "
                    "and may be dropped (provider API decides on first send)"
                )
            elif not effort_known:
                levels_desc += (
                    f" — WARNING: requested {effort!r} is not in this list "
                    "and will be dropped unless added with /config"
                )
            else:
                levels_desc += (
                    f" — WARNING: requested {effort!r} is not in this list "
                    "and will be dropped"
                )

    tokens, win_origin, win_known = compaction.describe_context_limit(model, provider)
    win_tag = "known" if win_known else "assumed"
    win_desc = f"{tokens:,} tokens ({win_tag}; {win_origin})"
    return levels_desc, win_desc


def _section_models(
    ctx: DoctorContext,
    entries: dict,
    keys_loaded: bool,
    read_error: Optional[str],
    shared: bool,
) -> list[str]:
    lines = ["Model, effort & context window:"]
    lines.append(
        f"  Provider: {ctx.provider} ({ctx.provider_origin})"
    )
    lines.append(
        f"  Model: {ctx.model} ({ctx.model_origin})"
    )
    cred_line = _credential_status_line(
        ctx.provider, entries, keys_loaded, read_error, shared
    )
    lines.append(f"  Credential: {cred_line}")

    lines.append(f"  Effort: {_fmt_effort(ctx.effort)} ({ctx.effort_origin})")
    levels_desc, win_desc = _describe_model_effort_window(
        ctx.provider, ctx.model, ctx.effort
    )
    lines.append(f"  Effort levels: {levels_desc}")
    lines.append(f"  Context window: {win_desc}")

    spend = config_loader.spend_cap()
    sources = config_loader.settings_sources()
    if spend is not None:
        tier = sources.get("max_token_budget", "settings.json")
        spend_text = f"{spend:,} tokens (settings.json {tier})"
    else:
        spend_text = "uncapped (shipped default)"
    lines.append(
        f"  Limits: max_tokens={config.MAX_TOKENS:,}, "
        f"max_steps={config.MAX_ITERATIONS} (config.yaml); "
        f"spend cap={spend_text}"
    )

    # Research / secondary model roles
    critic_rem = pipeline_models.remembered("critic")
    critic = pipeline_models.resolve("critic")
    if critic is not None:
        critic_src = (
            "remembered /critic" if critic_rem is not None
            else "critic_model in config.yaml"
        )
        c_levels, c_win = _describe_model_effort_window(
            critic["provider_name"], critic["model"], ctx.effort
        )
        lines.append(
            f"  Critic model (Pass 3a/3b/6b): {critic['provider_name']}/"
            f"{critic['model']} ({critic_src})"
        )
        lines.append(f"    effort levels: {c_levels}")
        lines.append(f"    context window: {c_win}")
    else:
        lines.append(
            "  Critic model (Pass 3a/3b/6b): same as primary "
            "(no /critic or critic_model set)"
        )

    sub_rem = pipeline_models.remembered("subagent")
    if sub_rem is not None:
        lines.append(
            f"  Subagent model: {sub_rem['provider_name']}/{sub_rem['model']} "
            "(remembered /submodel; overridden by any agent pinning its own)"
        )
    else:
        lines.append("  Subagent model: inherits parent model (no /submodel set)")

    # ROADMAP_v4 §180 (FB2).
    second = connect.fallback_label()
    if second is not None:
        lines.append(f"  Second model, when a provider stops a reply: "
                     f"{second[0].replace(' | ', '/', 1)} ({second[1]})")
    else:
        lines.append("  Second model, when a provider stops a reply: none "
                     "(no /fallback or fallback_model set)")

    settings = config_loader.get_settings()
    if "ensemble_mode" in settings:
        ens_on = bool(settings["ensemble_mode"])
        ens_src = f"settings.json ({sources.get('ensemble_mode', 'merged')})"
    else:
        ens_on = bool(config.ENSEMBLE_MODE)
        ens_src = "ensemble_mode in config.yaml"
    if ens_on:
        roster = config.ENSEMBLE_MODELS or []
        if not roster:
            lines.append(
                f"  Ensemble mode: on ({ens_src}), WARNING: ensemble_models "
                "in config.yaml is empty"
            )
        else:
            names = [
                f"{e.get('provider_name', '?')}/{e.get('model', '?')}"
                for e in roster if isinstance(e, dict)
            ]
            lines.append(
                f"  Ensemble mode: on ({ens_src}; {len(roster)} models: "
                f"{', '.join(names)})"
            )
    else:
        lines.append(f"  Ensemble mode: off ({ens_src})")
    lines.append(
        "  Research pass effort: every pass receives the resolved effort "
        "above, re-validated per receiving model"
    )
    return lines


def _section_provider_flags(
    ctx: DoctorContext, entries: dict, shared: bool
) -> list[str]:
    lines = [f"Provider flags ({ctx.provider}):"]
    entry = entries.get(ctx.provider)
    if entry is None:
        if shared:
            lines.append(
                f"  {ctx.provider} is not connected; no per-provider "
                "flags are loaded."
            )
        else:
            lines.append(
                f"  {ctx.provider} is not in the provider store; no "
                "per-provider flags are loaded."
            )
        return lines

    url = (entry.get("API_URL") or "").strip()
    if url:
        if shared and ctx.provider not in credentials.session_provider_names():
            # LC7: operator-configured endpoints in a shared demo may point
            # at an internal gateway; only session-connected (/connect) URLs
            # are shown.
            lines.append("  Endpoint: configured (redacted in shared demo)")
        else:
            lines.append(f"  Endpoint: {_safe(url)}")
    elif ctx.provider in NATIVE_PROVIDERS:
        lines.append("  Endpoint: native SDK default")
    else:
        lines.append("  Endpoint: (empty)")

    is_native = ctx.provider in NATIVE_PROVIDERS
    for flag, reason in PROVIDER_FLAG_HELP:
        val = (
            core_client.entry_accepts_images(entry)
            if flag == "accepts_images"
            else bool(entry.get(flag, False))
        )
        extra = ""
        if is_native and flag in ("is_v1_compatible", "echoes_reasoning"):
            extra = " [ignored for native provider]"
        lines.append(f"  {flag}: {val}{extra} — {reason}")
    return lines


def _section_tools(
    ctx: DoctorContext, entries: dict, shared: bool
) -> list[str]:
    from agents.manager import manager as agent_manager
    from tools.registry import registry

    lines = ["Tool permissions & approvals (now vs as shipped):"]
    perms = config.ToolPermissions()
    approvals = config.ToolApprovals()
    refused = hosted.refused_tools() if shared else frozenset()

    active_agent_def = (
        agent_manager.get(ctx.active_agent) if ctx.active_agent else None
    )
    tool_ctx = (
        agent_manager.active_context(active_agent_def)
        if active_agent_def is not None
        else None
    )

    diffs: list[str] = []
    for name, shipped_allow in config_schema.SHIPPED_TOOL_PERMISSIONS.items():
        now_allow = bool(getattr(perms, name))
        has_app = name not in APPROVAL_BY_SHELL_MODE
        now_app = bool(getattr(approvals, name)) if has_app else None
        shipped_app = (
            config_schema.SHIPPED_TOOL_APPROVALS[name] if has_app else None
        )
        if now_allow != shipped_allow or now_app != shipped_app:
            parts = []
            if now_allow != shipped_allow:
                parts.append(
                    f"allowed={_fmt_bool(now_allow)} "
                    f"(shipped: {_fmt_bool(shipped_allow)})"
                )
            else:
                parts.append(f"allowed={_fmt_bool(now_allow)}")
            if has_app and now_app != shipped_app:
                parts.append(
                    f"approval={_fmt_bool(bool(now_app))} "
                    f"(shipped: {_fmt_bool(bool(shipped_app))})"
                )
            elif not has_app:
                parts.append(
                    f"approval=shell_approval_mode ({posture.current().shell_approval_mode})"
                )
            diffs.append(f"    - {name}: {', '.join(parts)}")

    if diffs:
        lines.append("  Changed from shipped config.yaml:")
        lines.extend(diffs)
    else:
        lines.append("  Changed from shipped config.yaml: none (all built-in tools match shipped defaults)")

    # Key tool groups at a glance
    current_posture = posture.current()
    file_parts = []
    for name in _FILE_TOOLS:
        allowed = bool(getattr(perms, name)) and name not in refused
        if name == "view_image" and allowed and not core_client.entry_accepts_images(
            entries.get(ctx.provider)
        ):
            file_parts.append("view_image=allowed(hidden: accepts_images=False)")
        else:
            app_str = ", asks" if getattr(approvals, name) else ""
            file_parts.append(f"{name}={_fmt_bool(allowed)}{app_str}")
    lines.append("  File tools: " + ", ".join(file_parts))
    if not shared:
        lines.append(
            f"    guards: file_link_escape={current_posture.file_link_escape}, "
            f"file_outside_warning={_fmt_bool(current_posture.file_outside_warning)}, "
            f"file_hook_write={current_posture.file_hook_write}, "
            f"allow_git_writes={_fmt_bool(current_posture.allow_git_writes)}"
        )

    fetch_allowed = bool(getattr(perms, "fetch_url")) and "fetch_url" not in refused
    fetch_app = "always asks" if getattr(approvals, "fetch_url") else (
        "supplied URLs unasked; model-composed URLs ask or refuse headless"
    )
    lines.append(
        f"  fetch_url: {_fmt_bool(fetch_allowed)} ({fetch_app}; "
        f"respect_robots_txt={_fmt_bool(bool(config.RESPECT_ROBOTS_TXT))})"
    )

    # LC3: remember explicitly reported
    rem_allowed = bool(getattr(perms, "remember")) and "remember" not in refused
    rem_app = bool(getattr(approvals, "remember"))
    lines.append(
        f"  remember: {_fmt_bool(rem_allowed)}, "
        f"approval={_fmt_bool(rem_app)} (shipped: on, approval=on) — "
        "GRANT_NEVER; asks every time in chat, hidden on headless research "
        "runs, never grantable"
    )

    shell_parts = [
        f"{name}={_fmt_bool(bool(getattr(perms, name)) and name not in refused)}"
        for name in _SHELL_START_TOOLS
    ]
    lines.append(
        f"  Shell start/input tools: {', '.join(shell_parts)} "
        f"(shell_approval_mode={current_posture.shell_approval_mode})"
    )
    obs_parts = [
        f"{name}={_fmt_bool(bool(getattr(perms, name)) and name not in refused)}"
        for name in _SHELL_OBSERVE_TOOLS
    ]
    lines.append(f"  Session management tools: {', '.join(obs_parts)}")

    if shared and refused:
        lines.append(
            f"  Shared hosted refusals ({len(refused)} tools forced off): "
            f"{', '.join(sorted(refused))}"
        )

    # Headless research visibility, derived from registry.headless_hidden()
    granted_set = set(ctx.granted_tools) if ctx.granted_tools else None
    hidden = sorted(
        registry.headless_hidden(context=tool_ctx, granted=granted_set, images=False)
    )
    if hidden:
        grantable_list = []
        never_list = []
        signoff_list = []
        dynamic_list = []
        for name in hidden:
            policy = registry.grant_policy(name)
            if registry.grantable(name) and policy == GRANT_ANYWHERE:
                grantable_list.append(name)
            elif policy == GRANT_NEVER:
                never_list.append(name)
            elif policy == GRANT_SIGNOFF_ONLY:
                signoff_list.append(name)
            else:
                dynamic_list.append(name)
        lines.append("  Headless research runs will NOT advertise:")
        if grantable_list:
            names_csv = ",".join(grantable_list)
            lines.append(
                f"    - {', '.join(grantable_list)} "
                f"(grant for one run: --grant-tools {names_csv} or --grant / "
                "--attended; in TUI: /research --grant)"
            )
        if signoff_list:
            lines.append(
                f"    - {', '.join(signoff_list)} "
                "(subagent sign-off only; not grantable via --grant; "
                "reachable with --attended)"
            )
        if never_list:
            lines.append(
                f"    - {', '.join(never_list)} "
                "(never grantable; reachable only with --attended)"
            )
        if dynamic_list:
            lines.append(
                f"    - {', '.join(dynamic_list)} "
                "(per-call approval check; not grantable by name; "
                "reachable with --attended)"
            )
    else:
        lines.append(
            "  Headless research runs: no currently allowed tools are hidden "
            "by the headless approval filter"
        )

    # Note granted tools that were requested on --doctor but are not grantable
    if ctx.granted_tools:
        invalid_grants = []
        for name in ctx.granted_tools:
            if not registry.is_allowed(name, tool_ctx):
                invalid_grants.append(f"{name} (not allowed)")
            elif not registry.grantable(name):
                invalid_grants.append(f"{name} (per-call check, not grantable by name)")
            elif registry.grant_policy(name) != GRANT_ANYWHERE:
                invalid_grants.append(f"{name} (grant policy: {registry.grant_policy(name)})")
        if invalid_grants:
            lines.append(
                "  Grant notes: " + "; ".join(invalid_grants)
            )

    # Dynamic tools enabled under headless mode (e.g. shell/write/edit)
    enabled_shell = [
        n for n in ("shell", "shell_background", "shell_monitor", "shell_interactive")
        if is_tool_allowed(n, tool_ctx) and n not in hidden
    ]
    if enabled_shell:
        lines.append(
            f"  Dynamic shell tools ({', '.join(enabled_shell)}): advertised "
            f"headless under shell_approval_mode={current_posture.shell_approval_mode}, "
            "but any call requiring approval is refused without --attended"
        )

    # MCP servers (connected in session, or configured on disk for --doctor)
    mcp_approvals = registry.mcp_approvals()
    if ctx.mcp_connected:
        server_names = _connected_mcp_server_names(ctx, mcp_approvals, shared)
        if server_names:
            gated_mcp = sum(1 for req in mcp_approvals.values() if req)
            lines.append(
                f"  MCP servers connected: {', '.join(server_names)} "
                f"({len(mcp_approvals)} tools, {gated_mcp} approval-gated)"
            )
        else:
            lines.append("  MCP servers connected: none")
    elif not shared:
        from mcp_client import config as mcp_config

        try:
            proj = ctx.project_path or os.getcwd()
            trusted = bool(ctx.project_trusted)
            servers = mcp_config.load_server_configs(proj, trusted)
        except Exception as exc:  # noqa: BLE001 -- reported, never crashes doctor
            lines.append(f"  MCP servers configured: could not read config ({_safe(str(exc))})")
        else:
            if servers:
                summary = ", ".join(
                    f"{name} ({cfg.tier})" for name, cfg in sorted(servers.items())
                )
                lines.append(
                    f"  MCP servers configured (not started by --doctor): {summary}; "
                    "MCP tools default to approval-required (hidden headless "
                    "unless autoApprove, --grant, or --attended)"
                )
            else:
                lines.append("  MCP servers configured: none")
    return lines


def _connected_mcp_server_names(
    ctx: DoctorContext, mcp_approvals: dict, shared: bool
) -> list[str]:
    """Recover connected MCP server names without relying on splitting `__`.

    `mcp_client/registration.py` tracks the exact `server -> [tool_names]`
    mapping because server names may contain `__` (e.g. `fs__legacy`). For
    any tool in `mcp_approvals` not registered through `register_all()`,
    match longest-first against configured server names before falling back
    to splitting on `__`.
    """
    if ctx.connected_mcp_servers:
        return list(ctx.connected_mcp_servers)
    if not mcp_approvals:
        return []

    from mcp_client import registration as mcp_registration

    found: set[str] = set()
    remaining = set(mcp_approvals)
    for server_name, tool_names in mcp_registration.registered_servers().items():
        matched = remaining.intersection(tool_names)
        if matched:
            found.add(server_name)
            remaining.difference_update(matched)

    if remaining and not shared:
        from mcp_client import config as mcp_config

        try:
            proj = ctx.project_path or os.getcwd()
            configured = mcp_config.load_server_configs(
                proj, bool(ctx.project_trusted)
            )
        except Exception:  # noqa: BLE001 -- best-effort fallback
            configured = {}
        for server_name in sorted(configured, key=len, reverse=True):
            prefix = f"{mcp_registration.NAME_PREFIX}{server_name}__"
            matched = {name for name in remaining if name.startswith(prefix)}
            if matched:
                found.add(server_name)
                remaining.difference_update(matched)

    for name in remaining:
        parts = name.split("__", 2)
        if len(parts) == 3:
            found.add(parts[1])
    return sorted(found)


def _section_sandbox(ctx: DoctorContext) -> list[str]:
    lines = ["Sandbox, backends & fallback:"]
    current_posture = posture.current()

    rt_name, rt_reason, _refused = sandbox.runtime_status(probe=ctx.probe_sandbox)
    if rt_name:
        pretty = "Docker" if rt_name == sandbox.DOCKER else "Podman"
        lines.append(
            f"  Container runtime: {pretty} found; commands run in a container "
            f"with no network unless declared (image: {config.SANDBOX_DOCKER_IMAGE})"
        )
    else:
        reason_part = f" ({rt_reason})" if rt_reason else ""
        lines.append(f"  Container runtime: none available{reason_part}")
    host = "ON" if current_posture.host_selectable else "off"
    fallback = "ON" if current_posture.host_fallback_active else "off"
    lines.append(f"  Host backend: {host}. Omitted-backend fallback: {fallback}.")
    if current_posture.host_selectable or current_posture.host_fallback_active:
        if current_posture.auto_approve_host_commands:
            consent = "ordinary commands run unprompted even under always"
        elif current_posture.shell_approval_mode == "never":
            consent = "blocked because mode 'never' cannot request approval"
        else:
            consent = "each command needs approval"
        env = ("inherited environment and PATH" if current_posture.host_environment_active
               else "scrubbed environment")
        lines.append(f"  Host commands run as you with no filesystem or network "
                     f"isolation, {env}, {consent}.")

    # Hardening & disk bounds
    h = current_posture.container_hardening
    d = current_posture.disk_bounds
    lines.append(
        "  Container hardening: "
        f"no_new_privileges={_fmt_bool(h.no_new_privileges)}, "
        f"drop_mknod_setfcap={_fmt_bool(h.drop_mknod_setfcap)}, "
        f"drop_capabilities={_fmt_bool(h.drop_capabilities)}, "
        f"run_as_user={_fmt_bool(h.run_as_user)}, "
        f"read_only_root={_fmt_bool(h.read_only_root)}"
    )
    lines.append("  Proxy settings passed to networked Podman commands: "
                 f"{_fmt_bool(current_posture.sandbox_pass_proxy)}")
    growth = f"{d.max_growth_mb} MB" if d.max_growth_mb else "off"
    fsize = f"{d.max_file_mb} MB" if d.max_file_mb else "off"
    floor = f"{d.min_free_mb} MB" if d.min_free_mb else "off"
    caps = f"container max_file={fsize}"
    if current_posture.host_selectable or current_posture.host_fallback_active:
        reason = sandbox.fallback_limits_disabled_reason()
        host_cap = f"off ({reason})" if reason else fsize
        caps += f", host max_file={host_cap}"
    lines.append(f"  Disk bounds: min_free={floor}, max_growth={growth}, {caps}")

    lines.append(f"  Shell approval mode: {current_posture.shell_approval_mode}")
    if current_posture.shell_approval_mode == "classified":
        cs = current_posture.shell_classifier
        if cs.configured:
            lines.append(
                f"    classifier: {cs.model} at {_safe(cs.url)} "
                f"(style={cs.style}, on_fail={cs.on_fail})"
            )
        else:
            lines.append(
                "    classifier: not configured yet (every call it would "
                "judge asks, as under tiered)"
            )

    if current_posture.allow_wsl_backend:
        if ctx.probe_sandbox:
            if sandbox.wsl_available():
                distro = sandbox.wsl_distro() or "default"
                lines.append(
                    f"  WSL backend: ON (distro: {distro}; NOT a sandbox — "
                    "reaches host files and Windows interop)"
                )
            else:
                lines.append(
                    f"  WSL backend: ON, unavailable ({sandbox.wsl_unavailable_reason()})"
                )
        else:
            lines.append("  WSL backend: ON (distro not probed)")
    else:
        lines.append("  WSL backend: off (shipped default)")

    if current_posture.allow_ssh_backend:
        _label, detail = sandbox.ssh_target_status()
        lines.append(f"  SSH backend: ON — {detail}")
    else:
        lines.append("  SSH backend: off (shipped default)")
    return lines


def _openalex_key_status(shared: bool) -> str:
    env_val = os.environ.get(scholar.KEY_NAME)
    if env_val:
        return "present" if shared else "present (environment)"
    if scholar.KEY_NAME in os.environ:
        return "not set (empty in environment)" if not shared else "not set"
    if env_secrets.get_env_secret(scholar.KEY_NAME, required=False):
        return "present" if shared else "present (.env)"
    if shared:
        return "not set (keyless — lower daily budget)"
    return "not set (keyless — lower daily budget; set OPENALEX_API_KEY in env or .env)"


def _section_research_services(shared: bool) -> list[str]:
    lines = ["Research services & network:"]
    oa_enabled = bool(config.SCHOLAR_LOOKUP)
    oa_key = _openalex_key_status(shared)
    mailto = "set" if (config.SCHOLAR_MAILTO or "").strip() else "not set"
    lines.append(
        f"  OpenAlex (scholar_lookup): {_fmt_bool(oa_enabled)} — "
        f"OPENALEX_API_KEY: {oa_key}; scholar_mailto: {mailto}"
    )

    emb_rem = pipeline_models.remembered("embedder")
    emb = pipeline_models.resolve("embedder")
    if emb is not None:
        emb_src = (
            "remembered /embedder" if emb_rem is not None
            else "embedder_model in config.yaml"
        )
        lines.append(
            f"  Embedder: {emb['provider_name']}/{emb['model']} ({emb_src})"
        )
    else:
        lines.append(
            "  Embedder: not configured (source similarity scoring disabled; "
            "set with /embedder or embedder_model in config.yaml)"
        )

    lines.append(
        f"  Report style: {config.REPORT_STYLE} (config.yaml)  |  "
        f"synthesis_outline: {_fmt_bool(config.SYNTHESIS_OUTLINE)}  |  "
        f"persist_source_text: {_fmt_bool(bool(config.PERSIST_SOURCE_TEXT))}"
    )
    no_lineage = config.COMPLETENESS_LINEAGE and not oa_enabled
    lines.append(
        f"  read_whole_sources: {_fmt_bool(config.READ_WHOLE_SOURCES)}  |  "
        f"read_pages_together: {_fmt_bool(config.READ_PAGES_TOGETHER)}  |  "
        f"recheck_conclusions: {_fmt_bool(config.RECHECK_CONCLUSIONS)}  |  "
        f"plan_wider_queries: {_fmt_bool(config.PLAN_WIDER_QUERIES)}  |  "
        f"completeness_lineage: {_fmt_bool(config.COMPLETENESS_LINEAGE)}"
        + (", but does nothing while scholar_lookup is off" if no_lineage else "")
    )

    caps = []
    if config.NETWORK_LIMIT_TOOLS_MB:
        caps.append(f"tools={config.NETWORK_LIMIT_TOOLS_MB} MB")
    if config.NETWORK_LIMIT_PROVIDER_MB:
        caps.append(f"provider={config.NETWORK_LIMIT_PROVIDER_MB} MB")
    if config.NETWORK_LIMIT_MCP_MB:
        caps.append(f"mcp={config.NETWORK_LIMIT_MCP_MB} MB")
    if caps:
        lines.append(
            f"  Network rolling limits ({config.NETWORK_WINDOW_HOURS:g}h window): "
            + ", ".join(caps)
        )
    else:
        lines.append("  Network rolling limits: off (shipped default)")
    return lines


def _file_protection_note(path: str) -> str:
    if not os.path.exists(path):
        return "file does not exist"
    if os.name == "nt":
        return "Windows (POSIX mode bits do not apply; protected by directory ACL)"
    try:
        mode = stat.S_IMODE(os.stat(path).st_mode)
    except OSError as exc:
        return f"permissions unreadable ({exc})"
    if mode & 0o077:
        return (
            f"POSIX mode {mode:04o} — WARNING: readable/writable beyond owner "
            "(recommend chmod 600)"
        )
    return f"POSIX mode {mode:04o} (owner-only)"


def _section_credentials(
    ctx: DoctorContext, entries: dict, keys_loaded: bool, shared: bool
) -> list[str]:
    lines = ["Credential stores:"]
    if shared:
        lines.append(
            "  Shared demo: connected provider keys are held in memory for "
            "this session only and are never written to disk."
        )
        return lines

    if credentials.using_store():
        path = provider_store.store_path()
        if provider_store.exists(path):
            meta = provider_store.store_metadata(path)
            method = meta.get("unlock")
            if method == provider_store.UNLOCK_KEYSTORE:
                ks = meta.get("keystore") or "the OS keystore"
                unlock_desc = f"AES-256-GCM, data key in {ks}"
            elif method == provider_store.UNLOCK_PASSPHRASE:
                unlock_desc = "AES-256-GCM, wrapped under scrypt passphrase"
            else:
                unlock_desc = "unlock metadata unreadable"
            state = "open" if keys_loaded else "shut"
            prob = credentials.store_problem()
            if prob:
                state = f"closed ({_safe(prob)})"
            unreadable = sorted(
                n for n, e in entries.items()
                if e.get(provider_store.KEY_UNREADABLE)
            )
            bad_note = (
                f"; UNREADABLE keys: {', '.join(unreadable)}" if unreadable else ""
            )
            lines.append(
                f"  Provider store: {path} (encrypted; {unlock_desc}; "
                f"{state}; {len(entries)} configured; "
                f"{_file_protection_note(path)}{bad_note})"
            )
        else:
            lines.append(
                f"  Provider store: {path} (encrypted store not created yet; "
                "use /providers or /connect in the TUI)"
            )
        stray = credentials.launch_folder_file()
        if stray:
            lines.append(f"  Notice: {credentials.not_imported_line(stray)}")
    else:
        path = credentials.storage_path()
        lines.append(
            f"  Provider file ($AGENT_PROVIDERS_FILE, plaintext): {path} "
            f"({len(entries)} configured; {_file_protection_note(path)})"
        )

    from core import chatgpt_auth

    auth_path = chatgpt_auth.auth_path()
    if ctx.provider == "CHATGPT" or os.path.isfile(auth_path):
        if hosted.is_hosted():
            lines.append("  ChatGPT plan auth: disabled on hosted deployments")
        else:
            st = chatgpt_auth.status()
            if st.signed_in:
                who = f" ({st.email})" if st.email else ""
                lines.append(
                    f"  ChatGPT plan auth: {auth_path} (signed in{who}; "
                    f"{_file_protection_note(auth_path)})"
                )
            else:
                lines.append(
                    f"  ChatGPT plan auth: {auth_path} (not signed in; "
                    f"{_file_protection_note(auth_path)})"
                )

    sec_path = secrets.store_path()
    if secrets.exists():
        sec_state = "unlocked" if secrets.is_unlocked() else "locked (passphrase)"
        lines.append(
            f"  Harness secrets store (SSH/WSL): {sec_path} "
            f"({sec_state}; {_file_protection_note(sec_path)})"
        )
    else:
        lines.append(
            f"  Harness secrets store (SSH/WSL): {sec_path} (not created yet)"
        )
    return lines


def report_lines(ctx: DoctorContext) -> list[str]:
    """Build the full read-only `/doctor` and `--doctor` diagnostic report
    (ROADMAP_v3 §109, LC1/LC3/LC5/LC7)."""
    shared = _is_shared(ctx)
    entries, keys_loaded, read_error = _provider_entries_readonly()

    sections: list[list[str]] = [
        _section_launch(ctx, shared),
        _section_models(ctx, entries, keys_loaded, read_error, shared),
        _section_provider_flags(ctx, entries, shared),
        _section_tools(ctx, entries, shared),
    ]
    if not shared:
        sections.append(_section_sandbox(ctx))
    sections.append(_section_research_services(shared))
    sections.append(_section_credentials(ctx, entries, keys_loaded, shared))

    out: list[str] = []
    for index, section in enumerate(sections):
        if index:
            out.append("")
        out.extend(section)
    return out


def describe_provider_origin(
    cli_provider: Optional[str],
    settings: dict,
    *,
    remembered: bool = False,
) -> str:
    """Human-readable origin for the active provider, from the real precedence."""
    if cli_provider:
        return "--provider flag"
    if remembered:
        return "remembered /model"
    if settings.get("default_provider"):
        tier = config_loader.settings_sources().get("default_provider", "merged")
        return f"settings.json default_provider ({tier})"
    return "built-in default"


def describe_model_origin(
    cli_model: Optional[str],
    settings: dict,
    *,
    remembered: bool = False,
) -> str:
    """Human-readable origin for the active model, from the real precedence."""
    if cli_model:
        return "--model flag"
    if remembered:
        return "remembered /model"
    if settings.get("default_model"):
        tier = config_loader.settings_sources().get("default_model", "merged")
        return f"settings.json default_model ({tier})"
    env_overrides = config_schema.active_env_overrides()
    if "default_model" in env_overrides:
        return f"${env_overrides['default_model']} env"
    return "default_model in config.yaml"


def describe_effort_origin(
    cli_effort: Optional[str],
    settings: dict,
    *,
    tui_effort: Optional[str] = None,
) -> str:
    """Human-readable origin for the active reasoning effort."""
    if cli_effort is not None:
        return "--effort flag"
    sources = config_loader.settings_sources()
    if tui_effort is not None:
        tier = sources.get("tui.effort", "merged")
        return f"settings.json tui.effort ({tier})"
    if settings.get("effort") is not None:
        tier = sources.get("effort", "merged")
        return f"settings.json effort ({tier})"
    return "effort in config.yaml"


def load_settings_readonly(project_path: str) -> tuple[dict, bool, bool]:
    """Initialize `config_loader` for `project_path` WITHOUT prompting for
    workspace trust (LC5). Returns `(settings, trusted, has_project_content)`."""
    has_content = bool(workspace_trust.content_files(project_path))
    trusted = workspace_trust.is_trusted(project_path)
    config_loader.initialize(project_path)
    return config_loader.get_settings(), trusted, has_content
