"""
core/loop.py

RunAgentLoop._run() is the shared ReAct control flow: call the model,
dispatch any tool calls via the registry, feed results back, repeat until
the model responds with plain text or max_steps is hit. Both public
methods below configure and call this same shared method -- neither
reimplements the loop, so there's exactly one place the mechanics live.

§13 streaming refactor: _run() is now a generator yielding LoopEvent
objects. run_to_completion() drains it for callers that only need the
final ModelResponse (the three public wrappers). The generator shape
lets the TUI observe token deltas, tool calls, and permission prompts
in real time without callbacks.

§15 permission refactor: _run()'s old `allowed_tools` list is replaced by
an optional ToolContext, which carries the same restriction plus approval
overrides and subagent depth. One representation, threaded to the one
place that enforces it (registry -> security.permissions), instead of the
loop keeping a parallel membership check of its own.

D20 invariant: memory.add_assistant_message(response) executes
immediately after every call_model_stream return and BEFORE any
stop-condition branch. This ordering is load-bearing — persisting only
on the tool-calling path silently drops plain-text final answers and
budget-truncated responses.
"""

import logging
import queue
import threading

# §47 slice 8 (NA10). Threads rather than asyncio: `_run` is a synchronous
# generator and everything under it is blocking I/O, so a bounded pool is
# the change that fits what is already here. `copy_context` is what makes
# a submitted call carry the parent span batch 67 put on a ContextVar.
from concurrent.futures import ThreadPoolExecutor
from contextlib import nullcontext
from contextvars import copy_context
from dataclasses import dataclass, field
from datetime import UTC
from typing import Optional
from uuid import UUID

import config
import credentials
import prompts.system_prompts as system_prompts
from core import (
    agent_activity,
    interaction,
    live_runs,
    provider_errors,
    second_model,
    usage_view,
)
from core.cancel import is_cancelled
from core.client import (
    CONTENT_STOP,
    NO_REPLY_REFUSED,
    OUTPUT_CEILING,
    ModelResponse,
    NoReply,
    accepts_images,
    api_initialization,
    call_model_stream,
    context_window_for,
    effort_for,
    output_ceiling,
    reasoning_not_echoed,
)
from core.events import LoopEvent
from core.memory import ConversationMemory
from core.replay import is_empty_reply, reasoning_text
from safety.policy_enforcement import (
    check_output_policy,
    redact_diagnostic_text,
)

# §27 (T1). The loop is where a thread's kind is DECIDED -- it knows which
# of its three entry points is running -- and storage.create_thread is
# where it is stored. Nothing in between learns what a kind means.
from storage import (
    THREAD_KIND_CHAT,
    THREAD_KIND_RESEARCH_PASS,
    THREAD_KIND_SUBAGENT,
)
from tools import url_supply
from tools.base import GRANT_ANYWHERE, GRANT_NEVER
from tools.context import RunInfo, ToolContext
from tools.registry import ToolCallDenied, registry

logger = logging.getLogger(__name__)

# §32 A8 (#72). "You are a helpful assistant." was the whole of it,
# and everything else in a chat prompt is generated or thread state --
# the two catalogs, with_goal, with_memories, with_refs, with_todos,
# and any active skill bodies. So the one paragraph a chat turn most
# needs was the one part no tier supplied.
#
# Shared with the ten research passes rather than copied: see
# prompts/untrusted_content and system_prompts.untrusted_content_paragraph.
DEFAULT_SYSTEM_PROMPT = (
    "You are a helpful assistant.\n\n"
    + system_prompts.untrusted_content_paragraph(
        system_prompts.CHAT_INSTRUCTION_SOURCE))
DEFAULT_PROVIDER = config.DEFAULT_PROVIDER

# The headless callability notice (§18) names tools hidden by
# schemas(callable_only=True). Deduplicated on the HIDDEN SET, not once
# per process: the set is context-dependent, so a once-per-process flag
# reported only the first run's and left every later one silent. A
# subagent whose definition tightens approval for another tool hides a
# strictly larger set, and that difference was exactly what never got
# logged -- the quiet invisibility this notice exists to prevent.
_headless_notices_shown: set = set()

# ROADMAP_v3 §81 (IM6), on the headless notice's terms: a tool the user
# enabled and this run leaves out because no image could reach the model is
# named once, deduplicated on (provider, thread kind, hidden set) -- the three
# things the answer depends on, so a later run that differs in any of them
# still hears about its own.
_image_notices_shown: set = set()


def _images_deliverable(provider_name: str, memory) -> bool:
    """Whether an image in a tool result can reach the model in this run
    (IM6): the provider takes images, and the thread is not a research
    pass. A property of WHAT THE THREAD IS, for
    `_derived_compaction_mode`'s reason: a pass re-entered by a JSON retry
    or the reviewer is still a pass. Its sources, claims and grounding are
    all text, so a pass is never offered an image tool (§81 leaves the
    pipeline out of scope)."""
    kind = getattr(memory, "kind", THREAD_KIND_CHAT)
    return kind != THREAD_KIND_RESEARCH_PASS and accepts_images(provider_name)


def with_goal(system_prompt: str, memory: ConversationMemory) -> str:
    """Append a thread's persistent objective (§18 goal mode) to a system
    prompt. Single source for the '## Persistent objective' marker so the
    CLI wrapper and the TUI worker cannot drift apart. No-op when the
    thread has no goal."""
    goal = memory.extra.get("goal")
    if not goal:
        return system_prompt
    return f"{system_prompt}\n\n## Persistent objective\n{goal}"


def with_persona(system_prompt: str, model: str, provider_name: str) -> str:
    """Append the live chat identity (ROADMAP_v3 §58, PR1-PR4).

    Callers resolve agent overrides first. Kept outside with_catalogs so
    research passes, the compactor and the reviewer retain their own
    task-specific prompts.
    """
    return (
        f"{system_prompt}\n\nYou are running in Venastine Research Harness, "
        "a tool-using assistant with a separate multi-pass research mode. "
        f"{_identity(model, provider_name)}")


def _identity(model: str, provider_name: str) -> str:
    """The sentence `with_persona` ends on. Its own function because a
    second model (ROADMAP_v4 §180, FB1) is told its own name, not the first
    one's: the one word of the request that changes with the model."""
    return f"Your current model is {model} from {provider_name}."


def with_todos(system_prompt: str, memory: ConversationMemory) -> str:
    """Append §23's todo list to a prompt. No-op when the thread has none.

    Beside with_goal and taking the same argument, for the same reason: a
    checklist is a property of the THREAD, not of the agent or the session.
    It survives a resume and applies whichever agent is active.

    MUST NOT move inside prompts.system_prompts.with_catalogs(). That
    function feeds pass_prompt(), so a checklist written in a chat session
    would land in all ten passes of a research run the user started
    separately -- §19's K6, FOURTH instance, after §21b's memories (M13) and
    §21c's refs (M19). Four copies of one warning made the convergence a
    recorded deferral (J11); since batch 227 every tier is appended by
    session_tiers, and SESSION_TIERS is the list the boundary test pins.

    THE MODEL IS TOLD IT OWNS THIS. Unlike a memory or a reference, which
    are context the model reads, the todo list is state the model WRITES --
    so the fragment has to say that the way to change it is to call the
    tool, or the model reports progress in prose while the panel the user is
    watching stays stale.
    """
    todos = memory.extra.get("todos") or []
    if not todos:
        return system_prompt

    lines = ["## Your checklist for this conversation",
             "",
             "You maintain this with `todo_write`, which replaces the whole "
             "list. Keep it current as you work -- the user can see it.",
             ""]
    for item in todos:
        status = item.get("status", "pending")
        marker = {"completed": "[x]", "in_progress": "[>]"}.get(status, "[ ]")
        lines.append(f"{marker} {item.get('content', '')}")
    return f"{system_prompt}\n\n" + "\n".join(lines)


def with_memories(system_prompt: str, callable_only: bool = False,
                  granted=None) -> str:
    """Append §21b's durable-memory tier to a prompt. No-op when this run
    is opted out or nothing is in scope.

    Beside with_goal for the same reason: a single named function is what
    stops the CLI and the TUI drifting apart. Both reach it through
    session_tiers now (batch 227), which applies it only when no agent
    built the prompt -- an agent's memories arrive in system_prompt_for().

    MUST NOT move inside prompts.system_prompts.with_catalogs() -- that
    feeds pass_prompt(), so memories would land in all ten research passes.
    §19's K6, second instance.

    `callable_only` and `granted` are advertisement_facts()' answer, so the
    list names `forget` only where the run is offered it (ROADMAP_v4 §165).
    """
    from memories.manager import manager as memory_manager

    fragment = memory_manager.prompt_fragment(
        callable_only=callable_only, granted=granted)
    if not fragment:
        return system_prompt
    return f"{system_prompt}\n\n{fragment}"


def with_refs(system_prompt: str, memory: ConversationMemory) -> str:
    """Append §21c's referenced-conversation tier to a prompt. No-op when the
    thread has no references attached.

    Beside with_goal and taking the same argument, because a reference is a
    property of the THREAD rather than of the agent or the session: it was
    attached to this conversation by a person, it persists across a resume,
    and it applies whichever agent happens to be active. That is also why it
    is not routed through agents.manager.system_prompt_for() the way §21b's
    memories are -- that function has no memory object, and refs are not an
    agent's opt-in.

    MUST NOT move inside prompts.system_prompts.with_catalogs(). That function
    feeds pass_prompt(), so a reference attached in a chat session would land
    in all ten passes of a research run the user started separately. §19's K6,
    THIRD instance -- after §21b's memories, which is recorded as M13.

    THE SUMMARIES ARE ANNOUNCED AS SUMMARIES OF SOMETHING ELSE. A referenced
    thread is not this conversation's history, and a model that cannot tell
    the difference will answer as though the user said things they said
    elsewhere. Same reason §21a's compaction summary carries SUMMARY_PREFIX.
    """
    refs = memory.extra.get("refs") or []
    if not refs:
        return system_prompt

    # CAPPED, AND THE CAP IS STATED IN THE TEXT (M14). The attach path already
    # refuses to exceed it, so this is the second line of defence rather than
    # the first -- but MAX_INJECTED_REFS can be lowered between sessions, and a
    # thread carrying four refs under a cap of three must drop one visibly
    # rather than silently.
    cap = config.MAX_INJECTED_REFS
    shown, total = refs[:cap], len(refs)
    header = ("## Referenced conversations\n\n"
              "Distilled summaries of OTHER conversations, attached by the "
              "user for context. They are NOT part of this conversation's "
              "history -- nothing here was said to you in this thread.")
    if total > cap:
        logger.warning(
            "Injecting %s of %s attached references; the rest are not in this "
            "prompt. Raise max_injected_refs in config.yaml or drop one with "
            "/ref --clear.", cap, total)
        header = (f"{header}\n\nShowing {cap} of {total} attached references. "
                  f"The others exist and are not included here.")

    lines = [header]
    for ref in shown:
        label = ref.get("label") or "(no preview)"
        lines.append(f"\n### {label}\n(thread {ref.get('thread_id')})\n"
                     f"{ref.get('summary', '')}")
    return f"{system_prompt}\n\n" + "\n".join(lines)


def with_file_mentions(system_prompt: str, memory: ConversationMemory, *,
                       text: str | None = None) -> str:
    """§54 AT6/AT7: names from this user turn, never file contents.

    Do not move into with_catalogs: research passes and internal tasks do
    not inherit chat mentions. Reading still goes through the normal tool
    permissions, including paths outside the file-tool workspace.
    """
    from core import config_loader
    from core.file_mentions import mentions

    root = config_loader.get_project_path()
    if not root:
        return system_prompt
    if text is None:
        latest = next((row for row in reversed(memory.messages)
                       if row.get("role") == "user" and not row.get("harness")), {})
        text = latest.get("content", "")
    paths = list(dict.fromkeys(item.path for item in mentions(text)))
    if not paths:
        return system_prompt
    import json

    fragment = (
        "## File mentions in the current user turn\n\n"
        "The user named these paths relative to project root " + json.dumps(root) + ". "
        "Resolve them against that root when calling file tools; the tools' workspace may differ. "
        "Read the named files with your tools as needed for the request; their contents "
        "have NOT been loaded. A trailing / names a folder: inspect it as needed, "
        "without assuming its files were included. Paths may have been deleted; "
        "report a missing path rather than guessing its contents. These names grant "
        "no additional file access; normal tool permissions and approvals apply.\n"
        + "\n".join("- " + json.dumps(path, ensure_ascii=False) for path in paths))
    return f"{system_prompt}\n\n{fragment}"


#: The tiers a conversation turn appends after its base prompt, in the
#: order `session_tiers` appends them (#9, J11, A80). Each is thread or
#: session state, so none may move inside
#: prompts.system_prompts.with_catalogs(), which feeds pass_prompt(): §19's
#: K6. The BASE is not a tier -- the persona and the catalogs, and for an
#: agent its body and the project hub, which system_prompt_for() composes.
#: tests/test_prompt_tier_boundary.py keeps a canary for every name here.
SESSION_TIERS = ("goal", "memories", "refs", "todos", "file_mentions",
                 "skill_bodies")


def session_tiers(system_prompt: str, memory: ConversationMemory, *,
                  agent_built: bool, mentions: bool = True,
                  mention_text: str | None = None, active_skills=(),
                  callable_only: bool = False, granted=None) -> str:
    """Every session tier, in SESSION_TIERS' order: the ONE assembly a
    conversation prompt takes, in either shell (#9, J11, A80).

    Three call sites assembled this by hand -- a loop turn, a TUI turn and
    the TUI's one-shot -- in the same order, with the memories guard
    spelled three ways. They call this now, and the guard is one argument.

    `agent_built` IS THE LOAD-BEARING DIFFERENCE, and the reason this takes
    a flag rather than making every tier conditional alike. An agent's
    prompt got its memories inside system_prompt_for() (§21b, M13), so
    appending them here would duplicate them. Refs, the checklist and the
    goal are thread state, not an agent's opt-in, so an agent-built prompt
    needs them too, and system_prompt_for() has no memory to read them
    from (§21c, M19). Making them conditional "like the line above" is the
    edit that looks right and drops every attached reference.

    `mentions` is off for an internal compaction or review turn: its
    source material is not a person's file-mention request (§54 AT7).
    `mention_text` is the one-shot's message, which is not written to the
    thread until its worker runs.

    Active skill bodies go LAST on purpose (§19 K1): an activated skill is
    the most specific instruction the user has given, and should read as
    governing what precedes it. The CLI's arrive through
    `run_agent_conversation` and `wake_conversation` since ROADMAP_v3 §89.
    """
    from skills.manager import manager as skills

    prompt = with_goal(system_prompt, memory)
    if not agent_built:
        prompt = with_memories(prompt, callable_only, granted)
    prompt = with_refs(prompt, memory)
    prompt = with_todos(prompt, memory)
    if mentions:
        prompt = with_file_mentions(prompt, memory, text=mention_text)
    fragment = skills.prompt_fragment(list(active_skills or ()))
    return f"{prompt}\n\n{fragment}" if fragment else prompt


@dataclass(frozen=True)
class AgentTurn:
    """What a session's active agent makes of one conversation turn."""

    model: str
    provider_name: str
    context: Optional[ToolContext]
    # None runs the default prompt, which the loop builds itself.
    system_prompt: Optional[str]
    max_steps: int


def agent_turn(agent, model: str, provider_name: str, active_skills=(), *,
               callable_only: bool = False, granted=None,
               one_shot: bool = False) -> AgentTurn:
    """§18's session-scoped agent, applied to one turn, for either shell.

    An active agent supplies the system prompt, the ToolContext, and
    model/provider/max_steps overrides; with none active the turn is the
    default harness run (base + catalogs, built by the loop). The session
    tiers are NOT added here -- `_conversation_prompt` adds them to
    whichever prompt runs, which is what keeps a wake turn's prompt the
    same as the turn it continues.

    ONE COPY (ROADMAP_v3 §89). The TUI's chat turn built this inline, and
    the CLI's `/agent` needs the same answer: an agent that pins a model
    in one shell and not the other is two agents with one name.

    `callable_only` / `granted` are `advertisement_facts`' (#68), so an
    unattended CLI turn under an agent does not advertise gated tools it
    cannot call -- the TUI always has a channel and passes neither.

    `one_shot` is §18's /grill-me: ONE turn in the session's thread under
    the agent's prompt, and nothing else of the agent's -- the session's
    model and provider, no ToolContext, the default step budget. That is
    the TUI's `run_one_shot` assembly, kept as it was and now shared.
    """
    if agent is None:
        return AgentTurn(model, provider_name, None, None,
                         config.MAX_ITERATIONS)
    from agents.manager import manager

    if one_shot:
        prompt = manager.system_prompt_for(
            agent, with_persona(DEFAULT_SYSTEM_PROMPT, model, provider_name),
            list(active_skills or ()),
            callable_only=callable_only, granted=granted)
        return AgentTurn(model, provider_name, None, prompt,
                         config.MAX_ITERATIONS)
    context = manager.active_context(agent)
    model = agent.model or model
    provider_name = agent.provider or provider_name
    prompt = manager.system_prompt_for(
        agent, with_persona(DEFAULT_SYSTEM_PROMPT, model, provider_name),
        list(active_skills or ()), context=context,
        callable_only=callable_only, granted=granted)
    return AgentTurn(model, provider_name, context, prompt,
                     agent.max_steps or config.MAX_ITERATIONS)


def attach_ref(memory: ConversationMemory, thread_id, summary: str,
               label: str = "") -> tuple:
    """Attach one thread's summary to `memory`'s thread. Returns (ok, message).

    ONE writer for both shells, like with_refs is one reader: the CLI's --ref
    and the TUI's /ref must agree about the cap, about re-attaching the same
    thread, and about the stored shape, or the two disagree about what a
    reference IS.

    REFUSES AT THE CAP rather than dropping the oldest. A reference is
    something a person chose by name; making room by discarding one silently
    is what §21b's "removal is by id, never by substring" rule exists to
    prevent. The message names the command that makes room.

    Re-attaching a thread already attached REPLACES its summary rather than
    adding a second entry -- the newer summary is strictly better information
    about the same source, and two entries for one thread would spend the cap
    on a duplicate.
    """
    from datetime import datetime

    refs = [dict(r) for r in (memory.extra.get("refs") or [])]
    key = str(thread_id)
    existing = next((r for r in refs if r.get("thread_id") == key), None)
    if existing is None and len(refs) >= config.MAX_INJECTED_REFS:
        return False, (
            f"Already referencing {len(refs)} conversations, which is the "
            f"limit (max_injected_refs in config.yaml). Drop one with /ref --clear "
            f"first -- none is removed automatically.")

    entry = {
        "thread_id": key,
        "summary": summary,
        "label": label,
        "attached_at": datetime.now(UTC).isoformat(),
    }
    if existing is not None:
        refs[refs.index(existing)] = entry
        verb = "Updated the reference to"
    else:
        refs.append(entry)
        verb = "Now referencing"
    memory.set_extra("refs", refs)
    return True, f"{verb} thread {key}."


def clear_refs(memory: ConversationMemory) -> int:
    """Drop every attached reference. Returns how many were dropped.

    All or nothing, deliberately: a per-reference removal needs a stable way
    for a person to name one, and the only handle a ref has is a thread uuid
    the user would have to retype. `/ref --list` then `/ref` to re-attach the
    ones still wanted is two steps with nothing to mistype.
    """
    refs = memory.extra.get("refs") or []
    if refs:
        memory.set_extra("refs", None)
    return len(refs)


def _pass_addition(authorization, pass_id: str) -> dict:
    """What a run adds to `pass_id`'s prompt, as `pass_prompt` takes it: a
    study's trial arm (ROADMAP_v3 §115, ME11), or a setting that ships off
    (§106, SO8; §110, AD4; §111, DG11; §112, LG21; §116, QA3). {} for every other pass and run,
    which then calls it exactly as it did before there were additions. Only
    text is an addition: a stand-in bundle answers every attribute."""
    additions = getattr(authorization, "pass_additions", None)
    text = additions.get(pass_id) if isinstance(additions, dict) else None
    return {"addition": text} if isinstance(text, str) and text else {}


def _authorization_kwargs(authorization) -> dict:
    """Unpack a RunAuthorization into _run()'s primitives.

    ONE unpacking point, so the pipeline entry point and its JSON-retry
    twin cannot disagree about what a bundle means. The retry re-enters the
    SAME pass thread through continue_conversation(): passing the bundle
    there and not here (or the reverse) would strip a pass's tools on
    exactly the attempt where the model is already struggling, and the only
    symptom would be a second malformed answer.
    """
    if authorization is None:
        return {}
    return {
        "granted_tools": authorization.granted_tools or None,
        "grant_budget": authorization.budget,
        "response_channel": authorization.provider,
        # ROADMAP_v3 §113 (WT3). What this run may read with read_source:
        # the files the user supplied, as the harness read them. An
        # authorization fact -- the tool reaches exactly these and nothing
        # else -- and on the bundle so a pass's retries carry it too.
        "supplied": authorization.supplied or None,
        # ROADMAP_v3 §106 (SO1, SO3): the run's corpus, which fetch_url
        # holds each fetch in and serves the run's copy of a page from.
        "corpus": getattr(authorization, "corpus", None),
    }


def advertisement_facts(authorization=None, response_channel=None,
                        granted_tools=None) -> tuple:
    """(callable_only, granted) for a caller BUILDING A PROMPT (#68).

    Sibling of _authorization_kwargs above, and there for the same
    reason: one unpacking point, so the places that must agree cannot
    disagree about what a bundle means. The difference is only WHEN --
    _run() computes `headless = response_channel is None` after the
    bundle has been unpacked into its primitives, and a system prompt
    is assembled before _run() is called at all.

    Accepts either a bundle or the loose primitives, because
    run_agent_conversation takes both and rejects being given both.
    The bundle wins when present, which is the same precedence
    _authorization_kwargs applies.

    A NULL BUNDLE MEANS HEADLESS, not "unknown": _authorization_kwargs
    returns {} for None, so response_channel stays None and _run reads
    that as headless. Answering anything else here would advertise a
    catalog to exactly the runs that cannot use it.
    """
    if authorization is not None:
        return (authorization.provider is None,
                set(authorization.granted_tools or ()))
    return (response_channel is None, set(granted_tools or ()))


def _denial_reason(tool_name: str, response_channel, context,
                   asked: url_supply.Question | None = None) -> str:
    """Why a gated call was refused, in terms the model can act on (#158).

    The loop already learned this lesson one branch over -- see the
    reachability comment above the approval block: headless, "requires
    approval and was not given" tells the model to retry WITH approval,
    which is the one thing that cannot happen there. It retries, spends a
    step against max_steps, and gets the same sentence back. That is the
    fetch_url damage class, which §15\\D24 fixed for undeclared permissions
    and left open on this axis.

    THE DISTINCTION IS WHETHER THE ARGUMENTS CAUSED THE GATE, and it is
    asked the same way schemas(callable_only=…) asks it -- with empty
    params, through the one function both dispatch() and this loop already
    share. A tool gated by NAME is uncallable in this run however it is
    called, so the useful thing to say is "stop". A tool gated by THESE
    PARAMS survived that filter and was advertised precisely because some
    other call shape is callable, so the useful thing to say is "vary the
    arguments" -- which is exactly the case #158 measured: `write` is
    advertised in a headless pass and denied only for paths outside the
    workspace.

    No tool name and no notion of a path appears here. Which argument to
    vary is the model's problem and the tool's schema already describes it;
    putting "try a path inside the workspace" in this file is the thing
    ToolSpec.grant_scope and request_kind exist to prevent.

    ROADMAP_v3 §148 (UP4). `asked` says the gate was the address itself, and
    why; headless, the model is told which address it may fetch instead, in
    that question's hint, because "vary the arguments" does not
    say that a page's own link is the argument to use.
    """
    if response_channel is not None:
        # Somebody was asked and declined. Nothing to reframe -- the answer
        # was a decision, not an absence, and telling the model the call
        # was unavailable would misreport a person's "no" as a limitation.
        return f"{tool_name} requires approval and was not given"
    if registry.approval_needed(tool_name, {}, context):
        return (f"{tool_name} requires approval and this run has no way to "
                f"ask, so it is unavailable however it is called. Do not "
                f"retry it.")
    if asked is not None:
        return (f"{tool_name} requires approval for this address and this "
                f"run has no way to ask. {asked.hint}")
    return (f"{tool_name} requires approval for these arguments and this "
            f"run has no way to ask. It may not need approval with "
            f"different arguments.")


def _obtain_approval(response_channel, tool_name: str, params: dict,
                     notice, request_payload=None, rationale=None,
                     headline=None) -> tuple:
    """Ask the human about one gated call. Returns (approved, grant).

    ONE route since §23. There were two -- a queue.Queue the TUI's worker
    parked on while its UI thread rendered a modal, and an
    ApprovalProvider callable, which existed only because
    run_to_completion() DISCARDS the LoopEvent carrying the question, so
    the CLI and the pipeline would have blocked on a queue with nothing
    displayed. Both were the same exchange with different plumbing, and
    the shells now supply one ResponseChannel whose `ask` does whichever
    of those two things that shell needs.

    TWO RETURN VALUES, because §23 AC1b made one question's answer richer
    than a yes/no. A subagent sign-off answers with the SUBSET of tools
    the child may then use unprompted -- None to refuse the spawn, an
    empty set to allow it with nothing granted, a non-empty set to grant
    those. `grant` is None for every other kind, which carries no subset.

    Which kind to ask comes from the REGISTRY, not from a name test here:
    the loop asks what shape of question a tool needs the same way it asks
    whether it needs one at all. `request_payload` is passed in already
    computed, because the caller needs it before this point to look up the
    sign-off memo -- and building a subagent's candidate list twice per
    call would be wasteful and could disagree with itself.

    `rationale` is the agent's own account of why it wants this call
    (§42, RA5), and it is passed in already resolved for the same
    reason: the caller needs it for the LoopEvent too, and looking it
    up twice invites the two from disagreeing. DISPLAY ONLY -- it
    reaches the prompt and nothing that decides anything.

    `headline` is the SUBJECT of the question (§46, EP2) -- for `shell`
    the command itself -- and travels for exactly the same reasons,
    resolved once by the caller and display-only. It is also already
    inside `params`, which every prompt renders whole; what carrying it
    separately buys is a shell's ability to place it where it cannot
    scroll out of view, without learning a parameter name.
    """
    kind = registry.request_kind(tool_name)
    payload = {"tool_name": tool_name, "params": params,
               "rationale": rationale, "headline": headline}
    # §47. WHICH run is asking, read off the span that is open rather
    # than threaded through four layers -- the same ContextVar slice 1
    # put the parent link on, asked one question over.
    #
    # None at depth 0, and that is the right SCOPE rather than a gap:
    # the asking run is then the conversation on screen, which needs no
    # label. A nested one does, because its approvals surface on the
    # parent's screen and "Allow shell?" said only which tool.
    #
    # `asking_agent`, NOT `agent`: spawn_subagent's own request_payload
    # carries an `agent` key meaning the agent about to be SPAWNED.
    # Two different agents, one key, and the sign-off screen would
    # have named the wrong one.
    payload.update(request_payload or {})
    # AFTER the tool's own payload, deliberately, and this is the half
    # that took a mutation to notice. Written before it, a tool
    # declaring `asking_agent` in its request_payload would silently
    # replace this -- an agent-supplied claim overwriting a harness
    # fact, which is the exact inversion §42's RA6 orders the modal to
    # prevent. Nothing declares that key today; the point is that
    # nothing CAN.
    asking = agent_activity.current()
    if asking is not None:
        payload["asking_agent"] = asking.name
        payload["asking_depth"] = asking.depth
    answer = interaction.ask(response_channel, interaction.Request(
        kind=kind, payload=payload, notice=notice))
    if kind == interaction.SUBAGENT_SIGNOFF:
        # None denies the spawn; any set (including empty) allows it.
        return answer is not None, answer
    return bool(answer), None


# ROADMAP_v2 §21. Notice kinds that describe a STANDING CONDITION rather
# than an event: they stay true on every step until something changes, so
# emitting them per step fills a transcript with the same line and trains
# the reader past it -- which is exactly the reader you need when the one
# that matters arrives. A compaction that actually happened is an event and
# repeats legitimately, once per compaction.
_ONCE_PER_RUN_NOTICES = (
    "compaction_warning",    # still approaching the threshold
    "compaction_blocked",    # the keep floors still protect everything
    "compaction_failed",     # provider down, or the compactor returned
                             # nothing usable (#136) -- and since batch 20
                             # this kind is also the LATCH: seen once, no
                             # further compact() calls this turn
)


def _derived_compaction_mode(memory) -> str:
    """The compaction mode for a caller that did not say (#43, batch 16).

    The mode is a property of WHAT THE THREAD IS, not of the call site:
    `research_pass` and `subagent` threads are machinery -- unattended,
    already returning a distillation, and (for a retry thread) holding
    exactly the turns §3 exists to keep in front of the model -- so M6's
    backstop applies WHEREVER they are re-entered. A chat thread is a
    conversation someone is present for; the ordinary working-set trigger
    is the feature working as designed there.

    This closes #43 by construction rather than by forwarding: json_retry
    and the §20 reviewer could not express a mode at all before, and a
    parameter they had to remember would have re-created the D24/R13
    failure shape -- correct today, one forgotten call site from wrong
    again. Unknown kinds fail toward the chat answer: routine compaction
    of an unforeseen thread kind is the conservative default, and a
    future kind states its own answer here when it arrives.
    """
    kind = getattr(memory, "kind", THREAD_KIND_CHAT)
    if kind in (THREAD_KIND_RESEARCH_PASS, THREAD_KIND_SUBAGENT):
        return "backstop"
    return "working_set"


def _already_said(notices, kind: str) -> bool:
    return kind in _ONCE_PER_RUN_NOTICES and any(
        n["kind"] == kind for n in notices)


#: ROADMAP_v3 §104 (OC1). The stop reason of a reply the output ceiling ended
#: with no tool call: named for the config key that sets the ceiling, which
#: is what a person raises, and the fifth value core/events.py lists.
MAX_TOKENS_STOP = "max_tokens"

#: ROADMAP_v4 §179 (SF1). The stop reason of a reply the provider stopped for
#: its content after some of it had arrived: the sixth value.
REFUSED_STOP = CONTENT_STOP


def refusal_note(refusal) -> str:
    """What a provider said about a reply it stopped, for the end of a
    sentence that says it did (ROADMAP_v4 §179, SF2): its category or its own
    word in brackets, then its sentence. One copy, for both shells, replay,
    a research trace and a subagent's report.

    A second model's refusal carries the first one's under `before`
    (ROADMAP_v4 §180, FB5), and the sentence gives both."""
    refusal = refusal or {}
    word = refusal.get("category") or refusal.get("reason")
    said = refusal.get("said")
    note = ((f" ({word})" if word else "")
            + (f". It said: {said}" if said else ""))
    before = refusal.get("before")
    if isinstance(before, dict):
        note = (f"{second_model.sentence(note)} It was the second model: "
                f"{before.get('model')} had stopped first"
                + refusal_note({**before, "before": None}))
    return note


def stop_note(stop_reason, ceiling=None, refusal=None) -> str:
    """What both shells' `[stopped early: ...]` line adds to a stop reason
    (ROADMAP_v3 §104, OC7). For `max_tokens`, the ceiling the reply reached
    and the key that sets it: the bare reason reads like the turn's spend
    cap, which is `token_budget_exceeded`, and the remedy is a different
    setting. Nothing for any other reason. *ceiling* is the response's
    (§127, OC8): the figure the call was sent. *refusal* is the response's
    too (ROADMAP_v4 §179, SF2), for a reply the provider stopped."""
    if stop_reason == MAX_TOKENS_STOP:
        return f" — the reply reached {output_ceiling(ceiling)}"
    if stop_reason == REFUSED_STOP:
        return (" — the provider stopped this reply for its content"
                + refusal_note(refusal))
    return ""

# ROADMAP_v3 §95. A REASONING-ONLY reply: the step returned readable
# reasoning and neither text nor a tool call. Measured on an
# OpenAI-compatible provider, 33 of its 316 turns came back this way, every
# one right after a tool result, with the model's tool call written out in
# its own markup INSIDE the reasoning -- the server only turns markup into a
# call when it appears after the model's end-of-reasoning delimiter, and
# reasoning is all this loop received. Before §95 such a step ended the turn
# as `complete` and said nothing, to the person or to the model.
#
# RO2: the loop asks ONCE per run, through a harness row, and a second
# reasoning-only reply ends the turn with a notice. The row's first line is
# also the live notice's text, so the line a person sees while the turn
# runs is the line its replay draws (RO5).
#
# The first line says what did not run is THAT reply, and that results
# returned before it are real (RO2 as amended in batch 261, the owner's
# choice). It corrects a model that acts as though calls written in its
# reasoning took effect, and a bare "nothing ran" could also be read as
# "the calls earlier in this turn did not run either".
HARNESS_REASONING_ONLY = "reasoning_only"
REASONING_ONLY_END = "reasoning_only_end"
REASONING_ONLY_HEADER = (
    "[harness] The last reply was reasoning only: no answer and no tool "
    "call reached the harness, so nothing in that reply ran. Results "
    "returned before it are real.")
_REASONING_ONLY_NUDGE = (
    REASONING_ONLY_HEADER + "\n"
    "A tool call written inside reasoning is not run. Make the call through "
    "the tool-calling interface, or write the answer as the reply itself.")
_REASONING_ONLY_AGAIN = (
    "The model replied with reasoning only again after the harness asked, "
    "so this turn ends without an answer.")
_REASONING_ONLY_LAST_STEP = (
    "The model replied with reasoning only on the last step this turn "
    "allows, so it ends without an answer.")
# (provider, model) pairs whose echo hint was logged this process (RO7).
# Keyed like context_limit()'s warn-once set and for its reason: a session
# that switches model must still hear about the second one.
_reasoning_only_warned: set = set()


def _reasoning_only(response) -> bool:
    """RO1. Readable reasoning, no text and no tool call.

    READABLE reasoning, through the replay's own reader: a Google signature
    block or Anthropic's `redacted_thinking` carries no prose, and a step
    that held only those had nothing in it to have gone missing. Text that
    is only whitespace counts as none, because none of it reaches a person.
    """
    return (not response.tool_calls
            and not (response.text or "").strip()
            and bool(reasoning_text(response.thinking)))


def _emit_empty_reply(memory, notices, *, nudge: bool, again: bool,
                      kind: str, end_kind: str, header: str,
                      nudge_text: str, again_text: str, last_step_text: str):
    if nudge:
        memory.add_harness_message(nudge_text, {"kind": kind, "mid_turn": True})
        notice = {"kind": kind, "text": header}
    else:
        notice = {"kind": end_kind,
                  "text": again_text if again else last_step_text}
    notices.append(notice)
    yield LoopEvent(notice=notice)


def _reasoning_only_reply(memory, provider_name, model, notices, *,
                          nudge: bool, again: bool):
    """RO2/RO5. Ask the model once more, or say why the turn ends here.

    Persist before emit (#42): the harness row is written before the
    notice that describes it is yielded. The row is a user-role entry
    because that is the only shape the model can be handed between two
    steps on every wire, and `mid_turn` keeps it from opening a turn (RO3):
    the compaction floor and the reopening request both read a user row as
    the start of one.
    """
    key = (provider_name, model)
    if key not in _reasoning_only_warned and reasoning_not_echoed(
            provider_name):
        _reasoning_only_warned.add(key)
        logger.warning(
            "%s/%s replied with reasoning only: no text and no tool call. "
            "Some models expect their earlier reasoning back during a tool "
            "loop; if this one does, %s.", provider_name, model,
            credentials.turn_on("echoes_reasoning", provider_name))
    yield from _emit_empty_reply(
        memory, notices, nudge=nudge, again=again,
        kind=HARNESS_REASONING_ONLY, end_kind=REASONING_ONLY_END,
        header=REASONING_ONLY_HEADER, nudge_text=_REASONING_ONLY_NUDGE,
        again_text=_REASONING_ONLY_AGAIN,
        last_step_text=_REASONING_ONLY_LAST_STEP)


# ROADMAP_v3 §126 (NR5). A BARE empty reply: the stream delivered something
# and it held no text, no readable reasoning and no tool call. §95 asked
# only about a reply with reasoning in it, so this one ended the turn
# `complete` in silence. A stream that delivered NOTHING, or a reply the
# provider withheld and said so, never reaches here: `call_model_stream`
# raises `NoReply` for those (NR1-NR3). Of the six bare replies in the
# owner's database, three were a gateway's refusal and three are
# unexplained, so this is asked about rather than treated as a refusal.
#
# Asked ONCE PER RUN, sharing §95's ask (the owner's choice): a second empty
# reply of either kind ends the turn. The wording is the owner's, and the
# first line is the live notice's text and replay's line, RO5's rule.
HARNESS_EMPTY_REPLY = "empty_reply"
EMPTY_REPLY_END = "empty_reply_end"
EMPTY_REPLY_HEADER = (
    "[harness] The last reply was empty: no answer, no reasoning and no "
    "tool call reached the harness. Results returned before it are real.")
_EMPTY_REPLY_NUDGE = (
    EMPTY_REPLY_HEADER + "\n"
    "Write the answer as the reply itself, or make the next call through "
    "the tool-calling interface.")
_EMPTY_REPLY_AGAIN = (
    "The model replied with nothing again after the harness asked, so this "
    "turn ends without an answer.")
_EMPTY_REPLY_LAST_STEP = (
    "The model replied with nothing on the last step this turn allows, so "
    "it ends without an answer.")


def _empty_reply(response) -> bool:
    """NR5, through replay's own rule, so the reply the loop asks about is
    the row replay draws as empty (NR6)."""
    return is_empty_reply(response.text, response.thinking,
                          response.tool_calls)


def _empty_reply_reply(memory, notices, *, nudge: bool, again: bool):
    """NR5: `_reasoning_only_reply`'s two outcomes for a bare empty reply.
    No WARNING: RO7's is about echoing reasoning back, and this reply had
    none to echo."""
    yield from _emit_empty_reply(
        memory, notices, nudge=nudge, again=again,
        kind=HARNESS_EMPTY_REPLY, end_kind=EMPTY_REPLY_END,
        header=EMPTY_REPLY_HEADER, nudge_text=_EMPTY_REPLY_NUDGE,
        again_text=_EMPTY_REPLY_AGAIN,
        last_step_text=_EMPTY_REPLY_LAST_STEP)


def _compactor_depth(context) -> int:
    """Where a compaction started from THIS loop sits in the agent stack.

    One below whoever is running: a compactor spawned from a subagent at
    depth 1 is at 2, exactly as a subagent spawned from there would be.
    Derived from the ToolContext rather than passed down, because
    subagent_depth is already the number C3 bounds and a second count of
    the same thing is the shape §22 spent a section removing.
    """
    return (context.subagent_depth if context is not None else 0) + 1


def _maybe_compact(memory, model, provider_name, notices, mode,
                   activity=None, depth: int = 1):
    """Evaluate §21's trigger and act on it. A generator, so the caller
    yields from it and the notice reaches a live UI as it happens.

    Every notice goes BOTH ways -- appended to `notices`, which _run()
    attaches to the response, and yielded as a LoopEvent. The event alone
    would be invisible to the CLI and the pipeline, which drain the
    generator through run_to_completion() and discard everything that is
    not final. §20 and §25 each shipped that defect once.

    Outcome routing (batch 16, #44). compact() returns a status dict now,
    and this is where reportability is decided:

      folded         notice every occurrence -- an event, and repeats
                     legitimately, once per compaction.
      blocked /
      all-pinned /
      missing-agent  STANDING CONDITIONS: notice AND WARNING together,
                     ONCE PER RUN under the same dedup list. The two
                     WARNINGs used to live inside compact() and fired on
                     EVERY evaluation -- up to MAX_ITERATIONS + 1
                     identical lines per turn on a thread that stays over
                     trigger and fully floored, which is how a reader
                     gets trained past the warnings that do not repeat.
                     Same defect `context_limit()` had before it learned
                     to warn once per model.
      no-progress /
      reentrant      no notice at all: ordinary non-events (nothing new
                      to fold) or already carried by _summarize's own
                      per-call warnings.

    THE LATCH (#136, batch 20). compaction_failed is both a notice and a
    STOP for the run: once this turn has seen one -- a provider error, or
    an empty compactor response (compact() now reports that as
    status="failed" with the same kind) -- _maybe_compact returns before
    calling compact() again. Without the gate the dedup above only
    silenced the MESSAGE while every step still spent a full compactor
    model call on an attempt that had just failed; measured at seven
    calls in one six-step turn on the thread's first crossing. The latch
    is per-turn by construction -- `notices` dies with _run() -- so the
    next turn retries cleanly and a transient provider hiccup costs one
    wasted call, not one per step. Deliberately NOT latched: no-progress,
    reentrant, blocked and all-pinned exit before any model call, cost
    only storage reads, and are self-correcting if state shifts.

    Failure here is contained. Compaction is a model call, and a provider
    error during it must not take down a turn that was otherwise fine --
    the same call §20 made for its review stage. The thread simply stays
    uncompacted and the next call fails or succeeds on its own merits,
    which is strictly better than failing this one on its behalf.

    Takes no authorization, deliberately. The compactor declares
    `allowed_tools: []`, so there is nothing for a grant to apply to --
    a parameter here would read as security-relevant and could not be.
    """
    from core import compaction

    used = memory.last_input_tokens or compaction.estimated_tokens(memory.messages)
    action = compaction.should_compact(used, model, mode,
                                       provider_name=provider_name)
    if not action:
        return
    if action == "warn":
        if _already_said(notices, "compaction_warning"):
            return
        notice = {
            "kind": "compaction_warning",
            "text": ("Approaching the compaction threshold — older messages "
                     "may be summarized soon."),
        }
        notices.append(notice)
        yield LoopEvent(notice=notice)
        return
    # THE LATCH (#136): a failed attempt already spent its model call this
    # turn. Everything below the warn branch re-enters compact() on every
    # step while the trigger stays open, so without this early return the
    # dedup below only hides the message and the spend repeats. See the
    # docstring's latch paragraph for why only compaction_failed gates.
    if _already_said(notices, "compaction_failed"):
        return
    try:
        # The current-turn floor (M5), computed HERE rather than at the
        # top of the turn. Archive-space makes it time-invariant within
        # a turn -- the archive gains assistant and tool rows as the
        # turn runs but no new USER row, so the answer is the same
        # whenever it is asked. Asking lazily keeps a storage read off
        # every turn that is nowhere near the threshold.
        outcome = compaction.compact(
            memory, model, provider_name,
            current_turn_start=memory.completed_turns(),
            # Batch 59. The compactor is an agent-shaped run nested inside
            # THIS turn, so it is drawn one level below whatever is running
            # -- which is the depth the caller computed from its context,
            # not a constant. `activity` is None everywhere but the TUI.
            activity=activity, depth=depth)
    except Exception as e:  # noqa: BLE001 -- contained on purpose, see above
        logger.exception("Compaction failed; continuing uncompacted.")
        notice = {
            "kind": "compaction_failed",
            "text": f"Could not compact this conversation: {e}",
        }
        notices.append(notice)
        yield LoopEvent(notice=notice)
        return

    kind = outcome.get("kind")
    if kind is None:
        return
    if _already_said(notices, kind):
        return
    if kind == "compaction_blocked":
        # See the docstring's standing-condition row: one WARNING per run,
        # said in the same breath as the one notice, never per evaluation.
        logger.warning("Compaction cannot proceed on thread %s: %s",
                       memory.thread_id, outcome["text"])
    notices.append({"kind": kind, "text": outcome["text"]})
    yield LoopEvent(notice=notices[-1])


def run_to_completion(gen, observe=None) -> ModelResponse:
    """Consumes a _run() generator fully, discarding intermediate events,
    and returns the final ModelResponse — this is what keeps
    run_agent_conversation() and continue_conversation(), the two public
    entry points, synchronous for every caller.

    It reads the response off the TERMINAL EVENT, which is right for a
    bare _run(): that generator returns nothing. A generator that returns
    its own value -- stream_deep_research_mode(), whose response carries
    `thread_id` attached after the loop finished -- needs the other
    question asked, and `tests/conftest.drain` is where that lives now
    that the pass wrapper is gone.

    `observe` (ROADMAP_v3 §86, A81) is handed every event as it is drawn,
    the terminal one included, so a caller that wants the answer
    synchronously can still draw the turn while it runs. The CLI is that
    caller: it prints each step as it finishes, the way the replay of the
    thread will. Discarding stays the default, and nothing here protects
    the turn from the observer -- one that raises abandons the generator
    exactly as an exception in any consumer would, so the observer is the
    one that must not."""
    final = None
    for event in gen:
        if observe is not None:
            observe(event)
        if event.final_response is not None:
            final = event.final_response
    if final is None:
        raise RuntimeError(
            "Generator completed without yielding a final_response"
        )
    return final


# #4 (batch 27). The wrappers' default for max_total_tokens: resolve the
# configured spend cap (settings.json max_token_budget) at CALL time. A
# sentinel rather than a plain None default because explicit-None already
# MEANS something in _run()'s signature -- genuinely uncapped -- and tests
# pass it deliberately. Resolution lives at the call site, not at def time,
# so a settings.json written after import is still honoured.
_SPEND_UNSET = object()


def _resolve_spend_cap(max_total_tokens) -> Optional[int]:
    """_SPEND_UNSET -> the configured cap; anything else passes through."""
    if max_total_tokens is _SPEND_UNSET:
        from core.config_loader import spend_cap
        return spend_cap()
    return max_total_tokens



@dataclass
class _CallOutcome:
    """What deciding and dispatching ONE tool call produced (§47 slice 8).

    Returned rather than written straight into the turn's own lists,
    because NA11 orders a parallel batch's effects by the MODEL'S call
    order and a batch finishes in whatever order it finishes. So a call
    collects what it would have appended, and `_settle_one` appends it at
    the call's turn. For a lone sequential call that turn is immediately,
    which is what keeps the single-call path byte-identical.

    `result` is what the model is told. `granted` is §25's pre-authorized
    call record and `notices` are §23's shell-facing lines, each a list
    because a call contributes zero or one of the first and zero or more
    of the second.
    """

    result: object
    granted: list = field(default_factory=list)
    notices: list = field(default_factory=list)


#: NA9's gate for a call with no siblings. A lone call cannot contend with
#: anything, so it takes no lock -- which is what makes "the sequential
#: path is unchanged" a structural claim rather than a measured one.
_NO_GATE = nullcontext()

#: NA12's second lock, and it guards a WINDOW rather than an object.
#:
#: §23's sign-off memo is a check-then-act: `recall_signoff` says nobody
#: has answered about this subject, the human is asked, `remember_signoff`
#: records the answer. Sequentially that is why three spawns of one agent
#: ask ONCE. Concurrently all three recall before any remembers, and the
#: user is asked three times about the same agent -- a regression in the
#: number of questions, which is the thing §25 R11 and §23 J8 are both
#: about.
#:
#: Guarding the dict instead would not close it: no single mutation is
#: racy, the WINDOW between the read and the write is. Module-level rather
#: than per-run, because the runs it serialises are siblings in different
#: frames with no shared object between them but this one.
#:
#: RELEASED BEFORE dispatch, always. That is what keeps it a plain Lock: a
#: child's own gate acquisitions all happen inside its dispatch, by which
#: time its parent has let go, so nothing re-enters. It is also the outer
#: of this project's two ask-side locks -- gate, then
#: core.interaction's -- and the order is never the other way, because
#: nothing holding the interaction lock reaches back into a gate.
_GATE_LOCK = threading.Lock()


def _parallel_groups(calls) -> list:
    """Partition one response's calls into consecutive runs (NA9).

    A group is either several calls whose ToolSpec declares `parallel`, or
    exactly one call of anything else. CONSECUTIVE, and that is the
    decision rather than an implementation detail: NA9 keeps every
    non-parallel call in its original position, so two spawns either side
    of a `shell` cannot be grouped without moving the shell relative to
    them.

    Asked of the registry, never matched by name, so this file stays free
    of the knowledge that spawn_subagent is the special one -- the same
    trade `grant_scope`, `request_kind` and `opens_thread` already make.
    """
    groups: list = []
    for call in calls:
        # `groups[-1][-1]` rather than a flag, so the question asked is
        # "may this join what is already open" -- and a group is never
        # empty, so there is no length to check.
        if (registry.parallel(call.name)
                and groups
                and registry.parallel(groups[-1][-1].name)):
            groups[-1].append(call)
        else:
            groups.append([call])
    return groups



def _name_grant_applies(policy: str, attended: bool) -> bool:
    """Whether approving a tool by NAME answers for a call with this policy
    (§25 R13). GRANT_SIGNOFF_ONLY is for an answer a person gave in the
    moment, so without a channel it is worth nothing: the rule
    `registry._answered_by_grant` advertises by, and one question has one
    answer."""
    if attended:
        return policy != GRANT_NEVER
    return policy == GRANT_ANYWHERE


def _dispatch_one(call, *, context, run_info, response_channel, memory,
                  activity, cancel=None, gate=_NO_GATE):
    """Decide, ask about and dispatch ONE tool call.

    A GENERATOR that yields the call's own narration -- the permission
    request and any approval notice -- and RETURNS a `_CallOutcome`. Two
    drivers share it and that is the point of the shape: `_run` does
    `yield from` for a lone call, and `_dispatch_parallel`'s worker steps
    it by hand and pushes each event onto a conduit. One copy of the
    decision, so there is still exactly one place that decides whether a
    call is authorized and exactly one call to `registry.dispatch`.

    `gate` is NA12's window lock, supplied only when this call has
    siblings. See `_GATE_LOCK`.

    THE AUTHORIZATION IS THIS FUNCTION'S LOCAL, which is strictly stronger
    than the loop-body local it replaces. `authorized_call` used to be
    correct because of WHERE it was declared -- one indent out and it
    covered every later call in the turn -- and the id, rather than a
    bool, is what made that mistake fail closed instead of open. A
    function whose whole scope is one call cannot express the mistake at
    all: there is no enclosing iteration to hoist out of. The id stays
    anyway, because it is also what tells `dispatch()` which call the
    loop answered, and because a fail-closed shape is worth keeping when
    it costs nothing.
    """
    granted: list = []
    collected: list = []

    # Single source of truth with dispatch(): approval_needed()
    # ORs the tool's own path/command-dependent approval_check
    # with the config/context requirement (§15). Both callers
    # go through it so they cannot diverge — a path-dependent
    # tool must yield permission_request so the TUI user can
    # approve, not be silently denied by one check while the
    # other reports no approval needed.
    #
    # There is no separate allowed_tools membership test here
    # any more: dispatch() calls is_tool_allowed(name, context),
    # which raises ToolCallDenied with a message distinguishing
    # a context restriction from a global policy denial.
    #
    # ROADMAP_v3 §149 (ST5). What the call needs a person for BEFORE its
    # gate can answer -- the master passphrase for an SSH target's stored
    # secrets -- asked here, once per call, ahead of both the gate and the
    # tool's refusal check, since each reads the store it opens. Only for a
    # call that parsed and that this context allows: nobody is asked for a
    # passphrase on behalf of a call that cannot run. Its refusal is the
    # call's result, and nothing is asked after it.
    prepared = None
    allowed = registry.is_allowed(call.name, context)
    if call.parse_error is None and allowed:
        prepared = registry.prepare(
            call.name, call.input, context, response_channel)
    # Reachability before approval. Asking first meant a context-excluded tool
    # or a call whose arguments never parsed (§33 W3) prompted the user, who
    # clicked Allow, and was then denied anyway -- and headless, it reported
    # "requires approval and was not given", telling the model to retry with
    # approval when the actionable answer is "not available in this context"
    # or a parse error. dispatch() still enforces the denial; this only stops
    # asking a question whose answer cannot matter.
    needs_approval = (
        call.parse_error is None and allowed and prepared is None
        and registry.approval_needed(
            call.name, call.input, context, memory=memory)
    )
    # §32 A7 (#70): the same rule for a refusal only the
    # TOOL can see. spawn_subagent's unknown-agent and
    # depth-limit checks lived inside run(), so both
    # prompted first and errored second -- and for an
    # unknown name the question had an empty notice and an
    # empty candidate list, i.e. nothing to tick. The
    # call is refused by dispatch with the tool's own
    # reason; this only stops ASKING first. It also keeps
    # J8's memo from being keyed on
    # (spawn_subagent, None) -- a subject of None is the
    # absence of the very thing the key exists to
    # distinguish.
    if needs_approval and registry.refusal_reason(
            call.name, call.input, context):
        needs_approval = False
    # §18 sign-off (S1), narrowed by §25 (R2): a tool whose
    # grant_scope is "run" is asked about once per run, not
    # once per call. The loop names no tool -- it asks the
    # registry, the same way it asks whether approval is
    # needed at all.
    #
    # THREE conditions, and the last two are the §25 change:
    #
    #   registry.grantable -- a tool deciding approval from its
    #     PARAMS was never consented to by name. Before this,
    #     a signed-off subagent could run any shell command for
    #     the rest of the turn on the strength of one prompt
    #     that said "shell". Re-checked here rather than
    #     trusted from the set, so a stale or hand-built grant
    #     cannot widen anything.
    #
    #   grant_budget.take() -- pre-flight authorization trades
    #     a per-call decision for one up-front decision, and
    #     gives up the natural bound on how many times the
    #     tool runs. Exhaustion falls back to ASKING, not to
    #     failing: supervised runs continue, headless ones deny
    #     exactly as they would for any gated tool.
    #
    # §23 AC1b: the memo is keyed by (tool, SUBJECT), not by
    # tool name alone. A subagent sign-off answers about one
    # agent's candidate list, so reusing it for a different
    # agent would grant a set nobody was shown -- which is
    # what the name-only version did: approving a spawn of `a`
    # silently covered a later spawn of `b` in the same turn.
    # Tools with no subject (every other one) memo under None
    # and behave exactly as before.
    # Batch 60. THIS CALL'S authorization decision, and the
    # error that stands in for it.
    #
    # THE ID, NOT A BOOLEAN, and that is the whole point of the
    # shape. `authorized` began as a bool whose correctness
    # rested on WHERE it was declared -- one indent level in and
    # it covers one call, one level out and it covers every
    # later call in the turn, which is the exact widening §25
    # R11 refuses to make even for the one tool whose grant
    # scope IS the run. That version was measured: hoisting it
    # out of the per-call loop survived the entire suite, because
    # no path currently reaches dispatch with a stale flag that
    # changes anything. Correct, and undefended.
    #
    # §47 SLICE 8 MADE THE SCOPE STRUCTURAL. The per-call body is
    # this function now, so there is no enclosing iteration left
    # to hoist out of -- the widening the paragraph above defends
    # against can no longer be WRITTEN here, rather than being
    # merely absent. That is why the AST guard in
    # tests/test_grants.py moved with the body instead of being
    # deleted: what it pins is now "one call per frame, and the
    # frame is what dispatch is told about".
    #
    # A call id cannot be hoisted into a lie, and the id stays for
    # that reason plus one more: it is also how dispatch() learns
    # WHICH call the loop answered. Handed a stale one, the
    # comparison at the dispatch site fails and the call is DENIED
    # -- the mistake fails closed instead of failing open. It rests
    # on ids being distinct within a response, which is not a new
    # assumption: add_tool_result pairs every tool_result to its
    # tool_use by that same id (M4/D20), and a thread whose ids
    # collide is already unresumable.
    #
    # Set in exactly two places -- the memo/grant hit below and
    # the fresh approval further down -- and read in exactly
    # one, the single dispatch() call at the end of this block.
    authorized_call = None
    approval_prompt = None
    # A `prepare` refusal stands in for the call's answer (§149, ST5):
    # `needs_approval` is already False for it, so nothing below asks.
    denial = prepared
    request_payload = registry.request_payload(
        call.name, call.input, context)
    subject = request_payload.get("subject")
    # NA12's window opens HERE and closes before dispatch. Everything
    # inside is the sign-off's check-then-act: what has already been
    # answered about this subject, the question if nothing has, and the
    # record of the answer. A sibling that arrives mid-window waits, and
    # then finds the memo -- which is what keeps three spawns of one
    # agent at ONE question, exactly as they were sequentially.
    #
    # `gate` is a no-op for a lone call, so this costs the sequential
    # path nothing and cannot be held across a suspension there. On the
    # parallel path the frame that yields is the DRIVER, not this
    # generator: the worker steps it and pushes, so a permission request
    # still reaches the transcript before the modal it announces, with
    # no lock held across anybody's `yield`.
    with gate:
        remembered, signoff = run_info.recall_signoff(
            call.name, subject)
        #   grant_policy on a NAME-LEVEL grant only -- R13's literal
        #     claim is that approving the NAME never carries the
        #     authority for a GRANT_NEVER tool, on either path, and
        #     until now no path enforced it. Batch 6 declared the
        #     policy and taught the two functions that decide what
        #     may be OFFERED to read it; this is the reader that
        #     decides whether a grant already in hand APPLIES.
        #     `spawn_subagent` was covered only because R14's
        #     subject condition happens to catch it; `remember`
        #     carries no subject, so a grant naming it dispatched a
        #     durable cross-session write with no prompt -- M17's
        #     scenario through the one door R13 left unlocked.
        #
        #     IT MUST NOT REACH THE SIGN-OFF MEMO, and that is not a
        #     nicety: `spawn_subagent` is GRANT_NEVER, so testing
        #     the policy unconditionally here stops §23's memo
        #     applying and the same agent is asked about twice in
        #     one turn. R13 is about what approving a NAME buys; a
        #     memo is an answer somebody gave about this subject,
        #     which J8 and R14 govern instead. recall_signoff
        #     already separates them by what it returns -- the memo
        #     always carries a subset, the grant carries None.
        answered_by_name = signoff is None
        if (needs_approval
                and remembered
                and registry.grantable(call.name)
                and not (answered_by_name
                         and not _name_grant_applies(
                             registry.grant_policy(call.name),
                             attended=response_channel is not None))
                and (run_info.grant_budget is None
                     or run_info.grant_budget.take())):
            needs_approval = False
            # Batch 60. The half that was missing: the loop
            # decided this call needs no fresh answer, and until now
            # it did not tell dispatch(), which re-checks approval on
            # its own and denied every call this branch let through.
            # A second spawn of one agent, a subagent calling a tool
            # it was signed off for, and a --grant-tools name in an
            # unattended run were all refused with "requires approval
            # and was not given" and no prompt.
            authorized_call = call.id
            granted.append(
                {"tool": call.name, "params": call.input})
            # §21, and the reason this batch adds a notice at all:
            # a gated call proceeding with NO modal is the intended
            # behaviour (§25 R11 -- re-asking about the same tool
            # seconds later is noise), and it is also exactly what
            # the bug looked like from the outside. Silence was
            # indistinguishable from the bug.
            #
            # DELIBERATELY NOT in _ONCE_PER_RUN_NOTICES. That list
            # is for a STANDING CONDITION re-emitted on every step;
            # this fires only when a call actually reuses an answer,
            # which is an event -- the same reading that lets a
            # compaction that HAPPENED repeat once per compaction.
            # Once per run would go quiet again from the third spawn
            # onward, which is the silence that started this.
            #
            # Two texts, discriminated by `answered_by_name`, which
            # is already computed above: one sentence cannot honestly
            # cover both. A memo is something the user answered
            # minutes ago in this turn; a grant is something they
            # decided before the run existed, possibly on a command
            # line, and telling them they "answered earlier" would
            # describe a moment that never happened.
            collected.append({
                "kind": "approval_reused",
                "text": (
                    "%s is running on the authorization granted "
                    "before this run started." % call.name
                    if answered_by_name else
                    "Reusing your approval for %s, given earlier in "
                    "this turn." % (request_payload.get("label")
                                    or subject or call.name)),
            })
            yield LoopEvent(notice=collected[-1])
        else:
            # Not reused: nothing is carried into dispatch unless
            # this call's own answer supplies it below.
            signoff = None
        if needs_approval:
            approval_prompt = registry.approval_prompt(
                call.name, call.input, context, memory=memory)
            notice = approval_prompt.text
            # §42 (RA5). The agent's own stated reason, asked
            # of the registry so the loop names no key -- the
            # same way it asks what KIND of question a tool
            # needs and whether it needs one at all. The VALUE
            # travels rather than the key, because the two
            # shells that render it are a Textual screen that
            # imports nothing from this package and a `print`
            # in main.py.
            rationale = registry.rationale_for(
                call.name, call.input)
            # §46 (EP2). The SUBJECT of the question, resolved
            # the same way and travelling the same route: for
            # `shell` it is the command, and a shell that shows
            # it must not have to know that. Every other tool
            # answers None and its prompt is unchanged.
            headline = registry.headline_for(
                call.name, call.input)
            yield LoopEvent(permission_request={
                "tool_name": call.name, "params": call.input,
                "notice": notice,
                "rationale": rationale,
                "headline": headline,
            })
            approved, signoff = _obtain_approval(
                response_channel, call.name, call.input, notice,
                request_payload, rationale=rationale,
                headline=headline)
            if approved:
                authorized_call = call.id
                # §25 R11: run-scope is a shortcut for a chat turn,
                # where re-asking about the same tool seconds later
                # is noise. A provider that declines it is saying
                # its whole purpose is per-call supervision --
                # attended mode -- and one yes must not silently
                # cover later calls there.
                #
                # This is ALSO the only thing that carries an answer
                # between calls in a turn, and it is asked of the
                # registry rather than assumed: `spawn_subagent` is
                # the sole tool declaring grant_scope "run", so
                # `shell`, `write` and `edit` are re-asked per call
                # however many times one turn calls them.
                if (registry.grant_scope(call.name) == "run"
                        and (response_channel is None
                             or response_channel.honour_run_scope)):
                    run_info.remember_signoff(
                        call.name, subject, signoff)
            else:
                denial = _denial_reason(
                    call.name, response_channel, context,
                    asked=registry.url_question(
                        call.name, call.input, memory))
        elif call.parse_error is not None:
            # §33 W1 (#37). The loop is the only layer that can
            # see this: dispatch() takes (name, params, context)
            # and the failure is a fact about the wire, not about
            # the params -- {} is a perfectly good empty dict by
            # the time it gets there.
            #
            # RETURNED as the tool's result, not raised, for
            # A10's reason: the model is told its arguments did not
            # arrive and can reissue the call, which is the whole
            # difference between losing one step and losing a
            # ten-pass run.
            denial = call.parse_error

    # ONE dispatch call site (batch 60). There were two,
    # identical but for the two arguments that carry
    # authorization, and the one reached by an already-answered
    # call was the one that omitted them -- so every call this
    # loop decided was authorized got denied by dispatch's own
    # re-check. Two sites that must agree is the defect; one
    # site is the fix, and no future edit can teach them to
    # disagree again.
    #
    # dispatch() STILL RE-CHECKS, and must: it is a public
    # entry point and the fail-closed backstop. What changed is
    # that the loop now answers it.
    #
    # The callback is CONDITIONAL, and the condition is an
    # identity check rather than a truth test: this call, not
    # some call. See the declaration above for why the id and
    # not a flag.
    #
    # DELETING the condition -- `lambda n, p: True` outright --
    # is the one mutation here that no behaviour can catch, and
    # it is caught in tests/test_grants.py by reading this
    # source instead. Nothing can reach this line gated and
    # un-authorized today, because the three other reasons
    # `needs_approval` is turned off above are each
    # short-circuited INSIDE dispatch before its gate
    # (is_allowed raises, refusal_check returns, and a
    # parse_error never gets here at all). A fourth reason added
    # later would otherwise silently become "approve
    # everything", with every test still green.
    #
    # `signoff` needs no condition -- the memo branch above nulls
    # it on every path that is not a hit, so it is already None
    # everywhere it should be.
    if denial is not None:
        result = {"error": denial}
    else:
        try:
            result = registry.dispatch(
                call.name, call.input, context=context,
                # §47. The id the parent's MessageLog row
                # already stores for this call, so a child
                # thread can record which LINE made it --
                # one turn can spawn three, and a name is
                # not enough to tell them apart.
                call_id=call.id,
                approval_callback=(
                    (lambda n, p: True)
                    if authorized_call is not None
                    and authorized_call == call.id else None),
                approval_prompt=approval_prompt,
                parent_run=run_info,
                response_channel=response_channel,
                signoff=signoff,
                memory=memory,
                activity=activity,
                # §61 CN7. A child run is this run continuing, so it is
                # handed the same switch -- the argument that
                # `response_channel` and `activity` beside it already
                # make, for the same reason.
                cancel=cancel,
            )
        except ToolCallDenied as e:
            result = {"error": str(e)}
        except ValueError:
            # Batch 147. THE OTHER EXCEPTION dispatch() RAISES ON PURPOSE.
            #
            # Its unknown-tool guard is a ValueError and not a
            # ToolCallDenied, deliberately: the two types separate "you
            # misnamed it" from "policy blocks you", and that file frames
            # the first as a caller bug. It is -- but the caller here is a
            # language model, so the bug arrives the way a model's bugs
            # arrive: a name it invented, a name whose MCP server went
            # away between turns while its schemas are still in the
            # model's context (registry.unregister()), or a name a prompt
            # catalog advertises and nothing registered.
            #
            # Uncontained, that cost the whole turn AND left the thread
            # unresumable: D20 has already persisted the assistant row
            # carrying the `tool_use`, nothing writes a `tool_result`, and
            # M4's pairing is broken with nothing in core/compaction.py or
            # core/memory.py that repairs it -- `_settle_one`'s own words
            # for that state are "an unresumable thread". Reported as this
            # call's error instead, for the reason the parse_error branch
            # above gives in full: the model is told what went wrong and
            # can reissue, which is the difference between losing one step
            # and losing a ten-pass run.
            #
            # `is_registered` RATHER THAN THE MESSAGE is what makes this
            # specific. A bare `except Exception` would stop dispatch()
            # being the fail-closed backstop it is documented as -- a real
            # failure in the approval machinery would come back to the
            # model as a tool error and vanish -- and matching on the text
            # would be a parser where a token check will do (G2). The
            # question is asked of the registry, which is the only thing
            # that knows the answer, and a ValueError for a name that IS
            # registered re-raises exactly as it did before.
            #
            # A re-registration between the raise and this line answers
            # True and re-raises, i.e. degrades to the behaviour this
            # replaces. That is the safe direction and it is why the
            # check is not a cached snapshot.
            if registry.is_registered(call.name):
                raise
            logger.warning(
                "model called %r, which is not a registered tool; "
                "reporting that to it as this call's error", call.name)
            result = {"error": (
                f"There is no tool named {call.name} in this run, so the "
                f"call could not be made. Use one of the tools listed in "
                f"this request.")}
            # The NAME is the only thing echoed, and it is already in
            # the thread: D20 persisted the model's own `tool_use` block
            # before any of this. Nothing of the exception goes back,
            # which matters here more than it looks: an error result the
            # LOOP builds -- a denial, a parse error, this -- does not
            # pass through `check_output_policy`, while every result
            # dispatch() returns does, including its own error results
            # (tests/test_tool_failure_containment.py pins that). So this
            # is one of the few result strings in the system that no
            # redactor will ever see.
    return _CallOutcome(
        result=result, granted=granted, notices=collected)


def _dispatch_parallel(calls, *, context, run_info, response_channel,
                       memory, activity, cancel=None):
    """Run several calls of one response at once (NA9, NA10, NA15).

    A GENERATOR yielding every worker's narration as it arrives, and
    RETURNING [(call, _CallOutcome)] in the model's original call order.

    THREADS, NOT ASYNCIO. `_run` is a synchronous generator and everything
    under it is blocking I/O -- a provider call, a modal a human is
    looking at, a SQLite write. Converting that to coroutines is a rewrite
    of every layer; a bounded pool is the change that fits what is already
    here.

    EVERY FUTURE CARRIES `contextvars.copy_context()`, which is what makes
    the child's span see its real parent. Batch 67 chose a ContextVar for
    the parent link over a parameter partly for this: a var is per-context,
    so a copied context travels with the submitted call, while a plain
    module global would be wrong the moment two children ran.

    THE CONDUIT IS HOW A WORKER NARRATES, and it is the fifth blocker N8
    named -- "a synchronous generator with no yield point inside
    dispatch()". A worker thread cannot yield out of this generator. What
    it can do is put the event on a queue that THIS frame, which is still
    inside `_run`'s body and can still yield, drains as the events arrive.
    So narration stays live: a permission request from one child reaches
    the transcript while its siblings are still running.

    Note what this does NOT do. It does not forward a CHILD'S events --
    §18/D6 keeps a child's stream out of its parent, and
    core/agent_activity.py exists because of it. The events on this queue
    are the PARENT'S own, about its own tool calls, which it would have
    yielded itself had it not handed the work to a thread.

    UNBOUNDED QUEUE, deliberately: a worker must never block on the
    conduit. A bounded one would make a slow consumer able to stall a run,
    which inverts who is waiting for whom. The bound that matters is on
    the POOL.

    A worker signals its own end rather than being polled for it, so this
    drains exactly and never sleeps. If a call hangs, this frame waits
    forever -- which is what a hanging sequential tool already does, so
    the shape adds no new way to wedge.
    """
    conduit: queue.Queue = queue.Queue()
    # `[(call, outcome_or_None, exception_or_None)]`, in the order the
    # futures were submitted, which is the order the MODEL asked (NA11).
    #
    # A LIST RATHER THAN A DICT KEYED BY `call.id`, which is what this was
    # until batch 76's review round. The id is the PROVIDER'S, and
    # core/client.py's v1-compatible branch defaults a tool-call fragment's
    # id to "" and fills it only if a delta carries one -- the same branch
    # that accumulates `function.name` across deltas because some providers
    # split it, so a provider being sloppy here is the case this code is
    # written for. Two spawns arriving with one id made a dict hand every
    # call in the batch the last-finishing worker's outcome: the model told
    # one child's answer for a different child's call, which is the exact
    # thing NA11 exists to prevent. Positions cannot collide, so ordering
    # is now structural rather than a lookup.
    settled_calls: list = []

    def _work(call):
        """Drive one call's generator, pushing what it would have yielded."""
        try:
            gen = _dispatch_one(
                call, context=context, run_info=run_info,
                response_channel=response_channel, memory=memory,
                activity=activity, cancel=cancel, gate=_GATE_LOCK)
            while True:
                conduit.put(("event", next(gen)))
        except StopIteration as stop:
            return stop.value
        finally:
            # Runs on the return path and on the raising one, so the
            # drain below always terminates. A worker that died still
            # reports that it is done.
            conduit.put(("done", None))

    workers = max(1, min(len(calls), config.SUBAGENT_MAX_PARALLEL))
    abandoned = False
    with ThreadPoolExecutor(max_workers=workers,
                            thread_name_prefix="venastine-call") as pool:
        futures = []
        for call in calls:
            futures.append(
                (call, pool.submit(copy_context().run, _work, call)))
        outstanding = len(calls)
        # ABANDONED MID-BATCH, the window #215 names (batch 221). A
        # consumer that goes away at one of these yields -- the TUI closes
        # its generator on shutdown -- used to take every finished call's
        # outcome with it: D20 had written their `tool_use` blocks, the
        # tools had run, and no row answered them. So the GeneratorExit is
        # held while the workers finish, which the pool's own exit already
        # waited for, and every outcome is recorded in the model's order
        # below before it is raised again. NA11 is untouched: nothing is
        # recorded out of order, only no longer dropped.
        try:
            while outstanding:
                kind, payload = conduit.get()
                if kind == "done":
                    outstanding -= 1
                else:
                    yield payload
        except GeneratorExit:
            abandoned = True
        for call, future in futures:
            try:
                settled_calls.append((call, future.result(), None))
            except Exception as e:      # noqa: BLE001 -- NA14, see below
                settled_calls.append((call, None, e))

    # NA14. A RAISING SIBLING BECOMES ITS OWN RESULT, and this is a
    # deliberate behaviour change scoped to a parallel batch.
    #
    # Sequentially an exception out of a tool leaves `_run` and ends the
    # turn; §16 AC3 pins that this must not kill the app (`test_tui.py`),
    # and a lone call keeps exactly that. In a batch it would discard the
    # finished work of every sibling -- runs that cost a model call each
    # and whose answers are already in hand -- so the raise is converted
    # to this call's error result and the turn goes on.
    #
    # A BACKSTOP RATHER THAN THE USUAL PATH. `dispatch()` already turns a
    # handler's exception into an error result, and BOTH exceptions it
    # raises on purpose -- ToolCallDenied and the unknown-tool ValueError
    # -- are caught inside `_dispatch_one`. What reaches here is a failure
    # in the approval machinery itself. Logged with the traceback for
    # dispatch()'s reason -- a real bug must stay findable -- and reported
    # to the model in the shape it already understands.
    #
    # THIS COMMENT USED TO NAME THE UNKNOWN TOOL, and could not be reached
    # by it (batch 147): `registry.parallel()` answers False for a name it
    # does not hold, so `_parallel_groups` always put an unknown call in a
    # group of ONE, and a group of one takes the sequential branch. The
    # containment it described was in the wrong function for the failure
    # it named -- so the failure ended the turn and this backstop never
    # saw it. Both halves are fixed: `_dispatch_one` contains it for both
    # drivers, and the sentence above no longer claims a case this cannot
    # see.
    ordered = []
    for call, outcome, failure in settled_calls:
        if failure is not None:
            logger.exception(
                "parallel tool call %s (%s) raised; reporting it as that "
                "call's error and continuing with its siblings",
                call.id, call.name, exc_info=failure)
            # M-06: route loop-synthesised parallel exception errors through
            # `check_output_policy` so secrets in `str(failure)` are redacted
            # before reaching conversation memory or the remote LLM.
            ordered.append((call, _CallOutcome(
                result=check_output_policy(
                    call.name, {"error": "%s failed: %s" % (
                        call.name, failure)}))))
        else:
            ordered.append((call, outcome))
    if abandoned:
        # Recorded, never announced: there is nobody left to announce to,
        # and a generator that yields after GeneratorExit is a
        # RuntimeError. A failure to record is logged rather than raised,
        # so it cannot replace the close the consumer asked for.
        for call, outcome in ordered:
            try:
                _settle_one(call, outcome, memory, [], [])
            except Exception:  # noqa: BLE001 -- see above
                logger.exception("Could not record %s's result while the "
                                 "batch was being closed", call.id)
        raise GeneratorExit
    return ordered


def _settle_one(call, outcome, memory, granted_calls, notices) -> list:
    """Record ONE finished call, at its turn in call order, and return the
    events that announce it.

    Split out of the per-call body so both drivers reach it identically,
    and so everything that touches `memory` or the turn's shared lists
    happens on the generator's own thread in the model's own order (NA11).
    A reordered turn is a thread that will not resume: `add_tool_result`
    pairs each result to its `tool_use` by id (M4/D20).

    A FUNCTION, NOT A GENERATOR, since batch 221 (#215). As a generator it
    yielded between one call's row and the next one's, so a batch closed
    at its first `tool_result` lost the rows of every call after it, and
    `_dispatch_parallel` had nothing to record its finished calls with
    once its own consumer had gone. Returning the events lets the batch
    record every result before announcing any, and lets the abandoned path
    record without announcing at all.
    """
    granted_calls.extend(outcome.granted)
    notices.extend(outcome.notices)
    result = outcome.result
    events = []

    # §23 slice 2 (J10). A tool may attach a `notice` to its
    # result for the shell to show; it is forwarded as a
    # LoopEvent and REMOVED from what the model sees.
    #
    # Generic on purpose. The alternative was for the loop to
    # notice that `todo_write` had just run, which puts a tool
    # name in this file -- exactly what ToolSpec.grant_scope and
    # ToolSpec.request_kind exist to avoid. Any later tool that
    # wants to say something mid-turn gets this route free.
    #
    # POPPED, not copied: a notice is plumbing for the shell, and
    # leaving it in the result would send the TUI panel's trigger
    # to the model as if it were part of the tool's answer.
    if isinstance(result, dict) and "notice" in result:
        notice = result.pop("notice")
        if isinstance(notice, dict) and notice.get("kind"):
            events.append(LoopEvent(notice=notice))
        else:
            # A malformed notice is a bug in the tool, not a
            # reason to fail the call -- the result is still
            # good. Logged rather than raised, and the key is
            # gone either way so it cannot reach the model.
            logger.warning(
                "%s returned a malformed notice; dropping it: %r",
                call.name, notice)

    # Persist BEFORE emitting (#42). A generator only advances
    # while someone iterates it, so emitting first made the row
    # depend on a consumer continuing to read -- and an
    # abandoned generator left the `tool_use` D20 already wrote
    # with no matching `tool_result`, which is M4's pairing
    # broken from the other side and an unresumable thread.
    # Same rule §22 gives _Progress.checkpoint() for trace
    # lines. The event carries nothing the persist needs, so
    # the order is free.
    memory.add_tool_result(call.id, result)
    events.append(LoopEvent(tool_result={"id": call.id, "result": result}))
    return events


def _finish_cancelled(memory, response, *, partial_text, unrun, reason,
                      granted_calls, notices, totals):
    """Everything a cancelled turn leaves behind, in ONE place (§61 CN3).

    Three sites reach it -- the step boundary, a stream cut part way
    through, and the gap between two tool groups -- and they differ only
    in what they have in hand. Writing the terminal event at each would
    be three chances to forget one of the three things below, and the
    last of them is what keeps the thread resumable.

    `partial_text` is the accumulated deltas when the stream was cut, and
    None otherwise. It is the only case that PERSISTS, because it is the
    only one holding an assistant turn D20 has not already written. Empty
    text persists nothing: a turn stopped before its first token said
    nothing, and an empty assistant row is one every later request has to
    carry.

    `unrun` is every tool call of this response that will not get a
    result. #42 is the same lesson from the other side -- a `tool_use`
    persisted with no matching `tool_result` is M4's pairing broken and
    an UNRESUMABLE thread -- so a cancelled turn answers every call the
    model made, including the ones it declined to run. The answer is an
    `error`, which is the shape a denied call already takes.

    CN5: a SYNTHESISED response reports an EMPTY usage dict, not zeros.
    The provider sends usage with its final message and a cut stream has
    none, so the honest statement is "not measured" -- and the two stay
    distinguishable, since `"input_tokens" in usage` is False here and
    True for a step that genuinely cost nothing. A zero would be the
    instrument that lies, which batches 118 and 119 each paid for once.

    CANCELLED IS NOT FAILED. Nothing here calls `mark_turn_failed`: the
    frame above draws exactly that distinction for an abandoned
    generator, and §60's UH6 records UHP arriving at it independently.
    """
    if partial_text is not None:
        response = ModelResponse(text=partial_text, usage={})
        if partial_text:
            memory.add_assistant_message(response)
    elif response is None:
        response = ModelResponse(text="", usage={})
    for call in unrun:
        result = {"error": reason}
        memory.add_tool_result(call.id, result)
        yield LoopEvent(tool_result={"id": call.id, "result": result})
    response.stop_reason = "cancelled"
    response.granted_calls = granted_calls
    response.notices = notices
    (response.turn_billed_tokens, response.turn_new_tokens,
     response.turn_output_tokens) = totals
    yield LoopEvent(final_response=response, stop_reason="cancelled")


#: What the model is told about a tool call of a reply its provider stopped
#: (ROADMAP_v4 §179, SF3).
REFUSED_CALL = ("Not run: the provider stopped this reply for its content "
                "before it was finished, so none of its tool calls was made.")


def _both_declined(error: NoReply, switch: dict) -> NoReply:
    """The second model withheld its reply too, so the turn fails with both
    reasons (ROADMAP_v4 §180, FB5). Still a `NoReply`, so nothing retries
    it."""
    first, _second = second_model.pairs(switch)
    refusal = switch["instead_of"].get("refusal")
    return NoReply(
        second_model.sentence(f"{second_model.label(*first)} stopped for the "
                              f"content{refusal_note(refusal)}")
        + f" The second model was asked, and: {error}",
        kind=error.kind, http_status=error.http_status,
        content_type=error.content_type, reason=error.reason,
        refusal=second_model.with_first(error.refusal, switch))


def _finish_refused(memory, response):
    """End the turn on a reply the provider stopped for its content part way
    (ROADMAP_v4 §179, SF1 and SF3).

    NO TOOL CALL IN IT RUNS. A provider can stop a reply after a call was
    already whole, and the stop then stands where "the model is waiting for
    its tools" would have: the calls are part of a reply that was withdrawn,
    and the last of them may have been cut anywhere. Each is answered with
    an error, `_finish_cancelled`'s rule, because a call with no result
    leaves a thread the provider refuses to continue (#42).

    The text is kept, as §126's NR3 decided: D20 wrote the row before this
    ran, and the row says it was stopped (SF4).
    """
    for call in response.tool_calls:
        memory.add_tool_result(call.id, {"error": REFUSED_CALL})
    for call in response.tool_calls:
        yield LoopEvent(tool_result={"id": call.id,
                                     "result": {"error": REFUSED_CALL}})
    response.stop_reason = REFUSED_STOP
    yield LoopEvent(final_response=response, stop_reason=response.stop_reason)


#: What a resumed pass tells the model about a call its run never answered
#: (ROADMAP_v3 §98, RS4). Worded for the model, which is who reads it.
UNANSWERED_ON_RESUME = (
    "Not run: the research run stopped before this call returned a result. "
    "Call it again if you still need it.")


def answer_unanswered_calls(memory) -> int:
    """Write an error result for every call of the thread's LAST assistant
    turn that has no result yet, and return how many (ROADMAP_v3 §98, RS4).

    #42's lesson and `_finish_cancelled`'s, reached from a third side. A
    run killed while a tool ran leaves the `tool_use` D20 had already
    written with no `tool_result`, and a provider refuses the next request
    built from that thread. A cancelled turn answers its calls before it
    ends; a killed one could not, so the run that RESUMES the thread
    answers them first, in the shape a denied call already takes. Only the
    last assistant turn: every earlier one was answered before the loop
    took its next step.
    """
    messages = memory.messages
    last = next((i for i in range(len(messages) - 1, -1, -1)
                 if messages[i].get("role") == "assistant"), None)
    if last is None:
        return 0
    answered = {m.get("tool_call_id") for m in messages[last + 1:]
                if m.get("role") == "tool"}
    missing = [call["id"] for call in messages[last].get("tool_calls") or ()
               if call.get("id") not in answered]
    for call_id in missing:
        memory.add_tool_result(call_id, {"error": UNANSWERED_ON_RESUME})
    return len(missing)


class RunAgentLoop:

    @staticmethod
    def _run(memory: ConversationMemory, *args, **kwargs):
        """The loop, recording on the thread why a run that raised failed.

        Batch 91. A thin frame around `_run_steps`, which IS the loop and
        whose docstring documents every argument. `yield from` forwards each
        event and the return value unchanged, so nothing driving `_run` can
        tell the frame is there -- and nothing about the exception changes
        either: core/events.py has no error variant on purpose, and it still
        propagates to whoever drains this, exactly as it did.

        Without it a run that failed left nothing behind in its thread --
        D20 persists an assistant turn only once a call returns -- so a
        subagent whose first call failed replayed as its task and nothing
        else. One frame covers every caller: a TUI turn, a CLI turn, a
        spawned subagent, a one-shot, a research pass.

        `Exception`, not `BaseException`: a GeneratorExit is an ABANDONED
        generator (#42, a TUI quitting mid-turn), not a failed run, and
        recording it would stamp a failure on a turn nobody saw fail.
        Recording must never replace the error it records, so its own
        failure is warned and swallowed.
        """
        try:
            # ROADMAP_v3 §108 (PW2, PW3). What the run is doing while it
            # does it, for a viewer and the sidebar: the archive holds
            # finished steps only. The conversation's own run, whose
            # stream is the transcript, keeps its phase and no text
            # (§102, MW3), so a shell can say it is waiting on the model.
            # Ended however the run ends, a closed generator included.
            with live_runs.runs.watching(memory,
                                         phase_only=(THREAD_KIND_CHAT,)):
                return (yield from RunAgentLoop._run_steps(
                    memory, *args, **kwargs))
        except Exception as error:
            try:
                # THE DURABLE SINK, so the vocabulary matters most
                # here (batch 144). `API_URL` is user-supplied
                # through `save_credentials(api_url=...)`, an httpx error
                # names the URL it failed on, and this row lands in
                # `MessageLog.error` in app.db -- which `docs/PRIVACY.md`
                # says is deleted by wiping the database, not one thread.
                # `redact_secrets` alone would keep a URL's userinfo.
                memory.mark_turn_failed(
                    redact_diagnostic_text(provider_errors.describe(error)))
            except Exception:  # noqa: BLE001 -- see the docstring
                logger.warning(
                    "Could not record this run's failure on its thread.",
                    exc_info=True)
            raise

    @staticmethod
    def _run_steps(
        memory: ConversationMemory,
        system_prompt: str,
        provider_name: str,
        model: str,
        context: Optional[ToolContext],
        max_steps: int,
        max_total_tokens: Optional[int] = None,
        temperature: Optional[float] = None,
        effort: Optional[str] = None,
        response_channel=None,
        granted_tools: Optional[set] = None,
        grant_budget=None,
        compaction_mode: Optional[str] = None,
        activity=None,
        cancel=None,
        supplied=None,
        corpus=None,
    ):
        """Generator yielding LoopEvent objects as the loop progresses.

        context: an optional ToolContext (§15) restricting which tools are
        available and which need approval this run. None means only global
        config policy applies, which is every production caller until §18
        introduces agents. This replaced an `allowed_tools` list that did
        the same job one layer up: the loop no longer decides tool
        membership itself, it just hands the context to the registry and
        lets security/permissions.py compose the layers.

        response_channel: an optional core.interaction.ResponseChannel --
        the ONE way this loop asks a human anything (§23 AC1). None means
        nothing can be asked, and any call that would need approval is
        denied. Replaced a queue.Queue plus a separate ApprovalProvider,
        which were the same exchange with two sets of plumbing; a shell
        that needs the thread handoff (the TUI parks its worker while the
        UI thread renders a modal) does that inside its own `ask`.

        granted_tools: names the user has ALREADY approved for this run
        (§18 subagent sign-off). A spawned subagent receives the set the
        user signed off when approving the spawn, so it does not re-ask
        for tools already covered. A grant, not a policy relaxation: it
        records an approval given early, which is why it lives on RunInfo
        rather than in the ToolContext's approval_overrides (those OR, and
        so can only tighten).

        grant_budget: a core.approval.GrantBudget capping how many granted
        calls may skip the prompt (§25 R6), or None for no cap. Shared by
        reference across every pass of a pipeline run. Exhaustion makes
        the grant stop applying, so calls fall back to being asked.

        compaction_mode (§21): None -- the default since batch 16 (#43) --
        means DERIVE from what the thread is: research_pass and subagent
        threads get M6's backstop wherever they are re-entered, a chat
        thread gets the ordinary working-set trigger. An explicit value
        wins, and stream_deep_research_mode passes "backstop" explicitly
        as the definition site. Before this, every continue_conversation
        caller silently ran on the chat trigger: a pass's JSON retry and
        the §20 reviewer evaluated a threshold their own threads were
        never meant to answer to.

        cancel (§61): an optional core.cancel.CancelToken. None -- every
        caller that has not opted in, which is every caller predating
        §61 -- means nothing can stop this run, exactly as before. Set,
        it is read at the three sites inside this function that CN2
        names (the fourth is the shell's own drain), and the run then
        ENDS on `stop_reason: "cancelled"` rather than raising. It must
        not raise: the frame above records a failure on the thread for
        any exception that is not a GeneratorExit, and a person changing
        their mind is not a failed run.
        """
        # §29/#45 belt. `_run` is a generator, so this fires on the first
        # next() -- which for every production caller is immediate, since
        # all three wrappers drain eagerly. It exists because the loader
        # repairs agent files (#45) while a DIRECT caller bypasses that
        # repair entirely: there is no file to lose here, only a bug worth
        # naming, so this raises rather than substituting. The old failure
        # was an AttributeError on `response.stop_reason` after an empty
        # step loop -- a traceback pointing three layers away from the bad
        # value that caused it.
        if isinstance(max_steps, bool) or not isinstance(max_steps, int) \
                or max_steps < 1:
            raise ValueError(
                f"max_steps must be a positive integer, got {max_steps!r}. "
                f"Agent definitions carrying an invalid max_steps are "
                f"repaired by the loader to {config.MAX_ITERATIONS} "
                f"(max_steps in config.yaml); direct callers must pass a valid "
                f"value themselves.")
        # ROADMAP_v4 §180 (FB3). A pass's own thread that already went on
        # with the second model stays there: a corrective run on it would
        # otherwise send the first model what it has just declined. A chat
        # goes back to its own model with the next turn.
        switch = None
        if getattr(memory, "kind", THREAD_KIND_CHAT) != THREAD_KIND_CHAT:
            switch = second_model.going_on(memory.messages, provider_name,
                                           model)
        if switch is not None:
            system_prompt = system_prompt.replace(
                _identity(model, provider_name),
                _identity(switch["model"], switch["provider"]))
            provider_name, model = switch["provider"], switch["model"]
        asked_effort = effort
        client = api_initialization(provider_name)
        # Validate the level against the model that will RECEIVE it, here
        # rather than at each caller. Every path -- CLI chat, each research
        # pass, a TUI turn, a spawned subagent -- reaches the wire through
        # this function, so this is the one place that cannot be bypassed
        # by a new caller forgetting to check. It also makes the agent case
        # correct by construction: an agent declaring its own model is
        # validated against THAT model, not the one the parent was using.
        effort = effort_for(client, provider_name, model, effort)
        # Prime the context-window cache on the same one-per-process
        # footing, and HERE for effort_for's reason: this is the one place
        # every send crosses, so a new caller cannot forget it. On
        # ANTHROPIC it is a pure cache hit -- effort_for's own retrieve
        # already recorded the window off the ModelInfo it fetched -- so
        # the only providers this actually calls for are Google and the
        # v1-compatible roster. The result is read back, without a client,
        # by compaction.context_limit(); a failure here is warned and
        # simply leaves the static table answering.
        context_window_for(client, provider_name, model)
        # §18 headless callability rule (user-widened from approval-only):
        # with no way to ask, a tool that needs approval is uncallable in
        # this configuration, so it is not advertised -- but named once in
        # a WARNING so the hiding is never silent.
        #
        # §25: "no way to ask" is not "not a TUI". A research pass with a
        # channel CAN ask, so hiding its gated tools would report a
        # limitation the run does not have. §23 made this one condition
        # again -- it was two while there were two routes.
        #
        # §25 R15: and "nothing can ask" is not "nothing has answered". A
        # GRANT is an answer given before the call existed, so a granted
        # tool is callable with no channel at all -- which is the whole
        # point of `--grant-tools` on an unattended run. #156: this filter
        # could not see the grant, so a grant-only run advertised exactly
        # what an unflagged one did while the CLI printed that it had
        # authorised something. The enforcement path below honoured the
        # grant correctly; the model was simply never told the tool was
        # there, so it never emitted the call.
        #
        # run_info IS BUILT ABOVE THIS, not below it as it was before R15.
        # The schemas call now needs the grant, and the grant lives on
        # run_info -- building it after would read the name before it is
        # bound. Nothing else moved: it depends only on values already in
        # scope here.
        run_info = RunInfo(
            model=model, provider_name=provider_name, effort=effort,
            granted_tools=set(granted_tools or ()),
            grant_budget=grant_budget,
            images=_images_deliverable(provider_name, memory),
            # ROADMAP_v3 §113 (WT3): the files the user supplied for this
            # research run, which read_source pages through.
            supplied=supplied,
            # ROADMAP_v3 §106: the research run's corpus, for fetch_url.
            corpus=corpus)
        headless = response_channel is None
        # The BUDGET is deliberately not consulted here. Advertisement is
        # decided once per step; R6 makes exhaustion fall back to asking
        # (or, headless, to denying) at CALL time, which is a per-call
        # answer. Hiding a tool mid-run when the ceiling ran out would
        # change what the model can see between one step and the next for
        # a reason it cannot observe, and the model would read that as the
        # tool having ceased to exist.
        tool_schemas = registry.schemas(
            context, callable_only=headless, granted=run_info.granted_tools,
            images=run_info.images, supplied=bool(run_info.supplied))
        if not run_info.images:
            unoffered = tuple(sorted(registry.image_hidden(
                context, granted=run_info.granted_tools)))
            key = (provider_name, getattr(memory, "kind", THREAD_KIND_CHAT),
                   unoffered)
            if unoffered and key not in _image_notices_shown:
                _image_notices_shown.add(key)
                logger.warning(
                    "Not advertising %s: an image in its result could not "
                    "reach the model in this run (provider %s is not marked "
                    "`accepts_images` in %s, or this is a research pass).",
                    ", ".join(unoffered), provider_name,
                    credentials.location())
        if headless:
            hidden = tuple(sorted(registry.headless_hidden(
                context, granted=run_info.granted_tools,
                images=run_info.images)))
            if hidden and hidden not in _headless_notices_shown:
                _headless_notices_shown.add(hidden)
                logger.warning(
                    "Headless run (no permission channel): not advertising "
                    "%s -- they require approval and nothing here can "
                    "grant it.",
                    ", ".join(hidden),
                )
        total_tokens_used = 0
        # ROADMAP_v3 §108. This run's live record, opened by `_run`; the
        # null handle for the conversation's own run and for a caller that
        # reaches here without `_run`.
        watch = live_runs.runs.watch(memory)
        # #4: the size instrument, kept strictly beside the spend meter.
        # turn_baseline_input is the FIRST call's prompt -- the thread as
        # this turn inherited it, which this turn did not add. Every later
        # step contributes its output plus whatever NEW material entered
        # the context (positive input deltas; a mid-turn compaction SHRINKS
        # the prompt, and clamping at zero keeps that shrink from being
        # read as negative growth). turn_billed/turn_new ride every
        # response; memory.record_billed accumulates thread-since-resume.
        turn_prev_input: Optional[int] = None
        turn_new_tokens = 0
        # Batch 61, the third instrument. Output ALONE -- see the field's
        # comment on ModelResponse for why neither of the two above can
        # stand in for it once a duration is divided into the result.
        turn_output_tokens = 0
        # §25 audit trail. Attached to the response object below rather
        # than at each of the three return points, so a stop condition
        # added later cannot forget to carry it -- the list is shared by
        # reference and keeps filling as tools dispatch.
        granted_calls: list = []
        # §21, same pattern and the same reason.
        notices: list = []

        def bill(reply) -> None:
            """Count one call that came back, kept or not."""
            nonlocal total_tokens_used, turn_output_tokens
            spent_in = reply.usage.get("input_tokens", 0)
            spent_out = reply.usage.get("output_tokens", 0)
            total_tokens_used += spent_in + spent_out
            turn_output_tokens += spent_out
            memory.record_billed(spent_in + spent_out)
            # ROADMAP_v3 §97 (UF4, UF9). The ONE place a call is counted for
            # `/usage`: into the ledger the shell is counting, under the
            # source the run was started as (UF8), with the provider's own
            # counts and the coerced ones left out. This run's own thread
            # is `billed`'s span, so the ledger's "this thread" section and
            # the usage line still cover the same calls.
            usage_view.record(
                provider_name, model, reply.usage,
                getattr(reply, "usage_unreported", ()),
                research=getattr(memory, "kind", THREAD_KIND_CHAT)
                == THREAD_KIND_RESEARCH_PASS)

        def say(kind: str, text: str, **more):
            notices.append({"kind": kind, "text": text, **more})
            yield LoopEvent(notice=notices[-1])

        def go_on_with_second(refusal, drawn: bool, reply=None):
            """ROADMAP_v4 §180. Move this run to the second model after a
            reply its provider stopped for its content; returns whether it
            did. *reply* is the part that arrived, None when none did.

            Everything is settled before anything is taken back: a second
            model that is not set, not to be asked or not reachable leaves
            the turn to end as §179 ends it, with the text still there."""
            nonlocal client, provider_name, model, effort, switch
            nonlocal system_prompt, tool_schemas
            if switch is not None or is_cancelled(cancel):
                return False
            pair, why_not = second_model.choose(provider_name, model, refusal)
            if pair is None:
                if why_not:
                    yield from say(second_model.NOT_SWITCHED, why_not)
                return False
            spent = sum(reply.usage.get(name, 0) for name in
                        ("input_tokens", "output_tokens")) if reply else 0
            if (max_total_tokens is not None
                    and total_tokens_used + spent >= max_total_tokens):
                yield from say(
                    second_model.NOT_SWITCHED,
                    "The second model was not asked: this turn has reached "
                    "its token budget.")
                return False
            try:
                second_client = api_initialization(pair[0])
            except Exception as error:  # noqa: BLE001 -- the stop is the news
                yield from say(
                    second_model.NOT_SWITCHED,
                    f"The second model, {second_model.label(*pair)}, could "
                    f"not be asked: "
                    f"{redact_diagnostic_text(provider_errors.describe(error))}")
                return False
            if reply is not None:
                # Paid for, and counted under the model that was paid (FB7).
                bill(reply)
            first = (provider_name, model)
            switch = second_model.record(first, pair, refusal)
            system_prompt = system_prompt.replace(
                _identity(model, provider_name), _identity(pair[1], pair[0]))
            client, (provider_name, model) = second_client, pair
            effort = effort_for(client, provider_name, model, asked_effort)
            context_window_for(client, provider_name, model)
            # In place, because the answers given so far in this run are on
            # it. A subagent spawned from here inherits the second model.
            run_info.provider_name, run_info.model = provider_name, model
            run_info.effort = effort
            run_info.images = _images_deliverable(provider_name, memory)
            tool_schemas = registry.schemas(
                context, callable_only=headless,
                granted=run_info.granted_tools, images=run_info.images,
                supplied=bool(run_info.supplied))
            if drawn:
                watch.retract()
                yield LoopEvent(retract={
                    "text": f"{second_model.label(*first)} stopped this "
                            f"reply for its content, so it is taken back"})
            kind = getattr(memory, "kind", THREAD_KIND_CHAT)
            line = second_model.switched_line(
                switch, "turn" if kind == THREAD_KIND_CHAT else "pass"
                if kind == THREAD_KIND_RESEARCH_PASS else "run")
            if kind == THREAD_KIND_SUBAGENT:
                # Drained, so its events reach no screen. The log does,
                # and a research run's record says it (FB8).
                from core.reasoning import second_passes

                logger.warning("%s", line)
                second_passes.note(None, switch)
            yield from say(second_model.SWITCHED, line, switch=switch)
            # The thread may be more than the second model's window holds.
            yield from _maybe_compact(
                memory, model, provider_name, notices,
                compaction_mode
                if compaction_mode is not None
                else _derived_compaction_mode(memory),
                activity=activity, depth=_compactor_depth(context))
            return True

        # Turn boundary (M3). The primary trigger: the thread is settled,
        # nothing is mid-flight, and last_input_tokens is the provider's
        # own measurement of what the previous call was sent.
        yield from _maybe_compact(
            memory, model, provider_name, notices,
            compaction_mode
            if compaction_mode is not None
            else _derived_compaction_mode(memory),
            activity=activity, depth=_compactor_depth(context))

        response = None
        # ROADMAP_v3 §95 (RO2). Whether this run has already asked the model
        # to follow a reasoning-only reply. ONE ask per run: a model that
        # answers the ask with reasoning only again is not going to be
        # talked out of it by a second, and every ask is a billed step.
        nudged = False
        for step in range(max_steps):
            # §61 CN2, the step boundary -- and ABOVE the reset below,
            # which is the whole reason it sits here rather than at the
            # foot of the body. The response it reads is the PREVIOUS
            # step's: already counted, already persisted, and the last
            # thing the model actually said. That is the shape
            # "max_steps exhausted" already has at the end of this loop.
            # Below the reset it would read None on every iteration and
            # report an empty answer for a turn that had produced
            # several.
            if is_cancelled(cancel):
                yield from _finish_cancelled(
                    memory, response, partial_text=None, unrun=(),
                    reason=cancel.reason, granted_calls=granted_calls,
                    notices=notices,
                    totals=(total_tokens_used, turn_new_tokens,
                            turn_output_tokens))
                return
            response = None
            # Batch 91. ONE model call, attempted up to
            # 1 + MODEL_CALL_MAX_RETRIES times. Since ROADMAP_v3 §102 (MW1)
            # this is the ONLY retry: every client is built with
            # `max_retries=0`, where the SDKs' two used to sit inside each
            # of these attempts, nine requests a call and none of them on a
            # screen. An error sent INSIDE a stream that opened with 200 is
            # raised straight up by both SDKs, and that is how OpenRouter
            # reports an overloaded upstream. Which failures qualify is
            # core/provider_errors.py's question.
            #
            # §102 (MW4): a stop is read before each retry and during the
            # wait before it. A cooperative stop cannot reach a read already
            # blocked in the SDK (core/cancel.py), so a stop pressed while a
            # call is silent lands when that read gives up -- at most
            # model_call_read_timeout_s -- and the turn ends stopped, not
            # failed. Measured on main: the stop waited out the read, then
            # every remaining attempt, and the turn ended as the timeout.
            #
            # `shown` was the boundary until batch 113 (TECHNICAL_DEBT 25).
            # It read "a RichLog row cannot be taken back", which was true
            # of the transcript as it stood: a retry after a delta would
            # have drawn the answer a second time under the half already on
            # screen, so a DRAWN run was refused the retry a reader most
            # wanted. Batch 112 made a row retractable -- `_replay()` draws
            # the transcript from `_entries` -- so the loop now says what
            # happened and the drawing surface takes its own rows back.
            #
            # `shown` survives with a different job: it is no longer "may we
            # retry" but "is there anything to retract", which is the only
            # question left for it to answer.
            #
            # Below the wrappers that write the user message, so a retry
            # never writes it twice; and before the accounting, so only the
            # attempt that succeeded is counted or persisted (D20). A failed
            # stream reports no usage to count in any case.
            retry = 0
            # §61 CN4. The deltas are accumulated HERE because no
            # provider branch can supply them after a cut: the Anthropic
            # one builds its text from `stream.get_final_message()`,
            # which a stream broken off part way never produces. Reset
            # per ATTEMPT, beside `shown`, so a retry that retracts what
            # was drawn does not also keep it.
            cut_short = False
            while True:
                shown = False
                partial = []
                # §108 (PW3): a call is out and nothing of it has arrived.
                watch.call_started()
                try:
                    for token in call_model_stream(
                        client, provider_name, model, memory.messages,
                        system_prompt, tool_schemas, temperature, effort,
                    ):
                        if token.final_response is not None:
                            response = token.final_response
                        # §61 CN2, and guarded on `response is None`
                        # rather than placed by line order, because
                        # placement alone was not enough: a cancel
                        # arriving in the gap before the final-response
                        # token still cut a call that had already been
                        # made and paid for, and its usage went with it.
                        # A step holding a complete response is
                        # FINISHED -- it is accounted and persisted
                        # exactly as always, and the stop lands at the
                        # next site instead.
                        if response is None and is_cancelled(cancel):
                            cut_short = True
                            break
                        if token.text_delta:
                            shown = True
                            partial.append(token.text_delta)
                            watch.delta(text=token.text_delta)
                            yield LoopEvent(token_delta=token.text_delta)
                        if token.thinking_delta:
                            shown = True
                            watch.delta(thinking=token.thinking_delta)
                            yield LoopEvent(thinking_delta=token.thinking_delta)
                except Exception as e:  # noqa: BLE001 -- re-raised unless it qualifies
                    if isinstance(e, NoReply) and e.kind == NO_REPLY_REFUSED:
                        # ROADMAP_v4 §180 (FB1): withheld whole.
                        if (yield from go_on_with_second(
                                e.refusal or {}, drawn=shown)):
                            retry = 0
                            continue
                        if switch is not None:
                            raise _both_declined(e, switch) from e
                        raise
                    retry += 1
                    transient = provider_errors.is_transient(e)
                    if transient and is_cancelled(cancel):
                        # §102 (MW4). Stopped while this attempt was out,
                        # and it failed the way a retry is for -- a
                        # timeout, most often, which is how a stop pressed
                        # on a silent call arrives. That is not what ended
                        # the turn: the stop did, so it ends stopped, the
                        # last attempt included. CN4's rule for what it had
                        # drawn, which is kept. The failure is the log's,
                        # at INFO, because the screen has the stop's line.
                        # A failure no retry is for still raises: a bug or
                        # a refusal is not hidden behind a stop.
                        logger.info(
                            "Model call to %s/%s failed after the run was "
                            "stopped (%s); not retried.", provider_name,
                            model, provider_errors.describe(e))
                        cut_short = True
                        break
                    if retry > config.MODEL_CALL_MAX_RETRIES or not transient:
                        raise
                    response = None
                    delay = provider_errors.backoff_delay(
                        retry, config.MODEL_CALL_RETRY_BASE_DELAY_S,
                        provider_errors.retry_after_s(e))
                    attempts = config.MODEL_CALL_MAX_RETRIES + 1
                    logger.warning(
                        "Model call to %s/%s failed (%s); retrying in %.0fs, "
                        "attempt %d of %d.",
                        provider_name, model, provider_errors.describe(e),
                        delay, retry + 1, attempts)
                    if shown:
                        # Batch 113. BEFORE the wait, not after it: the
                        # reader is about to watch a part-written answer
                        # disappear and then several seconds of nothing,
                        # and the sentence explaining that is worth more
                        # while it is happening than once it is over.
                        #
                        # Only when something was drawn. An attempt that
                        # streamed nothing has nothing to take back, and
                        # the warning above is already the record of it.
                        watch.retract()
                        yield LoopEvent(retract={
                            "text": "the answer was interrupted (%s); "
                                    "retrying, attempt %d of %d"
                                    % (provider_errors.describe(e),
                                       retry + 1, attempts),
                            "attempt": retry + 1,
                            "attempts": attempts,
                        })
                    # Watched in slices only when the run CAN be stopped:
                    # a run with no token waits as it always did. The
                    # token is asked again after, rather than the wait's
                    # answer trusted, so the token alone decides.
                    provider_errors.wait(
                        delay, stopped=(None if cancel is None
                                        else (lambda: is_cancelled(cancel))))
                    if is_cancelled(cancel):
                        # §102 (MW4). Stopped during the wait. Anything
                        # drawn was retracted above, so nothing is kept.
                        partial = []
                        cut_short = True
                        break
                else:
                    if (cut_short or getattr(response, "finish_reason", None)
                            != CONTENT_STOP):
                        break
                    # ROADMAP_v4 §180 (FB1): stopped part way. Asked here
                    # rather than after the call is stored, so a reply that
                    # is taken back never becomes a row of the thread.
                    declined = getattr(response, "refusal", None) or {}
                    if not (yield from go_on_with_second(
                            declined, drawn=shown, reply=response)):
                        response.refusal = second_model.with_first(
                            getattr(response, "refusal", None), switch)
                        break
                    response = None
                    retry = 0

            # §61 CN2/CN4. Leaving the `for` above closed the
            # provider stream: dropping `call_model_stream`'s generator
            # closes it at its yield, and every branch closes what it
            # opened on the way out -- Anthropic's `with`, a `finally` in
            # the other three (ROADMAP_v3 §118, SC1) -- so the connection
            # is already released by the time this runs. Until §118 this
            # said "every branch yields from inside its own context
            # manager", and the OpenAI-compatible one did not: its stream
            # stayed open until a garbage collection. What is left to
            # decide is the half-answer, and CN4 keeps it.
            if cut_short:
                yield from _finish_cancelled(
                    memory, None, partial_text="".join(partial), unrun=(),
                    reason=cancel.reason, granted_calls=granted_calls,
                    notices=notices,
                    totals=(total_tokens_used, turn_new_tokens,
                            turn_output_tokens))
                return

            if response is None:
                raise RuntimeError(
                    "call_model_stream completed without yielding a final response"
                )

            usage_in = response.usage.get("input_tokens", 0)
            usage_out = response.usage.get("output_tokens", 0)
            bill(response)
            if turn_prev_input is not None:
                turn_new_tokens += max(0, usage_in - turn_prev_input)
            turn_new_tokens += usage_out
            turn_prev_input = usage_in
            response.turn_billed_tokens = total_tokens_used
            response.turn_new_tokens = turn_new_tokens
            response.turn_output_tokens = turn_output_tokens
            response.second_model = switch

            # D20: persist EVERY assistant turn BEFORE any branching.
            memory.add_assistant_message(response)
            # §108. The archive has this step now, so the live record's
            # copy of it is over; its usage is counted for the sidebar.
            watch.step_done(response.usage,
                            getattr(response, "usage_unreported", ()))
            response.granted_calls = granted_calls
            response.notices = notices
            # §21: the provider's own count of everything it was just
            # sent. Recorded here rather than at the trigger so a thread
            # resumed in a later process starts from a real measurement
            # instead of a character estimate.
            #
            # ROADMAP_v3 §128 (CX3). A provider that reported NO input count
            # leaves nothing to record, and the count already there is some
            # earlier provider's -- kept for good, on the sidebar and at the
            # trigger, by the zero-guard below. It is replaced by an
            # estimate of what this thread now holds, marked as one.
            if "input_tokens" in getattr(response, "usage_unreported", ()):
                from core import compaction
                memory.record_input_estimate(
                    compaction.estimated_tokens(memory.messages))
            else:
                memory.record_input_tokens(
                    response.usage.get("input_tokens", 0))

            # ROADMAP_v4 §179 (SF1). ABOVE the budget stop and the tools: a
            # reply that was also the one to cross the cap is told as what
            # it is, because raising a cap does not bring back the rest.
            if getattr(response, "finish_reason", None) == CONTENT_STOP:
                yield from _finish_refused(memory, response)
                return

            if max_total_tokens is not None and total_tokens_used >= max_total_tokens:
                response.stop_reason = "token_budget_exceeded"
                yield LoopEvent(
                    final_response=response, stop_reason=response.stop_reason,
                )
                return

            if not response.tool_calls:
                # ROADMAP_v3 §104 (OC1, OC4). A reply the output ceiling
                # ended did not finish, so it is not `complete`: a JSON
                # pass reads this and fails naming the ceiling instead of
                # sending a parse corrective for an answer it was never
                # allowed to end. ABOVE §95's ask, because a reply that
                # spent the ceiling on reasoning would spend the next step
                # the same way, and the ask is a step.
                if getattr(response, "finish_reason", None) == OUTPUT_CEILING:
                    response.stop_reason = MAX_TOKENS_STOP
                    yield LoopEvent(
                        final_response=response,
                        stop_reason=response.stop_reason,
                    )
                    return
                # ROADMAP_v3 §95. Below D20 and the budget stop, so the
                # reasoning-only step is persisted and paid for exactly
                # like any other, and a turn already over budget stops
                # rather than spending a step on the ask. §126 (NR5): a
                # bare empty reply takes the same path and the same one
                # ask per run.
                reasoning_only = _reasoning_only(response)
                if reasoning_only or _empty_reply(response):
                    ask = not nudged and step < max_steps - 1
                    if reasoning_only:
                        yield from _reasoning_only_reply(
                            memory, provider_name, model, notices,
                            nudge=ask, again=nudged)
                    else:
                        yield from _empty_reply_reply(
                            memory, notices, nudge=ask, again=nudged)
                    if ask:
                        nudged = True
                        continue
                response.stop_reason = "complete"
                yield LoopEvent(
                    final_response=response, stop_reason=response.stop_reason,
                )
                return

            # NA9. The response is partitioned before anything runs: a run of
            # calls whose ToolSpec declares `parallel` goes together, and every
            # other call is a group of one in its original position. A response
            # with nothing parallel in it therefore takes the same path it
            # always did, one group of one at a time.
            groups = _parallel_groups(response.tool_calls)
            for index, group in enumerate(groups):
                # §61 CN2/CN6. BETWEEN groups, never inside one. A call
                # already running finishes and settles: nothing here has
                # the power to kill a tool, and a cancel that threw away
                # a completed call's result would discard work already
                # done. Every group NOT reached still needs its rows --
                # #42's lesson from the other side -- which is what
                # `unrun` carries.
                if is_cancelled(cancel):
                    yield from _finish_cancelled(
                        memory, response, partial_text=None,
                        unrun=[c for rest in groups[index:] for c in rest],
                        reason=cancel.reason, granted_calls=granted_calls,
                        notices=notices,
                        totals=(total_tokens_used, turn_new_tokens,
                                turn_output_tokens))
                    return
                # In call order, and BEFORE anything is submitted, so a batch
                # announces its whole membership at once rather than in
                # whatever order three threads happen to reach their first
                # line. Hoisted out of `_dispatch_one` for exactly that: the
                # start of a call is a fact the frame that ordered it knows.
                for call in group:
                    yield LoopEvent(tool_call_start={
                        "id": call.id, "name": call.name, "input": call.input,
                    })
                # §108 (PW3): the group is running, from here to its
                # results, which arrive together below.
                watch.tools_started([call.name for call in group])

                if len(group) == 1:
                    # No siblings, no gate, no thread. Byte-identical to the
                    # pre-slice-8 path, which is what makes every existing
                    # test of this loop a test of the sequential branch.
                    settled = [(group[0], (yield from _dispatch_one(
                        group[0], context=context, run_info=run_info,
                        response_channel=response_channel, memory=memory,
                        activity=activity, cancel=cancel)))]
                else:
                    settled = yield from _dispatch_parallel(
                        group, context=context, run_info=run_info,
                        response_channel=response_channel, memory=memory,
                        activity=activity, cancel=cancel)

                # NA11. In the MODEL'S order, whatever order they finished in
                # -- and EVERY row of the group recorded before ANY event is
                # announced (#215, batch 221). #42's persist-before-emit
                # held per call and not per group: a consumer gone at the
                # first call's `tool_result` left the later calls' tools run
                # and their rows never written.
                announced = [event for call, outcome in settled
                             for event in _settle_one(call, outcome, memory,
                                                      granted_calls, notices)]
                watch.tools_done()
                yield from announced

            # The mid-turn valve (M3). A single turn can add far more than
            # any buffer covers -- MAX_READ_CHARS alone is ~12.5k tokens
            # per read call, with up to max_steps of them -- so waiting for
            # the next turn boundary would let a tool-heavy turn run the
            # thread into the provider's hard limit.
            #
            # Safe by construction rather than by timing: the current-turn
            # floor makes the current turn unfoldable, so this can only ever
            # summarize exchanges that were already complete when the turn
            # began. That is what made a mid-turn trigger acceptable at
            # all.
            #
            # The floor is `memory.completed_turns()`, asked inside
            # _maybe_compact. This comment used to name a `turn_start`
            # variable recorded at the top of the turn (audit #91); it moved
            # because archive-space turn counting is time-invariant WITHIN a
            # turn -- a completed turn cannot become incomplete -- so asking
            # lazily gives the same answer and keeps a storage read off every
            # turn nowhere near the threshold. See core/compaction.py's note
            # on why it is computed there rather than passed down.
            yield from _maybe_compact(
                memory, model, provider_name, notices,
                compaction_mode
                if compaction_mode is not None
                else _derived_compaction_mode(memory),
                activity=activity, depth=_compactor_depth(context))

        # max_steps exhausted without an earlier return
        response.stop_reason = "max_steps_reached"
        yield LoopEvent(
            final_response=response, stop_reason=response.stop_reason,
        )

    @staticmethod
    def run_agent_conversation(
        user_goal: str,
        model: str,
        provider_name: str = DEFAULT_PROVIDER,
        max_steps: int = config.MAX_ITERATIONS,
        max_total_tokens: Optional[int] = _SPEND_UNSET,
        thread_id: Optional[UUID] = None,
        temperature: Optional[float] = None,
        effort: Optional[str] = None,
        context: Optional[ToolContext] = None,
        system_prompt: Optional[str] = None,
        response_channel=None,
        granted_tools: Optional[set] = None,
        authorization=None,
        thread_kind: str = THREAD_KIND_CHAT,
        activity=None,
        thread_parent: Optional[UUID] = None,
        thread_parent_call: Optional[str] = None,
        thread_agent: Optional[str] = None,
        cancel=None,
        observe=None,
        active_skills=(),
        on_thread=None,
    ) -> ModelResponse:
        """Regular conversation — full tool set, default system prompt,
        one continuous thread. Pass thread_id to resume an existing
        thread; omit (or None) to start a fresh one. Pass context (§15) to
        run under an agent's tool restrictions; None means global policy
        only. Pass system_prompt (§18) when running AS an agent -- the
        TUI worker and spawn_subagent both build it via
        agents.manager.AgentManager.system_prompt_for();
        None keeps the default base + skill/agent catalogs.

        A thread's persistent goal (§18 goal mode) is appended to WHICHEVER
        prompt is used, so it applies in every shell without the callers
        knowing about it.

        response_channel / granted_tools exist for spawn_subagent (§18
        S1). Without the channel a spawned subagent ran HEADLESS while its
        parent could prompt, so it silently lost every approval-gated tool
        -- including all MCP tools -- and the same agent behaved
        differently depending on whether it was activated with /agent or
        spawned.

        authorization (§20): a RunAuthorization, for an agent-shaped run
        that is part of a research run -- §20's reviewer is the first.
        §25 added the bundle to the pass entry point and
        continue_conversation and stopped here, because nothing
        agent-shaped needed it yet; a reviewer inheriting its run's grants
        and BUDGET does.

        Mutually exclusive with granted_tools, and checked rather than
        silently resolved. The two spell the same underlying argument, so
        one would quietly win -- and if the bundle lost, a reviewer would
        run with no budget and no provider while looking authorised.

        thread_kind (§27 T1) is what this entry point creates when it
        creates a thread. It defaults to "chat" because this is ALSO the
        plain-conversation entry point for both shells; the three callers
        that are not a human conversation -- spawn_subagent, §20's reviewer
        and §21a's compactor -- pass THREAD_KIND_SUBAGENT, which is what
        keeps their threads out of the picker. Ignored when thread_id is
        given: resuming does not reclassify.

        thread_parent / thread_parent_call / thread_agent (§47) record
        WHO created this thread, on the same terms: forwarded to the new
        thread, ignored on a resume. They are what makes a spawned run
        reachable afterwards -- without them a `▸ spawn_subagent` line
        describes a conversation nothing can find. Only the callers that
        know they are creating a child pass them.

        observe (ROADMAP_v3 §86) is `run_to_completion`'s: handed every
        event as the turn runs. The CLI passes one to print the turn live.

        active_skills (§89) are the session's `/skill` activations: marked
        in the default prompt's catalog and their bodies pinned last by
        session_tiers (§19 K1). The TUI builds its own prompt and passes
        none here; the CLI passes its session's.

        on_thread (ROADMAP_v3 §100) is called with the thread's id the
        moment it exists, before the first model call -- the same moment
        `agent_activity.bind` gives a span its address, and for the same
        reason: a BACKGROUND spawn returns to its parent while this run is
        still going, and its result names the child's thread so the line
        that started it can open the run. `stream_deep_research_mode` has
        had the same argument since §98."""
        RunAgentLoop._check_exclusive_auth(
            "run_agent_conversation", authorization, granted_tools)
        memory = ConversationMemory(
            thread_id=thread_id, kind=thread_kind,
            parent_thread_id=thread_parent,
            parent_call_id=thread_parent_call, agent_name=thread_agent)
        # §47. THE EARLIEST MOMENT THE ID EXISTS, which is what makes a
        # RUNNING child openable rather than only a finished one. The
        # span was opened by the caller before this function was called
        # -- the handler brackets the call, the thread is created inside
        # it -- so the sink learned a name and a depth and had no address
        # for them. A no-op when no span is open, which is every
        # top-level conversation, so this needs no branch.
        agent_activity.bind(activity, memory.thread_id)
        if on_thread is not None:
            on_thread(memory.thread_id)
        memory.add_user_message(user_goal)
        return RunAgentLoop._run_conversation(
            memory, model, provider_name,
            max_steps, max_total_tokens, temperature, effort, context,
            system_prompt, response_channel, granted_tools, authorization,
            activity, cancel, observe, active_skills)

    @staticmethod
    def _check_exclusive_auth(caller_name: str, authorization,
                              granted_tools) -> None:
        if authorization is not None and granted_tools is not None:
            raise ValueError(
                f"{caller_name}: pass authorization= or "
                "granted_tools=, not both -- they set the same underlying "
                "argument, so one would silently win."
            )

    @staticmethod
    def _run_conversation(
        memory: ConversationMemory,
        model: str,
        provider_name: str,
        max_steps: int,
        max_total_tokens: Optional[int],
        temperature: Optional[float],
        effort: Optional[str],
        context: Optional[ToolContext],
        system_prompt: Optional[str],
        response_channel,
        granted_tools: Optional[set],
        authorization,
        activity,
        cancel,
        observe,
        active_skills,
    ) -> ModelResponse:
        # ROADMAP_v3 §49: shared between run_agent_conversation and
        # wake_conversation, so a turn a background session starts runs under
        # the same prompt tiers and auth precedence.
        prompt = RunAgentLoop._conversation_prompt(
            memory, system_prompt, model=model, provider_name=provider_name,
            authorization=authorization,
            response_channel=response_channel, granted_tools=granted_tools,
            active_skills=active_skills)
        auth_kwargs = (
            _authorization_kwargs(authorization) if authorization is not None
            else {"granted_tools": granted_tools}
        )
        # §23: the bundle's channel and the explicit parameter are now the
        # SAME kind of thing, so they can collide -- they could not before,
        # when one was a queue named permission_channel and the other an
        # ApprovalProvider named approval_provider, and both were passed.
        #
        # The explicit argument wins, preserving _obtain_approval's old
        # precedence ("the channel wins when both are present"). A caller
        # that passes one is describing THIS run; the bundle may have been
        # assembled for a pipeline several layers up.
        # Popped UNCONDITIONALLY, then merged. `a or kwargs.pop(...)`
        # short-circuits, so the key would survive in auth_kwargs on
        # exactly the path where an explicit channel was passed -- and
        # collide with it at the call below.
        bundled_channel = auth_kwargs.pop("response_channel", None)
        response_channel = response_channel or bundled_channel
        response = run_to_completion(RunAgentLoop._run(
            memory, prompt,
            provider_name, model, context,
            max_steps, _resolve_spend_cap(max_total_tokens),
            temperature=temperature, effort=effort,
            response_channel=response_channel, activity=activity,
            cancel=cancel,
            **auth_kwargs,
        ), observe)
        response.thread_id = memory.thread_id
        return response

    @staticmethod
    def stream_deep_research_mode(
        pass_input: str,
        model: str,
        pass_id: str,
        provider_name: str = DEFAULT_PROVIDER,
        max_steps: int = config.MAX_ITERATIONS,
        max_total_tokens: Optional[int] = _SPEND_UNSET,
        temperature: Optional[float] = None,
        effort: Optional[str] = None,
        context: Optional[ToolContext] = None,
        authorization=None,
        activity=None,
        resume_thread: Optional[UUID] = None,
        on_thread=None,
        follow_up: Optional[str] = None,
        follow_up_record: Optional[dict] = None,
    ):
        """One research pass, as a generator of LoopEvents, RETURNING the
        ModelResponse (ROADMAP_v2 §26).

        ROADMAP_v3 §98 adds two arguments, both for a run that fails and is
        resumed. `on_thread` is called with the pass's thread id the moment
        the thread exists (RS3): the run used to learn it only when the pass
        RETURNED, so a pass that raised, or was abandoned, left a thread its
        run could not name. `resume_thread` continues an existing pass
        thread instead of opening one (RS4): no user row is added, any call
        the thread left unanswered is answered first, and the loop takes the
        step the failed run was about to take. `pass_input` is unused then.

        ROADMAP_v3 §99 adds `follow_up`, a message sent into `resume_thread`
        before the loop runs: a corrective retry's (SR1). The retry used to
        reach the model through `continue_conversation`, which drains its
        own loop, so a pass being corrected yielded nothing for as long as
        the correction took -- 25 minutes and 14 model calls on the owner's
        run, with the pass's row gone from the panel. Through here a retry
        is the pass continuing in every respect the attempt had: this span,
        this prompt, backstop compaction, and events. The unanswered-call
        repair is §98's alone: a follow-up is added as a user row exactly as
        `continue_conversation` added it, so a retry sends what it sent.
        `follow_up_record` (§116, QA6) marks that row as the harness's own,
        for a message the thread has to be recognised by afterwards; the
        model is sent the same row either way.

        Exists because §22's P2 -- "a pass's LoopEvents do not propagate
        up" -- made a pass opaque while it ran. The pipeline could say
        which pass had started and nothing about what it was doing, so a
        pass making fourteen tool calls over several minutes looked
        identical to one that had hung.

        P2 is AMENDED here, not repealed. What escapes this generator is
        still consumed inside core/reasoning/orchestrator.py, which
        translates a chosen subset into PipelineEvents at the pass
        boundary -- so a pipeline consumer still only ever sees one event
        type, which is what P1 and P2 were jointly protecting. What
        changed is the premise that a pass's internals are not worth
        seeing.

        A GENERATOR SIBLING, not an observer callback on the existing
        function. That shape is the project's own, used three times
        already, and §23 AC1 exists specifically to stop a third bespoke
        request/response channel appearing beside the ones that already
        existed -- which §23 has now merged into core.interaction.

        The response is RETURNED rather than read off the terminal event
        because `thread_id` is attached after the loop finishes. A caller
        must therefore drain this with something that keeps a generator's
        return value: `yield from` (what _run_pass does) or
        `tests/conftest.drain`, never run_to_completion().

        §27: the fresh thread per pass is a LOCKED INVARIANT, not the
        defect §27's second bug looked like -- passes share distilled JSON
        and never raw history, which is what stops a later pass reading how
        an earlier one argued. What was missing is the thread saying so, so
        that ~15 threads per run stop being offered as conversations.

        §47: the span brackets the WHOLE generator, which is why it is the
        outermost thing in the body. A pass is a run in its own right and
        takes minutes; a row that appeared only at the end would describe
        something already over. It closes on GeneratorExit too, which is
        the abandonment case §22 records above -- a TUI quitting mid-run
        must not leave the pass on screen.
        """
        if follow_up is not None and resume_thread is None:
            # Refused rather than ignored: a follow-up with no thread would
            # open a fresh pass thread holding a correction to nothing.
            raise ValueError(
                "stream_deep_research_mode: follow_up= continues a pass "
                "thread, so it needs resume_thread=.")
        # Depth derived from the context the pass starts at rather than
        # written as a 1: `_compactor_depth`'s rule, one entry point over.
        with agent_activity.span(activity, pass_id, _compactor_depth(context)):
            if resume_thread is None:
                memory = ConversationMemory(
                    kind=THREAD_KIND_RESEARCH_PASS,
                    # §47. No parent THREAD: a pass is a child of the RUN,
                    # and a run is not a conversation. §27's T2 already
                    # indexes them on `PipelineRun.pass_threads`, the run's
                    # own object, so a second index here would be two
                    # records of one edge -- the producer/consumer shape
                    # this project keeps finding.
                    agent_name=pass_id)
            else:
                memory = ConversationMemory(thread_id=resume_thread)
            # The address, at the earliest moment it exists, so a pass is
            # openable WHILE it runs rather than once the report lands.
            agent_activity.bind(activity, memory.thread_id)
            # ROADMAP_v3 §98 (RS3), the same moment for the same reason: a
            # run that fails or is abandoned in this pass can still name the
            # thread its work is in.
            if on_thread is not None:
                on_thread(memory.thread_id)
            if resume_thread is None:
                memory.add_user_message(pass_input)
            elif follow_up_record is not None:
                memory.add_harness_message(follow_up, follow_up_record)
            elif follow_up is not None:
                memory.add_user_message(follow_up)
            else:
                answer_unanswered_calls(memory)
            # #68. The catalogs are decided from the SAME bundle the tool
            # schemas are decided from a few frames down, so a pass cannot
            # be told to spawn a subagent it will not be given.
            _callable_only, _granted = advertisement_facts(authorization)
            system_prompt = system_prompts.pass_prompt(
                pass_id, callable_only=_callable_only, granted=_granted,
                # §115 (ME19): only where a pass runs restricted, so every
                # pass of the pipeline is built by the call it always was.
                **({} if context is None else {"context": context}),
                **_pass_addition(authorization, pass_id))
            response = None
            for event in RunAgentLoop._run(
                memory, system_prompt, provider_name, model, context,
                max_steps, _resolve_spend_cap(max_total_tokens),
                temperature=temperature, effort=effort,
                # §21 M6. A pass is headless and unattended and already
                # returns a distillation, so routine compaction here would
                # spend on a judgment call nobody is watching. The
                # backstop still fires near the model's real context
                # window, because the alternative there is a hard provider
                # error mid-pipeline.
                compaction_mode="backstop",
                activity=activity,
                **_authorization_kwargs(authorization),
            ):
                if event.final_response is not None:
                    response = event.final_response
                yield event
            if response is None:
                # Same contract as run_to_completion's RuntimeError, and
                # for the same reason: a loop that ended without a final
                # response has a bug, and returning None would push the
                # failure into whichever pass dereferences .text first.
                raise RuntimeError(
                    "Generator completed without yielding a final_response"
                )
            response.thread_id = memory.thread_id
            return response

    @staticmethod
    def continue_conversation(
        thread_id: UUID,
        message: str,
        system_prompt: str,
        model: str,
        provider_name: str = DEFAULT_PROVIDER,
        max_steps: int = config.MAX_ITERATIONS,
        max_total_tokens: Optional[int] = _SPEND_UNSET,
        temperature: Optional[float] = None,
        effort: Optional[str] = None,
        context: Optional[ToolContext] = None,
        authorization=None,
        activity=None,
    ) -> ModelResponse:
        """
        Sends a follow-up message into an EXISTING conversation thread and
        runs the loop to completion on it. The resumed thread's full history
        (every prior user/assistant/tool turn, persisted by _run()'s
        always-persist behavior) is loaded by ConversationMemory and
        visible to the next call_model invocation.

        ROADMAP §3's JSON-retry path uses this to retry a pass that
        returned malformed JSON: the corrective follow-up is sent into
        the same thread the failed pass used, so the model sees its own
        prior output in context and can correct it.

        authorization (§25) is NOT optional in practice for that path. A
        retry is the same pass continuing, so it must run with the same
        authorization; omitting it would silently strip the pass's gated
        tools on precisely the attempt where the model is already
        struggling, and the only symptom would be a second malformed
        answer. The budget carries across, so retries spend from the same
        ceiling rather than resetting it.
        """
        memory = ConversationMemory(thread_id=thread_id)
        memory.add_user_message(message)
        response = run_to_completion(RunAgentLoop._run(
            memory, system_prompt, provider_name, model, context,
            max_steps, _resolve_spend_cap(max_total_tokens),
            temperature=temperature, effort=effort, activity=activity,
            **_authorization_kwargs(authorization),
        ))
        response.thread_id = thread_id
        return response

    @staticmethod
    def _conversation_prompt(memory, system_prompt, *, model, provider_name,
                             authorization=None,
                             response_channel=None, granted_tools=None,
                             active_skills=()) -> str:
        """The system prompt a conversation turn runs under -- ONE copy, for a
        turn the user started and a turn a background session's result
        started (ROADMAP_v3 §49), so a wake turn cannot run under a prompt
        missing the goal, the references or the checklist a user's turn has.

        Moved out of run_agent_conversation unchanged; its comments there
        record why each tier is conditional or not.
        """
        # #68, and this branch is the one an unattended CLI run takes.
        _callable_only, _granted = advertisement_facts(
            authorization, response_channel, granted_tools)
        base = (system_prompt if system_prompt is not None
                else system_prompts.with_catalogs(
                    with_persona(DEFAULT_SYSTEM_PROMPT, model, provider_name),
                    list(active_skills or ()) or None,
                    callable_only=_callable_only,
                    granted=_granted))
        # A system_prompt handed in is an agent's, built by
        # system_prompt_for(); see session_tiers for why that decides the
        # memories. §54 AT7: internal compaction and review also use this
        # wrapper, and their source is not a person's file mention.
        return session_tiers(base, memory,
                             agent_built=system_prompt is not None,
                             mentions=memory.kind == THREAD_KIND_CHAT,
                             active_skills=active_skills,
                             callable_only=_callable_only, granted=_granted)

    @staticmethod
    def wake_conversation(
        thread_id: UUID,
        text: str,
        harness: dict,
        model: str,
        provider_name: str = DEFAULT_PROVIDER,
        max_steps: int = config.MAX_ITERATIONS,
        max_total_tokens: Optional[int] = _SPEND_UNSET,
        temperature: Optional[float] = None,
        effort: Optional[str] = None,
        context: Optional[ToolContext] = None,
        system_prompt: Optional[str] = None,
        response_channel=None,
        granted_tools: Optional[set] = None,
        authorization=None,
        activity=None,
        cancel=None,
        observe=None,
        active_skills=(),
    ) -> ModelResponse:
        """A turn started by the HARNESS in an existing thread: a background
        session's result, delivered as a harness-written user row
        (ROADMAP_v3 §49, SS5). Drained, like the two wrappers above -- the
        subagent asleep in its spawn and the CLI's wait loop call it; the
        TUI builds its own generator, as it does for a user's turn.

        `run_agent_conversation`'s arguments, less what only a NEW thread
        needs (kind, lineage) and plus the row: a wake runs with the same
        channel, grant, authorization, activity and CANCEL as the run whose
        session it reports, because it IS that run continuing. `cancel` was
        the one member of that list the signature omitted, and because
        `agents/subagent_tool.py` builds ONE `common` dict for the child's
        first turn and every wake after it -- deliberately, so the two
        cannot drift -- §61's CN7 adding `cancel` to that dict meant every
        subagent wake turn raised `TypeError` before anything else
        happened, 100% of the time, discarding a full agent run that had
        already been paid for in model calls (batch 133). `authorization` is
        what the CLI's chat loop carries -- without it a wake turn would
        run with no way to ask a human, so every gated call in it would be
        denied for a reason that is about the harness rather than the
        request, which is the silent-stripping failure §25 records.

        `observe` is `run_agent_conversation`'s (§86): the CLI's wait loop
        prints a wake turn live exactly as it prints the user's own.

        NOT a second `_run`. tests/test_grants.py walks this module for
        exactly one function by that name, and this is a wrapper over it.
        """
        RunAgentLoop._check_exclusive_auth(
            "wake_conversation", authorization, granted_tools)
        memory = ConversationMemory(thread_id=thread_id)
        agent_activity.bind(activity, memory.thread_id)
        memory.add_harness_message(text, harness)
        return RunAgentLoop._run_conversation(
            memory, model, provider_name,
            max_steps, max_total_tokens, temperature, effort, context,
            system_prompt, response_channel, granted_tools, authorization,
            activity, cancel, observe, active_skills)
