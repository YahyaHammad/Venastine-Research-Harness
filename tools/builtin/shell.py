"""
tools/builtin/shell.py

Shell execution tool (ROADMAP §7). Runs commands in the detected shell
(bash on Linux/macOS, PowerShell on Windows) through the sandbox module
(security/sandbox.py).

Backend selection is independent of command classification. Only an omitted
backend may fall back to the host. Native execution requires a frozen grant
and either an approval bound to this call or explicit host auto-approval.
"""

from __future__ import annotations

import logging
import os
import re
from copy import deepcopy
from dataclasses import dataclass
from typing import Literal

from pydantic import BaseModel, Field, StrictBool

import config
from core import decision_classifier, interaction, presets
from safety.policy_enforcement import redact_output_text
from security import capability, git_hooks, posture
from security.capability import (
    UNAVAILABLE,
    UNCONTAINED,
    CommandProfile,
    auto_approved,
)
from security.protected_paths import (
    PROTECTED_SEGMENTS_FOLDED,
    WRITE_PROTECTED_SEGMENTS_FOLDED,
    normalize_segment,
    protected_segment,
    write_protected_segment,
)
from security.sandbox import (
    BACKEND_CONTAINER,
    BACKEND_HOST,
    BACKEND_SSH,
    BACKEND_WSL,
    SANDBOXED,
    SANDBOXED_NET,
    SandboxUnavailable,
    classify_command,
    containment_for,
    declared_backend,
    declared_network,
    declared_root,
    detect_shell,
    host_fallback_for,
    is_docker_available,
    known_runtime,
    run_sandboxed,
    single_command,
    ssh_enabled,
    ssh_target_named,
    ssh_unavailable_reason,
    ssh_unlock_for,
    sudo_refusal,
    wsl_distro,
    wsl_enabled,
    wsl_unavailable_reason,
)
from tools.base import ApprovalPrompt

logger = logging.getLogger(__name__)

# Validated at IMPORT, so a typo in a security setting is a startup
# failure rather than a policy that quietly means something else. Same
# posture as D24's assert_permissions_declared, applied to a value.
#
# It used to say "re-checked per call as well, because a test or a runtime
# edit can change it after this line has run", and that sentence described
# a test seam and an attack in the same breath: `config.SHELL_APPROVAL_MODE
# = "never"` was one attribute assignment, from anywhere in the process,
# and the gate followed it. §40 (UN1) binds the value once into
# `security.posture`, and `_shell_approval_check` reads it from there.
#
# THIS line still reads `config` directly, and deliberately (UN2). It
# validates the CONSTANT A HUMAN WROTE -- a typo check, not a decision --
# and it runs at import, which is before `main()` has folded in the
# command line. Reading the posture here would mark it bound and make
# `apply_cli()` raise on every launch, because importing this module is
# how the registry is built. The rule the guard enforces: **no module may
# read the posture at import time**, pinned by
# test_posture.py::test_no_module_reads_the_posture_at_import.
capability.validate_mode(config.SHELL_APPROVAL_MODE,
                         "shell_approval_mode in config.yaml")

# Compute the shell name once at import time to avoid blocking on
# subprocess probes every time the schema is accessed. On Windows this
# probes pwsh/powershell; a failure falls back to a static label.
try:
    _SHELL_DISPLAY = detect_shell()
except Exception:
    _SHELL_DISPLAY = "auto-detected"


# ---------------------------------------------------------------------------
# ---- Schema ---------------------------------------------------------------
# ---------------------------------------------------------------------------

Backend = Literal["container", "host", "wsl", "ssh"]


class ShellParams(BaseModel):
    command: str = Field(
        ..., min_length=1,
        description=("The command to run. Use container paths in the sandbox "
                     "and native paths on other backends. An argument outside "
                     "the workspace never selects the host. Check ran_on."))
    rationale: str = Field(
        default="",
        description=(
            "Why you are running this command, right now, in a sentence "
            "or two. Say what you are trying to learn or change and "
            "what it is for -- not what the command does, which the "
            "reader can see. This is shown to the user on the approval "
            "prompt and recorded with the call; it never affects whether "
            "the command is allowed or how it runs."
        ),
    )
    requires_network: StrictBool = Field(
        default=False,
        description=(
            "Declare network use, including downloads or API calls inside "
            "scripts. In the container, networking is off unless declared "
            "or detected. Outside the container networking is unrestricted."
        ),
    )
    needs_root: StrictBool = Field(
        default=False,
        description=(
            "Request harness-managed sudo for the whole command, where "
            "supported. Never include a password in a command."
        ),
    )
    backend: Backend = Field(
        default="container",
        description="Select the execution backend. Explicit requests never fall back.")


TOOL_SCHEMA = {
    "name": "shell",
    "description": (
        "Execute a shell command. The default is a Docker or Podman container "
        "with the workspace mounted at /workspace. Read ran_on and tier in "
        f"the result. Output over {config.MAX_TOOL_OUTPUT_CHARS} characters keeps its "
        "start and end, with a line saying what was cut between them."
    ),
    "input_schema": ShellParams.model_json_schema(),
}

# Ask for the rationale and network declaration but tolerate omissions.
TOOL_SCHEMA["input_schema"]["required"] = [
    "command", "rationale", "requires_network"]


# ---------------------------------------------------------------------------
# ---- Approval check -------------------------------------------------------
# ---------------------------------------------------------------------------


def advertised_schema(schema: dict) -> dict:
    """Filter a copy at request time, after CLI policy has been applied."""
    active = posture.current()
    choices = {BACKEND_CONTAINER: "Linux sandbox at /workspace, bash, network off by default"}
    if active.host_selectable:
        choices[BACKEND_HOST] = (f"your user's own machine via {_SHELL_DISPLAY}, "
                                 "full file and network access, explain why in rationale")
    if active.allow_wsl_backend:
        choices[BACKEND_WSL] = ("local Linux distribution with Windows access, "
                               "unrestricted network, use workspace-relative paths")
    if active.allow_ssh_backend:
        choices[BACKEND_SSH] = ("active SSH target on a DIFFERENT MACHINE. Networking "
                               "is unrestricted regardless of requires_network. "
                               "The write tool saves LOCALLY")
    result = deepcopy(schema)
    fields = result["input_schema"]["properties"]
    field = fields["backend"]
    field["enum"] = list(choices)
    field["description"] = ". ".join(f"{name} means {detail}" for name, detail in choices.items())
    field["description"] += ". Explicit requests never fall back."
    if active.host_fallback_active:
        field.pop("default", None)  # omission and explicit container differ here
        field["description"] += (" Omission permits a native shell on the host if "
                                 "no container runtime answers.")
    else:
        field["description"] += " Omission requires the container."
    root = [name for name in (BACKEND_WSL, BACKEND_SSH) if name in choices]
    if root:
        fields["needs_root"]["description"] += " Supported only on " + " and ".join(root) + "."
    else:
        fields.pop("needs_root")
    return result


def _profile_and_containment(command: str, requires_network: bool = False,
                             backend: str | None = None):
    profile = classify_command(command, config.WORKSPACE_DIR,
                               requires_network=requires_network)
    up = is_docker_available() if backend in (None, BACKEND_CONTAINER) else False
    return profile, containment_for(profile, up, backend)


def _on_host(backend: str | None, containment: str) -> bool:
    return backend in (None, BACKEND_HOST) and containment == UNCONTAINED


def _token_path_candidates(token: str) -> list[str]:
    """Path-like slices of a raw shell token: the whole token, the tail
    after a first `=`, and every attached suffix of a single-dash short
    option bundle (`-f.venastine/mcp.json`, `-if.venastine/mcp.json`,
    `-ao.git/hooks/pre-commit`), matching `sandbox._escapes_workspace`."""
    candidates = [token]
    if "=" in token:
        candidates.append(token.split("=", 1)[1])
    if token.startswith("-") and len(token) > 1:
        candidates.extend(token[idx:] for idx in range(1, len(token)))
    # Direct host execution always uses a shell. Check quoted literal paths
    # too. This only adds protected-path matches, it never approves a call.
    quoted = [part.strip("\"'") for part in candidates if '"' in part or "'" in part]
    return candidates + quoted


def _command_touches_protected(command: str) -> str | None:
    """The protected segment a command's tokens name, or None.

    Inspect literal components, attached flag arguments and resolved paths.
    A match forces approval in the container and refusal on uncontained
    backends. This is only a token check. Shell expansion, computed paths
    and arbitrary programs can hide filenames. Host permission therefore
    grants access to every file the user can reach.
    """
    if not isinstance(command, str):
        return None
    for token in command.split():
        for candidate in _token_path_candidates(token):
            for part in re.split(r"[\\/]", candidate):
                # Folded, like the resolved branch below it (batch 146).
                # This is the branch for a token realpath cannot help with,
                # so an exact-case compare here was the half of the fold
                # that `protected_segment` could not reach.
                if normalize_segment(part) in _ASKED_SEGMENTS_FOLDED:
                    return part
            try:
                resolved = os.path.realpath(
                    os.path.join(config.WORKSPACE_DIR, candidate))
            except (OSError, ValueError):
                continue
            segment = (protected_segment(resolved)
                       or write_protected_segment(resolved))
            if segment is not None:
                return segment
    return None


def _command_touches_hook(command: str) -> str | None:
    """The token of *command* that names a file git runs on this machine,
    or None (ROADMAP_v3 §143, HK3).

    `_command_touches_protected`'s token discipline exactly -- raw
    whitespace tokens, the tail after a first `=`, and each one's realpath
    against WORKSPACE_DIR -- asked of `security.git_hooks` instead of a
    segment list: a `.husky` folder, a pre-commit or lefthook configuration
    file, or the folder `core.hooksPath` names. As with protected segments,
    the uncontained backends refuse literal matches.
    """
    if not isinstance(command, str):
        return None
    for token in command.split():
        for candidate in _token_path_candidates(token):
            if git_hooks.hook_name(candidate) is not None:
                return candidate
            try:
                written = os.path.normpath(
                    os.path.join(config.WORKSPACE_DIR, candidate))
                resolved = os.path.realpath(written)
            except (OSError, ValueError):
                continue
            if git_hooks.hook_reason(resolved, written) is not None:
                return candidate
    return None


#: Always ask in the container (except under never) and refuse literal
#: matches on the host, WSL and SSH. Treat reads and writes alike.
_ASKED_SEGMENTS_FOLDED = (PROTECTED_SEGMENTS_FOLDED
                          | WRITE_PROTECTED_SEGMENTS_FOLDED)


# The binaries that make a command somebody else's. `sudo` is the one
# slice 5b supplies a password for; the other three are here because they
# answer the same question -- "does this line try to become another user"
# -- and a step that knew only about `sudo` would auto-approve `doas` on
# the one backend where the measurement showed nothing asks.
_ROOT_BINARIES = frozenset({"sudo", "doas", "pkexec", "su"})


def _command_names_root(command) -> bool:
    """Whether the command TEXT names an escalation binary (SS67).

    RAW `.split()` tokens and a basename compare -- a token check, never a
    parser (G2), exactly like `_command_touches_protected` beside it and
    for the same trade. `echo sudo` asks, and that costs one prompt; what
    it buys is that `sudo apt-get install` cannot be auto-approved on WSL
    because the call left `needs_root` unset. That was MEASURED to be the
    live behaviour before this slice when WSL shared fallback auto-approval.

    What it deliberately does NOT do is decide anything about HOW the
    command runs. It only ever ADDS a prompt -- the harness supplies a
    password for `needs_root` and for nothing else -- so a spelling that
    slips past this check reaches a `sudo` with no password and fails,
    rather than reaching one with a password nobody approved.

    Total, like everything else the gate calls: `params["command"]` is
    whatever the model emitted.
    """
    if not isinstance(command, str):
        return False
    for token in command.split():
        name = re.split(r"[\\/]", token.strip("\"'"))[-1].casefold().removesuffix(".exe")
        if name in _ROOT_BINARIES:
            return True
    return False


def classifier_key(command, backend: str | None, network: bool = False,
                   needs_root: bool = False):
    """The question the `classified` mode puts to its decision model for
    this call, as a cache key -- or None when it puts none (ROADMAP_v3 §56).

    ONE answer for the gate, the handlers and the notice, because a
    `reject` the gate decides is enforced by `run` and the session starts
    reading the verdict the gate stored (JV14). Three sites working out
    "was the model asked about this" separately would be #157's shape.

    None unless every one holds:

      * the mode is `classified`;
      * nothing above the opt-ins in `_shell_approval_check` answers for
        the call -- not root, not a protected segment, not SSH or WSL
        (JV2). Re-checked here rather than trusted, because the handlers
        call this too and reach it by another road;
      * it runs in the CONTAINER and was characterised (`measured`) --
        ROADMAP_v2 §28's ceiling, "certain safe must not authorise a host
        read", which keeps a host read, the host fallback and WSL out
        (JV12);
      * it is a single command (`single_command`) -- §28's other limit,
        "the model never sees compound shell" (JV12);
      * `tiered` would ASK about it (JV11). What `tiered` already runs
        unasked never waits on a network call.

    The key is the command, the project, the backend and the declared
    network: everything the answer depends on.
    """
    if posture.current().shell_approval_mode != capability.CLASSIFIED_MODE:
        return None
    return classifier_question(command, backend, network, needs_root)[0]


def classifier_question(command, backend: str | None, network: bool = False,
                        needs_root: bool = False):
    """`classifier_key` without the mode, and with the reason when there is
    no question: `(key, "")` or `(None, why)`. `/classifier test` reads the
    reason, under any mode, to say what `classified` would do."""
    if not isinstance(command, str) or not command.strip():
        return None, "there is no command"
    if backend not in (None, BACKEND_CONTAINER):
        return None, (f"it asks for the {backend} backend, which is never "
                      f"sent to the decision model")
    if needs_root or _command_names_root(command):
        return None, "it runs as root, which always asks"
    if _command_touches_protected(command) is not None:
        return None, "it names a protected path, which always asks"
    if _command_touches_hook(command) is not None:
        return None, ("it names a file git runs on this machine, which "
                      "always asks")
    if not single_command(command):
        return None, ("it is not a single command: it contains a shell "
                      "metacharacter, a quote, an escape or a control "
                      "character, and the decision model never sees one")
    network = bool(network)
    profile, containment = _profile_and_containment(command, network, backend)
    if containment != capability.CONTAINED:
        return None, ("it would not run in a container (no container "
                      "runtime answered), and only a contained command is "
                      "sent to the decision model")
    if profile.escapes_workspace and not profile.runs_code:
        return None, "a read outside the workspace always asks"
    if not profile.measured:
        return None, "the harness could not characterise it"
    if auto_approved(profile, containment):
        return None, ("tiered already runs it without asking, so the "
                      "decision model is not consulted")
    return (command, config.WORKSPACE_DIR, BACKEND_CONTAINER, network), ""


def classifier_refusal(command, backend: str | None, network: bool = False,
                       needs_root: bool = False) -> str | None:
    """Why the decision model's verdict stops this call, or None
    (ROADMAP_v3 §56, JV14, JV18).

    The handler half of `reject`: the gate answered "nothing to ask" and
    this is what keeps the call from running. A verdict that is no longer
    held -- `/classifier clear` between the gate and the run -- refuses
    rather than runs, `execution_check`'s shape, because a call
    nobody judged must not run on the strength of having been judged.

    It names no number and no threshold (JV15): the model reads this, and
    the numbers are a gradient a hijacked agent could climb.
    """
    key = classifier_key(command, backend, network, needs_root)
    if key is None:
        return None
    settings = posture.current().shell_classifier
    if settings.on_fail != decision_classifier.ON_FAIL_REJECT:
        return None
    verdict = decision_classifier.CACHE.get(key)
    if verdict is None:
        return ("This command was judged by the decision model and that "
                "verdict has since been cleared, so it was not run. Retry, "
                "and it will be judged again.")
    if verdict.refuses(settings) and verdict.known_network:
        # ROADMAP_v3 §144 (NK3). No number, for JV15's reason.
        return ("Refused without asking: this command uses the network, "
                "which is outside what may run unprompted here, and the "
                "harness is set to refuse such commands rather than ask "
                "(shell_classifier_on_fail: reject). Do the work without "
                "the network, or ask the user to run it.")
    if verdict.refuses(settings):
        return ("Refused without asking: the decision model judged this "
                "command outside what may run unprompted, and the harness "
                "is set to refuse such commands rather than ask "
                "(shell_classifier_on_fail: reject). Do the work another "
                "way, or ask the user to run it.")
    return None


def classifier_network_known(command) -> bool:
    """Whether the harness knows *command* uses the network via
    `_needs_network` (ROADMAP_v3 §144, NK1). The profile's one network fact,
    read the way the gate reads it, for `/classifier test`, which has no call
    to read a declaration from."""
    if not isinstance(command, str):
        return False
    return classify_command(command, config.WORKSPACE_DIR).network


def _shell_approval_check(tool_name: str, params: dict) -> bool:
    """Only eligible host auto-approval can override always. Agent-level
    restrictions still tighten this answer in the registry."""
    active = posture.current()
    mode = capability.validate_mode(active.shell_approval_mode,
                                    "shell_approval_mode in config.yaml")
    if mode == capability.NEVER:
        return False
    if not isinstance(params, dict):
        return True
    # Headless advertisement asks whether ANY command can run unprompted.
    if not params and active.host_selectable and active.auto_approve_host_commands:
        return False
    backend = declared_backend(params)
    if mode == capability.ALWAYS and backend != BACKEND_HOST and not (
            backend is None and active.host_fallback_active):
        return True
    command = params.get("command", "")
    profile, containment = _profile_and_containment(
        command, declared_network(params), backend)
    if containment == UNAVAILABLE:
        return False
    host = _on_host(backend, containment)
    if uncontained_refusal(command, BACKEND_HOST if host else backend,
                           declared_root(params), fallback=host and backend is None):
        return False
    if backend == BACKEND_SSH or declared_root(params) or _command_names_root(command):
        return True
    if host:
        return not active.auto_approve_host_commands
    if mode == capability.ALWAYS:
        return True
    if _command_touches_protected(command) or _command_touches_hook(command):
        return True
    if backend == BACKEND_WSL and active.auto_approve_wsl_commands:
        return False

    # Preserve the outside-read approval even though it can no longer
    # change the destination. The decision model never widens this case.
    if profile.escapes_workspace and not profile.runs_code:
        return True
    # Step 4a, ROADMAP_v3 §56. The only step in this function that can turn
    # an "ask" into "run unasked" on a model's word -- the first layer in
    # the harness that widens rather than tightens, which breaks D14's
    # one-way ratchet as a NAMED decision (ROADMAP_v2 §28 required one).
    if mode == capability.CLASSIFIED_MODE:
        key = classifier_key(command, backend, declared_network(params),
                             declared_root(params))
        if key is not None:
            settings = active.shell_classifier
            # ROADMAP_v3 §144 (NK1): the profile's network fact -- declared,
            # or a command `_needs_network` recognises -- is the harness's to
            # judge, not the model's to guess from the text.
            verdict = decision_classifier.verdict_for(
                key, command, config.WORKSPACE_DIR, settings,
                network_known=profile.network)
            return verdict.asks(settings)

    # Step 4, §48 (CE2): the rule `tiered` had before §48, under the name
    # that says what it trusts. `measured` first, for G5's reason -- the
    # container must not argue an uncharacterised call through.
    if (mode == capability.CONTAINED_MODE
            and containment == capability.CONTAINED
            and profile.measured
            and not profile.network):
        return False

    return not auto_approved(profile, containment)


def shell_prepare(params, _context=None, response_channel=None):
    """The master passphrase, asked before the gate (ROADMAP_v3 §149, ST5).

    The `prepare` hook of the four tools that can start a command over SSH.
    The loop calls it once per call, BEFORE it asks the gate, because the
    gate's answer reads the secrets store: the probe connects with what the
    store holds, and a root command's refusal is "no sudo password" when it
    holds none. So the gate is asked twice for one call -- by the loop and
    again by `dispatch()` -- and this once, ahead of both (JV14's shape).

    Returns the sentence that refuses the call, or None. TOTAL over any JSON
    object, like the gate. A command naming a protected segment is refused
    over SSH whatever the store holds (SS54), so it is not asked about.
    """
    if not isinstance(params, dict) or declared_backend(params) != BACKEND_SSH:
        return None
    command = params.get("command", "")
    if isinstance(command, str) and \
            _command_touches_protected(command) is not None:
        return None
    ask = None
    if response_channel is not None:
        def ask(title, body):
            return interaction.ask(response_channel, interaction.Request(
                interaction.SECRET,
                {"title": title, "body": body, "confirm_label": "Unlock"}))
    return ssh_unlock_for(declared_root(params), ask)


@dataclass(frozen=True)
class _HostExecution:
    """Execution facts disclosed by this call, separate from the UI text."""
    tool: str
    command: str
    network: bool
    timeout_s: int | None
    pattern: str | None
    own_environment: bool
    no_limits: bool
    fallback: bool
    workspace: str

    @classmethod
    def for_call(cls, tool: str, params: dict) -> _HostExecution:
        return cls(tool, params.get("command", ""), declared_network(params),
                   params.get("timeout_s"), params.get("pattern"),
                   posture.current().host_environment_active,
                   posture.current().host_no_limits_active,
                   declared_backend(params) is None, config.WORKSPACE_DIR)


def shell_approval_prompt(params: dict, _context=None, *, tool="shell") -> ApprovalPrompt:
    """What the person answering the prompt is being asked to allow.

    Wired through ToolSpec.approval_notice, which core/loop.py already
    renders above the params. The command is right there in the params,
    so what this adds is the part the command text does NOT show: where
    it will run, including whether a native shell was requested or is a fallback.
    """
    command = params.get("command", "")
    backend = declared_backend(params)
    profile, containment = _profile_and_containment(
        command, declared_network(params), backend)
    # The runtime is read from the probe `_profile_and_containment` just
    # ran, never re-probed: the person answering should see WHICH runtime
    # isolates the command, since Podman and Docker are not the same
    # product (ROADMAP_v3 §49, SS22).
    scope = None
    # SS41. "uncontained" is true of WSL and nowhere near enough: the
    # person answering has to know it is not a weaker container but their
    # own machine, and that the two protections they may be picturing --
    # the read-only mount over this harness's own files, and the memory
    # and process limits -- are simply not there. Said here rather than
    # only in the docs, because this prompt is where the decision is made.
    if backend == BACKEND_WSL:
        where = (f"in WSL ({wsl_distro() or 'default distribution'}) -- "
                 f"YOUR machine, not a sandbox: your own files, the "
                 f"network on, no memory or process limit, no read-only "
                 f"mount over this harness's own config, and it can start "
                 f"Windows programs with your full authority")
    # SS48/SS55. The person answering has to know this is not their
    # machine at all, and that two things they may be picturing are
    # absent: any isolation, and any way for this harness to check what
    # the command will touch. The remote is NAMED, because "uncontained"
    # is equally true of the host fallback and means something different
    # here -- and because a prompt that does not say which machine is
    # about to run something is not a prompt anyone can answer.
    # ROADMAP_v3 §149 (ST8): by the target's name as well as its address.
    elif backend == BACKEND_SSH:
        where = (f"on {ssh_target_named() or 'the active SSH target'} "
                 f"over "
                 f"SSH -- ANOTHER MACHINE, not a sandbox and not this "
                 f"one: no isolation, no memory or process limit, the "
                 f"network on, and nothing here can see its filesystem, "
                 f"so no argument of this command has been checked "
                 f"against anything")
    elif _on_host(backend, containment):
        scope = _HostExecution.for_call(tool, params)
        reason = "fallback without a container" if scope.fallback else "explicit request"
        where = (f"on the HOST via {_SHELL_DISPLAY} ({reason}), with your own "
                 "file access and unrestricted networking")
        if scope.own_environment:
            where += (", your host environment and PATH including possible "
                      "credentials (host_inherit_environment is on)")
        else:
            where += ", with a scrubbed environment"
        if scope.no_limits:
            where += (", and no Unix CPU, memory, or file-size rlimits "
                      "(host_no_limits is on)")
    elif containment == "contained":
        where = (f"in a {known_runtime().capitalize()} container, "
                 "workspace mounted at /workspace")
    elif containment == "unavailable":
        where = "nowhere -- no sandbox backend is available"
    else:
        where = containment
    notice = f"{profile.tier}: {profile.reason}. Runs {where}."
    # Slice 5b. The person is answering for a privilege level, not only a
    # machine, and "uncontained" does not say which. Two sentences, because
    # the two cases are genuinely different: one is the harness handing over
    # a password it holds, the other is the command asking for root on its
    # own with nothing behind it.
    if declared_root(params):
        notice += (" AS ROOT -- the whole command line runs under sudo, "
                   "with the password this harness holds for that machine. "
                   "Anything root can do there, this can do.")
    elif _command_names_root(command):
        notice += (" It names sudo (or su, doas, pkexec) itself, which is "
                   "why this is being asked about at all. The harness "
                   "supplies a password only for a call that declares "
                   "needs_root, so this one may simply fail.")
    segment = _command_touches_protected(command)
    if segment is not None:
        # Why an INERT read is prompting at all: the tier alone would
        # look like a false positive to the person answering.
        notice += (f" It names {segment}/, a protected path that always "
                   "requires approval.")
    hook = _command_touches_hook(command)
    if hook is not None:
        notice += (f" It names {hook}, a file git runs on this machine at a "
                   "commit, which always requires approval.")
    # ROADMAP_v3 §56 (JV15). The verdict is for the person answering, and
    # this prompt is the one place they read it -- the model's result never
    # carries it. Read from the cache the gate filled, never fetched here.
    key = classifier_key(command, backend, declared_network(params),
                         declared_root(params))
    if key is not None:
        verdict = decision_classifier.CACHE.get(key)
        if verdict is not None:
            notice += " " + decision_classifier.describe(
                verdict, posture.current().shell_classifier)
    return ApprovalPrompt(notice, scope)



def interactive_profile(requires_network: bool = False) -> CommandProfile:
    """What an interactive shell can do -- STATED, not derived (SS32).

    `classify_command` reads a command's text. An interactive session has no
    text to read: `cd`, an alias and a REPL mean what arrives later is not
    an argv, and the first line is only the first line. So the capabilities
    are declared at their upper bound -- it runs code, it writes -- and
    `measured` is True because that IS the measurement: the answer does not
    depend on parsing anything, which is exactly when a profile is allowed
    to claim it was characterised (G5).

    `escapes_workspace` is False because the container's filesystem is not
    the host's, and SS28 admits no other route for this kind.
    """
    network = bool(requires_network)
    return CommandProfile(
        tier=SANDBOXED_NET if network else SANDBOXED,
        measured=True,
        escapes_workspace=False,
        writes=True,
        runs_code=True,
        network=network,
        reason=("an interactive shell in the container -- anything may be "
                "typed into it" + (", and it was opened with network access"
                                   if network else "")))


def _interactive_approval_check(tool_name: str, params: dict) -> bool:
    """Whether OPENING an interactive shell needs a human yes (SS29, SS32).

    NOT `_shell_approval_check`, and the difference is the point. That one
    answers about the text it is handed; here the text is only the first
    line of a session whose LATER lines are covered by the same yes. Asking
    about the first line would mean `shell_interactive` with `pwd` was
    auto-approved as a read and handed back a shell that can run anything --
    the approval and the authority describing different calls, which is
    #157's shape.

    So the question is asked about what is actually being granted:
    `interactive_profile`, through the same mode ladder and the same
    `auto_approved` rule as every other shell call. Under `tiered` and
    `contained` that always asks, because it always runs code (§48, CE1) --
    and it asks through the rule rather than by hardcoding "always", so if
    the rule ever changes this follows it instead of contradicting it.
    """
    active = posture.current()
    mode = capability.validate_mode(active.shell_approval_mode,
                                    "shell_approval_mode in config.yaml")
    if mode == capability.ALWAYS:
        return True
    if mode == capability.NEVER:
        return False
    profile = interactive_profile(declared_network(params))
    containment = containment_for(profile, is_docker_available(), BACKEND_CONTAINER)
    if containment == UNAVAILABLE:
        # Nothing can run it, so there is nothing to approve;
        # `start_interactive` refuses with the instructions. Same polarity
        # note as `_shell_approval_check`'s.
        return False
    return not auto_approved(profile, containment)


def _interactive_approval_notice(params: dict, _context=None) -> str:
    """What the person answering is being asked to allow.

    It says the quiet part out loud (SS29): this yes is not for one command,
    it is for the session. A prompt that described only the first line would
    be telling the truth about the wrong thing.
    """
    network = declared_network(params)
    profile = interactive_profile(network)
    containment = containment_for(profile, is_docker_available(), BACKEND_CONTAINER)
    where = ("in a container" if containment == capability.CONTAINED
             else "with no container available")
    first = params.get("command", "") if isinstance(params, dict) else ""
    text = (f"Opens an interactive shell {where} and keeps it open. "
            f"APPROVING THIS APPROVES EVERYTHING THE AGENT LATER TYPES INTO "
            f"IT, not just the first line.")
    if isinstance(first, str) and first.strip():
        text += f" It starts by running: {first.strip()[:200]}"
    if network:
        text += " The call declared it needs the network, so egress is on."
    segment = _command_touches_protected(first)
    if segment is not None:
        text += f" That first line names {segment}, which is protected."
    hook = _command_touches_hook(first)
    if hook is not None:
        text += (f" That first line names {hook}, a file git runs on this "
                 f"machine at a commit.")
    return text


def uncontained_refusal(command: str, backend: str | None,
                        needs_root: bool = False, *, fallback: bool = False) -> str | None:
    """Refusals shared by the approval gate and both command handlers."""
    if needs_root:
        refusal = sudo_refusal(backend)
        if refusal is not None:
            return refusal
    if backend == BACKEND_HOST:
        active = posture.current()
        enabled = active.host_fallback_active if fallback else active.host_selectable
        if not enabled:
            return ("Host execution is disabled. Direct selection requires "
                    "host_commands in config.yaml and a local installation.")
        if _command_touches_protected(command) is not None:
            return "Host execution refused because the command names a protected path."
        if _command_touches_hook(command) is not None:
            return "Host execution refused because the command names a Git hook."
        return None
    if backend == BACKEND_SSH:
        if not ssh_enabled():
            return ssh_unavailable_reason()
        segment = _command_touches_protected(command)
        if segment is not None:
            # SS54. SS40's answer, reached by a different road: WSL is
            # refused because it demonstrably CAN write this harness's own
            # authority files, and SSH is refused because nothing here can
            # demonstrate that it cannot. `ssh localhost` is this machine,
            # and a remote that mounts this one is not visible from here
            # either -- so the question "is that path this harness's own?"
            # has no answer, and an unanswerable question is not a yes.
            return (
                f"This command names {segment}/, and a command over SSH is "
                f"refused rather than asked about when it does. This "
                f"harness cannot tell whether the remote host is a "
                f"different machine -- `ssh localhost` is this one, and a "
                f"remote that mounts this one looks the same from here -- "
                f"so it cannot tell whether that path is its own authority "
                f"files. Run it in the container, or do the work somewhere "
                f"inside the workspace.")
        hook = _command_touches_hook(command)
        if hook is not None:
            # ROADMAP_v3 §143 (HK3), for SS54's reason: `ssh localhost` is
            # this machine, and this harness cannot tell.
            return (
                f"This command names {hook}, a file git runs at a commit, "
                f"and a command over SSH is refused rather than asked about "
                f"when it does: this harness cannot tell whether the remote "
                f"host is this machine, where git would run it outside "
                f"every sandbox. Run it in the container, or leave that "
                f"file as it is.")
        return None
    if backend != BACKEND_WSL:
        return None
    if not wsl_enabled():
        return wsl_unavailable_reason()
    segment = _command_touches_protected(command)
    if segment is not None:
        return (
            f"This command names {segment}/, and a command in WSL is "
            f"refused rather than asked about when it does. In the "
            f"container that directory is mounted read-only, so a write "
            f"fails and a read is a documented risk you can accept. WSL "
            f"mounts nothing: a write there would succeed against this "
            f"harness's own authority files and would only be noticed at "
            f"the next launch. Run it in the container, or do the work "
            f"somewhere inside the workspace.")
    hook = _command_touches_hook(command)
    if hook is not None:
        # ROADMAP_v3 §143 (HK3), for SS40's reason: WSL mounts nothing.
        return (
            f"This command names {hook}, a file git runs on this machine at "
            f"a commit, and a command in WSL is refused rather than asked "
            f"about when it does. In the container the ones that exist are "
            f"mounted read-only; WSL mounts nothing, so a write there would "
            f"change what runs outside every sandbox at your next commit. "
            f"Run it in the container, or leave that file as it is.")
    return None


def execution_check(params: dict, parsed, backend: str | None, tool: str,
                    approved_prompt: ApprovalPrompt | None) -> tuple[bool, str | None]:
    """Use the final runtime answer for both consent verification and spawn."""
    refusal = uncontained_refusal(parsed.command, backend, parsed.needs_root)
    if refusal:
        return False, refusal
    refusal = classifier_refusal(parsed.command, backend,
                                 parsed.requires_network, parsed.needs_root)
    if refusal:
        return False, refusal
    up = is_docker_available() if backend in (None, BACKEND_CONTAINER) else False
    active = posture.current()
    fallback = host_fallback_for(backend, up)
    scope = approved_prompt.scope if approved_prompt is not None else None
    if backend != BACKEND_HOST and not fallback:
        if isinstance(scope, _HostExecution):
            return up, "The approved host call changed. Retry for a fresh approval."
        return up, None
    if fallback:
        refusal = uncontained_refusal(parsed.command, BACKEND_HOST, fallback=True)
        if refusal:
            return up, refusal
    if approved_prompt is not None:
        if scope == _HostExecution.for_call(tool, params):
            return up, None
        return up, ("The approved call did not cover this host execution. "
                    "Docker became unavailable or the call changed. Retry for "
                    "a fresh approval.")
    if active.auto_approve_host_commands and not _command_names_root(parsed.command):
        return up, None
    if active.shell_approval_mode == capability.NEVER:
        return up, ("Host execution requires explicit approval, but shell_approval_mode "
                    "is never. Only host_commands: allowed in config.yaml can "
                    "authorize ordinary commands without asking.")
    return up, ("Docker became unavailable or host approval was missing. "
                "Host execution requires explicit per-run approval. Retry for "
                "a fresh approval.")


def _clean_output(text: str) -> str:
    """The output policy, run on a whole stream before the sandbox cuts it.

    It says so when it changed something, because `check_output_policy` then
    finds nothing left to change and says nothing (`fetch_url` has the same
    line for the same reason, ROADMAP_v3 §52 RB2)."""
    clean = redact_output_text(text)
    if clean != text:
        logger.warning("Output policy altered shell output: credentials "
                       "replaced.")
    return clean


def run(params: dict, *, approved_prompt: ApprovalPrompt | None = None) -> dict:
    # `parsed.rationale` is deliberately never read below. It is shown
    # to a person and archived with the call; it has no part in what
    # runs or in whether it is allowed to (§42, RA2).
    parsed = ShellParams(**params)

    backend = declared_backend(params)
    docker_up, refusal = execution_check(params, parsed, backend, "shell", approved_prompt)
    if refusal:
        return {"error": refusal}

    try:
        # ROADMAP_v3 §141 (CP8): a command that failed the way a hardening
        # flag makes one fail ends with a line naming the flag.
        return presets.note_failure(run_sandboxed(
            command=parsed.command,
            workspace_dir=config.WORKSPACE_DIR,
            docker_available=docker_up,
            backend=backend,
            clean_output=_clean_output,
            needs_root=parsed.needs_root,
            # §28: the SAME classification the approval check made, so
            # routing cannot disagree with the decision to allow it --
            # the declaration included (§50), read off the validated
            # params here and off the raw ones at the gate, which is why
            # `declared_network` accepts only literal True.
            profile=classify_command(parsed.command, config.WORKSPACE_DIR,
                                     requires_network=parsed.requires_network),
        ))
    except SandboxUnavailable as e:
        return {"error": str(e)}
    except Exception as e:
        # INFO (batch 266): the result below says this; the file keeps the trace.
        logger.info("shell tool failed", exc_info=True)
        return {"error": f"Shell execution failed: {e}"}
