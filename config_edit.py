"""config_edit.py -- the catalogue behind `/config`, and the writer under it.

WHY THIS IS NOT IN `tui/`. AGENTS.md's rule for §16 is that the TUI is a
SHELL rather than a feature home: anything implemented there is invisible to
the CLI and to the research pipeline, which is why the question tool, the
todo list, `/init` and session summaries are all specified outside it. The
catalogue, the value grammar and the writer are the feature; `/config` is one
surface over them, and a command-line surface can be added later without
moving a line.

WHY IT IS NOT IN `config_schema.py` EITHER. That module is the READER, and it
carries a stated rule that it imports nothing first-party -- `config.py` and
`core/config_loader.py` both sit on top of it, and an edge from there into
`core/` puts the cycle back by a longer route. This module needs that edge:
answering "what outranks this key" means reading `core/config_loader`'s
settings tables. Nothing imports this module except `tui/` and `main.py`, so
the cycle cannot form from this end either.

FOUR RULES, all of them load-bearing.

1. A PROPOSED CHANGE IS VALIDATED AS THE BYTES IT WILL BECOME. `propose()`
   applies the edit, dumps it to text, re-parses THAT
   TEXT with `config_schema`'s own safe reader, and validates the result. Not
   the in-memory tree: the round-trip parser hands back its own scalar types,
   and what the next launch reads is bytes. Validating anything else would be
   certifying a document nobody will ever load.

2. THE WRITE PRESERVES EVERYTHING IT DID NOT CHANGE. `config.yaml` is 845
   lines, of which roughly 600 are the comments that say what each value does
   and which keys are AUTHORITY. A dump through `typ="safe"` would erase all
   of them, so the round-trip parser is configured here to reproduce this
   file exactly -- measured, byte for byte -- and a one-value change comes
   out as a one-line diff.

   NOR ANYTHING SAVED SINCE IT READ THE FILE (ROADMAP_v3 §119, UC1 and
   UC2). Every writer works on the whole document and writes the whole of
   it back, so `write()` refuses a file that no longer holds the text the
   change was built from, and `commit()` builds the change again on the
   file as it is now. The case that needed it is `/config`'s confirmation,
   which waits on a person for as long as they take.

3. NOTHING HERE APPLIES A CHANGE TO A RUNNING PROCESS. `config.py` binds at
   import and `security/posture.py` depends on that (UN1); `tools/builtin/
   shell.py` validates the approval mode at ITS import. A reload would leave
   the frozen posture disagreeing with the file it came from. So the writer
   writes, and `RestartRequest` is how the change reaches a process that will
   read it.

4. THE AUTHORITY KEYS ARE MARKED, NOT BLOCKED (batch 84). `config_schema.
   HARNESS_AUTHORITY_KEYS` used to mean "no in-session surface may write
   this". It now means "no UNATTENDED surface may": a settings file still
   cannot reach these keys, nor an environment variable, nor a tool call.
   A person typing at the prompt can, behind a confirmation that names what
   the key permits.

   STATE THE FILE-TOOL HALF ACCURATELY -- this said "the file tools refuse
   the harness install tree" for three batches and they do not. Measured:
   `file_ops._protected_path_error` denies a path carrying a `.venastine`
   SEGMENT and nothing else, so `<install>/config.yaml` comes back allowed.
   What actually holds is weaker and still real: `write` and `edit` ship
   `disabled` in `tools` and cannot be enabled at runtime, and
   `security/protected_paths` makes a workspace overlapping the harness tree
   a startup error -- so the install tree is never inside the workspace and
   a write there is approval-gated rather than auto-approved. That module's
   own docstring is why the wording matters: a half-understood control is
   worse than none.
   `AUTHORITY_EFFECT` below is that sentence, per key, and it is the reason
   the gate is not a generic "are you sure".

AND ONE RULE THE REST SERVES (ROADMAP_v4 §177, CV15): every setting can be
found and changed from here without knowing its name and without opening the
file. A list or a table is changed one entry at a time, through the same
`propose` and `commit` as a number.
"""

from __future__ import annotations

import contextlib
import contextvars
import dataclasses
import io
import os
import re
import tempfile
import types
import typing
from typing import Any, Optional

from ruamel.yaml import YAML
from ruamel.yaml.error import YAMLError

import config_catalog
import config_moves
import config_schema

#: What each authority key actually permits, in one sentence, for the
#: confirmation that gates it. NOT a generic "are you sure" -- the whole
#: argument for letting a slash command write these is that the person is
#: told what they are turning on, so a missing entry here is a missing gate.
#: `tests/test_config_edit.py` holds this against HARNESS_AUTHORITY_KEYS.
AUTHORITY_EFFECT = {
    # ROADMAP_v3 §141 (CP3). One write, every security and tool key: the
    # confirmation lists each one it changes under this sentence.
    "preset": (
        "every security and tool key at once. `hardened` turns on each "
        "protection that ships off because it can break a setup, and asks "
        "before every shell command, write and edit; `permissive` turns on "
        "read, write, edit and shell with their sessions, runs a contained "
        "command without asking and lets the agent write .git; `default` "
        "puts the shipped values back. Every key it changes is listed "
        "below."),
    "shell_approval_mode": (
        "how often a shell command stops to ask you. `classified` lets a "
        "decision model run a single contained command without asking "
        "when it passes your thresholds, `contained` runs any "
        "code the agent writes inside the container without asking, and "
        "`never` runs every command the agent writes without asking, "
        "including in a session where untrusted content is already in the "
        "context window."),
    # ROADMAP_v3 §56 (JV8). Each sentence says what moving the key lets
    # through, because the confirmation exists to say that.
    "shell_classifier_style": (
        "which wire the shell classifier speaks. Under `classified`, its "
        "answer decides whether a command runs without asking you."),
    "shell_classifier_url": (
        "which server decides, under `classified`, whether a shell command "
        "runs without asking you. Every command it is asked about is sent "
        "there."),
    "shell_classifier_model": (
        "which model decides, under `classified`, whether a shell command "
        "runs without asking you."),
    "shell_classifier_credential": (
        "which provider entry's key is sent to the shell classifier's URL "
        "with every command it is asked about."),
    "shell_classifier_timeout_s": (
        "how long a shell command waits for the classifier. No answer in "
        "time asks you; it never runs the command."),
    "shell_classifier_on_fail": (
        "what a shell command the classifier fails does: `ask` asks you, "
        "`reject` refuses it without asking."),
    "shell_classifier_min_containedness": (
        "how contained a command must look to the classifier to run "
        "without asking you. Lower lets more through."),
    "shell_classifier_max_risk": (
        "how risky a command may look to the classifier and still run "
        "without asking you. Higher lets more through."),
    "shell_classifier_max_modification": (
        "how much a command may change your project, by the classifier's "
        "judgement, and still run without asking you. Higher lets more "
        "through."),
    "shell_classifier_max_network": (
        "how likely a command may be to use the network, by the "
        "classifier's judgement, and still run without asking you. Higher "
        "lets more through; at 1, a command the harness knows uses the "
        "network may run on the model's word."),
    "plugins_enabled": (
        "whether the plugins you installed load. Their skills and agents "
        "become part of the model's instructions in every project you have "
        "not turned them off in."),
    "plugin_marketplace": (
        "which GitHub repository /plugin install fetches plugins from, and "
        "calls reviewed in its trust modal. What a plugin from there says "
        "becomes part of the model's instructions once you install it."),
    "plugin_tool_isolation": (
        "where a plugin's tools and MCP servers run: in a container of their "
        "own, or as a "
        "process on this computer. As a process, only Linux can hold them "
        "to the access you granted; elsewhere they can read, write and send "
        "anything you can."),
    "host_commands": (
        "whether the agent can choose your native shell, with your files and "
        "network, and whether it asks first. `allowed` runs arbitrary code "
        "on this computer without asking, even when shell_approval_mode is "
        "always, the host fallback included. Anything but `disabled` also "
        "activates host_fallback, host_inherit_environment and "
        "host_no_limits where they are on."),
    "host_fallback": (
        "whether a command that names no backend can run on your machine "
        "when no container runtime answers. Needs host_commands."),
    "host_inherit_environment": (
        "whether commands on your own shell get your environment and PATH, "
        "including possible credentials. Needs host_commands."),
    "host_no_limits": (
        "whether commands on your own shell run without Unix CPU, memory and "
        "file-size limits. Needs host_commands."),
    "wsl_commands": (
        "whether the agent may ask for a command to run in WSL instead "
        "of the container, and whether it asks you first. WSL is not a "
        "sandbox: it reaches this harness's own config and authority files, "
        "has no memory or process limits, and can start Windows programs "
        "with your full authority. `allowed` runs ordinary commands there "
        "without asking under tiered, contained and classified; root "
        "commands still ask."),
    "ssh_commands": (
        "whether the agent may ask for a command to run on the remote "
        "host you configured, instead of the container. That is another "
        "machine this harness cannot inspect: no isolation, no memory or "
        "process limits, and it uses credentials you issued. Nothing "
        "runs there without asking you first."),
    "allow_git_writes": (
        "whether the agent may write the workspace's .git, from the "
        "container and through the file tools. Git runs hooks and the "
        "commands its configuration names on this machine, outside the "
        "sandbox, so a write there can run at your next git command."),
    # ROADMAP_v3 §132 (CH5). Off is the weakening for the first; on is the
    # tightening for the other three, and each says what it breaks.
    "sandbox_no_new_privileges": (
        "whether a setuid program in the container can raise the "
        "privileges of the process that runs it. Off lets a command that "
        "runs as a user become root inside the container."),
    "sandbox_drop_capabilities": (
        "whether root in the container keeps its capabilities. On drops "
        "them all: chown fails, and on a Linux host root can no longer "
        "change your files in the workspace."),
    "sandbox_run_as_user": (
        "whether commands in the container run as root or as you (uid 1000 "
        "on Windows). As you, a file an earlier root command made, the "
        "home folder and the image's site-packages are read-only."),
    "sandbox_read_only_root": (
        "whether a command may change the container's own files. On, only "
        "the workspace and /tmp are writable: installs into the image and "
        "the home folder fail."),
    # ROADMAP_v3 §140 (CD6). The drop and the floor ship on, so off is their
    # weakening; the growth and file caps tighten, and each says what it
    # stops.
    "sandbox_drop_mknod_setfcap": (
        "whether root in the container can make a device node or give a "
        "program file capabilities in the workspace. Off lets a command "
        "leave either for a Linux host to open or run with more privilege."),
    "shell_min_free_disk_mb": (
        "how little free space a disk a command writes to may be left "
        "with before the harness stops the command. 0 lets a command fill "
        "the disk, this harness's own database's included."),
    "shell_max_disk_growth_mb": (
        "how much of a disk one command may use before the harness stops "
        "it. A command that downloads or installs more than this is "
        "stopped part way; 0 sets no limit."),
    "shell_max_file_mb": (
        "how large one file a container or host-fallback command writes "
        "may grow. A program writing a larger one is killed part way, its "
        "file cut at the limit; 0 sets no limit."),
    "sandbox_pass_proxy": (
        "whether, under Podman, a sandbox command with network access gets "
        "this computer's proxy settings. On, the command and the agent can "
        "read them, a user name and password in the address included."),
    "redact_tool_outputs": (
        "whether secrets are stripped from tool output before it reaches "
        "the model and the transcript."),
    # ROADMAP_v3 §142 (LE2, LE4). `ask` is the looser answer for the first;
    # off is the quieter one for the second.
    "file_link_escape": (
        "what read, view_image, write and edit do with a path that is inside "
        "the workspace as written but leads outside it through a link: "
        "`ask` asks you with a warning naming the real file, `refuse` "
        "refuses it without asking."),
    "file_outside_warning": (
        "whether every file-tool prompt about a path outside the workspace "
        "carries a warning, or only one a link leads out of it. Off, a path "
        "you named outside the workspace is asked about with a plain line."),
    # ROADMAP_v3 §143 (HK2). `ask` is the looser answer.
    "file_hook_write": (
        "what write and edit do with a file git runs on this machine at a "
        "commit -- a folder core.hooksPath names, .husky/, "
        ".pre-commit-config.yaml or a lefthook configuration: `ask` asks "
        "you with a warning, `refuse` refuses it without asking."),
    "ensemble_models": (
        "which providers N research passes are sent to. Every entry is a "
        "provider that receives your research content."),
    "critic_model": (
        "which provider the grounding and critic passes are sent to. It "
        "receives the claims and the sources."),
    "fallback_model": (
        "which provider a conversation is sent to when its own provider "
        "stops a reply for its content. It receives everything the first "
        "one was sent."),
    "embedder_model": (
        "which provider claim and source text is sent to for similarity "
        "scoring."),
    "tools": (
        "whether a tool may be called at all, and whether it stops to ask "
        "you. `disabled` is the global floor: no agent, skill or approval "
        "can widen it (D14). `allowed` removes a prompt you would otherwise "
        "see."),
    "read_only_commands": (
        "which commands count as only looking. Each one here can run "
        "without asking under tiered, wherever every argument is inside the "
        "workspace, so a command that can write does not belong."),
    "network_allowed_commands": (
        "which commands get network access inside the sandbox. Each one here "
        "can download and send."),
}

#: The authority keys `/config` writes WITHOUT stopping to confirm. Turning
#: one on shows its `AUTHORITY_EFFECT` sentence as a warning beside the
#: write; turning it off says nothing extra. Everything else about them is
#: any authority key's: no settings file, environment variable or tool call
#: can set one. The owner's choice, key by key
#: (docs/devlog/YahyaHammad/sandbox-proxy-setting.md), so a key is added here
#: by name and never by a rule.
WARNED_KEYS = frozenset({"sandbox_pass_proxy"})

#: config.yaml key -> the settings.json path that outranks it. Declared here
#: rather than derived, because only one of the three sources IS a table:
#: `_COMPACTION_DEFAULTS` maps settings key to field name and is inverted
#: below, while the confidence and source-scoring defaults are hand-written
#: return dicts and the top-level three are resolved in `main.py`. A test
#: holds every name here against the schema and against the loader's known
#: keys, so an added settings key that silently stops matching shows up as a
#: failure rather than as a `/config` that quietly reports the wrong winner.
_SETTINGS_OVERRIDES = {
    "default_provider": "default_provider",
    "default_model": "default_model",
    "effort": "effort",
    "max_token_budget": "max_token_budget",
    "ensemble_mode": "ensemble_mode",
    "authority_adjustment_cap": "source_scoring.authority_adjustment_cap",
    "scholar_venue_weight": "source_scoring.venue_weight",
    "scholar_citation_weight": "source_scoring.citation_weight",
    "scholar_author_weight": "source_scoring.author_weight",
    "scholar_h_saturation": "source_scoring.h_saturation",
    "scholar_min_cohort_size": "source_scoring.min_cohort_size",
    "scholar_min_citation_age_days": "source_scoring.min_citation_age_days",
    # main.py:resolve_review states the precedence in so many words --
    # `research.subagent_review > config.SUBAGENT_REVIEW` -- and this table
    # was missing it, so `/config research_review` (`subagent_review` then)
    # reported nothing outranking a key a settings file silently wins.
    "research_review": "research.subagent_review",
    "research_approval_mode": "research.approval_mode",
    "research_unattended": "research.unattended",
    **{f"confidence_{key}": f"confidence.{key}" for key in (
        "grounding_weight_factor", "critic_weight_factor",
        "assumption_flag_penalty", "non_factual_score_cap",
        "source_quality_floor", "authority_full_credit",
        "grounding_weights", "tier_thresholds")},
    **{f"source_{key}": f"source_scoring.{key}" for key in (
        "window_chars", "max_windows", "claim_min_chars", "top_k")},
    "theme": "tui.theme",
    "animations": "tui.animations",
    "show_thinking": "tui.show_thinking",
    "todo_position": "tui.todo_position",
}


def settings_overrides() -> dict:
    """`{config.yaml key: settings.json path}`, compaction included.

    The seven compaction keys come from `core/config_loader`'s own table
    rather than being retyped, which is the same anti-drift move that table
    was created for: it maps settings key to schema field, so inverting it
    is the whole mapping with no second copy to go stale.
    """
    from core.config_loader import _COMPACTION_DEFAULTS

    merged = dict(_SETTINGS_OVERRIDES)
    for key, field in _COMPACTION_DEFAULTS.items():
        merged[field] = f"compaction.{key}"
    return merged


@dataclasses.dataclass(frozen=True)
class KeyRow:
    """One addressable name in `config.yaml`, as `/config` shows it.

    `name` is what the user types: a top-level key, or an entry of a table --
    `tools.read`, `compaction_target_ratios.3`, `sites.domains.example.org`,
    `models.gpt-4.1.context_window`.

    TWO VALUES, NOT ONE, and keeping them apart is batch 85's whole subject.
    `in_file` is what `config.yaml` says: the thing `/config` edits and the
    thing the next launch will read. `in_session` is what THIS process is
    running, bound at import and never re-read. They start equal for every
    key without an environment variable, and a write here moves the first
    without moving the second.

    One field for both was the defect. `/config` reported the SESSION's
    value everywhere -- the panel's `now`, the `(was ...)` on a write, the
    authority modal -- while writing against the FILE, so a second change to
    the same key in one session reported the value it had at launch as the
    one being replaced. The file was always right; only the reporting drifted,
    and only once someone did what `/config` is for.
    """

    name: str
    kind: str          # "scalar" | "pair" | "words" | "ordered" | "table"
    values: str        # the possible values, as a person reads them
    in_file: Any       # what config.yaml says right now
    in_session: Any    # what this process is running
    authority: bool
    #: The remembered `/model` pair, if the preference store holds one.
    #:
    #: A STORE FACT, not a session claim: it says what the user last chose,
    #: which the session runs only when no flag pinned the launch and the
    #: staleness key still matches -- facts `explain()` (which is told
    #: whether they hold) turns into the authoritative sentence. Set on the
    #: `model_name` row only; every other row carries None. Display-only:
    #: `pending` and every write path ignore it.
    remembered: Optional[tuple[str, str]] = None
    #: The environment variable that beats this key, `$`-prefixed, if any.
    #: STRUCTURED rather than folded into one display string: `pending` and
    #: `explain` both have to READ the variable's name, and a key can be
    #: outranked by a variable AND a settings.json key at once -- `model_name`
    #: is. One field for both meant whichever was found first was the only
    #: one ever reported, and the one that lost was `settings.json
    #: default_model`: the tier that arrives with a directory you cloned.
    environment_variable: Optional[str] = None
    #: The `settings.json` path that beats this key, if any.
    settings_key: Optional[str] = None
    #: True when the field is a string, so typed text is taken VERBATIM
    #: rather than parsed as YAML. Read off the annotation by `describe`,
    #: not recovered from `values` -- see that function.
    takes_text: bool = False
    #: True when the field accepts None, so a word in `NULL_WORDS` clears it.
    nullable: bool = False
    #: The closed list of values this takes, or () when there is none.
    choices: tuple = ()
    #: True for an entry of `models` or `sites`: a person's own, which can be
    #: taken out again.
    removable: bool = False

    @property
    def says(self) -> str:
        """The value in the file, for a line with room for one. A table of a
        person's own entries is counted by entry, not by its parts."""
        if self.name in config_schema.OPEN_TABLES:
            count = sum(len(part or ()) for part in self.in_file.values())
            return f"{count} of your own"
        return shown(self.in_file)

    @property
    def setting(self) -> config_catalog.Setting:
        """The group, level and summary. An entry answers with its table's."""
        return config_catalog.SETTINGS[self.name.partition(".")[0]]

    @property
    def outranked_by(self) -> Optional[str]:
        """Every source that beats this key, for display. None if none do."""
        sources = []
        if self.environment_variable:
            sources.append(f"${self.environment_variable}")
        if self.settings_key:
            sources.append(f"settings.json {self.settings_key}")
        return " and ".join(sources) if sources else None

    @property
    def settable(self) -> bool:
        """Whether a value can be typed for this name. A table is changed
        through its entries, each a row of its own (CV18)."""
        return self.kind != "table"

    @property
    def pending(self) -> bool:
        """Written, and waiting for a restart to take effect.

        NOT simply "the two differ". For the five keys with an environment
        variable the two differ from launch with nothing pending at all --
        the variable won when the file was read and will win again next
        time -- so a difference there says nothing about whether anyone
        changed anything. `outranked_by` already names the variable; this
        asks whether it is actually set.

        Every other key had the two equal at launch by construction, so a
        difference IS a change made since. That is why no snapshot of the
        file is taken at startup: there is nothing a snapshot would know
        that this does not.

        A LIST IS COMPARED BY WHAT IT HOLDS (ROADMAP_v4 §177, CV20). The
        document hands back the list YAML spells where the model may hold
        something else, so equality of the objects would say every list was
        pending from launch.
        """
        if not self.settable:
            return False
        if _comparable(self.in_file) == _comparable(self.in_session):
            return False
        if self.environment_variable:
            return os.environ.get(self.environment_variable) is None
        return True

    @property
    def summary(self) -> str:
        """The one-line description the suggestion panel draws.

        Values first, current second: the panel gives an entry two rendered
        rows and DROPS the rest, so the order is what survives a narrow
        terminal. What someone completing a name needs is what they are
        allowed to type; the value in the file is the useful second half.
        What the setting is FOR is `setting.summary`, which the list `/config`
        opens has the room to show.

        THE FILE'S VALUE, because this panel is an editor and the file is
        what it edits. `pending` is how the running process gets its say in
        the one word that fits; the sentence naming what is still in force
        belongs in `explain()`, which has a whole transcript to write into
        instead of half a row. The last two parts are terse for the same
        reason.
        """
        parts = [self.values, f"now {shown(self.in_file)}"]
        if self.remembered is not None:
            provider, model = self.remembered
            parts.append(f"remembered {provider} | {model}")
        if self.pending:
            parts.append("pending restart")
        if self.outranked_by:
            parts.append(self.outranked_by)
        if self.authority:
            parts.append("authority")
        return " · ".join(parts)


# ---------------------------------------------------------------------------
# ---- Reading and writing the document -------------------------------------
# ---------------------------------------------------------------------------

def _round_trip() -> YAML:
    """The comment-preserving parser, configured to reproduce THIS file.

    Every setting here was measured against `config.yaml` rather than
    chosen: with the four below, a load-then-dump reproduces all 28,177
    bytes exactly, and without any one of them it does not.

      * `preserve_quotes` -- a quoted scalar stays quoted.
      * `indent(sequence=4, offset=2)` -- ruamel's default un-indents a
        list under its key, which moved every entry of the six list-valued
        keys two columns left.
      * the `null` representer -- ruamel writes a None as an EMPTY value,
        so `ensemble_models: null` became `ensemble_models:` and four other
        keys with it. Empty parses back to None, so this is cosmetic, but a
        write that silently reformats five lines it was not asked to touch
        is a write nobody can review.
      * `width` -- the default wraps long scalars at 80 columns, which
        would reflow the URL and the docker image tag.

    `typ="safe"` stays the READ path in `config_schema`, deliberately: that
    is the one that runs at every startup, and safe mode refuses
    `!!python/...` tags outright. This parser exists for the write path
    only, which is what `config_schema._reader` says it is for.
    """
    yaml = YAML(typ="rt")
    yaml.preserve_quotes = True
    yaml.width = 4096
    yaml.indent(mapping=2, sequence=4, offset=2)
    yaml.representer.add_representer(
        type(None),
        lambda representer, data: representer.represent_scalar(
            "tag:yaml.org,2002:null", "null"))
    return yaml


#: The draft that `read_text` and `document` answer from, inside
#: `Draft.reading`, and None everywhere else.
_reading: contextvars.ContextVar = contextvars.ContextVar(
    "config_draft", default=None)


def read_text() -> tuple[str, str]:
    """`(text, newline)` for the live document.

    The newline is carried out and back rather than normalised away. This
    repo is developed on Windows with `core.autocrlf=true`, so a worktree
    copy of a tracked file can be CRLF even though the index is LF and this
    particular file is LF today. ruamel emits `\\n` whatever it read, so a
    write that did not put the convention back would rewrite all 845 lines
    of a CRLF checkout to report a one-line change.
    """
    draft = _reading.get()
    if draft is not None:
        return draft.text, draft.newline
    with open(config_schema.CONFIG_PATH, encoding="utf-8",
                 newline="") as handle:
        raw = handle.read()
    newline = "\r\n" if "\r\n" in raw else "\n"
    return raw.replace("\r\n", "\n"), newline


#: `((path, mtime_ns, size), tree)` for the last document parsed, or None.
_document_cache = None


def document(fresh: bool = False):
    """The live `config.yaml` as a round-trip tree, comments attached.

    CACHED ON THE FILE'S OWN STAMP, because `catalogue()` reads this on
    every keystroke the suggestion panel sees and parsing 845 lines costs
    about 70ms against the 0.7ms everything else in that path costs. A
    `stat` is microseconds, and the document changes about as often as a
    person types a `/config` command.

    `write()` clears the cache outright rather than trusting the stamp, and
    that is not belt-and-braces: `max_tokens: 16000` and `max_tokens: 18000`
    are the SAME SIZE, so mtime would be carrying the whole comparison, and
    two writes inside one filesystem timestamp tick would be invisible. The
    stamp stays for the case `write()` cannot see -- someone editing the
    file in another window while the harness is up.

    `fresh=True` skips it entirely, for a caller that is about to write.
    """
    global _document_cache
    draft = _reading.get()
    if draft is not None:
        return draft.tree
    path = config_schema.CONFIG_PATH
    stamp = None
    if not fresh:
        try:
            status = os.stat(path)
            stamp = (path, status.st_mtime_ns, status.st_size)
        except OSError:
            # Unreadable is `read_text`'s error to raise, with its message.
            stamp = None
        if stamp is not None and _document_cache is not None:
            cached_stamp, tree = _document_cache
            if cached_stamp == stamp:
                return tree

    text, _ = read_text()
    try:
        tree = _round_trip().load(io.StringIO(under_new_names(text)))
    except YAMLError as exc:
        # TRANSLATED, NOT PROPAGATED, and `config_schema.read_document`
        # already chose this shape for the same question one module over.
        # Every reader in this file is reached from a slash command or a
        # keystroke, and a ruamel error derives from `Exception` and
        # nothing narrower -- so the shell either catches everything or
        # catches this. It should catch this.
        #
        # THE DIAGNOSIS IS SOUND RATHER THAN A GUESS: `config.py` reads
        # and validates this file at import, so the process could not
        # have started if it did not parse. If it does not parse now, it
        # has been edited since -- which is the workflow `explain()`
        # recommends in so many words.
        raise ValueError(
            f"{config_schema.CONFIG_PATH} can no longer be parsed "
            f"({exc}). It parsed when this session started, so it has "
            f"been edited since and the edit left it structurally "
            f"broken. Fix the file; the running session is unaffected "
            f"until you relaunch.") from exc
    if stamp is not None:
        # RE-STAT AFTER THE READ. The stamp above was taken BEFORE it, so an
        # external save landing between the two stored the new tree under
        # the old file's stamp -- and the next keystroke's stat then matched
        # it and served a parse of a file that no longer existed in that
        # form. Cheap to close, and a cache that can be one save stale is
        # worse than one that simply misses.
        try:
            after = os.stat(path)
            stamp = (path, after.st_mtime_ns, after.st_size)
        except OSError:
            stamp = None
    if stamp is not None:
        _document_cache = (stamp, tree)
    return tree


def forget_document() -> None:
    """Drop the cached parse. Called by `write()`, and by tests."""
    global _document_cache
    _document_cache = None


def _dump(tree) -> str:
    stream = io.StringIO()
    _round_trip().dump(tree, stream)
    return stream.getvalue()


def _in_file(tree, name: str):
    """What the document says for one addressable name, or `ValueError`.

    THE DOCUMENT CAN DISAGREE WITH THE SCHEMA, and that is not a
    programming error here -- it is the documented workflow. `config.py`
    binds at import and nothing re-reads the file (UN1), while
    `explain()` tells every container row to "Edit it in config.yaml",
    so a hand-edit made mid-session leaves the process holding valid
    values over a file that no longer has the key.

    KeyError AND TypeError, because the file can go two ways and both
    were measured: a deleted or renamed key raises `KeyError`, and a
    table flattened to a scalar (`tool_permissions: off`) raises
    `TypeError: string indices must be integers` from the SECOND
    subscript. Neither is a `ValueError`, which is what the shell
    catches, and neither says which file it is about.

    REPLACES `get_leaf`, which answered the same question with no
    caller anywhere in the repository and would have been a third copy
    of this one.
    """
    try:
        path = config_schema.address(name)
        node = tree
        for part in path:
            node = node[part]
        return node
    except KeyError:
        if path[0] in config_schema.OPEN_TABLES and path[0] in tree:
            # A fact nobody has said anything about yet, which is what most
            # of them are. There is nothing in the file to show.
            return None
        raise ValueError(
            f"{config_schema.CONFIG_PATH} no longer has a key called "
            f"{name}. It had one when this session started, so the file "
            f"has been edited since; relaunch to pick the change "
            f"up.") from None
    except TypeError as exc:
        raise _flattened(name) from exc


def _flattened(name: str) -> ValueError:
    """A table that the file has as one value now."""
    return ValueError(
        f"{config_schema.CONFIG_PATH} can no longer be read for {name}: the "
        f"block it lives in is no longer a table. It was one when this "
        f"session started, so the file has been edited since; relaunch to "
        f"pick the change up.")


def place(tree, name: str, value: Any) -> None:
    """Set a dotted name, keeping the prose that FOLLOWS it. Rule 2's teeth.

    `tree[name] = value` loses comments, in two different ways, and both
    were found by running it rather than by reading ruamel. Each costs the
    user documentation out of their own file, silently, on a write that
    reported itself as a one-line change.

    ONE: THE TEXT AFTER A BLOCK SEQUENCE IS ANCHORED TO ITS LAST INDEX.
    `node.ca.items[5]` on a six-entry list, not the key in the parent. So
    replacing `models_rejecting_sampling_params` took the
    `# Critic and embedder routing` banner and the AUTHORITY note under it
    with it -- six lines. Mutating the node in place does not help; measured.

    TWO: A VALUE THAT CHANGES SHAPE MOVES ITS PARENT'S COMMENT BETWEEN TWO
    SLOTS. For a scalar the following text sits in `ca.items[name][2]`; when
    the value becomes a block mapping ruamel moves it to slot 3 and emits it
    after the block. Going back -- `/config critic_model off` after setting
    a provider -- it writes a scalar again and slot 3 is never emitted, so
    `embedder_model`'s three-line AUTHORITY comment was deleted from the
    file. ruamel handles scalar -> block by itself; this handles the return
    trip, and the leading newline is what makes the result byte-identical to
    the document before the round trip rather than merely comment-complete.
    """
    from ruamel.yaml.comments import CommentedMap, CommentedSeq
    from ruamel.yaml.tokens import CommentToken

    *path, key = config_schema.address(name)
    parent = tree
    for part in path:
        parent = parent[part]
    was = parent.get(key)

    if isinstance(value, (list, dict)):
        new = (CommentedMap(value) if isinstance(value, dict)
               else CommentedSeq(value))
        anchors = getattr(getattr(was, "ca", None), "items", None)
        if anchors and len(new):
            old_keys = (list(was.keys()) if isinstance(was, dict)
                        else list(range(len(was))))
            new_keys = (list(new.keys()) if isinstance(new, dict)
                        else list(range(len(new))))
            if old_keys and old_keys[-1] in anchors:
                new.ca.items[new_keys[-1]] = anchors[old_keys[-1]]
        parent[key] = new
        return

    parent[key] = value
    if not isinstance(was, (list, dict)):
        return
    slot = getattr(getattr(parent, "ca", None), "items", {}).get(key)
    if slot and slot[3]:
        slot[2] = CommentToken("\n" + "".join(tok.value for tok in slot[3]),
                               slot[3][0].start_mark)
        slot[3] = None


class ConfigChanged(Exception):
    """`config.yaml` no longer holds the text a change was built from.

    ROADMAP_v3 §119 (UC2). Not an `OSError`: the shell reads that as "this
    install cannot be written", which would send a person to check a
    directory's permissions over a file someone had just saved.
    """


class KeyMoved(ConfigChanged):
    """The key being changed is one of the things that changed (UC1).

    `now` is what the file holds for it at the check, for the sentence that
    says so.
    """

    def __init__(self, name: str, now: Any) -> None:
        super().__init__(
            f"{name} changed in config.yaml after this change was built")
        self.name = name
        self.now = now


def write(text: str, newline: str = "\n", *, expected: str) -> None:
    """Replace `config.yaml` with `text`, atomically. Raises OSError and
    `ConfigChanged`.

    Temp file plus `os.replace`, which is `json_store.write_json_atomic`'s
    reasoning applied to the one file in this project that is not JSON: a
    truncate-then-write leaves the document empty for the length of the
    write and permanently damaged if the process dies inside it, and THIS
    document is the one without which nothing starts at all.

    Not that function itself, which serialises JSON and would have to grow
    a "or just write these bytes" mode to be shared.

    `expected` IS THE TEXT THE CHANGE WAS BUILT FROM, and it has no default
    (ROADMAP_v3 §119, UC2): a writer reads the document, works on it and
    writes the whole of it back, so anything saved in between was replaced
    without a trace. The file is read once more just before the rename, and
    the write is refused if it no longer holds `expected` with the same
    newline. That narrows the window to the read and the rename. It does not
    close it, since nothing here takes a lock.
    """
    path = config_schema.CONFIG_PATH
    # A UNIQUE NAME, not a fixed `config.yaml.tmp` sibling. Two writers --
    # a `/config` write and the launcher's merge in another process -- raced
    # on the one name, and a failed `os.replace` (a read-only file on
    # Windows, where opening the temp still succeeds) left the leftover in
    # the install tree forever. `_validate_candidate` below already does it
    # this way.
    handle_fd, tmp = tempfile.mkstemp(prefix="config.", suffix=".writing.yaml",
                                      dir=os.path.dirname(path))
    try:
        with open(handle_fd, "w", encoding="utf-8", newline="") as handle:
            handle.write(text.replace("\n", newline))
        if read_text() != (expected, newline):
            raise ConfigChanged(
                "config.yaml changed after this change was built from it")
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass  # the temp file may not exist; the original error is what is raised
        raise
    # See `document()`: a one-value change can leave the size identical, so
    # the stamp alone would not always notice our own write.
    forget_document()


def commit(proposal: Proposal) -> Proposal:
    """Write `proposal` onto `config.yaml` as the file is NOW.

    Returns what was written: `proposal` itself, or the same change built
    again on the file as it is.

    ROADMAP_v3 §119 (UC1). A proposal is built from the file as it was
    read, and `/config`'s confirmation for an authority key then waits on a
    person for as long as they take. Measured on 0.3.31: a hand edit saved
    while it waited was replaced by the document read when it opened. So the
    file is read again here. If it still holds the text the proposal was
    built from, the proposal is written as it is. If it does not, and the
    key still holds what the proposal replaced, the same change is built
    again on the file as it is and validated whole again, and the other edit
    is kept. If the key itself moved, `KeyMoved` and nothing is written: the
    "now" the confirmation showed is no longer true, so what was confirmed
    is not what would happen.

    THE ONE WAY IN for every writer outside the launcher's merge -- `/config`
    and the hosted single-user unlock -- which keeps the merge's own
    decision (fail, and retry at the next launch) its own.

    Raises `KeyMoved`; `ConfigChanged` when the file moves again between
    this read and the write's own check (UC2); `ValueError` when the change
    no longer validates against the file as it is, or the file no longer
    parses or has the key; and `OSError`.
    """
    current = read_text()
    if current != (proposal.base, proposal.newline):
        # A preset's confirmation listed every key it changes, so each of
        # them is the key here too (ROADMAP_v3 §141, CP3): one that moved
        # while it waited makes that list untrue, and nothing is written.
        watched = [proposal.name]
        if proposal.name == config_schema.PRESET_KEY:
            watched.extend(config_schema.PRESET_LEAVES)
        before_tree = _tree_of(under_new_names(proposal.base))
        now_tree = _tree_of(under_new_names(current[0]))
        for name in watched:
            now = _in_file(now_tree, name)
            if now != _in_file(before_tree, name):
                raise KeyMoved(name, now)
        proposal = propose(proposal.name, proposal.after)
    write(proposal.text, proposal.newline, expected=proposal.base)
    return proposal


def _tree_of(text: str):
    """`text` through the parser `propose` used."""
    try:
        return _round_trip().load(io.StringIO(text))
    except YAMLError as exc:
        raise ValueError(
            f"{config_schema.CONFIG_PATH} can no longer be parsed ({exc}), "
            f"so nothing was written over it.") from exc


class _Removed:
    """`REMOVED` as a value: take the entry out of the file."""

    def __repr__(self) -> str:
        return "removed"


#: What a proposal's value is when it takes an entry out of `models` or
#: `sites`, which is how a person's own entry goes back to the shipped fact.
REMOVED = _Removed()


def _entry_text(key: Any, value: Any, indent: int) -> list:
    """`key: value` as block lines, or `- value` when *key* is None."""
    if key is None:
        lines = _dump([value]).rstrip("\n").split("\n")
        lines = [line[2:] if line.startswith("  ") else line for line in lines]
    else:
        lines = _dump({key: value}).rstrip("\n").split("\n")
    return [" " * indent + line if line else line for line in lines]


def _block_entries(lines: list, is_list: bool):
    """`([(leading comments, first line, more lines)], tail)` for the lines of
    a block collection, or None for a layout this does not read."""
    entries: list = []
    comments: list = []
    indent = None
    for line in lines:
        bare = line.lstrip(" ")
        depth = len(line) - len(bare)
        if not bare or (bare.startswith("#")
                        and (indent is None or depth <= indent)):
            comments.append(line)
            continue
        if indent is None:
            indent = depth
        if depth < indent:
            return None
        if depth == indent and (bare.startswith("- ") or bare == "-") is is_list:
            entries.append((comments, line, []))
        elif not entries or (depth == indent and not is_list):
            return None
        else:
            entries[-1][2].extend([*comments, line])
        comments = []
    return entries, comments


def _with_entries(lines: list, was: Any, now: Any, indent: int) -> list:
    """The lines of a block collection holding *was*, as *now*.

    AN ENTRY THAT DID NOT CHANGE KEEPS ITS LINES, comments and spelling
    included, and one that did keeps the comments above it and beside it. The
    order is *now*'s.
    """
    is_list = isinstance(now, list)
    read = _block_entries(lines, is_list) if was else ([], list(lines))
    if read is None or len(read[0]) != len(was):
        # A flow list, or a layout nobody's editor writes. The collection is
        # written out again in the file's own style; what goes with it is a
        # comment INSIDE the collection, and nothing outside it.
        read = ([], [])
    entries, tail = read
    old: list = (list(zip(range(len(was)), was, strict=True)) if is_list
                 else list(was.items()))
    raw = dict(zip([value if is_list else key for key, value in old], entries,
                   strict=False)) if entries else {}
    out: list = []
    for key, value in (enumerate(now) if is_list else now.items()):
        lookup = value if is_list else key
        found = raw.get(lookup) if not isinstance(lookup, dict) else None
        if found is None:
            out += _entry_text(None if is_list else key, value, indent)
            continue
        comments, first, more = found
        out += comments
        if is_list or was[key] == value:
            out += [first, *more]
        elif (isinstance(value, dict) and isinstance(was[key], dict)
                and value and was[key] and more):
            out += [first, *_with_entries(more, was[key], value, indent + 2)]
        else:
            fresh = _entry_text(key, value, indent)
            beside = re.search(r"\s+#[^'\"]*$", first)
            if beside and len(fresh) == 1:
                fresh[0] += beside[0]
            out += fresh
    return [*out, *tail]


def _splice(text: str, name: str, value: Any) -> str:
    """*text* with a list, or an entry of a table, set to *value*.

    LINES, NOT THE ROUND-TRIP TREE, which hangs the comments that FOLLOW a
    collection on its last entry (`place`'s two cases). Adding an entry,
    taking the last one out, and going to or from an empty collection each
    move that anchor a different way. Here the block is found in the text and
    nothing outside it is touched, which is the property itself rather than a
    way back to it. The result is parsed and validated as bytes like any
    other (rule 1).
    """
    root, *path = config_schema.address(name)
    lines = text.split("\n")
    start = next((at for at, line in enumerate(lines)
                  if re.match(re.escape(root) + r"\s*:", line)), None)
    if start is None:
        raise ValueError(f"{config_schema.CONFIG_PATH} no longer has a key "
                         f"called {root}.")
    end = start + 1
    for at in range(start + 1, len(lines)):
        line = lines[at]
        if line[:1] in (" ", "-"):
            end = at + 1
        elif line.strip():
            break
    was = config_schema.parse(text).get(root)
    was = was if isinstance(was, (dict, list)) else {}
    now = _with_value(was, path, value)
    beside = re.search(r"\s#[^'\"]*$", lines[start])
    head = f"{root}:"
    if now:
        body = _with_entries(lines[start + 1:end],
                             was if type(was) is type(now) else type(now)(),
                             now, 2)
    else:
        head, body = f"{root}: {'[]' if isinstance(now, list) else '{}'}", []
    if beside:
        head += beside[0]
    return "\n".join([*lines[:start], head, *body, *lines[end:]])


def _with_value(was: Any, path: list, value: Any) -> Any:
    """A copy of *was* with *path* set to *value*, or taken out."""
    if not path:
        return ([_plain(item) for item in value]
                if isinstance(value, (list, tuple, set, frozenset)) else value)
    key, *rest = path
    now = {**was}
    if rest:
        inner = now.get(key)
        inner = _with_value(inner if isinstance(inner, dict) else {}, rest,
                            value)
        # An entry of `models` with nothing left in it says nothing. The
        # three parts of `sites` stay, since the schema requires them.
        if inner or key in config_schema.SiteFacts.model_fields:
            now[key] = inner
        else:
            now.pop(key, None)
    elif value is REMOVED:
        now.pop(key, None)
    else:
        now[key] = value
    return now


def _plain(value: Any) -> Any:
    return {**value} if isinstance(value, dict) else value


def with_values(text: str, changes: dict) -> str:
    """*text* with every `{name: value}` in *changes* set, comments kept.

    THE ONE WAY A VALUE GETS INTO THIS FILE. A value that replaces a plain
    one goes through the round-trip tree, which keeps its quoting; a list, or
    an entry that is added or removed, is spliced into the lines (`_splice`).
    """
    tree = _tree_of(text)
    spliced = {}
    for name, value in changes.items():
        path = config_schema.address(name)
        if (isinstance(value, (list, tuple)) or value is REMOVED
                or path[0] in config_schema.OPEN_TABLES):
            spliced[name] = value
        else:
            place(tree, name, value)
    if len(spliced) < len(changes):
        text = _dump(tree)
    for name, value in spliced.items():
        text = _splice(text, name, value)
    return text


def under_new_names(text: str) -> str:
    """*text* with every old setting name replaced by what it is now
    (ROADMAP_v4 §177, CV24). The same text when there is none.

    What `/config` shows and edits, so a file somebody typed `max_tokens`
    into reads the way the launch read it, and the next write leaves it with
    one name for each setting. Nothing is written until then.
    """
    if not _OLD_NAME.search(text):
        return text
    try:
        raw = config_schema.parse(text)
    except YAMLError:
        return text                                 # the caller's parse says
    if not isinstance(raw, dict):
        return text
    moved = config_schema.under_new_names(raw)
    if not moved.names:
        return text
    stale = {old for old, new in moved.names if old != new}
    lines, dropping, at = [], False, None
    for line in text.split("\n"):
        key = re.match(r"([A-Za-z_][\w]*)\s*:", line)
        if key:
            dropping = key[1] in stale
        elif line[:1] not in (" ", "-"):
            dropping = False
        if dropping:
            at = len(lines) if at is None else at
            continue
        lines.append(line)
    missing = [name for name in moved.document if name not in raw]
    fresh = [line for name in missing
             for line in _dump({name: moved.document[name]})
             .rstrip("\n").split("\n")]
    at = len(lines) if at is None else at
    text = "\n".join([*lines[:at], *fresh, *lines[at:]])
    changed = {name: value for name, value in moved.document.items()
               if name in raw and raw[name] != value}
    if isinstance(changed.get("tools"), dict):
        changed.update({f"tools.{tool}": value for tool, value
                        in changed.pop("tools").items()})
    for table in config_schema.OPEN_TABLES:
        for entry, fields in (changed.pop(table, None) or {}).items():
            changed.update({f"{table}.{entry}.{leaf}": value
                            for leaf, value in (fields or {}).items()})
    return with_values(text, changed)


#: Any old name at the start of a line: what makes `under_new_names` parse.
_OLD_NAME = re.compile(
    r"^(?:" + "|".join(sorted(
        {*config_moves.RENAMED, *config_moves.OLD_TOOL_TABLES,
         *config_moves.FACT_TABLES, *config_moves.GONE,
         *config_moves.RETIRED_SSH, *config_moves.SPLIT}
        .union(*(filter(None, pair)
                 for pair in config_moves.PAIRED.values()))
        - {"max_read_chars"})) + r")\s*:", re.MULTILINE)


# ---------------------------------------------------------------------------
# ---- Describing a key -----------------------------------------------------
# ---------------------------------------------------------------------------

def shown(value: Any) -> str:
    """A value as `config.yaml` spells it, for a one-line description."""
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, str):
        return value or '""'
    if value is REMOVED:
        return "nothing of your own"
    if isinstance(value, dict) and set(value) == {"provider_name", "model"}:
        return f"{value['provider_name']} {value['model']}"
    if isinstance(value, (list, tuple, frozenset, dict)):
        count = len(value)
        return f"{count} entr{'y' if count == 1 else 'ies'}"
    return str(value)


def _comparable(value: Any) -> Any:
    """A value from the file or from the model, as plain data."""
    if isinstance(value, (list, tuple)):
        return [_comparable(item) for item in value]
    if isinstance(value, (set, frozenset)):
        return sorted(value, key=str)
    if isinstance(value, config_schema.BaseModel):
        return _comparable(value.model_dump(exclude_unset=True))
    if isinstance(value, dict):
        return {key: _comparable(item) for key, item in value.items()}
    return value


def _bounds(metadata) -> dict:
    """`{'gt': 0}` and friends, out of pydantic's constraint objects.

    Read off the metadata rather than off the annotation alias, because the
    alias is erased by the time `model_fields` is built: `PositiveInt` and a
    hand-written `Annotated[int, Field(gt=0)]` are indistinguishable here,
    which is the right outcome -- the description follows the CONSTRAINT, so
    a new range shape needs no entry anywhere in this file.
    """
    out = {}
    for item in metadata:
        for attribute in ("gt", "ge", "lt", "le", "min_length"):
            value = getattr(item, attribute, None)
            if value is not None:
                out[attribute] = value
    return out


def _number_phrase(noun: str, bounds: dict) -> str:
    if bounds.get("ge") == 0.0 and bounds.get("le") == 1.0:
        return f"{noun} from 0 to 1"
    if "ge" in bounds and "le" in bounds:
        # #213's `Port`, and any closed range after it.
        return f"{noun} from {bounds['ge']} to {bounds['le']}"
    if bounds.get("gt") == 0:
        return f"{noun}, above 0"
    if bounds.get("ge") == 0:
        return f"{noun}, 0 or more"
    return noun


@dataclasses.dataclass(frozen=True)
class Shape:
    """What a field may hold, as `/config` treats it."""

    kind: str
    values: str
    takes_text: bool = False
    nullable: bool = False
    choices: tuple = ()


def describe(annotation, metadata) -> Shape:
    """What one field may hold, from the schema's own annotation.

    The phrasing is generated rather than written down per key, and that is
    the point: `config.yaml` already carries a comment saying what every
    value DOES, and a second hand-written copy of what it may BE is the copy
    that goes stale. One function for all of them.

    `takes_text`, `nullable` and `choices` ARE FACTS, NOT PHRASING, and they
    are returned rather than re-derived because `parse_value` used to recover
    them by reading the PHRASING back -- `row.values.startswith("text")` and
    `"null" in row.values`. That made a display string load-bearing for
    parsing: the day a `Literal` gains an option whose first word is `text`,
    that field silently stops being parsed as YAML while the panel still
    offers it a closed vocabulary, with nothing raising. The annotation is
    right here.
    """
    if typing.get_origin(annotation) is typing.Annotated:
        annotation, *more = typing.get_args(annotation)
        metadata = [*metadata, *more]
    origin = typing.get_origin(annotation)
    args = typing.get_args(annotation)
    bounds = _bounds(metadata)

    if origin is typing.Literal:
        words = tuple(str(a) for a in args)
        return Shape("scalar", " | ".join(words), choices=words)
    if annotation is bool:
        return Shape("scalar", "true | false", choices=("true", "false"))
    if annotation is int:
        return Shape("scalar", _number_phrase("whole number", bounds))
    if annotation is float:
        return Shape("scalar", _number_phrase("number", bounds))
    if annotation is str:
        return Shape("scalar", "text, not empty" if bounds.get("min_length")
                     else "text", takes_text=True)
    if origin is typing.Union or origin is types.UnionType:
        nullable = type(None) in args
        inner = [describe(a, ()) for a in args if a is not type(None)]
        if len(inner) == 1 and typing.get_origin(
                next(a for a in args if a is not type(None))) is dict:
            return Shape("pair", "<name>, or <PROVIDER> <name>, or off",
                         nullable=True)
        if len(inner) == 1 and inner[0].kind == "ordered":
            return dataclasses.replace(
                inner[0], nullable=nullable,
                values=f"{inner[0].values}, or off")
        return Shape(
            "scalar",
            ", or ".join([shape.values for shape in inner]
                         + (["null"] if nullable else [])),
            takes_text=all(shape.takes_text for shape in inner),
            nullable=nullable)
    if origin is list:
        return Shape("ordered", "a list")
    return Shape("table", "a table")


# ---------------------------------------------------------------------------
# ---- The catalogue --------------------------------------------------------
# ---------------------------------------------------------------------------

def catalogue(remembered_pair: Optional[tuple[str, str]] = None) -> list[KeyRow]:
    """Every addressable name, in `config.yaml`'s own order.

    FILE ORDER, not alphabetical, and it is worth saying why: the schema
    declares its fields in the order the file writes them, under the same
    section banners, so browsing the panel walks the document. Alphabetical
    would interleave the sandbox with the scholar lookup and put
    `compaction_*` in front of the model the harness runs on.

    A table is expanded as well as listed (ROADMAP_v4 §177, CV18): `tools`
    one row for each tool, a fixed table one for each of its entries, and
    `models` and `sites` one for each thing the person has said. The table
    keeps a row of its own ahead of them, so that asking for it by name
    explains it.

    BOTH VALUES COME FROM HERE: the file's, parsed through the cached
    document, and the session's, off the model bound at import. See
    `KeyRow` for why one of them was not enough. `remembered_pair` is the
    `/model` store's whole pair, or None; it is carried on the
    `default_model` row's `remembered` field and changes nothing else.
    """
    config = config_schema.current()
    tree = document()
    authority = config_schema.HARNESS_AUTHORITY_KEYS
    overrides = settings_overrides()
    environment = {key.lower(): variable
                   for key, variable in config_schema.ENV_OVERRIDES.items()}

    rows = []
    for name, field in config_schema.HarnessConfig.model_fields.items():
        shape = _SHAPES.get(name) or describe(field.annotation, field.metadata)
        in_file, in_session = _in_file(tree, name), getattr(config, name)
        rows.append(KeyRow(
            name=name,
            kind=shape.kind,
            values=shape.values,
            in_file=in_file,
            in_session=in_session,
            authority=name in authority,
            # EVERY SOURCE, not the first one found. An `if/elif` reported
            # the model as outranked by `$AGENT_MODEL` and never mentioned
            # `settings.json default_model` -- the tier that arrives with a
            # directory you cloned, and the one a person most needs told
            # about.
            environment_variable=environment.get(name),
            settings_key=overrides.get(name),
            takes_text=shape.takes_text,
            nullable=shape.nullable,
            choices=shape.choices,
            remembered=(remembered_pair if name == "default_model" else None)))
        for entry in _entry_names(name, in_file, in_session):
            rows.append(_entry_row(entry, tree, config))
    return rows


#: Shapes that are the setting's own and not its type's. Both command lists
#: are lists of words in any order; the rest are lists whose order counts.
_SHAPES = {
    "read_only_commands": Shape("words", "add <command>, or remove <command>"),
    "network_allowed_commands": Shape(
        "words", "add <command>, or remove <command>"),
    "agent_cycle": Shape("ordered", "agent names, in order"),
    "ensemble_models": Shape(
        "ordered", "add <PROVIDER> <model>, remove <model>, or off",
        nullable=True),
    "tools": Shape("table", "one word for each tool"),
    "models": Shape("table", "facts about a model, one at a time"),
    "sites": Shape("table", "scores for websites, one at a time"),
}

#: What a field of a `models` entry takes, for the ones whose type says less
#: than a person needs.
_MODEL_VALUES = {
    "effort_levels": "effort levels, in order, or null",
    "similarity": "a floor and a ceiling from 0 to 1, or null",
    "embed_prefixes": "null, or edit it in config.yaml",
    "google_thinking_tokens": "effort=tokens for each one you change",
}


def _entry_names(name: str, in_file: Any, in_session: Any) -> list:
    """The entries of a table that have a row of their own.

    Of a fixed table, the ones this session has, so an entry the file lost is
    said by `_in_file` and not left out. Of `models` and `sites`, the file's.
    """
    if name not in config_schema.ENTRY_TABLES:
        return []
    if name not in config_schema.OPEN_TABLES:
        entries = (in_session if isinstance(in_session, dict)
                   else type(in_session).model_fields)
        return [f"{name}.{entry}" for entry in entries]
    if not isinstance(in_file, dict) or not all(
            leaves is None or isinstance(leaves, dict)
            for leaves in in_file.values()):
        raise _flattened(name)
    return [f"{name}.{entry}.{leaf}" for entry, leaves in in_file.items()
            for leaf in (leaves or ())]


def _entry_row(name: str, tree, config) -> KeyRow:
    """The row for one entry of a table, there yet or not."""
    path = config_schema.address(name)
    root = path[0]
    node: Any = getattr(config, root)
    for part in path[1:]:
        node = (node.get(part) if isinstance(node, dict)
                else getattr(node, str(part), None))
    in_file = _in_file(tree, name)
    if root == "sites":
        if path[1] == "domains":
            shape = Shape("scalar", "a kind of site ("
                          + ", ".join(sorted(_site_classes(config)))
                          + "), or a score from 0 to 1, or null",
                          nullable=True)
        else:
            shape = Shape("scalar", "number from 0 to 1, or null",
                          nullable=True)
    elif root == "models":
        field = config_schema.ModelFacts.model_fields[path[-1]]
        shape = describe(field.annotation, field.metadata)
        if path[-1] in _MODEL_VALUES:
            shape = dataclasses.replace(
                shape, kind="scalar", values=_MODEL_VALUES[path[-1]])
    elif root == "tools":
        field = config_schema.ToolsModel.model_fields[path[1]]
        shape = describe(field.annotation, field.metadata)
    else:
        shape = Shape("scalar", "number from 0 to 1")
    return KeyRow(
        name=name, kind=shape.kind, values=shape.values, in_file=in_file,
        in_session=node,
        authority=root in config_schema.HARNESS_AUTHORITY_KEYS,
        takes_text=shape.takes_text, nullable=shape.nullable,
        choices=shape.choices,
        removable=root in config_schema.OPEN_TABLES)


def _site_classes(config) -> dict:
    return config_schema.effective_facts(config)["domain_authority_classes"]


def shipped_values() -> Optional[dict]:
    """What `config.yaml` shipped with, by `/config` name, or None when no
    copy is on record: a checkout, or an install that has not been updated
    since it started keeping one. The list then marks nothing as changed."""
    import config_update

    path = os.path.join(config_update.state_dir(config_schema.CONFIG_PATH),
                        config_update.SHIPPED_FILE)
    if config_update._is_checkout(config_schema.CONFIG_PATH):
        return None
    try:
        return config_update.leaves(config_schema.read_document(path))
    except (OSError, ValueError):
        return None


def differs_from(shipped: Optional[dict], row: KeyRow) -> bool:
    """Whether *row* holds something else than it shipped with."""
    if shipped is None:
        return False
    root = row.name.partition(".")[0]
    if row.kind == "table" and row.name == root and root not in shipped:
        # `tools`, `models` and `sites` are kept by entry.
        return any(differs_from(shipped, entry) for entry in
                   catalogue() if entry.name.startswith(f"{root}."))
    if row.name not in shipped:
        return row.removable or root not in shipped
    return _comparable(row.in_file) != _comparable(shipped[row.name])


def pending_changes() -> list:
    """The rows written this session and waiting on a restart."""
    return [row for row in catalogue() if row.pending]


def find(name: str,
         remembered_pair: Optional[tuple[str, str]] = None) -> Optional[KeyRow]:
    """The row called `name`, or None. Exact match, never a prefix.

    CASE-INSENSITIVE, because every key in this file is lowercase and the
    names people arrive with are not: `config.py` publishes them as
    `MAX_TOKENS` and the documentation quotes both spellings. There is no
    ambiguity to protect -- two rows differing only in case cannot exist,
    since the schema's field names are the source of them. Prefix matching
    in `matching()` is folded the same way, so what the panel completes and
    what `find` resolves stay one rule.

    AN OLD NAME FINDS ITS NEW ROW (ROADMAP_v4 §177, CV22), and so does an
    entry of `models` or `sites` that nobody has written yet.
    """
    wanted = name.lower()
    for row in catalogue(remembered_pair):
        if row.name.lower() == wanted:
            return row
    now = config_moves.new_names(wanted)
    if len(now) == 1 and now[0] != wanted:
        return find(now[0], remembered_pair)
    root = wanted.partition(".")[0]
    if root in config_schema.OPEN_TABLES:
        try:
            path = config_schema.address(name)
        except ValueError:
            return None
        if len(path) == 3:
            return _entry_row(name, document(), config_schema.current())
    return None


def search(text: str,
           remembered_pair: Optional[tuple[str, str]] = None) -> list[KeyRow]:
    """Every setting that has all the words of *text* somewhere in its name,
    its old names, its summary or its group (ROADMAP_v4 §177, CV16).

    For the list `/config` opens. The ones whose name has them come first.
    Unlike `matching`, nothing is completed from this, so a word may match
    anywhere.
    """
    words = text.lower().replace("_", " ").split()
    named, told = [], []
    for row in catalogue(remembered_pair):
        name = row.name.lower().replace("_", " ")
        if all(word in name for word in words):
            named.append(row)
            continue
        if "." in row.name:
            continue                    # its table answers for the rest
        old = " ".join(config_moves.old_names(row.name)).replace("_", " ")
        about = " ".join((name, old, row.setting.summary, row.setting.group))
        if all(word in about.lower() for word in words):
            told.append(row)
    return named + told


def matching(prefix: str,
             remembered_pair: Optional[tuple[str, str]] = None) -> list[KeyRow]:
    """Every row whose name starts with `prefix`, in catalogue order.

    Substring would be friendlier and is deliberately not done: the panel
    completes what it draws into the prompt, and a match in the MIDDLE of a
    name completes to something that does not contain what was typed, which
    reads as the harness ignoring the keystrokes.

    Case-folded, for `find`'s reason: typing `MAX_` should offer the same
    rows `max_` does, or the completion and the lookup disagree about what
    the user meant.
    """
    wanted = prefix.lower()
    return [row for row in catalogue(remembered_pair)
            if row.name.lower().startswith(wanted)]


def file_value(name: str) -> Any:
    """What `config.yaml` itself says for `name`. `KeyRow.in_file`'s source.

    Kept as its own function for the callers that want one name without
    building 166 rows to get it.
    """
    return _in_file(document(), name)


def no_such_key(name: str) -> str:
    """The sentence for a name that is no setting. The SSH keys of older
    releases say where a target is kept now (ROADMAP_v3 §149, ST9)."""
    if name.strip().lower() in config_moves.RETIRED_SSH:
        return (f"{name} is no longer a key in config.yaml. /ssh keeps the "
                f"machines you reach over SSH.")
    return f"{name} is not a key in config.yaml."


def explain(name: str, *,
            remembered: Optional[tuple[str, str]] = None,
            cli_pinned: bool = False,
            session_pair: Optional[tuple[str, str]] = None,
            typed: bool = True) -> list[str]:
    """The lines `/config <key>` writes. Plain facts, no styling.

    `typed=False` is the settings editor's: the same facts without the
    entries, which it draws, and without how to type a change.

    HERE RATHER THAN IN THE HANDLER, for AGENTS.md's §16 rule: the terminal
    is a shell, so what there is to SAY about a key is this module's, and
    drawing it is `tui/app.py`'s. It also means the sentences are testable
    without a terminal, which is where every one of them is checked.

    `remembered` is the `/model` store's whole pair, if one is stored;
    `cli_pinned` says a --provider/--model flag named this launch; and
    `session_pair` is the provider/model actually running. All three are
    read only for `default_model` -- the one key whose session value can come
    from somewhere `catalogue()` cannot see -- and default to saying
    nothing, so every existing caller keeps its current sentences.
    """
    row = find(name, remembered)
    if row is None:
        return [no_such_key(name)]

    lines = [f"{row.name}: {row.says}"]
    if row.name.lower() != name.lower():
        lines.insert(0, f"{name} is {row.name} now.")
    name = row.name
    if "." not in name:
        lines.append(f"{row.setting.summary}.")
    lines.append(f"Takes {row.values}.")
    if typed and row.kind in ("table", "words", "ordered"):
        lines.extend(_entries(row.in_file))
    lines.extend(_fact_lines(row))

    if row.pending and _reading.get() is None:
        running = shown(row.in_session)
        if name == "default_model" and session_pair is not None:
            running = f"{session_pair[0]} | {session_pair[1]}"
        lines.append(
            f"Written this session. This one is still running "
            f"{running} and will pick the new value up at the "
            f"next launch.")

    if name == "default_model" and remembered is not None:
        provider, model = remembered
        if session_pair == remembered and not cli_pinned:
            lines.append(
                f"This session is running {provider} | {model}, remembered "
                f"with /model. A /config write here changes the harness "
                f"default, not the remembered choice: it still wins at the "
                f"next launch. Choose again with /model to move it.")
        else:
            lines.append(
                f"A remembered {provider} | {model} is stored, but this "
                f"session is not running it.")
    elif (name == "default_model" and cli_pinned
            and session_pair is not None):
        lines.append(
            f"This launch was pinned with --provider/--model, so this "
            f"session is running {session_pair[0]} | {session_pair[1]}.")

    if row.environment_variable:
        variable = row.environment_variable
        memory_wins = (
            name == "default_model" and remembered is not None
            and session_pair == remembered and not cli_pinned)
        if os.environ.get(variable) is not None:
            if memory_wins:
                lines.append(
                    f"{variable} is set to {shown(row.in_session)}, but the "
                    f"remembered pair above outranks it this session -- only "
                    f"a --provider/--model flag outranks a remembered choice.")
            else:
                lines.append(
                    f"{variable} is set to {shown(row.in_session)}, so that is "
                    f"what this session is using and what the next launch will "
                    f"use too. config.yaml says {shown(row.in_file)}, and a "
                    f"write here changes that rather than what is in force.")
        else:
            lines.append(
                f"{variable} would override this if it were set.")
    if row.settings_key:
        lines.extend(_settings_tier_lines(row))

    # THE WORKSPACE PAIR (TECHNICAL_DEBT 28, batch 111). Two keys, one
    # question between them, and the person reading either is the person
    # about to assume the other. Said HERE rather than only in the launch
    # refusal, because a refusal arrives after the decision and this
    # arrives during it.
    if name in ("workspace_dir", "workspace_is_project"):
        lines.extend(_workspace_pair(name))

    lines.extend(_preset_lines(row.name))

    if row.authority:
        key = authority_key(name)
        lines.append(f"AUTHORITY. This decides {AUTHORITY_EFFECT[key]}")
        lines.append(
            "No settings file, environment variable or tool call can reach "
            "it. " + ("Turning it on here warns you and does not ask first."
                      if key in WARNED_KEYS else
                      "Changing it here asks first."))
    if row.kind == "pair":
        role = PAIR_COMMANDS[name]
        lines.append(
            f"/{role} sets this for the next run without a restart, and is "
            f"remembered per user; this sets the harness default.")
        lines.append(
            f"Set it with: /config {name} <PROVIDER> <name>, or "
            f"/config {name} off")
    elif typed:
        lines.extend(_how_to_set(row))
    return lines


def _how_to_set(row: KeyRow) -> list[str]:
    """The typed form of each editor (ROADMAP_v4 §177, CV18, CV19)."""
    name = row.name
    if row.kind == "words":
        return [f"Change it with: /config {name} add <command>, or "
                f"/config {name} remove <command>"]
    if name == "ensemble_models":
        return [f"Change it with: /config {name} add <PROVIDER> <model>, "
                f"/config {name} remove <model>, or /config {name} off"]
    if row.kind == "ordered":
        return [f"Set it with: /config {name} <first> <second> ..., or add "
                f"and remove one: /config {name} add <name>"]
    if name == "models":
        return ["Set one with: /config models.<model>.<fact> <value>. The "
                "facts are " + ", ".join(config_schema.ModelFacts.model_fields)
                + ". models.default is for a model nothing matches.",
                "Take one of yours out with: /config models.<model>.<fact> "
                "remove"]
    if name == "sites":
        return ["Set one with: /config sites.domains.<website> <kind or "
                "score>, /config sites.classes.<kind> <score>, or /config "
                "sites.venues.<kind of publication> <score>",
                "Take one of yours out with: /config sites.domains.<website> "
                "remove"]
    if row.kind == "table":
        example = next(iter(row.in_file), "") if row.in_file else ""
        return [f"Set one with: /config {name}.<entry> <value>, for example "
                f"/config {name}.{example}"]
    lines = [f"Set it with: /config {name} <value>"]
    if row.removable and row.in_file is not None:
        lines.append(f"Take it out with: /config {name} remove")
    return lines


def shipped_fact(name: str) -> Any:
    """What facts.yaml says for an entry of `models` or `sites`, or None."""
    path = config_schema.address(name)
    if len(path) != 3:
        return None
    facts = config_schema.shipped_facts().model_dump(mode="json")
    root, entry, field = path
    if root == "sites":
        table = next(old for old, part in config_moves.SITE_FACTS.items()
                     if part == entry)
        return facts[table].get(field)
    if entry == config_moves.DEFAULT_MODEL_ENTRY:
        return next((facts[old] for old, part
                     in config_moves.DEFAULT_FACTS.items() if part == field),
                    None)
    table = next((old for old, part in config_moves.MODEL_FACTS.items()
                  if part == field), None)
    if table is None:
        return None
    if field == "sampling_params":
        return False if entry in facts[table] else None
    return facts[table].get(entry)


def _fact_lines(row: KeyRow) -> list[str]:
    if not row.removable:
        return []
    shipped = shipped_fact(row.name)
    if shipped is None:
        return ["The harness ships nothing for it."]
    return [f"The harness ships {_spelled(shipped)}."]


def _spelled(value: Any) -> str:
    if isinstance(value, dict):
        return ", ".join(f"{key} {item}" for key, item in value.items())
    if isinstance(value, list):
        return ", ".join(str(item) for item in value) or "none"
    return shown(value)


def _preset_lines(name: str) -> list[str]:
    """What the preset says about `preset` or one of the keys it covers
    (ROADMAP_v3 §141, CP7), read from the FILE, which is what `/config`
    edits. Nothing for any other key."""
    if (name != config_schema.PRESET_KEY
            and name not in config_schema.PRESET_LEAVES):
        return []
    state = config_schema.preset_state(document())
    base = state.base
    if name == config_schema.PRESET_KEY:
        lines = [f"This config is {state.describe()}."]
        default = config_schema.PRESETS["default"]
        for preset in config_schema.PRESET_NAMES:
            values = config_schema.PRESETS[preset]
            moved = [f"{leaf} {shown(value)}" for leaf, value in values.items()
                     if value != default[leaf]]
            lines.append(f"  {preset}: "
                         + (", ".join(moved) if moved
                            else "the values config.yaml ships with"))
        lines.append(
            f"Writing it writes each of those {len(default)} keys too, and "
            f"an edit to one of them afterwards makes the config custom.")
        return lines
    held = config_schema.PRESETS[base][name]
    now = config_schema.leaf_value(document(), name)
    if now == held:
        return [f"Preset: {base} sets this to {shown(held)}, and config.yaml "
                f"still holds it."]
    return [f"Preset: {base} sets this to {shown(held)}. config.yaml holds "
            f"{shown(now)}, so this config is {config_schema.CUSTOM} (from "
            f"{base}); /config preset {base} puts it back."]


def _settings_tier_lines(row) -> list[str]:
    """Whether a settings.json IS outranking this key, or merely could.

    TECHNICAL_DEBT 12, batch 111. This used to be one sentence -- "a
    project or user settings.json CAN win over whatever is written here"
    -- which is a static possibility stated in a process that knows the
    answer. `core/config_loader.settings_sources()` records which tier
    wrote each setting, so the live case can name the tier and the value
    and leave the reader with nothing to go and check.

    THE OLD SENTENCE IS KEPT for the case where nothing speaks, because
    there it is the whole truth and it is still worth saying: the reason
    this key can be overridden is not visible from the key.

    THE VALUE COMES FROM THE SETTINGS TIER, NOT FROM `row.in_session`, and
    that is a trap worth naming. For a compaction key `in_session` is
    `config.COMPACTION_*` -- what `config.yaml` said, bound at import --
    because the settings merge happens inside `effective_compaction` and
    never reaches the `config` module at all. So the two-values rule this
    module is built on has a third value here, and `in_session` is the
    wrong one of the three to quote in a sentence about what is winning.
    """
    from core import config_loader

    tier = config_loader.settings_sources().get(row.settings_key)
    if tier is None:
        return [f"A settings.json {row.settings_key} key outranks this one, so a project "
                f"or user settings.json can win over whatever is written "
                f"here."]

    whose = {"project": "This project's", "user": "Your"}.get(
        tier, f"A {tier}")
    return [f"{whose} settings.json sets {row.settings_key} to "
            f"{shown(_settings_value(row.settings_key))}, so that is what "
            f"is in force and config.yaml's {shown(row.in_file)} is not. A "
            f"write here does not change it -- the settings file wins "
            f"again at the next launch."]


def _settings_value(path: str) -> Any:
    """What the merged settings hold at a dotted *path*, one level deep.

    One level because `_NESTED_SETTINGS` is one level; a deeper path
    cannot exist, and inventing a general walker for it would be code
    written against a shape the validator refuses.
    """
    from core import config_loader

    settings = config_loader.get_settings()
    section, _, leaf = path.partition(".")
    if not leaf:
        return settings.get(section)
    return (settings.get(section) or {}).get(leaf)


def _workspace_pair(name: str) -> list[str]:
    """What `explain` says about `workspace_dir` / `workspace_is_project`.

    TECHNICAL_DEBT 28. The two keys answer different questions -- where the
    file tools may write, and where the WORK is -- and for one release the
    second question had no key at all, so writing the first and expecting
    both was the obvious mistake to make. These sentences exist to make it
    the unobvious one.

    THE SESSION ANSWERS "is it", THE FILE ANSWERS "what is written", and
    keeping those apart is this module's whole subject (batch 85). `/config
    workspace_is_project true` writes the file and leaves the running
    process exactly where it was until a restart, so a line that read the
    file would tell someone their project had already moved when it had
    not -- in a sentence added to the file that states the rule.

    The session's answer is `derived_values(current())` rather than
    `config.WORKSPACE_DIR_EXPLICIT`, because this module imports no
    first-party name but `config_schema` and that function IS the
    definition of the value; asking it is how these lines cannot drift
    from what `main()` will do.
    """
    row = find("workspace_is_project")
    in_file = bool(row and row.in_file)
    session = config_schema.current()
    now = bool(config_schema.derived_values(session)["WORKSPACE_DIR_EXPLICIT"])
    variable = os.environ.get("AGENT_WORKSPACE") is not None

    if name == "workspace_dir":
        lines = [
            "This is the file tools' root. Whether it is also the PROJECT "
            "-- what workspace trust asks about, which .venastine/ is read, "
            "where /init writes, what memories belong to -- is the separate "
            "question workspace_is_project answers."]
        if now:
            named = ("$AGENT_WORKSPACE" if variable
                     else "workspace_is_project")
            lines.append(
                f"It IS the project in this session, because {named} says "
                f"so, so moving this path moves the work with it.")
        else:
            lines.append(
                "It is NOT the project in this session: nothing named it, "
                "so the project is the directory you launched from. Set "
                "workspace_is_project true to change that.")
        if in_file is not bool(session.workspace_is_project):
            lines.append(
                f"config.yaml now says workspace_is_project: "
                f"{shown(in_file)}, which this session has not picked up. "
                f"The next launch will.")
        return lines

    lines = [
        "True means the workspace above is also the project: workspace "
        "trust, the .venastine/ tier, /init's destination and "
        "project-scoped memories all move to it. Naming AGENT_WORKSPACE "
        "does the same thing; this is the way to say it in the file."]
    if variable:
        lines.append(
            "$AGENT_WORKSPACE is set, so the workspace is already the "
            "project this session whatever this key says. The two are OR'd "
            "-- there is no precedence between them to get wrong.")
    return lines


def _entries(value: Any) -> list[str]:
    """A container's contents, capped, one per line.

    CAPPED because a list can be long and the transcript is a conversation,
    not a pager. The cap says how many are
    not shown rather than trailing off, for the same reason the suggestion
    panel's title counts what it did not draw.
    """
    cap = 12
    if isinstance(value, dict):
        items = [f"  {key}: {shown(item)}" for key, item in value.items()]
    elif isinstance(value, (list, tuple, frozenset)):
        items = [f"  {shown(item)}" for item in value]
    else:
        return []
    if len(items) <= cap:
        return items
    return items[:cap] + [f"  … and {len(items) - cap} more"]


def authority_key(name: str) -> Optional[str]:
    """The authority key `name` belongs to, or None.

    A leaf answers with its TABLE: `tools.shell` is gated because `tools` is,
    and the sentence the confirmation shows is the table's.
    """
    wanted = name.lower()
    now = config_moves.new_names(wanted)
    root = (now[0] if now else wanted).split(".", 1)[0]
    return root if root in config_schema.HARNESS_AUTHORITY_KEYS else None


# ---------------------------------------------------------------------------
# ---- Proposing a change ---------------------------------------------------
# ---------------------------------------------------------------------------

#: The words that mean "no value" wherever `/config` takes one.
#:
#: PUBLIC, and `auto` is in it, because `tui/app._config_set` carried its own
#: copy with `auto` and this one without -- so `/config critic_model auto`
#: cleared the key while `/config default_effort auto` wrote the literal
#: string and was refused by the schema. One word, two behaviours, decided by
#: which branch a key happened to take. The value grammar lives here by this
#: module's own rule; the terminal reads it.
NULL_WORDS = ("null", "none", "off", "clear", "auto")

#: The command that sets each pair key for this user, over config.yaml: the
#: role in core/pipeline_models.py, whose store outranks the key.
PAIR_COMMANDS = {"critic_model": "critic", "embedder_model": "embedder",
                 "fallback_model": "fallback"}


def _unquoted(text: str) -> str:
    """`"x"` and `'x'` mean x, for the fields that take their text verbatim.

    The only way to type an EMPTY string, which is what one shipped value
    is: `scholar_mailto` is `''` in the file, and without this there is no
    way to put it back. Typing `""` would set the two-character string
    `""` -- silently, so the key meant to carry an email address would
    carry a pair of quotes and OpenAlex would be sent them.

    It also covers quoting out of habit, which the verbatim rule would
    otherwise take at its word.
    """
    if len(text) >= 2 and text[0] == text[-1] and text[0] in "\"'":
        return text[1:-1]
    return text


def parse_value(row: KeyRow, text: str) -> Any:
    """Typed text, as the value the schema will be handed.

    THE STRING FIELDS TAKE THEIR TEXT VERBATIM, and that exception is the
    whole reason this is not one `yaml.load` call. `sandbox_image` is
    `docker.io/library/python:3.13-slim`, `scholar_api_url` is a URL and
    `db_path` is a path:
    handing those to a YAML parser asks it to guess, and the day a value
    contains `: ` it would guess "mapping" and the error would talk about a
    dict the user never typed.

    Everything else IS parsed as YAML, so `true`, `0.4`, `18000` and `null`
    mean in the prompt exactly what they mean in the file -- and a value of
    the wrong shape is refused by the schema a moment later, naming the key,
    rather than by a second type system invented here.
    """
    text = text.strip()
    if not text:
        raise ValueError(f"{row.name} needs a value. It takes {row.values}.")
    if row.removable and text.lower() == "remove":
        return REMOVED
    if row.kind in ("words", "ordered"):
        return _parse_list(row, text)
    if row.nullable and text.lower() in NULL_WORDS:
        return None
    field = row.name.rpartition(".")[2]
    if row.name.startswith("models."):
        if field == "effort_levels":
            return [] if text == "[]" else text.replace(",", " ").split()
        if field == "similarity":
            return _band(text)
        if field == "google_thinking_tokens":
            return _pairs(text)
    if row.takes_text:
        return _unquoted(text)
    try:
        return YAML(typ="safe").load(io.StringIO(text))
    except Exception:
        # Unparseable as YAML is still a legal thing to have typed; let the
        # schema be the one that says what was wrong with it.
        return text


def _parse_list(row: KeyRow, text: str) -> Any:
    """`add X`, `remove X`, or the whole list, as the list that makes."""
    now = list(row.in_file or [])
    verb, _, rest = text.partition(" ")
    verb, rest = verb.lower(), rest.replace(",", " ").split()
    if row.nullable and text.lower() in NULL_WORDS:
        return None
    if verb not in ("add", "remove"):
        if row.name == "ensemble_models":
            raise ValueError(f"{row.name} takes {row.values}.")
        if row.kind == "words":
            raise ValueError(
                f"Say what to do with it: /config {row.name} add {text}, or "
                f"/config {row.name} remove {text}.")
        return text.replace(",", " ").split()
    if not rest:
        raise ValueError(f"{row.name} {verb} needs a name after it.")
    if row.name == "ensemble_models":
        if verb == "add":
            if len(rest) != 2:
                raise ValueError(f"Say which provider too: /config {row.name} "
                                 f"add <PROVIDER> <model>.")
            return now + [{"provider_name": rest[0], "model": rest[1]}]
        kept = [entry for entry in now if entry.get("model") != rest[-1]
                or (len(rest) == 2 and entry.get("provider_name") != rest[0])]
        if len(kept) == len(now):
            raise ValueError(f"{' '.join(rest)} is not in {row.name}.")
        return kept or None
    if verb == "add":
        return now + [word for word in rest if word not in now]
    unknown = [word for word in rest if word not in now]
    if unknown:
        raise ValueError(f"{', '.join(unknown)} is not in {row.name}.")
    return [word for word in now if word not in rest]


def _band(text: str) -> dict:
    parts = text.replace(",", " ").split()
    try:
        floor, ceiling = (float(part) for part in parts)
    except ValueError:
        raise ValueError(f"A similarity band is two numbers, the floor and "
                         f"the ceiling, for example 0.25 0.85: got "
                         f"{text}.") from None
    return {"floor": floor, "ceiling": ceiling}


def _pairs(text: str) -> dict:
    pairs = {}
    for part in text.replace(",", " ").split():
        key, equals, value = part.partition("=")
        if not equals or not value.lstrip("-").isdigit():
            raise ValueError(f"Say each one as effort=tokens, for example "
                             f"high=16384: got {part}.")
        pairs[key] = int(value)
    return pairs


def _validate_candidate(candidate: str, name: str, value: Any) -> None:
    """Run `candidate` past the loader as a FILE. Raises ValueError.

    THROUGH THE SEAM, not through a reader assembled here.
    `config_schema.load(path=...)` was built in batch 83 for exactly this
    caller: it validates a candidate on its own terms, with no environment
    overlay and without touching the live cache, because the file is what
    the next launch reads and the environment it will read it under is not
    knowable now. A candidate missing `db_path` is refused here even in a
    shell where `APP_DB_PATH` happens to be set, which is the property that
    makes "this file will start" mean something.

    The temp file sits beside `config.yaml` rather than in the system temp
    directory, so it lands on the same filesystem as the write that may
    follow and cannot be redirected somewhere unwritable by an environment
    variable.

    The message is re-led rather than passed through: the loader names the
    file it was handed, and "config.a7f3.proposed.yaml is not valid" tells
    a person nothing. Everything after that first line -- the key, the
    problem, one line per fault -- is the loader's and is kept verbatim.
    """
    try:
        config_schema.validate_text(candidate, beside=config_schema.CONFIG_PATH)
    except ValueError as exc:
        detail = str(exc)
        _, _, rest = detail.partition("):\n")
        raise ValueError(
            f"{name} = {shown(value)} was refused:\n"
            + (rest or detail)) from None


def _changed_lines(before: str, after: str) -> list:
    """`(line number, old, new)` for what actually moved between two texts.

    ALIGNED, not zipped. `zip(old, new)` assumes the documents stay the same
    length: setting `critic_model` from `null` to a provider pair grows the
    file by two lines, and every line after the edit then pairs against its
    neighbour -- measured at 707 of 847 lines reported as changed for a
    one-line edit. It also stopped at the shorter document, so a change that
    only removes lines under-reported.

    Line numbers are the NEW document's, because what the caller shows is
    the file as it will be.
    """
    import difflib

    old, new = before.split("\n"), after.split("\n")
    changed = []
    matcher = difflib.SequenceMatcher(None, old, new, autojunk=False)
    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        if tag == "equal":
            continue
        for offset in range(max(i2 - i1, j2 - j1)):
            a = old[i1 + offset] if i1 + offset < i2 else ""
            b = new[j1 + offset] if j1 + offset < j2 else ""
            changed.append((j1 + offset + 1, a, b))
    return changed


@dataclasses.dataclass(frozen=True)
class Proposal:
    """A validated change that has not been written yet."""

    name: str
    before: Any
    after: Any
    text: str          # the whole document, as it would be written
    newline: str
    lines: list        # the changed lines, `(number, old, new)`
    base: str          # the document as it was read (ROADMAP_v3 §119)
    #: ROADMAP_v3 §141 (CP3). The other keys this write changes, as
    #: `(name, before, after)`: a preset's, written with its `preset:` line.
    #: Empty for every other key.
    also: tuple = ()


def _preset_changes(tree, name: str, value: Any) -> tuple:
    """`(key, before, after)` for each key a preset moves.

    WRITE-THROUGH (CP3, the owner's choice): `preset: hardened` alone would
    leave the file saying one thing while the launch ran another, so the
    line and the values are written together, in one validated document,
    and the file always says what runs. Only for `preset` itself; any
    other name changes nothing here.
    """
    if name != config_schema.PRESET_KEY:
        return ()
    values = config_schema.PRESETS.get(value)
    if values is None:
        # Not a preset: the schema refuses the value a moment later, naming
        # the key and the three it takes, which is the better sentence.
        return ()
    return tuple((leaf, before, values[leaf])
                 for leaf in config_schema.PRESET_LEAVES
                 if (before := _in_file(tree, leaf)) != values[leaf])


def propose(name: str, value: Any) -> Proposal:
    """Validate `name = value` against the whole document. Raises ValueError.

    THE WHOLE DOCUMENT, not the one field, and that is what makes this worth
    routing through the file at all: `config_schema` carries cross-field
    invariants that a per-field check cannot see -- a compaction strategy has
    to appear in the roster beside it, a similarity band's floor has to be
    under its ceiling, every domain suffix has to name a class that exists.
    Setting one key can break one of those, and the failure belongs here,
    before the write, rather than at the next launch.
    """
    row = find(name)
    if row is None:
        raise ValueError(no_such_key(name))
    name = row.name
    if not row.settable and (name in config_schema.OPEN_TABLES
                             or not isinstance(value, dict)):
        raise ValueError(
            f"{name} holds {shown(row.in_session)}, each set on its own. "
            f"{_how_to_set(row)[0]}")

    text, newline = read_text()
    under = under_new_names(text)
    tree = _tree_of(under)
    also = _preset_changes(tree, name, value)
    if row.settable:
        changes = {name: value}
    else:
        # A fixed table, saved as one change: three thresholds that must stay
        # in order cannot be moved past each other one at a time.
        changes = {f"{name}.{entry}": item for entry, item in value.items()}
    candidate = with_values(
        under, {**changes, **{leaf: after for leaf, _, after in also}})
    _validate_candidate(candidate, name, value)

    changed = _changed_lines(text, candidate)
    # `in_file`, not `in_session`: "was" is about the value this write is
    # REPLACING, which is the document's. The two are the same until the
    # first write of a session, which is why taking the wrong one read as
    # correct for as long as nobody changed two values in one sitting.
    return Proposal(name=name, before=row.in_file, after=value,
                    text=candidate, newline=newline, lines=changed,
                    base=text, also=also)


class Draft:
    """Several changes to `config.yaml`, checked as they are made and
    written once (ROADMAP_v4 §178, GI11).

    Inside `reading()`, everything in this module that reads the file reads
    the draft, so the list, the search, the editors and `propose` show a
    change that nothing has written. Each `set` goes through `propose`, with
    the whole document validated, exactly as a single `/config` write does.
    """

    def __init__(self) -> None:
        self.base, self.newline = read_text()
        self.text = under_new_names(self.base)
        self.tree = _tree_of(self.text)
        self._start = self.tree
        #: `{name: value}`, in the order they were made.
        self.changes: dict = {}
        self._differences: Optional[list] = []

    @contextlib.contextmanager
    def reading(self):
        token = _reading.set(self)
        try:
            yield self
        finally:
            _reading.reset(token)

    def propose(self, name: str, value: Any) -> Proposal:
        with self.reading():
            return propose(name, value)

    def take(self, proposal: Proposal) -> None:
        """Keep *proposal*, which was made on this draft as it is now."""
        self.text = proposal.text
        self.tree = _tree_of(self.text)
        self.changes.pop(proposal.name, None)
        self.changes[proposal.name] = proposal.after
        self._differences = None

    def set(self, name: str, value: Any) -> Proposal:
        proposal = self.propose(name, value)
        self.take(proposal)
        return proposal

    def differences(self) -> list:
        """`(name, before, after)` for what a write would change, one row for
        each thing `/config` has a row for. A value set back to what it was
        is not one."""
        if self._differences is None:
            from config_update import leaves

            was, now = leaves(_plain(self._start)), leaves(_plain(self.tree))
            self._differences = [
                (name, was.get(name), now.get(name))
                for name in dict.fromkeys((*was, *now))
                if was.get(name) != now.get(name)]
        return self._differences

    def touches(self, name: str) -> bool:
        """Whether the draft changes *name*: a setting, an entry of one, or a
        table by one of its entries."""
        return any(changed == name or changed.startswith(f"{name}.")
                   or name.startswith(f"{changed}.")
                   for changed, _before, _after in self.differences())

    def write(self) -> bool:
        """Write the draft, onto the file as it is NOW (ROADMAP_v3 §119,
        UC1). False when there is nothing to change.

        An edit saved to the file meanwhile is kept, and the draft's changes
        are made again on top of it. If it touched one of the same settings,
        `KeyMoved` and nothing is written.
        """
        current = read_text()
        if current != (self.base, self.newline):
            fresh = Draft()
            for name, before, _after in self.differences():
                now = dict(fresh._leaves()).get(name)
                if now != before:
                    raise KeyMoved(name, now)
            for name, value in self.changes.items():
                fresh.set(name, value)
            self.__dict__.update(fresh.__dict__)
        if not self.differences():
            return False
        write(self.text, self.newline, expected=self.base)
        return True

    def _leaves(self) -> list:
        from config_update import leaves

        return list(leaves(_plain(self.tree)).items())


def _plain(tree) -> dict:
    return config_schema.parse(_dump(tree))


def drop_retired(names) -> None:
    """Take the retired SSH keys out of `config.yaml`, once their values are
    a target (ROADMAP_v3 §149, ST9). `under_new_names` leaves them out; this
    writes what it made."""
    unknown = [name for name in names if name not in config_moves.RETIRED_SSH]
    if unknown:
        raise ValueError(f"{', '.join(unknown)} is not a retired key.")
    text, newline = read_text()
    without = under_new_names(text)
    if without != text:
        write(without, newline, expected=text)


# ---------------------------------------------------------------------------
# ---- Asking for a restart -------------------------------------------------
# ---------------------------------------------------------------------------

@dataclasses.dataclass(frozen=True)
class RestartRequest:
    """"Relaunch this harness so a written change takes effect."

    Lives here rather than in `tui/` or `main.py` because both ends need
    it: the TUI exits with one, `main.py` acts on one, and a record they
    both import from a leaf module is cheaper than an edge between them.

    It carries FACTS, not arguments. Which flags express "this thread, this
    model" is `main.py`'s question, and it is the module that owns the
    parser those flags belong to.
    """

    key: str
    thread_id: Optional[str] = None
    provider: Optional[str] = None
    model: Optional[str] = None
