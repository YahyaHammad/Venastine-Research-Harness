"""The harness's own error results, written to one pattern (ROADMAP_v4 §153,
TE4-TE5).

When the harness itself stops a call, the model is told three things in one
result: which tool, that the call was not made (or has no result), and what
to do next. The old strings said the first and stopped, so a model told
"shell is disabled by policy" had to guess whether to try again.

Each template keeps the sentence the old string began with, so a log search
or a test for it still finds it, and adds the rest after it. None echoes an
argument the model sent: these strings are built from the tool's name, and
the one that carries an exception's text is passed through the redactor by
its caller (TE5).

A leaf: no project imports, so `tools/registry.py` and `core/loop.py` can
both use it.
"""

from __future__ import annotations


def not_available(tool_name: str) -> str:
    return (f"{tool_name} is not available in this context, so the call was "
            f"not made. Use one of the other tools in this request.")


def disabled(tool_name: str) -> str:
    return (f"{tool_name} is disabled by policy, so the call was not made. "
            f"Do not retry it; use another tool or another approach.")


def declined(tool_name: str) -> str:
    """The person was asked about this call and did not approve it."""
    return (f"{tool_name} requires approval and was not given: the person did "
            f"not approve this call, so it was not made. Do not make it again "
            f"unchanged; ask them what they want, or take another approach.")


def crashed(tool_name: str, error: BaseException) -> str:
    """A call in a parallel batch raised past its own containment.

    Carries the exception's type and text, so its caller MUST pass the
    result through `check_output_policy` before the model sees it (TE5):
    an exception's text can hold whatever the tool was handling."""
    return (f"{tool_name} failed with an unexpected error "
            f"({type(error).__name__}: {error}), so it has no result. The "
            f"other calls in this batch ran normally. Retry it once if the "
            f"error looks temporary; otherwise take another approach.")
