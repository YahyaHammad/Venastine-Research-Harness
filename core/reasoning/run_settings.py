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
from core import config_loader, model_profiles, model_windows, pipeline_models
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
    entry = {"provider": provider, "model": model, "effort": effort,
             "context_window_override": model_windows.window_for(provider, model)}
    # ROADMAP_v4 §169 (MP5). Written only when the model has a profile, for
    # §168's reason: a key on every run would set every run from this build
    # apart from every run before it, though nothing about them differs.
    profile = model_profiles.profile_for(provider, model)
    if profile:
        entry["profile"] = profile
    return entry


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
            resume_point, max_rounds: int, json_retries: int) -> dict:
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
            "allow_host_fallback": security.allow_insecure_fallback,
            "auto_approve_host_fallback": security.auto_approve_fallback,
            "allow_wsl": security.allow_wsl_backend,
            "allow_ssh": security.allow_ssh_backend,
            "allow_git_writes": security.allow_git_writes,
            "file_link_escape": security.file_link_escape,
            "file_outside_warning": security.file_outside_warning,
            "file_hook_write": security.file_hook_write,
            "outside_text_check": security.outside_text_check,
            "redact_tool_outputs": security.redact_tool_outputs and not security.redact_off_env,
            "container_hardening": asdict(security.container_hardening),
        },
        "mcp_tools": registry.mcp_approvals(),
        "artifacts": {"report_style": config.REPORT_STYLE,
                      "persist_source_text": config.PERSIST_SOURCE_TEXT},
    }
    # ROADMAP_v4 §168. Recorded ONLY when on: run_variance compares the
    # top-level keys of two runs' settings and refuses any that differ, so
    # a key written on every run would make every run from this build
    # incomparable with every run before it, the ones that cannot have had
    # the pass among them.
    if config.FALSIFICATION_PASS:
        settings["passes"] = {"falsification": True,
                              "falsification_search": config.FALSIFICATION_SEARCH}
    return {
        "id": str(uuid4()),
        "kind": "start" if resume_point is None else "resume",
        "started_at": datetime.now(UTC).isoformat(),
        "after_stage": None if resume_point is None else resume_point.stage,
        "embedding_origin_digest": origin_digest(embedding_origin(scorer.provider_name))
        if scorer is not None else None,
        "settings": _public(settings),
        "adjustments": [],
    }


def enter_attempt(run_id, attempt: dict):
    """Bind an attempt to its passes and to work they start with a copied context."""
    previous = _ATTEMPT.get()
    _ATTEMPT.set((run_id, attempt, Lock()))
    return previous


def leave_attempt(previous) -> None:
    _ATTEMPT.set(previous)


def record_adjustment(provider, model, setting, requested, applied, reason) -> None:
    current = _ATTEMPT.get()
    if current is None:
        return
    run_id, attempt, lock = current
    adjustment = _public({"provider": provider, "model": model, "setting": setting,
                          "requested": requested, "applied": applied, "reason": reason})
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
