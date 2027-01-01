"""
core/config_loader.py

ROADMAP_v2 §14. Discovers and parses agent/skill `.md` files across the
three tiers (D8) -- harness (`agents/builtin/`, `skills/builtin/` shipped
with the repo), project (`.venastine/`, only if trusted per D17), user
(`~/.config/venastine/`) -- merges `settings.json` across tiers, and
exposes the skill catalog (frontmatter only, never bodies) for system
prompt injection.

Progressive disclosure: the model sees name+description of every
discovered skill in its system prompt and must call the `load_skill`
tool to view a body. Bodies never enter context unrequested.

Tier precedence: a harness-tier name can never be shadowed -- a
project/user file colliding with a builtin is rejected with a warning
(D18). Project vs user collisions resolve USER-wins (D29): the user tier is
what you authored; the project tier is what arrived with a directory
you cloned.

`initialize(project_path)` is called once at startup (main.py) and caches
everything; getters return the cached state. Tests call initialize() with
their own tmp dirs and reset() afterwards.
"""

import json
import logging
import os
import re
from dataclasses import dataclass, replace
from typing import Optional

import yaml

import config_schema
from core import workspace_trust
from json_store import read_regular_text

logger = logging.getLogger(__name__)

# The repo root (this file lives in <root>/core/). The harness tier is
# shipped with the harness itself, so it resolves from here, not from cwd.
HARNESS_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

NUMBER_TYPES = (int, float)

# §45 (SQ6): the closed vocabulary `confidence.grounding_weights`
# keys against. Re-exported from base.py rather than re-typed, the
# way payload_validation does -- a second hand-written copy of a
# vocabulary is a second thing to keep in step.
from core.reasoning.base import GROUNDING_STATUSES  # noqa: E402

_FRONTMATTER_DELIM = re.compile(r"^---\s*$", re.MULTILINE)

_KNOWN_SETTINGS = {
    "default_provider": str,
    "default_model": str,
    # Batch 25 (#139). The effort level every path runs at unless something
    # more specific speaks: CLI flag > this key > config.DEFAULT_EFFORT,
    # with tui.effort still winning INSIDE the TUI (it predates this key
    # and changing its meaning would surprise existing configs).
    #
    # Deliberately NOT an R12 by-name rejection, and the reason is worth
    # stating so nobody "completes" the pattern: R12 rejects keys that are
    # AUTHORITY. This one is cost -- the worst a cloned repo's settings.json
    # can do here is make runs think harder and spend more tokens, which is
    # compaction-settings territory, not granted-tools territory.
    "effort": str,
    # Batch 27 (#4). The optional per-run SPEND ceiling, in billed
    # input+output tokens. None/absent -- the default -- means UNCAPPED:
    # hard spend limits are the provider's dashboard's job, and a harness
    # cap that misreads as a context limit is the exact defect #4 records.
    # Cost knob, not authority, so effort's merge rule applies (normal
    # tiers; deliberately NOT an R12 by-name rejection).
    "max_token_budget": (int, type(None)),
    "ensemble_mode": bool,
    "ensemble_n": int,
    "compaction": dict,
    "tui": dict,
    "research": dict,
    # ROADMAP_v2 §45 (SQ6). TOP-LEVEL, not nested under `research`:
    # _NESTED_SETTINGS supports exactly one level and both the validator
    # and the cross-tier merge iterate it, so `research.confidence` would
    # need the merge deepened -- the code path review finding F2 broke
    # once. These are cost/quality knobs, not authority, so effort's merge
    # rule applies: normal tiers, deliberately NOT an R12 by-name
    # rejection. The keys that ARE authority -- critic_model,
    # embedder_model and fallback_model -- are rejected above.
    "confidence": dict,
    "source_scoring": dict,
}
# ROADMAP_v2 §25 (R12). The authorization MODE is persistable and the
# grant LIST deliberately is not.
#
# The asymmetry is the design. A persisted mode can only ever ADD prompts,
# so the worst a hostile settings.json can do is make your runs more
# annoying. A persisted grant list could only ever REMOVE them -- standing
# authorization for named tools, carried by any repo you clone, and
# settings.json is the one config file where project tier beats user tier.
#
# `granted_tools` is therefore rejected BY NAME rather than left to the
# unknown-key branch, because "unknown key" reads as an oversight to be
# fixed by adding support for it. See _validate_settings.
_KNOWN_RESEARCH = {
    "approval_mode": str,   # "none" (default) or "attended"
    # §20/D9. A MODE, so R12's rule permits persisting it: the worst a
    # hostile settings.json can do here is make a run stop and ask you
    # about corrections it wants to make, which is more friction and never
    # more authority. --no-review escapes it for one run.
    "subagent_review": bool,
    # ROADMAP_v3 §113. The one persisted mode that REMOVES prompts, and R12
    # still holds: every prompt it removes is answered with its declining
    # default -- a gated tool hidden, a review finding not applied, a source
    # gone without -- so the worst a hostile settings.json can do is make a
    # run ask nothing and change nothing. --attended outranks it for one run.
    "unattended": bool,
}
RESEARCH_APPROVAL_MODES = ("none", "attended")
_KNOWN_COMPACTION = {
    "strength": int,
    "keep_recent_tokens": int,
    # ROADMAP_v2 §21 (M1). This was `buffer_tokens` while §21 was specified
    # as "headroom before the model's context window". It is not headroom:
    # the trigger is a WORKING-SET TARGET -- a window-derived threshold
    # sits at a size a working thread never reaches, while ~40k keeps turns
    # cheap and their tool steps intact. Renamed rather than redefined -- a
    # key that keeps its name and changes its meaning is worse than one
    # that moves, and these keys have been inert since §14 so nothing
    # depends on the old spelling.
    "trigger_tokens": int,
    "warning_margin_tokens": int,
    # §21 M5 / M2 / retry bound.
    "keep_recent_turns": int,
    "strategy": str,
    "max_retries": int,
}
# ROADMAP_v2 §16. TUI preferences live here rather than in a dotfile of
# their own because unknown settings keys RAISE (§14 amendment 1) -- a
# preference the loader doesn't know about is a startup error, not a
# silently ignored line. That is the tradeoff the loud-rejection rule
# buys: adding a preference is a schema change, on purpose.
_KNOWN_TUI = {
    "theme": str,        # one of tui/themes.py's registered names
    "animations": bool,  # master switch for the raven + transitions
    "effort": str,       # persisted reasoning-effort level (§16)
    "todo_position": str,  # §23 slice 2: one of TODO_POSITIONS below
    # §38 (O6): render a turn's reasoning inline, or collapse it to an
    # animated one-line indicator. Defaults to True in tui/app.py rather
    # than to a config.yaml key, following `animations` above -- config.yaml
    # holds no TUI values.
    "show_thinking": bool,
}

# §23 slice 2. Validated AT LOAD and raising, following
# research.approval_mode rather than tui.theme.
#
# tui.theme validates at use and falls back, for a stated reason: the loader
# cannot know the valid names without importing tui/themes.py, and a stale
# theme name should not stop the app from starting. Neither applies here --
# the vocabulary is three words that live in this file, and a position the
# renderer does not understand would silently put the panel somewhere the
# user did not ask for. tui.effort had neither check and that was a shipped
# bug (§16), which is the third precedent and the one that decided it.
TODO_POSITIONS = ("top", "bottom", "side")

# Settings whose value is a nested object. Both the validator and the
# cross-tier merge below iterate this rather than naming keys twice --
# `compaction` was the only member until §16 added `tui`, and hardcoding
# it in two places is what made the shallow-merge defect
# (review finding F2) possible in the first place.
_KNOWN_CONFIDENCE = {
    "grounding_weight_factor": float,
    "critic_weight_factor": float,
    "assumption_flag_penalty": float,
    # Retired by ROADMAP_v3 §90 and still KNOWN, as `ensemble_n` is (E4):
    # unknown keys raise, so dropping it would stop every settings.json
    # that sets it from loading. effective_confidence warns instead.
    "disagreement_penalty_factor": float,
    "non_factual_score_cap": float,
    "source_quality_floor": float,
    "authority_full_credit": float,
    "grounding_weights": dict,
    "tier_thresholds": dict,
}

_KNOWN_SOURCE_SCORING = {
    "similarity_floor": float,
    "similarity_ceiling": float,
    "authority_adjustment_cap": float,
    "window_chars": int,
    "max_windows": int,
    "claim_min_chars": int,
    "top_k": int,
    "domain_overrides": dict,
    "venue_weight": float,
    "citation_weight": float,
    "author_weight": float,
    "h_saturation": int,
    "min_cohort_size": int,
    "min_citation_age_days": int,
}

_NESTED_SETTINGS = {
    "compaction": _KNOWN_COMPACTION,
    "tui": _KNOWN_TUI,
    "research": _KNOWN_RESEARCH,
    "confidence": _KNOWN_CONFIDENCE,
    "source_scoring": _KNOWN_SOURCE_SCORING,
}


@dataclass
class SkillDef:
    name: str
    description: str
    # ROADMAP_v2 §19 (K2): the tools this skill's methodology DEPENDS on,
    # not tools it grants. It cannot grant any -- ToolContext.allowed_tools
    # is a whitelist that narrows, and D14 forbids widening -- so this is
    # checked at activation and reported, never applied. See SkillManager.
    additional_tools: list
    body: str
    tier: str
    path: str
    # §19 (K4): folder path from the tier root, posix separators, "" for a
    # skill sitting directly in skills/. Metadata, not identity -- the name
    # stays global, so load_skill, /skill and D18's collision rule are
    # untouched by where a file lives. Used to GROUP the catalog, which is
    # the point: progressive disclosure puts every skill's name and
    # description in every system prompt, and a flat list of forty is
    # exactly what that design exists to avoid.
    category: str = ""


@dataclass
class AgentDef:
    name: str
    description: str
    model: Optional[str]
    provider: Optional[str]
    allowed_tools: Optional[list]
    approval_overrides: dict
    use_project_context: bool
    use_memory: bool
    max_steps: Optional[int]
    body: str
    tier: str
    path: str
    # ROADMAP_v2 §32 (A3), #69. Whether spawn_subagent can actually
    # FEED this agent -- i.e. whether a task string, as the first
    # message of a fresh thread, is the input its body expects.
    #
    # None means UNDECLARED, and what that means depends on who wrote
    # the file. For the harness tier it is a build error, caught by
    # assert_spawnable_declared below: our own omission is a bug, and
    # R13's rule applies -- omission has to be a detectable mistake
    # rather than an inherited answer. For the user and project tiers
    # it reads as False, because a third party's silence must get the
    # SAFE answer: an agent written for /agent and advertised as
    # spawnable does not fail, it under-performs, and the parent has
    # no way to tell (which is #69's actual complaint).
    #
    # IT IS A PERMISSION SINCE A16 (ROADMAP_v3 section 62), and this
    # comment said the opposite for as long as it was true. Consulted by
    # prompts.system_prompts.agent_catalog_text AND by
    # agents.subagent_tool.refusal_reason, which refuses a spawn of
    # anything whose value is not True.
    #
    # WHY IT CHANGED. "Advertisement only" meant `spawn_subagent` would
    # spawn any agent the loader had discovered, by name -- including one
    # the asymmetry above had deliberately left off the catalog. So the
    # measured consequence of a stranger's silence was INVISIBLE rather
    # than unreachable: a project-tier agent omitting the field was absent
    # from the prompt a user might read and callable by any text that named
    # it. For the careless author the default was safe; for the adversarial
    # one it was the quieter option, which inverts the ranking the SAFE
    # answer above is reaching for. Its own sibling `spawn_targets` had
    # already chosen refusal for the same class of problem.
    #
    # C6 still caps a child's tools and the depth limit still applies;
    # those were never what this field was about. D24's rule
    # ("advertising an uncallable tool is not harmless: the model keeps
    # choosing it") still applies to the catalog's entries -- and now its
    # mirror applies too: a catalog that hides a REACHABLE agent is the
    # same defect read the other way.
    spawnable: Optional[bool] = None
    # WHICH agents this one may spawn. `spawnable` above is the other
    # half of the same question -- that one is about being spawned, this
    # one about spawning -- and they are separate fields because an agent
    # can be either, both or neither.
    #
    # None means NO OPINION: every spawnable agent, which is what every
    # definition written before this field got and therefore what it has
    # to keep meaning. A list restricts, and only ever restricts: it
    # composes by intersection on ToolContext exactly as allowed_tools
    # does, so it cannot be widened by nesting.
    #
    # It is a REFUSAL, unlike `spawnable`'s advertisement. C6 already
    # narrows a child's tools to the parent's, which is the wrong answer
    # when the parent should not be delegating that work at all: `plan`
    # spawning `build` produced a build stripped of `write` and `edit`,
    # degraded exactly the way A4 describes and invisible from both ends.
    # Read by agents.subagent_tool.refusal_reason (the refusal) and by
    # prompts.system_prompts.agent_catalog_text (D24: an agent that will
    # be refused is not advertised in the first place).
    spawn_targets: Optional[list] = None

    @property
    def pins_model(self) -> bool:
        """Whether this file names EITHER half of its model pair.

        One predicate, because three readers ask it and have to agree:
        the subagent spawn, which takes the `/submodel` pair only for an
        agent that pins neither half (ROADMAP_v3 §57, SM6); the note a
        `/model` switch owes an active agent that pins; and `/submodel`'s
        list of the agents it does not reach. A half pin opts out WHOLE:
        a model name means nothing against the wrong provider, so filling
        the missing half from `/submodel` would build a pair nobody chose.
        """
        return bool(self.model or self.provider)


def _user_config_dir() -> str:
    # Call-time resolution so tests can redirect it without touching the
    # real user config dir.
    return os.path.expanduser("~/.config/venastine")


def _catalog_text(value) -> str:
    """One line, bounded, for a string that enters every system prompt.

    Applied to a skill's and an agent's `name` and `description` at
    PARSE TIME, for every tier -- ROADMAP_v2 §32 A5, #131.

    TWO RULES, ONE FUNCTION, because they are one rule about one kind
    of string:

      COLLAPSE WHITESPACE, and this is the security half. The catalogs
        render `- {name}: {description}`, so a value containing a
        newline does not merely look untidy -- it LEAVES ITS BULLET.
        A project skill described with a YAML block scalar holding
        `## Available tools` renders as a top-level section of the
        system prompt, indistinguishable from one this harness wrote.
        Driven, and it worked.

      CAP THE LENGTH, and this is the budget half. Progressive
        disclosure puts every name and description in every prompt of
        every run; without a bound, one project file sets that cost.

    TRUNCATE RATHER THAN REFUSE THE FILE. `_parse_md_file` skips a
    malformed definition, which is right for `additional_tools` --
    a non-string element crashes its first consumer. A description is
    advisory prose read by a model, so it degrades gracefully, and
    losing a whole working skill over the length of its summary would
    be the worse trade. The ellipsis is visible on purpose: a model
    reading a cut-off summary should be able to tell.

    EVERY TIER, not just project. A rule that applies only to
    untrusted input is a second source of truth about what a catalog
    entry is, and the harness tier is where a regression would be
    least visible -- so the shipped files are held to it too, and
    tests/test_catalog_text.py asserts they already comply.
    """
    cap = config_schema.current().max_catalog_text_chars
    text = " ".join(str(value).split())
    if len(text) <= cap:
        return text
    return text[:cap - 1].rstrip() + "\u2026"


def _parse_frontmatter(text: str, strict: bool = False) -> tuple[dict, str]:
    """Returns (frontmatter_dict, body). Uses a delimiter that must occupy
    its own line -- NOT text.find("---"), which matches the first bare
    '---' anywhere in the file, including a markdown horizontal rule
    inside the body itself (a very common convention in longer
    instructional content, which is exactly what agent/skill bodies are).

    `strict` is a plugin's (batch 273, ROADMAP_v4 §166 PN2): its
    frontmatter is read by the manifest's strict loader, which refuses a
    key written twice and an alias. `yaml.safe_load` kept the LAST of two
    `allowed_tools:` keys, so a reviewer reading the first saw a policy
    the agent did not get.
    """
    matches = list(_FRONTMATTER_DELIM.finditer(text))
    if len(matches) < 2:
        raise ValueError("No valid YAML frontmatter block found (need two '---' lines)")
    # The opening delimiter must be the FIRST thing in the file. Without
    # this, a file with no frontmatter at all but two horizontal rules in
    # its body has the prose between them handed to yaml.safe_load --
    # which usually fails the "is it a mapping / does it have a name"
    # checks downstream, but reports the wrong reason when it does.
    if matches[0].start() != 0:
        raise ValueError(
            "File does not begin with a YAML frontmatter block "
            "(the opening '---' must be the first line)")
    frontmatter_text = text[matches[0].end():matches[1].start()]
    body = text[matches[1].end():].strip()
    if strict:
        from core import plugin_format

        return plugin_format.load_yaml(frontmatter_text), body
    return yaml.safe_load(frontmatter_text), body


def _parse_md_file(path: str, kind: str, tier: str, category: str = "",
                   limit: Optional[int] = None):
    """Parse one agent/skill .md file. Returns a SkillDef/AgentDef, or
    None (with a warning) for malformed files -- a broken definition
    warns and skips rather than taking down startup. `limit` reads only that
    many characters, for a caller that wants the frontmatter and not the
    body."""
    try:
        # utf-8-sig, not utf-8: a BOM (Notepad's default on this project's
        # platform) is decoded as a leading ﻿, so the frontmatter's
        # ^--- no longer sits at position 0 and the file is skipped with
        # the false diagnosis "does not begin with a YAML frontmatter
        # block". utf-8-sig strips a BOM and is a no-op without one.
        # Regular files only (batch 219, #214): this runs for the trust
        # prompt's listing, before any grant, and a cloned skill linked to
        # /dev/zero was read until memory ran out. The refusal is an
        # OSError, so it warns and skips below like any broken definition.
        text = read_regular_text(path, limit=limit)
        fm, body = _parse_frontmatter(text, strict=tier == "plugin")
    except (OSError, ValueError, yaml.YAMLError, RecursionError) as e:
        # RecursionError (batch 255): frontmatter nested deeper than the
        # stack, which PyYAML's composer recurses through -- a plugin's
        # skill is read before its trust modal, and this skips it like any
        # broken definition instead of ending the install or a discovery.
        logger.warning("Skipping %s file %s: %s", kind, path, e)
        return None
    if not isinstance(fm, dict):
        logger.warning("Skipping %s file %s: frontmatter is not a YAML mapping", kind, path)
        return None
    name = fm.get("name")
    if not isinstance(name, str) or not name:
        logger.warning("Skipping %s file %s: missing 'name' in frontmatter", kind, path)
        return None
    # #131: the NAME is interpolated into the same catalog line as the
    # description (`- {name}: {description}`), so it is the same
    # injection surface and gets the same treatment. Bounded AFTER the
    # emptiness check, because an all-whitespace name collapses to ""
    # and must be reported as missing rather than registered as a
    # nameless definition that D18's collision rule cannot reason about.
    name = _catalog_text(name)
    if not name:
        logger.warning("Skipping %s file %s: 'name' is only whitespace",
                       kind, path)
        return None
    if kind == "skills":
        tools = fm.get("additional_tools") or []
        if not isinstance(tools, list):
            logger.warning("Skipping skill file %s: additional_tools is not a list", path)
            return None
        # Element types, not just the container (review §19-20 f6): the
        # first consumer feeds each element to a startswith() check, so a
        # non-string element parsed cleanly here and crashed /skill at
        # first consumption -- after "Activated" was already shown.
        if not all(isinstance(t, str) for t in tools):
            logger.warning("Skipping skill file %s: additional_tools is not a list of strings", path)
            return None
        return SkillDef(
            name=name,
            description=_catalog_text(fm.get("description", "")),
            additional_tools=tools,
            body=body,
            tier=tier,
            path=path,
            category=category,
        )
    allowed = fm.get("allowed_tools")
    if allowed is not None and not isinstance(allowed, list):
        logger.warning("Skipping agent file %s: allowed_tools is not a list", path)
        return None
    # ELEMENT TYPES TOO, not just the container. This is the lesson the
    # skills branch above already paid for with `additional_tools`: a
    # non-string element parses cleanly here and fails at first
    # consumption, layers away from the file that caused it. THIS FIELD IS
    # THE ONE THE RULE WAS NEVER APPLIED TO (batch 155) -- it sat under
    # the comment stating it, with the container checked and the elements
    # not.
    #
    # Its two consumers fail in OPPOSITE directions, both measured. A
    # hashable non-string (`[read, 123]`) survives `set()` and then
    # matches nothing, so the whitelist silently holds one fewer entry
    # than it reads as -- the whitelist-typo class
    # tests/test_shipped_roster.py documents for misspelled strings. An
    # unhashable one (`[read, [write]]`, `[read, {write: true}]`) raises
    # `TypeError: unhashable type` out of `AgentManager.active_context`
    # and `child_context`, which are the single place this `Optional[list]`
    # becomes `ToolContext.allowed_tools`'s declared `Optional[set[str]]`.
    #
    # SKIP, NOT DROP THE ELEMENT, for the reason `approval_overrides`
    # states below: half a whitelist is worse than no file at all for a
    # field whose job is deciding what an agent may call.
    if allowed is not None and not all(isinstance(t, str) for t in allowed):
        logger.warning(
            "Skipping agent file %s: allowed_tools is not a list of strings",
            path)
        return None
    # The consumer here is a set membership test against an agent NAME, so
    # a nested list or a mapping raises where that set is built and a
    # hashable non-string sits inert and never matches -- the same pair
    # measured one field up.
    targets = fm.get("spawn_targets")
    if targets is not None and not isinstance(targets, list):
        logger.warning(
            "Skipping agent file %s: spawn_targets is not a list", path)
        return None
    if targets is not None and not all(isinstance(t, str) for t in targets):
        logger.warning(
            "Skipping agent file %s: spawn_targets is not a list of strings",
            path)
        return None
    overrides = fm.get("approval_overrides") or {}
    if not isinstance(overrides, dict):
        logger.warning("Skipping agent file %s: approval_overrides is not a mapping", path)
        return None
    # THE VALUES TOO, not just the mapping (batch 150). The two scalar
    # booleans below are validated for the reason stated there, and this
    # field is the third one a restrictive agent definition uses to opt
    # IN to prompting -- so stopping at the container left
    # `web_search: "false"` parsing to the STRING, and
    # requires_approval() returning 'false' from a function documented to
    # return a bool. Measured: no value widens a gate, because approval
    # ORs and every falsy value is already indistinguishable from the key
    # being absent -- so this is the type boundary, not an escalation.
    # Same warn-and-skip contract as every other typed field here; a
    # per-key repair would leave half a policy, which is worse than no
    # file at all for a field whose job is adding prompts.
    if not all(isinstance(v, bool) for v in overrides.values()):
        bad = sorted(k for k, v in overrides.items()
                     if not isinstance(v, bool))
        logger.warning(
            "Skipping agent file %s: approval_overrides values must be "
            "booleans; %s %s not.",
            path, ", ".join(repr(k) for k in bad),
            "is" if len(bad) == 1 else "are")
        return None
    max_steps = fm.get("max_steps")
    # REPAIR, NOT REJECT (#45, batch 16 -- explicit owner decision). This
    # guard used to SKIP the whole file for a bad max_steps, which made it
    # the one frontmatter field whose typo cost the agent entirely while
    # every sibling produced a warning-and-carry-on. Worse, a negative int
    # passed the type check and crashed `_run` with an AttributeError on
    # `response.stop_reason` three layers away from the line that caused it.
    #
    # Now: any unusable value -- non-int, YAML's bool-reading of yes/on,
    # or < 1 (`isinstance(True, int)` is True in Python) -- is repaired to
    # None with a warning NAMING the original. None is what "not declared"
    # means downstream, so every call site's existing
    # `max_steps or config.MAX_ITERATIONS` fallback applies unchanged, and
    # the warning's default figure and the one that takes effect are the
    # same number by construction rather than by two copies staying in
    # step. The belt for values that bypass this loader lives in
    # core/loop._run, which raises instead of repairing: a programmatic
    # caller passing a bad value directly has no file to lose, only a bug
    # worth naming.
    if max_steps is not None:
        valid = (isinstance(max_steps, int)
                 and not isinstance(max_steps, bool)
                 and max_steps >= 1)
        if not valid:
            logger.warning(
                "Agent file %s: max_steps must be a positive integer, got "
                "%r; defaulting to %s (max_steps in config.yaml).",
                path, max_steps, config_schema.current().max_steps)
            max_steps = None
    # Booleans are VALIDATED, not coerced. bool("false") is True, so
    # `use_memory: "false"` would invert a deliberate opt-out with no
    # warning -- and these two fields are exactly the ones a restrictive
    # agent definition uses to opt OUT. Same warn-and-skip contract every
    # other typed field in this function has.
    flags = {}
    for key, default in (("use_project_context", False), ("use_memory", True)):
        value = fm.get(key, default)
        if not isinstance(value, bool):
            logger.warning(
                "Skipping agent file %s: %s is not a boolean", path, key)
            return None
        flags[key] = value
    spawnable = fm.get("spawnable")
    if spawnable is not None and not isinstance(spawnable, bool):
        logger.warning(
            "Skipping agent file %s: spawnable is not a boolean", path)
        return None
    # STRINGS OR ABSENT, and these are the other two fields the rule above
    # was never applied to (batch 155). Both were read straight out of
    # frontmatter and handed to code that has always assumed a string, so
    # a well-typed-but-wrong-SHAPED value loaded clean here and failed
    # layers away with nothing naming the file. Measured against the real
    # resolvers, nothing monkeypatched: `provider: 123` reaches
    # `client.api_initialization` and raises `ValueError: Unknown
    # provider: 123`, which names the provider and not the file that
    # supplied it; `model: [a, b]` reaches the effort cache's
    # `(provider_name, model)` key and raises `TypeError: unhashable
    # type: 'list'`, which names neither. Both arrive there through
    # `agents/subagent_tool.py` and `tui/app.py`, which pass
    # `agent.model or ...` through verbatim.
    #
    # SKIP RATHER THAN REPAIR TO None, which is where this parts company
    # with `max_steps` above (#45). None is a REAL value for both fields
    # and means "inherit the session's", so repairing would leave the
    # agent available and running on a model nobody chose for it. A file
    # names a model when being a DIFFERENT model is the point, and §11's
    # critic rationale is the sharpest form of that -- "a model checking
    # its own output for errors shares that model's blind spots". A bad
    # `max_steps` has no honest reading, so repairing it invents nothing;
    # an unreadable `model` has one, and it is the wrong one.
    for key in ("model", "provider"):
        value = fm.get(key)
        if value is not None and not isinstance(value, str):
            logger.warning(
                "Skipping agent file %s: %s is not a string", path, key)
            return None
    return AgentDef(
        name=name,
        description=_catalog_text(fm.get("description", "")),
        model=fm.get("model"),
        provider=fm.get("provider"),
        allowed_tools=allowed,
        approval_overrides=overrides,
        use_project_context=flags["use_project_context"],
        use_memory=flags["use_memory"],
        spawnable=spawnable,
        spawn_targets=targets,
        max_steps=max_steps,
        body=body,
        tier=tier,
        path=path,
    )


def _tier_dirs(kind: str, project_path: str, trusted: bool) -> list:
    """Search order, and _discover() is first-wins, so this list IS the
    precedence rule: harness > user > project.

    ORDER CHANGED IN §17 (D29). It was harness > project > user, i.e. the
    conventional "more specific config wins". That is the wrong default
    here, because "project" does not mean "more specific" -- it means "it
    arrived with a directory you cloned", which is the entire premise of
    D17. The user tier is the one you actually authored, so it should
    never be silently displaced by the tier you merely trusted once.

    Harness stays first and un-overridable (D18, unchanged): a project can
    still never impersonate a builtin.

    Note this only ever breaks SAME-NAME ties. Non-colliding definitions
    from every tier all load -- _discover() accumulates a union and
    consults precedence only when a name repeats.
    """
    dirs = [("harness", os.path.join(HARNESS_ROOT, kind, "builtin"))]
    dirs.append(("user", os.path.join(_user_config_dir(), kind)))
    if trusted:
        project_dir = os.path.join(
            workspace_trust.venastine_dir(project_path), kind)
        # #18. A SYMLINK at the project tier root escapes the D17 hash.
        # `os.walk` follows the path handed to it as `top` but not
        # symlinked subdirectories, and the two sides of the trust
        # boundary start from different places: workspace_trust walks from
        # `.venastine`, so a symlinked `skills/` is a subdirectory it will
        # not descend, while _md_files walks from `.venastine/skills`, so
        # it IS the top and gets followed. Directory names never enter the
        # hash either, so the link contributes nothing -- not even its own
        # name. The pointed-to definitions therefore load as project-tier
        # agents/skills while being absent from the trust prompt's listing
        # AND from the hash, so their bodies can be rewritten freely after
        # one grant and `is_trusted()` keeps returning True.
        #
        # Treated as ABSENT rather than loaded-and-warned, matching the
        # module's posture for untrusted content generally. The payload
        # here is not data but instructions: a project-tier body becomes
        # system-prompt content for the user's sessions.
        #
        # Scoped to the PROJECT tier deliberately. Harness and user
        # directories are not hashed by anything, so a symlink in them is
        # not a trust question -- and symlinking `~/.config/venastine/`
        # into a dotfiles repo is a legitimate thing an operator does to
        # their own config.
        if os.path.islink(project_dir):
            logger.warning(
                "Ignoring project %s directory %s: it is a symlink, and "
                "symlinked tier roots are invisible to the workspace-trust "
                "content hash (see issue #18). Move the definitions inside "
                ".venastine/ to load them.", kind, project_dir)
        else:
            dirs.append(("project", project_dir))
    return dirs


def _md_files(directory: str, recursive: bool):
    """(absolute path, category) for every .md file in a tier directory.

    ROADMAP_v2 §19 (K4): SKILLS nest under category folders --
    `skills/builtin/<category>/<skill>.md` -- and agents stay flat, since
    `agents/builtin/` holds one file and speculative structure for it
    would be structure nobody asked for. One branch here rather than a
    second discovery function, so tier handling and collision handling
    cannot diverge between the two kinds.

    The category is DERIVED from the folder, never authored: a `category:`
    frontmatter key would immediately be able to disagree with where the
    file actually sits, and then two places would claim to know.

    Walk order matches workspace_trust.content_files() -- dirs.sort() plus
    sorted(files) -- because same-name collisions resolve first-wins, so a
    nondeterministic order would make WHICH definition loads depend on the
    filesystem.
    """
    if not recursive:
        return [
            (os.path.join(directory, f), "")
            for f in sorted(os.listdir(directory)) if f.endswith(".md")
        ]
    out = []
    for dirpath, dirs, files in os.walk(directory):
        dirs.sort()
        category = os.path.relpath(dirpath, directory).replace(os.sep, "/")
        if category == ".":
            category = ""
        for fname in sorted(files):
            if fname.endswith(".md"):
                out.append((os.path.join(dirpath, fname), category))
    return out


def _plugin_definition(defn, plugin_name: str, plugin_id: str, category: str):
    """ROADMAP_v4 §166 (PN4): a plugin's skill or agent, under its plugin's
    name. `math:review`, never `review`, so no plugin can shadow a builtin,
    a file you wrote, or another plugin -- the collision rule below never
    has two plugins to choose between. Skills are grouped in the catalog
    under the plugin's id, the folder they came from."""
    renamed = replace(defn, name=f"{plugin_name}:{defn.name}")
    if isinstance(renamed, SkillDef):
        renamed = replace(renamed, category=plugin_id + (
            f"/{category}" if category else ""))
    return renamed


def _discovery_dirs(kind: str, project_path: str, trusted: bool) -> list:
    """(tier, directory, plugin record or None), in precedence order:
    harness > user > PLUGIN > project.

    Plugins sit between the two D29 tiers. Below the user tier, because
    that is what you wrote; above the project tier, because a plugin went
    through a trust modal of its own and a project only through the
    workspace grant. With PN4's prefixes only a deliberately colon-named
    file can ever meet one, so the order is a tie-breaker, not a policy
    anyone should need.
    """
    from core import plugin_store

    dirs = [(tier, directory, None)
            for tier, directory in _tier_dirs(kind, project_path, trusted)]
    plugins = [("plugin", os.path.join(record.root, kind), record)
               for record in plugin_store.loadable(project_path)]
    return dirs[:2] + plugins + dirs[2:]


def _discover(kind: str, project_path: str, trusted: bool) -> dict:
    found = {}
    for tier, directory, plugin in _discovery_dirs(kind, project_path, trusted):
        if not os.path.isdir(directory):
            continue
        for path, category in _md_files(directory, recursive=(kind == "skills")):
            defn = _parse_md_file(path, kind, tier, category)
            if defn is None:
                continue
            if plugin is not None:
                defn = _plugin_definition(defn, plugin.name, plugin.id,
                                          category)
            if defn.name in found:
                winner = found[defn.name]
                if winner.tier == "harness":
                    logger.warning(
                        "%s-tier %s %r collides with a harness builtin; "
                        "the builtin wins and the %s file is ignored (D18).",
                        tier, kind, defn.name, tier,
                    )
                else:
                    # Cross-tier, USER beats project for agents and skills:
                    # _tier_dirs returns [harness, user, project] and this
                    # loop is first-wins. That is D29, not D8 -- D8 is where
                    # definitions are discovered, D29 is the §17 inversion
                    # that put user ahead of project, because "project" does
                    # not mean "more specific", it means "it arrived with a
                    # directory you cloned". (This comment said the opposite
                    # and cited D8; it was pre-D29 text that survived the
                    # change. See audit #20 -- the warning below was always
                    # right, because it names the winner dynamically.)
                    #
                    # settings.json deliberately goes the OTHER way,
                    # project-over-user, at _load_merged_settings -- because
                    # the trust prompt shows its values verbatim. Two
                    # opposite rules in one module is exactly what a comment
                    # here should disambiguate.
                    #
                    # Same-tier is alphabetical-first-wins. None of this is
                    # guessable from the outside, so say so:
                    # Silently shadowing a definition is how someone spends
                    # an afternoon editing a file that is never loaded.
                    logger.warning(
                        "%s-tier %s %r at %s is shadowed by the %s-tier "
                        "definition at %s, which wins.",
                        tier, kind, defn.name, defn.path, winner.tier,
                        winner.path,
                    )
                continue
            found[defn.name] = defn
    return found


def _type_ok(value, expected) -> bool:
    # bool is a subclass of int in Python, so int-typed keys must reject
    # booleans explicitly, and bool-typed keys must reject ints -- including
    # through a tuple expected-type: isinstance(True, (int, type(None))) is
    # True, and max_token_budget=True would otherwise sail through as 1.
    expecteds = expected if isinstance(expected, tuple) else (expected,)
    if isinstance(value, bool):
        return bool in expecteds
    return any(e is not bool and isinstance(value, e) for e in expecteds)


def _validate_settings(data, source: str) -> None:
    """Loud rejection of unknown keys (a typo must not masquerade as a
    setting) and type checks for known ones. Compaction keys are known
    but not consumed until §21 -- they validate here and warn at init."""
    if not isinstance(data, dict):
        raise ValueError(f"settings.json at {source} is not a JSON object")
    for key, value in data.items():
        if key == "ensemble_models":
            # ROADMAP §10 revisit (E2), and R12's rule applied to a second
            # kind of authority. Rejected BY NAME rather than as an unknown
            # key, because the generic message reads as an oversight to be
            # fixed by adding support for it.
            #
            # Turning ensemble mode on can only spend more of the provider
            # the user already chose. A ROSTER chooses providers -- so a
            # project's settings.json, which beats the user's, could point N
            # research passes at endpoints the user never configured for this
            # work and multiply the run's cost by the length of a list it
            # supplied. §14 already flagged project-tier provider selection as
            # a distinct grant; this is that grant times N.
            raise ValueError(
                f"settings.json at {source}: ensemble_models is deliberately "
                f"not supported -- a roster chooses which providers N research "
                f"passes call, and a project's settings.json beats the "
                f"user's. Set ensemble_models in config.yaml instead "
                f"(same posture as critic_model).")
        if key == "shell_approval_mode":
            # ROADMAP_v2 §28 (G7), and the third application of R12's rule.
            # Rejected BY NAME for the reason the other two are: the
            # generic unknown-key message reads as an oversight someone
            # should fix by adding support, and this omission IS the
            # design.
            #
            # A project's settings.json beats the user's (D29), and it
            # arrives with a directory you cloned. This key decides
            # whether shell commands are asked about at all -- so
            # supporting it would let a cloned repo set "never" and turn
            # `cat ~/.aws/credentials` into an unprompted host read. D17's
            # trust gate is not a substitute: the same prompt covers a
            # README-shaped AGENTS.md, and nobody reading it is deciding
            # about their shell gate.
            raise ValueError(
                f"settings.json at {source}: shell_approval_mode is "
                f"deliberately not supported -- it decides whether shell "
                f"commands are approved at all, and a project's "
                f"settings.json beats the user's. Set "
                f"shell_approval_mode in config.yaml instead (same "
                f"posture as ensemble_models and research.granted_tools).")
        if key == "preset":
            # ROADMAP_v3 §141 (CP3), and R12's rule again, for its widest
            # key: a preset sets the shell gate, the backends, the
            # container's flags and the tool floor in one word, and a
            # project's settings.json beats the user's -- a cloned repo
            # naming `permissive` would turn on shell and every file tool.
            # By name for the other rejections' reason.
            raise ValueError(
                f"settings.json at {source}: preset is deliberately not "
                f"supported -- it sets every security and tool key at "
                f"once, and a project's settings.json beats the user's. "
                f"Launch with --preset, or use /config preset (same "
                f"posture as shell_approval_mode).")
        if key == "fallback_model":
            # ROADMAP_v4 §180 (FB2). The rule below, for a key that is sent
            # more than either of its two: the whole conversation, in chat
            # as well as in research. Its own message, because its route is
            # its own command.
            raise ValueError(
                f"settings.json at {source}: fallback_model is deliberately "
                f"not supported -- it names a provider this harness sends "
                f"your conversation to, and a project's settings.json beats "
                f"the user's. Use /fallback, or set fallback_model in "
                f"config.yaml (same posture as ensemble_models).")
        if key in ("critic_model", "embedder_model"):
            # ROADMAP_v2 §45 (SQ7), and the fourth application of R12's
            # rule. Both name a PROVIDER the pipeline will call: the critic
            # sees every claim, and the embedder is sent claim text and the
            # text of every page the run fetched. A project's settings.json
            # beats the user's and arrives with a directory you cloned, so
            # supporting either would let that directory choose where a
            # research run's content is sent.
            #
            # By name rather than as an unknown key for the reason the
            # other three are: the generic message reads as an oversight
            # someone should fix by adding support, and this omission is
            # the design. `/critic` and `/embedder` write to the user-tier
            # store in core/pipeline_models.py, which is the route.
            raise ValueError(
                f"settings.json at {source}: {key} is deliberately not "
                f"supported -- it names a provider this harness sends "
                f"research content to, and a project's settings.json beats "
                f"the user's. Use /critic or /embedder, or set "
                f"critic_model / embedder_model in config.yaml "
                f"(same posture as ensemble_models).")
        if key not in _KNOWN_SETTINGS:
            raise ValueError(f"settings.json at {source}: unknown key {key!r}")
        expected = _KNOWN_SETTINGS[key]
        if not _type_ok(value, expected):
            expected_name = getattr(expected, "__name__", None) \
                or "an int or null"
            raise ValueError(
                f"settings.json at {source}: key {key!r} must be {expected_name}, "
                f"got {type(value).__name__}")
        if key == "max_token_budget" and value is not None and value <= 0:
            # #213. The type gate passes 0 and -5 -- they are ints -- and
            # the loop's check is `used >= cap`, so a cap of zero or less
            # let every turn spend ONE model call and then die reporting a
            # budget problem for what is a typo in this file.
            raise ValueError(
                f"settings.json at {source}: max_token_budget must be a "
                f"positive number of tokens, or null for no cap -- got "
                f"{value}, which would stop every turn after its first "
                f"model call.")
    for section, known_keys in _NESTED_SETTINGS.items():
        block = data.get(section)
        if block is None:
            continue
        for key, value in block.items():
            if section == "research" and key == "granted_tools":
                # §25 R12: rejected BY NAME, not as an unknown key. The
                # generic message reads as an oversight someone should fix
                # by adding support; this one says the omission is the
                # design, so nobody "fixes" it into standing authorization
                # that a cloned repo would carry.
                raise ValueError(
                    f"settings.json at {source}: research.granted_tools is "
                    f"deliberately not supported -- a persisted grant list "
                    f"would authorise named tools for every future run, and "
                    f"a project's settings.json beats the user's. Grant per "
                    f"run with --grant / --grant-tools instead.")
            if key not in known_keys:
                raise ValueError(
                    f"settings.json at {source}: unknown {section} key {key!r}")
            expected = known_keys[key]
            if not _type_ok(value, expected):
                raise ValueError(
                    f"settings.json at {source}: {section} key {key!r} must be "
                    f"{expected.__name__}, got {type(value).__name__}")
            if section == "research" and key == "approval_mode" and \
                    value not in RESEARCH_APPROVAL_MODES:
                raise ValueError(
                    f"settings.json at {source}: research.approval_mode must "
                    f"be one of {', '.join(RESEARCH_APPROVAL_MODES)}, "
                    f"got {value!r}")
            if section == "tui" and key == "todo_position" and \
                    value not in TODO_POSITIONS:
                raise ValueError(
                    f"settings.json at {source}: tui.todo_position must be "
                    f"one of {', '.join(TODO_POSITIONS)}, got {value!r}")


# ---------------------------------------------------------------------------
# ---- Compaction settings (ROADMAP_v2 §21, D27) ----------------------------
# ---------------------------------------------------------------------------
#
# Resolution lives HERE rather than in core/compaction.py because
# config_loader already owns the settings merge, and core/compaction.py
# reaches agents.manager, which imports this module -- resolving there and
# validating here would be a cycle. One function, called at startup so a
# bad value is a startup error, and called again per compaction so a
# per-invocation `/compact --strength 4` composes with the same rules.

# settings.json key -> the `config.yaml` field it defaults from.
#
# THESE ARE SCHEMA FIELD NAMES, NOT STRINGS LOOKED UP ON A MODULE. This map
# used to hold `"COMPACTION_TRIGGER_TOKENS"` and friends and reach them with
# `getattr(config, attr)` -- no default, so renaming or dropping any one of
# the seven turned `shipped_defaults()` into an AttributeError that surfaced
# through `initialize()` at startup, and nothing but this dictionary tied the
# two names together. `config_schema.HarnessConfig` is the source of truth
# now, so a missing field is a validation error naming the key and a renamed
# one is an AttributeError here at the same moment either way -- but the names
# below are checked against the model by
# `tests/test_config_loader.py::test_every_compaction_default_names_a_schema_field`.
_COMPACTION_DEFAULTS = {
    "trigger_tokens": "compaction_trigger_tokens",
    "warning_margin_tokens": "compaction_warning_margin_tokens",
    "keep_recent_tokens": "compaction_keep_recent_tokens",
    "keep_recent_turns": "compaction_keep_recent_turns",
    "strength": "compaction_strength",
    "max_retries": "compaction_max_retries",
    "strategy": "compaction_strategy",
}


def _compaction_defaults() -> dict:
    cfg = config_schema.current()
    return {**{key: getattr(cfg, field)
               for key, field in _COMPACTION_DEFAULTS.items()},
            # `auto` is a number here too: the checks below compare it, and
            # `_trigger_is_configured` is who asks whether one was set.
            "trigger_tokens": config_schema.trigger_tokens(cfg)}


def shipped_defaults() -> dict:
    """Every nested knob at the value it takes when no settings.json
    speaks. `{section: {key: default}}`, sections only -- the top-level
    scalars are plain `config.yaml` keys and need no accessor.

    EXISTS SO A TEMPLATE CANNOT QUOTE A STALE DEFAULT (§24 I15).
    `/init --config` writes a settings.json of defaults, and a settings
    file is unforgiving: `_validate_settings` raises on an unknown key, so
    the scaffold has to be right the first time or the harness will not
    start. Retyping these values there would be a second copy of them,
    which is how the first one goes stale.

    The two research-tuning builders live further down this file and are
    resolved at call time, which is why this can sit beside the compaction
    map it also reads.
    """
    return {
        "compaction": _compaction_defaults(),
        "confidence": _confidence_defaults(),
        "source_scoring": _source_scoring_defaults(),
    }


def effective_compaction(overrides: Optional[dict] = None,
                         warn: bool = False) -> dict:
    """The compaction values actually in force.

    A flat {key: value}, and DELIBERATELY STILL FLAT. Where each value
    came from is `compaction_sources()` below, beside this rather than
    inside it: twelve call sites subscript what this returns, so
    `{key: (value, tier)}` breaks every one of them and a parallel dict
    breaks none -- TECHNICAL_DEBT 12's first blocker, which is a decision
    about shape and is unchanged by having built the second half.

    This docstring used to open "and where they came from" and return a
    flat dict, which is audit #91's finding; then it promised nothing and
    pointed at the register. Now it points at the function that answers.

    config.yaml default -> user settings.json -> trusted project
    settings.json -> `overrides` (a per-invocation `/compact --strength 4`,
    which applies to that one run and persists nothing). Nearest wins,
    which is the precedence the rest of the config system already uses.

    RELATIONSHIPS ARE VALIDATED, not just documented -- §21's own
    instruction about warning_margin, which is the one value whose wrong
    setting is not self-correcting: a margin at or above the trigger fires
    the warning after the thing it warns about, which is no warning at all.

    Raises ValueError on a value that cannot produce coherent trigger
    math. That is the same posture settings.json already takes toward an
    unknown key: a project's settings are content the user may not have
    authored (D17's premise), and while nothing here can destroy anything
    -- the archive is never edited by compaction, which is exactly the
    property that makes this safe -- an absurd trigger would force
    compaction constantly, and every compaction is a real model call the
    user pays for.
    """
    cfg = config_schema.current()

    values, _ = _compaction_merge(overrides)

    strength = values["strength"]
    if strength not in cfg.compaction_target_ratios:
        raise ValueError(
            f"compaction.strength must be one of "
            f"{sorted(cfg.compaction_target_ratios)}, got {strength!r}")
    if values["strategy"] not in config_schema.COMPACTION_STRATEGIES:
        raise ValueError(
            f"compaction.strategy must be one of "
            f"{', '.join(config_schema.COMPACTION_STRATEGIES)}, "
            f"got {values['strategy']!r}")
    if values["trigger_tokens"] < 1:
        raise ValueError(
            f"compaction.trigger_tokens must be positive, got "
            f"{values['trigger_tokens']}")
    if values["warning_margin_tokens"] >= values["trigger_tokens"]:
        raise ValueError(
            f"compaction.warning_margin_tokens ({values['warning_margin_tokens']}) "
            f"must be strictly less than trigger_tokens "
            f"({values['trigger_tokens']}), or the early warning fires after "
            f"the compaction it is warning about.")
    if values["keep_recent_tokens"] >= values["trigger_tokens"]:
        raise ValueError(
            f"compaction.keep_recent_tokens ({values['keep_recent_tokens']}) "
            f"must be strictly less than trigger_tokens "
            f"({values['trigger_tokens']}), or every message is protected at "
            f"the moment compaction fires and there is nothing to summarize.")
    for key in ("keep_recent_turns", "max_retries"):
        if values[key] < 0:
            raise ValueError(f"compaction.{key} must not be negative, "
                             f"got {values[key]}")

    # M1's arithmetic, enforced rather than left in a comment. The prompt
    # is re-billed on every step of a tool-using turn, so a turn starting
    # at T tokens and running k steps spends roughly k*T against the
    # CONFIGURED spend cap (settings.json max_token_budget). A trigger too
    # close to that cap lets a thread reach a size where the cap ends the
    # turn after one response -- compaction would then only ever fire on
    # the turn AFTER the one it should have saved.
    #
    # ONLY MEANINGFUL WHEN A CAP EXISTS (#4). Uncapped -- the default --
    # nothing competes with compaction: the trigger is a context-size
    # target and always was; the billing meter never gated it and now
    # gates nothing at all by default.
    # WARN ONLY WHEN ASKED, which is once at startup. This function is
    # on should_compact()'s path, so it runs once per step of every
    # turn -- an unconditional warning here would repeat a
    # configuration complaint dozens of times per conversation, which
    # is how a real warning becomes one nobody reads. The VALIDATION
    # above still raises on every call; only the advisory is gated.
    cap = spend_cap()
    if warn and cap is not None:
        headroom = cap / max(values["trigger_tokens"], 1)
        if headroom < 3:
            logger.warning(
                "compaction.trigger_tokens (%s) leaves room for only ~%.1f model "
                "calls within your configured spend cap max_token_budget (%s), "
                "because a tool-using turn re-sends its whole prompt each "
                "step. Turns on a nearly-full thread will stop early with "
                "token_budget_exceeded before compaction gets a chance. "
                "Lower the trigger or raise the cap.",
                values["trigger_tokens"], headroom, cap)
    return values


def _compaction_merge(overrides: Optional[dict] = None) -> tuple[dict, dict]:
    """`(values, sources)` for the seven compaction keys -- ONE ladder.

    TECHNICAL_DEBT 12, batch 111. Both halves come out of the same three
    `update()` calls because the alternative is two ladders that have to
    agree about precedence, and a provenance report that disagrees with
    the value it describes is worse than no provenance: it is a confident
    wrong answer to "why is this number what it is".

    `sources` names a tier for every key, always -- `"config.yaml"` when
    nothing outranks the file -- where `settings_sources()` records only
    what a settings file set. The difference is deliberate: that one
    answers "did anything override this", which absence can express, and
    this one answers "where did this number come from", which it cannot.
    """
    values = _compaction_defaults()
    sources = dict.fromkeys(values, "config.yaml")

    tiers = settings_sources()
    for key, value in (get_settings().get("compaction") or {}).items():
        values[key] = value
        # The tier that WROTE it, not "settings.json": the merge upstream
        # kept them apart precisely so this line can tell them apart.
        sources[key] = tiers.get(f"compaction.{key}", "user")

    for key, value in (overrides or {}).items():
        if value is not None:
            values[key] = value
            sources[key] = "override"

    return values, sources


def compaction_sources(overrides: Optional[dict] = None) -> dict:
    """`{key: tier}` for the seven compaction keys -- where each value in
    force came from. TECHNICAL_DEBT 12, and D27's third implementation
    note, whose whole argument was that "compaction feels too aggressive"
    should be a one-line answer rather than a value three files away.

    Tiers: `"config.yaml"`, `"user"`, `"project"`, `"override"` -- nearest
    wins, the same ladder `effective_compaction` walks, walked once by the
    function they share.

    NO VALIDATION HERE, and that is not an oversight. This is a display
    call on a process whose configuration was validated at startup by
    `initialize()`; raising from a `/config` explanation would replace a
    sentence about a number with a traceback about a number.
    """
    return _compaction_merge(overrides)[1]


def _read_settings_file(path: str) -> dict:
    if not os.path.exists(path):
        return {}
    # utf-8-sig for the same reason as _parse_md_file: a BOM'd
    # settings.json makes json.load raise at the first character. And
    # regular files only, for the same reason too (batch 219).
    data = json.loads(read_regular_text(path))  # a JSONDecodeError is a ValueError
    _validate_settings(data, path)
    return data


def user_settings() -> dict:
    """The user tier's settings.json, alone and unmerged.

    `get_settings()` answers what is IN FORCE, which is the wrong question
    for two callers. The merge below needs the user tier before the
    project tier lands on it, and `/init --config` needs it to say which
    of the user's own keys the file it is about to write will start
    deciding instead (§24 I16) -- a project key wins by PRESENCE, so a
    scaffold of pure defaults still displaces a customised user tier.

    Resolved at call time, like every other path in this module.
    """
    return _read_settings_file(
        os.path.join(_user_config_dir(), "settings.json"))


def _load_merged_settings(project_path: str,
                          trusted: bool) -> tuple[dict, dict]:
    """`(values, sources)`. Resolution order: project (trusted) > user.
    Anything absent falls through to config.yaml defaults at the consumer.

    Nested sections (`_NESTED_SETTINGS`) merge one level deeper than the
    rest. Every other setting is a scalar, so whole-value replacement IS
    per-key override for them; for a nested key, a plain dict.update()
    would let a project setting `buffer_tokens` silently discard the
    user's `strength` -- a per-key override everywhere else that becomes a
    wholesale reset here, purely because of the value's type.

    Driven off _NESTED_SETTINGS rather than naming sections inline: §16
    added `tui` alongside `compaction`, and a second hardcoded section name
    here is exactly how the first one came to be missed.

    `sources` MAPS EACH SETTING TO THE TIER THAT LAST WROTE IT, dotted for
    a nested key: `{"compaction.strength": "project"}`. TECHNICAL_DEBT 12,
    batch 111. It is built HERE, in the same pass as the merge, because
    this is the only moment the two tiers are still distinguishable -- the
    entry's own words for why provenance was missing were that it is "not
    omitted, it is destroyed by the merge", and a second function
    re-reading both files to work it out afterwards would be two
    traversals that must agree, which is the shape this module's own
    docstrings keep naming as how the first one drifts.

    A value the user set and the project did not keeps `user`, which is
    the whole point of recording it per key rather than per file: one
    `settings.json` arriving with a cloned directory does not make every
    compaction value the project's.
    """
    merged = user_settings()
    sources = _tier_of(merged, "user")
    if trusted:
        project = _read_settings_file(os.path.join(
            workspace_trust.venastine_dir(project_path), "settings.json"))
        deep = {
            section: {**merged.get(section, {}), **project.get(section, {})}
            for section in _NESTED_SETTINGS
        }
        merged.update(project)
        sources.update(_tier_of(project, "project"))
        for section, value in deep.items():
            if value:
                merged[section] = value
    return merged, sources


def _tier_of(settings: dict, tier: str) -> dict:
    """`{dotted key: tier}` for everything *settings* actually sets.

    One level deep, for `_NESTED_SETTINGS`' reason and driven off the same
    table: a section is the only kind of value whose keys are settings in
    their own right, so a section is the only thing flattened. Its own
    name is recorded too -- a consumer that reads a whole section, as
    `tui` does, wants to know who supplied it.
    """
    flat = {}
    for key, value in settings.items():
        flat[key] = tier
        if key in _NESTED_SETTINGS and isinstance(value, dict):
            for leaf in value:
                flat[f"{key}.{leaf}"] = tier
    return flat


_state: Optional[dict] = None


def initialize(project_path: str) -> None:
    """Load everything once at startup. Untrusted project content is
    absent entirely -- not loaded-but-disabled (D17)."""
    global _state
    trusted = workspace_trust.is_trusted(project_path)
    if not trusted:
        logger.warning(
            "Project .venastine/ at %s is not trusted; project-level "
            "content (agents, skills, settings, AGENTS.md) will not load.",
            project_path,
        )
    settings, settings_tiers = _load_merged_settings(project_path, trusted)
    context = None
    if trusted:
        # §44: the project ROOT, not .venastine/. The hub is an ordinary
        # committed file now, so a project shared WITHOUT its configuration
        # is not a project with a dangling pointer -- which is the whole
        # reason it moved. workspace_trust still covers it: the file is in
        # content_files() and in the hash, because what reaches a system
        # prompt is what a grant has to be about.
        context_path = os.path.join(
            project_path, workspace_trust.PROJECT_CONTEXT_FILENAME)
        if os.path.exists(context_path):
            # Degrade, don't abort. UnicodeDecodeError is a ValueError, so
            # an unreadable AGENTS.md would reach main.load_project_config's
            # handler and SystemExit(1) EVERY invocation in this directory
            # -- including plain chat, which never reads the file. Every
            # other malformed content file in this module warns and skips.
            try:
                context = read_regular_text(context_path)
            except (OSError, UnicodeDecodeError) as e:
                logger.warning(
                    "Could not read %s; continuing without project "
                    "context: %s", context_path, e)
    _state = {
        "project_path": os.path.realpath(project_path),
        "trusted": trusted,
        "agents": _discover("agents", project_path, trusted),
        "skills": _discover("skills", project_path, trusted),
        "settings": settings,
        # Beside the values rather than folded into them, because twelve
        # call sites subscript that dict and `{key: (value, tier)}` breaks
        # every one (TECHNICAL_DEBT 12's first blocker, unchanged).
        "settings_sources": settings_tiers,
        "context": context,
    }
    # §32 A3. Before effective_compaction, because this one is about
    # THIS repository's own files rather than about the user's -- if
    # it fires, every other startup check is reporting on a build that
    # should not have shipped.
    assert_spawnable_declared(_state["agents"])
    # AFTER _state is assigned, because effective_compaction() reads
    # get_settings(). Called here so an incoherent compaction block is a
    # STARTUP error naming the file, rather than a ValueError from inside
    # a compaction three hours into a long thread -- which is the one
    # moment the user least wants to find out. §21's "reject at load time,
    # not incoherent trigger math later".
    effective_compaction(warn=True)


def assert_spawnable_declared(agents: dict) -> None:
    """Every HARNESS-tier agent must say whether it is spawnable.

    ROADMAP_v2 §32 (A3). The same shape as
    tools.base.assert_grant_policy_declared and
    assert_budget_declared, and for the same stated reason: a field
    whose absence silently means something is a field nobody will
    remember to set. #69 exists because there was no field at all, so
    every agent inherited "spawnable" and four shipped ones were
    advertised as a delegation route that cannot carry them.

    HARNESS TIER ONLY, and that asymmetry is the decision rather than
    an omission. These are files this project ships, so a missing
    declaration is a build error and CI is where it should surface.
    A user's or a project's agent gets the safe default instead --
    raising there would take down startup over somebody else's file,
    which is the trade _parse_md_file already refuses everywhere else
    in this module.
    """
    undeclared = sorted(
        f"{a.name} ({a.path})" for a in agents.values()
        if a.tier == "harness" and a.spawnable is None)
    if undeclared:
        raise RuntimeError(
            "These harness agents do not declare `spawnable` in their "
            "frontmatter, so nothing can tell whether spawn_subagent "
            "is able to feed them (ROADMAP_v2 §32 A3): "
            + ", ".join(undeclared))


def refresh_plugins() -> None:
    """Discover agents and skills again, after `/plugin` installed,
    removed, or turned one on or off (ROADMAP_v4 §166, PN9).

    Only the two definition dicts, and in place of the startup ones, so
    every getter answers from the new set at once; the project, its trust
    and settings.json are not re-read, because nothing `/plugin` does can
    change them. Before initialize() there is nothing to refresh.
    """
    if _state is None:
        return
    project_path, trusted = _state["project_path"], _state["trusted"]
    _state["agents"] = _discover("agents", project_path, trusted)
    _state["skills"] = _discover("skills", project_path, trusted)


class _Collect(logging.Handler):
    def __init__(self):
        super().__init__(logging.WARNING)
        self.messages = []

    def emit(self, record):
        self.messages.append(record.getMessage())


def preview_plugin(root: str, plugin_name: str, plugin_id: str) -> tuple:
    """({name: SkillDef}, {name: AgentDef}, [problems]) for a plugin
    staged at `root`, read exactly as discovery will read it once
    installed -- the trust modal describes what will load, not what the
    files claim (ROADMAP_v4 §166, PN15).

    A definition the parser would skip is a PROBLEM here, with the
    parser's own sentence: discovery's answer to a broken file is a
    warning and a skip, which is right for a file already on disk and
    wrong for one about to be installed on purpose.
    """
    collect = _Collect()
    logger.addHandler(collect)
    try:
        found = {}
        problems = []
        for kind in ("skills", "agents"):
            found[kind] = {}
            directory = os.path.join(root, kind)
            if not os.path.isdir(directory):
                continue
            for path, category in _md_files(directory,
                                            recursive=(kind == "skills")):
                before = len(collect.messages)
                defn = _parse_md_file(path, kind, "plugin", category)
                rel = os.path.relpath(path, root).replace(os.sep, "/")
                if defn is None:
                    # The LAST line: the skip is the parser's final word,
                    # after any note it made on the way.
                    reason = (collect.messages[-1]
                              if len(collect.messages) > before
                              else "it could not be read")
                    problems.append(f"{rel}: {reason.replace(path, rel)}")
                    continue
                defn = _plugin_definition(defn, plugin_name, plugin_id,
                                          category)
                if defn.name in found[kind]:
                    problems.append(
                        f"{rel}: another file in this plugin already "
                        f"defines the {kind[:-1]} {defn.name}")
                    continue
                found[kind][defn.name] = defn
    finally:
        logger.removeHandler(collect)
    return found["skills"], found["agents"], problems


def reset() -> None:
    """Clear the startup cache (tests)."""
    global _state
    _state = None


def get_agents() -> dict:
    """Empty before initialize(), matching every other getter here.

    Uninitialized means "no discovery has run", which is materially the
    same state as "discovery ran and found nothing" for every consumer --
    both mean there are no agents to offer. get_agents/get_skills used to
    raise while get_settings/get_skill/skill_catalog_text/context_for_agent
    returned empty, so the answer to "is calling this before startup an
    error?" depended on which getter you happened to pick. Only main.py's
    __main__ calls initialize(); §16's TUI, §18 and §19 add more entry
    points, so one convention now beats six discoveries later.
    """
    if _state is None:
        return {}
    return dict(_state["agents"])


def get_skills() -> dict:
    """Empty before initialize() -- see get_agents()."""
    if _state is None:
        return {}
    return dict(_state["skills"])


def get_settings() -> dict:
    if _state is None:
        return {}  # pre-init consumers fall through to config.yaml defaults
    return dict(_state["settings"])


def settings_sources() -> dict:
    """`{dotted setting: "user" | "project"}` for everything a settings
    file actually set. TECHNICAL_DEBT 12.

    A setting absent here was not set by either file, which means the
    value in force came from `config.yaml` -- so the caller reads the
    absence rather than needing a third tier name in the mapping.

    Empty pre-init for `get_settings()`'s reason, and the consequence is
    the same one: a caller that runs before `initialize()` is told nothing
    outranks the file, which is true of that moment.
    """
    if _state is None:
        return {}
    return dict(_state["settings_sources"])


def spend_cap() -> Optional[int]:
    """The configured per-run spend ceiling (#4), or None for uncapped.

    The single resolution point every path reaches through the loop
    wrappers' `_SPEND_UNSET` sentinel: chat turns, each research pass,
    /init, the reviewer and its retries. One number applies per _run()
    invocation -- a user turn, a pass, an init run -- because that is what
    a spend ceiling means; nothing here reasons about context size, which
    is thresholds()/context_limit()'s instrument (compaction has NEVER
    keyed off this figure).

    None -- the default -- runs uncapped: #4's whole point is that the
    harness's cumulative counter is a billing meter, and hard spend limits
    belong to the provider's dashboard.

    settings.json, else config.yaml's `max_token_budget` (ROADMAP_v4 §177).
    A null in settings.json says nothing, so it cannot lift a cap that
    config.yaml sets: only another number replaces one.
    """
    cap = get_settings().get("max_token_budget")
    return cap if cap is not None else config_schema.current().max_token_budget


def get_project_path() -> Optional[str]:
    """The RESOLVED project path this session was initialized against.

    ROADMAP_v2 §21b (M12/D25): a project-scoped memory is keyed to "the
    same resolved project path the workspace-trust store uses", so there
    has to be exactly one answer to "which project" across trust, config
    and memory. This is it -- the realpath already computed at
    initialize() time, not a fresh resolution that could differ.

    None before initialize(), matching every other getter here. A caller
    that gets None has no project to scope to, which memories/manager.py
    treats as "global memories only" rather than as "show everything":
    guessing a project would surface another one's facts.
    """
    if _state is None:
        return None
    return _state["project_path"]


def get_skill(name: str) -> Optional[SkillDef]:
    if _state is None:
        return None
    return _state["skills"].get(name)


def get_agent(name: str) -> Optional[AgentDef]:
    """None before initialize() or for an unknown name -- see
    get_agents(). AgentManager (§18) is the consumer."""
    if _state is None:
        return None
    return _state["agents"].get(name)


def context_for_agent(agent: Optional[AgentDef]) -> Optional[str]:
    """AGENTS.md is opt-in per agent (use_project_context), so no agent
    (or an agent without the flag) never pays its token cost. Untrusted
    projects have context=None regardless."""
    if _state is None or agent is None or not agent.use_project_context:
        return None
    return _state["context"]


def skill_catalog_text(active: Optional[list] = None) -> str:
    """Frontmatter-only catalog for system prompt injection. Bodies are
    deliberately absent -- the model requests them via load_skill.
    Empty string when uninitialized or when no skills exist, so prompt
    assembly is a no-op append.

    GROUPED BY CATEGORY (§19 K4). Uncategorised skills come first, then
    categories alphabetically, so a flat catalog reads exactly as it did
    before any category folder existed.

    `active` names skills whose full body is already pinned into this
    prompt (§19 K1). They are MARKED rather than omitted: dropping them
    would make the catalog disagree with `/skill`'s listing, and leaving
    them unmarked invites the model to spend a turn calling load_skill for
    text it can already read.
    """
    if _state is None or not _state["skills"]:
        return ""
    active_set = set(active or ())
    lines = [
        "## Available skills",
        "The skills below are available in this session. Only their "
        "summaries are listed here; call the load_skill tool with a "
        "skill name to view a skill's full instructions before "
        "following one.",
    ]
    by_category: dict = {}
    for name in sorted(_state["skills"]):
        skill = _state["skills"][name]
        by_category.setdefault(skill.category, []).append(skill)
    # "" sorts before any real category name, which is the order wanted:
    # uncategorised first, then categories alphabetically.
    for category in sorted(by_category):
        if category:
            lines.append(f"### {category}")
        for skill in by_category[category]:
            suffix = (" [ACTIVE — full text below]"
                      if skill.name in active_set else "")
            lines.append(f"- {skill.name}: {skill.description}{suffix}")
    return "\n".join(lines)


def _catalog_entries(root: str, files: list, shadows=None) -> list:
    """(kind, name, description, reach) for every agent/skill in the
    listing; `reach` is the lines saying where that description goes.

    ROADMAP_v2 §32 A6, #131. The trust prompt's stated criterion is
    written in describe_project_content below -- the files shown
    verbatim are "the ones whose contents change what runs". An
    agent's and a skill's `description` meets it exactly: one `y` lets
    it into system prompts in this project, with no tool call and no
    further consent, and the reason they were left out was that nobody
    had noticed they qualify.

    WHERE EACH ONE GOES, SINCE BATCH 215 (#259, #260, register items
    112 and 113, the owner's wording). The section used
    to say every description entered EVERY system prompt. A skill's is
    listed wherever load_skill is offered; an agent's only if it is
    spawnable, and the project tier's are not unless they say so (§32
    A3/A4); and a definition whose name a harness or user one already
    has never loads at all, D29's precedence being first-wins. Each is
    still LISTED -- the grant covers its bytes, and renaming the other
    makes it live with no new prompt -- but no longer described as
    reaching further than it does. `shadows` is `{kind: {name: tier}}`
    for the tiers above the project.

    PARSED THROUGH _parse_md_file, so what is shown is the NORMALISED
    text -- the same value A5 will put in the prompt, not the raw
    frontmatter. That is the whole point of showing it: a summary
    displaying something other than what gets injected is a worse
    answer than showing nothing, because it invites trust in the
    wrong string. It also means the listing is bounded by
    construction, which is what makes printing it safe at all.

    Runs on UNTRUSTED content by definition, so a file that will not
    parse is reported as unreadable rather than skipped in silence:
    'this file is here and I cannot tell you what it says' is a fact
    the person answering the prompt needs.
    """
    shadows = shadows or {}
    out = []
    for rel in files:
        # §44: the listing is PROJECT-relative now, so the .venastine/
        # prefix is stripped before matching. Matching the raw string
        # would silently describe nothing -- the trust prompt would still
        # render, still list the files, and simply stop saying what any of
        # them would tell the model, which is the half #131 added.
        if not rel.startswith(".venastine/"):
            continue
        parts = rel[len(".venastine/"):].split("/")
        if len(parts) < 2 or parts[0] not in ("agents", "skills"):
            continue
        if not rel.lower().endswith(".md"):
            continue
        kind = parts[0]
        defn = _parse_md_file(os.path.join(root, *parts), kind,
                              "project", limit=_PROMPT_READ_CHARS)
        if defn is None:
            out.append((kind, "/".join(parts),
                        "(could not be read -- see the log)", []))
            continue
        out.append((kind, defn.name, defn.description,
                    _reach(kind, defn, shadows.get(kind, {}))))
    return out


def _reach(kind: str, defn, shadowed_by: dict) -> list:
    """Where a project definition's description goes, as the lines the
    trust prompt prints under it (#259, #260)."""
    tier = shadowed_by.get(defn.name)
    if tier is not None:
        owner = ("the harness's own" if tier == "harness"
                 else "your own (user configuration)")
        return [f'shadowed by {owner} "{defn.name}", which is what loads;',
                "this file is used only if that one goes away"]
    if kind == "skills":
        return ["listed wherever load_skill is offered"]
    if defn.spawnable:
        return ["spawnable: listed wherever spawn_subagent is offered"]
    return ["not spawnable: in no system prompt; /agent can still pick it"]


def _shadowing_names(project_path: str) -> dict:
    """`{kind: {name: tier}}` for the tiers that win over the project's,
    harness first, in `_discover`'s own order and with its own parser, so
    the trust prompt and the loader cannot disagree about which loads."""
    out: dict = {}
    for kind in ("agents", "skills"):
        names: dict = {}
        for tier, directory in _tier_dirs(kind, project_path, False):
            if not os.path.isdir(directory):
                continue
            for path, category in _md_files(directory,
                                            recursive=(kind == "skills")):
                defn = _parse_md_file(path, kind, tier, category)
                if defn is not None:
                    names.setdefault(defn.name, tier)
        out[kind] = names
    return out


#: How much of any ONE section of the trust prompt is printed. Enough to
#: recognise what a file is for, short enough that the prompt stays
#: readable -- the whole thing is what a grant covers, not what it prints.
_SECTION_LINES = 60
_SECTION_CHARS = 6000

#: How much of any one file the trust prompt READS. The bounds above are on
#: what is printed; without this one the whole file was held in memory first,
#: however large the project made it. Far above any file a section could show
#: whole, so it is reached only by one that is cut anyway.
_PROMPT_READ_CHARS = 1_000_000


def _prompt_lines(path: str) -> tuple:
    """`(lines, more)`: the start of `path` for the trust prompt, and whether
    the file goes on past what was read."""
    body = read_regular_text(path, limit=_PROMPT_READ_CHARS + 1)
    return (body[:_PROMPT_READ_CHARS].splitlines(),
            len(body) > _PROMPT_READ_CHARS)


def _bounded(source: list, prefix: str, what: str,
             more: bool = False) -> list:
    """`source`'s lines, prefixed and cut to BOTH bounds, with a marker
    naming what was withheld.

    THE CONSENT PROMPT IS THE ONE PLACE A PROJECT'S CONTENT IS SHOWN TO
    SOMEONE WHO HAS NOT TRUSTED IT YET (D17), so how long it is must not
    be the project's choice. Every section goes through here (A54) --
    the file listing, the hub, the two JSON files and the catalog --
    because capping some of them leaves the prompt exactly as floodable
    and the cap stops being worth having.

    TWO BOUNDS, NOT ONE, AND THE PAIR IS THE POINT. §44 gave the hub a
    LINE bound alone, and measured against it: a 2 MB AGENTS.md written
    as one line printed all 2 MB in four lines, and twenty 100 KB lines
    printed 2 MB from inside the cap. A char bound alone fails the other
    way -- 30,000 short lines are 2.4 MB of prompt. The two JSON files
    had neither bound: 2 x 2.2 MB rendered as 4.5 MB in 30 lines, with
    the `mcp.json` command the section exists to show sitting at
    99.9994% of the way in.

    THE NUMBERS ARE MEASURED AGAINST THE LARGEST LEGITIMATE SHAPES
    rather than picked. A five-server pretty-printed `mcp.json` is 54
    lines and 923 characters; a realistic `settings.json` is 14 and 264;
    this project's own AGENTS.md is 4,033 characters in its first 60
    lines. All three render whole, which is what keeps the marker
    meaningful on the files where it does appear.

    THE MARKER IS NOT A COURTESY. A cut nobody is told about turns a
    bounded prompt into one that misrepresents what it covers, and the
    grant is over the whole file either way -- which is why the sentence
    says so rather than stopping at an ellipsis.

    `more` says the file goes on past `source` (`_prompt_lines`), so the
    marker's counts are a least and it says that too.
    """
    shown: list = []
    used = 0
    hidden_chars = 0
    for line in source:
        if len(shown) >= _SECTION_LINES or used >= _SECTION_CHARS:
            hidden_chars += len(line)
            continue
        room = _SECTION_CHARS - used
        if len(line) > room:
            # CUT WITHIN THE LINE rather than dropping it whole. A file
            # flooded on one enormous line has exactly one line, and it
            # is the line the section exists to show.
            shown.append(line[:room] + "…")
            used += room
            hidden_chars += len(line) - room
            continue
        shown.append(line)
        used += len(line)
    out = [prefix + line for line in shown]
    hidden_lines = len(source) - len(shown)
    if more:
        out.append(
            f"{prefix}… more than {hidden_lines} more lines and "
            f"{hidden_chars} more characters of {what} are not shown here: "
            f"it is too long to read whole for this prompt. Trust covers "
            f"the whole file, not the part printed.")
    elif hidden_lines or hidden_chars:
        # Always plural. The grammar is a blemish; a marker whose wording
        # depends on the count is one a test can match by luck.
        out.append(
            f"{prefix}… {hidden_lines} more lines and {hidden_chars} more "
            f"characters of {what} are not shown here. Trust covers the "
            f"whole file, not the part printed.")
    return out


def describe_project_content(project_path: str) -> str:
    """Human-readable summary shown in the trust prompt, so approving
    trust is an informed decision -- a project's settings can choose the
    provider and multiply pipeline cost by turning on ensemble_mode over
    config.yaml's roster (#213: ensemble_n is ignored), and an agent's
    or a skill's description can reach the system prompt (#131) --
    where, each entry says (#259, #260).

    EVERY SECTION IS BOUNDED, through `_bounded` above (A54, batch 155).
    Two of the four used to be pasted whole and the hub was bounded on
    one axis of two, which let a cloned project decide how long its own
    consent screen was."""
    root = workspace_trust.venastine_dir(project_path)
    files = workspace_trust.content_files(project_path)
    lines = [f"Project content ({os.path.realpath(project_path)}):"]
    # THE LISTING ITSELF IS BOUNDED TOO. `content_files()` is unchanged
    # and still returns every covered path -- the hash and
    # workspace_trust's "the loader must read no file the trust listing
    # omits" invariant are about that function, not about this rendering.
    # What is bounded is what the PROMPT prints, and 20,000 padding files
    # under .venastine/ were 20,001 lines of it.
    lines += _bounded(files, "  - ", "the file listing")

    # §44. The hub is shown VERBATIM, and it is the strongest instance of
    # this function's own stated criterion -- "the ones whose contents
    # change what runs". settings.json picks a provider and mcp.json names
    # a command; AGENTS.md is prose that goes into the system prompt of
    # every opted-in agent, which is the plainest form of "tells the model
    # what to do" this prompt can be asked to cover. Bounded to the first
    # few lines because a project's context document is not small and an
    # unbounded paste is a prompt nobody reads to the end of.
    hub = os.path.join(os.path.realpath(project_path),
                       workspace_trust.PROJECT_CONTEXT_FILENAME)
    if os.path.exists(hub):
        # Every read in this function is of content nobody has consented
        # to yet, so each is regular-files-only (batch 219, #214): a hub
        # linked to /dev/zero would otherwise be read until memory ran out.
        try:
            begins, more = _prompt_lines(hub)
        except (OSError, UnicodeDecodeError) as e:
            lines.append(
                f"{workspace_trust.PROJECT_CONTEXT_FILENAME}: could not be "
                f"read ({e})")
        else:
            lines.append(
                f"{workspace_trust.PROJECT_CONTEXT_FILENAME} would enter "
                f"every opted-in agent's system prompt; it begins:")
            lines += _bounded(
                begins, "  | ",
                workspace_trust.PROJECT_CONTEXT_FILENAME, more)

    # settings.json and mcp.json are shown VERBATIM, the rest by name.
    # These two are the ones whose contents change what runs: settings can
    # pick the provider and multiply pipeline cost by turning on
    # ensemble_mode (ensemble_n is ignored; the roster is config.yaml's), and
    # mcp.json names a local command to execute. Approving trust without
    # seeing that command is not an informed decision, which is the whole
    # reason §17 moved project MCP config under .venastine/ instead of
    # leaving it at the project root outside the trust boundary.
    for fname, label in (("settings.json", "settings.json contents:"),
                         ("mcp.json", "mcp.json contents (these commands would run):")):
        path = os.path.join(root, fname)
        if not os.path.exists(path):
            continue
        try:
            begins, more = _prompt_lines(path)
        except (OSError, UnicodeDecodeError) as e:
            # This function runs ONLY for untrusted projects, i.e. content
            # that is adversarial by definition. UnicodeDecodeError is a
            # ValueError, not an OSError, so without it here a UTF-16
            # settings.json kills startup before the trust prompt renders
            # -- including the non-TTY notice and the --trust-project path,
            # making trust ungrantable for that project.
            lines.append(f"{fname}: could not be read ({e})")
            continue
        lines.append(label)
        lines += _bounded(begins, "  | ", fname, more)

    # §32 A6. Shown AFTER the two config files rather than beside the
    # file list, because the list answers "what is here" and this
    # answers "what would it say to the model" -- the same order the
    # two questions are asked in.
    entries = _catalog_entries(root, files,
                               _shadowing_names(project_path))
    if entries:
        lines.append("what each project agent and skill would tell the "
                     "model:")
        # A5 bounds each description at `max_catalog_text_chars` and
        # nothing bounded the NUMBER of them: 3,000 project agents were
        # 1 MB of prompt in 6,002 lines, every entry individually legal.
        rows = []
        for kind, name, description, reach in entries:
            rows.append(f"{kind[:-1]} {name}: {description}")
            rows += [f"    {line}" for line in reach]
        lines += _bounded(rows, "  | ", "the agent and skill descriptions")
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# ---- §45 (SQ6): the scoring knobs -----------------------------------------
# ---------------------------------------------------------------------------
#
# WHY THESE TWO SECTIONS RESOLVE DIFFERENTLY FROM COMPACTION, and it is a
# deliberate amendment rather than an oversight. `effective_compaction`
# RAISES on an incoherent value, because a bad trigger burns real model
# calls on every turn of every conversation. A bad scoring weight costs
# the shape of one number in one report -- and refusing to start a
# ten-pass run over a mistyped weight is the worse failure. So a known key
# with an out-of-range value FALLS BACK to its own default and warns; only
# that one value is discarded, never the whole section.
#
# Unknown KEYS still raise, unchanged. That is a schema question rather
# than a range one, and §14's loud-rejection rule is what makes adding a
# setting a deliberate act.
#
# TOP-LEVEL SECTIONS, not `research.confidence`. `_NESTED_SETTINGS`
# supports exactly one level of nesting and both the validator and the
# cross-tier merge iterate it; deepening that merge is the code path
# review finding F2 already broke once, and these need no new mechanism to
# sit beside `compaction` and `tui`.

# key -> (module attribute it defaults from, validator)
#
# The defaults live BESIDE THE FORMULA rather than in config.yaml: the
# tunable-weights block at the top of confidence_scoring.py documents what
# each number does and why it is that number, and a second copy here is a
# second thing to keep in step. Imported lazily inside the resolver, the
# same shape effective_compaction uses for `config_schema`.
_UNIT = ("a number between 0 and 1", lambda v: isinstance(v, NUMBER_TYPES)
         and not isinstance(v, bool) and 0.0 <= v <= 1.0)
# For a knob the arithmetic divides by.
_UNIT_ABOVE_ZERO = ("a number above 0 and up to 1",
                    lambda v: _UNIT[1](v) and v > 0.0)
_POSITIVE_INT = ("a positive whole number",
                 lambda v: isinstance(v, int) and not isinstance(v, bool) and v > 0)
_NON_NEGATIVE_INT = ("a whole number of 0 or more",
                     lambda v: isinstance(v, int) and not isinstance(v, bool) and v >= 0)

_CONFIDENCE_KNOBS = {
    "grounding_weight_factor": _UNIT,
    "critic_weight_factor": _UNIT,
    "assumption_flag_penalty": _UNIT,
    "non_factual_score_cap": _UNIT,
    "source_quality_floor": _UNIT,
    "authority_full_credit": _UNIT_ABOVE_ZERO,
}

_SOURCE_SCORING_KNOBS = {
    "similarity_floor": _UNIT,
    "similarity_ceiling": _UNIT,
    "authority_adjustment_cap": _UNIT,
    "window_chars": _POSITIVE_INT,
    "max_windows": _POSITIVE_INT,
    "claim_min_chars": _NON_NEGATIVE_INT,
    "top_k": _POSITIVE_INT,
    "venue_weight": _UNIT,
    "citation_weight": _UNIT,
    "author_weight": _UNIT,
    "h_saturation": _POSITIVE_INT,
    "min_cohort_size": _POSITIVE_INT,
    "min_citation_age_days": _NON_NEGATIVE_INT,
}


def _confidence_defaults() -> dict:
    """config.yaml's `confidence_*` values, under settings.json's names."""
    cfg = config_schema.current()
    values = {key: getattr(cfg, f"confidence_{key}")
              for key in _CONFIDENCE_KNOBS}
    return {
        **values,
        # A claim with no verdict at all is worth nothing. JSON and YAML have
        # no word for that key, so it is not a setting.
        "grounding_weights": {**cfg.confidence_grounding_weights.model_dump(),
                              None: 0.0},
        "tier_thresholds": cfg.confidence_tier_thresholds.model_dump(),
    }


def _source_scoring_defaults() -> dict:
    cfg = config_schema.current()
    return {
        "similarity_floor": None,     # None means "use the per-model table"
        "similarity_ceiling": None,
        "authority_adjustment_cap": cfg.authority_adjustment_cap,
        "window_chars": cfg.source_window_chars,
        "max_windows": cfg.source_max_windows,
        "claim_min_chars": cfg.source_claim_min_chars,
        "top_k": cfg.source_top_k,
        "venue_weight": cfg.scholar_venue_weight,
        "citation_weight": cfg.scholar_citation_weight,
        "author_weight": cfg.scholar_author_weight,
        "h_saturation": cfg.scholar_h_saturation,
        "min_cohort_size": cfg.scholar_min_cohort_size,
        "min_citation_age_days": cfg.scholar_min_citation_age_days,
        # ROADMAP_v4 §177 (CV9). The websites config.yaml gives a score.
        "domain_overrides": config_schema.site_scores(cfg),
    }


def _apply_scalar_knobs(values, supplied, knobs, section, warn):
    """Overlay `supplied` onto `values`, dropping what does not validate.

    PER KEY, not per section. One mistyped weight must not discard the
    nine beside it that were right -- a user retuning six numbers and
    fat-fingering the seventh should get six retuned numbers and one
    sentence about the seventh, not silently get none of them.
    """
    for key, value in supplied.items():
        if key not in knobs:
            continue
        description, is_valid = knobs[key]
        if is_valid(value):
            values[key] = value
        elif warn:
            logger.warning(
                "%s.%s must be %s, got %r -- using the default %r for this "
                "run.", section, key, description, value, values[key])


def _apply_grounding_weights(values, supplied, warn):
    """`grounding_weights` -- a dict whose KEYS are a closed vocabulary."""
    if not isinstance(supplied, dict):
        if warn and supplied is not None:
            logger.warning("confidence.grounding_weights must be an object, "
                           "got %r -- using the defaults for this run.",
                           type(supplied).__name__)
        return
    merged = dict(values["grounding_weights"])
    for status, weight in supplied.items():
        if status not in GROUNDING_STATUSES:
            if warn:
                logger.warning(
                    "confidence.grounding_weights has an unknown status %r "
                    "-- expected one of %s. Ignored for this run.",
                    status, ", ".join(sorted(GROUNDING_STATUSES)))
            continue
        if _UNIT[1](weight):
            merged[status] = weight
        elif warn:
            logger.warning(
                "confidence.grounding_weights[%r] must be a number between 0 "
                "and 1, got %r -- using the default for this run.",
                status, weight)
    values["grounding_weights"] = merged


def _apply_tier_thresholds(values, supplied, warn):
    """`tier_thresholds` -- three numbers that must STAY ORDERED.

    The relational check `effective_compaction` makes for warning_margin,
    applied to the one relationship here whose breakage is not
    self-correcting: thresholds out of order make a tier unreachable, so a
    claim scoring 0.9 could be published LOW while the table a reader
    consults says HIGH starts at 0.8. Out of order, the whole table falls
    back rather than a single value -- unlike the scalars above, because
    these three are only meaningful together.
    """
    if not isinstance(supplied, dict):
        if warn and supplied is not None:
            logger.warning("confidence.tier_thresholds must be an object, "
                           "got %r -- using the defaults for this run.",
                           type(supplied).__name__)
        return
    merged = dict(values["tier_thresholds"])
    for name, value in supplied.items():
        if name not in merged:
            if warn:
                logger.warning(
                    "confidence.tier_thresholds has an unknown tier %r -- "
                    "expected one of %s. Ignored for this run.",
                    name, ", ".join(merged))
            continue
        if _UNIT[1](value):
            merged[name] = value
        elif warn:
            logger.warning(
                "confidence.tier_thresholds[%r] must be a number between 0 "
                "and 1, got %r -- using the defaults for this run.",
                name, value)

    ordered = [merged.get(name) for name in ("HIGH", "MEDIUM", "LOW")]
    if not (ordered[0] > ordered[1] > ordered[2]):
        if warn:
            logger.warning(
                "confidence.tier_thresholds must descend HIGH > MEDIUM > LOW, "
                "got %s -- using the defaults for this run. Out of order, a "
                "tier becomes unreachable and a published tier stops matching "
                "the table that defines it.", merged)
        return
    values["tier_thresholds"] = merged


def effective_confidence(warn: bool = False) -> dict:
    """Pass 5's constants, as they are actually in force.

    config default (from confidence_scoring's own tunable block) -> user
    settings.json -> trusted project settings.json. Nearest wins, the
    precedence the rest of the config system uses.

    RESOLVED ONCE PER RUN by the caller, never per claim: score_claim is a
    pure function and stays one, the warnings are said once rather than
    once per claim (`effective_compaction`'s `warn=True` gating, for its
    reason), and a run's numbers cannot change halfway through.
    """
    values = _confidence_defaults()
    supplied = get_settings().get("confidence") or {}
    if warn and "disagreement_penalty_factor" in supplied:
        logger.warning(
            "Ignoring confidence.disagreement_penalty_factor: a claim most "
            "ensemble candidates did not assert is sent to Pass 6a/6b to be "
            "checked now, and nothing is subtracted for it (ROADMAP_v3 §90). "
            "Remove the key from settings.json.")
    _apply_scalar_knobs(values, supplied, _CONFIDENCE_KNOBS, "confidence", warn)
    _apply_grounding_weights(values, supplied.get("grounding_weights"), warn)
    _apply_tier_thresholds(values, supplied.get("tier_thresholds"), warn)
    return values


def effective_source_scoring(warn: bool = False) -> dict:
    """§45's scoring knobs, as they are actually in force.

    `similarity_floor` / `similarity_ceiling` default to None, meaning
    "use the per-model calibration table". A user who sets them is saying
    their embedder's band is not what the table thinks, which outranks a
    table that cannot know about a model shipped after this release --
    `model_windows`' inversion, for its reason.
    """
    values = _source_scoring_defaults()
    supplied = get_settings().get("source_scoring") or {}
    _apply_scalar_knobs(values, supplied, _SOURCE_SCORING_KNOBS,
                        "source_scoring", warn)

    overrides = supplied.get("domain_overrides")
    if isinstance(overrides, dict):
        kept = {}
        for host, score in overrides.items():
            if isinstance(host, str) and host and _UNIT[1](score):
                kept[host.lower().lstrip(".")] = float(score)
            elif warn:
                logger.warning(
                    "source_scoring.domain_overrides[%r] must be a number "
                    "between 0 and 1, got %r -- ignored for this run.",
                    host, score)
        values["domain_overrides"] = {**values["domain_overrides"], **kept}
    elif overrides is not None and warn:
        logger.warning("source_scoring.domain_overrides must be an object, "
                       "got %r -- ignored for this run.",
                       type(overrides).__name__)

    floor = values["similarity_floor"]
    ceiling = values["similarity_ceiling"]
    if floor is not None and ceiling is not None and floor >= ceiling:
        if warn:
            logger.warning(
                "source_scoring.similarity_floor (%s) must be below "
                "similarity_ceiling (%s) -- falling back to this embedder's "
                "own calibration for this run.", floor, ceiling)
        values["similarity_floor"] = values["similarity_ceiling"] = None
    return values
