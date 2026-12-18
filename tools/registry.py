"""
tools/registry.py

MECHANISM, not policy: the single choke point every tool call passes
through. This is the only file that imports both security.permissions and
the individual tool modules; tool modules never import permissions
themselves.

ROADMAP_v2 §15:
  * every entry point takes an optional ToolContext, threaded from
    core/loop.py, and hands it to the policy functions ("stricter wins",
    D14 -- see security/permissions.py for the composition rule);
  * approval_needed() is where the tool's own dynamic approval_check is
    OR'd with the config/context lookup, so dispatch() and the loop's
    permission bridge cannot diverge (see its docstring);
  * schemas() advertises only what is actually callable;
  * register()/unregister() work at runtime (D15) for MCP (§17);
  * assert_permissions_declared() runs at import, after static
    registration (D24).
"""

import inspect
import logging
from typing import TYPE_CHECKING, Optional

import config
from agents import subagent_tool
from safety.policy_enforcement import (
    check_input_policy,
    check_output_policy,
    param_digest,
    redacted_values,
)
from security import posture
from security.permissions import (
    APPROVAL_BY_SHELL_MODE,
    assert_permissions_declared,
    is_tool_allowed,
    requires_approval,
)
from tools import argument_check, error_templates, isolation, outside_text, url_supply
from tools.base import (
    BUDGET_COMPUTE,
    BUDGET_HUMAN,
    BUDGET_IO,
    GRANT_ANYWHERE,
    GRANT_NEVER,
    GRANT_SIGNOFF_ONLY,
    OPENS_CALL,
    OPENS_SESSION,
    OPENS_THREAD,
    ToolSpec,
    assert_budget_declared,
    assert_grant_policy_declared,
)
from tools.builtin import (
    arxiv,
    ask_user,
    discrete_math,
    fetch_url,
    file_ops,
    forget,
    geometry,
    get_time,
    linear_algebra,
    load_skill,
    logic,
    pin,
    probability_stats,
    project_docs,
    propose_skill,
    read_source,
    remember,
    report_problem,
    shell,
    shell_sessions,
    symbolic_math,
    todo,
    unfold,
    web_search,
)
from tools.builtin._net_common import NetworkLimitReached

logger = logging.getLogger(__name__)

if TYPE_CHECKING:  # pragma: no cover - typing only
    from tools.context import RunInfo, ToolContext

# Handler parameter names dispatch() will inject, by signature inspection
# (ROADMAP_v2 §18). A tool handler that declares one of these receives the
# live value; handlers that don't are called with params only. Generalised
# so §23's response-channel tools can add a third name later without
# touching dispatch() again.
_INJECTABLE_PARAMS = (
    # §23 renamed permission_channel -> response_channel: it is no longer
    # permission-specific, and a tool that needs to ask a human anything
    # receives the same object the loop asks through.
    "parent_context", "parent_run", "response_channel",
    # §23 AC1b: the approved SUBSET from a subagent sign-off. The comment
    # above anticipated §23's tools adding a name here without reopening
    # dispatch(); this is that name.
    "signoff",
    # ROADMAP_v2 §21: the live ConversationMemory, for `pin`. The
    # comment above anticipated a third name arriving without touching
    # dispatch() again; this is it.
    "memory",
    # Batch 59: the core/agent_activity.py sink, for spawn_subagent. A
    # shell watching the agent stack has to learn about a run that
    # happens INSIDE a tool call, which is the one place a LoopEvent
    # cannot reach -- see that module for why. Injected rather than
    # threaded through params because it is a run-scoped value, exactly
    # like response_channel beside it.
    "activity",
    # ROADMAP_v3 §61 (CN7): the turn's CancelToken, for spawn_subagent. A
    # child run is the parent's turn continuing, so stopping the parent
    # stops it -- and the only way a value reaches a run that happens
    # INSIDE a tool call is this list, which is `activity`'s own argument
    # one line up.
    "cancel",
    # ROADMAP_v2 §47: the model's own id for THIS call. A tool that
    # creates something durable can then record which call created it,
    # which is what lets one line in a transcript find one row in the
    # database when a turn made three of them. Injected rather than put
    # in params, twice over: params are the MODEL'S, parsed from its
    # tool call, and a model that could write its own call id could
    # claim a line it did not make.
    "call_id",
    # ROADMAP_v3 §142 (LE6): whether a PERSON approved this call -- the
    # approval check in dispatch() answered "ask" and the callback said
    # yes. The four file tools re-ask the path question on the path they
    # are about to use, and a path that leads outside the workspace now is
    # used only when it was approved. Injected for `call_id`'s reason: a
    # model that could put it in params could approve its own call.
    "approved",
)


def schema_now(spec: ToolSpec) -> dict:
    """The schema `spec` offers now: its `current_schema()` where it
    declares one, otherwise `schema` (ROADMAP_v4 §165, FM3)."""
    return spec.current_schema() if spec.current_schema else spec.schema


class ToolCallDenied(Exception):
    """Raised when policy blocks a tool call outright, or an approval was
    required and not given."""


class ToolRegistry:
    def __init__(self) -> None:
        self._tools: dict[str, ToolSpec] = {}
        # name -> the subset of _INJECTABLE_PARAMS the handler declares.
        # Cached at register() so dispatch() never re-inspects per call.
        self._injectable: dict[str, tuple] = {}

    def register(self, spec: ToolSpec) -> None:
        self._tools[spec.name] = spec
        self._injectable[spec.name] = self._declared_injections(spec.handler)

    @staticmethod
    def _declared_injections(handler) -> tuple:
        """Which injectable run-scoped values this handler wants. A
        handler opts in simply by naming a parameter (e.g.
        `def run(params, parent_context)`); everything else stays a
        params-only call so the existing twelve tools are untouched."""
        try:
            names = set(inspect.signature(handler).parameters)
        except (TypeError, ValueError):  # builtins / un-introspectable
            return ()
        return tuple(p for p in _INJECTABLE_PARAMS if p in names)

    def unregister(self, tool_name: str) -> None:
        """Runtime removal (D15). An MCP server disconnecting drops its
        tools mid-session, so a name that was valid a moment ago becomes
        a reachable state rather than a programmer error -- which is why
        dispatch() keeps its unknown-tool guard.

        Idempotent: removing an absent name is not an error, because
        disconnect handling can run more than once for the same server.
        """
        self._tools.pop(tool_name, None)
        self._injectable.pop(tool_name, None)

    def _advertised(self, name: str, spec, context,
                    images: bool = False, *, supplied: bool = False,
                    problems: bool = False) -> bool:
        """The two §15 filters, shared by schemas() and
        headless_hidden(): policy allowability plus the tool's own
        "nothing to act on" signal -- and, since ROADMAP_v3 §81 (IM6), a
        third: a tool whose result carries an image is offered only where
        the caller says images can be delivered.

        `images` DEFAULTS FALSE, so a caller that never heard of images
        hides such a tool rather than offering one whose result the model
        could not see. The loop is the one caller that knows the answer,
        and it passes it."""
        if not is_tool_allowed(name, context):
            return False
        if spec.available_check is not None and not spec.available_check():
            return False
        if spec.returns_images and not images:
            return False
        # ROADMAP_v3 §113 (WT3): read_source, where the run has supplied
        # files for it to read. DEFAULTS FALSE for images' reason above.
        if spec.reads_supplied and not supplied:
            return False
        # ROADMAP_v4 §164 (PB1): report_problem, where the run keeps a
        # problem log. DEFAULTS FALSE for the same reason.
        if spec.reports_problems and not problems:
            return False
        return True

    def _answered_by_grant(self, tool_name: str, granted) -> bool:
        """Whether a pre-flight grant has ALREADY answered this tool's
        approval question (§25 R15).

        `callable_only` below asks "can anything ask?". Since §25 that is
        the wrong question by itself: a grant is an answer given early, so
        the question is "can anything answer FOR THIS TOOL?" -- and a
        granted tool is answerable with no channel at all. #156 is the gap
        between those two sentences: `--grant-tools X` with no `--attended`
        built a grant the enforcement path honoured and the advertisement
        path never saw, so the model was never told the tool existed and
        never emitted the call.

        TWO checks, and both are RE-derived here rather than trusted from
        the set -- the same discipline core/loop.py applies before honouring
        a grant, because a stale or hand-built `RunInfo` must not widen what
        is advertised any more than it can widen what is dispatched:

          grantable()   R2. A tool deciding approval from its PARAMS was
                        never consented to by name, so a grant naming one
                        answers nothing.
          grant_policy  R13, and it must be `== GRANT_ANYWHERE` rather than
                        `!= GRANT_NEVER`. Both callers of this reach it only
                        when the run is HEADLESS, and headless is precisely
                        the unattended case GRANT_SIGNOFF_ONLY exists to
                        exclude: R13 admits `write_project_doc` to the §18
                        sign-off because a human is answering in the moment
                        about one named agent, and refuses it to ten
                        unattended passes on one launch-time tick. A
                        headless run has no human answering in the moment,
                        so the looser test would readmit it exactly where
                        the argument was written against.

        THIS IS THE SAME PREDICATE `candidates()` USES, and deliberately so.
        That function decides what may be OFFERED to an unattended run and
        this one decides what a grant then makes VISIBLE to it -- one
        question, so one answer. Written `!= GRANT_NEVER` first, which let
        `write_project_doc` through here while `candidates()` refused it:
        #67/#133's own shape, reappearing inside the batch that generalised
        it. Neither the CLI nor the TUI nor a subagent sign-off can put a
        SIGNOFF_ONLY name into a headless grant today, so nothing was
        reachable -- but "unreachable" is a fact about the callers, and this
        is a claim about the policy.

        Shared by schemas() and headless_hidden() rather than written out
        twice -- those two must agree about what is hidden, and #67/#133
        are what a shared mechanism with a duplicated policy costs.
        """
        return (bool(granted)
                and tool_name in granted
                and self.grantable(tool_name)
                and self.grant_policy(tool_name) == GRANT_ANYWHERE)

    def is_advertised(
        self, tool_name: str, context: Optional["ToolContext"] = None,
        callable_only: bool = False,
        granted: Optional[set] = None,
        images: bool = False,
        *,
        supplied: bool = False,
        problems: bool = False,
    ) -> bool:
        """Whether schemas() would advertise this tool right now.

        THE WHOLE ADVERTISEMENT QUESTION IN ONE PLACE, and the reason
        is one method up: _answered_by_grant is shared by schemas()
        and headless_hidden() because "those two must agree about
        what is hidden, and #67/#133 are what a shared mechanism with
        a duplicated policy costs". #68 is the same sentence with a
        third party to the agreement -- prompts.system_prompts's
        catalogs, whose prose INSTRUCTS the model to call a tool.

        That third caller asked `is_allowed(name, context)` instead,
        which is POLICY: it answers "is this tool permitted", not
        "can this run call it". A research pass is headless, so
        spawn_subagent is permitted, hidden from the schema list, and
        named in the run's own headless_hidden() warning -- while the
        prompt told the model to spawn one. The harness stated the
        contradiction to its log and to the model in the same breath.

        A PREDICATE RATHER THAN `name in [s["name"] for s in
        schemas()]`: the schema list is built where the run is, and
        the prompt is built before the run exists. Both need the
        answer; only one is in a position to enumerate.
        """
        spec = self._tools.get(tool_name)
        if spec is None:
            return False
        if not self._advertised(tool_name, spec, context, images,
                                supplied=supplied, problems=problems):
            return False
        return not (callable_only
                    and self.approval_needed(tool_name, {}, context)
                    and not self._answered_by_grant(tool_name, granted))

    def schemas(
        self, context: Optional["ToolContext"] = None,
        callable_only: bool = False,
        granted: Optional[set] = None,
        images: bool = False,
        *,
        supplied: bool = False,
        problems: bool = False,
    ) -> list[dict]:
        """What gets sent to the LLM's `tools` parameter each call.

        Only tools that are actually callable are advertised. Advertising
        an uncallable tool is not harmless: the model keeps choosing it,
        burns a turn per attempt, and the only signal is a denial string
        inside a tool result. That is precisely the damage the `fetch_url`
        defect did for its whole life (D24), so §15 fixes the shape as
        well as the instance.

        Filters, deliberately distinct:
          * is_tool_allowed(name, context) -- policy. Global config AND
            every active layer's restriction.
          * spec.available_check() -- the tool's own "I have nothing to
            act on yet" signal (load_skill with an empty skill catalog).
          * callable_only (§18, user-widened headless callability rule) --
            when the run has no response_channel, a tool whose
            approval_needed() is True for empty params is UNCALLABLE in
            this configuration (nothing can grant the approval), so it is
            not advertised. autoApproved MCP servers and approval-free
            tools pass; approval-gated ones drop. The loop pairs this with
            a once-per-process WARNING naming what was hidden -- no quiet
            invisibility (the fetch_url lesson).
          * granted (§25 R15) -- names a pre-flight grant already answered
            for. Those stay advertised even with no channel, because the
            approval question HAS an answer; see _answered_by_grant.
          * images (ROADMAP_v3 §81, IM6) -- whether an image in a tool
            result can reach the model in this run. A tool that declares
            `returns_images` is dropped when it cannot; see _advertised.
          * supplied (ROADMAP_v3 §113, WT3) -- whether this run holds files
            the user supplied. A tool that declares `reads_supplied` is
            dropped when it does not.
          * problems (ROADMAP_v4 §164, PB1) -- whether this run keeps a
            problem log, which only a research pass does. A tool that
            declares `reports_problems` is dropped when it does not.

        WHAT callable_only GUARANTEES, stated because the converse does not
        hold and #158 is what assuming it costs: it means SOME call shape
        is callable, not that every one is. The probe is
        approval_needed(name, {}), and for a tool whose approval_check
        reads the params -- read/write/edit on a path, shell on a command --
        the empty dict is a call the model will never make. `write` resolves
        an empty path inside the workspace, so it survives this filter and
        is then denied per out-of-workspace call. That is deliberate (an
        in-workspace write IS callable headless), but it means a survivor
        of this filter is not a promise about any particular call.
        """
        return [schema_now(spec) for name, spec in self._tools.items()
                if self.is_advertised(name, context, callable_only,
                                      granted, images, supplied=supplied,
                                      problems=problems)]

    def mcp_approvals(self) -> dict[str, bool]:
        """Approval requirements for connected MCP tools allowed by global policy."""
        return {name: self.approval_needed(name, {}) for name in tuple(self._tools)
                if name.startswith("mcp__") and self.is_allowed(name)}

    def headless_hidden(
        self, context: Optional["ToolContext"] = None,
        granted: Optional[set] = None,
        images: bool = False,
    ) -> list[str]:
        """Names that would be advertised with a response_channel but
        are dropped by schemas(callable_only=True) -- i.e. advertised yet
        uncallable headless. The loop logs exactly this list once, so a
        tool hidden by the headless filter is named and explained rather
        than silently absent (the trade this project keeps deciding
        against).

        Takes `granted` for the same reason schemas() does, and it is not
        cosmetic: this list is what the WARNING names. A granted tool that
        is genuinely callable must not be reported as hidden, or the notice
        whose whole purpose is to stop invisibility starts producing a
        second kind of wrong answer.
        """
        # ADVERTISED ATTENDED AND NOT HEADLESS -- written as the two
        # calls it means rather than as the filter's negation, so the
        # list and the schemas can only disagree if is_advertised
        # disagrees with itself.
        return [
            name for name in self._tools
            if self.is_advertised(name, context, False, granted, images)
            and not self.is_advertised(name, context, True, granted, images)
        ]

    def image_hidden(
        self, context: Optional["ToolContext"] = None,
        granted: Optional[set] = None,
    ) -> list[str]:
        """ROADMAP_v3 §81 (IM6). Names that would be advertised if images
        could be delivered, and are dropped because they cannot. The loop
        logs exactly this list, once, for headless_hidden()'s reason: a
        tool the user enabled and the model never sees is named and
        explained, not silently absent.

        Written as the two calls it means, like headless_hidden() above,
        so the list and the schemas can only disagree if is_advertised
        disagrees with itself.
        """
        return [
            name for name in self._tools
            if self.is_advertised(name, context, False, granted, True)
            and not self.is_advertised(name, context, False, granted, False)
        ]

    def composed_url(self, tool_name: str, params: dict,
                     memory=None) -> Optional[str]:
        """The address this call would reach, when the model composed it
        (ROADMAP_v3 §148, UP1), or None.

        None also with no `memory`: a call with no conversation behind it is
        the harness's own -- `_retry_fetches` re-reading the run's record --
        and there is nothing to have supplied the address but that record.
        Total: params are whatever the model emitted.
        """
        spec = self._tools.get(tool_name)
        if (spec is None or spec.url_param is None or memory is None
                or not isinstance(params, dict)):
            return None
        url = params.get(spec.url_param)
        try:
            messages = memory.messages
        except Exception:  # noqa: BLE001 - asking is the fail-closed answer
            logger.warning("no messages to check %s's address against",
                           tool_name, exc_info=True)
            return url if isinstance(url, str) and url.strip() else None
        return url if url_supply.composed(url, messages) else None

    def carried_text(self, tool_name: str, params: dict,
                     memory=None) -> Optional["outside_text.Carried"]:
        """What this call's authority-bearing arguments carry from outside
        the conversation (ROADMAP_v4 §173, OT2), or None.

        None with `outside_text_check` off, with no `memory` (§148's
        reason: a call with no conversation behind it is the harness's
        own), and for a tool declaring no `authority_params`. Total:
        params are whatever the model emitted, and a thread that cannot be
        read asks, the fail-closed answer.
        """
        spec = self._tools.get(tool_name)
        if (spec is None or not spec.authority_params or memory is None
                or not isinstance(params, dict)
                or not posture.current().outside_text_check):
            return None
        try:
            messages = memory.messages
        except Exception:  # noqa: BLE001 - asking is the fail-closed answer
            logger.warning("no messages to check %s's arguments against",
                           tool_name, exc_info=True)
            return outside_text.UNREADABLE
        for param in spec.authority_params:
            found = outside_text.carried(param, params.get(param), messages)
            if found is not None:
                return found
        return None

    def approval_needed(
        self, tool_name: str, params: dict,
        context: Optional["ToolContext"] = None,
        memory=None,
    ) -> bool:
        """SINGLE SOURCE OF TRUTH for whether a call needs human approval.

        Both dispatch() and core/loop.py's permission bridge call this, so
        they can never disagree -- a path-dependent tool must surface a
        permission_request event the user can approve, not be silently
        denied by one check while the other reports no approval needed.

        §15 makes this an OR rather than an either/or. Previously a tool
        with an approval_check bypassed requires_approval() entirely,
        which would have made agent-level approval_overrides do nothing
        for read/write/edit/shell. Now:

            tool's own approval_check  OR  config/context requirement

        so a context can tighten a lenient default (an agent may demand
        approval for symbolic_math) but can never suppress a check the
        tool itself imposes (an agent declaring `shell: false` does NOT
        skip shell's non-inert-command gate).

        ROADMAP_v3 §148 (UP1) adds a third term: an address the model
        composed. `memory` is the thread the call is in; both callers pass
        the same one, so they still cannot disagree.

        ROADMAP_v4 §173 (OT4) adds a fourth: an authority-bearing argument
        that carries outside text. An OR like the rest, so no preset, grant
        or agent override that answers the other terms can answer it.
        """
        spec = self._tools.get(tool_name)
        tool_level = (
            spec.approval_check(tool_name, params)
            if spec is not None and spec.approval_check is not None
            else False
        )
        return (tool_level
                or requires_approval(tool_name, params, context)
                or self.composed_url(tool_name, params, memory) is not None
                or self.carried_text(tool_name, params, memory) is not None)

    def refusal_reason(
        self, tool_name: str, params: dict,
        context: Optional["ToolContext"] = None,
    ) -> Optional[str]:
        """Why this call would be refused before it is asked about,
        or None (§32 A7).

        The loop asks the registry, the same way it asks whether
        approval is needed at all -- which tools have pre-flight
        conditions is not the loop's knowledge.

        NOT AN ENFORCEMENT PATH. dispatch() still runs the handler and
        the handler still refuses; this only decides whether a human
        is put to a question whose answer cannot change the outcome.
        A refusal_check that wrongly returned a reason would therefore
        skip a prompt, never widen anything.
        """
        spec = self._tools.get(tool_name)
        if spec is None:
            return None
        # A tool's own check speaks first: it names the tool's own rule (a
        # protected path, a session cap), and every refusal_check is total
        # over whatever the model emitted (tests/test_tool_arguments.py).
        if spec.refusal_check is not None:
            reason = spec.refusal_check(params, context)
            if reason is not None:
                return reason
        # ROADMAP_v4 §153 (TE1-TE3): then the schema's own answer, for
        # built-in tools only (TE2).
        if config.CHECK_TOOL_ARGUMENTS:
            return argument_check.problems(tool_name, schema_now(spec), params)
        return None

    def is_allowed(
        self, tool_name: str, context: Optional["ToolContext"] = None,
    ) -> bool:
        """Whether policy permits this tool at all, in this context.

        The loop needs this to avoid prompting for a call it will refuse
        regardless. Exposed here rather than importing is_tool_allowed
        into core/loop.py: this file is the only one that talks to
        security.permissions, and that boundary is the point.
        """
        return is_tool_allowed(tool_name, context)

    def is_registered(self, tool_name: str) -> bool:
        """Whether a tool with this name is currently registered.

        Policy and registration are different questions (review §19-20
        f12): is_allowed answers "would policy refuse this call", and for
        unknown mcp__ names it says no-refuse by design -- the server may
        connect later. A caller that needs to know whether the tool
        EXISTS (e.g. §19's activation notice, which should flag a
        declared tool that is not callable right now) asks this.
        """
        return tool_name in self._tools

    def grantable(self, tool_name: str) -> bool:
        """Whether approving this tool BY NAME, before any call exists, is
        meaningful consent (ROADMAP_v2 §25, R2).

        False for any tool declaring its own approval_check. Those decide
        per call, from the params -- read/write/edit on a path outside the
        workspace, shell on a non-inert command -- so a name-level grant
        would authorise a call the user never saw. `shell` is the sharp
        case: granting the NAME would wave through every command for the
        rest of the run, which is not what anyone ticking a checkbox
        labelled "shell" is agreeing to.

        A registration-time property, not an inference about params, and
        the same rule for §18's subagent sign-off as for §25's pipeline
        grants -- one mechanism, so the two cannot drift into different
        ideas of what a grant covers. A non-grantable tool is not blocked:
        it falls back to being asked, exactly as it is today.
        """
        spec = self._tools.get(tool_name)
        return spec is not None and spec.approval_check is None

    def grant_scope(self, tool_name: str) -> Optional[str]:
        """"run" if approving this tool once covers the rest of the run.

        Mechanism, not policy: the loop asks rather than knowing which
        tools work this way, so the tool name stays out of core/loop.py.
        """
        spec = self._tools.get(tool_name)
        return spec.grant_scope if spec is not None else None

    def rationale_param(self, tool_name: str) -> Optional[str]:
        """Which param carries the agent's own stated reason,
        or None (§42, RA2).

        Mechanism, not policy, exactly like grant_scope above: the
        consumer asks rather than testing for the literal name
        `shell`. Two of them need this -- the approval prompt, which
        shows the reason, and the transcript digest, which skips it --
        and neither is a place for a tool name to live.
        """
        spec = self._tools.get(tool_name)
        return spec.rationale_param if spec is not None else None

    def rationale_for(self, tool_name: str, params: dict):
        """The agent's stated reason for THIS call, or None.

        The VALUE, so no caller has to know the key. core/loop.py puts
        the result on the approval request and the shells render it;
        `tui/screens.py` imports nothing from this package and that
        stays true because what travels is a string.

        Empty and whitespace-only collapse to None, so a model that
        supplies the key with nothing in it is treated as the omission
        it is -- the prompt says so rather than showing a blank space
        where a reason should be.
        """
        key = self.rationale_param(tool_name)
        if not key or not isinstance(params, dict):
            return None
        value = params.get(key)
        if not isinstance(value, str) or not value.strip():
            return None
        return value.strip()

    def headline_param(self, tool_name: str) -> Optional[str]:
        """Which param is the SUBJECT of this tool's approval question,
        or None (§46, EP2).

        Mechanism, not policy, exactly like rationale_param above: the
        consumer asks rather than testing for the literal name `shell`.
        """
        spec = self._tools.get(tool_name)
        return spec.headline_param if spec is not None else None

    def headline_for(self, tool_name: str, params: dict):
        """The thing THIS call is asking permission to do, or None.

        The VALUE, so no caller has to know the key -- `tui/screens.py`
        imports nothing from this package and that stays true because
        what travels is a string.

        NOT `str()`-coerced, and that is the point rather than an
        oversight. `classify_command` is total precisely because the
        model's tool input reaches the approval gate unvalidated
        (`ShellParams` does not run until `run()`), so `command` can be
        a list, a dict or None here. A non-string coerced to
        `"['cat', '/etc/passwd']"` would put a fabricated command in
        the one place on the screen that must be verbatim; returning
        None instead drops the pinned block and leaves the payload --
        rendered whole, showing the real shape -- as the only account
        of the call. The prompt still says what it is, because the
        notice reports UNKNOWN for exactly this input.

        Empty and whitespace-only collapse to None for
        `rationale_for`'s reason: a key supplied with nothing in it is
        the omission it looks like.
        """
        key = self.headline_param(tool_name)
        if not key or not isinstance(params, dict):
            return None
        value = params.get(key)
        if not isinstance(value, str) or not value.strip():
            return None
        return value.strip()

    def call_digest(self, tool_name: str, params) -> str:
        """The transcript's one-line summary of a tool call.

        THE ONE PRODUCER (§42, RA3). `param_digest` is pure and knows
        nothing about tools; this knows which param a tool declared as
        its rationale and drops it, because that field is prose for a
        person and would take sixty of the digest's hundred and forty
        characters -- leading the line about half the time, since the
        key order is the model's.

        Three consumers went through `param_digest` directly before
        this: the TUI's `▸ name` line, the research pipeline's tool
        rows, and §27's replay of the archive. Teaching each of them
        the lookup would be three copies of one rule, which is the
        producer/consumer shape `param_digest`'s own docstring calls
        this project's canonical bug.
        """
        key = self.rationale_param(tool_name)
        return param_digest(params, omit=(key,) if key else ())

    def call_links(self, tool_name: str, params) -> tuple:
        """The untruncated values behind that summary (batch 65).

        `call_digest` caps a value at 60 characters, which is shorter
        than most real URLs, so the transcript resolves a truncated
        span against these to arm a ctrl+click. Redacted, and with any
        value the redactor rewrote dropped -- `redacted_values` says
        why a target may never come from the raw params.

        THE SAME `omit`, which is the whole reason this sits here
        rather than being called direct (Section 42, RA3): the two
        halves describe one call, and a candidate drawn from a
        parameter the line does not show is a target no span could
        resolve to.
        """
        key = self.rationale_param(tool_name)
        return redacted_values(params, omit=(key,) if key else ())

    def opens_thread(self, tool_name: str) -> bool:
        """Whether a call to this tool creates a thread of its own (§47).

        Mechanism, not policy, exactly like request_kind below: a reader
        asks rather than knowing that spawn_subagent is special. Two
        consumers -- core/replay.py, deciding what a stored tool line
        carries, and the TUI, deciding which live line to arm -- and one
        declaration between them.

        False for an unknown tool, which is what an MCP tool registered
        at runtime is until it says otherwise.
        """
        spec = self._tools.get(tool_name)
        return bool(spec is not None and spec.opens_thread)

    def opens_session(self, tool_name: str) -> bool:
        """Whether a call to this tool starts a background session (§49,
        SS14). `opens_thread`'s sibling, and False for an unknown tool for
        the same reason."""
        spec = self._tools.get(tool_name)
        return bool(spec is not None and spec.opens_session)

    def opens(self, tool_name: str) -> tuple:
        """What a call to this tool OPENS: `("thread",)`, `("session",)` or
        `("call",)` (§47, extended by §49 SS14, widened by §55 TR7).

        THE ONE QUESTION A CONSUMER ASKS, and the reason the two flags above
        are not read directly outside this class. core/replay.py and the TUI
        each decide what a tool line carries; before this they asked
        `opens_thread` and would each have had to grow the same second
        branch, which is how the live line and the replayed one come to
        disagree about what is clickable -- the exact divergence
        `opens_thread`'s own docstring exists to prevent, one kind over.

        THERE IS NO LONGER AN EMPTY ANSWER, and the contract that replaced
        it is the one thing to read here before changing a caller. Until
        §55 this returned `()` for a line that opened nothing, and the two
        consumers paired that falsy tuple with a call id as their gate:
        `opens and call_id`. TR7 makes every call openable -- its own
        params and its own result, which is the half of a tool call nothing
        rendered -- so the kind is always present and THE CALL ID IS THE
        ONLY GATE. A call the model made without an id cannot be looked up
        in the archive and is the one unarmed line.

        OPENS_CALL IS ANSWERED WITHOUT A REGISTRY LOOKUP, deliberately.
        `opens_thread` and `opens_session` are False for a tool this
        registry has never seen -- which is what an MCP tool registered at
        runtime is until it says otherwise, and what a tool removed between
        a thread being written and being replayed is for ever. Neither of
        those is a reason to hide a stored result: the archive holds the
        call and its result whatever this process knows about the tool, so
        the fallback is a property of the ARCHIVE rather than of the
        registry, and asking would only teach it to lie about old threads.

        A tuple rather than a string because the two consumers carry
        `(kind, call id)` into style metadata as one unit, and because the
        shape outlived the falsy contract that first chose it.
        """
        if self.opens_thread(tool_name):
            return (OPENS_THREAD,)
        if self.opens_session(tool_name):
            return (OPENS_SESSION,)
        return (OPENS_CALL,)

    def parallel(self, tool_name: str) -> bool:
        """Whether several calls to this tool in one response may run at
        the same time (§47 slice 8, NA9).

        Mechanism, not policy, in `opens_thread`'s exact shape and for its
        reason: core/loop.py partitions a response by asking, so the file
        that decides what runs concurrently names no tool.

        False for an unknown tool, which is what an MCP tool registered at
        runtime is until it says otherwise -- and the answer that keeps a
        stranger's tool sequential, which is the safe one here.
        """
        spec = self._tools.get(tool_name)
        return bool(spec is not None and spec.parallel)

    def request_kind(self, tool_name: str) -> str:
        """Which kind of question approving this tool asks (§23).

        Mechanism, not policy, exactly like grant_scope above: the loop
        asks rather than knowing that spawn_subagent is special.
        """
        spec = self._tools.get(tool_name)
        return spec.request_kind if spec is not None else "approval"

    def grant_policy(self, tool_name: str) -> str:
        """How far approving this tool BY NAME goes (§25 R13).

        Mechanism, not policy, in the same shape as grant_scope and
        request_kind above: the two callers ask rather than each keeping
        their own idea of which names are special. That is the whole
        substance of #67 -- `grantable()` was genuinely shared while the
        exclusion list lived in one caller's module, so the §18 sign-off
        and the §25 pipeline held different ideas of what a grant covers.

        An undeclared `mcp__*` tool is GRANT_ANYWHERE. Those names exist
        only at connection time, they are the picker's real population,
        and R1's argument -- the tool's own description is the whole of
        informed consent, because MCP exposes no read-only/write metadata
        -- was written about exactly them.

        Anything else undeclared is GRANT_NEVER, failing closed.
        assert_grant_policy_declared() makes that branch unreachable for
        statically registered tools, exactly as D24's import check makes
        _default_for_unknown_tool's unreachable for them.
        """
        spec = self._tools.get(tool_name)
        declared = getattr(spec, "grant_policy", None)
        if declared is not None:
            return declared
        return GRANT_ANYWHERE if tool_name.startswith("mcp__") else GRANT_NEVER

    def prepare(
        self, tool_name: str, params: dict,
        context: Optional["ToolContext"] = None,
        response_channel=None,
    ) -> Optional[str]:
        """Ask what the call needs before its gate answers, or None
        (ROADMAP_v3 §149, ST5): the refusal, or nothing to stop it.

        FAILS CLOSED. A hook that raises refuses the call with a sentence
        that says so, rather than letting it reach a gate that would read a
        store nobody opened -- and unlike a gate's exception, it does not
        end the turn, since this one runs before anything is decided.
        """
        spec = self._tools.get(tool_name)
        if spec is None or spec.prepare is None:
            return None
        try:
            return spec.prepare(params, context, response_channel)
        except Exception:  # noqa: BLE001 - fail closed, never end the turn
            logger.exception("prepare for %r failed", tool_name)
            return (f"{tool_name} could not ask what it needed before "
                    f"running, so nothing ran. The error is in the log.")

    def request_payload(
        self, tool_name: str, params: dict,
        context: Optional["ToolContext"] = None,
    ) -> dict:
        """Extra payload fields for that question, or {}.

        Never raises, for approval_notice's reason: a tool whose payload
        callable blows up must still be answerable. It degrades to an
        empty dict, which for a sign-off means no candidates -- and
        interaction.decode intersects the answer with the candidates, so
        the safe consequence follows automatically rather than needing a
        second rule here.
        """
        spec = self._tools.get(tool_name)
        if spec is None or spec.request_payload is None:
            return {}
        try:
            return dict(spec.request_payload(params, context) or {})
        except Exception:  # noqa: BLE001 - a broken payload must not block
            logger.warning("request_payload for %r failed", tool_name,
                           exc_info=True)
            return {}

    def approval_notice(
        self, tool_name: str, params: dict,
        context: Optional["ToolContext"] = None,
        memory=None,
        parent_run: Optional["RunInfo"] = None,
    ) -> Optional[str]:
        """Extra text for the approval prompt, or None.

        Never raises: a tool whose notice callable blows up must still be
        approvable, because the alternative is a prompt that cannot be
        rendered and therefore a call that can never be allowed.

        A composed address (§148, UP3) is said first, in
        `url_supply.NOTICE`, before anything the tool adds.

        ROADMAP_v4 §156 (SC6). A notice callable that names `parent_run`
        or `memory` receives the run's identity and its conversation, by
        the same opt-in a handler uses; every other notice is still called
        with `(params, context)` alone.
        """
        spec = self._tools.get(tool_name)
        if spec is None:
            return None
        composed = (url_supply.NOTICE
                    if self.composed_url(tool_name, params, memory) is not None
                    else None)
        # ROADMAP_v4 §173 (OT3): and what an argument carries, next.
        found = self.carried_text(tool_name, params, memory)
        if found is not None:
            composed = "\n\n".join(
                part for part in (composed, outside_text.notice(found))
                if part)
        if spec.approval_notice is None:
            return composed
        try:
            wanted = self._declared_injections(spec.approval_notice)
            extra = {name: value for name, value in
                     (("parent_run", parent_run), ("memory", memory))
                     if name in wanted}
            own = spec.approval_notice(params, context, **extra)
        except Exception:  # noqa: BLE001 - a broken notice must not block
            logger.warning("approval_notice for %r failed", tool_name,
                           exc_info=True)
            own = None
        return "\n\n".join(part for part in (composed, own) if part) or None

    def dispatch(
        self, tool_name: str, params: dict,
        context: Optional["ToolContext"] = None,
        approval_callback=None,
        parent_run: Optional["RunInfo"] = None,
        response_channel=None,
        signoff=None,
        memory=None,
        activity=None,
        call_id=None,
        cancel=None,
    ) -> dict:
        # Unknown-tool guard: ValueError, deliberately NOT ToolCallDenied.
        # The two exception types separate "you misnamed it" from "policy
        # blocks you". This matters MORE since §15, not less -- runtime
        # unregister() makes a stale tool name a reachable state.
        if tool_name not in self._tools:
            raise ValueError(f"Unknown tool: {tool_name}")

        if not is_tool_allowed(tool_name, context):
            # Distinguish the two causes: the model can do something about
            # "not available in this context" (pick another tool for this
            # task) that it cannot about a global policy denial.
            if is_tool_allowed(tool_name, None):
                raise ToolCallDenied(
                    error_templates.not_available(tool_name))
            raise ToolCallDenied(error_templates.disabled(tool_name))

        # §32 A7 (#70). BEFORE the approval gate, and that order is the
        # whole fix. A call the tool will refuse must report the REAL
        # reason, and the approval check would otherwise get there
        # first: with the loop no longer asking (because it consulted
        # this same predicate), there is no approval_callback here, so
        # an unknown agent name came back as "spawn_subagent requires
        # approval and was not given" -- a cause that is not the cause,
        # and worse than the empty modal it replaced.
        #
        # RETURNED, not raised. This is the tool's own answer about its
        # own call -- the same dict its handler would have returned --
        # and ToolCallDenied means policy blocked you, which is a
        # different fact the model should be able to tell apart.
        #
        # Nothing executes past here, so the argument policy below has
        # nothing left to protect on this path.
        refused = self.refusal_reason(tool_name, params, context)
        if refused is not None:
            logger.info("%s refused before approval: %s",
                        tool_name, refused)
            # THROUGH THE REDACTOR, like every other result (batch 156,
            # A60). This was the one `return` in this function that did
            # not, and it is a result path: the success path, the
            # handler-exception path and the depth cap all pass the call
            # below, and this one went straight out.
            #
            # IT WAS NOT A THEORETICAL HOLE. Measured (batch 156) through
            # this very function: `spawn_subagent` with an `agent_name` of
            # `ghp_` plus 36 characters came back as "Unknown agent:
            # '<the whole token>' is not one of this harness's agents" --
            # the full credential, to the model and to the transcript,
            # from a value the model chose. And the harness has a scanner
            # for exactly that input: `check_input_policy` BELOW refuses
            # the same params with "an argument contains what looks like
            # a credential". The refusal returned above it, so both
            # scanners were skipped on one path -- §25 (R5) exists
            # because "the parameters were chosen by a model reading an
            # attacker's web page", and this is where that argument was
            # not being applied.
            #
            # THE SINK AND NOT THE PRODUCER, which is the same split the
            # handler containment two inches below uses: a refusal string
            # is written by whichever tool owns the gate, and this is the
            # one place that covers the next one. `tools/base.py` still
            # asks producers not to echo a value, for a reason that
            # survives this change and is stated there.
            return check_output_policy(tool_name, {"error": refused})

        spec = self._tools[tool_name]

        # ROADMAP_v3 §142 (LE6). False unless THIS check asked and a person
        # (or the loop carrying their answer) said yes; handed to the
        # handlers that declare `approved`, never read from params.
        person_approved = False
        if self.approval_needed(tool_name, params, context, memory=memory):
            approved = approval_callback(tool_name, params) if approval_callback else False
            if not approved:
                raise ToolCallDenied(error_templates.declined(tool_name))
            person_approved = True

        # §25 (R5): content policy on the ARGUMENTS, the mirror of the
        # check_output_policy call below. Runs AFTER the approval check,
        # deliberately -- approving a call does not authorise smuggling a
        # credential out inside it, and a user who just clicked Allow is
        # the last person positioned to notice that the parameters were
        # chosen by a model reading an attacker's web page.
        refusal = check_input_policy(tool_name, params)
        if refusal is not None:
            logger.warning("%s", refusal)
            raise ToolCallDenied(refusal)

        # §18: hand the live run-scoped values to handlers that declared
        # them (spawn_subagent wants both). Handlers that didn't are
        # called with params only -- the twelve pre-§18 tools are
        # byte-for-byte untouched by this.
        # An explicit map, not a ternary. The two-value version silently
        # mis-injected any THIRD name: _declared_injections would advertise
        # it and dispatch would hand it parent_run, a wrong-typed value
        # with no error at register or dispatch time. A name added to
        # _INJECTABLE_PARAMS and forgotten here now raises immediately.
        available = {
            "parent_context": context,
            "parent_run": parent_run,
            "response_channel": response_channel,
            "signoff": signoff,
            "memory": memory,
            "activity": activity,
            "call_id": call_id,
            "cancel": cancel,
            "approved": person_approved,
        }
        injected = {p: available[p] for p in self._injectable.get(tool_name, ())}
        try:
            # §31 (H2). A BUDGET_COMPUTE tool is a pure function of its
            # params with nothing bounding it from the inside, so it runs
            # in a child this call can actually kill. Everything else is
            # called exactly as before -- an io tool carries its own
            # bound and a human one blocks on a person, and an outer
            # clock over either would stop WAITING without stopping the
            # work, which is the mechanism H7 rejects.
            #
            # The branch is HERE, inside the containment try and at the
            # one place a handler is ever invoked, rather than inside the
            # six tools. A tool that isolated itself could not be called
            # plainly by a test, and every test in test_math_tools.py
            # would then be measuring the transport instead of the maths.
            # (The count that used to stand here said 123 and was 131 by
            # the time anyone checked, and 141 after batch 131 -- the
            # ARGUMENT never needed the number, which is why it is gone
            # rather than corrected.)
            #
            # `injected` is not passed: nothing in _INJECTABLE_PARAMS
            # survives a process boundary, and assert_budget_declared
            # rejects the pairing at import so this cannot silently drop
            # a value a handler wanted.
            if spec.budget == BUDGET_COMPUTE:
                result = isolation.run_isolated(
                    spec.handler, params, config.TOOL_COMPUTE_TIMEOUT_S,
                    tool_name=tool_name)
            else:
                result = spec.handler(params, **injected)
        except NetworkLimitReached as e:
            # ROADMAP_v3 §53 (IO6). A refusal, not a failure: the model
            # reads the meter's own sentence, which says what is full and
            # when room returns, rather than "<tool> failed: ...". No
            # traceback -- nothing is broken -- and no warning here, because
            # the meter has already said it once for the whole run of
            # refusals. ABOVE the containment below, which would otherwise
            # log it as a crash.
            result = {"error": e.reason}
        except Exception as e:  # noqa: BLE001 -- contained on purpose
            # A raising tool used to take the whole run down with it. In
            # chat that is a lost turn; in the research pipeline it is a
            # ten-pass run flipped to status='failed' by one transient
            # network error inside one pass, which is how arxiv_search's
            # http:// redirect presented.
            #
            # Contained HERE, at the boundary that turns a handler into a
            # tool result, rather than in each tool: this covers the
            # twelve built-ins, every future one, and every MCP server,
            # which is third-party code that can raise anything at all.
            # The two tools that had their own raise-after-retries path
            # were also changed to return, so the model gets a specific
            # message rather than this generic wrapper -- this is the
            # backstop, not the primary route.
            #
            # ToolCallDenied does NOT reach here: every raise of it is
            # above, before the handler runs. That is deliberate -- a
            # policy denial is the caller's to handle (core/loop.py turns
            # it into an error result with its own wording), not something
            # to flatten into a tool failure.
            #
            # logger.exception, not warning: the traceback is how a real
            # bug in a handler stays findable now that it no longer
            # crashes the process. The MODEL sees only the message.
            #
            # This line fires BEFORE check_output_policy below, and for a
            # long time that meant the unredacted message and traceback
            # were on disk while the result the model saw was clean --
            # the exact threat the comment below describes, bypassed for
            # the one sink it did not name (#132). The log is redacted at
            # the FORMATTER now (logging_setup._RedactingFormatter), so
            # this ordering is no longer load-bearing and no call site
            # has to remember.
            logger.exception("Tool %s raised; returning it as an error "
                             "result.", tool_name)
            result = {"error": f"{tool_name} failed: {e}"}
        # ROADMAP §8 secret redaction -- a post-call filter, not a pre-call
        # gate. Load-bearing: §15's own Rev. 2 sketch dropped this line,
        # which would have deleted the redaction layer outright in the
        # section whose subject is tightening permissions.
        #
        # The error path above goes through it TOO, and must: an exception
        # message routinely carries the request that produced it, and for
        # an HTTP client that means a URL with an API key in the query
        # string. Redacting only the success path would make a failing
        # tool the way secrets escape.
        #
        # Scans EVERY value now, not an allowlist of keys (#47): the two
        # search tools return `results` and were never covered by the set
        # that held `result`.
        result = check_output_policy(tool_name, result)
        return result


registry = ToolRegistry()

# R13: EVERY static registration declares a grant policy, including the
# tools that are not approval-gated today and so never reach either grant
# path. That is deliberate and is the reason the field is required rather
# than inferred: whether a tool is gated is CONFIG-dependent (a user may
# gate web_search in config.ToolApprovals), so a policy derived from
# today's gating would be answered by whoever edited settings, not by
# whoever registered the tool. Declaring it here keeps the answer
# config-independent and next to the tool it is about.
registry.register(ToolSpec("web_search", web_search.TOOL_SCHEMA, web_search.run, grant_policy=GRANT_ANYWHERE, budget=BUDGET_IO))
# ROADMAP_v3 §148 (UP1): an address the model composed asks; see url_param.
registry.register(ToolSpec("fetch_url", fetch_url.TOOL_SCHEMA, fetch_url.run, grant_policy=GRANT_ANYWHERE, budget=BUDGET_IO, url_param="url"))
registry.register(ToolSpec("get_time", get_time.TOOL_SCHEMA, get_time.run, grant_policy=GRANT_ANYWHERE, budget=BUDGET_IO))
registry.register(ToolSpec("arxiv_search", arxiv.TOOL_SCHEMA, arxiv.run, grant_policy=GRANT_ANYWHERE, budget=BUDGET_IO))
registry.register(ToolSpec("symbolic_math", symbolic_math.TOOL_SCHEMA, symbolic_math.run, grant_policy=GRANT_ANYWHERE, budget=BUDGET_COMPUTE))
registry.register(ToolSpec("linear_algebra", linear_algebra.TOOL_SCHEMA, linear_algebra.run, grant_policy=GRANT_ANYWHERE, budget=BUDGET_COMPUTE))
registry.register(ToolSpec("probability_stats", probability_stats.TOOL_SCHEMA, probability_stats.run, grant_policy=GRANT_ANYWHERE, budget=BUDGET_COMPUTE))
registry.register(ToolSpec("discrete_math", discrete_math.TOOL_SCHEMA, discrete_math.run, grant_policy=GRANT_ANYWHERE, budget=BUDGET_COMPUTE))
registry.register(ToolSpec("logic", logic.TOOL_SCHEMA, logic.run, grant_policy=GRANT_ANYWHERE, budget=BUDGET_COMPUTE))
registry.register(ToolSpec("geometry", geometry.TOOL_SCHEMA, geometry.run, grant_policy=GRANT_ANYWHERE, budget=BUDGET_COMPUTE))
# The four param-dependent tools. grantable() already returns False for
# them -- an approval_check means the answer depends on the path or the
# command, so a name-level grant would authorise a call nobody saw -- and
# the policy field says the same thing from the other side. Both are
# checked at both call sites; neither is load-bearing alone.
#
# read/write/edit also carry a refusal_check (§32 A7): any path resolving
# into a PROTECTED_SEGMENTS directory (`.venastine/`) is denied outright,
# pre-approval, so no human is asked a question the tool would refuse
# anyway. The handlers re-test -- the refusal_check is the
# prompt-suppression half, not the enforcement.
#
# ROADMAP_v3 §142 (LE3, LE4): all four carry the notice that says where the
# path really goes and the `warning` both shells mark a prompt with, from
# the one `file_ops.approval_view`; and each handler declares `approved`.
registry.register(ToolSpec("read", file_ops.READ_TOOL_SCHEMA, file_ops.read_run, approval_check=file_ops._file_approval_check, refusal_check=file_ops._refusal_for("read"), approval_notice=file_ops.approval_notice_for("read"), request_payload=file_ops.request_payload_for("read"), grant_policy=GRANT_NEVER, budget=BUDGET_IO))
# ROADMAP_v3 §81 (IM1, IM6). `read`'s path rules exactly -- the same approval
# check and the same refusal shape -- plus `returns_images`, which keeps it
# off the schema list wherever the image could not reach the model.
registry.register(ToolSpec("view_image", file_ops.VIEW_IMAGE_TOOL_SCHEMA, file_ops.view_image_run, approval_check=file_ops._file_approval_check, refusal_check=file_ops._refusal_for("view_image"), approval_notice=file_ops.approval_notice_for("view_image"), request_payload=file_ops.request_payload_for("view_image"), grant_policy=GRANT_NEVER, budget=BUDGET_IO, returns_images=True))
# ROADMAP_v3 §113 (WT3). Pages through the files the user supplied for THIS
# research run, which the harness read and redacted when they answered; it
# opens nothing itself. `reads_supplied` keeps it off every run that holds
# none. Ungated: it can reach only what the user put in that run's folder.
registry.register(ToolSpec("read_source", read_source.TOOL_SCHEMA, read_source.run, grant_policy=GRANT_ANYWHERE, budget=BUDGET_IO, reads_supplied=True))
# ROADMAP_v4 §164 (PB1, PB2). Keeps a report in the research run's problem
# log, which only a research pass has; `reports_problems` keeps it off every
# other thread. Ungated: it changes nothing but that log. Offered only when
# `report_problems` is on, because it changes what the model in a pass is
# offered.
registry.register(ToolSpec("report_problem", report_problem.TOOL_SCHEMA, report_problem.run, grant_policy=GRANT_ANYWHERE, budget=BUDGET_IO, reports_problems=True, available_check=report_problem.available))
registry.register(ToolSpec("write", file_ops.WRITE_TOOL_SCHEMA, file_ops.write_run, approval_check=file_ops._file_approval_check, refusal_check=file_ops._refusal_for("write"), approval_notice=file_ops.approval_notice_for("write"), request_payload=file_ops.request_payload_for("write"), grant_policy=GRANT_NEVER, budget=BUDGET_IO, authority_params=("path",)))
registry.register(ToolSpec("edit", file_ops.EDIT_TOOL_SCHEMA, file_ops.edit_run, approval_check=file_ops._file_approval_check, refusal_check=file_ops._refusal_for("edit"), approval_notice=file_ops.approval_notice_for("edit"), request_payload=file_ops.request_payload_for("edit"), grant_policy=GRANT_NEVER, budget=BUDGET_IO, authority_params=("path",)))
# §28: approval_notice carries the capability profile into the prompt.
# The command text is already in the params; what it does not show is
# WHERE it runs, and "cat /etc/shadow" does not look like a host read.
registry.register(ToolSpec("shell", shell.TOOL_SCHEMA, shell.run, approval_check=shell._shell_approval_check, prepare=shell.shell_prepare, approval_notice=shell._shell_approval_notice, grant_policy=GRANT_NEVER, budget=BUDGET_IO, rationale_param="rationale", headline_param="command", authority_params=("command",)))
# ROADMAP_v3 §49 (SS11, SS16, SS17). Five tools over background and monitor
# sessions, and the two that START one are `shell` with a lifetime: the same
# approval_check OBJECT, because a session runs a command and a second gate
# over it would be the ratchet G3 removed -- _assert_shell_mode_exemption
# below requires that identity, which is what ties the missing
# `tool_approvals` field to the gate that replaces it.
#
# available_check rather than a permission: all seven are hidden wherever
# nothing will wake the run when a session reports (a research pass, any run
# outside a chat turn or a subagent). A start is refused there too, by
# refusal_check before any approval prompt and again in the handler -- but
# advertising a tool that can only be refused is the D24 defect, and under
# `shell_approval_mode: never` nothing else would stop a pass calling it.
# SS14: the three START tools open a session, so their lines are the ones a
# reader can click. `shell_output`, `shell_kill` and `shell_input` name a
# session they did not create -- arming those would put the same target on
# four lines, and on twenty for an interactive session that is typed into
# twenty times, which makes "the line that started it" stop meaning
# anything.
registry.register(ToolSpec("shell_background", shell_sessions.BACKGROUND_TOOL_SCHEMA, shell_sessions.background_run, approval_check=shell._shell_approval_check, prepare=shell.shell_prepare, approval_notice=shell_sessions.background_notice, refusal_check=shell_sessions.background_refusal, available_check=shell_sessions.available, grant_policy=GRANT_NEVER, budget=BUDGET_IO, rationale_param="rationale", headline_param="command", opens_session=True, authority_params=("command",)))
registry.register(ToolSpec("shell_monitor", shell_sessions.MONITOR_TOOL_SCHEMA, shell_sessions.monitor_run, approval_check=shell._shell_approval_check, prepare=shell.shell_prepare, approval_notice=shell_sessions.monitor_notice, refusal_check=shell_sessions.monitor_refusal, available_check=shell_sessions.available, grant_policy=GRANT_NEVER, budget=BUDGET_IO, rationale_param="rationale", headline_param="command", opens_session=True, authority_params=("command",)))
# Slice 2. Its gate is NOT shell's: `_interactive_approval_check` asks
# about the session being opened rather than about its first line, because
# the yes covers every line that follows (SS29, SS32). The assert below
# holds it to that function by identity, exactly as it holds the three
# above to theirs.
registry.register(ToolSpec("shell_interactive", shell_sessions.INTERACTIVE_TOOL_SCHEMA, shell_sessions.interactive_run, approval_check=shell._interactive_approval_check, prepare=shell.shell_prepare, approval_notice=shell_sessions.interactive_notice, refusal_check=shell_sessions.interactive_refusal, available_check=shell_sessions.available, grant_policy=GRANT_NEVER, budget=BUDGET_IO, rationale_param="rationale", headline_param="command", opens_session=True, authority_params=("command",)))
# Typing into a session is NOT a start, so `opens_session` is False: one
# session would otherwise be the target of every line sent to it, which is
# the same reason `shell_output` and `shell_kill` are not armed. It keeps
# an approval_check because SS29's exception -- a line naming a protected
# segment -- still asks, and a control key never does (SS30).
registry.register(ToolSpec("shell_input", shell_sessions.INPUT_TOOL_SCHEMA, shell_sessions.input_run, approval_check=shell_sessions.input_approval_check, approval_notice=shell_sessions.input_notice, refusal_check=shell_sessions.input_refusal, available_check=shell_sessions.available, grant_policy=GRANT_NEVER, budget=BUDGET_IO, headline_param="text", authority_params=("text",)))
# Reading and stopping need no approval (SS11): they act only on sessions
# this conversation started, which someone already approved.
registry.register(ToolSpec("shell_sessions", shell_sessions.SESSIONS_TOOL_SCHEMA, shell_sessions.sessions_run, available_check=shell_sessions.available, grant_policy=GRANT_ANYWHERE, budget=BUDGET_IO))
registry.register(ToolSpec("shell_output", shell_sessions.OUTPUT_TOOL_SCHEMA, shell_sessions.output_run, available_check=shell_sessions.available, grant_policy=GRANT_ANYWHERE, budget=BUDGET_IO))
registry.register(ToolSpec("shell_kill", shell_sessions.KILL_TOOL_SCHEMA, shell_sessions.kill_run, available_check=shell_sessions.available, grant_policy=GRANT_ANYWHERE, budget=BUDGET_IO))
registry.register(ToolSpec("load_skill", load_skill.TOOL_SCHEMA, load_skill.run, available_check=load_skill.has_skills, grant_policy=GRANT_ANYWHERE, budget=BUDGET_IO))
registry.register(ToolSpec("pin", pin.TOOL_SCHEMA, pin.run, available_check=pin.available, grant_policy=GRANT_ANYWHERE, budget=BUDGET_IO))
# §21/D26 restored (#89): the mirror of pin. Same gating posture (ungated,
# thread-scoped, visible), same availability, and it is what makes D26's
# "reversible" premise true rather than aspirational.
registry.register(ToolSpec("unpin", pin.UNPIN_TOOL_SCHEMA, pin.unpin_run, available_check=pin.available, grant_policy=GRANT_ANYWHERE, budget=BUDGET_IO))
# ROADMAP_v4 §172 (FD4). Read-only and scoped to the run's own thread, so
# ungated like pin; offered only while `compaction_fold_digests` is on.
# `memory` is injected by signature inspection, as it is for `pin`.
registry.register(ToolSpec("unfold", unfold.TOOL_SCHEMA, unfold.run, available_check=unfold.available, grant_policy=GRANT_ANYWHERE, budget=BUDGET_IO))
# §23 slice 2. No request_kind: this tool does NOT ask through the approval
# bridge -- it is ungated (J12), so the bridge never fires for it. It names
# `response_channel` in its handler signature and asks with it directly,
# which is what _INJECTABLE_PARAMS was generalised for.
registry.register(ToolSpec("ask_user", ask_user.TOOL_SCHEMA, ask_user.run, grant_policy=GRANT_ANYWHERE, budget=BUDGET_HUMAN))
# §23 slice 2. Ungated and needs no channel (J9): it asks nobody, so a
# headless research pass can keep a checklist. `memory` is injected by
# signature inspection, as it is for `pin`.
registry.register(ToolSpec("todo_write", todo.TOOL_SCHEMA, todo.run, grant_policy=GRANT_ANYWHERE, budget=BUDGET_IO))
registry.register(ToolSpec(
    "remember", remember.TOOL_SCHEMA, remember.run,
    available_check=remember.available,
    # ROADMAP_v4 §165 (FM3): `forget_when` only while `forget_memories` is on.
    current_schema=remember.schema,
    # D26 gates this in config.ToolApprovals; the notice is what makes
    # the gate worth having, since "remember wants to run" tells the
    # user nothing they can act on.
    approval_notice=remember.approval_notice,
    # ROADMAP_v2 §21b (M17), moved here from the pipeline's own module by
    # R13 because the argument was never pipeline-specific. `remember`
    # has no approval_check, so it is grantable by R2's mechanical rule
    # and would appear in both grant paths -- and one --grant remember at
    # launch would let ten unattended passes, reading attacker-controlled
    # web pages, write durable cross-session memories. §21's D26
    # consequence 1 says research passes must not be able to do that.
    #
    # NEVER rather than SIGNOFF_ONLY: D26 consequence 1 is about what a
    # SUBAGENT can do, not only a pass, and the §18 sign-off hands the
    # child its set for the rest of the turn. A durable cross-session
    # write is exactly the authority that outlives the turn somebody was
    # watching.
    grant_policy=GRANT_NEVER,
    budget=BUDGET_IO))
registry.register(ToolSpec(
    "forget", forget.TOOL_SCHEMA, forget.run,
    # ROADMAP_v4 §165. FM4: offered only when `forget_memories` is on. FM2:
    # a label naming no single listed memory is refused before anyone is
    # asked. FM1: gated in config.ToolApprovals, and the notice shows the
    # memory's own text and the model's reason, not only its label.
    available_check=forget.available,
    refusal_check=forget.refusal_check,
    approval_notice=forget.approval_notice,
    # FM5, `remember`'s M17 argument: a delete outlives the turn as a write
    # does, so no launch-time grant and no subagent sign-off may make one.
    grant_policy=GRANT_NEVER,
    budget=BUDGET_IO))
registry.register(ToolSpec(
    "propose_skill", propose_skill.TOOL_SCHEMA, propose_skill.run,
    # ROADMAP_v4 §156 (SC7): offered only when `propose_skills` is on.
    available_check=propose_skill.available,
    # SC2: the generality checks run before anyone is asked, so nobody
    # approves a proposal the handler would then refuse.
    refusal_check=propose_skill.refusal_check,
    # SC1: the whole file and where it goes. Gated in config.ToolApprovals.
    approval_notice=propose_skill.approval_notice,
    # SC1, and `remember`'s M17 argument with a longer reach: a skill
    # enters the catalog of every later conversation, so no launch-time
    # grant and no subagent sign-off may write one.
    grant_policy=GRANT_NEVER,
    budget=BUDGET_IO))
registry.register(ToolSpec(
    "read_project_doc", project_docs.READ_TOOL_SCHEMA, project_docs.read_run,
    grant_policy=GRANT_ANYWHERE,
    budget=BUDGET_IO))
registry.register(ToolSpec(
    "write_project_doc", project_docs.WRITE_TOOL_SCHEMA, project_docs.write_run,
    # Gated in config.ToolApprovals; the notice names the destination and
    # the size, because "write_project_doc wants to run" is not a decision
    # anyone can make. The content itself is not repeated here -- /init has
    # already shown it as a diff, and several kilobytes of markdown inside
    # a modal buries the one line that says which file changes.
    approval_notice=project_docs.approval_notice,
    # #133. SIGNOFF_ONLY is the one place the two paths differ, and the
    # difference is argued from ATTENDEDNESS rather than from the tool.
    #
    # Against an unattended run: one --grant-tools write_project_doc
    # authorises 15 document names, resolved to paths by the tool and
    # overwritten in place, for the rest of a ten-pass run that is reading
    # attacker-controlled web pages -- with no diff and no second
    # question. One of them is the root AGENTS.md, which config_loader
    # injects into every agent that opts in, so it reaches M17's own
    # justification for excluding `remember` ("outlives the conversation
    # and silently shapes ones you have not started yet") through a
    # different tool.
    #
    # For the §18 sign-off it stays offered: a human is answering in the
    # moment, about one named agent, for one turn, and the notice above
    # names the destination and the size. That is the per-call consent a
    # gate is for, which is also why --attended was never the mode at
    # issue in #133.
    #
    # OFFERED TO NOTHING THAT SHIPS, measured in batch 139 and ruled
    # deliberate (TECHNICAL_DEBT 83). This is the only
    # GRANT_SIGNOFF_ONLY registration in the registry, and no agent in
    # agents/builtin/ declares `write_project_doc` -- so the policy
    # value above is correct and has no shipped instance. The sign-off
    # picker is for operator-configured installs: an agent that
    # declines to narrow `allowed_tools`, or one naming a gated tool
    # outright. Do not "fix" this by adding the tool to a shipped
    # agent -- `writer` is the only plausible candidate and its own
    # file refuses write capability in two places, so that is a
    # decision reversal and wants its own batch.
    grant_policy=GRANT_SIGNOFF_ONLY,
    budget=BUDGET_IO))
registry.register(ToolSpec(
    "spawn_subagent", subagent_tool.TOOL_SCHEMA, subagent_tool.run,
    # §23 AC1b. Approving a spawn is not a yes/no any more: the request
    # carries the candidate tools and the answer carries the subset.
    request_kind="subagent_signoff",
    request_payload=subagent_tool.request_payload,
    # §32 A7 (#70). The loop consults this before deciding to ask, so
    # a spawn that will be refused anyway does not first produce a
    # sign-off modal -- which for an unknown agent name was a question
    # with an empty notice and nothing to tick.
    refusal_check=subagent_tool.refusal_reason,
    # Approving a spawn IS the subagent sign-off (§18 S1): it authorises
    # the child's whole approval-gated tool set for the rest of the turn,
    # which is why grant_scope is "run" -- a second spawn in the same turn
    # reuses the answer rather than re-asking.
    grant_scope="run",
    approval_notice=subagent_tool.approval_notice,
    # ROADMAP_v2 §25 (R4), moved here from the pipeline's own module by
    # R13. spawn_subagent is grantable in the ordinary sense -- it has no
    # approval_check, so approving the NAME is meaningful consent. It is
    # excluded for what that consent then authorises: approving a spawn IS
    # the §18 subagent sign-off, handing the child its whole gated set.
    #
    # NEVER, not SIGNOFF_ONLY, and #67 is why. R4's argument is ABOUT the
    # sign-off -- it names it as the thing pre-granting would duplicate --
    # so a policy that excluded it from the pipeline while leaving it in
    # the sign-off would exempt the one path the argument was written
    # against. A ticked spawn_subagent lets the child spawn ANY agent with
    # any task, unprompted, because the grant carries no subject; see
    # R14's condition in tools/context.py recall_signoff.
    #
    # Nothing is lost: research passes have never been able to delegate,
    # and in chat a spawn is still asked about per subject through the
    # J8-keyed memo, which is the mechanism that actually shows the user
    # which agent they are authorising.
    grant_policy=GRANT_NEVER,
    budget=BUDGET_HUMAN,
    # TECHNICAL_DEBT 13, batch 110. The asymmetry `load_skill` did not
    # have: with no spawnable agent discovered, this tool's only possible
    # answer is `Unknown agent`, and until batch 51 shipped two of them
    # that was every default install. See has_agents for why it reads the
    # catalog function rather than the roster.
    available_check=subagent_tool.has_agents,
    # §47. The only tool that does, so far: the child runs in a thread
    # of its own, which is what makes `▸ spawn_subagent` a line a
    # reader can open.
    opens_thread=True,
    # §47 slice 8 (NA9). The only tool that declares it, and the reason
    # the slice exists: a model emitting three spawns in one response
    # meant three runs one after another, so the parallelism a subagent
    # swarm is FOR was spent. Safe to declare because everything the
    # child's run touches was made concurrency-safe first -- the budget's
    # lock, the serialised question, the per-future authorization -- which
    # is why this one field is the last line of the section rather than
    # the first.
    parallel=True,
))

# WHICH gate each shell-mode-exempt tool must carry, by identity. A mapping
# rather than the single name this started as, because slice 2 added a tool
# whose gate is deliberately a different function: `shell_interactive` is
# governed by `shell_approval_mode` like the rest, but asks its question
# about the SESSION rather than about one command (SS29, SS32). Naming the
# expected gate per tool keeps the check as strict as identity ever was and
# makes it stricter in one way -- a name added to APPROVAL_BY_SHELL_MODE
# with no entry here now fails, where before any shell gate would have done.
_SHELL_MODE_GATES = {
    "shell": shell._shell_approval_check,
    "shell_background": shell._shell_approval_check,
    "shell_monitor": shell._shell_approval_check,
    "shell_interactive": shell._interactive_approval_check,
}


def _assert_shell_mode_exemption(tools: dict) -> None:
    """SS16: every tool exempt from `tool_approvals` carries the shell gate.

    `security.permissions.APPROVAL_BY_SHELL_MODE` is a HOLE in D24's
    import-time check -- the names in it may omit an approvals field -- and
    the whole argument for the hole is that `shell_approval_mode` decides
    their approval instead. That argument is true only while they actually
    go through that gate, so the exemption is tied to it by IDENTITY here
    rather than by trusting the registration to have done it: a tool that
    lost its approval_check, or was given one of its own, would otherwise
    be a command-running tool with no approval question anywhere and
    nothing to say so. Raises for D24's reason -- the failure it guards
    against is invisible at runtime.
    """
    broken = []
    for name in sorted(APPROVAL_BY_SHELL_MODE):
        spec = tools.get(name)
        expected = _SHELL_MODE_GATES.get(name)
        if spec is None:
            broken.append(f"{name} is not registered")
        elif expected is None:
            broken.append(f"{name} has no declared gate in "
                          f"_SHELL_MODE_GATES")
        elif spec.approval_check is not expected:
            broken.append(f"{name} does not use {expected.__name__}")
    if broken:
        raise RuntimeError(
            "These tools are exempt from tool_approvals because "
            "shell_approval_mode is supposed to gate them, and it does not: "
            f"{broken}. Either register them with the gate "
            "_SHELL_MODE_GATES names, or take them out of "
            "security.permissions.APPROVAL_BY_SHELL_MODE and give them a "
            "tool_approvals field (ROADMAP_v3 §49, SS16)."
        )


_assert_shell_mode_exemption(registry._tools)
# D24: fail loudly at import if any statically registered tool has no
# declared permission/approval field. Runs here rather than in
# security/permissions.py because that file must not import the registry
# (the dependency runs tools -> security, not both ways). Runs AFTER the
# registrations above and before any dynamic mcp__* registration, which
# is exactly the set the check is meant to cover.
assert_permissions_declared(registry._tools)
# R13, the same trade one question over: fail loudly at import if any
# statically registered tool has no usable grant policy. Same placement
# and same reason -- after the static registrations, before any dynamic
# mcp__* one, which is exactly the set that can carry a declaration.
assert_grant_policy_declared(registry._tools, registry._tools)
# H1, the same trade one question further over: fail loudly at import if
# any statically registered tool has not said what a call to it is
# allowed to cost. Same placement and the same reason as the two above.
#
# `_injectable` is passed because BUDGET_COMPUTE is not only a policy --
# it routes the call through a process boundary that no injected value
# survives -- so the two declarations have to be checked against each
# other rather than each on its own.
assert_budget_declared(registry._tools, registry._tools,
                       registry._injectable)
