"""config_moves.py -- how a value under an old setting name reaches the new one.

ROADMAP_v4 §177 (CV22 to CV24). Until 0.5, `config.yaml` had two switches for
each tool, two for each place a command can run, about twenty names that said
something else than they did, and eleven tables of shipped facts in the
middle of the settings. This module is the one record of what became what.
Four callers read it: the merge an update runs (`config_update`), the reader
(`config_schema.load`), `/config`, where typing an old name finds the new
one, and the message for a name nobody knows.

STDLIB ONLY, and nothing first-party. `config_schema` imports this, and the
merge must be able to at the point where nothing else has loaded.

THE RULES, and each is held by a test:

1. A rename moves the value. A setting that became two gives both of them the
   old value, so nothing changes until somebody changes one.
2. Two switches that made one decision become the word for what they did
   TOGETHER. "Do not ask" with the thing itself switched off was off, and
   stays off: consent is never worked out from half of it.
3. A value that did nothing is named and never switched on.
4. A security value that cannot be read, or that two names disagree about,
   becomes the stricter of the two, and is named.
5. Nothing here raises on a value it does not understand. It is passed along
   for the schema to judge, whose message names the file and the key.

THE MOVES STAY for every 0.x release: people skip versions.
"""

from __future__ import annotations

import dataclasses
from collections.abc import Callable
from typing import Any, Optional

#: `old name -> new name`, where the value is the same.
RENAMED = {
    "model_name": "default_model",
    "default_effort": "effort",
    "max_tokens": "max_output_tokens",
    "max_iterations": "max_steps",
    "max_pipeline_retries": "research_revision_rounds",
    "subagent_review": "research_review",
    "max_json_retries": "research_format_retries",
    "max_granted_tool_calls": "research_max_granted_calls",
    "attended_approval_timeout_s": "approval_wait_s",
    "inert_commands": "read_only_commands",
    "network_host_min_interval_s": "site_request_gap_s",
    "allow_insecure_sandbox_fallback": "host_fallback",
    "sandbox_docker_image": "sandbox_image",
    "sandbox_timeout_seconds": "shell_timeout_s",
    "sandbox_cpu_seconds": "host_cpu_s",
    "sandbox_min_free_disk_mb": "shell_min_free_disk_mb",
    "sandbox_max_disk_growth_mb": "shell_max_disk_growth_mb",
    "sandbox_max_file_mb": "shell_max_file_mb",
    "teardown_budget_s": "shutdown_wait_s",
}

#: `old name -> the new names that each take its value`. `max_read_chars` is
#: one of its own two, so it splits only in a file from before the change:
#: in a newer one it is simply the name for file reads.
SPLIT = {
    "sandbox_memory_mb": ("shell_memory_mb", "tool_compute_memory_mb"),
    "allow_unisolated_host_commands": ("host_inherit_environment",
                                       "host_no_limits"),
    "max_read_chars": ("max_read_chars", "max_tool_output_chars"),
}

#: `new name -> (the switch that turned it on, the one that stopped it
#: asking)`. SSH never had the second: it always asks.
PAIRED = {
    "host_commands": ("allow_host_backend", "auto_approve_host_commands"),
    "wsl_commands": ("allow_wsl_backend", "auto_approve_wsl_commands"),
    "ssh_commands": ("allow_ssh_backend", None),
}

#: The two tables that `tools` replaces.
OLD_TOOL_TABLES = ("tool_permissions", "tool_approvals")

#: The tools whose prompts `shell_approval_mode` decides: `ask` is not a word
#: they take, and they never had a switch in `tool_approvals`.
ASKED_BY_MODE = ("shell", "shell_background", "shell_monitor",
                 "shell_interactive")

#: The words, loosest first.
WORDS = ("allowed", "ask", "disabled")

#: Old table of shipped facts -> the field of a `models` entry it became.
MODEL_FACTS = {
    "model_context_windows": "context_window",
    "model_effort_levels": "effort_levels",
    "models_rejecting_sampling_params": "sampling_params",
    "similarity_calibration": "similarity",
    "embedder_prefixes": "embed_prefixes",
}
#: ... and the ones for a model nothing matches, under `models.default`.
DEFAULT_FACTS = {
    "default_effort_levels": "effort_levels",
    "default_similarity_calibration": "similarity",
    "google_thinking_budgets": "google_thinking_tokens",
}
#: Old table of shipped facts -> the part of `sites` it became.
SITE_FACTS = {
    "domain_authority_suffixes": "domains",
    "domain_authority_classes": "classes",
    "scholar_venue_credit": "venues",
}
#: Every table that left for facts.yaml.
FACT_TABLES = (*MODEL_FACTS, *DEFAULT_FACTS, *SITE_FACTS)
DEFAULT_MODEL_ENTRY = "default"

#: Old names nothing replaced. The two vocabularies are fixed in the code, so
#: a file could only ever have broken them.
GONE = {
    "compaction_strategies": "the two strategies are fixed; "
                             "compaction_strategy picks one",
    "todo_statuses": "the three states of a checklist item are fixed",
}

#: ROADMAP_v3 §149: SSH targets moved to `/ssh`. A file from before that can
#: still hold one, and the update keeps it for the launch that imports it.
RETIRED_SSH = {
    "ssh_host": "",
    "ssh_user": "",
    "ssh_port": 22,
    "ssh_identity_file": "",
    "ssh_remote_workspace": "",
    "ssh_host_key": "",
}

#: Which way each moved SECURITY setting tightens, for rule 4.
_STRICTER = {
    "host_fallback": lambda a, b: a and b,
    "host_inherit_environment": lambda a, b: a and b,
    "host_no_limits": lambda a, b: a and b,
    "shell_min_free_disk_mb": max,
    "shell_max_disk_growth_mb": lambda a, b: min(a or b, b or a),
    "shell_max_file_mb": lambda a, b: min(a or b, b or a),
    "read_only_commands": lambda a, b: [x for x in a if x in b],
}


@dataclasses.dataclass(frozen=True)
class Moved:
    """A document under the new names, and what a person should hear."""

    document: dict
    #: `(old name, new name)` for each name that was found, in file order.
    names: tuple = ()
    #: One sentence for each value that did not carry exactly.
    notes: tuple = ()
    #: The retired SSH keys that hold something, by their old names.
    ssh: dict = dataclasses.field(default_factory=dict)


def new_names(old: str) -> tuple:
    """What *old* is called now, or () when it was never a name or still is.

    Dotted names of the two tool tables answer with the tool's own entry.
    """
    table, dot, leaf = old.partition(".")
    if table in OLD_TOOL_TABLES:
        return (f"tools.{leaf}" if dot else "tools",)
    if old in RENAMED:
        return (RENAMED[old],)
    if old in SPLIT and old not in SPLIT[old]:
        return SPLIT[old]
    for name, pair in PAIRED.items():
        if old in pair:
            return (name,)
    if old in MODEL_FACTS or old in DEFAULT_FACTS:
        return ("models",)
    if old in SITE_FACTS:
        return ("sites",)
    return ()


def old_names(new: str) -> tuple:
    """Every name *new* went by before, for the search in `/config`."""
    root = new.partition(".")[0]
    found = [old for old, name in RENAMED.items() if name == new]
    found += [old for old, names in SPLIT.items() if new in names and old != new]
    found += [old for old in PAIRED.get(new, ()) if old]
    if root == "tools":
        found += OLD_TOOL_TABLES
    if root == "models":
        found += [*MODEL_FACTS, *DEFAULT_FACTS]
    if root == "sites":
        found += SITE_FACTS
    return tuple(found)


def is_old_layout(document: dict) -> bool:
    """Whether a whole file is from before the change, rather than a new one
    somebody typed an old name into."""
    return any(table in document for table in OLD_TOOL_TABLES) \
        and "tools" not in document


def word(on: Any, unasked: Any) -> str:
    """What two switches did together, as one word (rule 2). Anything that is
    not a plain true is the stricter answer (rule 4)."""
    if on is not True:
        return "disabled"
    return "allowed" if unasked is True else "ask"


def _tool_words(allow: Any, ask: Any, notes: list) -> dict:
    allow = allow if isinstance(allow, dict) else {}
    ask = ask if isinstance(ask, dict) else {}
    words = {}
    for tool in dict.fromkeys((*allow, *ask)):
        if tool not in allow:
            # Half a pair, typed into a newer file: nothing said it may run.
            continue
        if tool in ASKED_BY_MODE:
            words[tool] = "allowed" if allow[tool] is True else "disabled"
            continue
        words[tool] = word(allow[tool], ask.get(tool, True) is False)
        if words[tool] == "disabled" and ask.get(tool) is True:
            notes.append(
                f"tools.{tool} is disabled. It was also set to ask, which one "
                f"word cannot hold, so choose ask and not allowed if you turn "
                f"it on.")
    return words


def _changed(mine: Any, shipped: Any) -> dict:
    """The entries of a table that differ from the ones it shipped with. One
    that is gone is None, which takes the shipped one away (CV10)."""
    mine = mine if isinstance(mine, dict) else {}
    shipped = shipped if isinstance(shipped, dict) else {}
    changed = {key: value for key, value in mine.items()
               if key not in shipped or shipped[key] != value}
    changed.update({key: None for key in shipped if key not in mine})
    return changed


def _model_entries(document: dict, shipped: dict) -> dict:
    entries: dict = {}
    for table, field in MODEL_FACTS.items():
        if table not in document:
            continue
        mine, theirs = document[table], shipped.get(table)
        if field == "sampling_params":
            # A list of the models that refuse them, so being on it is False.
            mine = dict.fromkeys(mine or (), False)
            theirs = dict.fromkeys(theirs or (), False)
        for model, value in _changed(mine, theirs).items():
            if field == "sampling_params" and value is None:
                value = True
            entries.setdefault(model, {})[field] = value
    for table, field in DEFAULT_FACTS.items():
        if table not in document or document[table] == shipped.get(table):
            continue
        value = document[table]
        if field == "google_thinking_tokens":
            value = _changed(value, shipped.get(table))
        entries.setdefault(DEFAULT_MODEL_ENTRY, {})[field] = value
    return entries


def _site_entries(document: dict, shipped: dict, facts: dict) -> dict:
    parts = {part: _changed(document[table], shipped.get(table))
             for table, part in SITE_FACTS.items() if table in document}
    # A class this release has dropped, and that an entry of yours still
    # names, comes along with the score you had for it (CV10).
    classes = parts.setdefault("classes", {})
    scores = document.get("domain_authority_classes") or {}
    known = facts.get("domain_authority_classes") or {}
    for name in set(parts.get("domains", {}).values()):
        if isinstance(name, str) and name in scores and (
                name not in known or classes.get(name, 0) is None):
            classes[name] = scores[name]
    return {part: entries for part, entries in parts.items() if entries}


def _merge_entries(old: dict, new: Any) -> dict:
    """Entries worked out from an old table, under the ones already there."""
    merged = {key: dict(value) if isinstance(value, dict) else value
              for key, value in old.items()}
    for key, value in (new.items() if isinstance(new, dict) else ()):
        if isinstance(value, dict) and isinstance(merged.get(key), dict):
            merged[key] = {**merged[key], **value}
        else:
            merged[key] = value
    return merged


def upgrade(document: dict, facts: dict,
            shipped: Optional[dict] = None) -> Moved:
    """*document* under the new names. Never raises over a value (rule 5).

    *facts* is facts.yaml as this version ships it. *shipped* is the
    `config.yaml` the document was edited from, when an update still has it:
    the tables are compared with that one, so an entry only this release
    corrected is not mistaken for yours. Without it they are compared with
    *facts*.

    A document that already uses the new names comes back equal, with no
    names and no notes.
    """
    whole = is_old_layout(document)
    was = shipped if shipped is not None else facts
    new: dict = {}
    names: list = []
    notes: list = []
    ssh: dict = {}

    def take(name: str, value: Any, old: str) -> None:
        """One moved value, unless the file also has the new name (rule 4)."""
        names.append((old, name))
        if name not in document:
            new[name] = value
            return
        mine = document[name]
        if mine == value:
            return
        new[name] = _choose(name, mine, value)
        kept = "the stricter value" if name in _SECURITY else f"{name}"
        notes.append(f"config.yaml has both {old} and {name}, which is its "
                     f"name now, with different values. This launch uses "
                     f"{kept}: {_shown(new[name])}. Remove {old}.")

    done = set()
    for key, value in document.items():
        if key in done:
            continue
        paired = next((name for name, pair in PAIRED.items()
                       if key in pair), None)
        if paired:
            switch, unasked = PAIRED[paired]
            done.update(filter(None, (switch, unasked)))
            on, free = document.get(switch), document.get(unasked)
            take(paired, word(on, free), switch if switch in document
                 else unasked)
            if on is not True and free is True:
                notes.append(f"{unasked} was on and did nothing, because "
                             f"{switch} is off. {paired} stays disabled.")
        elif key in OLD_TOOL_TABLES:
            done.update(OLD_TOOL_TABLES)
            words = _tool_words(document.get("tool_permissions"),
                                document.get("tool_approvals"), notes)
            names.append((key, "tools"))
            have = document.get("tools")
            if isinstance(have, dict):
                for tool, theirs in words.items():
                    mine = have.get(tool)
                    if mine is not None and mine != theirs:
                        words[tool] = _stricter_word(mine, theirs)
                        notes.append(
                            f"config.yaml has both {key} and tools for "
                            f"{tool}, with different answers. This launch "
                            f"uses the stricter one: {words[tool]}. Remove "
                            f"{key}.")
                words = {**have, **words}
            new["tools"] = words
        elif key in RENAMED:
            take(RENAMED[key], value, key)
        elif key in SPLIT and (whole or key not in SPLIT[key]):
            for name in SPLIT[key]:
                if name == key:
                    new[name] = value
                else:
                    take(name, value, key)
        elif key in FACT_TABLES:
            pass                                    # all of them, below
        elif key in GONE:
            names.append((key, ""))
            if not whole or (shipped and value != shipped.get(key, value)):
                notes.append(f"{key} is no longer a setting: {GONE[key]}. "
                             f"Remove it.")
        elif key in RETIRED_SSH:
            names.append((key, ""))
            if value != RETIRED_SSH[key]:
                ssh[key] = value
        elif key == "compaction_trigger_tokens" and whole:
            new[key] = "auto"
            if value != (shipped or {}).get(key, 40000):
                notes.append(
                    f"compaction_trigger_tokens was {_shown(value)}, which had "
                    f"no effect in config.yaml. It does now, so it is back at "
                    f"auto: set it again to condense chats at that size.")
        elif key not in new:
            new[key] = value

    tables = [table for table in FACT_TABLES if table in document]
    if tables:
        models = _merge_entries(_model_entries(document, was),
                                document.get("models"))
        sites = _merge_entries(_site_entries(document, was, facts),
                               document.get("sites"))
        for table in tables:
            names.append((table, new_names(table)[0]))
        new["models"] = models
        new["sites"] = {**{part: {} for part in SITE_FACTS.values()}, **sites}
    return Moved(new, tuple(names), tuple(notes), ssh)


_SECURITY = frozenset({*PAIRED, *_STRICTER})


def _stricter_word(one: Any, other: Any) -> Any:
    known = [w for w in (one, other) if w in WORDS]
    return max(known, key=WORDS.index) if known else one


def _choose(name: str, mine: Any, old: Any) -> Any:
    """Which of two values a setting runs on when the file holds both: the
    stricter one for a security setting, else the one under the new name."""
    if name in PAIRED:
        return _stricter_word(mine, old)
    pick: Optional[Callable] = _STRICTER.get(name)
    if pick is None:
        return mine
    try:
        return pick(mine, old)
    except TypeError:
        return mine                                 # the schema will say


def _shown(value: Any) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (list, dict)):
        return f"{len(value)} entries"
    return str(value)
