"""
security/posture.py

ROADMAP_v2 §40. The process's security posture, computed ONCE and frozen.

WHY THIS EXISTS, AND WHY IT IS NOT JUST `config`
------------------------------------------------
Every security flag in this project used to be read LIVE, at call time.
`tools/builtin/shell.py` said so in as many words:

    Re-checked per call as well, because a test or a runtime edit can
    change it after this line has run.

That comment describes a test seam and also describes an attack. A single
attribute assignment -- `config.SHELL_APPROVAL_MODE = "never"` -- turned
the shell gate off for the rest of the process, and anything that reaches
arbitrary in-process Python could make it. The module's own history has
the precedent: `tools/builtin/_math_common.py` exists because "an
expression string is code", and its docstring lists the escapes that were
found before the AST allowlist went in.

So the posture is bound once and frozen (UN1). `config.yaml` is still
where a HUMAN writes the value, and the `config.py` constants that
publish it simply stop being what is read at the moment a decision is
made.

WHAT THE GUARANTEE IS, AND IS NOT
---------------------------------
Stated precisely, because a half-understood control is worse than none
(UN4). The posture CANNOT be changed by:

  * any tool call -- nothing writes `config.yaml`, where the values
    live, or `config.py`, which reads them, without an approval prompt:
    both are outside the workspace and `_file_approval_check`
    hard-returns True there. `write` and `edit` are globally denied on
    top of that;
  * `settings.json` at either tier -- the keys are rejected BY NAME, the
    way G7 rejects `shell_approval_mode`, because a project's settings
    beat the user's and arrive with a directory you cloned;
  * an environment variable -- there is none, by design, and SECURITY.md
    says so;
  * model output, or a TUI slash command -- there is no posture command,
    deliberately, because that is the one surface reachable after
    untrusted content is already in the context window.

It CAN be changed by arbitrary in-process Python, which can also rebind
`current` itself. A frozen dataclass raises `FrozenInstanceError` where a
bare `config.X = ...` succeeded; that raises the bar without closing the
class, and pretending otherwise would be the "reads as safety without
being it" failure SECURITY.md already names for the insecure fallback.

ORDERING IS SELF-ENFORCING (UN2)
--------------------------------
`current()` marks the posture bound. `apply_cli()` raises if folding in
the command line would now CHANGE it. So a wrong call order in `main.py`
would be a LOUD startup failure rather than a silently stale posture --
which matters because the failure mode of getting it wrong is a run that
believes it is safer than it is, and that is invisible.

THAT GUARD WAS DORMANT FROM BATCH 142 UNTIL `--preset` (ROADMAP_v3 §141,
CP9). `main.py` called `apply_cli()` with no arguments, so `candidate`
always equalled `_posture` and nothing could fire. `--preset NAME` is the
first launch flag that moves the posture: it writes the preset into
config.yaml, rebinds `config`'s values for the keys it covers, and folds
them in here through `config_fields()`. So on a `--preset` launch that
changes anything, a reader that ran above the `apply_cli` call DOES raise,
which is the guard doing the job it was kept for. On a launch without the
flag the call still passes nothing and the guard still has nothing to
detect -- `test_posture.py`'s source scan (IMPORT time) is the pin there,
and a reader placed inside `main()` above the call is caught only when
the flag is given.

The predicate is "a change after a read", not "a read", and the
difference is not a softening. The guard exists to catch *something acted
on the config-only value*; if the command line produces the posture that
was already read, nobody anywhere saw a wrong value and there is nothing
to catch. Raising on the read alone was the first draft and it was wrong
twice: `tools/builtin/shell.py` validates the approval mode at import, so
every launch died in the guard, and `main()` became un-callable twice in
one interpreter, which the suite does constantly. A guard the tests have
to work around stops being read as a guard.

Never calling `apply_cli()` at all -- a library import, a bare test --
leaves the config-derived default, which is the safe posture.

This module imports `config` and the stdlib and nothing else, per
ARCHITECTURE's rule for `security/`. Note that `config` is now a shim over
`config.yaml` and so pulls in `ruamel.yaml` and `pydantic` transitively --
the rule this sentence states is about what `security/` may NAME, and that
is unchanged: `config` and the stdlib.
"""

from __future__ import annotations

import contextlib
import dataclasses
import os
from collections.abc import Iterator
from dataclasses import dataclass
from typing import Any

import config
from security import hosted

# ---------------------------------------------------------------------------
# ---- The posture ----------------------------------------------------------
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class ClassifierSettings:
    """The `classified` mode's decision model, as launch bound it
    (ROADMAP_v3 §56, JV8).

    Frozen here beside `shell_approval_mode`, and for its reason: every one
    of these is an authority key, and a value bound at import cannot be
    moved by an environment variable or a `config.X = ...` later in the
    process. `core/decision_classifier.py` is what asks the model; this is
    only what it is told. No key: `credential` NAMES the providers.json
    entry, which is read when a request is made and never held.
    """

    style: str = "systemone"
    url: str = ""
    model: str = ""
    credential: str = ""
    timeout_s: float = 10.0
    on_fail: str = "ask"
    # ((metric name, threshold), ...), in core/decision_classifier.METRICS
    # order. A test holds the names and keys below against that table.
    thresholds: tuple = ()

    @property
    def configured(self) -> bool:
        """Whether there is anything to ask. An unconfigured classifier is
        not a launch failure (JV20): every question it would have answered
        asks, which is `tiered`, and `/classifier` and the badge say so."""
        return bool(self.url.strip() and self.model.strip())

    def threshold(self, name: str) -> float:
        for metric_name, value in self.thresholds:
            if metric_name == name:
                return float(value)
        raise KeyError(name)


@dataclass(frozen=True)
class ContainerHardening:
    """The container's own flags, as launch bound them (ROADMAP_v3 §132).

    Each is an authority key: it decides what a command can do INSIDE the
    container, which is the boundary every `contained` answer rests on, so a
    project's settings file must not be able to loosen it. Defaulted to the
    shipped values, which is what a constructor that names none gets.

    `no_new_privileges` and, since ROADMAP_v3 §140 (CD1), `drop_mknod_setfcap`
    ship on: each was measured to break none of an ordinary workflow's
    checks. The other three were measured to break one (CH2-CH4), so they
    are the user's to turn on.
    """

    # `--security-opt no-new-privileges`: a setuid program cannot raise the
    # privileges of what runs it. Measured to break nothing (CH1).
    no_new_privileges: bool = True
    # `--cap-drop ALL`: root in the container loses its capabilities.
    drop_capabilities: bool = False
    # Docker `--user`, Podman `--userns=keep-id`: not root in the container.
    run_as_user: bool = False
    # `--read-only`, with a writable /tmp: the image cannot be changed.
    read_only_root: bool = False
    # `--cap-drop MKNOD --cap-drop SETFCAP` (§140, CD1): root in the
    # container cannot make a device node or give a program file
    # capabilities, the two things it could leave in the workspace for a
    # Linux host to open or run with more privilege. `drop_capabilities`
    # drops both already when it is on.
    drop_mknod_setfcap: bool = True


def hardening_from_config() -> ContainerHardening:
    return ContainerHardening(
        no_new_privileges=bool(config.SANDBOX_NO_NEW_PRIVILEGES),
        drop_capabilities=bool(config.SANDBOX_DROP_CAPABILITIES),
        run_as_user=bool(config.SANDBOX_RUN_AS_USER),
        read_only_root=bool(config.SANDBOX_READ_ONLY_ROOT),
        drop_mknod_setfcap=bool(config.SANDBOX_DROP_MKNOD_SETFCAP),
    )


@dataclass(frozen=True)
class DiskBounds:
    """How much of this machine's disk a command may use (ROADMAP_v3 §140,
    CD3-CD5), as launch bound them.

    Authority keys for `ContainerHardening`'s reason: each bounds what a
    command the user did not watch can do to the machine, so nothing a
    session can write may loosen one. Defaulted to the shipped values.

    Only the floor ships on. It stops a command only while that command is
    taking the last of a disk, which no ordinary workflow does; the other
    two stop ordinary work (a large download, a big install), so they are
    the user's to turn on. Zero turns each off.
    """

    # Stop a command once a disk it writes to has less than this free.
    min_free_mb: int = 1024
    # Stop a command once it has used more than this of a disk since it
    # started.
    max_growth_mb: int = 0
    # No single file a container or host-fallback command writes may grow
    # past this (`--ulimit fsize`, RLIMIT_FSIZE).
    max_file_mb: int = 0


def disk_bounds_from_config() -> DiskBounds:
    return DiskBounds(
        min_free_mb=int(config.SANDBOX_MIN_FREE_DISK_MB),
        max_growth_mb=int(config.SANDBOX_MAX_DISK_GROWTH_MB),
        max_file_mb=int(config.SANDBOX_MAX_FILE_MB),
    )


#: (metric name, config.py name) for the four thresholds. The metric names
#: are core/decision_classifier.METRICS's, re-stated rather than imported
#: for the layering reason in ClassifierSettings' docstring, and pinned.
CLASSIFIER_THRESHOLD_KEYS = (
    ("containedness", "SHELL_CLASSIFIER_MIN_CONTAINEDNESS"),
    ("risk", "SHELL_CLASSIFIER_MAX_RISK"),
    ("modification", "SHELL_CLASSIFIER_MAX_MODIFICATION"),
    ("network", "SHELL_CLASSIFIER_MAX_NETWORK"),
)


def classifier_from_config() -> ClassifierSettings:
    return ClassifierSettings(
        style=config.SHELL_CLASSIFIER_STYLE,
        url=config.SHELL_CLASSIFIER_URL,
        model=config.SHELL_CLASSIFIER_MODEL,
        credential=config.SHELL_CLASSIFIER_CREDENTIAL,
        timeout_s=float(config.SHELL_CLASSIFIER_TIMEOUT_S),
        on_fail=config.SHELL_CLASSIFIER_ON_FAIL,
        thresholds=tuple((name, float(getattr(config, key)))
                         for name, key in CLASSIFIER_THRESHOLD_KEYS),
    )


#: ROADMAP_v3 §142 (LE2): `file_link_escape`'s two answers, as the schema's
#: `LinkEscapeAnswer` spells them. Named here so a reader compares against a
#: constant rather than a string typed a second time.
LINK_ESCAPE_ASK = "ask"
LINK_ESCAPE_REFUSE = "refuse"

#: ROADMAP_v3 §143 (HK2): `file_hook_write`'s two answers, as the schema's
#: `HookWriteAnswer` spells them.
HOOK_WRITE_ASK = "ask"
HOOK_WRITE_REFUSE = "refuse"


@dataclass(frozen=True)
class Posture:
    """What this process is allowed to do to itself and its host.

    Frozen, and the frozenness is the point rather than tidiness: the
    whole reason this type exists is that `config.<FLAG> = ...` was a
    legal statement anywhere in the process.
    """

    # "always" / "tiered" / "classified" / "contained" / "never" --
    # validated at bind time, so a typo
    # is a startup failure and never a policy that quietly means
    # something else (the argument capability.validate_mode makes).
    shell_approval_mode: str
    # The weak host-subprocess backend, and whether it runs unprompted.
    # Together these two are unbounded code on the host; SECURITY.md
    # records that it is not defended against because it cannot be.
    allow_insecure_fallback: bool
    auto_approve_host_commands: bool
    # ROADMAP_v3 §49 slice 3 (SS35). Whether a command may run in WSL at
    # all. Frozen here rather than read live for the reason the whole
    # module exists, and the reason it belongs here rather than beside
    # `wsl_distro` in plain config: a distro NAME decides where a command
    # lands, and this decides whether it may leave the container.
    allow_wsl_backend: bool
    # ROADMAP_v3 §49 slice 4 (SS46). Whether a command may run on the
    # active SSH target at all. Here rather than beside the targets, which
    # `/ssh` keeps (§149), for `allow_wsl_backend`'s reason, with one more:
    # a target says WHERE a command would land, and this one says
    # whether this machine may run agent commands on a machine it cannot
    # inspect.
    allow_ssh_backend: bool
    # ROADMAP_v3 §123 (WD5). Whether the agent may write the workspace's
    # .git: the sandbox's mount and the file tools' refusal both follow it.
    # Frozen with the rest, because it decides what a command may reach.
    allow_git_writes: bool
    # Master switch for pattern-based redaction of what leaves a tool.
    redact_tool_outputs: bool
    # VENASTINE_REDACT_OFF, the per-run weakening of the line above.
    #
    # Bound here rather than left as a live `os.environ` read, and that is
    # not tidiness: `os.environ["VENASTINE_REDACT_OFF"] = "1"` is a legal
    # statement anywhere in the process, so the one security setting that
    # DID have an environment input also had the mutation surface this
    # module exists to close. Batch 37 established the asymmetry it turns
    # on -- `config` binds at import so mutating the environment cannot
    # move it, but anything reading `os.environ` at call time follows the
    # mutation.
    #
    # Kept as its own field rather than folded into the effective answer,
    # because `redaction_enabled()`'s "two switches, one question" is a
    # real distinction: the constant is the permanent answer and this is
    # one run's, and the environment may only ever turn redaction OFF.
    redact_off_env: bool
    # ROADMAP_v3 §56 (JV8). The decision model `classified` asks. Defaulted,
    # unlike the fields above, because it is read only under one mode and
    # every other mode is complete without it; `_from_config` always
    # supplies it.
    shell_classifier: ClassifierSettings = ClassifierSettings()
    # ROADMAP_v3 §132 (CH5). The container's own flags. Defaulted for the
    # classifier's reason: the defaults ARE the shipped posture, and
    # `_from_config` always supplies it.
    container_hardening: ContainerHardening = ContainerHardening()
    # ROADMAP_v3 §140 (CD6). How much disk a command may use. Defaulted for
    # the same reason as the line above.
    disk_bounds: DiskBounds = DiskBounds()
    # Whether a networked command in a Podman container gets this computer's
    # proxy settings. Frozen with the rest, because it decides what a command
    # can read; `sandbox._proxy_flags` is what reads it. Defaulted to the
    # shipped value for the classifier's reason.
    sandbox_pass_proxy: bool = False
    # ROADMAP_v3 §142 (LE2). "ask" or "refuse": what read, view_image, write
    # and edit do with a path that is inside the workspace as written and
    # outside it once its links are followed. Defaulted to the shipped value
    # for the classifier's reason; `_from_config` always supplies it.
    file_link_escape: str = LINK_ESCAPE_ASK
    # ROADMAP_v3 §142 (LE4). Whether every file prompt about a path outside
    # the workspace carries the warning, link or not.
    file_outside_warning: bool = False
    # ROADMAP_v3 §143 (HK2). "ask" or "refuse": what write and edit do with
    # a file git runs on this machine (security/git_hooks.py). Defaulted to
    # the shipped value for the classifier's reason.
    file_hook_write: str = HOOK_WRITE_ASK
    allow_host_backend: bool = False
    auto_approve_wsl_commands: bool = False
    host_inherit_environment: bool = False
    host_no_limits: bool = False

    @property
    def host_selectable(self) -> bool:
        """Hosted mode can only narrow the bounds written by the bridge."""
        return self.allow_host_backend and not hosted.is_hosted()

    @property
    def host_fallback_active(self) -> bool:
        return (self.allow_host_backend and self.allow_insecure_fallback
                and not hosted.is_shared())

    @property
    def host_active(self) -> bool:
        """Whether any command can run on this machine's own shell."""
        return self.host_selectable or self.host_fallback_active

    @property
    def host_environment_active(self) -> bool:
        """ROADMAP_v4 §177 (CV6). Whether one gets your environment."""
        return self.host_inherit_environment and self.host_active

    @property
    def host_no_limits_active(self) -> bool:
        """CV6. Whether one runs without the Unix resource limits."""
        return self.host_no_limits and self.host_active

    def unsafe_reasons(self) -> list[tuple[str, str]]:
        """Every active posture that weakens the shipped defaults, as
        `(label, detail)` pairs.

        ONE source for the startup banner, the launch WARNING and the TUI
        badge (UN3). Three surfaces describing the same state in three
        slightly different ways is how a user ends up trusting the one
        that happens to be wrong, and it is the shape §28 was written to
        remove one level up ("one classification, two consumers").

        The pair is what lets that stay true across surfaces of very
        different widths. The sidebar is twenty columns, so it shows the
        LABEL; stderr and app.log have a full line, so they show the
        detail. The alternative -- a second method deriving short names --
        would put these conditions in two places, which is the drift this
        method exists to prevent. Labels are short enough not to wrap
        mid-identifier at that width, which `ALLOW_INSECURE_SANDBOX_FALLBACK`
        is not.

        Empty list means the shipped posture, which is what lets every
        caller write `if reasons:` instead of re-deriving the question.
        """
        reasons: list[tuple[str, str]] = []
        if self.shell_approval_mode == "never":
            reasons.append((
                "shell: never ask",
                "shell_approval_mode is 'never' -- no shell command is "
                "ever asked about, host execution requires "
                "host_commands to be allowed"))
        elif self.shell_approval_mode == "contained":
            # §48 (CE4). Not a network or host-read weakening -- both still
            # ask -- but anything the container confines runs unasked,
            # including code the agent wrote itself. (It cannot read a
            # `.venastine/` in the workspace: since ROADMAP_v3 §132, CH6,
            # the container hides it.)
            reasons.append((
                "shell: contained",
                "shell_approval_mode is 'contained' -- a command that runs "
                "in the container without network runs without asking, "
                "including code the agent wrote itself; network commands in "
                "the container still ask"))
        elif self.shell_approval_mode == "classified":
            # ROADMAP_v3 §56 (JV11, JV12). The first layer in the harness
            # that WIDENS rather than tightens, by design -- so it is on the
            # badge whenever it is on, and says who decides.
            settings = self.shell_classifier
            who = (f"{settings.model} at {settings.url}"
                   if settings.configured else
                   "none is configured yet, so everything it would answer "
                   "asks, as under tiered")
            reasons.append((
                "shell: classified",
                "shell_approval_mode is 'classified' -- a decision model "
                f"({who}) decides whether a single command that runs in the "
                "container, and that tiered would ask about, runs without "
                "asking; the classifier never decides compound commands, host, "
                "WSL or SSH approvals"))
        if self.host_selectable or self.host_fallback_active:
            direct = ("The agent can select your native shell even with a "
                      "container available. " if self.host_selectable else "")
            fallback = ("With no runtime, commands omitting the backend can "
                        "run on the host. " if self.host_fallback_active else "")
            if self.auto_approve_host_commands:
                label = "host shell, no ask"
                consent = ("Ordinary commands run without asking, even under "
                           "always.")
            elif self.shell_approval_mode == "never":
                label = "host: blocked"
                consent = ("Host commands are blocked because mode 'never' "
                           "cannot request approval.")
            else:
                label = "host backend" if self.host_selectable else "host shell fallback"
                consent = "Each host command requires approval."
            reasons.append((label, f"host_commands is {'allowed' if self.auto_approve_host_commands else 'ask'}. "
                            + direct + fallback
                            + "Host code runs as you with no filesystem or "
                            "network isolation. " + consent))
        elif self.allow_insecure_fallback and not self.allow_host_backend:
            reasons.append((
                "fallback inactive",
                "host_fallback needs explicit host consent. "
                "Host commands run as you with full file and network access. "
                "Review host_commands before opting in."))
        if self.host_environment_active:
            reasons.append((
                "host: your env",
                "host_inherit_environment is on. Host commands inherit your "
                "environment and PATH, including possible credentials."))
        if self.host_no_limits_active:
            reasons.append((
                "host: no limits",
                "host_no_limits is on. Host commands run without Unix CPU, "
                "memory or file-size limits."))
        if self.allow_wsl_backend:
            if self.shell_approval_mode == "always":
                asking = "Every WSL command asks first."
            elif self.shell_approval_mode == "never":
                asking = "No WSL command asks first."
            elif self.auto_approve_wsl_commands:
                asking = ("Ordinary WSL commands run without asking. Root "
                          "still asks.")
            else:
                asking = ("Only a read-only command inside the workspace "
                          "runs without asking. Root still asks.")
            reasons.append((
                "wsl backend",
                f"wsl_commands is {'allowed' if self.auto_approve_wsl_commands else 'ask'}. "
                "WSL reaches your files and network "
                "without isolation or resource limits and can start Windows "
                "programs with your full authority. " + asking))
        # SS55. A THIRD pair, not a widening of the WSL one, because the
        # three weakenings are different: the fallback is the host when
        # there is no container, WSL is a Linux userland beside a running
        # one, and this is a machine that is not this machine at all. A
        # user who reads "uncontained" has to be able to tell which.
        if self.allow_ssh_backend:
            reasons.append((
                "ssh backend",
                "ssh_commands is ask -- the agent can ask for a command "
                "to run on the active SSH target (chosen with /ssh), which "
                "this harness cannot inspect: no isolation, no memory or "
                "process limits, "
                "and credentials it did not issue. Nothing runs there "
                "without asking you first -- running as root included "
                "(slice 5b) -- and `write` still saves locally while the "
                "shell runs remotely"))
        # ROADMAP_v3 §123 (WD5). A fourth pair: not a backend but a hole in
        # the workspace mount, and the one that reaches past the sandbox
        # without the agent running anything outside it.
        if self.allow_git_writes:
            reasons.append((
                "git writable",
                "allow_git_writes is on -- the sandbox mounts the workspace's "
                ".git read-write and the file tools may write it, so a "
                "command can plant a hook that runs on this machine, outside "
                "the sandbox, at your next git command"))
        # ROADMAP_v3 §132 (CH1). Only the one flag that SHIPS on is a
        # weakening when it is off; the other three tighten, so turning
        # them on is not news the badge has to carry.
        if not self.container_hardening.no_new_privileges:
            reasons.append((
                "new privs allowed",
                "sandbox_no_new_privileges is off -- a setuid program in the "
                "container can raise the privileges of the process that runs "
                "it, so a command that runs as a user can become root"))
        # ROADMAP_v3 §140 (CD1). The second flag that ships on. Not news
        # when `drop_capabilities` is on, which drops both anyway.
        hardening = self.container_hardening
        if not (hardening.drop_mknod_setfcap or hardening.drop_capabilities):
            reasons.append((
                "mknod/setfcap kept",
                "sandbox_drop_mknod_setfcap is off -- root in the container "
                "can make a device node or give a program file capabilities "
                "in the workspace, which on a Linux host a later open or run "
                "there turns into more privilege"))
        # §140 (CD3). The one disk bound that ships on.
        if self.disk_bounds.min_free_mb <= 0:
            reasons.append((
                "no disk floor",
                "shell_min_free_disk_mb is 0 -- a command can fill the "
                "disk it writes to, this harness's own database's included, "
                "and nothing stops it before its timeout"))
        if self.sandbox_pass_proxy:
            reasons.append((
                "proxy in sandbox",
                "sandbox_pass_proxy is on -- under Podman, a sandbox command "
                "with network access gets this computer's proxy settings, "
                "and the agent can read them, a user name and password in "
                "them included"))
        if not self.redact_tool_outputs:
            reasons.append((
                "no redaction",
                "redact_tool_outputs is off -- credential-shaped strings "
                "in tool results are passed through unredacted"))
        elif self.redact_off_env:
            reasons.append((
                "no redaction (env)",
                "VENASTINE_REDACT_OFF is set -- credential-shaped strings "
                "in tool results are passed through unredacted for this "
                "run"))
        return reasons


def _redact_off_from_env() -> bool:
    """Whether VENASTINE_REDACT_OFF asks for redaction off, this run.

    The truthiness rule is `redaction_enabled()`'s, moved rather than
    rewritten: an unset, empty, "0", "false", "no" or "off" value means
    redaction stays ON. Anything else turns it off.
    """
    raw = os.environ.get("VENASTINE_REDACT_OFF", "")
    return raw.strip().lower() not in ("", "0", "false", "no", "off")


def _from_config() -> Posture:
    """Read `config` and the environment once. The only place this module
    touches either."""
    return Posture(
        shell_approval_mode=config.SHELL_APPROVAL_MODE,
        allow_host_backend=bool(config.ALLOW_HOST_BACKEND),
        auto_approve_wsl_commands=bool(config.AUTO_APPROVE_WSL_COMMANDS),
        allow_insecure_fallback=bool(config.ALLOW_INSECURE_SANDBOX_FALLBACK),
        auto_approve_host_commands=bool(config.AUTO_APPROVE_HOST_COMMANDS),
        allow_wsl_backend=bool(config.ALLOW_WSL_BACKEND),
        allow_ssh_backend=bool(config.ALLOW_SSH_BACKEND),
        allow_git_writes=bool(config.ALLOW_GIT_WRITES),
        redact_tool_outputs=bool(config.REDACT_TOOL_OUTPUTS),
        redact_off_env=_redact_off_from_env(),
        shell_classifier=classifier_from_config(),
        container_hardening=hardening_from_config(),
        disk_bounds=disk_bounds_from_config(),
        sandbox_pass_proxy=bool(config.SANDBOX_PASS_PROXY),
        file_link_escape=str(config.FILE_LINK_ESCAPE),
        file_outside_warning=bool(config.FILE_OUTSIDE_WARNING),
        file_hook_write=str(config.FILE_HOOK_WRITE),
        host_inherit_environment=bool(config.HOST_INHERIT_ENVIRONMENT),
        host_no_limits=bool(config.HOST_NO_LIMITS),
    )


# Bound at IMPORT from config alone, so a caller that never reaches
# `apply_cli` -- a library import, a bare test, `python -c` -- still gets
# a valid posture, and the one it gets is whatever the human wrote in
# config.py. There is no "unset" state to forget to handle.
_posture: Posture = _from_config()
_read = False


# ---------------------------------------------------------------------------
# ---- Accessors ------------------------------------------------------------
# ---------------------------------------------------------------------------


def current() -> Posture:
    """The posture, marking it bound.

    Reading is what closes the door. That is deliberate: it makes
    `apply_cli` after a read an error rather than a silent no-op, and it
    means the check costs nothing in the common path.
    """
    global _read
    _read = True
    return _posture


def apply_cli(**overrides: Any) -> Posture:
    """Fold command-line overrides in, once, before anything reads.

    Raises if the posture has already been read. `main.py` calls this
    immediately after `parse_args` and above `protected_paths.check_workspace`
    -- whose answer now depends on it -- so the ordering is short enough to
    verify by eye, and this makes it verifiable by the suite as well.

    Keyword arguments rather than an argparse Namespace: this module must
    not know the CLI's flag names, and a caller passing `shell_approval_mode=`
    is stating what it means rather than what it was typed as.
    """
    global _posture, _read
    known = {f.name for f in dataclasses.fields(Posture)}
    unknown = set(overrides) - known
    if unknown:
        raise TypeError(
            f"unknown posture field(s): {sorted(unknown)}. Add the field to "
            f"Posture, or fix the caller -- silently ignoring it would mean "
            f"a flag that appears to work and does nothing.")
    # None means "the flag was not passed", so an absent CLI flag never
    # overrides config. argparse gives absent booleans None or False, and
    # False here would mean a missing --unsafe silently turned something
    # off that config.py had turned on.
    supplied = {k: v for k, v in overrides.items() if v is not None}
    candidate = dataclasses.replace(_posture, **supplied)

    # The guard fires on a CHANGE after a read, not on a read. Those are
    # different facts and only one of them is a bug: if folding in the
    # command line produces the posture that was already read, nobody
    # anywhere saw a wrong value and there is nothing to catch. Raising on
    # the read alone would also make `main()` un-callable twice in one
    # interpreter, which the suite does constantly -- and a guard that
    # forces the tests to work around it stops being read as a guard.
    #
    # LIVE ON A `--preset` LAUNCH (ROADMAP_v3 §141, CP9), dormant on every
    # other: without the flag `supplied` is {} and this cannot fire. The
    # predicate is NOT the thing to revisit -- raising on the read alone
    # was tried and was wrong twice, and the paragraph above is why.
    if _read and candidate != _posture:
        raise RuntimeError(
            "security.posture.apply_cli() would CHANGE the posture after it "
            "had already been read. Something consulted the posture before "
            "the command line was folded in, so it acted on the config-only "
            "value -- which is a run that may believe it is safer or less "
            "safe than it is. Move the apply_cli() call above the first "
            "reader (main.py does it directly after parse_args), and note "
            "that no module may read the posture at IMPORT time.")
    _posture = candidate
    return _posture


def config_fields() -> dict:
    """Every posture field as `config` holds it NOW, for `apply_cli`.

    ROADMAP_v3 §141 (CP9). `main.py`'s `--preset` writes a preset into
    config.yaml and rebinds `config`'s values for the keys it covers, after
    this module bound the posture at import; this is how those values reach
    the posture, through the one route a launch has for folding something
    in. It reads `config` the way the import did, so a field the preset does
    not cover comes back as it already was.
    """
    fresh = _from_config()
    return {field.name: getattr(fresh, field.name)
            for field in dataclasses.fields(fresh)}


@contextlib.contextmanager
def override_for_tests(**overrides: Any) -> Iterator[Posture]:
    """Set the posture for the duration of a block. TESTS ONLY.

    Named at length on purpose. It is a mutation seam in a module whose
    entire subject is not having one, and the honest defence is that an
    attacker who can call this can also rebind `current` -- see the module
    docstring. What it must never become is a runtime API: nothing in
    `core/`, `tools/`, `tui/` or `main.py` may call it, and
    `test_posture.py` asserts that.

    Replaces the pre-§40 pattern `monkeypatch.setattr(config, "FLAG", ...)`,
    which worked only because the flags were read live -- the property this
    batch removed.
    """
    global _posture, _read
    before, before_read = _posture, _read
    known = {f.name for f in dataclasses.fields(Posture)}
    unknown = set(overrides) - known
    if unknown:
        raise TypeError(f"unknown posture field(s): {sorted(unknown)}")
    try:
        _posture = dataclasses.replace(_posture, **overrides)
        yield _posture
    finally:
        _posture, _read = before, before_read
