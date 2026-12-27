"""
security/permissions.py

POLICY, not mechanism: "may this tool be called at all?" and "does this
call need a human to approve it?". tools/registry.py owns dispatch
mechanics and is the only caller; tool modules never import this.

ROADMAP_v2 §15 adds the "stricter wins" rule (D14). Every currently
active layer is consulted -- the global config dataclasses, plus an
optional ToolContext contributed by the active agent (§18) and the skills
it has activated (§19):

  * allow/deny is a logical AND -- a tool is available only if global
    policy allows it AND every layer that expresses an opinion allows it.
    A globally-disabled tool can never be re-enabled by a context; that
    check runs first and unconditionally.
  * approval is a logical OR -- approval is required if the global
    setting says so, OR the context says so, OR (in the registry) the
    tool's own dynamic approval_check says so. A context can therefore
    tighten a lenient default but can never loosen a strict one.

ToolContext is imported for typing only. security/ must not gain a
runtime dependency on tools/ -- the real direction is tools -> security,
and inverting it would create a cycle the moment tools/context.py grows
an import of its own.
"""

from collections.abc import Iterable
from typing import TYPE_CHECKING, Optional

import config
from security import hosted

if TYPE_CHECKING:  # pragma: no cover - typing only, never imported at runtime
    from tools.context import ToolContext


# The tools whose approval is decided by `shell_approval_mode` and nothing
# else, so they have a `tool_permissions` field and no `tool_approvals` one.
# `shell` since §28 (G3): a field there was the ratchet, and every answer it
# could give is one the mode already names. The two background-session start
# tools since ROADMAP_v3 §49 (SS16), because they run a command through the
# same gate -- a second switch over it would be G3's ratchet again.
#
# A set named here rather than `name == "shell"` inline, so the exemption
# has one spelling that tests can hold against the registry: an import-time
# check in tools/registry.py requires every name here to be registered with
# shell's own approval check, so the exemption cannot outlive the gate it is
# an exemption FOR.
APPROVAL_BY_SHELL_MODE = frozenset({"shell", "shell_background",
                                    "shell_monitor",
                                    "shell_interactive"})


#: The names that exist only once something third-party is connected or
#: installed: an MCP server's tools (§17) and, since ROADMAP_v4 §166 slice
#: 2, a plugin's (PN20). Neither can ever have a declared field, and both
#: are allowed but asked about by default, for the same reasons.
DYNAMIC_PREFIXES = ("mcp__", "plugin__")


def _default_for_unknown_tool(tool_name: str) -> bool:
    """Explicit, named default for tools with no declared field, rather
    than letting getattr's fallback decide by omission.

    config.ToolPermissions is a static dataclass with one field per known
    tool. MCP tools (§17) are named at connection time
    (`mcp__<server>__<tool>`) and can never have a pre-declared field, so
    a bare `getattr(..., False)` would deny every one of them forever.
    They are allowed here because their real control point is the
    server-level trust gate in §17. Anything else unknown is denied --
    and for statically registered tools, omission is caught outright by
    assert_permissions_declared() at import time (D24), so this branch
    should be unreachable for them.

    A plugin's `plugin__<plugin>__<tool>` is allowed for the MCP reason:
    its control point is the plugin's own trust modal (§166 PN15), and
    `plugins_enabled` and `/plugin disable` are the switches over it.
    """
    return tool_name.startswith(DYNAMIC_PREFIXES)


def _default_for_unknown_approval(tool_name: str) -> bool:
    """Approval counterpart to _default_for_unknown_tool.

    MCP tools default to REQUIRING approval (§17 decision D). They are
    allowed by default but not trusted by default, and those are different
    questions: an MCP server is third-party code that the model can reach
    without the user ever naming it. The project tier is trust-gated
    (D17), but a user-level mcp.json auto-connects, and config files grow
    entries that installers appended.

    Everything else unknown defaults to not requiring approval, matching
    the previous getattr fallback. A plugin's tools ask for the same
    reason an MCP server's do, and because the owner decided they should
    (§166 PN23); `/plugin approval <id> auto` is the per-plugin opt-out,
    set through set_dynamic_approval_default below.
    """
    return tool_name.startswith(DYNAMIC_PREFIXES)


# Base approval defaults for tools that cannot have a declared field --
# populated at connection time from each MCP server's `autoApprove`.
#
# This exists because the per-server opt-out CANNOT be expressed as a
# ToolSpec.approval_check: registry.approval_needed() ORs those in, and OR
# can only ever tighten. Varying the BASE DEFAULT instead keeps D14's
# one-way ratchet exactly intact -- a context override can still force
# approval back on for an auto-approved server, but nothing can wave a
# call past a gate a stricter layer set.
_dynamic_approval_defaults: dict = {}


def set_dynamic_approval_default(tool_name: str, required: bool) -> None:
    """Declare the base approval default for a dynamically-named tool."""
    _dynamic_approval_defaults[tool_name] = bool(required)


def clear_dynamic_approval_defaults(*names: str) -> None:
    """Drop defaults for tools that no longer exist. Idempotent, because
    disconnect handling can run more than once for the same server. With
    no arguments, drops all of them.

    Names are EXACT. This took a PREFIX until §14-§18 review finding f8,
    which is the same over-match hazard `mcp__<server>__<tool>` has one
    layer up and for the same reason -- neither `__` in a server name nor
    `__` in a tool name is illegal. Clearing "mcp__fs__read" by prefix
    also cleared "mcp__fs__read_file", silently returning a live tool to
    the approval-required default (or, for an auto-approved server, to
    requiring approval it was configured not to need).
    """
    if not names:
        _dynamic_approval_defaults.clear()
        return
    for name in names:
        _dynamic_approval_defaults.pop(name, None)


def is_tool_allowed(
    tool_name: str, context: Optional["ToolContext"] = None
) -> bool:
    """Should this tool be callable at all, given current policy?

    Logical AND across layers. The global check is unconditional and
    happens first: no agent or skill context can re-enable a tool that
    config has disabled.
    """
    permissions = config.ToolPermissions()
    if not getattr(permissions, tool_name, _default_for_unknown_tool(tool_name)):
        return False
    # ROADMAP_v3 §79 (HD4). A shared hosted deployment refuses the tools
    # that reach the container itself, whatever config.yaml says: every
    # visitor shares that container and one Unix user. Second to the global
    # check and before any context, for the same reason that check is
    # first -- no agent or skill may re-enable what this layer refuses.
    # HD11 adds the math tools, unless the bridge verified their confinement.
    if tool_name in hosted.refused_tools():
        return False
    if context is not None and context.allowed_tools is not None:
        return tool_name in context.allowed_tools
    return True


def requires_approval(
    tool_name: str, params: dict, context: Optional["ToolContext"] = None
) -> bool:
    """Does this specific call need a human to approve it before running?

    Logical OR across layers, which is what makes approval_overrides a
    one-way ratchet: a context entry can ADD an approval requirement, but
    an entry of `False` is indistinguishable from the key being absent
    and can never remove one. That asymmetry is D14's intent -- do not
    "fix" it into a three-state override, or an agent definition (which
    may come from a merely-trusted project directory) could wave a call
    past a gate the global config deliberately set.

    Note this function covers the global + context layers only. The
    tool's own dynamic approval_check is OR'd in by
    ToolRegistry.approval_needed(), which is the single source of truth
    both dispatch() and the loop's permission bridge call.
    """
    approvals = config.ToolApprovals()
    if hasattr(approvals, tool_name):
        tool_level = getattr(approvals, tool_name)
    else:
        # No declared field: a dynamically-named tool (§17). Its base
        # default is whatever was registered for it, falling back to the
        # named default rather than to bare False.
        tool_level = _dynamic_approval_defaults.get(
            tool_name, _default_for_unknown_approval(tool_name)
        )
    context_level = (
        context.approval_overrides.get(tool_name, False)
        if context is not None
        else False
    )
    # bool(), because the signature says so and an override is only typed
    # where a definition is PARSED (§67 A28): a ToolContext built in code
    # with {"web_search": "false"} returned the string 'false' (batch 220,
    # #250). Truthiness is unchanged -- that string still TIGHTENS, which is
    # the ratchet above working, not a leak -- only the type is.
    return bool(tool_level or context_level)


def assert_permissions_declared(tool_names: Iterable[str]) -> None:
    """D24: every statically registered tool must have a declared permission
    field, and -- with one deliberate exception -- a declared approval
    field. Raises rather than warning, because the failure
    this guards against is invisible at runtime.

    The precedent is `fetch_url`: registered, documented as working, and
    denied on every call for its entire life because nobody added the
    field. Nothing logged and nothing raised -- the schema was still
    advertised to the model, so it kept choosing the tool, and the only
    trace was a denial string inside a tool result it then worked around.
    Making omission MEANINGFUL for MCP tools (see
    _default_for_unknown_tool) is exactly what makes it important that
    omission is never accidental for built-in ones.

    The exception is APPROVAL_BY_SHELL_MODE in approvals: those tools'
    approval is governed solely by `shell_approval_mode`, and a second
    switch there could only force `always` -- exactly what the mode already
    says. A test pins the set as the SOLE exemption, and tools/registry.py
    requires each name in it to carry shell's own approval check, so a
    future omission cannot ride in on it.

    Dynamically-named `mcp__*` tools are exempt by design; they can never
    have a declared field. Call this after static registration only.
    """
    permissions = config.ToolPermissions()
    approvals = config.ToolApprovals()
    missing = [
        name
        for name in tool_names
        if not name.startswith(DYNAMIC_PREFIXES)
        and not (hasattr(permissions, name)
                 and (name in APPROVAL_BY_SHELL_MODE
                      or hasattr(approvals, name)))
    ]
    if missing:
        raise RuntimeError(
            "Tools are registered with no declared permission/approval "
            f"field, so they would be silently denied forever: {sorted(missing)}. "
            "Add a bool field for each to ToolPermissionsModel and -- "
            f"except {sorted(APPROVAL_BY_SHELL_MODE)}, whose approval lives "
            "solely in shell_approval_mode -- to ToolApprovalsModel in "
            "config_schema.py, and a key for each to tool_permissions "
            "(and, with the same exception, tool_approvals) in config.yaml "
            "(ROADMAP_v2 §15, D24). The field names live in Python so this "
            "check stays a build-time one; the values live in the YAML."
        )
