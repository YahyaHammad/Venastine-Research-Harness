"""config_schema.py -- the schema for `config.yaml`, and the only reader of it.

WHY THIS FILE EXISTS SEPARATELY FROM `config.py`.

`config.py` is imported by 30 production modules and ~60 test files, and
`core/config_loader.py` imported it too when this file was written. If the
shim had reached back into `core/config_loader` for the values, that would
have been a cycle -- and `config.py` was a LEAF module, importing `os` and
`dataclasses` and nothing else, which is the property that made it safe for
`security/` to depend on. So the reader lives here, one hop away, and this
module imports the stdlib, `ruamel.yaml` and `pydantic`, and one first-party
leaf: `config_moves`, which imports nothing but the stdlib itself and knows
what each old setting name became (ROADMAP_v4 §177).

The loader reads `config_schema` rather than `config` now, so the cycle is
gone from both ends -- which is exactly why this rule has to be stated
rather than left to the import graph to imply. Keep it: an import of
anything under `core/`, `security/` or `tools/` from here puts the cycle
back by a longer route, and there would be nothing in the graph to stop it.

Three rules about `config.yaml` are load-bearing rather than tidy. All three
are argued at length in CONFIG_ARCHITECTURE.md; this is the summary.

1. ONE PATH, RESOLVED FROM `__file__`, WITH NO ENVIRONMENT OVERRIDE.
   `config.yaml` ships inside the harness. There is no user tier, no project
   tier and no `AGENT_CONFIG_FILE`. That absence is the whole security
   argument: `settings.json` rejects `shell_approval_mode`,
   `ensemble_models`, `critic_model`, `embedder_model` and `fallback_model`
   BY NAME (R12, E2, G7, SQ7, FB2) because a project's `settings.json` beats
   the user's and arrives with a directory you cloned. A file with exactly one location, inside the
   harness, carries none of that risk -- and an override variable would hand
   it back. `AGENT_ENV_FILE` and `APP_DB_PATH` make such a variable look like
   the obvious next step here. It is not; those redirect STATE, and this is a
   shipped asset.

2. READ ONCE, AT IMPORT, WITH THE ENVIRONMENT FOLDED IN THERE.
   `security/posture.py` depends on `config` binding at import: that is what
   makes `os.environ[...] = ...` unable to move the security posture, while
   anything reading `os.environ` at CALL time would follow the mutation
   (UN1, and batch 37's asymmetry). `tools/builtin/shell.py` also validates
   the approval mode at ITS import, so the values must be final before any
   other module runs. Nothing re-reads the file in a live process; an edit
   takes effect at the next launch.

3. EVERY FIELD IS REQUIRED AND UNKNOWN KEYS ARE REFUSED.
   No field here has a default. A `config.yaml` missing a key is a startup
   error naming that key, which is the D24 defect made impossible rather than
   merely fixed: `fetch_url` was registered and documented as working while
   having no `ToolPermissions` field, so `getattr(..., False)` denied every
   call to it for as long as the tool existed. A default here would recreate
   exactly that -- a value nobody chose, silently in force.
"""

from __future__ import annotations

import dataclasses
import os
import re
from types import MappingProxyType
from typing import Annotated, Any, Literal, Optional, get_args

from pydantic import (
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    StrictBool,
    StrictInt,
    ValidationError,
    model_validator,
)
from ruamel.yaml import YAML
from ruamel.yaml.error import YAMLError

import config_moves

# ---------------------------------------------------------------------------
# ---- Where the file is ----------------------------------------------------
# ---------------------------------------------------------------------------

CONFIG_FILENAME = "config.yaml"
#: The harness root. This file lives at the root beside `config.py`, so the
#: root is its own directory -- resolved from `__file__` rather than from cwd
#: for `core/config_loader.HARNESS_ROOT`'s reason: the harness tier ships with
#: the harness, and every shipped asset in this project resolves this way.
HARNESS_ROOT = os.path.dirname(os.path.abspath(__file__))
CONFIG_PATH = os.path.join(HARNESS_ROOT, CONFIG_FILENAME)

#: What ships about models and websites (ROADMAP_v4 §177, CV7). Not a second
#: settings file: an update replaces it whole, nothing here writes it, and
#: what a person changes about a fact goes in `config.yaml`.
FACTS_FILENAME = "facts.yaml"
FACTS_PATH = os.path.join(HARNESS_ROOT, FACTS_FILENAME)


# ---------------------------------------------------------------------------
# ---- Scalar types ---------------------------------------------------------
# ---------------------------------------------------------------------------

def _number_only(value: Any) -> Any:
    """Reject a bool or a string where a number is wanted.

    `bool` is a subclass of `int` in Python and pydantic's lax `float` takes
    both `True` and `"9.5"`. `core/config_loader._type_ok` goes to the same
    trouble for `settings.json` and says why: a `True` sailing through as `1`
    is a value nobody wrote. Ints ARE accepted, so `8` is a legal way to
    write `8.0` in YAML.
    """
    if isinstance(value, bool):
        raise ValueError("expected a number, got a boolean")
    if isinstance(value, str):
        raise ValueError("expected a number, got a quoted string")
    return value


# THE THREE RANGE SHAPES, MIRRORED FROM THE SETTINGS VALIDATOR.
#
# `core/config_loader.py` already expresses exactly these three for
# `settings.json` -- `_UNIT`, `_POSITIVE_INT`, `_NON_NEGATIVE_INT` -- and the
# same values arriving from `config.yaml` had no range check at all, so
# `max_iterations: 0` and `compaction_trigger_fraction: 5.0` were accepted.
# Mirrored rather than imported, deliberately: importing from `core/` is the
# cycle this module exists to avoid. `security/protected_paths.py` carries the
# same kind of deliberate duplicate and says so about `_user_config_dir`.

#: A number in [0, 1]. Weights, ratios, fractions and authority scores.
Unit = Annotated[float, BeforeValidator(_number_only),
                 Field(ge=0.0, le=1.0, allow_inf_nan=False)]

#: The same, where the arithmetic divides by it.
UnitAboveZero = Annotated[float, BeforeValidator(_number_only),
                          Field(gt=0.0, le=1.0, allow_inf_nan=False)]

#: A count that must be at least one. A ceiling of zero is not a tighter
#: bound, it is a harness that cannot do the thing at all.
PositiveInt = Annotated[int, Field(strict=True, gt=0)]

#: A count where zero is a real answer -- no retries, no injected memories.
NonNegativeInt = Annotated[int, Field(strict=True, ge=0)]

#: A TCP port. `ssh_port` was a lax `int` until #213, so `true` became port
#: 1 and `99999` reached the SSH call before anything said no.
Port = Annotated[int, Field(strict=True, ge=1, le=65535)]

#: A path that must name something. An empty `db_path` was accepted until
#: #213 and opened SQLite's anonymous temporary database, so every thread
#: and memory vanished at exit without a word. `workspace_dir` is NOT one,
#: deliberately: see its field.
NonEmptyStr = Annotated[str, Field(min_length=1)]

#: A duration in seconds that must be positive.
PositiveNumber = Annotated[float, BeforeValidator(_number_only),
                           Field(gt=0.0, allow_inf_nan=False)]

#: A multiplier where zero is meaningful (`1 + tolerance`).
NonNegativeNumber = Annotated[float, BeforeValidator(_number_only),
                              Field(ge=0.0, allow_inf_nan=False)]

#: "always" / "tiered" / "contained" / "never" (§48 CE2 added the third).
#: A closed vocabulary rather than a plain string, so an unknown mode is a
#: startup failure and never a policy that quietly means something else --
#: one direction of a fallback asks about everything and the other about
#: nothing, and a typo cannot pick.
ShellApprovalMode = Literal["always", "tiered", "classified", "contained",
                            "never"]

#: ROADMAP_v3 §56 (JV7): which wire the decision model speaks, named and
#: never probed -- a probe is a network call at launch and a guess about a
#: security control.
ShellClassifierStyle = Literal["systemone", "openai_json"]

#: ROADMAP_v3 §56 (JV6, JV18): what a call outside a threshold does.
ShellClassifierOnFail = Literal["ask", "reject"]

#: ROADMAP_v3 §142 (LE2): what a file tool does with a path that is inside
#: the workspace as written and outside it once its links are followed.
#: Loosest first, which is the order `PRESET_ORDERS` reads.
LinkEscapeAnswer = Literal["ask", "refuse"]

#: ROADMAP_v3 §143 (HK2): what `write` and `edit` do with a file git runs on
#: this machine (security/git_hooks.py). Loosest first, for `PRESET_ORDERS`.
HookWriteAnswer = Literal["ask", "refuse"]


def _http_url_or_empty(value: Any) -> Any:
    """Empty, or an http(s) URL. A typo in the endpoint that decides
    whether a human is asked is a startup failure, not a classifier that
    silently errors on every call."""
    if isinstance(value, str) and value.strip() and not (
            value.startswith("https://") or value.startswith("http://")):
        raise ValueError("must be empty or start with https:// or http://")
    return value


#: `shell_classifier_url`: empty (not configured) or an http(s) base URL.
ClassifierUrl = Annotated[str, BeforeValidator(_http_url_or_empty)]


_GITHUB_REPO = re.compile(r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,38})/[A-Za-z0-9._-]{1,100}")


def _github_repo(value: Any) -> Any:
    """`owner/name`, the only shape the marketplace fetch builds URLs
    from. Anything else -- a URL, a path, a stray space -- would be pasted
    into an API path, so it is a startup failure instead."""
    if isinstance(value, str) and not _GITHUB_REPO.fullmatch(value):
        raise ValueError("must be a GitHub repository as owner/name")
    return value


#: `plugin_marketplace` (ROADMAP_v4 §166, PN11): a GitHub `owner/name`.
GitHubRepo = Annotated[str, BeforeValidator(_github_repo)]

#: `plugin_tool_isolation` (ROADMAP_v4 §166, PN24/PN25): where a plugin's
#: tools run -- a container of their own, or a process of their own.
PluginToolIsolation = Literal["container", "process"]

#: "rederive" / "chain". Validated here AND in
#: `config_loader.effective_compaction`, which checks the value a
#: `settings.json` or a `/compact --strength N` supplied against this list.
CompactionStrategy = Literal["rederive", "chain"]

#: Both, for the two places that check a word against the list rather than
#: this annotation. A `compaction_strategies` key held it until ROADMAP_v4
#: §177: a third word there would have been read as `rederive`.
COMPACTION_STRATEGIES = get_args(CompactionStrategy)

#: The states of a checklist item, in the order `todo_write`'s own schema
#: offers them. A `todo_statuses` key until ROADMAP_v4 §177, though the
#: code only ever knew these three.
TODO_STATUSES = ("pending", "in_progress", "completed")

#: What `compaction_trigger_tokens: auto` stands for where no model is in
#: scope, so there is no window to work a share out from.
FALLBACK_TRIGGER_TOKENS = 40000

#: `settings.json`'s `research.approval_mode` and `tui.todo_position` take
#: the same words; a test holds each pair together.
ResearchApprovalMode = Literal["none", "attended"]
TodoPosition = Literal["side", "top", "bottom"]

#: ROADMAP_v3 §110 (AD2): which file a research run's report.md is.
ReportStyle = Literal["synthesis", "draft-first"]

#: ROADMAP_v3 §141 (CP1): the base preset `preset:` records. `custom` is
#: deliberately not one -- see the presets section at the end of this file.
PresetName = Literal["default", "hardened", "permissive"]


class _Model(BaseModel):
    """Common posture: no unknown keys, no mutation after validation."""

    model_config = ConfigDict(extra="forbid", frozen=True)


# ---------------------------------------------------------------------------
# ---- The tools ------------------------------------------------------------
# ---------------------------------------------------------------------------
#
# ONE WORD FOR EACH TOOL (ROADMAP_v4 §177, CV4): `disabled`, `ask` or
# `allowed`. The harness still asks two questions about a tool -- may it run,
# and does it stop to ask -- so `config.py` publishes `ToolPermissions` and
# `ToolApprovals` as it always did, worked out from the word.
#
# The FIELD NAMES stay declared in Python while the words come from YAML, and
# the split is deliberate. `tools/registry.py` checks at import that every
# statically registered tool has a field in `ToolPermissions` and -- with the
# shell tools excepted -- in `ToolApprovals` (D24); with the names in YAML,
# omitting one would turn that build-time check into a runtime surprise in a
# data file. With the names here and the fields required, a `config.yaml`
# missing `shell` cannot start the harness at all.
#
# The exception is the four tools whose approval is governed solely by
# `shell_approval_mode`: `ask` there could only force `always` -- exactly what
# the mode already says -- so it is not a word they take, and they have no
# field in `ToolApprovals`. A test pins these four as the only ones, so a
# future omission cannot ride in on their precedent.
#
# Field ORDER matters: the two dataclasses are built from it, and
# `tests/test_docs_consistency.py` reads `vars(config.ToolPermissions())` to
# check README's approval table names every tool.

#: What a tool, or a place commands can run, may be set to. Loosest first,
#: which is the order `PRESET_ORDERS` reads.
AccessWord = Literal["allowed", "ask", "disabled"]
#: For the tools `shell_approval_mode` decides about.
ModeAskedWord = Literal["allowed", "disabled"]
#: For SSH, which has no unasked form.
AlwaysAskedWord = Literal["ask", "disabled"]


class ToolsModel(_Model):
    """Whether each registered tool may be called, and whether it asks.

    `disabled` is a global floor that no agent context or skill can widen
    (D14): `security/permissions.is_tool_allowed` reads it before any context
    or approval logic. `ask` is a one-way ratchet, since approval ORs across
    every layer, so an agent can add a prompt to an `allowed` tool and never
    take one from an `ask`.
    """

    web_search: AccessWord
    fetch_url: AccessWord
    get_time: AccessWord
    arxiv_search: AccessWord
    citations: AccessWord
    symbolic_math: AccessWord
    linear_algebra: AccessWord
    probability_stats: AccessWord
    discrete_math: AccessWord
    logic: AccessWord
    geometry: AccessWord
    read: AccessWord
    view_image: AccessWord
    write: AccessWord
    edit: AccessWord
    shell: ModeAskedWord
    shell_background: ModeAskedWord
    shell_monitor: ModeAskedWord
    shell_interactive: ModeAskedWord
    shell_input: AccessWord
    shell_sessions: AccessWord
    shell_output: AccessWord
    shell_kill: AccessWord
    load_skill: AccessWord
    spawn_subagent: AccessWord
    pin: AccessWord
    unpin: AccessWord
    remember: AccessWord
    forget: AccessWord
    read_project_doc: AccessWord
    write_project_doc: AccessWord
    ask_user: AccessWord
    todo_write: AccessWord
    read_source: AccessWord


#: Every tool with a permission, and every one with an approval of its own.
TOOL_NAMES = tuple(ToolsModel.model_fields)
APPROVABLE_TOOLS = tuple(name for name in TOOL_NAMES
                         if name not in config_moves.ASKED_BY_MODE)


# ---------------------------------------------------------------------------
# ---- The whole file -------------------------------------------------------
# ---------------------------------------------------------------------------
#
# Annotations preserve the RUNTIME TYPES consumers already rely on, which is
# why several are looser than they could be:
#
#   * the fact tables stay plain dicts in `effective_facts`, because
#     `source_scoring.py` subscripts a band with `band["floor"]`.
#   * `ensemble_models` is `list[Any] | None`, not a model list, because
#     `orchestrator._ensemble_roster` validates the entries itself and reports
#     the malformed one -- a schema that rejected them first would move that
#     error message and say less.
#   * `critic_model` / `embedder_model` / `fallback_model` stay plain dicts, because
#     `core/pipeline_models.resolve` treats them as dicts and the user-tier
#     store outranks them (SQ7).

class SimilarityBand(_Model):
    """An embedder's cosine band. A dict to its readers -- `source_scoring`
    subscripts `band["floor"]` -- so `effective_facts` hands one back."""

    floor: Unit
    ceiling: Unit

    @model_validator(mode="after")
    def _ordered(self) -> SimilarityBand:
        if self.floor > self.ceiling:
            raise ValueError(
                f"has floor {self.floor} above ceiling {self.ceiling}, which "
                f"no similarity can fall inside")
        return self


class EmbedPrefixes(_Model):
    """What an embedder wants in front of each kind of text."""

    query: str
    passage: str


class ModelFacts(_Model):
    """One entry of `models` (ROADMAP_v4 §177, CV8): what a person says about
    a model, on top of facts.yaml.

    LEFT OUT is not the same as null. A field that is not there leaves the
    shipped fact alone; null takes it away. `model_fields_set` tells the two
    apart, which is why every field has a default here and nowhere else.
    """

    context_window: Optional[PositiveInt] = None
    effort_levels: Optional[list[NonEmptyStr]] = None
    sampling_params: Optional[StrictBool] = None
    similarity: Optional[SimilarityBand] = None
    embed_prefixes: Optional[EmbedPrefixes] = None
    google_thinking_tokens: Optional[dict[NonEmptyStr, Optional[StrictInt]]] = None


#: The fields the `default` entry takes, and the one only it does.
DEFAULT_ENTRY_FIELDS = frozenset(config_moves.DEFAULT_FACTS.values())
DEFAULT_ONLY_FIELDS = DEFAULT_ENTRY_FIELDS - frozenset(
    config_moves.MODEL_FACTS.values())


class SiteFacts(_Model):
    """`sites` (ROADMAP_v4 §177, CV9). null takes a shipped entry away."""

    domains: dict[NonEmptyStr, Optional[Unit | NonEmptyStr]]
    classes: dict[NonEmptyStr, Optional[Unit]]
    venues: dict[NonEmptyStr, Optional[Unit]]


class GroundingWeights(_Model):
    """What each verdict on a claim is worth. `GROUNDING_STATUSES`' words."""

    grounded: Unit
    partial: Unit
    ungrounded: Unit


class TierThresholds(_Model):
    """The score each tier starts at."""

    HIGH: Unit
    MEDIUM: Unit
    LOW: Unit

    @model_validator(mode="after")
    def _descend(self) -> TierThresholds:
        """Out of order, a tier is unreachable and a published one stops
        matching the table that defines it."""
        if not self.HIGH > self.MEDIUM > self.LOW:
            raise ValueError(
                f"must descend, HIGH above MEDIUM above LOW: got "
                f"{self.HIGH}, {self.MEDIUM}, {self.LOW}")
        return self


class ShippedFacts(_Model):
    """facts.yaml, under the names its eleven tables have always had."""

    model_context_windows: dict[str, PositiveInt]
    model_effort_levels: dict[str, list[str]]
    default_effort_levels: list[str]
    google_thinking_budgets: dict[str, StrictInt]
    models_rejecting_sampling_params: frozenset[str]
    similarity_calibration: dict[str, dict[str, Unit]]
    default_similarity_calibration: dict[str, Unit]
    embedder_prefixes: dict[str, dict[str, str]]
    domain_authority_classes: dict[str, Unit]
    domain_authority_suffixes: dict[str, str]
    scholar_venue_credit: dict[str, Unit]


class HarnessConfig(_Model):
    """Every value in `config.yaml`, validated.

    Field order is the file's, which is `config_catalog.SETTINGS`': the
    groups `/config` shows, everyday settings first in each. A test holds
    the three together.
    """

    # -- Models ------------------------------------------------------------
    # ROADMAP_v4 §177 (CV12). A name in the provider store; which names exist
    # is the store's to say, at the first call.
    default_provider: NonEmptyStr
    default_model: str
    effort: Optional[str]
    max_output_tokens: PositiveInt
    critic_model: Optional[dict[str, Any]]
    embedder_model: Optional[dict[str, Any]]
    fallback_model: Optional[dict[str, Any]]
    ensemble_mode: StrictBool
    ensemble_models: Optional[list[Any]]
    # Batch 91. Zero is a real answer for both: no retry, and no wait.
    model_call_max_retries: NonNegativeInt
    model_call_retry_base_delay_s: NonNegativeNumber
    # ROADMAP_v3 §102 (MW2). Positive: zero would be "no time to answer",
    # and httpx reads None, the only way to say "never", as no limit.
    model_call_read_timeout_s: PositiveNumber
    default_context_window: PositiveInt
    # ROADMAP_v4 §177 (CV7, CV8): a person's own facts, on top of facts.yaml.
    models: dict[NonEmptyStr, ModelFacts]

    # -- Spending and limits -----------------------------------------------
    max_token_budget: Optional[PositiveInt]
    max_steps: PositiveInt
    # One window for all three meters (IO8) and one ceiling each, in
    # decimal megabytes, where 0 is off (IO9). Not authority keys: a
    # ceiling decides how much may be spent, which is the line
    # `ensemble_mode` sits on, not what may run.
    network_window_hours: PositiveNumber
    network_limit_tools_mb: NonNegativeNumber
    network_limit_provider_mb: NonNegativeNumber
    network_limit_mcp_mb: NonNegativeNumber

    # -- Research ----------------------------------------------------------
    report_style: ReportStyle
    research_revision_rounds: NonNegativeInt
    research_review: StrictBool
    research_approval_mode: ResearchApprovalMode
    research_unattended: StrictBool
    persist_source_text: StrictBool
    research_format_retries: NonNegativeInt
    research_claims_per_call: NonNegativeInt
    research_max_granted_calls: NonNegativeInt
    # ROADMAP_v3 §113 (WT5). 0 waits until the question is answered.
    wanted_sources_wait_s: NonNegativeInt
    # §113 (WT9). How many of the retry's fetches run at once.
    wanted_sources_retry_parallel: PositiveInt
    max_review_findings: NonNegativeInt
    max_review_refinements: NonNegativeInt
    plan_wider_queries: StrictBool
    read_whole_sources: StrictBool
    read_pages_together: StrictBool
    recheck_conclusions: StrictBool
    synthesis_outline: StrictBool
    completeness_lineage: StrictBool
    lineage_max_seeds: PositiveInt
    lineage_citers_per_seed: PositiveInt
    lineage_field_works: NonNegativeInt
    lineage_field_min_citers: PositiveInt
    lineage_group_min_share: Unit
    lineage_group_min_works: PositiveInt
    lineage_nearby_groups: NonNegativeInt
    # ROADMAP_v2 §45 (SQ6): what `confidence` in settings.json overrides. The
    # shipped values are confidence_scoring.py's own, held to it by a test.
    confidence_grounding_weight_factor: Unit
    confidence_critic_weight_factor: Unit
    confidence_assumption_flag_penalty: Unit
    confidence_non_factual_score_cap: Unit
    confidence_source_quality_floor: Unit
    confidence_authority_full_credit: UnitAboveZero
    confidence_grounding_weights: GroundingWeights
    confidence_tier_thresholds: TierThresholds

    # -- Sources and search ------------------------------------------------
    scholar_lookup: StrictBool
    scholar_mailto: str
    # ROADMAP_v3 §136 (RT2), the owner's choice: on, and a key turns it off.
    respect_robots_txt: StrictBool
    # The owner's amendment of PG6: what is HELD is extracted text, so these
    # bound the download, not the memory.
    fetch_max_html_mb: PositiveNumber
    fetch_max_pdf_mb: PositiveNumber
    # ROADMAP_v3 §107 (OA2), the owner's answers: one second, a key, and 0
    # turns it off. Not authority: it decides how fast pages are asked for,
    # not which.
    site_request_gap_s: NonNegativeNumber
    scholar_api_url: str
    scholar_timeout_s: PositiveNumber
    scholar_max_retries: NonNegativeInt
    scholar_retry_base_delay_s: NonNegativeNumber
    scholar_cache_ttl_s: NonNegativeInt
    scholar_venue_weight: Unit
    scholar_citation_weight: Unit
    scholar_author_weight: Unit
    scholar_h_saturation: PositiveInt
    scholar_min_cohort_size: PositiveInt
    scholar_min_citation_age_days: NonNegativeInt
    scholar_retracted_authority: Unit
    default_domain_authority: Unit
    authority_adjustment_cap: Unit
    source_window_chars: PositiveInt
    source_max_windows: PositiveInt
    source_claim_min_chars: NonNegativeInt
    source_top_k: PositiveInt
    # ROADMAP_v4 §177 (CV9).
    sites: SiteFacts

    # -- Protection --------------------------------------------------------
    # The BASE: the preset last applied, whose values the keys in
    # PRESET_LEAVES held when it was written. An AUTHORITY key, since
    # writing it writes every one of them (CP3).
    preset: PresetName
    shell_approval_mode: ShellApprovalMode
    # ROADMAP_v3 §123 (WD5). Whether the workspace's .git is the agent's to
    # write. Beside the backends because it is the same kind of fact: what
    # a command may reach, frozen at launch with the rest of the posture.
    allow_git_writes: StrictBool
    redact_tool_outputs: StrictBool
    approval_wait_s: PositiveInt
    # ROADMAP_v3 §142 (LE2, LE4). Both AUTHORITY keys: the first decides
    # whether a file tool may be asked about a path a link leads out of the
    # workspace at all, and the second how loudly a file prompt about any
    # path outside it says so. Frozen into the posture beside the rest.
    file_link_escape: LinkEscapeAnswer
    file_outside_warning: StrictBool
    # ROADMAP_v3 §143 (HK2). AUTHORITY: whether a write or an edit to a file
    # git runs on this machine asks, with a warning, or is refused.
    file_hook_write: HookWriteAnswer
    # ROADMAP_v3 §56 (JV8, JV11). The decision model the `classified` mode
    # asks. Every one is an authority key: the URL decides who answers,
    # the credential NAME decides which providers.json key is sent there,
    # and the four numbers decide whether a human is asked. Flat scalars,
    # the SSH backend's shape (SS36): one classifier, a fact about this
    # machine and not about any one command.
    shell_classifier_style: ShellClassifierStyle
    shell_classifier_url: ClassifierUrl
    shell_classifier_model: str
    shell_classifier_credential: str
    shell_classifier_timeout_s: PositiveNumber
    shell_classifier_on_fail: ShellClassifierOnFail
    shell_classifier_min_containedness: Unit
    shell_classifier_max_risk: Unit
    shell_classifier_max_modification: Unit
    shell_classifier_max_network: Unit
    read_only_commands: list[str]
    network_allowed_commands: list[str]

    # -- Tools -------------------------------------------------------------
    tools: ToolsModel
    # All three are authority keys (PN10, PN11, PN25): one decides whether
    # any third party's skills and agents reach a system prompt, one whose
    # repository /plugin install calls reviewed, and one whether a plugin's
    # code runs in a container or as a process on this computer.
    plugins_enabled: StrictBool
    plugin_marketplace: GitHubRepo
    plugin_tool_isolation: PluginToolIsolation

    # -- Shell and sandbox -------------------------------------------------
    # ROADMAP_v4 §177 (CV5). AUTHORITY keys, each: whether a command may leave
    # the container for this place, and whether it asks first.
    host_commands: AccessWord
    host_fallback: StrictBool
    # ROADMAP_v3 §49 slice 3 (SS35). `wsl_distro` below is not one of them:
    # it names WHICH distro.
    wsl_commands: AccessWord
    # ROADMAP_v3 §49 slice 4 (SS46). The agent says `backend: "ssh"` and
    # gets the active target; it never names one. The targets live in
    # `ssh_targets.py`.
    ssh_commands: AlwaysAskedWord
    sandbox_image: str
    shell_timeout_s: PositiveInt
    # ROADMAP_v4 §177 (CV6): one key until then, and two different risks.
    host_inherit_environment: StrictBool
    host_no_limits: StrictBool
    shell_memory_mb: PositiveInt
    host_cpu_s: PositiveInt
    sandbox_max_pids: PositiveInt
    shell_min_free_disk_mb: NonNegativeInt
    shell_max_disk_growth_mb: NonNegativeInt
    shell_max_file_mb: NonNegativeInt
    # ROADMAP_v3 §132 (CH1-CH5). The container's own flags. AUTHORITY keys,
    # unlike the limits above, and in the frozen posture: each decides what
    # a command can do inside the container that `contained` answers trust.
    sandbox_no_new_privileges: StrictBool
    sandbox_drop_capabilities: StrictBool
    sandbox_run_as_user: StrictBool
    sandbox_read_only_root: StrictBool
    # ROADMAP_v3 §140 (CD1, CD3-CD6). AUTHORITY keys and in the frozen posture
    # for the four above's reason: the capability drop decides what root in
    # the container can leave in the workspace, and the disk bounds decide
    # how much of this machine a command may use. Zero turns a bound off.
    sandbox_drop_mknod_setfcap: StrictBool
    # An AUTHORITY key and in the frozen posture too: it decides what of this
    # computer's own settings a command in the container can read.
    sandbox_pass_proxy: StrictBool
    shell_binary: str
    wsl_distro: str
    ssh_binary: str
    # ROADMAP_v3 §49 (SS12, SS13): background and monitor sessions. Resource
    # limits, like the four above -- NOT authority keys and not in the
    # frozen posture: none of them decides whether a command is asked about.
    shell_session_timeout_cap_s: PositiveInt
    shell_session_idle_timeout_s: PositiveInt
    shell_session_max_live: PositiveInt
    shell_session_max_consecutive_wakes: PositiveInt
    shell_session_output_head_chars: PositiveInt
    shell_session_output_tail_chars: PositiveInt

    # -- Files and workspace -----------------------------------------------
    # `output_dir` and `workspace_dir_explicit` are deliberately absent --
    # see DERIVED_VALUES below. `workspace_is_project` is NOT the second of
    # those: it is an ordinary key that FEEDS one (TECHNICAL_DEBT 28).
    # A bare `str`, not `NonEmptyStr` (#213, measured): an empty workspace
    # is refused BY NAME at `protected_paths.check_workspace`, which answers
    # both routes to it -- this key and an empty AGENT_WORKSPACE, which
    # folds in here. Refusing it here too would answer the variable's case
    # first and worse, as an error about config.yaml.
    # test_an_empty_variable_reaches_the_guard_as_an_empty_path pins it.
    workspace_dir: str
    workspace_is_project: StrictBool
    db_path: NonEmptyStr
    max_file_size_bytes: PositiveInt
    max_read_lines: PositiveInt
    max_read_chars: PositiveInt
    max_tool_output_chars: PositiveInt
    max_image_bytes: PositiveInt
    tool_compute_timeout_s: PositiveInt
    tool_compute_memory_mb: PositiveInt
    initializer_agent: str
    init_read_chars: PositiveInt
    init_max_steps: PositiveInt
    init_max_hub_chars: PositiveInt
    init_diff_shown_lines: PositiveInt

    # -- Conversations and memory ------------------------------------------
    # `auto` is the share of the model's window worked out in
    # core/compaction.py; a number is used as it is (CV12).
    compaction_trigger_tokens: Literal["auto"] | PositiveInt
    compaction_strength: PositiveInt
    max_injected_memories: NonNegativeInt
    # ROADMAP_v4 §165 (FM4). Off until what it does to a chat is measured.
    forget_memories: StrictBool
    compaction_trigger_fraction: Unit
    compaction_min_headroom_tokens: PositiveInt
    compaction_max_headroom_fraction: Unit
    compaction_warning_margin_tokens: NonNegativeInt
    compaction_keep_recent_tokens: NonNegativeInt
    compaction_keep_recent_turns: NonNegativeInt
    compaction_max_retries: NonNegativeInt
    compaction_target_ratios: dict[int, Unit]
    compaction_ratio_tolerance: NonNegativeNumber
    compaction_strategy: CompactionStrategy
    compaction_pipeline_backstop_tokens: NonNegativeInt
    pin_max_trigger_fraction: Unit
    summary_target_chars: PositiveInt
    max_injected_refs: NonNegativeInt
    max_todo_items: NonNegativeInt
    compactor_agent: str

    # -- Agents ------------------------------------------------------------
    # Names, not AgentDefs: the user and project tiers are discovered after
    # this file is read, so a name is checked when shift+tab is pressed.
    agent_cycle: list[NonEmptyStr]
    # Zero is a real answer here: `subagent_depth >= this` then refuses
    # every spawn, which is a harness with subagents turned off.
    subagent_max_depth: NonNegativeInt
    subagent_max_parallel: PositiveInt
    max_catalog_text_chars: PositiveInt

    # -- Connections -------------------------------------------------------
    mcp_max_event_bytes: PositiveInt
    shutdown_wait_s: PositiveNumber
    # A public client id; empty hides the sign-in.
    hf_oauth_client_id: str

    # -- Display -----------------------------------------------------------
    # ROADMAP_v4 §177 (CV12). A theme's name is checked where it is used,
    # which falls back: the schema cannot know tui/themes.py's list.
    theme: Optional[str]
    animations: StrictBool
    show_thinking: StrictBool
    todo_position: TodoPosition

    @model_validator(mode="after")
    def _check_cross_field_defaults(self) -> HarnessConfig:
        """Fail fast on a harness default that can never work.

        EVERY CHECK HERE IS AN INVARIANT BETWEEN TWO KEYS OF THIS FILE. A
        single field's shape belongs in its annotation; what belongs here is
        the pairs -- a value that is individually well-typed and impossible
        beside its neighbour. Each one was verified to be ACCEPTED before
        this validator grew, and each failed somewhere later and further
        from the edit that caused it.

        The four that are about a key the CONSUMER SUBSCRIBES DIRECTLY are
        the sharpest, because the annotation could not express them: the
        type says `dict[str, Unit]` while `scholar.py` and
        `source_scoring.py` index particular keys out of it, so a table that
        merely has the right value type still raises `KeyError` in the
        middle of a research run, after the model calls are paid for.

        Runtime customisation is unaffected: `/effort` and
        `/compact --strength` go through `effort_for()` /
        `effective_compaction()`, not the schema, so per-model and
        per-invocation levels keep working.
        """
        if self.compaction_strength not in self.compaction_target_ratios:
            raise ValueError(
                f"compaction_strength {self.compaction_strength!r} must be "
                f"one of {sorted(self.compaction_target_ratios)} "
                f"(keys of compaction_target_ratios)")
        facts = effective_facts(self)
        levels = facts["default_effort_levels"]
        if self.effort is not None and self.effort not in levels:
            raise ValueError(
                f"effort {self.effort!r} must be null or one of {levels} "
                f"(the levels for a model nothing else is known about; "
                f"models.default.effort_levels changes them)")
        self._check_model_entries()

        # -- keys the consumers index directly ----------------------------
        for key in ("unknown", "repository"):
            if key not in facts["scholar_venue_credit"]:
                raise ValueError(
                    f"sites.venues must not take {key!r} away: "
                    f"core/reasoning/scholar.py subscripts it for a work "
                    f"whose location type is unrecognised, and a missing "
                    f"entry is a KeyError mid research run")
        if "restricted_registry" not in facts["domain_authority_classes"]:
            raise ValueError(
                "sites.classes must not take 'restricted_registry' away: "
                "core/reasoning/source_scoring.py subscripts it for a "
                "second-level government or academic host")
        unknown = sorted({name for name
                          in facts["domain_authority_suffixes"].values()
                          if name not in facts["domain_authority_classes"]})
        if unknown:
            raise ValueError(
                f"sites.domains uses classes that nothing defines: "
                f"{unknown}. Use one of "
                f"{sorted(facts['domain_authority_classes'])}, or give the "
                f"new one a score under sites.classes")
        return self

    def _check_model_entries(self) -> None:
        """Which fields the `default` entry takes, and which only it does.

        A field in the wrong place would be read by nothing, which is the
        one thing a setting here must never be.
        """
        for model, entry in self.models.items():
            given = entry.model_fields_set
            if model == config_moves.DEFAULT_MODEL_ENTRY:
                stray = sorted(given - DEFAULT_ENTRY_FIELDS)
                if stray:
                    more = (" default_context_window sets the window of a "
                            "model nothing knows."
                            if "context_window" in stray else "")
                    raise ValueError(
                        f"models.default does not take {stray}: it is for a "
                        f"model nothing matches, and takes "
                        f"{sorted(DEFAULT_ENTRY_FIELDS)}.{more}")
                gone = sorted(name for name in given - DEFAULT_ONLY_FIELDS
                              if getattr(entry, name) is None)
                if gone:
                    raise ValueError(
                        f"models.default.{gone[0]} cannot be null: there is "
                        f"nothing behind it to fall back to")
                continue
            stray = sorted(given & DEFAULT_ONLY_FIELDS)
            if stray:
                raise ValueError(
                    f"models.{model} does not take {stray}: it is one table "
                    f"for every model, under models.default")


# ---------------------------------------------------------------------------
# ---- The shipped facts, with a person's on top ----------------------------
# ---------------------------------------------------------------------------

_facts: Optional[ShippedFacts] = None


def shipped_facts() -> ShippedFacts:
    """facts.yaml, read once and validated."""
    global _facts
    if _facts is None:
        try:
            _facts = ShippedFacts(**read_document(FACTS_PATH))
        except (TypeError, ValidationError) as exc:
            raise ValueError(
                f"{FACTS_FILENAME} at {FACTS_PATH} is not valid, so the "
                f"harness's package is incomplete or was edited: {exc}. What "
                f"you want to change about a model or a website goes in "
                f"{CONFIG_FILENAME}, under models and sites.") from None
    return _facts


def _overlay(shipped: dict, mine: dict) -> dict:
    """*shipped* with *mine* on top; an entry of None takes one away."""
    merged = {**shipped, **mine}
    return {key: value for key, value in merged.items() if value is not None}


def fact_origin(model: str, field: str) -> str:
    """Where a fact about *model* comes from, for a report that names it."""
    entries = current().models
    for name in (model, config_moves.DEFAULT_MODEL_ENTRY):
        entry = entries.get(name)
        if entry is not None and getattr(entry, field, None) is not None:
            return f"models.{name}.{field} in config.yaml"
    return FACTS_FILENAME


def effective_facts(cfg: HarnessConfig) -> dict:
    """The eleven tables of facts as this configuration has them, under the
    names their readers use (ROADMAP_v4 §177, CV7 to CV10).

    The one place a person's entries meet the shipped ones. Plain dicts and
    lists, because the readers subscript them.
    """
    facts = shipped_facts()
    fields: dict = {name: {} for name in ModelFacts.model_fields}
    for model, entry in cfg.models.items():
        if model == config_moves.DEFAULT_MODEL_ENTRY:
            continue
        for name in entry.model_fields_set:
            value = getattr(entry, name)
            if isinstance(value, BaseModel):
                value = value.model_dump()
            fields[name][model] = value
    refuses = {model: True for model
               in facts.models_rejecting_sampling_params}
    refuses = _overlay(refuses, {
        model: None if accepts in (True, None) else True
        for model, accepts in fields["sampling_params"].items()})
    default = cfg.models.get(config_moves.DEFAULT_MODEL_ENTRY) or ModelFacts()
    band = default.similarity
    return {
        "model_context_windows": _overlay(facts.model_context_windows,
                                          fields["context_window"]),
        "model_effort_levels": _overlay(facts.model_effort_levels,
                                        fields["effort_levels"]),
        "models_rejecting_sampling_params": frozenset(refuses),
        "similarity_calibration": _overlay(facts.similarity_calibration,
                                           fields["similarity"]),
        "embedder_prefixes": _overlay(facts.embedder_prefixes,
                                      fields["embed_prefixes"]),
        "default_effort_levels": list(
            facts.default_effort_levels if default.effort_levels is None
            else default.effort_levels),
        "default_similarity_calibration": (
            dict(facts.default_similarity_calibration) if band is None
            else band.model_dump()),
        "google_thinking_budgets": _overlay(
            facts.google_thinking_budgets,
            default.google_thinking_tokens or {}),
        "domain_authority_suffixes": _overlay(
            facts.domain_authority_suffixes,
            {host: value for host, value in cfg.sites.domains.items()
             if not isinstance(value, float)}),
        "domain_authority_classes": _overlay(
            facts.domain_authority_classes, cfg.sites.classes),
        "scholar_venue_credit": _overlay(facts.scholar_venue_credit,
                                         cfg.sites.venues),
    }


def site_scores(cfg: HarnessConfig) -> dict:
    """The `sites.domains` entries that are a score and not a class. They are
    what `source_scoring.domain_overrides` has always held, and settings.json
    still outranks them, host by host."""
    return {host.lower().lstrip("."): float(value)
            for host, value in cfg.sites.domains.items()
            if isinstance(value, float)}


# ---------------------------------------------------------------------------
# ---- Environment overrides ------------------------------------------------
# ---------------------------------------------------------------------------
#
# `config.yaml` holds the static default; the variable wins when it is set.
# Applied BEFORE validation, once, inside `load()` -- never at call time, for
# the reason rule 2 in this module's docstring gives.
#
# A declared table rather than five hand-written expressions so the set is
# enumerable: `HARNESS_ENV_VARS` below is what documentation and any future
# config surface can list without going stale.

#: {UPPER_CASE setting name: environment variable}. String-valued only; the
#: variable's value is used verbatim, with no parsing, exactly as
#: `os.environ.get(var, default)` did.
ENV_OVERRIDES = {
    "DEFAULT_MODEL": "AGENT_MODEL",
    "DB_PATH": "APP_DB_PATH",
    "WORKSPACE_DIR": "AGENT_WORKSPACE",
    "SHELL_BINARY": "AGENT_SHELL",
    "SANDBOX_IMAGE": "AGENT_SANDBOX_IMAGE",
}

#: Every variable this module reads, including the two that only reach a
#: derived value. `AGENT_WORKSPACE` appears in both.
HARNESS_ENV_VARS = tuple(sorted(
    set(ENV_OVERRIDES.values()) | {"AGENT_OUTPUT_DIR", "AGENT_WORKSPACE"}))

#: The two values with NO `config.yaml` key, because neither is a static
#: default and inventing one would change behaviour. Named here so the
#: round-trip check in `tests/` can tell "absent on purpose" from "forgotten".
#: `workspace_is_project` is NOT the key for the second of these -- it is one
#: of the two inputs `derived_values` reads to compute it, and the other is
#: an environment variable no key can stand in for.
DERIVED_VALUES = ("OUTPUT_DIR", "WORKSPACE_DIR_EXPLICIT")

#: `setting name -> the constant config.py publishes it as`, for the settings
#: whose constant is not simply their name in capitals. ROADMAP_v4 §177
#: renamed settings and NOT constants (CV3): about 700 places read the
#: constants, and so do the settings a research run records, which is what
#: lets `--compare-runs` set a run from before beside one from after.
CONSTANTS = MappingProxyType({
    **{new: old.upper() for old, new in config_moves.RENAMED.items()},
    "shell_memory_mb": "SANDBOX_MEMORY_MB",
})


def constant_names(setting: str) -> tuple:
    """Every constant a top-level setting publishes: a word that stands for
    a pair of switches has one for each of them."""
    pair = config_moves.PAIRED.get(setting)
    if pair:
        return tuple(name.upper() for name in pair if name)
    return (constant_name(setting),)


def constant_name(setting: str) -> str:
    """The name `config` publishes a top-level setting's value under."""
    return CONSTANTS.get(setting, setting.upper())


#: Keys that need a human at the keyboard. No UNATTENDED surface may write
#: them -- not a settings file, not an environment variable, not a tool
#: call -- and `/config` writes one only behind a confirmation naming what
#: the key permits (batch 84; `config_edit.AUTHORITY_EFFECT` is that
#: sentence, per key, and a test holds the two lists against each other).
#: The keys in `config_edit.WARNED_KEYS` show that sentence as a warning and
#: are written without the question.
#: Four are the frozen security posture
#: (`security/posture.Posture`); three are the Authority rosters that name a
#: provider the harness will call (E2, SQ7); one is the global tool floor.
#:
#: `ensemble_mode` is deliberately NOT here. It is a MODE, persistable in
#: `settings.json` today, and the worst it can do is spend more of a provider
#: the user already chose -- the line `core/config_loader.py` draws between
#: authority and cost.
HARNESS_AUTHORITY_KEYS = frozenset({
    # ROADMAP_v3 §141 (CP3): one write sets every key in PRESET_LEAVES.
    "preset",
    "shell_approval_mode",
    # ROADMAP_v3 §56 (JV8): the decision model's endpoint, model, key name,
    # wait, failure action and thresholds. Each decides whether, or by
    # whom, a shell command is let through unasked.
    "shell_classifier_style",
    "shell_classifier_url",
    "shell_classifier_model",
    "shell_classifier_credential",
    "shell_classifier_timeout_s",
    "shell_classifier_on_fail",
    "shell_classifier_min_containedness",
    "shell_classifier_max_risk",
    "shell_classifier_max_modification",
    "shell_classifier_max_network",
    # ROADMAP_v4 §166 (PN10, PN11, PN25): whether plugins load at all,
    # which repository's marketplace /plugin install reads, and whether a
    # plugin's code runs in a container or as a process on this computer.
    "plugins_enabled",
    "plugin_marketplace",
    "plugin_tool_isolation",
    "host_commands",
    "host_fallback",
    "host_inherit_environment",
    "host_no_limits",
    "wsl_commands",
    "ssh_commands",
    "allow_git_writes",
    # ROADMAP_v3 §132 (CH5): the container's own flags.
    "sandbox_no_new_privileges",
    "sandbox_drop_capabilities",
    "sandbox_run_as_user",
    "sandbox_read_only_root",
    # ROADMAP_v3 §140 (CD6): a capability drop and three disk bounds.
    "sandbox_drop_mknod_setfcap",
    "shell_min_free_disk_mb",
    "shell_max_disk_growth_mb",
    "shell_max_file_mb",
    # The host's proxy settings, for a networked command under Podman.
    "sandbox_pass_proxy",
    "redact_tool_outputs",
    # ROADMAP_v3 §142 (LE2, LE4): a file-tool path that leaves the workspace
    # through a link, and the warning on a prompt about any outside path.
    "file_link_escape",
    "file_outside_warning",
    # ROADMAP_v3 §143 (HK2): a write or an edit to a file git runs.
    "file_hook_write",
    "ensemble_models",
    "critic_model",
    "embedder_model",
    # ROADMAP_v4 §180 (FB2): who else may be sent a conversation.
    "fallback_model",
    "tools",
    # ROADMAP_v4 §177 (CV21): the first lets a command run unasked, the
    # second gives one the network, and /config can write both.
    "read_only_commands",
    "network_allowed_commands",
})


# ---------------------------------------------------------------------------
# ---- Reading the file -----------------------------------------------------
# ---------------------------------------------------------------------------

def _reader() -> YAML:
    """The import-path reader.

    `typ="safe"` rather than `typ="rt"`: the round-trip parser exists to
    preserve comments across a WRITE, and nothing writes this file yet. Safe
    mode also refuses `!!python/...` tags outright, which matters for a file
    that decides the tool permissions. Both modes raise `DuplicateKeyError` on
    a repeated key, so a second `shell_approval_mode` is an error rather than
    a silent last-one-wins.

    A future config editor wants `YAML(typ="rt")` instead, on its own write
    path -- that is the reason `ruamel.yaml` is the dependency here rather
    than the `pyyaml` that `core/config_loader.py` uses for frontmatter.
    """
    return YAML(typ="safe")


def parse(text: str) -> Any:
    """*text* through the import path's own reader."""
    return _reader().load(text)


def _describe(path: Optional[str]) -> str:
    """How to name the file being complained about.

    `config.yaml` for the live document, the caller's path for a candidate.
    Hardcoding `CONFIG_FILENAME` made every message about a candidate misname
    the file and, worse, offer the live document's remedy -- telling someone
    whose draft has a typo that "the package is incomplete" and to "restore
    the file from git".
    """
    if path is None or os.path.abspath(path) == CONFIG_PATH:
        return CONFIG_FILENAME
    return os.path.basename(path)


def read_document(path: Optional[str] = None) -> dict:
    """The raw mapping, parsed and nothing else. No validation, no env."""
    target = path or CONFIG_PATH
    name = _describe(path)
    try:
        with open(target, encoding="utf-8") as handle:
            data = _reader().load(handle)
    except FileNotFoundError:
        if path is None:
            raise ValueError(
                f"{CONFIG_FILENAME} is missing at {target}. It ships with the "
                f"harness beside config.py and holds every tunable value, so "
                f"nothing can start without it. If this is an installed copy, "
                f"the package is incomplete; if it is a checkout, restore the "
                f"file from git.") from None
        raise ValueError(f"{name} does not exist at {target}.") from None
    except UnicodeDecodeError as exc:
        # A ValueError but NOT an OSError, so the clause below never saw it
        # and the message named neither the file nor the remedy. The way to
        # arrive here on Windows is Notepad's "ANSI" or "UTF-16" save option.
        raise ValueError(
            f"{name} at {target} is not valid UTF-8 ({exc}). Save it as "
            f"UTF-8 without a byte-order mark; an editor offering \"ANSI\" "
            f"or \"UTF-16\" will produce this.") from None
    except (OSError, YAMLError) as exc:
        raise ValueError(f"{name} at {target} could not be "
                         f"read: {exc}") from exc
    if not isinstance(data, dict):
        raise ValueError(
            f"{name} at {target} is not a mapping of settings "
            f"(parsed as {type(data).__name__}).")
    return data


def validate(data: dict, source: Optional[str] = None,
             overridden: Optional[dict] = None) -> HarnessConfig:
    """Validate a raw mapping, reporting every problem at once.

    Raises `ValueError` naming the file and each offending key. A missing key
    and an unknown key are both errors -- see rule 3 in the module docstring.

    `overridden` is `{key: environment variable}` for the keys the
    environment set (#213). A problem with one of those names the variable,
    because the file holds a good value and someone reading only the file
    would find nothing wrong with it -- `APP_DB_PATH=` is the case that made
    it reachable, now that `db_path` must not be empty.
    """
    where = source or CONFIG_PATH
    name = _describe(source)
    try:
        return HarnessConfig(**data)
    except TypeError as exc:
        # `HarnessConfig(**data)` raises before pydantic is entered when a
        # key is not a string, so `except ValidationError` never saw it and
        # the one input class that most needs the file-and-key message got a
        # bare `TypeError: keywords must be strings`. The way to arrive here
        # is de-indenting a nested block: `1: 0.4` at column 0 under
        # `compaction_target_ratios` parses to a mapping with an int key,
        # which passes `read_document`'s mapping guard.
        bad = sorted(repr(key) for key in data if not isinstance(key, str))
        raise ValueError(
            f"{name} at {where} has {'keys' if len(bad) != 1 else 'a key'} "
            f"that {'are' if len(bad) != 1 else 'is'} not a setting name: "
            f"{', '.join(bad) or exc}. A nested block de-indented to column "
            f"0 does this -- check the indentation around them.") from None
    except ValidationError as exc:
        lines = []
        for err in exc.errors():
            key = ".".join(str(part) for part in err["loc"]) or "<root>"
            variable = (overridden or {}).get(key)
            origin = f" (set by {variable})" if variable else ""
            lines.append(f"  {key}{origin}: {err['msg']}")
        raise ValueError(
            f"{name} at {where} is not valid "
            f"({len(lines)} problem(s)):\n" + "\n".join(lines)) from None


def _overlay_env(data: dict) -> dict:
    """Fold the environment into the raw document, BEFORE validation.

    Before validation rather than after, and that ordering is the whole
    reason this is a separate function. An override applied afterwards would
    live only in the namespace `config.py` publishes, so
    `config_schema.current()` and `config.<NAME>` would disagree about any
    key that has a variable -- silently, and only for whoever adds the sixth
    override to a key `core/config_loader.py` happens to read. Folded in
    here there is ONE model, with the environment already in it, and an
    override goes through the same type check the file's value does.

    Returns a copy with the overrides folded in, leaving the input untouched,
    so a caller validating a candidate file does not have its document
    rewritten underneath it.
    """
    merged = dict(data)
    for name, variable in ENV_OVERRIDES.items():
        override = os.environ.get(variable)
        if override is not None:
            merged[name.lower()] = override
    return merged


def active_env_overrides() -> dict:
    """`{key: variable}` for each key the environment sets right now --
    what `validate` names beside a problem with one of them, and the public
    read-only view for `/doctor` (ROADMAP_v3 §109, LC1)."""
    return {name.lower(): variable
            for name, variable in ENV_OVERRIDES.items()
            if os.environ.get(variable) is not None}


def derived_values(cfg: HarnessConfig) -> dict:
    """The two `{UPPER_CASE_NAME: value}` entries with no `config.yaml` key.

    Separate from the model because neither is a static default: one is a
    composed path and the other is a question the environment answers and
    YAML cannot ask. `DERIVED_VALUES` names them so a completeness check can
    tell "absent on purpose" from "forgotten".

    TAKES `cfg` SINCE BATCH 111, because one of the two is no longer a
    question about the environment ALONE -- see `WORKSPACE_DIR_EXPLICIT`
    below. There is exactly one caller and it already holds the config, so
    this costs nothing; what it buys is that the file gets a say in a value
    that decides where the work is.
    """
    return {
        # AGENT_OUTPUT_DIR, else `<AGENT_WORKSPACE or ".">/output`. ONE
        # expression with no branch, carried over verbatim. Its "." was not
        # WORKSPACE_DIR's default until ROADMAP_v3 §123 moved that from
        # "./workspace", so an unset variable meant `./output` BESIDE the
        # workspace then and means `./output` inside it now.
        # There is deliberately no `output_dir` key -- one would have to be
        # ignored whenever AGENT_WORKSPACE is named, which is the branch this
        # form exists to avoid.
        "OUTPUT_DIR": os.environ.get(
            "AGENT_OUTPUT_DIR",
            os.path.join(os.environ.get("AGENT_WORKSPACE", "."), "output")),
        # WAS THE WORKSPACE NAMED AS THE PROJECT? `main()` uses this to
        # decide whether the resolved workspace is also the PROJECT PATH.
        # TWO ROUTES, AND EACH EXISTS FOR A REASON THE OTHER CANNOT SERVE
        # (TECHNICAL_DEBT 28, batch 111):
        #
        #   * `AGENT_WORKSPACE`, by its PRESENCE and never its value. A value
        #     test here would move the project one level down for everyone
        #     who set nothing whenever `workspace_dir` names a subfolder of
        #     the launch directory -- the shipped `./workspace` until
        #     ROADMAP_v3 §123, and anyone's own choice of one since. YAML
        #     cannot ask whether a variable was named, which is why this
        #     half is not a key.
        #   * `workspace_is_project`, which IS a key, for the reader who has
        #     no variable to set. Before it, someone who wrote their project
        #     into `workspace_dir` got the workspace they asked for and a
        #     project of `os.getcwd()` -- and launched from the install tree,
        #     a refusal telling them to set a variable they believed they had
        #     just set. Shipped `false`, so no existing install moves.
        #
        # OR, not "the file wins" or "the variable wins": both say the same
        # thing about the same directory, so there is no precedence question
        # to answer, and answering one would mean a user who did both getting
        # less than a user who did either.
        "WORKSPACE_DIR_EXPLICIT": (cfg.workspace_is_project
                                   or "AGENT_WORKSPACE" in os.environ),
    }


def as_module_namespace(cfg: HarnessConfig) -> dict:
    """`{UPPER_CASE_NAME: value}` for `config.py` to publish as globals.

    Under the names the code reads, which are not always the settings' (CV3
    of ROADMAP_v4 §177, and `CONSTANTS` above). Excludes `tools`, which
    `config.py` turns into the two dataclasses. Includes the two derived
    values, the facts with a person's own on top, and the pairs that one
    word stands for. The environment is already in `cfg` -- see
    `_overlay_env`.
    """
    values = {}
    for name in HarnessConfig.model_fields:
        if name in _PUBLISHED_OTHERWISE:
            continue
        value = getattr(cfg, name)
        values[constant_name(name)] = (value.model_dump()
                                       if isinstance(value, BaseModel)
                                       else value)
    for name, (switch, unasked) in config_moves.PAIRED.items():
        word = getattr(cfg, name)
        values[switch.upper()] = word != "disabled"
        if unasked:
            values[unasked.upper()] = word == "allowed"
    values.update({name.upper(): value
                   for name, value in effective_facts(cfg).items()})
    trigger = cfg.compaction_trigger_tokens
    values["COMPACTION_TRIGGER_TOKENS"] = trigger_tokens(cfg)
    values["COMPACTION_TRIGGER_SET"] = trigger != "auto"
    values["COMPACTION_STRATEGIES"] = COMPACTION_STRATEGIES
    values["TODO_STATUSES"] = TODO_STATUSES
    values.update(derived_values(cfg))
    return values


#: The settings `as_module_namespace` publishes as something else than one
#: constant of their own.
_PUBLISHED_OTHERWISE = frozenset({"tools", "models", "sites",
                                  "compaction_trigger_tokens",
                                  *config_moves.PAIRED})


def trigger_tokens(cfg: HarnessConfig) -> int:
    """`compaction_trigger_tokens` as a number, `auto` included."""
    trigger = cfg.compaction_trigger_tokens
    return FALLBACK_TRIGGER_TOKENS if trigger == "auto" else trigger


def tool_table(tools: ToolsModel, question: str) -> dict:
    """`{tool: bool}` for one of the two questions a tool's word answers:
    `"permission"`, may it run at all, or `"approval"`, does it ask.

    A disabled tool asks what it shipped asking. Nothing reads that answer
    while it is disabled; `/doctor` prints the table.
    """
    if question == "permission":
        return {name: getattr(tools, name) != "disabled"
                for name in TOOL_NAMES}
    words = {name: getattr(tools, name) for name in APPROVABLE_TOOLS}
    return {name: (SHIPPED_TOOL_APPROVALS[name] if word == "disabled"
                   else word == "ask")
            for name, word in words.items()}


def _make_dataclass(name: str, values: dict) -> type:
    """Rebuild `ToolPermissions` / `ToolApprovals` as real dataclasses.

    A real dataclass rather than the pydantic model itself, because the whole
    codebase depends on the shape: `security/permissions.py` calls
    `config.ToolPermissions()` with no arguments, tests mutate an instance's
    fields and then swap the module attribute for a factory returning it, and
    `tests/test_docs_consistency.py` enumerates `vars(instance)`. A frozen
    pydantic model satisfies none of those.
    """
    fields = [(field, bool, dataclasses.field(default=value))
              for field, value in values.items()]
    # The binding below (`ToolPermissions` / `ToolApprovals` globals plus the
    # idempotent factories) is only half of what makes these PICKLABLE: pickle
    # looks the class up by (`__module__`, `__qualname__`), so the module must
    # also be right. `make_dataclass` sets `__module__` from the calling frame
    # only on 3.12+ (via its `module=` kwarg, which the 3.11 floor cannot
    # take); on 3.11 the class is built through `types.new_class`, and
    # `type.__new__` backfills a missing `__module__` from the frame doing
    # the calling -- inside `types.py`, so pickle looked for
    # `types.ToolPermissions` and failed. Assigned explicitly, which works on
    # every version. The original `@dataclass class ToolPermissions` in
    # config.py pickled fine, so this was a silent shape regression that
    # nothing would notice until one of these crossed a process boundary.
    cls = dataclasses.make_dataclass(name, fields)
    cls.__module__ = __name__
    return cls


_cached: Optional[HarnessConfig] = None
#: What `config_moves` made of the live document at the last read.
_moved: Optional[config_moves.Moved] = None
#: The rebuilt dataclasses, built once. Bound at module level so `pickle` can
#: resolve `config_schema.ToolPermissions` by name, and so the two factories
#: are idempotent -- a second call used to hand back a fresh class whose
#: instances compared unequal to the harness's own, because dataclass
#: `__eq__` requires `other.__class__ is self.__class__`.
ToolPermissions: Optional[type] = None
ToolApprovals: Optional[type] = None


def load(path: Optional[str] = None, force: bool = False) -> HarnessConfig:
    """Read, validate and cache `config.yaml`.

    Called by `config.py` at import, WITH `force=True` -- see the long note
    at that call. Importing `config` is what "bind the configuration now"
    means, so that module decides when the file is read; a cache that
    outlived a re-import of `config` would hand a fresh `config` the previous
    environment's values, which is a technique the suite actually uses.

    `core/config_loader.py` calls this with no arguments to read the shipped
    defaults it used to reach through `getattr(config, "<NAME>")`. The cache
    means that costs nothing and, more importantly, means the loader and the
    `config` module always see the same document.

    `path` JUDGES A CANDIDATE FILE ON ITS OWN, with no environment overlay
    and without touching the cache. That is the seam a restart-required
    config editor uses, and the overlay is left out for the reason the seam
    exists: the file is what the next launch will read, and the environment
    it will read it under is not knowable now. With the overlay in, a
    candidate missing `db_path` was ACCEPTED whenever `APP_DB_PATH` happened
    to be set in the editing shell, and then REFUSED at the startup it was
    supposed to be certifying. `force` applies to the live document only, so
    combining it with `path` asks for two different things at once and is
    refused rather than silently dropped.
    """
    global _cached, _moved
    if path is not None:
        if force:
            raise TypeError(
                "load(path=..., force=True) asks for two different things: "
                "`path` judges a candidate file and never touches the cache, "
                "`force` re-reads the live document into it. Pass one.")
        return validate(under_new_names(read_document(path)).document,
                        source=path)
    if _cached is None or force:
        raw = read_document(None)
        moved = under_new_names(raw)
        try:
            _cached = validate(_overlay_env(moved.document),
                               overridden=active_env_overrides(),
                               source=CONFIG_PATH)
        except ValueError as exc:
            if not config_moves.is_old_layout(raw):
                raise
            # A whole file from before ROADMAP_v4 §177, copied over the new
            # one. An install's launcher merges it before this runs
            # (`config_update`); a checkout has nothing that would.
            raise ValueError(
                f"{exc}\nThis {CONFIG_FILENAME} is from before the settings "
                f"were renamed, and lacks the ones added since. Put the "
                f"shipped file back (git checkout {CONFIG_FILENAME}) and set "
                f"your values again with /config.") from None
        _moved = moved
    return _cached


def under_new_names(document: dict) -> config_moves.Moved:
    """*document* with every old setting name read as the new one (ROADMAP_v4
    §177, CV24). The file itself is not touched."""
    return config_moves.upgrade(
        document, shipped_facts().model_dump(mode="json"))


def moved_names() -> config_moves.Moved:
    """What the live file still had under old names when this process read
    it, for the launch to say."""
    current()
    return _moved if _moved is not None else config_moves.Moved({})


def validate_text(text: str, beside: str) -> HarnessConfig:
    """Validate candidate YAML *text* through `load(path=...)` with no env overlay.

    Writes a temporary file beside *beside* (falling back to the system temp
    directory when that directory is read-only, e.g. a root-owned global npm
    prefix) so the bytes the next launch would read are validated as a file.
    """
    import tempfile

    directory = os.path.dirname(beside) or None
    try:
        handle, path = tempfile.mkstemp(prefix="config.",
                                        suffix=".proposed.yaml", dir=directory)
    except OSError:
        handle, path = tempfile.mkstemp(prefix="config.",
                                        suffix=".proposed.yaml")
    try:
        with open(handle, "w", encoding="utf-8", newline="") as stream:
            stream.write(text)
        return load(path=path)
    finally:
        try:
            os.unlink(path)
        except OSError:
            pass


def stage(text: str) -> HarnessConfig:
    """Validate and cache the document *text* as the one this process runs
    on, before it is written. `main.py`'s `--preset` is the only caller: the
    file it is about to write decides whether the launch is refused, and a
    refused launch writes nothing. Raises ValueError and caches nothing."""
    global _cached
    data = under_new_names(parse(text)).document
    _cached = validate(_overlay_env(data), overridden=active_env_overrides(),
                       source=CONFIG_PATH)
    return _cached


def current() -> HarnessConfig:
    """The validated document this process is running on."""
    return load()


def tool_permissions_dataclass() -> type:
    """The `ToolPermissions` class, built once and bound to this module.

    Idempotent, and that matters rather than being tidy: dataclass `__eq__`
    compares `other.__class__ is self.__class__`, so a second class built
    from the same values produced instances that compared UNEQUAL to the
    harness's own, and `isinstance` against the live class was False.
    """
    global ToolPermissions
    if ToolPermissions is None:
        ToolPermissions = _make_dataclass(
            "ToolPermissions", tool_table(current().tools, "permission"))
    return ToolPermissions


def tool_approvals_dataclass() -> type:
    """The `ToolApprovals` class, built once. See the sibling above."""
    global ToolApprovals
    if ToolApprovals is None:
        ToolApprovals = _make_dataclass(
            "ToolApprovals", tool_table(current().tools, "approval"))
    return ToolApprovals


# ---------------------------------------------------------------------------
# ---- Presets (ROADMAP_v3 §141, CP1-CP10) ----------------------------------
# ---------------------------------------------------------------------------
#
# THREE FIXED STATES OF THE SECURITY AND TOOL KEYS, AND `custom`, WHICH IS
# NOT A FOURTH STATE BUT A DIFFERENCE FROM ONE OF THEM (CP1).
#
# A preset is a complete value for every name in `PRESET_LEAVES` and for
# nothing else. `--preset NAME` and `/config preset NAME` WRITE those values
# into config.yaml together with `preset: NAME` -- write-through, the owner's
# choice (CP3) -- so the file always says what runs and no value is held
# anywhere else. `preset:` records the BASE, the preset last applied. A
# launch runs under that base while every preset key still holds the base's
# value, and under `custom (from <base>)` once any does not: an edit to one,
# by hand or with /config, detaches without anything recording that it did,
# because the comparison IS the record (CP4).
#
# WHY A BASE AND NOT A `custom` LABEL. A release that adds a key to a preset
# has to reach the people who chose that preset, and only the base says who
# they are: `config_update` fills a NEW preset key with the base preset's
# value, so a hardened install is hardened about the new knob after its next
# update, and a custom install that started from hardened is too.
#
# WHY HERE. These are values of this file's keys, and `config_update` has to
# read them at merge time without importing anything this module does not
# already import; the drift guard in `tests/test_config_presets.py` holds
# them against `HARNESS_AUTHORITY_KEYS` two screens up.

#: The values `preset:` takes. `custom` is deliberately not one: it is what
#: the file is when it differs from its base, and a label that could say
#: `custom` while the values said `hardened` would be a second answer to one
#: question.
PRESET_NAMES = ("default", "hardened", "permissive")
#: The key that records the base.
PRESET_KEY = "preset"
#: The state's name when the file differs from its base.
CUSTOM = "custom"

#: The top-level keys a preset sets (CP2): the frozen posture's own keys,
#: `shell_approval_mode` among them. Where a command may run and what it may
#: do there -- never WHO is asked (the classifier) or WHERE research content
#: is sent (the rosters), which `OUTSIDE_PRESETS` names with its reasons.
PRESET_SCALARS = (
    "shell_approval_mode",
    "host_commands",
    "host_fallback",
    "host_inherit_environment",
    "host_no_limits",
    "wsl_commands",
    "ssh_commands",
    "allow_git_writes",
    "sandbox_no_new_privileges",
    "sandbox_drop_capabilities",
    "sandbox_run_as_user",
    "sandbox_read_only_root",
    "sandbox_drop_mknod_setfcap",
    "shell_min_free_disk_mb",
    "shell_max_disk_growth_mb",
    "shell_max_file_mb",
    "sandbox_pass_proxy",
    "redact_tool_outputs",
    # ROADMAP_v3 §142 (LE5).
    "file_link_escape",
    "file_outside_warning",
    # ROADMAP_v3 §143 (HK2).
    "file_hook_write",
)

#: The tools a preset sets (CP2): every one that ships disabled, which are
#: the ones that read, write or run something on this machine. The approval
#: of `write` and `edit` was a second entry for each until ROADMAP_v4 §177;
#: one word holds both now, and a disabled tool has no approval to set.
PRESET_TOOL_LEAVES = (
    "tools.read",
    "tools.view_image",
    "tools.write",
    "tools.edit",
    "tools.shell",
    "tools.shell_background",
    "tools.shell_monitor",
    "tools.shell_interactive",
    "tools.shell_input",
)

#: Every name a preset sets, in the address space `/config` uses.
PRESET_LEAVES = PRESET_SCALARS + PRESET_TOOL_LEAVES

#: Authority keys no preset touches, each with the reason (CP2). The drift
#: guard fails on an authority key that is in neither this nor
#: `PRESET_SCALARS`, so a new one has to be placed before it can ship.
OUTSIDE_PRESETS = {
    "shell_classifier_style": "who decides under `classified`, not whether "
                              "anything is asked; a preset that reset it "
                              "would erase a configured model",
    "shell_classifier_url": "as shell_classifier_style",
    "shell_classifier_model": "as shell_classifier_style",
    "shell_classifier_credential": "as shell_classifier_style",
    "shell_classifier_timeout_s": "as shell_classifier_style",
    "shell_classifier_on_fail": "as shell_classifier_style",
    "shell_classifier_min_containedness": "as shell_classifier_style",
    "shell_classifier_max_risk": "as shell_classifier_style",
    "shell_classifier_max_modification": "as shell_classifier_style",
    "shell_classifier_max_network": "as shell_classifier_style",
    "ensemble_models": "names the providers research content is sent to: "
                       "a choice of provider, not of protection",
    "critic_model": "as ensemble_models",
    "embedder_model": "as ensemble_models",
    "fallback_model": "as ensemble_models",
    "tools": "a table; its entries that ship disabled are "
             "PRESET_TOOL_LEAVES, and the rest ship on and stay",
    "read_only_commands": "which commands count as only looking: a list you "
                          "build up, which a preset would throw away",
    "network_allowed_commands": "as read_only_commands: which commands get "
                                "the network when they ask for it",
    "preset": "the base itself",
    # ROADMAP_v4 §166 (PN10, PN11, PN25): plugin posture stays independent of
    # shell/file presets so `permissive` never drops container isolation and
    # `hardened` never erases the user's configured marketplace or plugins.
    "plugins_enabled": "whether installed plugins load at all; a preset "
                       "governs shell and file-tool posture, not plugins",
    "plugin_marketplace": "which GitHub repository /plugin install fetches "
                          "from: a choice of source, not of shell posture",
    "plugin_tool_isolation": "where a plugin's tools run (container by "
                             "default); kept out of presets so permissive "
                             "never drops plugin container isolation",
}

#: The shipped answer for every built-in tool (ROADMAP_v3 §109, LC1). Pinned
#: against `config.yaml` as shipped by `tests/test_doctor.py`, so `/doctor`
#: can compare "now against as shipped" honestly in both checkouts and
#: installed copies even after `config.yaml` has been edited in place.
_SHIPPED_DISABLED_TOOLS = frozenset({
    "read",
    "view_image",
    "write",
    "edit",
    "shell",
    "shell_background",
    "shell_monitor",
    "shell_interactive",
    "shell_input",
})
_SHIPPED_APPROVED_TOOLS = frozenset({
    "spawn_subagent",
    "remember",
    "forget",
    "write_project_doc",
})
SHIPPED_TOOL_PERMISSIONS = MappingProxyType({
    name: name not in _SHIPPED_DISABLED_TOOLS
    for name in TOOL_NAMES
})
SHIPPED_TOOL_APPROVALS = MappingProxyType({
    name: name in _SHIPPED_APPROVED_TOOLS
    for name in APPROVABLE_TOOLS
})

#: The shipped values, which ARE the default preset: a test holds every one
#: against config.yaml as it ships.
_DEFAULT_PRESET = {
    "shell_approval_mode": "tiered",
    "host_commands": "disabled",
    "host_fallback": False,
    "host_inherit_environment": False,
    "host_no_limits": False,
    "wsl_commands": "disabled",
    "ssh_commands": "disabled",
    "allow_git_writes": False,
    "sandbox_no_new_privileges": True,
    "sandbox_drop_capabilities": False,
    "sandbox_run_as_user": False,
    "sandbox_read_only_root": False,
    "sandbox_drop_mknod_setfcap": True,
    "shell_min_free_disk_mb": 1024,
    "shell_max_disk_growth_mb": 0,
    "shell_max_file_mb": 0,
    "sandbox_pass_proxy": False,
    "redact_tool_outputs": True,
    "file_link_escape": "ask",
    "file_outside_warning": False,
    "file_hook_write": "ask",
    "tools.read": "disabled",
    "tools.view_image": "disabled",
    "tools.write": "disabled",
    "tools.edit": "disabled",
    "tools.shell": "disabled",
    "tools.shell_background": "disabled",
    "tools.shell_monitor": "disabled",
    "tools.shell_interactive": "disabled",
    "tools.shell_input": "disabled",
}

PRESETS = MappingProxyType({
    "default": MappingProxyType(dict(_DEFAULT_PRESET)),
    # CP5, the owner's list: every protection that ships off because it was
    # measured to break an ordinary workflow, on; every shell command asks.
    # The tools stay disabled, as they ship, so turning one on is a choice
    # between `ask` and `allowed` that the person makes then.
    "hardened": MappingProxyType({
        **_DEFAULT_PRESET,
        "shell_approval_mode": "always",
        "sandbox_drop_capabilities": True,
        "sandbox_run_as_user": True,
        "sandbox_read_only_root": True,
        "shell_max_disk_growth_mb": 4096,
        "shell_max_file_mb": 1024,
        # ROADMAP_v3 §142 (LE5), the owner's choice: a path a link leads out
        # of the workspace is refused, and every file prompt about a path
        # outside it carries the warning.
        "file_link_escape": "refuse",
        "file_outside_warning": True,
        # ROADMAP_v3 §143 (HK2), the owner's choice: a write or an edit to
        # a file git runs on this machine is refused.
        "file_hook_write": "refuse",
    }),
    # CP6, the owner's list: the tools a casual user turns on anyway, a
    # contained command unasked, and a writable .git. The host fallback and
    # its auto-approve stay off -- the one thing the request named -- and so
    # do WSL and SSH, which are not sandboxes at all.
    "permissive": MappingProxyType({
        **_DEFAULT_PRESET,
        "shell_approval_mode": "contained",
        "allow_git_writes": True,
        "tools.read": "allowed",
        "tools.view_image": "allowed",
        "tools.write": "allowed",
        "tools.edit": "allowed",
        "tools.shell": "allowed",
        "tools.shell_background": "allowed",
        "tools.shell_monitor": "allowed",
        "tools.shell_interactive": "allowed",
        "tools.shell_input": "allowed",
    }),
})

#: Which way each preset key tightens (CP10), read by the drift guard and by
#: nothing that decides anything at run time.
#:   "on"     true is the stricter value
#:   "off"    false is the stricter value
#:   "cap"    0 is off; a smaller positive number is stricter
#:   "floor"  0 is off; a larger number is stricter
#:   "mode"   SHELL_MODE_STRICTNESS, loosest first
#:   "order"  PRESET_ORDERS[key], loosest first (ROADMAP_v3 §142)
PRESET_DIRECTION = MappingProxyType({
    "shell_approval_mode": "mode",
    "host_commands": "order",
    "host_fallback": "off",
    "host_inherit_environment": "off",
    "host_no_limits": "off",
    "wsl_commands": "order",
    "ssh_commands": "order",
    "allow_git_writes": "off",
    "sandbox_no_new_privileges": "on",
    "sandbox_drop_capabilities": "on",
    "sandbox_run_as_user": "on",
    "sandbox_read_only_root": "on",
    "sandbox_drop_mknod_setfcap": "on",
    "shell_min_free_disk_mb": "floor",
    "shell_max_disk_growth_mb": "cap",
    "shell_max_file_mb": "cap",
    "sandbox_pass_proxy": "off",
    "redact_tool_outputs": "on",
    "file_link_escape": "order",
    "file_outside_warning": "on",
    "file_hook_write": "order",
    "tools.read": "order",
    "tools.view_image": "order",
    "tools.write": "order",
    "tools.edit": "order",
    "tools.shell": "order",
    "tools.shell_background": "order",
    "tools.shell_monitor": "order",
    "tools.shell_interactive": "order",
    "tools.shell_input": "order",
})

#: `shell_approval_mode`'s values, loosest first. `classified` is tiered
#: with a model allowed to say yes, so it sits below tiered; `contained`
#: lets every confined command through, so below that.
SHELL_MODE_STRICTNESS = ("never", "contained", "classified", "tiered",
                         "always")

#: The values of each "order" key, loosest first: the schema's own Literal,
#: whose order says so (ROADMAP_v3 §142, LE5).
PRESET_ORDERS = MappingProxyType({
    "file_link_escape": get_args(LinkEscapeAnswer),
    "file_hook_write": get_args(HookWriteAnswer),
    "host_commands": get_args(AccessWord),
    "wsl_commands": get_args(AccessWord),
    "ssh_commands": get_args(AlwaysAskedWord),
    **{name: get_args(ModeAskedWord
                      if name.partition(".")[2] in config_moves.ASKED_BY_MODE
                      else AccessWord)
       for name in PRESET_TOOL_LEAVES},
})

#: Preset keys whose shipped value is the loose one and that hardened
#: nevertheless leaves there, each with its reason. EMPTY: hardened turns on
#: every protection that ships off. A key added here is a decision the drift
#: guard makes someone write down.
HARDENED_LEAVES_LOOSE: dict = {}


#: The settings that hold entries a person sets one at a time, and how many
#: parts the name of one has: `tools.read`, `sites.domains.example.org`,
#: `models.gpt-4.1.context_window`. A website and a model name both contain
#: dots, so a name cannot simply be split at each (ROADMAP_v4 §177, CV19).
ENTRY_TABLES = ("tools", "compaction_target_ratios",
                "confidence_grounding_weights", "confidence_tier_thresholds",
                "models", "sites")
#: The ones whose entries a person adds and removes.
OPEN_TABLES = ("models", "sites")


def address(name: str) -> tuple:
    """The path to *name* in the document: `("sites", "domains",
    "example.org")`. Raises ValueError for a name that is not one."""
    root, dot, rest = name.partition(".")
    if not dot:
        return (root,)
    if root not in ENTRY_TABLES or not rest:
        raise ValueError(f"{name} is not a setting.")
    if root == "sites":
        part, dot, entry = rest.partition(".")
        if part not in SiteFacts.model_fields:
            raise ValueError(
                f"{name} is not a setting: sites has "
                f"{', '.join(SiteFacts.model_fields)}.")
        return (root, part, entry) if entry else (root, part)
    if root == "models":
        model, dot, field = rest.rpartition(".")
        if dot and model and field in ModelFacts.model_fields:
            return (root, model, field)
        return (root, rest)
    if root == "compaction_target_ratios":
        return (root, int(rest) if rest.isdigit() else rest)
    return (root, rest)


def leaf_value(source: Any, name: str) -> Any:
    """One preset name's value in a validated config or a raw document.

    Both shapes, because the launch asks about the model it bound and
    `config_update` about a document it has not validated yet.
    """
    if "." in name:
        table, leaf = name.split(".", 1)
        holder = (source.get(table) if isinstance(source, dict)
                  else getattr(source, table, None))
        if isinstance(holder, dict):
            return holder.get(leaf)
        return getattr(holder, leaf, None)
    if isinstance(source, dict):
        return source.get(name)
    return getattr(source, name, None)


@dataclasses.dataclass(frozen=True)
class PresetState:
    """Which preset a config is, worked out from its values (CP4)."""

    base: str
    #: The preset names whose value differs from the base's, in
    #: `PRESET_LEAVES` order. Empty means the config IS its base.
    differs: tuple = ()

    @property
    def name(self) -> str:
        return CUSTOM if self.differs else self.base

    def describe(self) -> str:
        """`hardened`, or `custom (from hardened: 2 keys differ -- ...)`."""
        if not self.differs:
            return self.base
        count = len(self.differs)
        shown = ", ".join(self.differs[:4])
        more = f", and {count - 4} more" if count > 4 else ""
        noun = "key differs" if count == 1 else "keys differ"
        return (f"{CUSTOM} (from {self.base}: {count} {noun} -- "
                f"{shown}{more})")


def preset_state(source: Any) -> PresetState:
    """The state of a validated config or a raw document.

    A label this version does not know reads as `default`, so a document
    from before presets existed is `default` or `custom (from default)` --
    which is what it was.
    """
    base = leaf_value(source, PRESET_KEY)
    if base not in PRESETS:
        base = "default"
    values = PRESETS[base]
    differs = tuple(name for name in PRESET_LEAVES
                    if leaf_value(source, name) != values[name])
    return PresetState(base=base, differs=differs)


def rebuild_tool_tables() -> tuple:
    """Build `ToolPermissions` and `ToolApprovals` again from the document
    this process now holds. `main.py`'s `--preset` is the only caller: the
    one moment in a launch when config.yaml changes under a process that has
    already bound it, before anything has read a permission (CP9)."""
    global ToolPermissions, ToolApprovals
    ToolPermissions = None
    ToolApprovals = None
    return tool_permissions_dataclass(), tool_approvals_dataclass()
