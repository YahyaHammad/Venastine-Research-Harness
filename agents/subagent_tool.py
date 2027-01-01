"""
agents/subagent_tool.py

ROADMAP_v2 §18, D6: the model-initiated half of agent invocation. The
model spawns a named agent to handle a task; the run is scope-capped by
the parent's ToolContext (C6), depth-limited (C3), and returns only the
subagent's final text -- distilled, matching the pipeline's own "don't
share raw history" principle.

The handler declares `parent_context` and `parent_run`, which
tools/registry.dispatch() injects by signature inspection (§18). The
Rev. 1 sketch's `depth: int` parameter and `allowed_tools=` kwarg are
both gone: depth lives on ToolContext.subagent_depth, and §15 replaced
allowed_tools with context= everywhere.

§47 added two more declared names, `memory` and `call_id`, and they are
what the child's thread records as its PARENT. The spawn already returned
`subagent_thread_id` to the model, so the edge existed -- as a repr
inside a JSON blob in one message row, which nothing could query and
replay skips. Stored on the child's own row, it survives the process and
lets a `▸ spawn_subagent` line still open its run tomorrow.

ROADMAP_v3 §100 adds `background`. With it true the spawn RETURNS AT ONCE
and the child runs as a session of the shell-session manager (BG1, BG2):
counted against the one cap, listed by `shell_sessions`, stopped by
`shell_kill`, ctrl+b and quit, and reported as a wake turn (SS5) when it
answers. Before it, a spawn blocked its parent until the child returned
and NA9's parallelism existed only within one response -- §49 recorded
both, and SS10 deferred this to its own section. The child's run is the
same function either way (`_child_run`); what differs is who waits for it.

core.loop is imported INSIDE run(), not at module top: tools/registry.py
imports this module to register it, and core.loop imports tools.registry
-- a top-level import here would close that cycle at import time.
"""

import config
from core import agent_activity, usage_view
from storage import THREAD_KIND_SUBAGENT
from tools.context import ToolContext

TOOL_SCHEMA = {
    "name": "spawn_subagent",
    "description": "Spawn a named agent to handle a self-contained task "
                   "and return its final answer. The subagent runs in its "
                   "own thread with its own methodology and a tool set "
                   "capped by your current restrictions. Use it when a "
                   "task matches a listed agent's specialty; do the work "
                   "yourself otherwise.",
    "input_schema": {
        "type": "object",
        "properties": {
            "agent_name": {
                "type": "string",
                "description": "Agent name exactly as listed in the "
                               "Available agents catalog.",
            },
            "task": {
                "type": "string",
                "description": "The self-contained task description the "
                               "subagent receives as its first message.",
            },
            # ROADMAP_v3 §100 (BG1). Optional, and false when absent, so a
            # model that never names it gets the blocking spawn it always
            # got.
            "background": {
                "type": "boolean",
                "description": "false (the default) waits for the "
                               "subagent's answer. true starts it and "
                               "returns at once with a session id, so you "
                               "can keep working or start others; its "
                               "answer arrives later as a harness message. "
                               "Do not poll for it: when you have nothing "
                               "else to do, end your turn and you will be "
                               "woken.",
            },
        },
        "required": ["agent_name", "task"],
    },
}


def has_agents() -> bool:
    """ToolSpec.available_check (TECHNICAL_DEBT 13, batch 110).

    The schema above tells the model to name an "Agent name exactly as
    listed in the Available agents catalog". With no SPAWNABLE agent
    discovered there is no such catalog, so the tool's only possible
    answer is `Unknown agent` -- a schema the model can see, choose, and
    never get value from, which is the fetch_url damage class §15 exists
    to fix. `load_skill.has_skills` is the same declaration for the same
    reason, and `pin`, `unpin` and `remember` each carry one.

    Reads the SAME function prompt assembly uses (agent_catalog_text, via
    prompts/system_prompts.with_catalogs) rather than a parallel check, so
    "advertised" and "catalogued" cannot drift apart. That is the whole
    point of the choice: batch 51 shipped two spawnable agents, so the
    live instance of this was gone and only the asymmetry remained.

    ROSTER-WIDE, NOT PER-RUN, because `available_check` takes no context.
    It answers "is there any spawnable agent at all". A run whose
    `spawn_targets` empties the list is still the business of
    `refusal_reason` and of `agent_catalog_text(targets)`, which read the
    same restriction from the two sides it has.

    Imported inside the function for the reason the module docstring
    gives about core.loop: tools/registry.py imports this module, and
    prompts/system_prompts.py imports the registry.
    """
    from prompts import system_prompts

    return bool(system_prompts.agent_catalog_text())


def refusal_reason(params: dict, context=None):
    """Why this spawn would be refused, or None (§32 A7, #70).

    ONE function, TWO callers: the loop consults it before deciding to
    ask, and run() below calls it before doing anything. That is the
    point rather than a tidiness -- the sign-off shown and the error
    returned have to be about the same refusal, and the way to
    guarantee it is to have one place that decides.

    THE ORDER MATCHES run()'s ORIGINAL ORDER, depth before params
    before name, because these strings are what the model already
    sees and reordering them would change a live contract for no
    reason.

    Returns None for anything it cannot settle in advance -- an agent
    that exists and a depth that is fine can still fail once it runs,
    and this function is deliberately not in the business of
    predicting that.
    """
    parent = context or ToolContext()
    if parent.subagent_depth >= config.SUBAGENT_MAX_DEPTH:
        return (f"Maximum subagent nesting depth "
                f"({config.SUBAGENT_MAX_DEPTH}) reached")
    # Depth first, which is the order the docstring above pins; then
    # whether there are arguments to read at all (batch 146). A refusal
    # rather than a raise, because this runs above dispatch()'s
    # containment -- tools/base.py carries the one copy of what that costs.
    if not isinstance(params, dict):
        return "spawn_subagent requires an object of arguments."
    name = params.get("agent_name")
    task = params.get("task")
    if not (isinstance(name, str) and name.strip()
            and isinstance(task, str) and task.strip()):
        return ("spawn_subagent requires both 'agent_name' and "
                "'task' as non-empty strings.")
    from agents.manager import manager

    agent = manager.get(name)
    if agent is None:
        # "the roster", not "the catalog", and the distinction is the one
        # A16 turns on: `manager.get` reads the ROSTER (every agent the
        # loader discovered) while `agent_catalog_text()` is the CATALOG
        # (the spawnable subset). This message claimed the catalog was the
        # membership test for as long as it was not -- so for an agent that
        # was in the roster and off the catalog, the catalog's answer was
        # "absent" and this function's was "spawn it", and the one string a
        # model ever sees about membership described a test that was not
        # being run. Defect shape 9 inside the function that owns the
        # contract. The wording was wrong whichever way A16 had gone.
        return (f"Unknown agent: {name!r} is not one of this harness's "
                f"agents.")
    # A16 (ROADMAP_v3 §62), which REVERSES §32 A3/A4's "advertisement
    # only". Before this, `refusal_reason` never read `spawnable`, so
    # `spawn_subagent` would spawn any agent the loader had discovered, by
    # name -- including one that A3's asymmetry had deliberately left OFF
    # the catalog. A3 argued that a stranger's silence must get the safe
    # answer, and the measured consequence of "reads as false" was that the
    # agent became INVISIBLE rather than unreachable: a project-tier agent
    # omitting the field was absent from the prompt a user might read and
    # callable by any text that named it. For the careless author the
    # default was safe; for the adversarial one it was the quieter option,
    # which is the opposite ranking from the one A3 argues.
    #
    # BEFORE spawn_targets and after the unknown-agent check: an unknown
    # name must still report that it is unknown rather than that it is not
    # permitted, and this is a property of the agent being spawned where
    # spawn_targets is a property of the parent.
    #
    # `is not True` rather than `not`, because `None` means undeclared at
    # the user and project tiers and A3's reading of silence is unchanged --
    # only its consequence is.
    if getattr(agent, "spawnable", None) is not True:
        return (f"{name!r} is not a spawnable agent. It can be used by hand "
                f"with /agent, which is unaffected.")
    # LAST, because the checks above are the live contract this
    # docstring describes and an unknown name must still report that it
    # is unknown rather than that it is not permitted.
    #
    # A REFUSAL RATHER THAN A NARROWING, which is the whole point of the
    # field. C6 caps the child's tools at the parent's, so without this
    # a parent that should not be delegating the work at all gets a
    # child that runs anyway with pieces missing -- `plan` spawning
    # `build` came back unable to `write` or `edit`, and neither side
    # could tell. Refusing says so in a sentence the model can act on,
    # and A7 means it says so BEFORE a human is asked to sign anything.
    if parent.spawn_targets is not None and name not in parent.spawn_targets:
        return (f"{name!r} is not an agent this one may spawn. "
                f"Available here: "
                f"{', '.join(sorted(parent.spawn_targets)) or 'none'}.")
    # ROADMAP_v3 §100, after everything above: whether THIS agent may be
    # spawned is the same question in both modes, and only then is it worth
    # asking whether it can run in the background. Here, not in run(), for
    # A7's reason -- a spawn the cap or the run's shape will refuse must be
    # refused BEFORE a human is asked to sign it off.
    background = params.get("background", False)
    if not isinstance(background, bool):
        return "spawn_subagent's 'background' must be true or false."
    if background:
        from core import shell_sessions

        return shell_sessions.sessions.start_refusal(
            shell_sessions.KIND_SUBAGENT)
    return None


def approval_notice(params: dict, context=None) -> str:
    """What approving this spawn actually authorises (§18 S1).

    The params alone say only which agent and which task. What the user
    is really being asked is whether that agent may run a set of tools
    without asking again -- so the prompt has to name them. Computed
    through manager.candidate_approvals(), the SAME helper that builds
    the grant, so the list shown and the list granted cannot drift.
    """
    from agents.manager import manager

    name = params.get("agent_name", "")
    agent = manager.get(name) if isinstance(name, str) else None
    if agent is None:
        return ""
    child = manager.child_context(agent, context or ToolContext())
    candidates = manager.candidate_approvals(child)
    # ROADMAP_v3 §100. A background child outlives the turn that spawns it,
    # so "the rest of this turn" would understate what a yes covers: the
    # grant is the child's, for its whole run.
    if params.get("background") is True:
        if not candidates:
            return (f"{agent.name} runs in the background and needs no "
                    f"approval-gated tools.")
        listed = "\n".join(f"  - {name}" for name in candidates)
        return (f"{agent.name} runs in the background and may use these "
                f"without asking again, for the whole of its run:\n{listed}")
    if not candidates:
        return f"{agent.name} needs no approval-gated tools."
    listed = "\n".join(f"  - {name}" for name in candidates)
    return (f"{agent.name} may use these without asking again, for the "
            f"rest of this turn:\n{listed}")


def request_payload(params: dict, context=None) -> dict:
    """What the sign-off question is ABOUT (§23 AC1b).

    Carries the agent's name as the memo `subject` and the candidate tool
    list as the options the user picks from. Computed through
    manager.candidate_approvals(), the SAME helper approval_notice uses
    and the same one that used to build the grant wholesale -- so the list
    shown, the list offered and the list granted cannot drift apart.

    Lives on the TOOL rather than in core/loop.py because which tools a
    child could reach is agents/manager.py's knowledge. The loop asks the
    registry for this the same way it asks for the notice.
    """
    from agents.manager import manager

    name = params.get("agent_name", "")
    agent = manager.get(name) if isinstance(name, str) else None
    if agent is None:
        return {}
    child = manager.child_context(agent, context or ToolContext())
    # A BACKGROUND SPAWN IS ITS OWN SUBJECT. Its notice asks about the whole
    # of the child's run and a blocking spawn's about the rest of this turn,
    # so a yes to one is not an answer to the other. `label` is how the
    # reuse notice names it.
    subject, label = agent.name, agent.name
    if params.get("background") is True:
        subject, label = (agent.name, "background"), f"{agent.name} in the background"
    return {"subject": subject, "label": label, "agent": agent.name,
            "candidates": manager.candidate_approvals(child)}


def _child_pair(agent, parent_run) -> tuple:
    """`(model, provider)` a spawned child runs on.

    THREE TIERS, read top to bottom (ROADMAP_v3 §57, SM2):

      * The agent's OWN pin, which is its identity: an agent that names a
        model for being a different model must get it. A HALF pin keeps
        today's rule exactly -- the named half, the other from the parent
        run -- and opts the agent out of `/submodel` WHOLE (SM6), because
        a pinned model name against the submodel's provider is a pair
        nobody chose.
      * `/submodel`'s pair, for an agent that pins neither half. It beats
        the parent run's pair at every depth (SM7): it is the model for
        subagents as a class, and a parent's pin is that parent's identity
        rather than its children's. Read at SPAWN time, so a choice made
        between turns reaches the next spawn without a restart.
      * The parent run's pair, then the harness default -- what every
        spawn got before §57, and still what one gets with nothing set.
    """
    from core import pipeline_models
    from core.loop import DEFAULT_PROVIDER

    if not agent.pins_model:
        chosen = pipeline_models.resolve("subagent")
        if chosen is not None:
            return chosen["model"], chosen["provider_name"]
    model = agent.model or (parent_run.model if parent_run else None) \
        or config.MODEL_NAME
    provider = agent.provider \
        or (parent_run.provider_name if parent_run else None) \
        or DEFAULT_PROVIDER
    return model, provider


def _stopped_early(response, max_steps: int) -> str:
    """What a parent is told about a child that did not finish, or "".

    `result` is the child's last text whichever way its run ended, so a
    child that ran out of steps halfway through its work read as one that
    had answered. The parent has no other way to know: the child's thread
    is opened by a person, not by the model.
    """
    from core.client import output_ceiling
    from core.loop import refusal_note

    reason = getattr(response, "stop_reason", None) or "complete"
    if reason == "complete":
        return ""
    cause = {
        "max_steps_reached": f"it used all {max_steps} of its steps",
        "max_tokens": "its last reply reached "
                      f"{output_ceiling(getattr(response, 'ceiling', None))}",
        "token_budget_exceeded": "it reached the token budget for one turn",
        "cancelled": "it was stopped",
        "refused": "its provider stopped its last reply for its content"
                   + refusal_note(getattr(response, "refusal", None)),
    }.get(reason, f"its run ended with {reason!r}")
    return (f"The subagent did not finish: {cause}. What it returned is its "
            f"last message, not a finished answer.")


def run(params: dict, parent_context=None, parent_run=None,
        response_channel=None, signoff=None, activity=None,
        memory=None, call_id=None, cancel=None) -> dict:
    from agents.manager import manager
    from core.loop import DEFAULT_SYSTEM_PROMPT, with_persona

    parent = parent_context or ToolContext()
    # §32 A7. The SAME function the loop consulted before deciding
    # whether to ask and dispatch() applied before its approval gate,
    # so all three agree about what is being refused. It covers the
    # depth limit, the missing-params case (.get not [], because no
    # provider validates tool inputs against the schema and a bare
    # KeyError escapes _run and takes down the turn) and the
    # unknown-agent case.
    #
    # Kept here even though dispatch now short-circuits first: this is
    # the backstop for a caller that reaches run() directly, which is
    # every test in the suite and anything future that composes agents
    # without going through the registry. Two layers, one predicate.
    refusal = refusal_reason(params, parent)
    if refusal:
        return {"error": refusal}

    name = params.get("agent_name")
    task = params.get("task")
    agent = manager.get(name)

    child = manager.child_context(agent, parent)
    # The channel is inherited, and it is NOT redundant with the grant.
    # The grant covers what approval_needed(name, {}) can enumerate; a
    # path-dependent approval_check (file_ops outside the workspace, shell
    # on a non-inert command) only resolves once the call exists, so those
    # still have to reach a human mid-run. Without the channel the child
    # ran headless and lost every approval-gated tool silently.
    #
    # §23 AC1b: the grant is the SUBSET the user ticked, not every
    # candidate. §18 shipped this all-or-nothing (S1) because a boolean
    # channel could not carry a list out and a subset back; approving a
    # spawn therefore authorised the child's entire approval-gated set.
    # `signoff` is injected by dispatch() and is None only when nothing
    # asked -- a headless run, where the child gets no grant anyway.
    granted = set(signoff) if signoff else set()

    model, provider = _child_pair(agent, parent_run)
    # The parent's level, unvalidated here on purpose: a child on its own
    # pin or on the /submodel pair may be a model that refuses it, and
    # core.client.effort_for drops a level the receiving model does not
    # list at the send, with a warning. One validator at the wire rather
    # than a guess at each site that can change the model.
    effort = parent_run.effort if parent_run else None

    # Batch 59. THE SPAN AND THE PASS-DOWN ARE ONE CHANGE, and the
    # pass-down is the half that does the work: `activity=activity` on the
    # call below is what lets the child's OWN spawn_subagent open a span
    # too, so a shell sees depth 2 rather than only the spawn it can
    # already infer from tool_call_start. Without it this reports exactly
    # what the TUI knew before the batch.
    #
    # A context manager rather than a pair of calls, because the exit has
    # to happen when the child RAISES -- a provider error inside a
    # subagent must not leave a row on screen describing a run that is
    # over. run_agent_conversation does not contain its own exceptions
    # (core/events.py: "exceptions raised mid-loop propagate naturally"),
    # so this is a reachable path rather than a defensive one.
    #
    # `child.subagent_depth` and not a local count: C3 already maintains
    # that number and a second one would be free to disagree with it.
    from core import shell_sessions

    background = params.get("background") is True
    # ROADMAP_v3 §100 (BG4). A background child gets a token of its OWN,
    # set by its kill, its timeout and a quit. The turn's token stops the
    # turn; handing it to a child that outlives the turn would make escape
    # stop work the owner chose to leave running, as it leaves a background
    # shell running (§61 CN2). A blocking child still shares the turn's
    # (CN7), because it is part of the turn.
    if background:
        from core.cancel import CancelToken

        cancel = CancelToken()

    # ROADMAP_v3 §49 (SS9). Everything the child's first turn and any wake
    # turn after it share. A wake IS that run continuing -- the same
    # prompt, context, channel, grant and sink -- so the two calls take one
    # dict rather than two argument lists that could drift apart.
    common = dict(
        model=model,
        provider_name=provider,
        max_steps=agent.max_steps or config.MAX_ITERATIONS,
        context=child,
        effort=effort,
        # `child`, not the agent's own context: C6 intersects with
        # the parent, so a parent that excluded spawn_subagent must not
        # have the catalog re-invite its child to spawn one (review
        # f19).
        # #68: the child's own facts, not the parent's. A subagent
        # spawned from a headless run inherits no channel, so its
        # catalogs must be decided by what IT can call -- the same
        # values handed to run_agent_conversation below.
        system_prompt=manager.system_prompt_for(
            agent, with_persona(DEFAULT_SYSTEM_PROMPT, model, provider),
            context=child,
            callable_only=response_channel is None,
            granted=granted),
        response_channel=response_channel,
        granted_tools=granted if (response_channel is not None
                                  and granted) else None,
        # The recursion. Inherited exactly as response_channel is, and
        # for the same reason: the child is a run in its own right and
        # whatever is watching this stack is watching that one too.
        activity=activity,
        # ROADMAP_v3 §61 (CN7). Inherited exactly as `activity` above is,
        # and for a sharper version of the same reason: the child is a
        # run in its own right, and a stop aimed at the turn that spawned
        # it has to reach it, or the parent waits out a child it has
        # already asked to end.
        cancel=cancel,
    )
    if not background:
        response = _child_run(agent, task, child, common, activity=activity,
                              memory=memory, call_id=call_id)
        result = {
            "result": response.text,
            "subagent_thread_id": str(response.thread_id),
        }
        stopped = _stopped_early(response, common["max_steps"])
        if stopped:
            result["stopped_early"] = stopped
        switch = getattr(response, "second_model", None)
        if switch:
            # ROADMAP_v4 §180 (FB6): the parent is told whose answer it is.
            from core.second_model import switched_line

            result["second_model"] = switched_line(switch, "run")
        return result
    # ROADMAP_v3 §100 (BG1, BG2). The same run, on a session's thread. The
    # owner is the PARENT'S thread, because that is the conversation its
    # answer wakes; a run with no thread has nothing to wake, which is
    # every caller that reaches run() directly rather than through
    # dispatch.
    owner = getattr(memory, "thread_id", None)
    if owner is None:
        return {"error": "A background spawn needs a conversation to report "
                         "to, and this run has none. Spawn it without "
                         "background."}
    def answer(on_thread):
        response = _child_run(agent, task, child, common, activity=activity,
                              memory=memory, call_id=call_id,
                              on_thread=on_thread)
        return shell_sessions.SubagentAnswer(
            response.text, _stopped_early(response, common["max_steps"]))

    try:
        return shell_sessions.sessions.start_subagent(
            task=task, agent=agent.name, owner_thread=owner,
            call_id=call_id or "", cancel=cancel, run=answer)
    except shell_sessions.SessionRefused as e:
        return {"error": str(e)}


# ROADMAP_v3 §97 (UF8). Everything the child spends, its wakes and its own
# children included, is the spawning thread's "subagents" in /usage. A
# background child runs on a session's thread, which took the spawning
# context with it (`start_subagent`'s copy_context), so the ledger is the
# one its thread was counting when it was spawned.
@usage_view.started(usage_view.SUBAGENTS)
def _child_run(agent, task, child, common: dict, *, activity, memory,
               call_id, on_thread=None):
    """One spawned child's whole run, blocking or background, returning
    the response it ends on.

    ONE COPY FOR BOTH MODES (ROADMAP_v3 §100). A background spawn calls
    this on a session's thread and a blocking one on the caller's; the
    span, the consumer mark, the parent edge, SS9's sleep and the failure
    sweep are the same either way, which is the point -- a child that
    behaved differently depending on who waited for it would be the
    /agent-against-spawn divergence §18 S1 removed.
    """
    from core import shell_sessions
    from core.loop import RunAgentLoop

    with agent_activity.span(activity, agent.name, child.subagent_depth,
                             call_id) as span:
        # ROADMAP_v3 §49 (SS17). The child is a wake CONSUMER: a session it
        # starts is reported inside this call and nowhere else, which is
        # what makes starting one allowed at all in this run.
        with shell_sessions.consuming():
            try:
                response = RunAgentLoop.run_agent_conversation(
                    user_goal=task,
                    # §27 AC1. A spawned agent's thread is not a
                    # conversation anyone will resume, and one goal-mode
                    # turn can spawn several.
                    thread_kind=THREAD_KIND_SUBAGENT,
                    # §47. WHO spawned this thread, stored on the child's
                    # own row.
                    #
                    # `memory` and `call_id` are injected by dispatch() the
                    # same way the values in `common` are -- the parent's
                    # live ConversationMemory, and the model's id for THIS
                    # call. Both are None on a path that reaches run()
                    # directly (every test that calls it by hand), and the
                    # child is then simply a thread with no recorded
                    # parent, which is what it was before that batch.
                    #
                    # THE CALL ID IS WHAT MAKES THE EDGE SPECIFIC. One turn
                    # can spawn `explore` three times, so the agent name
                    # identifies the roster entry and not the run; the call
                    # id is the only thing that ties one child to one
                    # `▸ spawn_subagent` line.
                    thread_parent=getattr(memory, "thread_id", None),
                    thread_parent_call=call_id,
                    thread_agent=agent.name,
                    # §100. Passed ONLY for a background spawn, the rule
                    # `backend` follows in core/shell_sessions.py: a
                    # blocking spawn learns the thread from the response it
                    # waits for, and a stand-in written before this
                    # argument existed still sees the call it always saw.
                    **({"on_thread": on_thread} if on_thread is not None
                       else {}),
                    **common,
                )
                # SS9. The child does not answer its parent while its own
                # background sessions are still running: it sleeps HERE, is
                # woken here, and returns once there is nothing left to
                # report. D6 is untouched -- what crosses back is still one
                # distilled answer.
                response = _sleep_for_sessions(response, common)
            except BaseException:
                # A child that RAISED has no thread to report to, and its
                # sessions would outlive the run that started them --
                # holding slots against the process-wide cap for as long
                # as their timeouts. The SPAN is the handle: it is frozen
                # and carries no address, so the child's thread id may
                # never have reached this frame, while every session
                # records the span it was started inside.
                shell_sessions.sessions.kill_by_span(
                    span.id, shell_sessions.KILL_OWNER_FAILED)
                raise
    return response


def _sleep_for_sessions(response, common: dict):
    """Stay inside the spawn while the child's sessions report (SS9, SS20).

    Returns the response the child ends on: its first answer when it
    started no sessions, or the answer to the last wake it was given.

    THE LIMIT IS WHY THIS TERMINATES. A subagent has no user to type a
    message, so the consecutive-wake count it shares with every other
    owner can never be reset from outside -- past it the manager stops
    handing out batches and holds them instead. SS20 makes that the end of
    the run rather than a wait for something that cannot happen: the
    remaining sessions are stopped, and the results of stopping them are
    what the one final wake carries.
    """
    from core import shell_sessions

    sessions = shell_sessions.sessions
    thread_id = response.thread_id
    while True:
        batch = sessions.wait_for_wake(thread_id)
        if batch:
            response = _wake(thread_id, batch, common)
            continue
        if not sessions.suspended(thread_id):
            return response
        sessions.kill_owned(thread_id, shell_sessions.KILL_WAKE_LIMIT)
        held = sessions.take_held(thread_id)
        if held:
            response = _wake(thread_id, held, common)
        # Anything that last turn started has nobody left to report to,
        # and nothing after this point will ever wake this thread again.
        sessions.kill_owned(thread_id, shell_sessions.KILL_WAKE_LIMIT)
        return response


def _wake(thread_id, events, common: dict):
    """One wake turn in the child's own thread, under its own run."""
    from core.loop import RunAgentLoop
    from core.session_wake import build_wake

    text, record = build_wake(events)
    return RunAgentLoop.wake_conversation(
        thread_id=thread_id, text=text, harness=record, **common)
