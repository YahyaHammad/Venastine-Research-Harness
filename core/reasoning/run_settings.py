"""Data-only settings retained with each start or resume of a research run."""

from __future__ import annotations

import hashlib
import json
import logging
from contextvars import ContextVar
from dataclasses import asdict
from datetime import UTC, datetime
from pathlib import Path
from threading import Lock
from uuid import uuid4

from sqlalchemy.exc import SQLAlchemyError

import config
from core import config_loader, model_windows, pipeline_models, second_model
from core.reasoning.source_scoring import prefixes_for
from safety.policy_enforcement import redact_diagnostic_text
from security.posture import current as current_posture

FILENAME = "run_settings.json"
logger = logging.getLogger(__name__)
_ATTEMPT: ContextVar = ContextVar("research_settings_attempt", default=None)

# Explicit fields keep connection endpoints, identities and credentials out of
# saved research artifacts. Always take resolved values where a resolver exists.
_LIMITS = (
    "MAX_TOKENS", "MAX_ITERATIONS", "MODEL_CALL_MAX_RETRIES",
    "MODEL_CALL_RETRY_BASE_DELAY_S", "MODEL_CALL_READ_TIMEOUT_S",
    "SUBAGENT_MAX_DEPTH", "SUBAGENT_MAX_PARALLEL", "MAX_CATALOG_TEXT_CHARS",
    "MAX_REVIEW_FINDINGS", "MAX_REVIEW_REFINEMENTS", "WANTED_SOURCES_WAIT_S",
    "RESEARCH_CLAIMS_PER_CALL",
    "WANTED_SOURCES_RETRY_PARALLEL", "ATTENDED_APPROVAL_TIMEOUT_S",
    "COMPACTION_PIPELINE_BACKSTOP_TOKENS", "TOOL_COMPUTE_TIMEOUT_S",
    "MAX_READ_LINES", "MAX_READ_CHARS", "MAX_FILE_SIZE_BYTES", "MAX_IMAGE_BYTES",
    "FETCH_MAX_HTML_MB", "FETCH_MAX_PDF_MB", "MCP_MAX_EVENT_BYTES",
    "NETWORK_WINDOW_HOURS", "NETWORK_LIMIT_TOOLS_MB", "NETWORK_LIMIT_PROVIDER_MB",
    "NETWORK_LIMIT_MCP_MB", "MODEL_CONTEXT_WINDOWS", "DEFAULT_CONTEXT_WINDOW",
)
_SOURCE_POLICY = (
    "DOMAIN_AUTHORITY_CLASSES", "DEFAULT_DOMAIN_AUTHORITY",
    "DOMAIN_AUTHORITY_SUFFIXES", "SCHOLAR_TIMEOUT_S", "SCHOLAR_MAX_RETRIES",
    "SCHOLAR_RETRY_BASE_DELAY_S", "SCHOLAR_CACHE_TTL_S",
    "SCHOLAR_VENUE_CREDIT", "SCHOLAR_RETRACTED_AUTHORITY",
    # Which pages fetch_url may read (ROADMAP_v3 §136), so two runs that
    # differ in it read different sources.
    "RESPECT_ROBOTS_TXT",
    # How far the lineage reaches and what links two papers in it
    # (ROADMAP_v3 §112, LG9, LG14 and LG18): two runs that differ in these
    # list different works and groups in lineage.json and the report.
    "LINEAGE_MAX_SEEDS", "LINEAGE_CITERS_PER_SEED", "LINEAGE_FIELD_WORKS",
    "LINEAGE_FIELD_MIN_CITERS", "LINEAGE_GROUP_MIN_SHARE",
    "LINEAGE_GROUP_MIN_WORKS", "LINEAGE_NEARBY_GROUPS",
)


def _config_values(names: tuple[str, ...]) -> dict:
    return {name.lower(): getattr(config, name) for name in names}


def _public(value):
    """Copy JSON-native data and redact strings before either copy is written."""
    if isinstance(value, str):
        return redact_diagnostic_text(value)
    if isinstance(value, dict):
        return {_public(str(key)): _public(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_public(item) for item in value]
    return value


def _model(provider: str, model: str, effort: str | None) -> dict:
    return {"provider": provider, "model": model, "effort": effort,
            "context_window_override": model_windows.window_for(provider, model)}


def _build_version() -> str | None:
    package = Path(__file__).resolve().parents[2] / "package.json"
    try:
        return json.loads(package.read_text(encoding="utf-8"))["version"]
    except (OSError, ValueError, KeyError):
        return None


def origin_digest(origin: str | None) -> str | None:
    return hashlib.sha256(origin.encode("utf-8")).hexdigest() if origin else None


def capture(*, model: str, provider: str, critic: tuple[str, str], effort: str | None,
            roster: list, scorer, source_scoring: dict, confidence: dict, scholar_enabled: bool,
            authorization, review_enabled: bool, review, ask, unattended: bool, scout: bool,
            resume_point, max_rounds: int, json_retries: int, knock_out=None,
            trial=None, branched_from: str | None = None,
            given: dict | None = None) -> dict:
    from core.client import embedding_origin
    from tools.registry import registry

    security = current_posture()
    budget = authorization.budget if authorization is not None else None
    subagent = pipeline_models.resolve("subagent")
    settings = {
        "version": _build_version(),
        "models": {
            "primary": _model(provider, model, effort),
            "critic": _model(*critic, effort),
            "ensemble": [_model(entry["provider_name"], entry["model"], effort)
                         for entry in roster],
            "embedder": ({"provider": scorer.provider_name, "model": scorer.model,
                          "prefixes": prefixes_for(scorer.model),
                          "similarity_floor": scorer.floor, "similarity_ceiling": scorer.ceiling}
                         if scorer is not None else None),
            "subagent_override": subagent,
        },
        "execution": {
            "scout": scout, "unattended": unattended,
            "source_questions": ask is not None and not unattended,
            "review": review_enabled,
            "review_consent": review_enabled and review is not None,
            "attended_approvals": authorization is not None and authorization.provider is not None,
            "preapproved_tools": sorted(authorization.granted_tools) if authorization else [],
            "preapproved_call_limit": budget.limit if budget is not None else None,
            "applied_spend_cap": config_loader.spend_cap(),
        },
        "confidence": confidence,
        "source_scoring": source_scoring,
        "source_policy": {"scholar_lookup": scholar_enabled, **_config_values(_SOURCE_POLICY)},
        "compaction": config_loader.effective_compaction(),
        "limits": {"max_pipeline_retries": max_rounds, "max_json_retries": json_retries,
                   **_config_values(_LIMITS)},
        "tools": {
            "permissions": asdict(config.ToolPermissions()),
            "approvals": asdict(config.ToolApprovals()),
            "shell_approval_mode": security.shell_approval_mode,
            "allow_host_backend": security.allow_host_backend,
            "host_selectable": security.host_selectable,
            "allow_host_fallback": security.host_fallback_active,
            "auto_approve_host_commands": security.auto_approve_host_commands,
            # The one switch these two were (ROADMAP_v4 §177, CV6), kept so
            # that a run from before still compares.
            "allow_unisolated_host_commands": (
                security.host_inherit_environment and security.host_no_limits),
            "host_inherit_environment": security.host_inherit_environment,
            "host_no_limits": security.host_no_limits,
            "auto_approve_wsl_commands": security.auto_approve_wsl_commands,
            "allow_wsl": security.allow_wsl_backend,
            "allow_ssh": security.allow_ssh_backend,
            "allow_git_writes": security.allow_git_writes,
            "file_link_escape": security.file_link_escape,
            "file_outside_warning": security.file_outside_warning,
            "file_hook_write": security.file_hook_write,
            "redact_tool_outputs": security.redact_tool_outputs and not security.redact_off_env,
            "container_hardening": asdict(security.container_hardening),
            "sandbox_pass_proxy": security.sandbox_pass_proxy,
        },
        "mcp_tools": registry.mcp_approvals(),
        "artifacts": {"report_style": config.REPORT_STYLE,
                      "persist_source_text": config.PERSIST_SOURCE_TEXT},
    }
    if config.MAX_TOOL_OUTPUT_CHARS != config.MAX_READ_CHARS:
        # ROADMAP_v4 §177 (CV6). One setting was both until then, so a run
        # where they are equal is recorded as one from before is.
        settings["limits"]["max_tool_output_chars"] = \
            config.MAX_TOOL_OUTPUT_CHARS
    second = second_model.chosen()
    if second is not None:
        # ROADMAP_v4 §180 (FB8). Only when one is set, by the rule below.
        settings["models"]["second_model"] = {
            "provider": second[0], "model": second[1]}
    if knock_out is not None:
        # ROADMAP_v3 §115 (ME8). Only on a knock-out run, so a full run's
        # settings are what they were, and a comparison of the two names
        # this key as the difference.
        from core.reasoning import knockout
        settings["knock_out"] = knockout.settings(knock_out)
    if trial is not None:
        # §115 (ME10), by the same rule.
        from core.reasoning import trial_arms
        settings["trial"] = trial_arms.settings(trial)
    for setting, words in (given or {}).items():
        # §106 (SO8), §110 (AD4), §111 (DG11), §112 (LG21) and §116 (QA3), by the same rule:
        # only on a run it was on for, with a digest of the words its passes
        # were given.
        from core.reasoning import trial_arms
        settings[setting] = {"prompt_sha256": trial_arms.digest(words, setting)}
    attempt = {
        "id": str(uuid4()),
        # ROADMAP_v3 §115 (ME6). A branch starts after a stage another run
        # reached, under that run's settings for what came before.
        "kind": ("start" if resume_point is None
                 else "branch" if branched_from else "resume"),
        "started_at": datetime.now(UTC).isoformat(),
        "after_stage": None if resume_point is None else resume_point.stage,
        "embedding_origin_digest": origin_digest(embedding_origin(scorer.provider_name))
        if scorer is not None else None,
        "settings": _public(settings),
        "adjustments": [],
    }
    if branched_from:
        attempt["branched_from"] = str(branched_from)
    return attempt


def enter_attempt(run_id, attempt: dict):
    """Bind an attempt to its passes and to work they start with a copied context."""
    previous = _ATTEMPT.get()
    _ATTEMPT.set((run_id, attempt, Lock()))
    return previous


def leave_attempt(previous) -> None:
    _ATTEMPT.set(previous)


def current_attempt() -> dict | None:
    """The attempt this code is running in, or None outside a run."""
    current = _ATTEMPT.get()
    return current[1] if current is not None else None


def record_adjustment(provider, model, setting, requested, applied, reason,
                      pass_id: str | None = None) -> None:
    """`pass_id` names the pass, for a change that is one pass's own rather
    than the model's (ROADMAP_v4 §180, FB8)."""
    current = _ATTEMPT.get()
    if current is None:
        return
    run_id, attempt, lock = current
    adjustment = _public({"provider": provider, "model": model, "setting": setting,
                          "requested": requested, "applied": applied, "reason": reason,
                          **({"pass": pass_id} if pass_id else {})})
    from core.reasoning.pipeline_storage import save_settings_adjustment

    with lock:
        if adjustment in attempt["adjustments"]:
            return
        try:
            save_settings_adjustment(run_id, attempt["id"], adjustment)
        except (SQLAlchemyError, ValueError):
            logger.warning("Could not record a provider adjustment for research run %s.", run_id)
        else:
            attempt["adjustments"].append(adjustment)


def render(history: list[dict]) -> str:
    return json.dumps({"attempts": history}, indent=2, ensure_ascii=False) + "\n"
